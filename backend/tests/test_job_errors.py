import time

import httpx
import pytest

from tests.conftest import KEY, wait_done


def submit(tc, **kw):
    r = tc.post("/api/generations/images", json={"prompt": "p", "model": "m", **kw})
    assert r.status_code == 202, r.text
    return r.json()["id"]


def test_crynux_validation_error_is_shown_as_it_was_returned(client, fake):
    fake.create_error = (400, {"error": {"message": "task_config.height (464) must be divisible by 32."}})
    g = wait_done(client, submit(client))
    assert g["status"] == "failed" and g["media_count"] == 0
    assert g["error_message"] == "Image generation failed: task_config.height (464) must be divisible by 32."
    info = g["error_info"]
    assert (info["category"], info["stage"], info["upstream_status"]) == ("validation_error", "submit", 400)
    assert info["upstream_message"] == "task_config.height (464) must be divisible by 32."
    assert "divisible by 32" in info["details"]["body"] and "multiples of 32" in info["hint"]


def test_video_jobs_name_the_operation(client, fake):
    fake.create_error = (400, {"detail": "image: not a valid image"})
    r = client.post("/api/generations/videos", json={"prompt": "p", "model": "m"})
    g = wait_done(client, r.json()["id"])
    assert g["error_message"] == "Video generation failed: image: not a valid image"


def test_authentication_error_on_submit(client, fake):
    fake.create_error = (401, {"error": {"message": "invalid api key"}})
    g = wait_done(client, submit(client))
    assert g["error_message"].startswith("Authentication failed: check your Crynux API configuration.")
    assert "invalid api key" in g["error_message"] and g["error_info"]["upstream_status"] == 401
    assert g["error_code"] == "auth" and "Settings" in g["error_info"]["hint"]   # BYOK: users fix their key in Settings, not in .env


def test_server_error_on_submit(client, fake):
    fake.create_error = (500, {"error": {"message": "database is on fire"}})
    g = wait_done(client, submit(client))
    assert g["error_message"] == "Crynux server error (HTTP 500 Internal Server Error): database is on fire"
    assert g["error_info"]["category"] == "api_error" and fake.create_calls == 1       # not retried


@pytest.mark.parametrize("body,needle", [("<html><title>502 Bad Gateway</title></html>", "HTML error page: 502 Bad Gateway"), ("", "no error message"), ("plain words", "plain words")])
def test_unexpected_error_formats_on_submit(client, fake, body, needle):
    fake.create_error = (502, body)
    g = wait_done(client, submit(client))
    assert g["status"] == "failed" and needle in g["error_message"] and "HTTP 502" in g["error_message"]


def test_unexpected_success_response_on_submit(client, fake):
    fake.create_error = (200, {"data": {"unexpected": True}})
    g = wait_done(client, submit(client))
    assert g["error_code"] == "bad_response" and "no task id was returned" in g["error_message"] and "unexpected" in g["error_message"]


def test_network_failure_on_submit(client, fake):
    fake.create_raise = httpx.ConnectError("Name or service not known")
    g = wait_done(client, submit(client))
    assert g["error_info"]["category"] == "network_error" and g["error_info"]["stage"] == "submit"
    assert "Name or service not known" in g["error_message"] and "Check your internet connection" in g["error_message"]   # BYOK: no CRYNUX_BASE_URL to tell users about


def test_timeout_on_submit(client, fake):
    fake.create_raise = httpx.ReadTimeout("no answer")
    g = wait_done(client, submit(client))
    assert g["error_info"]["category"] == "timeout"
    assert g["error_message"].startswith("Request timed out: the generation service did not respond in time")
    assert fake.create_calls == 1


def test_polling_failure_after_a_successful_submission(make_client, fake):
    tc = make_client(poll_max_consecutive_errors=3)
    fake.status_error = (500, {"error": {"message": "status backend down"}})
    g = wait_done(tc, submit(tc), timeout=15)
    assert g["status"] == "failed" and g["crynux_task_id"] == "task-1"            # submission had succeeded
    assert g["error_message"].startswith("Image generation failed: lost contact with Crynux while checking the task status (3 failed checks in a row).")
    assert "status backend down" in g["error_message"] and "HTTP 500" in g["error_message"]
    info = g["error_info"]
    assert (info["stage"], info["upstream_status"], info["attempts"], info["task_id"]) == ("poll", 500, 3, "task-1")
    assert g["media_count"] == 0


def test_a_failing_status_check_is_visible_while_still_retrying_and_clears_on_recovery(make_client, fake):
    tc = make_client(poll_max_consecutive_errors=200)
    fake.status_error = (503, "upstream busy")
    gid = submit(tc)
    warn = None
    for _ in range(100):
        g = tc.get(f"/api/generations/{gid}").json()
        if g["error_info"] and g["error_info"].get("transient"):
            warn = g
            break
        time.sleep(0.05)
    assert warn and warn["status"] in ("queued", "processing")                      # still running, not failed
    assert "upstream busy" in warn["error_info"]["message"] and warn["error_info"]["upstream_status"] == 503
    fake.status_error = None
    done = wait_done(tc, gid)
    assert done["status"] == "completed" and done["error_info"] is None and done["error_message"] is None


def test_polling_a_task_crynux_does_not_know_fails_immediately(client, fake):
    fake.status_error = (404, {"error": {"message": "task not found"}})
    g = wait_done(client, submit(client))
    assert g["status"] == "failed" and "while checking the task status" in g["error_message"] and "task not found" in g["error_message"]
    assert g["error_info"]["upstream_status"] == 404


def test_task_that_fails_on_crynux_keeps_its_reason(client, fake):
    fake.fail_with = "CUDA out of memory: tried to allocate 2.00 GiB"
    g = wait_done(client, submit(client))
    assert g["status"] == "failed" and g["media_count"] == 0                          # a failed task is never completed
    assert g["error_message"] == "Image generation failed: CUDA out of memory: tried to allocate 2.00 GiB"
    assert (g["error_info"]["stage"], g["error_info"]["upstream_message"]) == ("generation", "CUDA out of memory: tried to allocate 2.00 GiB")


def test_failed_task_without_a_message_says_so(client, fake):
    fake.fail_with = ""
    g = wait_done(client, submit(client))
    assert g["status"] == "failed" and "gave no error message" in g["error_message"]


def test_download_failure_after_success(client, fake):
    fake.download_error = (404, {"error": {"message": "result expired"}})
    g = wait_done(client, submit(client))
    assert g["status"] == "failed" and g["media_count"] == 0
    assert "could not be downloaded" in g["error_message"] and "result expired" in g["error_message"] and "HTTP 404" in g["error_message"]
    assert g["error_info"]["stage"] == "download"


def test_invalid_result_file_is_reported_with_its_size(client, fake, monkeypatch):
    fake.download_error = None
    from app.services import media
    monkeypatch.setattr(media, "validate_image_result", lambda data: (_ for _ in ()).throw(media.MediaValidationError("The downloaded image is not valid: That file is not a valid image.")))
    g = wait_done(client, submit(client))
    assert g["status"] == "failed" and "not usable" in g["error_message"] and "bytes)" in g["error_message"] and g["error_info"]["stage"] == "validate"


def test_internal_errors_are_distinguished_and_traceable(client, monkeypatch):
    from app.services.jobs import JobManager
    monkeypatch.setattr(JobManager, "_build", lambda self, g: (_ for _ in ()).throw(RuntimeError("builder blew up")))
    g = wait_done(client, submit(client))
    assert g["error_info"]["category"] == "internal_error" and g["error_code"] == "internal_error"
    assert "RuntimeError: builder blew up" in g["error_message"] and "Error id" in g["error_message"]
    assert g["error_info"]["error_id"] in g["error_message"] and "Traceback" not in g["error_message"]


def test_the_original_error_survives_in_history_and_after_a_restart(tmp_path, fake):
    from tests.test_api import _restartable
    a = _restartable(tmp_path, fake)
    fake.create_error = (400, {"error": {"message": "task_config.height (464) must be divisible by 32."}})
    gid = a.post("/api/generations/images", json={"prompt": "history", "model": "m"}).json()["id"]
    first = wait_done(a, gid)
    listing = a.get("/api/generations?status=failed").json()["items"]
    assert listing[0]["error_message"] == first["error_message"] and listing[0]["error_info"]["upstream_status"] == 400    # history shows it
    a.__exit__(None, None, None)
    b = _restartable(tmp_path, fake)
    try:
        again = b.get(f"/api/generations/{gid}").json()
        assert again["status"] == "failed"
        assert again["error_message"] == "Image generation failed: task_config.height (464) must be divisible by 32."
        assert again["error_info"] == first["error_info"]
    finally:
        b.__exit__(None, None, None)


def test_a_database_from_before_error_info_existed_is_upgraded_not_lost(tmp_path):
    import sqlite3
    from app.config import Settings
    from app.main import create_app
    from fastapi.testclient import TestClient
    db = tmp_path / "data" / "studio.db"
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE generations (id VARCHAR(32) PRIMARY KEY, client_request_id VARCHAR(64), kind VARCHAR(10), mode VARCHAR(20), prompt TEXT, negative_prompt TEXT, model VARCHAR(255), status VARCHAR(16), phase VARCHAR(32), crynux_task_id VARCHAR(128), params JSON, submitted JSON, raw_status JSON, error_code VARCHAR(40), error_message TEXT, source_generation_id VARCHAR(32), prompt_id VARCHAR(32), media_count INTEGER, created_at DATETIME, submitted_at DATETIME, completed_at DATETIME, last_polled_at DATETIME)")
    con.execute("INSERT INTO generations (id, kind, mode, prompt, model, status, error_message, media_count, created_at, params) VALUES ('old1','image','t2i','from the past','m','failed','an old failure',0,'2026-01-01 00:00:00','{}')")
    con.commit(); con.close()
    st = Settings(crynux_api_key=KEY, crynux_base_url="https://x/api/t/v1", data_dir=tmp_path / "data", _env_file=None)
    with TestClient(create_app(st)) as tc:
        from tests.conftest import login
        login(tc)                                   # the pre-multi-user records belong to the legacy owner, i.e. the local owner account
        g = tc.get("/api/generations/old1").json()
        assert g["prompt"] == "from the past" and g["error_message"] == "an old failure" and g["error_info"] is None


# ---- the studio's own API: one envelope, specific text, no stack traces ----------------------
def test_validation_errors_name_the_field_and_the_value(client):
    r = client.post("/api/generations/images", json={"prompt": "x", "model": "m", "width": 5000})
    e = r.json()["error"]
    assert r.status_code == 422 and e["category"] == "validation_error" and e["field"] == "width"
    assert "width" in e["message"] and "5000" in e["message"] and "3840" in e["message"]


def test_studio_validation_problem_envelope(client):
    r = client.post("/api/generations/videos", json={"model": "m"})
    e = r.json()["error"]
    assert r.status_code == 422 and e["category"] == "validation_error" and "prompt or at least one reference file" in e["message"] and e["hint"]


def test_unexpected_exceptions_become_internal_errors_without_a_traceback(client, monkeypatch):
    async def boom(*a, **k): raise RuntimeError("catalog exploded")
    monkeypatch.setattr(client.app.state.ctx.catalog, "get", boom)
    r = client.get("/api/models")
    e = r.json()["error"]
    assert r.status_code == 500 and e["category"] == "internal_error" and "RuntimeError: catalog exploded" in e["message"]
    assert e["details"]["error_id"] in e["message"] and "Traceback" not in r.text and KEY not in r.text


def test_connection_test_reports_status_message_and_details(make_client, fake):
    tc = make_client()
    fake.valid_keys = {"some-other-key"}          # Crynux no longer recognises the stored key
    r = tc.post("/api/config/test").json()
    assert r["ok"] is False and r["error"]["upstream_status"] == 401 and r["error"]["category"] == "api_error"
    assert "invalid api key" in r["error"]["upstream_message"] and r["checks"][0]["error"]["hint"]


def test_crynux_errors_from_studio_endpoints_keep_status_and_details(make_client, fake):
    tc = make_client()
    tc.app.state.ctx.catalog._cache.clear()
    fake.create_error = None
    fake.valid_keys = {"some-other-key"}          # Crynux no longer recognises the stored key
    r = tc.get("/api/models?refresh=true").json()
    assert r["image"]["source"] == "documented"                                    # fallback used...
    err = r["image"]["error"]
    assert err["upstream_status"] == 401 and "Authentication failed" in err["message"] and "invalid api key" in err["upstream_message"]   # ...but the reason is kept
