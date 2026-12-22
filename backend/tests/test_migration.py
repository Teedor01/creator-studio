import shutil
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.migrations import MigrationError, current_version, migrate
from tests.conftest import BASE, KEY, BOT_TOKEN, make_settings
from tests.helpers_multi import Actor, init_data, tg_user

LEGACY_SQL = (Path(__file__).parent / "fixtures" / "legacy_schema_v1.sql").read_text()


def build_legacy(data_dir: Path, with_files=True):
    data_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(data_dir / "studio.db")
    con.executescript(LEGACY_SQL)
    con.execute("insert into generations (id, client_request_id, kind, mode, prompt, model, status, params, media_count, created_at) values "
                "('g1','req-1','image','t2i','legacy cup','Qwen/Qwen-Image-2.1','completed','{\"request\":{\"prompt\":\"legacy cup\",\"model\":\"Qwen/Qwen-Image-2.1\"},\"variant\":{}}',1,'2026-01-01 00:00:00'),"
                "('g2',NULL,'video','t2v','legacy boat','Wan','failed','{}',0,'2026-01-02 00:00:00')")
    con.execute("insert into media (id, generation_id, idx, rel_path, mime, size_bytes, created_at) values ('m1','g1',0,'media/g1/0.png','image/png',8,'2026-01-01 00:00:00')")
    con.execute("insert into uploads (id, kind, filename, rel_path, mime, size_bytes, created_at) values ('u1','image','a.png','uploads/u1.png','image/png',8,'2026-01-01 00:00:00')")
    con.execute("insert into prompts (id, title, category, kind, text, is_example, created_at, updated_at) values ('p1','Legacy','Social','any','legacy prompt',0,'2026-01-01 00:00:00','2026-01-01 00:00:00')")
    con.execute("insert into experiments (generation_id, hypothesis, observations, worked, failed, created_at, updated_at) values ('g1','legacy hypothesis','','','','2026-01-01 00:00:00','2026-01-01 00:00:00')")
    con.execute("insert into app_settings (key, value) values ('queue_timeout','{\"v\": 777}')")
    con.commit()
    con.close()
    if with_files:
        (data_dir / "media" / "g1").mkdir(parents=True)
        (data_dir / "media" / "g1" / "0.png").write_bytes(b"\x89PNG\r\n\x1a\nOLD")
        (data_dir / "uploads").mkdir()
        (data_dir / "uploads" / "u1.png").write_bytes(b"\x89PNG\r\n\x1a\nUP")


def engine_for(data_dir):
    from app.db import make_engine
    return make_engine(f"sqlite:///{(data_dir / 'studio.db').resolve()}")


def test_legacy_database_is_upgraded_with_every_row_kept(tmp_path):
    d = tmp_path / "data"
    build_legacy(d)
    eng = engine_for(d)
    assert current_version(eng) == 1
    notes = migrate(eng)
    assert current_version(eng) == 2 and any("backup" in n for n in notes)
    con = sqlite3.connect(d / "studio.db")
    owner, = con.execute("select id from users where provider='legacy'").fetchone()
    for table, n in (("generations", 2), ("media", 1), ("uploads", 1), ("prompts", 1), ("experiments", 1)):
        assert con.execute(f"select count(*), count(distinct user_id), min(user_id) from {table}").fetchone() == (n, 1, owner), table
    assert con.execute("select prompt, status, client_request_id from generations where id='g1'").fetchone() == ("legacy cup", "completed", "req-1")
    assert con.execute("select hypothesis from experiments").fetchone() == ("legacy hypothesis",)
    assert con.execute("select key, value from user_settings where user_id=?", (owner,)).fetchall() == [("queue_timeout", '{"v": 777}')]
    assert con.execute("pragma foreign_key_check").fetchall() == []
    assert not [r for r in con.execute("select name from sqlite_master where name like '%legacy%'")]
    assert migrate(eng) == []                                                         # idempotent


def test_a_backup_copy_with_the_original_data_is_written_first(tmp_path):
    d = tmp_path / "data"
    build_legacy(d)
    migrate(engine_for(d))
    baks = list(d.glob("studio.db.pre-multiuser-*.bak"))
    assert len(baks) == 1
    con = sqlite3.connect(baks[0])
    assert con.execute("select count(*) from generations").fetchone()[0] == 2 and not con.execute("select name from sqlite_master where name='users'").fetchall()


def test_a_failed_migration_rolls_back_completely(tmp_path):
    d = tmp_path / "data"
    build_legacy(d)
    con = sqlite3.connect(d / "studio.db")
    con.execute("pragma foreign_keys=off")
    con.execute("insert into media (id, generation_id, idx, rel_path, mime, size_bytes, created_at) values ('orphan','missing-generation',0,'x','image/png',1,'2026-01-01 00:00:00')")
    con.commit(); con.close()
    before = sqlite3.connect(d / "studio.db").execute("select count(*) from generations").fetchone()
    with pytest.raises(MigrationError, match="rolled back"):
        migrate(engine_for(d))
    con = sqlite3.connect(d / "studio.db")
    names = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    assert "users" not in names and "generations" in names and "generations__legacy" not in names          # the original is untouched
    assert con.execute("select count(*) from generations").fetchone() == before
    assert con.execute("select count(*) from media").fetchone()[0] == 2
    assert current_version(engine_for(d)) == 1


def test_fresh_database_is_created_in_the_latest_shape(tmp_path):
    eng = engine_for(tmp_path)
    assert migrate(eng) == ["created a new database"] and current_version(eng) == 2


# ---- through the running application ----------------------------------------------------------------------------------------------------------
def run_app(tmp_path, fake, **kw):
    st = make_settings(tmp_path, configured=False, telegram_bot_token=BOT_TOKEN, **kw)
    tc = TestClient(create_app(st, transport=httpx.MockTransport(fake.handler)), raise_server_exceptions=False)
    tc.__enter__()
    return tc


def test_old_records_belong_to_the_legacy_owner_and_are_invisible_to_new_users(tmp_path, fake):
    build_legacy(tmp_path / "data")
    tc = run_app(tmp_path, fake)
    try:
        newcomer = Actor(tc, "New").login_telegram(555)
        assert newcomer.get("/api/generations").json() == {"total": 0, "items": []}
        for path in ("/api/generations/g1", "/api/generations/g1/media/0/file", "/api/uploads/u1/file"):
            assert newcomer.get(path).status_code == 404
        assert "legacy" not in newcomer.get("/api/prompts").text and newcomer.get("/api/settings").json()["queue_timeout"] != 777
        owner = Actor(tc, "Owner").login_dev()                                          # development sign-in reaches the legacy owner
        assert owner.get("/api/generations").json()["total"] == 2
        assert owner.get("/api/generations/g1/media/0/file").content.endswith(b"OLD")        # files kept their path and still serve
        assert owner.get("/api/uploads/u1/file").status_code == 200
        assert owner.get("/api/settings").json()["queue_timeout"] == 777
        assert any(p["title"] == "Legacy" for p in owner.get("/api/prompts").json())
        assert owner.get("/api/generations/g1").json()["experiment"]["hypothesis"] == "legacy hypothesis"
    finally:
        tc.__exit__(None, None, None)


def test_legacy_data_can_be_claimed_only_by_the_configured_telegram_owner(tmp_path, fake):
    build_legacy(tmp_path / "data")
    tc = run_app(tmp_path, fake, owner_telegram_id=4242)
    try:
        stranger = Actor(tc, "Mallory").login_telegram(9999)
        assert stranger.get("/api/generations").json()["total"] == 0
        owner = Actor(tc, "Owner").login_telegram(4242)                                    # the id named in OWNER_TELEGRAM_ID, proven by a signed initData
        assert owner.get("/api/generations").json()["total"] == 2 and owner.get("/api/auth/session").json()["user"]["provider"] == "telegram"
        again = Actor(tc, "Owner").login_telegram(4242)
        assert again.user_id == owner.user_id
        assert stranger.get("/api/generations").json()["total"] == 0
    finally:
        tc.__exit__(None, None, None)


def test_without_owner_telegram_id_nobody_can_reach_the_legacy_data_in_production(tmp_path, fake):
    build_legacy(tmp_path / "data")
    tc = run_app(tmp_path, fake, app_env="production", cors_origins="https://studio.example")
    try:
        assert tc.post("/api/auth/dev", json={}).status_code == 404
        a = Actor(tc, "Ada").login_telegram(1)
        assert a.get("/api/generations").json()["total"] == 0
    finally:
        tc.__exit__(None, None, None)
