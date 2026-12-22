from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BACKEND, FRONTEND = ROOT / "backend", ROOT / "frontend"
LOGS = Path(__file__).resolve().parent / "logs"
SHOTS = ROOT / "docs" / "screenshots"
MOCK_PORT, API_PORT, WEB_PORT = 9101, 8010, 5183
MOCK_KEY = "mock-key-123"
MOCK_BASE = f"http://127.0.0.1:{MOCK_PORT}/api/tokmock1234/v1"
API = f"http://127.0.0.1:{API_PORT}"
PROD = os.environ.get("E2E_MODE") == "prod"
WEB = API if PROD else f"http://127.0.0.1:{WEB_PORT}"
IS_WIN = os.name == "nt"
CHROMIUM_ARGS = ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--use-gl=angle", "--use-angle=swiftshader", "--in-process-gpu"]


def port_in_use(port: int) -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_http(url: str, timeout: float = 40.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"{url} did not come up in {timeout}s")


class Proc:
    def __init__(self, name, cmd, cwd, env):
        LOGS.mkdir(exist_ok=True)
        self.name, self.cmd, self.cwd, self.env = name, cmd, cwd, env
        self.log_path = LOGS / f"{name}.log"
        self.proc: subprocess.Popen | None = None

    def start(self, truncate=True):
        self.log = open(self.log_path, "wb" if truncate else "ab")
        flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if IS_WIN else {"start_new_session": True}
        self.proc = subprocess.Popen(self.cmd, cwd=self.cwd, env=self.env, stdout=self.log, stderr=subprocess.STDOUT, **flags)

    def _signal(self, hard: bool):
        if IS_WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True)
            return
        try:
            os.killpg(self.proc.pid, signal.SIGKILL if hard else signal.SIGTERM)
        except ProcessLookupError:
            pass

    def kill(self):
        """Hard kill with no graceful shutdown (simulates a crash or power loss)."""
        if self.proc and self.proc.poll() is None:
            self._signal(hard=True)
            self.proc.wait(10)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self._signal(hard=False)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self._signal(hard=True)
        self.log.close()

    def text(self) -> str:
        return self.log_path.read_text(errors="replace")


class Stack:
    def __init__(self):
        self.data_dir = Path(tempfile.mkdtemp(prefix="studio-e2e-"))
        py = sys.executable
        base_env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        self.mock = Proc("mock", [py, "-m", "uvicorn", "tests.mock_crynux.server:app", "--port", str(MOCK_PORT), "--log-level", "warning"], BACKEND, {**base_env, "MOCK_CRYNUX_KEY": MOCK_KEY})
        extra = {"FRONTEND_DIST": str(FRONTEND / "dist")} if PROD else {}
        self.backend_env = {**base_env, **extra, "CRYNUX_API_KEY": MOCK_KEY, "CRYNUX_BASE_URL": MOCK_BASE, "DATA_DIR": str(self.data_dir),
                            "POLL_INTERVAL": "0.4", "POLL_MAX_INTERVAL": "0.8", "RETRY_BASE_SECONDS": "0.1", "CORS_ORIGINS": WEB}
        self.backend = Proc("backend", [py, "-m", "uvicorn", "app.main:app_factory", "--factory", "--port", str(API_PORT)], BACKEND, self.backend_env)
        npm = shutil.which("npm") or "npm"
        self.web = Proc("frontend", [npm, "run", "dev", "--", "--port", str(WEB_PORT), "--strictPort", "--host", "127.0.0.1"], FRONTEND,
                        {**base_env, "VITE_BACKEND_URL": API})
        self.client = httpx.Client(timeout=30)

    def start(self):
        ports = [MOCK_PORT, API_PORT] + ([] if PROD else [WEB_PORT])
        busy = [p for p in ports if port_in_use(p)]
        if busy:   # never attach to a stale stack: its old data would make results meaningless
            raise RuntimeError(f"Port(s) {busy} already in use. Stop leftover mock/backend/Vite processes and rerun.")
        if PROD:
            subprocess.run([shutil.which("npm") or "npm", "run", "build"], cwd=FRONTEND, check=True, capture_output=True)
        self.mock.start(); wait_http(f"http://127.0.0.1:{MOCK_PORT}/__mock/state")
        self.backend.start(); wait_http(f"{API}/api/health")
        if not PROD:
            self.web.start(); wait_http(WEB)

    def stop(self):
        for p in ((self.backend, self.mock) if PROD else (self.web, self.backend, self.mock)):
            p.stop()
        shutil.rmtree(self.data_dir, ignore_errors=True)

    # -- helpers used by tests
    def restart_backend(self, env_overrides: dict | None = None):
        self.backend.stop()
        self.backend.env = {**self.backend_env, **(env_overrides or {})}
        self.backend.start(truncate=False)
        wait_http(f"{API}/api/health")

    def mock_config(self, **cfg):
        self.client.post(f"http://127.0.0.1:{MOCK_PORT}/__mock/config", json=cfg).raise_for_status()

    def mock_reset(self):
        self.client.post(f"http://127.0.0.1:{MOCK_PORT}/__mock/reset").raise_for_status()

    def mock_tasks(self) -> list[dict]:
        return self.client.get(f"http://127.0.0.1:{MOCK_PORT}/__mock/tasks").json()

    def api(self, method, path, **kw):
        return self.client.request(method, API + path, **kw)

    def wait_job(self, gen_id: str, timeout=60) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            g = self.api("GET", f"/api/generations/{gen_id}").json()
            if g["status"] in ("completed", "failed"):
                return g
            time.sleep(0.3)
        raise AssertionError(f"job {gen_id} still {g['status']} after {timeout}s")


@pytest.fixture(scope="session")
def stack():
    s = Stack()
    s.start()
    yield s
    s.stop()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        path = os.environ.get("E2E_CHROMIUM_PATH")
        b = p.chromium.launch(headless=True, executable_path=path or None, args=CHROMIUM_ARGS if path else [])
        yield b
        b.close()


class Watch:
    """Collects console errors, page errors and failing network requests for one page."""

    def __init__(self, page):
        self.console, self.failed, self.allow = [], [], []
        page.on("console", lambda m: self.console.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: self.console.append(f"pageerror: {e}"))
        page.on("requestfailed", lambda r: None if (r.failure or "").endswith("ERR_ABORTED") and r.method == "GET" else self.failed.append(f"{r.method} {r.url} {r.failure}"))
        page.on("response", lambda r: self.failed.append(f"{r.status} {r.request.method} {r.url}") if r.status >= 400 and "/api/" in r.url else None)

    def unexpected(self):
        def ok(line):
            return any(re.search(a, line) for a in self.allow)
        return [l for l in self.console + self.failed if not ok(l)]


@pytest.fixture
def page(browser, stack):
    stack.mock_reset()
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
    ctx.set_default_timeout(20000)
    pg = ctx.new_page()
    pg.watch = Watch(pg)
    pg.goto(WEB)
    yield pg
    problems = pg.watch.unexpected()
    ctx.close()
    assert not problems, "Unexpected browser console or network problems:\n" + "\n".join(problems)


@pytest.fixture
def mobile(browser, stack):
    stack.mock_reset()
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
    ctx.set_default_timeout(20000)
    pg = ctx.new_page()
    pg.watch = Watch(pg)
    pg.goto(WEB)
    yield pg
    problems = pg.watch.unexpected()
    ctx.close()
    assert not problems, "Unexpected browser console or network problems:\n" + "\n".join(problems)


def shot(page, name: str, full_page=False):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.wait_for_timeout(400)                       # let CSS transitions finish
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full_page)
