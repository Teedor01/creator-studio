from __future__ import annotations

import logging

import httpx

from ..errors import register_secret

log = logging.getLogger("studio.telegram")


class TelegramError(Exception):
    def __init__(self, code: int, description: str, retry_after: int | None = None):
        super().__init__(f"Telegram API error {code}: {description}")
        self.code, self.description, self.retry_after = code, description, retry_after

    @property
    def permanent(self) -> bool:
        """The user blocked the bot, the chat does not exist, or the request itself is wrong: retrying cannot help."""
        return self.code in (400, 401, 403, 404) and self.retry_after is None


class TelegramBot:
    def __init__(self, token: str, api_base: str = "https://api.telegram.org", http: httpx.AsyncClient | None = None):
        register_secret(token)
        self._token, self._base = token, api_base.rstrip("/")
        self._owns = http is None
        self._http = http or httpx.AsyncClient()

    def __repr__(self) -> str:
        return "TelegramBot(<redacted>)"

    async def aclose(self) -> None:
        if self._owns:
            await self._http.aclose()

    async def call(self, method: str, payload: dict | None = None, files: dict | None = None) -> dict:
        url = f"{self._base}/bot{self._token}/{method}"
        try:
            if files:
                resp = await self._http.post(url, data={k: str(v) for k, v in (payload or {}).items()}, files=files, timeout=120)
            else:
                resp = await self._http.post(url, json=payload or {}, timeout=30)
        except httpx.HTTPError as exc:
            raise TelegramError(0, f"network error ({type(exc).__name__})", retry_after=1) from None
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code == 200 and body.get("ok"):
            return body.get("result")
        params = body.get("parameters") or {}
        raise TelegramError(resp.status_code if resp.status_code != 200 else int(body.get("error_code", 500)),
                            str(body.get("description", "unknown error"))[:200], retry_after=params.get("retry_after") or (1 if resp.status_code >= 500 else None))

    async def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None) -> dict:
        payload = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return await self.call("sendMessage", payload)

    async def _send_file(self, method: str, field: str, chat_id: int, data: bytes, filename: str, mime: str, caption: str | None) -> dict:
        payload = {"chat_id": chat_id}
        if caption:
            payload["caption"] = caption[:1000]
        return await self.call(method, payload, files={field: (filename, data, mime)})

    async def send_photo(self, chat_id, data, filename, mime, caption=None):
        return await self._send_file("sendPhoto", "photo", chat_id, data, filename, mime, caption)

    async def send_video(self, chat_id, data, filename, mime, caption=None):
        return await self._send_file("sendVideo", "video", chat_id, data, filename, mime, caption)

    async def send_document(self, chat_id, data, filename, mime, caption=None):
        return await self._send_file("sendDocument", "document", chat_id, data, filename, mime, caption)

    async def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        await self.call("answerCallbackQuery", {"callback_query_id": callback_id, **({"text": text} if text else {})})

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        await self.call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    async def set_webhook(self, url: str, secret_token: str) -> dict:
        return await self.call("setWebhook", {"url": url, "secret_token": secret_token, "allowed_updates": ["message", "callback_query"], "drop_pending_updates": False})

    async def set_menu_button(self, url: str, text: str = "Open Studio") -> dict:
        return await self.call("setChatMenuButton", {"menu_button": {"type": "web_app", "text": text, "web_app": {"url": url}}})

    async def set_commands(self) -> dict:
        cmds = [("start", "Welcome and open the studio"), ("studio", "Open the Creator Studio"), ("setkey", "How to connect your Crynux key"),
                ("changekey", "How to replace your Crynux key"), ("removekey", "Disconnect your Crynux key"), ("history", "Your recent creations"), ("help", "Show help")]
        return await self.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in cmds]})
