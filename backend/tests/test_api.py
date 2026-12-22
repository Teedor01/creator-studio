import io

from tests.conftest import BASE, KEY, MP4, png_bytes, wait_done


def upload(tc, data=None, name="a.png"):
    r = tc.post("/api/uploads", files={"file": (name, io.BytesIO(data or png_bytes()), "application/octet-stream")})
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_config_never_expose_key(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    body = client.get("/api/config/status").text
    assert KEY not in body and "tok123456" not in body
    assert client.get("/api/config/status").json()["configured"] is True


def test_connection_test_ok_and_bad_key(client, make_client, fake, tmp_path):
    r = client.post("/api/config/test").json()
    assert r["ok"] and len(r["checks"]) == 2
    bad = make_client()
    fake.valid_keys = {"some-other-key"}          # Crynux no longer recognises the stored key
    r = bad.post("/api/config/test").json()
    assert not r["ok"] and "Authentication failed" in r["message"] and "invalid api key" in r["message"] and "HTTP 401" in r["message"]


def test_models_use_live_catalog(client):
    m = client.get("/api/models").json()
    assert m["image"]["source"] == "live" and m["image"]["models"][0]["id"] == "Qwen/Qwen-Image-2.1"
    assert "t2i" in m["image"]["models"][0]["capabilities"]
    assert m["video"]["models"][0]["capabilities"] == ["t2v", "i2v"]


def test_unconfigured_returns_clear_error_and_documented_models(make_client):
    tc = make_client(configured=False)
    r = tc.post("/api/generations/images", json={"prompt": "x", "model": "m"})
    assert r.status_code == 503 and "not configured" in r.json()["error"]["message"]
    assert tc.get("/api/models").json()["image"]["source"] == "documented"


def test_image_generation_end_to_end(client, fake):
    r = client.post("/api/generations/images", json={"prompt": "a red cup", "model": "Qwen/Qwen-Image-2.1", "num_images": 2, "seed": 5, "client_request_id": "req-1"})
    assert r.status_code == 202, r.text
    gid = r.json()["id"]
    dup = client.post("/api/generations/images", json={"prompt": "a red cup", "model": "Qwen/Qwen-Image-2.1", "client_request_id": "req-1"})
    assert dup.json()["id"] == gid and fake.create_calls == 1  # duplicate protection

    g = wait_done(client, gid)
    assert g["status"] == "completed" and g["media_count"] == 2
    assert g["crynux_task_id"] == "task-1"
    sent = fake.tasks["task-1"]
    assert sent["body"]["task_type"] == 0 and isinstance(sent["body"]["task_args"], str)
    assert sent["args"]["task_config"]["seed"] == 5 and sent["body"]["min_vram"] == 24
    assert g["submitted"]["task_args"]["prompt"] == "a red cup"

    media = client.get(f"/api/generations/{gid}/media").json()
    assert len(media) == 2
    f = client.get(media[0]["url"])
    assert f.headers["content-type"] == "image/png" and f.content[:4] == b"\x89PNG"
    d = client.get(media[0]["download_url"])
    assert "attachment" in d.headers["content-disposition"]

    listing = client.get("/api/generations?kind=image&status=successful").json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == gid

    re = client.post(f"/api/generations/{gid}/regenerate", json={"same_seed": True}).json()
    assert re["source_generation_id"] == gid and re["params"]["request"]["seed"] == 5
    assert wait_done(client, re["id"])["status"] == "completed"

    assert client.delete(f"/api/generations/{gid}").status_code == 204
    assert client.get(f"/api/generations/{gid}").status_code == 404


def test_image_to_video_with_upload_and_before_after(client, fake):
    up = upload(client)
    assert up["width"] == 64 and up["kind"] == "image"
    r = client.post("/api/generations/image-to-video", json={
        "prompt": "slow push in", "model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
        "image": {"upload_id": up["id"]}, "duration_seconds": 2, "fps": 24,
    })
    assert r.status_code == 202, r.text
    g = wait_done(client, r.json()["id"])
    assert g["status"] == "completed" and g["mode"] == "i2v"
    args = fake.tasks["task-1"]["args"]
    assert args["image"].startswith("data:image/") and args["task_config"]["num_frames"] == 49
    assert fake.tasks["task-1"]["body"]["task_type"] == 3
    assert g["references"][0]["url"] == f"/api/uploads/{up['id']}/file"
    vid = client.get(g["media"][0]["url"])
    assert vid.content == MP4 and vid.headers["content-type"] == "video/mp4"
    assert g["submitted"]["task_args"]["image"].startswith("<image/")  # data URLs are not stored


def test_generated_image_can_feed_video(client):
    g1 = wait_done(client, client.post("/api/generations/images", json={"prompt": "p", "model": "Qwen/Qwen-Image-2.1"}).json()["id"])
    r = client.post("/api/generations/videos", json={"prompt": "animate", "model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "image": {"generation_id": g1["id"], "index": 0}})
    assert r.status_code == 202
    assert wait_done(client, r.json()["id"])["status"] == "completed"


def test_failed_job_reports_crynux_error(client, fake):
    fake.fail_with = "CUDA out of memory"
    g = wait_done(client, client.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"])
    assert g["status"] == "failed" and "CUDA out of memory" in g["error_message"] and g["media_count"] == 0


def test_insufficient_credits_is_human_readable(client, fake):
    fake.create_status = 402
    g = wait_done(client, client.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"])
    assert g["status"] == "failed" and g["error_code"] == "credits" and "credits" in g["error_message"]


def test_transient_status_errors_are_retried(client, fake):
    fake.status_flaky = 2
    g = wait_done(client, client.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"])
    assert g["status"] == "completed"


def test_validation_errors(client):
    r = client.post("/api/generations/videos", json={"model": "m"})
    assert r.status_code == 422 and "prompt" in r.json()["error"]["message"].lower()
    r = client.post("/api/generations/videos", json={"model": "m", "prompt": "p", "image": {"upload_id": "nope"}})
    assert r.status_code == 422
    r = client.post("/api/uploads", files={"file": ("x.png", io.BytesIO(b"not an image"), "image/png")})
    assert r.status_code == 422


def test_prompt_library_and_experiments(client):
    seeded = client.get("/api/prompts").json()
    assert len(seeded) >= 20 and len(client.get("/api/prompts/categories").json()) >= 10
    p = client.post("/api/prompts", json={"title": "Mine", "category": "Nature", "text": "a tree"}).json()
    dup = client.post(f"/api/prompts/{p['id']}/duplicate").json()
    assert dup["title"].endswith("(copy)")
    assert client.put(f"/api/prompts/{p['id']}", json={"title": "Mine 2", "category": "Nature", "text": "a tree"}).json()["title"] == "Mine 2"
    client.delete(f"/api/prompts/{dup['id']}")

    g = wait_done(client, client.post("/api/generations/images", json={"prompt": "p", "model": "m", "prompt_id": p["id"]}).json()["id"])
    exp = client.put(f"/api/generations/{g['id']}/experiment", json={"hypothesis": "does X help", "worked": "yes"}).json()
    assert exp["hypothesis"] == "does X help"
    assert client.get("/api/generations?experiments=true").json()["total"] == 1
    assert client.get(f"/api/generations/{g['id']}").json()["experiment"]["worked"] == "yes"


def test_settings_and_credits(client):
    s = client.put("/api/settings", json={"image_model": "Qwen/Qwen-Image-2.1", "queue_timeout": 600}).json()
    assert s["image_model"] == "Qwen/Qwen-Image-2.1" and s["queue_timeout"] == 600
    c = client.get("/api/credits").json()
    assert c["available"] is False and "local_usage" in c


def test_api_key_not_in_stored_data(client, tmp_path):
    wait_done(client, client.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"])
    blob = b"".join(p.read_bytes() for p in (tmp_path / "data").rglob("*") if p.is_file() and p.suffix in (".db", ".wal", ".png"))
    assert KEY.encode() not in blob


# ---- regression tests for defects found during end-to-end testing -------------------------------
def test_garbled_status_response_fails_fast_instead_of_polling_for_hours(client, fake):
    fake.garbled = True
    g = wait_done(client, client.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"], timeout=10)
    assert g["status"] == "failed" and g["error_code"] == "bad_response" and "could not understand" in g["error_message"]
    assert g["raw_status"]["note"] == "no status field"          # the raw payload is kept for diagnosis


def _restartable(tmp_path, fake, **kw):
    import httpx
    from app.config import Settings
    from app.main import create_app
    from fastapi.testclient import TestClient
    from tests.conftest import BASE
    settings = Settings(crynux_api_key=KEY, crynux_base_url=BASE, data_dir=tmp_path / "data", poll_interval=0.01,
                        poll_max_interval=0.02, retry_base_seconds=0.0, _env_file=None, **kw)
    tc = TestClient(create_app(settings, transport=httpx.MockTransport(fake.handler)), raise_server_exceptions=False)
    tc.__enter__()
    from tests.conftest import login
    login(tc)
    return tc


def test_in_flight_job_resumes_after_backend_restart(tmp_path, fake):
    fake.polls_until_done = 10_000                                 # never finishes during the first run
    a = _restartable(tmp_path, fake)
    gid = a.post("/api/generations/images", json={"prompt": "survive", "model": "m"}).json()["id"]
    for _ in range(100):
        if a.get(f"/api/generations/{gid}").json()["crynux_task_id"]:
            break
        import time; time.sleep(0.02)
    a.__exit__(None, None, None)                                   # backend stops mid-job
    fake.polls_until_done = 1
    b = _restartable(tmp_path, fake)                               # new process, same data directory
    try:
        g = wait_done(b, gid)
        assert g["status"] == "completed" and g["crynux_task_id"] == "task-1" and fake.create_calls == 1   # resumed, not resubmitted
    finally:
        b.__exit__(None, None, None)


def test_job_never_sent_to_crynux_is_failed_not_resubmitted_after_restart(tmp_path, fake):
    from app.db import make_engine, make_session_factory
    from app.models import Base, Generation
    a = _restartable(tmp_path, fake)
    from tests.conftest import owner_id
    sessions = a.app.state.ctx.sessions
    with sessions() as s:                                          # a job recorded but never sent (backend died in between)
        s.add(Generation(id="orphan", user_id=owner_id(a), kind="image", mode="t2i", prompt="p", model="m", status="pending",
                         params={"request": {"prompt": "p", "model": "m"}, "variant": {}}))
        s.commit()
    a.__exit__(None, None, None)
    b = _restartable(tmp_path, fake)
    try:
        g = b.get("/api/generations/orphan").json()
        assert g["status"] == "failed" and g["error_code"] == "interrupted" and "Regenerate" in g["error_message"]
        assert fake.create_calls == 0                              # never auto-resubmitted (could duplicate a paid task)
    finally:
        b.__exit__(None, None, None)
