from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from html import unescape
from typing import Any

import httpx

from ..errors import CrynuxError, ScrubFilter, hint_for, register_secret, scrub
from ..security.urls import is_safe_result_url

__all__ = ["CrynuxClient", "CrynuxError", "TaskStatus", "parse_error_body"]

log = logging.getLogger("studio.crynux")
for _name in ("httpx", "httpcore", "studio.crynux"):      # redaction must hold whatever the log level or handlers
    logging.getLogger(_name).addFilter(ScrubFilter())

CREDIT_RE = re.compile(r"insufficient|not enough credit|out of credit|no credit|low balance|balance too", re.I)
MODEL_RE = re.compile(r"model.{0,60}(not ready|not found|unavailable|unsupported|not loaded|not supported)|model_not_ready", re.I)
BODY_LIMIT = 1500
MESSAGE_KEYS = ("message", "msg", "detail", "description", "error_description", "error_message", "reason", "title")


@dataclass
class TaskStatus:
    status: str
    phase: str | None
    error_message: str | None = None
    result_urls: list[str] = field(default_factory=list)
    estimated_completion_at: str | None = None
    raw: dict = field(default_factory=dict)


# ---- parsing every error format we can reasonably meet -----------------------------------------
def _squash(text: str, limit: int = 300) -> str:
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _loc(loc: Any) -> str:
    if isinstance(loc, (list, tuple)):
        return ".".join(str(p) for p in loc if p not in ("body", "query"))
    return str(loc)


def _dict_message(d: dict) -> str | None:
    msg = None
    for key in MESSAGE_KEYS:
        v = d.get(key)
        if isinstance(v, str) and v.strip():
            msg = v.strip()
            break
        if isinstance(v, (list, dict)):
            msg = _from_json(v)
            if msg:
                break
    if not msg and isinstance(d.get("error"), (str, dict, list)):
        msg = _from_json(d["error"])
    if not msg:
        return None
    if d.get("loc"):                                   # FastAPI/pydantic validation item
        msg = f"{_loc(d['loc'])}: {msg}"
    else:
        for key in ("param", "field"):
            if isinstance(d.get(key), str) and d[key] and d[key] not in msg:
                msg = f"{msg} (field: {d[key]})"
                break
    return msg


def _from_json(body: Any) -> str | None:
    if isinstance(body, str):
        return body.strip() or None
    if isinstance(body, list):
        parts = [p for p in (_from_json(i) for i in body) if p]
        return "; ".join(parts) or None
    if isinstance(body, dict):
        if "error" in body and isinstance(body["error"], (dict, str, list)):
            m = _from_json(body["error"]) if not isinstance(body["error"], dict) else _dict_message(body["error"])
            if m:
                return m
        m = _dict_message({k: v for k, v in body.items() if k != "error"})
        if m:
            return m
        for key in ("errors", "data", "result"):
            if isinstance(body.get(key), (dict, list)):
                m = _from_json(body[key])
                if m:
                    return m
    return None


def parse_error_body(text: str, content_type: str = "") -> tuple[str | None, str]:
    """Return (message or None, format) for an error response body in any common shape."""
    text = text or ""
    stripped = text.strip()
    if not stripped:
        return None, "empty"
    try:
        body = json.loads(stripped)
    except ValueError:
        if re.search(r"<\s*(html|!doctype|body|head)", stripped, re.I):
            title = re.search(r"<title[^>]*>(.*?)</title>", stripped, re.I | re.S)
            plain = _squash(unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", stripped))), 220)
            lead = _squash(unescape(title.group(1)), 120) if title else ""
            if lead and plain.startswith(lead):
                plain = plain[len(lead):].strip()
            return (f"HTML error page: {lead}. {plain}".strip() if lead else f"HTML error page: {plain}"), "html"
        return _squash(stripped), "text"
    msg = _from_json(body)
    if msg:
        return _squash(msg, 600), "json"
    return _squash(json.dumps(body), 300), "json-unrecognized"


def _excerpt(resp: httpx.Response, limit: int = 300) -> str:
    return _squash(resp.text, limit) or "(empty body)"


class CrynuxClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        task_version: str = "3.8.0",
        timeout: float = 120.0,
        download_timeout: float = 300.0,
        retry_base: float = 1.0,
        transport: httpx.AsyncBaseTransport | None = None,
        http: httpx.AsyncClient | None = None,
        public: httpx.AsyncClient | None = None,
        byok: bool = False,
        allow_insecure: bool = True,
    ):
        """One client per credential. In the application the underlying connection pools (`http`, `public`) are shared
        and the API key is attached per request, so no long-lived object holds a key on behalf of several users."""
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        register_secret(api_key)
        self.task_version = task_version
        self.timeout = timeout
        self.download_timeout = download_timeout
        self.retry_base = retry_base
        self.byok = byok
        self.allow_insecure = allow_insecure
        self._owns_http = http is None
        self._http = http or httpx.AsyncClient(transport=transport)
        self._public = public or httpx.AsyncClient(transport=transport)
        self._auth = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def __repr__(self) -> str:                      # never let a stray log line or traceback print the key
        return f"CrynuxClient(base_url=<redacted>, configured={self.configured})"

    @property
    def configured(self) -> bool:
        return bool(self._api_key and self.base_url)

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()
            await self._public.aclose()

    # ---- error handling -------------------------------------------------
    def _scrub(self, text: str) -> str:
        return scrub(text, [self._api_key])

    def _classify(self, resp: httpx.Response) -> CrynuxError:
        sc, reason = resp.status_code, (resp.reason_phrase or "").strip()
        upstream, fmt = parse_error_body(resp.text, resp.headers.get("content-type", ""))
        upstream = self._scrub(upstream) if upstream else None
        details = {
            "http_status": sc, "http_reason": reason, "response_format": fmt,
            "content_type": resp.headers.get("content-type"), "body": self._scrub(resp.text[:BODY_LIMIT]) or None,
        }
        for h in ("x-request-id", "x-amzn-requestid", "cf-ray", "retry-after"):
            if resp.headers.get(h):
                details[h.replace("-", "_")] = resp.headers[h]
        retry_after = resp.headers.get("retry-after")
        said = f" Crynux said: {upstream} (HTTP {sc})." if upstream else f" Crynux gave no error message (HTTP {sc} {reason})."

        def make(code: str, headline: str, *, retryable=False, category: str | None = None, message: str | None = None) -> CrynuxError:
            return CrynuxError(code, message or (headline + said), status_code=sc, retryable=retryable, upstream=upstream,
                               details=details, hint=hint_for(code, upstream, sc, retry_after, self.byok), category=category)

        if CREDIT_RE.search(upstream or "") or sc == 402:
            return make("credits", "Insufficient credits: your Crynux account does not have enough credits for this task.")
        if sc in (401, 403):
            return make("auth", "Authentication failed: check your Crynux API configuration.")
        if sc == 429:
            return make("rate_limit", "Rate limited by Crynux: too many requests.", retryable=True)
        if sc in (408, 504):
            return make("timeout", "Request timed out: the generation service did not respond in time.", retryable=True)
        if sc == 404:
            return make("not_found", "Not found: Crynux could not find that resource.")
        if sc == 413:
            return make("too_large", "Request too large: Crynux refused the request body as too big.")
        if sc >= 500:
            return make("server", "", retryable=True, message=f"Crynux server error (HTTP {sc} {reason}): {upstream or 'the service returned no error message.'}")
        if MODEL_RE.search(upstream or ""):
            return make("model_unavailable", "Model unavailable: the selected model is not currently available.")
        return make("invalid_request", "", message=f"Crynux rejected the request: {upstream or 'no error message was given'} (HTTP {sc}).")

    def _network_error(self, exc: Exception, *, sent: bool) -> CrynuxError:
        what = f"{type(exc).__name__}: {self._scrub(str(exc))[:200]}".rstrip(": ")
        tail = " The task may or may not have been created; check Generation History before retrying." if sent else ""
        return CrynuxError(
            "network",
            f"Network error: could not reach the Crynux service ({what}). Check your internet connection{'' if self.byok else ' and CRYNUX_BASE_URL'}.{tail}",
            retryable=True, upstream=what, details={"exception": type(exc).__name__, "request_sent": sent},
            hint=hint_for("network", None, byok=self.byok),
        )

    def _timeout_error(self, exc: Exception, seconds: float, *, sent: bool) -> CrynuxError:
        tail = " The task may or may not have been created; check Generation History before retrying." if sent else ""
        return CrynuxError(
            "timeout", f"Request timed out: the generation service did not respond in time (no answer within {seconds:g} s).{tail}",
            retryable=True, upstream=type(exc).__name__, details={"exception": type(exc).__name__, "timeout_seconds": seconds, "request_sent": sent},
            hint=hint_for("timeout", None),
        )

    def _bad_response(self, status: int, what: str, excerpt: str) -> CrynuxError:
        excerpt = self._scrub(excerpt)
        return CrynuxError(
            "bad_response", f"Unexpected response from Crynux (HTTP {status}): {what}. Received: {excerpt}",
            status_code=status, upstream=excerpt, details={"http_status": status, "body": excerpt}, hint=hint_for("bad_response", None),
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict | None = None,
        safe_retry: bool = True,
        timeout: float | None = None,
    ) -> httpx.Response:
        if not self.configured:
            raise CrynuxError("not_configured", "Crynux is not configured. Set CRYNUX_API_KEY and CRYNUX_BASE_URL in .env and restart the backend.",
                              hint=hint_for("not_configured", None))
        url = f"{self.base_url}{path}"
        seconds = timeout or self.timeout
        attempts = 4 if safe_retry else 2
        last: CrynuxError | None = None
        for attempt in range(attempts):
            try:
                resp = await self._http.request(method, url, json=json_body, timeout=seconds, headers=self._auth)
            except httpx.ConnectTimeout as exc:                # nothing was sent yet, safe to retry even for POST
                last = self._timeout_error(exc, seconds, sent=False)
            except httpx.ConnectError as exc:
                last = self._network_error(exc, sent=False)
            except httpx.TimeoutException as exc:              # the request went out; the answer never came
                last = self._timeout_error(exc, seconds, sent=True)
                if not safe_retry:
                    log.warning("Crynux %s %s timed out after %.0fs (%s)", method, path, seconds, type(exc).__name__)
                    raise last
            except httpx.HTTPError as exc:                     # connection broke mid-request
                last = self._network_error(exc, sent=True)
                if not safe_retry:
                    log.warning("Crynux %s %s network failure: %s", method, path, self._scrub(str(last.upstream)))
                    raise last
            else:
                if resp.status_code < 400:
                    return resp
                err = self._classify(resp)
                log.warning("Crynux %s %s -> HTTP %s [%s]: %s", method, self._scrub(path), resp.status_code, err.code, (err.upstream or "no message")[:300])
                if not (err.retryable and safe_retry):
                    raise err
                last = err
            if attempt < attempts - 1:
                log.info("Crynux %s %s attempt %d failed (%s); retrying", method, path, attempt + 1, last.code)
                await asyncio.sleep(min(8.0, self.retry_base * (2**attempt)))
        assert last is not None
        log.warning("Crynux %s %s gave up after %d attempts: %s", method, path, attempts, last.code)
        raise last

    def _json(self, resp: httpx.Response) -> Any:
        try:
            return resp.json()
        except Exception:
            raise self._bad_response(resp.status_code, "the body is not valid JSON", _excerpt(resp))

    # ---- API ------------------------------------------------------------
    async def list_models(self, kind: str) -> Any:
        resp = await self._request("GET", f"/models/{kind}")
        return self._json(resp)

    async def create_task(
        self, *, task_type: int, task_args: dict, min_vram: int | None, queue_timeout: int | None
    ) -> str:
        body: dict[str, Any] = {
            "task_type": task_type,
            "task_args": json.dumps(task_args, separators=(",", ":")),
            "task_version": self.task_version,
        }
        if min_vram:
            body["min_vram"] = min_vram
        if queue_timeout:
            body["queue_timeout"] = queue_timeout
        resp = await self._request("POST", "/inference_tasks", json_body=body, safe_retry=False)
        data = self._json(resp)
        node = data.get("data", data) if isinstance(data, dict) else {}
        if not isinstance(node, dict):
            node = {}
        task_id = node.get("id") or (node.get("client_task") or {}).get("id")
        if not task_id:
            raise self._bad_response(resp.status_code, "the request was accepted but no task id was returned", _squash(json.dumps(data, default=str)))
        return str(task_id)

    async def get_status(self, task_id: str) -> TaskStatus:
        resp = await self._request("GET", f"/inference_tasks/{task_id}")
        data = self._json(resp)
        node = data.get("data", data) if isinstance(data, dict) else {}
        if not isinstance(node, dict):
            raise self._bad_response(resp.status_code, "the task status is not a JSON object", _squash(json.dumps(data, default=str)))
        urls: list[str] = []
        if isinstance(node.get("result_download_urls"), list):
            urls = [str(u) for u in node["result_download_urls"]]
        elif node.get("result_download_url"):
            urls = [str(node["result_download_url"])]
        return TaskStatus(
            status=str(node.get("status", "")).lower(),
            phase=(str(node["phase"]).lower() if node.get("phase") else None),
            error_message=self._scrub(str(node["error_message"])) if node.get("error_message") else None,
            result_urls=urls,
            estimated_completion_at=node.get("estimated_completion_at"),
            raw=node,
        )

    async def download(self, kind: str, task_id: str, index: int = 0, fallback_url: str | None = None) -> bytes:
        path = f"/inference_tasks/{task_id}/images/{index}" if kind == "image" else f"/inference_tasks/{task_id}/video"
        try:
            resp = await self._request("GET", path, timeout=self.download_timeout)
            return resp.content
        except CrynuxError as err:
            if fallback_url and err.code not in ("auth", "not_configured") and is_safe_result_url(fallback_url, allow_insecure=self.allow_insecure):
                try:
                    r = await self._public.get(fallback_url, timeout=self.download_timeout)
                    if r.status_code < 400:
                        return r.content
                    log.warning("Crynux public result URL gave HTTP %s", r.status_code)
                except httpx.HTTPError as exc:
                    log.warning("Crynux public result URL failed: %s", type(exc).__name__)
            raise
