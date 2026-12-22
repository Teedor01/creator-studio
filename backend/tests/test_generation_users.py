import re
import time
from pathlib import Path

import pytest

import app as app_pkg
from tests.conftest import BASE, KEY, owner_id, wait_done
from tests.test_upload_limit import _workflows, inject_upload

OWN_KEY = "the-owners-own-key-ZZZZZZZZZZ"
APP_DIR = Path(app_pkg.__file__).parent


# ---- static guarantees: no generation path can bypass the credential service ------------------------------------------
def sources():
    return {p: p.read_text() for p in APP_DIR.rglob("*.py")}


def test_only_the_credential_service_creates_crynux_clients():
    offenders = [str(p.relative_to(APP_DIR)) for p, t in sources().items() if re.search(r"(?<![A-Za-z_])CrynuxClient\(", t) and "CrynuxClient(" not in t.split("class CrynuxClient")[0] and p.name not in ("credentials.py", "client.py")]
    assert offenders == []
    assert len(re.findall(r"CrynuxClient\(", (APP_DIR / "services" / "credentials.py").read_text())) == 1


def test_the_environment_key_is_read_only_by_the_development_seed():
    users = {str(p.relative_to(APP_DIR)) for p, t in sources().items() if re.search(r"crynux_api_key|legacy_seed|CRYNUX_API_KEY", t)}
    assert users <= {"config.py", "main.py", "errors.py", "crynux/client.py"}
    main = (APP_DIR / "main.py").read_text()
    assert main.count("legacy_seed") == 1 and "dev_auth_allowed" in main.split("legacy_seed")[1][:80]
    assert "legacy_seed" not in (APP_DIR / "services" / "jobs.py").read_text() + (APP_DIR / "crynux" / "catalog.py").read_text()


def test_job_manager_and_catalog_hold_no_client_or_key():
    from app.services.jobs import JobManager
    from app.crynux.catalog import Catalog
    for cls in (JobManager, Catalog):
        init_src = cls.__init__.__code__.co_varnames
        assert "client" not in init_src and "api_key" not in init_src


# ---- every mode, with the key the user connected (not the environment key) ---------------------------------------------------
@pytest.mark.parametrize("name", list(_workflows()))
def test_every_generation_workflow_uses_the_users_own_key(make_client, fake, name):
    fake.valid_keys = {KEY, OWN_KEY}
    tc = make_client()                                                  # the environment key was seeded for the local owner...
    assert tc.put("/api/credentials", json={"api_key": OWN_KEY, "base_url": BASE}).status_code == 200   # ...who then connects their own
    path, body, _ = _workflows()[name](tc, inject_upload(tc, 800))
    r = tc.post(path, json=body)
    assert r.status_code == 202, r.text
    g = wait_done(tc, r.json()["id"])
    assert g["status"] == "completed"
    assert fake.create_keys == [OWN_KEY] and KEY not in fake.create_keys
    assert fake.tasks["task-1"]["key"] == OWN_KEY


def test_plain_image_and_text_to_video_use_the_users_key(make_client, fake):
    fake.valid_keys = {OWN_KEY}
    tc = make_client(configured=False)
    assert tc.put("/api/credentials", json={"api_key": OWN_KEY, "base_url": BASE}).status_code == 200
    for path, body in (("/api/generations/images", {"prompt": "p", "model": "m"}), ("/api/generations/videos", {"prompt": "p", "model": "m"})):
        g = wait_done(tc, tc.post(path, json=body).json()["id"])
        assert g["status"] == "completed" and g["kind"] in ("image", "video")
    first = tc.get("/api/generations").json()["items"][0]["id"]
    assert tc.post(f"/api/generations/{first}/regenerate", json={}).status_code == 202       # regeneration also resolves the owner's key
    time.sleep(0.3)
    assert set(fake.create_keys) == {OWN_KEY} and len(fake.create_keys) == 3


def test_ownership_is_recorded_on_every_job_and_media_row(make_client, fake, tmp_path):
    import sqlite3
    tc = make_client()
    wait_done(tc, tc.post("/api/generations/images", json={"prompt": "p", "model": "m", "num_images": 2}).json()["id"])
    uid = owner_id(tc)
    con = sqlite3.connect(tmp_path / "data" / "studio.db")
    for table in ("generations", "media"):
        assert con.execute(f"select count(*), count(distinct user_id), min(user_id) from {table}").fetchone() == (con.execute(f"select count(*) from {table}").fetchone()[0], 1, uid)
    assert con.execute("select count(*) from generations where user_id is null").fetchone()[0] == 0


# ---- errors: visible and actionable, never leaking -------------------------------------------------------------------------------------
def test_crynux_errors_stay_visible_and_actionable_for_a_byok_user(make_client, fake):
    tc = make_client()
    fake.create_error = (402, {"error": {"message": "insufficient credits on your account"}})
    g = wait_done(tc, tc.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"])
    assert g["status"] == "failed" and g["error_code"] == "credits" and "insufficient credits" in g["error_message"] and g["error_info"]["hint"]
    assert g["error_info"]["upstream_status"] == 402


def test_a_failure_whose_body_contains_the_key_is_scrubbed_everywhere(make_client, fake, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    tc = make_client()
    fake.create_error = (500, {"error": {"message": f"upstream blew up while handling Authorization: Bearer {KEY} for {BASE}"}})
    g = wait_done(tc, tc.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"])
    dump = str(g) + caplog.text + tc.get(f"/api/generations/{g['id']}").text
    assert g["status"] == "failed" and KEY not in dump and "tok123456" not in dump


# ---- at most one paid submission ----------------------------------------------------------------------------------------------------------
def test_a_job_can_be_claimed_for_submission_only_once(make_client):
    from app.models import Generation
    tc = make_client()
    ctx = tc.app.state.ctx
    with ctx.sessions() as s:
        s.add(Generation(id="claimme", user_id=owner_id(tc), kind="image", mode="t2i", prompt="p", model="m", status="pending", params={}))
        s.commit()
    assert ctx.jobs._claim("claimme") is True
    assert ctx.jobs._claim("claimme") is False and ctx.jobs._claim("claimme") is False


def test_a_job_whose_submission_may_have_left_is_never_resent_after_a_restart(tmp_path, fake):
    from app.models import Generation, utcnow
    from tests.test_api import _restartable
    a = _restartable(tmp_path, fake)
    uid = owner_id(a)
    with a.app.state.ctx.sessions() as s:                            # claimed (request may have gone out) but no task id was stored
        s.add(Generation(id="inflight", user_id=uid, kind="image", mode="t2i", prompt="p", model="m", status="pending", phase="pending",
                         submit_claimed_at=utcnow(), params={"request": {"prompt": "p", "model": "m"}, "variant": {}}))
        s.commit()
    a.__exit__(None, None, None)
    b = _restartable(tmp_path, fake)
    try:
        g = b.get("/api/generations/inflight").json()
        assert g["status"] == "failed" and g["error_code"] == "interrupted" and "may or may not" in g["error_message"] and "dashboard" in g["error_message"]
        assert fake.create_calls == 0
    finally:
        b.__exit__(None, None, None)


def test_double_kick_submits_once(make_client, fake):
    fake.polls_until_done = 3
    tc = make_client()
    ctx = tc.app.state.ctx
    gid = tc.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"]
    for _ in range(5):
        ctx.jobs.kick(gid)
    wait_done(tc, gid)
    assert fake.create_calls == 1


def test_cancel_stops_tracking_and_is_honest_about_billing(make_client, fake):
    fake.polls_until_done = 10_000
    tc = make_client()
    gid = tc.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"]
    for _ in range(200):
        if tc.get(f"/api/generations/{gid}").json()["crynux_task_id"]:
            break
        time.sleep(0.02)
    r = tc.post(f"/api/generations/{gid}/cancel")
    g = r.json()
    assert r.status_code == 200 and g["status"] == "failed" and g["error_code"] == "cancelled" and "may still run" in g["error_message"]
    polls_then = fake.tasks["task-1"]["polls"]
    time.sleep(0.2)
    assert fake.tasks["task-1"]["polls"] <= polls_then + 1               # polling stopped
    assert tc.post(f"/api/generations/{gid}/cancel").status_code == 200   # idempotent
