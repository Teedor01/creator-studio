import io
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import login, png_bytes, wait_done
from tests.mock_crynux import server as mock


@pytest.fixture(scope="module")
def mock_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(mock.app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True); t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/api/{mock.TOKEN}/v1"
    srv.should_exit = True; t.join(5)


@pytest.fixture
def studio(tmp_path, mock_url):
    mock.S.reset()
    mock.S.cfg.update(queue_seconds=0.1, run_seconds=0.2)
    made = []

    def _make(key=mock.KEY, url=None):
        st = Settings(crynux_api_key=key, crynux_base_url=url or mock_url, data_dir=tmp_path / "data", poll_interval=0.05,
                      poll_max_interval=0.1, retry_base_seconds=0.01, _env_file=None)
        tc = TestClient(create_app(st)); tc.__enter__(); made.append(tc); login(tc); return tc
    yield _make
    for tc in made:
        tc.__exit__(None, None, None)


def gen(tc, path, **body):
    r = tc.post(f"/api/generations/{path}", json=body)
    assert r.status_code == 202, r.text
    return wait_done(tc, r.json()["id"], timeout=30)


def test_connection_and_live_catalog(studio):
    tc = studio()
    assert tc.post("/api/config/test").json()["ok"] is True
    m = tc.get("/api/models?refresh=true").json()
    assert m["image"]["source"] == "live" and {x["id"] for x in m["video"]["models"]} >= {"Lightricks/LTX-Video-0.9.8"}
    qwen = next(x for x in m["image"]["models"] if x["id"] == "Qwen/Qwen-Image-2.1")
    assert [v["min_vram"] for v in qwen["variants"]] == [24, 48]


def test_image_generation_over_http_validates_against_mock_rules(studio):
    g = gen(studio(), "images", prompt="http image", model="Qwen/Qwen-Image-2.1", width=1536, height=864, num_images=2, negative_prompt="blur")
    assert g["status"] == "completed" and g["media_count"] == 2
    assert studio().get(g["media"][0]["url"]).content[:4] == b"\x89PNG"


def test_oversized_reference_image_never_reaches_crynux(studio):
    from tests.conftest import png_of_size
    tc = studio()
    r = tc.post("/api/uploads", files={"file": ("big.png", png_of_size(1001), "image/png")})
    assert r.status_code == 413 and r.json()["error"]["code"] == "image_too_large"
    assert mock.S.create_attempts == 0 and mock.S.oversize_rejected == 0 and not mock.S.tasks


def test_image_of_exactly_the_limit_goes_through_untouched(studio):
    from tests.conftest import png_of_size
    tc = studio()
    data = png_of_size(1000)
    up = tc.post("/api/uploads", files={"file": ("edge.png", data, "image/png")}).json()
    assert up["size_bytes"] == 1000
    g = gen(tc, "images", prompt="edge", model="Qwen/Qwen-Image-2.1", references=[{"upload_id": up["id"]}])
    assert g["status"] == "completed", g["error_message"]
    import base64
    sent = mock.S.tasks[g["crynux_task_id"]]["args"]["images"][0]
    assert base64.b64decode(sent.split(";base64,")[1]) == data            # byte-for-byte: never resized or recompressed


@pytest.mark.parametrize("model,body,mode", [
    ("Wan-AI/Wan2.2-TI2V-5B-Diffusers", {"prompt": "t2v"}, "t2v"),
    ("Wan-AI/Wan2.2-TI2V-5B-Diffusers", {"prompt": "i2v", "image": "UP"}, "i2v"),
    ("Wan-AI/Wan2.1-FLF2V-14B-720P-Diffusers", {"prompt": "flf2v", "image": "UP", "last_image": "UP"}, "flf2v"),
    ("Lightricks/LTX-Video-0.9.8", {"prompt": "kf", "keyframes": [{"image": "UP", "frame_index": 0}, {"image": "UP", "frame_index": -1}]}, "keyframes"),
    ("Wan-AI/Wan2.1-VACE-14B-Diffusers", {"prompt": "r2v", "references": [{"type": "image", "media": "UP"}]}, "r2v"),
])
def test_video_modes_are_accepted_by_the_mock_validator(studio, model, body, mode):
    tc = studio()
    up = {"upload_id": tc.post("/api/uploads", files={"file": ("a.png", png_bytes(), "image/png")}).json()["id"]}

    def sub(o):
        if o == "UP": return up
        if isinstance(o, dict): return {k: sub(v) for k, v in o.items()}
        if isinstance(o, list): return [sub(v) for v in o]
        return o
    g = gen(tc, "videos", model=model, duration_seconds=2, fps=16, **sub(body))
    assert g["status"] == "completed", g["error_message"]
    assert g["mode"] == mode and mock.S.tasks[g["crynux_task_id"]]["mode"] == mode
    f = tc.get(g["media"][0]["url"]).content
    assert f[4:8] == b"ftyp"


def test_model_that_cannot_do_a_mode_is_rejected_with_crynux_message(studio):
    g = gen(studio(), "videos", prompt="x", model="Wan-AI/Wan2.2-TI2V-5B-Diffusers",
            keyframes=[{"image": {"upload_id": studio().post("/api/uploads", files={"file": ("a.png", png_bytes(), "image/png")}).json()["id"]}, "frame_index": 0}])
    assert g["status"] == "failed" and "does not support keyframes" in g["error_message"]


@pytest.mark.parametrize("cfg,code", [
    ({"credits_exhausted": True}, "credits"),
])
def test_http_error_classification(studio, cfg, code):
    mock.S.cfg.update(cfg)
    g = gen(studio(), "images", prompt="x", model="Qwen/Qwen-Image-2.1")
    assert g["status"] == "failed" and g["error_code"] == code


def test_wrong_key_is_reported_as_auth_error(studio):
    tc = studio(key="wrong-key")
    g = gen(tc, "images", prompt="x", model="Qwen/Qwen-Image-2.1")
    assert g["error_code"] == "auth"
    r = tc.post("/api/config/test").json()          # re-checking a key that was flagged invalid still reports Crynux's own answer
    assert r["ok"] is False and "Authentication failed" in r["message"] and "invalid api key" in r["message"] and r["error"]["upstream_status"] == 401


def test_unreachable_host_is_a_network_error(studio):
    tc = studio(url="http://127.0.0.1:9/api/t/v1")
    r = tc.post("/api/config/test").json()
    assert r["ok"] is False and "could not reach the Crynux service" in r["message"] and r["error"]["category"] == "network_error"


def test_dropped_connections_and_rate_limits_are_retried(studio):
    tc = studio()
    r = tc.post("/api/generations/images", json={"prompt": "flaky", "model": "Qwen/Qwen-Image-2.1"}).json()
    time.sleep(0.15)
    mock.S.cfg.update(break_n=2, drop_status_n=2, rate_limit_n=2)
    assert wait_done(tc, r["id"], timeout=30)["status"] == "completed"


def test_bad_crynux_responses_fail_cleanly(studio):
    tc = studio()
    for marker, text in (("[NOID]", "no task id was returned"), ("[CORRUPT]", "not valid"), ("[NOMEDIA]", "could not be downloaded"), ("[FAIL]", "out of memory")):
        g = gen(tc, "images", prompt=f"bad {marker}", model="Qwen/Qwen-Image-2.1")
        assert g["status"] == "failed" and text in g["error_message"] and g["media_count"] == 0, (marker, g["error_message"])


def test_non_json_gateway_error_on_task_creation(studio):
    tc = studio()
    tc.get("/api/models")                                            # warm the catalog so the fault lands on task creation
    mock.S.cfg.update(invalid_json_n=1)
    g = gen(tc, "images", prompt="html", model="Qwen/Qwen-Image-2.1")
    assert g["status"] == "failed" and g["error_code"] in ("bad_response", "invalid_request")


def test_public_result_url_fallback_when_authenticated_download_fails(studio, monkeypatch):
    tc = studio()
    # make the authenticated image download fail at the client level
    from app.crynux.client import CrynuxClient
    real = CrynuxClient._request

    async def fail_images(self, method, path, **kw):
        if "/images/" in path:
            raise __import__("app.crynux.client", fromlist=["CrynuxError"]).CrynuxError("server", "down", retryable=False)
        return await real(self, method, path, **kw)
    monkeypatch.setattr(CrynuxClient, "_request", fail_images)
    g = gen(tc, "images", prompt="fallback url", model="Qwen/Qwen-Image-2.1")
    assert g["status"] == "completed"                               # fetched from result_download_urls instead


# ---- real HTTP error scenarios ------------------------------------------------------------------
@pytest.mark.parametrize("fmt", ["openai", "detail", "detail_list", "message", "text", "html"])
def test_every_error_body_format_shows_the_upstream_text(studio, fmt):
    tc = studio()
    tc.get("/api/models")
    mock.S.cfg.update(error_format=fmt, create_status=400)
    g = gen(tc, "images", prompt="format check", model="Qwen/Qwen-Image-2.1")
    assert g["status"] == "failed" and g["error_info"]["upstream_status"] == 400
    assert "mock failure while creating the task" in g["error_message"], g["error_message"]
    assert g["error_info"]["details"]["response_format"] in ("json", "text", "html")


def test_empty_error_body_is_still_explained(studio):
    tc = studio()
    tc.get("/api/models")
    mock.S.cfg.update(error_format="empty", create_status=503)
    g = gen(tc, "images", prompt="empty", model="Qwen/Qwen-Image-2.1")
    assert "HTTP 503" in g["error_message"] and "no error message" in g["error_message"]


def test_the_divisible_by_32_example_arrives_verbatim(studio):
    tc = studio()
    mock.S.cfg.update(size_multiple=32)
    g = gen(tc, "videos", prompt="size rule", model="Wan-AI/Wan2.2-TI2V-5B-Diffusers", width=832, height=464, duration_seconds=2, fps=16)
    assert g["status"] == "failed"
    assert g["error_message"] == "Video generation failed: task_config.height (464) must be divisible by 32."
    assert g["error_info"]["category"] == "validation_error" and "multiples of 32" in g["error_info"]["hint"]


def test_real_timeout_on_task_creation(tmp_path, mock_url):
    mock.S.reset()
    st = Settings(crynux_api_key=mock.KEY, crynux_base_url=mock_url, data_dir=tmp_path / "data", poll_interval=0.05, retry_base_seconds=0.01,
                  request_timeout=0.5, _env_file=None)
    with TestClient(create_app(st)) as tc:
        login(tc)
        tc.get("/api/models")
        mock.S.cfg.update(create_delay_s=2.0)
        g = gen(tc, "images", prompt="slow create", model="Qwen/Qwen-Image-2.1")
    assert g["status"] == "failed" and g["error_info"]["category"] == "timeout" and g["error_info"]["stage"] == "submit"
    assert g["error_message"].startswith("Request timed out: the generation service did not respond in time (no answer within 0.5 s).")
    assert mock.S.create_attempts == 1                                       # not retried: a retry could create a second paid task


def test_status_checks_failing_over_real_http_keep_the_last_error(tmp_path, mock_url):
    mock.S.reset()
    st = Settings(crynux_api_key=mock.KEY, crynux_base_url=mock_url, data_dir=tmp_path / "data", poll_interval=0.02, poll_max_interval=0.05,
                  retry_base_seconds=0.01, poll_max_consecutive_errors=3, _env_file=None)
    with TestClient(create_app(st)) as tc:
        login(tc)
        tc.get("/api/models")
        mock.S.cfg.update(queue_seconds=0.1, run_seconds=0.2, status_error_code=500)
        g = gen(tc, "images", prompt="poll failure", model="Qwen/Qwen-Image-2.1")
    assert g["status"] == "failed" and g["crynux_task_id"]
    assert "upstream gateway failure while reading task status" in g["error_message"] and "HTTP 500" in g["error_message"]
    assert g["error_info"]["stage"] == "poll" and g["error_info"]["attempts"] == 3


def test_failed_task_state_over_real_http(studio):
    tc = studio()
    g = gen(tc, "images", prompt="boom [FAIL]", model="Qwen/Qwen-Image-2.1")
    assert g["error_message"] == "Image generation failed: Mock GPU out of memory while sampling"
    assert g["status"] == "failed" and g["media_count"] == 0


# ---- dtype: GPT Image 2.5 Sunburst and the other models ----------------------------------------------------------
def test_gpt_image_sunburst_is_accepted_with_a_concrete_dtype(studio):
    tc = studio()
    m = tc.get("/api/models?refresh=true").json()
    sunburst = next(x for x in m["image"]["models"] if x["id"] == "gpt-image-2.5-sunburst")
    assert not any(v.get("dtype") for v in sunburst["variants"])       # the live row has no dtype to resolve "auto" from
    g = gen(tc, "images", prompt="a red balloon", model="gpt-image-2.5-sunburst")
    assert g["status"] == "completed" and g["media_count"] == 1, g.get("error_message")
    sent = [t for t in mock.S.tasks.values() if t["args"]["base_model"]["name"] == "gpt-image-2.5-sunburst"]
    assert len(sent) == 1 and sent[0]["args"]["dtype"] == "bfloat16"


def test_gpt_image_sunburst_edit_is_accepted_too(studio):
    from tests.conftest import png_of_size
    tc = studio()
    mock.S.cfg["tiny_images"] = True
    up = tc.post("/api/uploads", files={"file": ("in.png", png_of_size(900), "image/png")}).json()
    g = gen(tc, "images", prompt="make it navy", model="gpt-image-2.5-sunburst", references=[{"upload_id": up["id"]}])
    assert g["status"] == "completed", g.get("error_message")
    assert [t["args"]["dtype"] for t in mock.S.tasks.values()] == ["bfloat16"]


@pytest.mark.parametrize("kind,model", [
    ("images", "Qwen/Qwen-Image-2.1"), ("images", "Tongyi-MAI/Z-Image-Turbo"), ("images", "black-forest-labs/FLUX.2-klein-4B"),
    ("videos", "Wan-AI/Wan2.2-TI2V-5B-Diffusers"), ("videos", "Lightricks/LTX-Video-0.9.8"),
])
def test_other_models_still_run_and_keep_their_catalog_dtype(studio, kind, model):
    g = gen(studio(), kind, prompt="still works", model=model, **({"duration_seconds": 1, "fps": 8} if kind == "videos" else {}))
    assert g["status"] == "completed", g.get("error_message")
    (task,) = mock.S.tasks.values()
    assert task["args"]["base_model"]["name"] == model and task["args"]["dtype"] == "bfloat16"


def test_unsupported_catalog_dtype_fails_locally_and_nothing_is_submitted(studio, monkeypatch):
    monkeypatch.setitem(mock.CATALOG, "image", mock.CATALOG["image"] + [{"id": "odd/fp8-model", "min_vram": 24, "dtype": "fp8"}])
    tc = studio()
    g = gen(tc, "images", prompt="x", model="odd/fp8-model")
    assert g["status"] == "failed" and g["error_code"] == "invalid_dtype"
    assert "Unsupported dtype 'fp8' for model 'odd/fp8-model'" in g["error_message"] and "float16, bfloat16 or float32" in g["error_message"]
    assert g["error_info"]["category"] == "validation_error" and g["error_info"]["stage"] == "input"
    assert mock.S.create_attempts == 0 and not mock.S.tasks          # caught before any request left the studio


# ---- models Crynux cannot run: GPT Image 2.5 Flare -----------------------------------------------------------------
def test_flare_is_listed_by_the_catalog_but_flagged_unsupported(studio):
    tc = studio()
    m = tc.get("/api/models?refresh=true").json()
    flare = next(x for x in m["image"]["models"] if x["id"] == "gpt-image-2.5-flare")
    assert "huggingface model not found" in flare["unsupported_reason"]           # being listed does not make it available
    assert all(x["unsupported_reason"] is None for x in m["image"]["models"] if x["id"] != "gpt-image-2.5-flare")
    assert all(x["unsupported_reason"] is None for x in m["video"]["models"])


def test_without_the_guard_crynux_rejects_flare_exactly_as_in_the_report(studio, monkeypatch):
    from app.crynux import availability
    monkeypatch.setattr(availability, "RULES", {})
    g = gen(studio(), "images", prompt="a red balloon", model="gpt-image-2.5-flare")
    assert g["status"] == "failed" and g["error_code"] == "model_unavailable"
    assert "invalid base model: huggingface model not found (HTTP 400)" in g["error_message"]
    assert "will not help" in g["error_info"]["hint"] and "refresh the model list in Settings" not in g["error_info"]["hint"]


@pytest.mark.parametrize("kind", ["images", "videos"])
def test_flare_is_refused_locally_and_nothing_is_stored_or_sent(studio, kind):
    tc = studio()
    r = tc.post(f"/api/generations/{kind}", json={"prompt": "a red balloon", "model": "gpt-image-2.5-flare"})
    assert r.status_code == 422, r.text
    e = r.json()["error"]
    assert e["code"] == "model_unsupported" and e["category"] == "validation_error" and "huggingface model not found" in e["message"]
    listing = tc.get("/api/generations").json()
    assert (listing["items"] if isinstance(listing, dict) else listing) == []                # no generation record was created
    assert mock.S.create_attempts == 0 and not mock.S.tasks                      # no request left the studio, no other model was used


def test_regenerating_an_old_flare_job_is_refused_too(studio, monkeypatch):
    from app.crynux import availability
    tc = studio()
    rules = dict(availability.RULES)
    monkeypatch.setattr(availability, "RULES", {})
    old = gen(tc, "images", prompt="made before the fix", model="gpt-image-2.5-flare")     # a job from before the guard existed
    assert old["status"] == "failed"
    monkeypatch.setattr(availability, "RULES", rules)
    before = mock.S.create_attempts
    r = tc.post(f"/api/generations/{old['id']}/regenerate", json={"same_seed": False})
    assert r.status_code == 422 and r.json()["error"]["code"] == "model_unsupported", r.text
    assert mock.S.create_attempts == before


def test_models_that_work_are_unchanged_after_the_guard(studio):
    tc = studio()
    for kind, model, extra in [("images", "Qwen/Qwen-Image-2.1", {}), ("images", "Tongyi-MAI/Z-Image-Turbo", {}),
                               ("images", "gpt-image-2.5-sunburst", {}), ("videos", "Wan-AI/Wan2.2-TI2V-5B-Diffusers", {"duration_seconds": 1, "fps": 8})]:
        g = gen(tc, kind, prompt="still works", model=model, **extra)
        assert g["status"] == "completed", (model, g.get("error_message"))
