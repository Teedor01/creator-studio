import io
import time

import pytest

from tests.conftest import BASE, BOT_TOKEN, KEY, make_settings, png_of_size, wait_done
from tests.helpers_multi import Actor

KEY_A, KEY_B = "key-of-alice-AAAAAAAAAAAA", "key-of-bob-BBBBBBBBBBBBBB"
IMG = {"prompt": "a cup", "model": "Qwen/Qwen-Image-2.1"}


@pytest.fixture
def world(make_client, fake):
    """Alice and Bob, each signed in through Telegram with their own, different Crynux key."""
    fake.valid_keys = {KEY_A, KEY_B}
    tc = make_client(configured=False, login=False, telegram_bot_token=BOT_TOKEN)
    a, b = Actor(tc, "Alice").login_telegram(1001), Actor(tc, "Bob").login_telegram(2002)
    for actor, key in ((a, KEY_A), (b, KEY_B)):
        assert actor.put("/api/credentials", json={"api_key": key, "base_url": BASE}).status_code == 200
    return tc, a, b, fake


def wait(actor, gid, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        g = actor.get(f"/api/generations/{gid}").json()
        if g.get("status") in ("completed", "failed"):
            return g
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def make_image(actor, **kw):
    r = actor.post("/api/generations/images", json={**IMG, **kw})
    assert r.status_code == 202, r.text
    return wait(actor, r.json()["id"])


def upload(actor, data=None):
    r = actor.post("/api/uploads", files={"file": ("a.png", io.BytesIO(data or png_of_size(500)), "image/png")})
    assert r.status_code == 201, r.text
    return r.json()


# ---- identity ----------------------------------------------------------------------------------------------
def test_each_user_has_a_distinct_internal_id_and_telegram_id(world):
    tc, a, b, _ = world
    assert a.user_id != b.user_id
    assert a.get("/api/auth/session").json()["user"]["id"] == a.user_id
    assert b.get("/api/auth/session").json()["user"]["id"] == b.user_id
    again = Actor(tc, "Alice").login_telegram(1001)               # same Telegram user signs in again: same account
    assert again.user_id == a.user_id


# ---- jobs, history, gallery, media -----------------------------------------------------------------------------
def test_user_cannot_read_list_or_download_another_users_creations(world):
    tc, a, b, _ = world
    ga = make_image(a)
    assert ga["status"] == "completed"
    for path in (f"/api/generations/{ga['id']}", f"/api/generations/{ga['id']}/media", f"/api/generations/{ga['id']}/media/0/file",
                 f"/api/generations/{ga['id']}/media/0/file?download=1"):
        r = b.get(path)
        assert r.status_code == 404, (path, r.text)
        assert ga["prompt"] not in r.text and "task-" not in r.text
        assert a.get(path).status_code == 200                       # the owner still can
    assert b.get("/api/generations").json() == {"total": 0, "items": []}
    assert [i["id"] for i in a.get("/api/generations").json()["items"]] == [ga["id"]]
    assert b.get("/api/generations?status=active").json()["total"] == 0
    assert b.get("/api/generations?q=cup").json()["total"] == 0


def test_user_cannot_change_cancel_or_delete_another_users_job(world):
    tc, a, b, fake = world
    fake.polls_until_done = 10_000
    gid = a.post("/api/generations/images", json=IMG).json()["id"]
    for _ in range(200):
        if a.get(f"/api/generations/{gid}").json()["crynux_task_id"]:
            break
        time.sleep(0.02)
    assert b.post(f"/api/generations/{gid}/cancel").status_code == 404
    assert b.delete(f"/api/generations/{gid}").status_code == 404
    assert b.post(f"/api/generations/{gid}/regenerate", json={}).status_code == 404
    assert b.put(f"/api/generations/{gid}/experiment", json={"hypothesis": "x"}).status_code == 404
    assert b.delete(f"/api/generations/{gid}/experiment").status_code == 204          # no-op, deletes nothing of Alice's
    still = a.get(f"/api/generations/{gid}").json()
    assert still["status"] in ("queued", "processing") and not still["error_code"]      # untouched, still running
    assert a.post(f"/api/generations/{gid}/cancel").status_code == 200                  # the owner can
    assert a.get(f"/api/generations/{gid}").json()["error_code"] == "cancelled"


def test_experiment_notes_are_private(world):
    tc, a, b, _ = world
    ga, gb = make_image(a), make_image(b)
    assert a.put(f"/api/generations/{ga['id']}/experiment", json={"hypothesis": "alice-secret-idea"}).status_code == 200
    assert b.get("/api/generations?experiments=true").json()["total"] == 0
    assert "alice-secret-idea" not in b.get(f"/api/generations/{gb['id']}").text + b.get("/api/generations").text
    assert b.delete(f"/api/generations/{ga['id']}/experiment").status_code == 204
    assert a.get(f"/api/generations/{ga['id']}").json()["experiment"]["hypothesis"] == "alice-secret-idea"


def test_same_client_request_id_is_per_user_and_reveals_nothing(world):
    tc, a, b, fake = world
    ra = a.post("/api/generations/images", json={**IMG, "client_request_id": "shared-id"})
    rb = b.post("/api/generations/images", json={**IMG, "client_request_id": "shared-id"})
    assert ra.status_code == rb.status_code == 202 and ra.json()["id"] != rb.json()["id"]
    wait(a, ra.json()["id"]); wait(b, rb.json()["id"])
    assert fake.create_calls == 2 and sorted(fake.create_keys) == sorted([KEY_A, KEY_B])
    dup = a.post("/api/generations/images", json={**IMG, "client_request_id": "shared-id"}).json()
    assert dup["id"] == ra.json()["id"] and fake.create_calls == 2                        # idempotent for the same user only


# ---- uploads / reference media ------------------------------------------------------------------------------------------
def test_uploads_are_private(world):
    tc, a, b, _ = world
    up = upload(a)
    assert a.get(up["url"]).status_code == 200
    assert b.get(up["url"]).status_code == 404
    assert b.delete(f"/api/uploads/{up['id']}").status_code == 204                  # silently does nothing to Alice's file
    assert a.get(up["url"]).status_code == 200


def test_user_cannot_use_another_users_upload_or_creation_as_a_reference(world):
    tc, a, b, fake = world
    up, ga = upload(a), make_image(a)
    before = fake.create_calls
    r = b.post("/api/generations/images", json={**IMG, "references": [{"upload_id": up["id"]}]})
    assert r.status_code == 422 and "not found" in r.json()["error"]["message"]
    r = b.post("/api/generations/images", json={**IMG, "references": [{"generation_id": ga["id"], "index": 0}]})
    assert r.status_code == 422
    r = b.post("/api/generations/image-to-video", json={"model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "prompt": "p", "image": {"upload_id": up["id"]}})
    assert r.status_code == 422
    r = b.post("/api/generations/videos", json={"model": "m", "prompt": "p", "references": [{"type": "image", "media": {"upload_id": up["id"]}}]})
    assert r.status_code == 422
    assert fake.create_calls == before                                                    # nothing was sent to Crynux for Bob


def test_the_job_layer_also_refuses_cross_user_references(world, monkeypatch):
    """Even if the request-time check were bypassed, the worker only reads the job owner's files."""
    tc, a, b, fake = world
    up = upload(a)
    from app.services.generations import GenerationService
    monkeypatch.setattr(GenerationService, "_check_ref", lambda *x, **k: None)
    r = b.post("/api/generations/images", json={**IMG, "references": [{"upload_id": up["id"]}]})
    g = wait(b, r.json()["id"])
    assert g["status"] == "failed" and g["error_info"]["stage"] == "input" and fake.create_calls == 0


def test_another_users_linked_prompt_is_refused(world):
    tc, a, b, _ = world
    pid = a.get("/api/prompts").json()[0]["id"]
    r = b.post("/api/generations/images", json={**IMG, "prompt_id": pid})
    assert r.status_code == 422 and r.json()["error"]["field"] == "prompt_id"


# ---- settings, prompts, credentials ---------------------------------------------------------------------------------------
def test_settings_are_per_user(world):
    tc, a, b, _ = world
    assert a.put("/api/settings", json={"queue_timeout": 111, "image_model": "alice-model"}).json()["queue_timeout"] == 111
    s = b.get("/api/settings").json()
    assert s["queue_timeout"] != 111 and s["image_model"] is None
    assert b.put("/api/settings", json={"queue_timeout": 222}).json()["queue_timeout"] == 222
    assert a.get("/api/settings").json()["queue_timeout"] == 111 and a.get("/api/settings").json()["image_model"] == "alice-model"


def test_prompt_library_is_per_user(world):
    tc, a, b, _ = world
    mine = a.post("/api/prompts", json={"title": "alice private", "text": "alice-only text"}).json()
    assert "alice-only text" not in b.get("/api/prompts").text and "alice-only text" not in b.get("/api/prompts?q=alice").text
    assert b.put(f"/api/prompts/{mine['id']}", json={"title": "hijack", "text": "x"}).status_code == 404
    assert b.post(f"/api/prompts/{mine['id']}/duplicate").status_code == 404
    assert b.delete(f"/api/prompts/{mine['id']}").status_code == 204
    assert any(p["id"] == mine["id"] and p["title"] == "alice private" for p in a.get("/api/prompts").json())
    ex = [p for p in b.get("/api/prompts").json() if p["is_example"]]
    assert ex and b.delete(f"/api/prompts/{ex[0]['id']}").status_code == 204             # Bob deleting an example...
    assert any(p["is_example"] for p in a.get("/api/prompts").json()) and len([p for p in a.get("/api/prompts").json() if p["is_example"]]) == len(ex)   # ...does not touch Alice's


def test_credential_status_is_per_user_and_removing_one_does_not_affect_the_other(world):
    tc, a, b, fake = world
    assert a.delete("/api/credentials").status_code == 204
    assert a.get("/api/credentials").json()["status"] == "not_connected" and b.get("/api/credentials").json()["status"] == "connected"
    r = a.post("/api/generations/images", json=IMG)
    assert r.status_code == 503
    assert make_image(b)["status"] == "completed"
    assert a.get("/api/config/status").json()["configured"] is False and b.get("/api/config/status").json()["configured"] is True


def test_user_without_a_key_cannot_borrow_anyone_elses(world):
    tc, a, b, fake = world
    c = Actor(tc, "Carol").login_telegram(3003)
    assert c.get("/api/credentials").json()["status"] == "not_connected"
    r = c.post("/api/generations/images", json=IMG)
    assert r.status_code == 503 and r.json()["error"]["code"] == "not_configured"
    assert fake.create_calls == 0
    cat = c.get("/api/models").json()
    assert cat["image"]["source"] == "documented" and cat["image"]["error"]["code"] == "not_configured"      # no live catalog from Alice's key


def test_model_catalogs_are_cached_per_user(world):
    """Alice's live catalog is cached; neither Bob (whose key Crynux now rejects) nor Carol (no key) may be served from it."""
    tc, a, b, fake = world
    assert a.get("/api/models").json()["image"]["source"] == "live"                      # cached for Alice
    fake.valid_keys = {KEY_A}
    bob = b.get("/api/models").json()["image"]                                             # no refresh: a shared cache would hand him Alice's entry
    assert bob["source"] == "documented" and bob["error"]["upstream_status"] == 401
    carol = Actor(tc, "Carol").login_telegram(3003).get("/api/models").json()["image"]
    assert carol["source"] == "documented" and carol["error"]["code"] == "not_configured"
    assert a.get("/api/models").json()["image"]["source"] == "live"


# ---- which key is used ------------------------------------------------------------------------------------------------------------
def test_each_job_is_submitted_polled_and_downloaded_with_its_owners_key(world):
    """The fake hides a task from any key but the one that created it, so a worker using the wrong key would fail."""
    tc, a, b, fake = world
    ids = {}
    for _ in range(3):
        for name, actor in (("a", a), ("b", b)):
            ids.setdefault(name, []).append(actor.post("/api/generations/images", json={**IMG, "num_images": 2}).json()["id"])
    for name, actor in (("a", a), ("b", b)):
        for gid in ids[name]:
            g = wait(actor, gid)
            assert g["status"] == "completed" and g["media_count"] == 2
    keys = fake.create_keys
    assert keys.count(KEY_A) == 3 and keys.count(KEY_B) == 3
    for tid, task in fake.tasks.items():
        assert task["key"] in (KEY_A, KEY_B)
    owners = {gid: "a" for gid in ids["a"]} | {gid: "b" for gid in ids["b"]}
    for gid, who in owners.items():
        task = fake.tasks[(a if who == "a" else b).get(f"/api/generations/{gid}").json()["crynux_task_id"]]
        assert task["key"] == (KEY_A if who == "a" else KEY_B)


def test_user_a_cannot_cause_user_b_credentials_to_be_used(world):
    tc, a, b, fake = world
    assert a.post("/api/generations/images", json={**IMG, "client_request_id": "x"}).status_code == 202
    for p in ("key", "api_key", "user_id", "credential"):
        r = a.post("/api/generations/images", json={**IMG, p: KEY_B, "user_id": b.user_id})
        wait(a, r.json()["id"])
    assert set(fake.create_keys) == {KEY_A}


def test_a_stolen_job_id_in_the_url_does_not_help(world):
    tc, a, b, _ = world
    ga = make_image(a)
    gb = make_image(b)
    r = b.get(f"/api/generations/{ga['id']}")
    assert r.status_code == 404 and r.json() == {"error": {"code": "not_found", "category": "validation_error", "message": "Creation not found.", "status": 404}}
    missing = b.get("/api/generations/doesnotexist0000000000000000000")
    assert missing.status_code == 404 and missing.json() == r.json()                       # indistinguishable: no existence oracle


def test_anonymous_cannot_fetch_media_or_uploads(world):
    tc, a, b, _ = world
    ga, up = make_image(a), upload(a)
    tc.cookies.clear()
    tc.headers.pop("X-CSRF-Token", None)
    assert tc.get(f"/api/generations/{ga['id']}/media/0/file").status_code == 401
    assert tc.get(up["url"]).status_code == 401


def test_delete_removes_only_the_owners_files(world, tmp_path):
    tc, a, b, _ = world
    ga, gb = make_image(a), make_image(b)
    assert b.delete(f"/api/generations/{ga['id']}").status_code == 404
    assert (tmp_path / "data" / "media" / ga["id"]).exists()
    assert a.delete(f"/api/generations/{ga['id']}").status_code == 204
    assert not (tmp_path / "data" / "media" / ga["id"]).exists() and (tmp_path / "data" / "media" / gb["id"]).exists()


def test_credits_counts_only_the_users_own_jobs(world):
    tc, a, b, _ = world
    make_image(a); make_image(a); make_image(b)
    assert a.get("/api/credits").json()["local_usage"]["images_total"] == 2
    assert b.get("/api/credits").json()["local_usage"]["images_total"] == 1
