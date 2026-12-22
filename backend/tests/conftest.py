import io
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app

KEY = "test-secret-key-123"
BASE = "https://api.test/api/tok123456/v1"
APP_SECRET = "test-app-secret-0123456789-abcdefghijklmnop"
ENC_SECRET = "test-encryption-secret-0123456789-abcdefghijk"
BOT_TOKEN = "123456789:AAtest_bot_token_for_unit_tests_only"


def png_bytes(size=(64, 48), color=(200, 80, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def png_of_size(n: int) -> bytes:
    """A valid PNG of exactly n bytes (pads with an ancillary tEXt chunk, which decoders ignore)."""
    import struct
    import zlib
    base = png_bytes((8, 8))
    if n == len(base):
        return base
    need = n - len(base)
    assert need >= 14, f"cannot make a valid PNG of {n} bytes (minimum {len(base) + 14})"
    iend = base.rfind(b"\x00\x00\x00\x00IEND")
    data = b"k\x00" + b"x" * (need - 12 - 2)
    chunk = struct.pack(">I", len(data)) + b"tEXt" + data + struct.pack(">I", zlib.crc32(b"tEXt" + data))
    out = base[:iend] + chunk + base[iend:]
    assert len(out) == n
    from PIL import Image
    Image.open(io.BytesIO(out)).verify()
    return out


def jpeg_of_size(n: int) -> bytes:
    """A valid JPEG of exactly n bytes (pads with a COM segment)."""
    import struct
    buf = io.BytesIO(); Image.new("RGB", (8, 8), (10, 120, 200)).save(buf, "JPEG"); base = buf.getvalue()
    need = n - len(base)
    assert need >= 4
    com = b"\xff\xfe" + struct.pack(">H", need - 2) + b"c" * (need - 4)
    out = base[:2] + com + base[2:]
    assert len(out) == n
    return out


MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 2048


class FakeCrynux:
    """Minimal fake of the documented Crynux AS Raw Task API."""

    def __init__(self):
        self.tasks: dict[str, dict] = {}
        self.polls_until_done = 2
        self.fail_with: str | None = None
        self.script: list[str] | None = None     # phases returned by successive status polls (all 'running'); then fail_with, or success
        self.create_status = 200
        self.create_calls = 0
        self.status_flaky = 0
        self.garbled = False
        self.create_error = None      # (status, body) returned for every task creation
        self.create_raise = None      # exception raised from the transport on task creation
        self.status_error = None      # (status, body) returned for every status poll
        self.download_error = None    # (status, body) returned for every result download
        self.seen_auth: set[str] = set()
        self.echo_key_in_errors = False       # make 401 bodies repeat the Authorization header, to prove the studio scrubs keys
        self.valid_keys: set[str] = {KEY}
        self.create_keys: list[str] = []      # the key used by each task creation, in order

    @staticmethod
    def _err(status, body):
        if isinstance(body, (dict, list)):
            return httpx.Response(status, json=body)
        return httpx.Response(status, text=body)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen_auth.add(request.headers.get("authorization", ""))
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or auth[7:] not in self.valid_keys:
            return httpx.Response(401, json={"error": {"message": f"invalid api key ({auth})" if self.echo_key_in_errors else "invalid api key"}})
        caller = auth[7:]
        path = request.url.path.removeprefix("/api/tok123456/v1")
        if path in ("/models/image", "/models/video"):
            kind = path.split("/")[-1]
            name = "Qwen/Qwen-Image-2.1" if kind == "image" else "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
            return httpx.Response(200, json={"data": [{"id": name, "min_vram": 24, "dtype": "bfloat16"}]})
        if path == "/inference_tasks" and request.method == "POST":
            self.create_calls += 1
            if self.create_raise:
                raise self.create_raise
            if self.create_error:
                return self._err(*self.create_error)
            if self.create_status != 200:
                return httpx.Response(self.create_status, json={"error": {"message": "insufficient credits"}})
            body = json.loads(request.content)
            tid = f"task-{len(self.tasks) + 1}"
            self.create_keys.append(caller)
            self.tasks[tid] = {"body": body, "args": json.loads(body["task_args"]), "polls": 0, "key": caller}
            return httpx.Response(200, json={"data": {"id": tid}})
        if path.startswith("/inference_tasks/"):
            parts = path.split("/")
            tid = parts[2]
            task = self.tasks.get(tid)
            if task and task.get("key") != caller:        # like the real service, a task is invisible to other accounts
                task = None
            if not task:
                return httpx.Response(404, json={"error": {"message": "task not found"}})
            if len(parts) == 3:
                if self.status_error:
                    return self._err(*self.status_error)
                if self.status_flaky > 0:
                    self.status_flaky -= 1
                    return httpx.Response(503, text="busy")
                task["polls"] += 1
                if self.garbled:
                    return httpx.Response(200, json={"data": {"id": tid, "note": "no status field"}})
                if self.script is not None and task["polls"] <= len(self.script):
                    return httpx.Response(200, json={"data": {"id": tid, "status": "running", "phase": self.script[task["polls"] - 1]}})
                if self.fail_with is not None:
                    return httpx.Response(200, json={"data": {"id": tid, "status": "failed", "phase": "failed", "error_message": self.fail_with}})
                if task["polls"] <= self.polls_until_done:
                    phase = "queued" if task["polls"] == 1 else "running"
                    return httpx.Response(200, json={"data": {"id": tid, "status": "running", "phase": phase}})
                n = task["args"].get("task_config", {}).get("num_images_per_prompt", 1)
                urls = [f"https://files.test/{tid}/{i}.png" for i in range(n)]
                data = {"id": tid, "status": "success", "phase": "success"}
                if task["body"]["task_type"] == 0:
                    data["result_download_urls"] = urls
                else:
                    data["result_download_url"] = f"https://files.test/{tid}.mp4"
                return httpx.Response(200, json={"data": data})
            if self.download_error and parts[3] in ("images", "video"):
                return self._err(*self.download_error)
            if parts[3] == "images":
                return httpx.Response(200, content=png_bytes((64 + int(parts[4]), 48)))
            if parts[3] == "video":
                return httpx.Response(200, content=MP4)
        return httpx.Response(404, json={"error": {"message": "unknown route"}})


@pytest.fixture
def fake():
    return FakeCrynux()


def make_settings(tmp_path, configured=True, **kw):
    base = dict(
        crynux_api_key=KEY if configured else "", crynux_base_url=BASE if configured else "", crynux_allowed_hosts="api.test",
        app_secret=APP_SECRET, api_key_encryption_secret=ENC_SECRET, data_dir=tmp_path / "data",
        poll_interval=0.01, poll_max_interval=0.02, retry_base_seconds=0.0,
    )
    base.update(kw)
    return Settings(_env_file=None, **base)


@pytest.fixture
def make_client(tmp_path, fake):
    """Development-mode app with the local owner signed in (development sign-in) and, if `configured`, the owner's own
    credential seeded. Returns a TestClient that already carries the session cookie and CSRF header."""
    clients = []

    def _make(configured=True, settings=None, login=True, base_url="http://testserver", handler=None, **settings_kw):
        settings = settings or make_settings(tmp_path, configured, **settings_kw)
        app = create_app(settings, transport=httpx.MockTransport(handler or fake.handler))
        tc = TestClient(app, base_url=base_url, raise_server_exceptions=False)
        tc.__enter__()
        clients.append(tc)
        if login:
            r = tc.post("/api/auth/dev", json={})
            assert r.status_code == 200, r.text
            tc.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        return tc

    yield _make
    for tc in clients:
        tc.__exit__(None, None, None)


@pytest.fixture
def client(make_client):
    return make_client()


def login(tc, handle=None):
    """Sign the TestClient in through development sign-in and attach the CSRF header. Returns the user id."""
    r = tc.post("/api/auth/dev", json={"handle": handle} if handle else {})
    assert r.status_code == 200, r.text
    tc.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return r.json()["user"]["id"]


def owner_id(tc):
    return tc.get("/api/auth/session").json()["user"]["id"]


def wait_done(tc, gid, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        g = tc.get(f"/api/generations/{gid}").json()
        if g["status"] in ("completed", "failed"):
            return g
        time.sleep(0.05)
    raise AssertionError("job did not finish: " + json.dumps(g)[:300])
