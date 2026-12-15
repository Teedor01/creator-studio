from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

log = logging.getLogger("studio.crynux")

CREDIT_RE = re.compile(r"insufficient|not enough credit|out of credit|no credit|low balance|balance too", re.I)
MODEL_RE = re.compile(r"model.{0,40}(not ready|not found|unavailable|unsupported|not loaded)|model_not_ready", re.I)


class CrynuxError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        detail: Any = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.detail = detail

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message}


@dataclass
class TaskStatus:
    status: str
    phase: str | None
    error_message: str | None = None
    result_urls: list[str] = field(default_factory=list)
    estimated_completion_at: str | None = None
    raw: dict = field(default_factory=dict)


def _extract_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except Exception:
        return resp.text[:300].strip()
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or err)[:300]
        if isinstance(err, str):
            return err[:300]
        for key in ("message", "detail", "msg"):
            if body.get(key):
                return str(body[key])[:300]
    return str(body)[:300]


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
    ):
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.task_version = task_version
        self.timeout = timeout
        self.download_timeout = download_timeout
        self.retry_base = retry_base
        self._http = httpx.AsyncClient(
            transport=transport, headers={"Authorization": f"Bearer {api_key}"} if api_key else {}
        )
        self._public = httpx.AsyncClient(transport=transport)

    @property
    def configured(self) -> bool:
        return bool(self._api_key and self.base_url)

    async def aclose(self) -> None:
        await self._http.aclose()
        await self._public.aclose()

    # ---- error handling -------------------------------------------------
    def _scrub(self, text: str) -> str:
        return text.replace(self._api_key, "***") if self._api_key else text

    def _classify(self, resp: httpx.Response) -> CrynuxError:
        sc = resp.status_code
        upstream = self._scrub(_extract_message(resp))
        suffix = f" (Crynux said: {upstream})" if upstream else ""
        if CREDIT_RE.search(upstream) or sc == 402:
            return CrynuxError("credits", "Your Crynux account does not have enough credits for this task." + suffix, status_code=sc, detail=upstream)
        if sc in (401, 403):
            return CrynuxError("auth", "Crynux rejected the API key. Check CRYNUX_API_KEY and make sure CRYNUX_BASE_URL is your project's Base URL." + suffix, status_code=sc, detail=upstream)
        if sc == 429:
            return CrynuxError("rate_limit", "Crynux is rate limiting requests. The studio will retry shortly." + suffix, status_code=sc, retryable=True, detail=upstream)
        if sc == 404:
            return CrynuxError("not_found", "Crynux could not find that resource (HTTP 404). Check CRYNUX_BASE_URL." + suffix, status_code=sc, detail=upstream)
        if sc == 413:
            return CrynuxError("too_large", "The request was too large for Crynux. Try smaller reference files." + suffix, status_code=sc, detail=upstream)
        if sc >= 500 or sc == 408:
            return CrynuxError("server", f"Crynux had a server problem (HTTP {sc})." + suffix, status_code=sc, retryable=True, detail=upstream)
        if MODEL_RE.search(upstream):
            return CrynuxError("model_unavailable", "That model is not currently available on the Crynux network." + suffix, status_code=sc, detail=upstream)
        return CrynuxError("invalid_request", "Crynux rejected the request." + suffix, status_code=sc, detail=upstream)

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
            raise CrynuxError("not_configured", "Crynux is not configured. Set CRYNUX_API_KEY and CRYNUX_BASE_URL in .env and restart the backend.")
        url = f"{self.base_url}{path}"
        attempts = 4 if safe_retry else 2
        last: CrynuxError | None = None
        for attempt in range(attempts):
            try:
                resp = await self._http.request(method, url, json=json_body, timeout=timeout or self.timeout)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                last = CrynuxError("network", "Could not reach Crynux. Check your internet connection and CRYNUX_BASE_URL.", retryable=True)
            except httpx.TimeoutException:
                msg = "The request to Crynux timed out."
                if not safe_retry:
                    raise CrynuxError("timeout", msg + " The task may or may not have been created; check Generation History before retrying.", retryable=False)
                last = CrynuxError("timeout", msg, retryable=True)
            except httpx.HTTPError as exc:
                if not safe_retry:
                    raise CrynuxError("network", f"Network error while talking to Crynux ({type(exc).__name__}).")
                last = CrynuxError("network", f"Network error while talking to Crynux ({type(exc).__name__}).", retryable=True)
            else:
                if resp.status_code < 400:
                    return resp
                err = self._classify(resp)
                if not (err.retryable and safe_retry):
                    raise err
                last = err
            if attempt < attempts - 1:
                await asyncio.sleep(min(8.0, self.retry_base * (2**attempt)))
        assert last is not None
        raise last

    @staticmethod
    def _json(resp: httpx.Response) -> Any:
        try:
            return resp.json()
        except Exception:
            raise CrynuxError("bad_response", "Crynux returned a response that is not valid JSON.", detail=resp.text[:300])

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
            raise CrynuxError("bad_response", "Crynux accepted the request but did not return a task id.", detail=str(data)[:300])
        return str(task_id)

    async def get_status(self, task_id: str) -> TaskStatus:
        resp = await self._request("GET", f"/inference_tasks/{task_id}")
        data = self._json(resp)
        node = data.get("data", data) if isinstance(data, dict) else {}
        if not isinstance(node, dict):
            raise CrynuxError("bad_response", "Unexpected task status response from Crynux.", detail=str(data)[:300])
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
            if fallback_url and err.code not in ("auth", "not_configured"):
                try:
                    r = await self._public.get(fallback_url, timeout=self.download_timeout)
                    if r.status_code < 400:
                        return r.content
                except httpx.HTTPError:
                    pass
            raise
