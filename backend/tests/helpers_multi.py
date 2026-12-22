from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx

from tests.conftest import BOT_TOKEN


def init_data(user: dict | None, *, bot_token: str = BOT_TOKEN, auth_date: int | None = None, extra: dict | None = None,
              drop: tuple[str, ...] = (), bad_hash: str | None = None) -> str:
    """Build initData exactly as the Telegram client would, signing it with an INDEPENDENT implementation of
    the documented algorithm (HMAC_SHA256 keyed with "WebAppData" over the bot token, then over the data-check-string)."""
    fields = {"auth_date": str(auth_date if auth_date is not None else int(time.time())), "query_id": "AAHdF6IQAAAAAN0XohDhrOrc"}
    if user is not None:
        fields["user"] = json.dumps(user, separators=(",", ":"))
    fields.update(extra or {})
    for k in drop:
        fields.pop(k, None)
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    signed = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    out = dict(fields)
    if "hash" not in drop:
        out["hash"] = bad_hash or signed
    return urlencode(out)


def tg_user(uid: int, name: str = "Ada", **kw) -> dict:
    return {"id": uid, "first_name": name, "username": f"{name.lower()}{uid}", "language_code": "en", **kw}


class Actor:
    """One signed-in person on a shared app: keeps that person's cookie jar and CSRF token and swaps them in per request."""

    def __init__(self, tc, name: str):
        self.tc, self.name = tc, name
        self.cookies: dict = {}
        self.csrf: str | None = None
        self.user_id: str | None = None

    def _remember(self, r):
        assert r.status_code == 200, r.text
        self.cookies = dict(self.tc.cookies)
        self.csrf = r.json()["csrf_token"]
        self.user_id = r.json()["user"]["id"]
        return self

    def login_telegram(self, uid: int, **user):
        self.tc.cookies.clear()
        return self._remember(self.tc.post("/api/auth/telegram", json={"init_data": init_data(tg_user(uid, self.name, **user))}))

    def login_dev(self, handle: str | None = None):
        self.tc.cookies.clear()
        return self._remember(self.tc.post("/api/auth/dev", json={"handle": handle} if handle else {}))

    def request(self, method: str, url: str, **kw):
        self.tc.cookies.clear()
        self.tc.cookies.update(self.cookies)
        headers = dict(kw.pop("headers", {}))
        if self.csrf and method.upper() not in ("GET", "HEAD"):
            headers.setdefault("X-CSRF-Token", self.csrf)
        saved = self.tc.headers.pop("X-CSRF-Token", None)
        try:
            return self.tc.request(method, url, headers=headers, **kw)
        finally:
            if saved:
                self.tc.headers["X-CSRF-Token"] = saved

    get = lambda self, url, **kw: self.request("GET", url, **kw)        # noqa: E731
    post = lambda self, url, **kw: self.request("POST", url, **kw)      # noqa: E731
    put = lambda self, url, **kw: self.request("PUT", url, **kw)        # noqa: E731
    delete = lambda self, url, **kw: self.request("DELETE", url, **kw)  # noqa: E731


class TelegramFake:
    """Records Telegram Bot API calls. `script` entries are (status, body) used for the next calls, one each."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.script: list[tuple[int, dict]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        ctype = request.headers.get("content-type", "")
        payload = json.loads(request.content) if "json" in ctype and request.content else {"_multipart": True, "_size": len(request.content or b"")}
        if "multipart" in ctype:
            body = request.content.decode("latin-1")
            for part in ("chat_id", "caption"):
                marker = f'name="{part}"\r\n\r\n'
                if marker in body:
                    payload[part] = body.split(marker, 1)[1].split("\r\n", 1)[0]
        self.calls.append((method, payload))
        if self.script:
            status, body = self.script.pop(0)
            return httpx.Response(status, json=body)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.calls)}})

    def of(self, method: str) -> list[dict]:
        return [p for m, p in self.calls if m == method]

    def texts(self) -> list[str]:
        return [p.get("text", "") for p in self.of("sendMessage")]


def combined_handler(fake_crynux, tg: TelegramFake):
    def handler(request: httpx.Request) -> httpx.Response:
        return tg.handle(request) if request.url.host == "api.telegram.org" else fake_crynux.handler(request)
    return handler
