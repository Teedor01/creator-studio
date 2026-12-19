from __future__ import annotations

import logging
import re

from sqlalchemy import select

from ..models import Generation
from ..security.telegram_auth import TelegramIdentity
from .bot import TelegramBot, TelegramError

log = logging.getLogger("studio.bot")
_SECRETISH = re.compile(r"^\S{24,}$")
KEY_WARNING = ("Never send your Crynux API key in a chat. Connect it inside the Studio, where it is sent over HTTPS and stored encrypted.")

HELP = (
    "Crynux Creator Studio\n\n"
    "/studio  Open the Creator Studio\n"
    "/setkey  How to connect your own Crynux API key\n"
    "/changekey  How to replace your key\n"
    "/removekey  Disconnect your key\n"
    "/history  Your recent creations\n"
    "/help  This message\n\n"
    "You use your own Crynux API key, so every generation runs on your own Crynux account."
)


class BotHandlers:
    def __init__(self, ctx, bot: TelegramBot):
        self.ctx, self.bot = ctx, bot
        self._seen: list[int] = []

    def _app_button(self, text: str = "Open Studio") -> dict | None:
        url = self.ctx.settings.telegram_mini_app_url
        return {"inline_keyboard": [[{"text": text, "web_app": {"url": url}}]]} if url else None

    def _dedupe(self, update_id) -> bool:
        if not isinstance(update_id, int):
            return False
        if update_id in self._seen:
            return True
        self._seen.append(update_id)
        del self._seen[:-1000]
        return False

    async def handle_update(self, update: dict) -> None:
        if self._dedupe(update.get("update_id")):
            return
        try:
            if "callback_query" in update:
                await self._callback(update["callback_query"])
            elif "message" in update:
                await self._message(update["message"])
        except TelegramError as exc:
            log.warning("bot reply failed: %s", exc.description)
        except Exception:
            log.exception("bot update failed")

    # ---- helpers --------------------------------------------------------------------------------------------
    def _user_for(self, frm: dict, chat: dict):
        identity = TelegramIdentity(id=int(frm["id"]), auth_date=0, username=frm.get("username"), first_name=frm.get("first_name"),
                                    last_name=frm.get("last_name"), language_code=frm.get("language_code"))
        private = chat.get("type") == "private"
        return self.ctx.users.upsert_telegram(identity, chat_id=int(chat["id"]) if private else None)

    async def _reply(self, chat_id: int, text: str, markup: dict | None = None) -> None:
        await self.bot.send_message(chat_id, text, markup)

    async def _message(self, msg: dict) -> None:
        chat, frm = msg.get("chat") or {}, msg.get("from") or {}
        if chat.get("type") != "private" or not frm.get("id") or frm.get("is_bot"):
            return                                                   # the bot works in private chats only
        text = (msg.get("text") or "").strip()
        user = self._user_for(frm, chat)
        chat_id = int(chat["id"])
        cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if cmd == "/start":
            cred = self.ctx.creds.status(user.id)
            nxt = ("Open the Studio to start creating." if cred["connected"]
                   else "First, connect your own Crynux API key inside the Studio. It is stored encrypted and only used for your own generations.")
            await self._reply(chat_id, f"Welcome to Crynux Creator Studio.\n\n{nxt}",
                              self._app_button() or None)
            if not self.ctx.settings.telegram_mini_app_url:
                await self._reply(chat_id, "The Studio link has not been configured by the operator yet.")
        elif cmd == "/help":
            await self._reply(chat_id, HELP)
        elif cmd == "/studio":
            await self._reply(chat_id, "Open the Creator Studio:", self._app_button())
        elif cmd in ("/setkey", "/changekey"):
            verb = "connect" if cmd == "/setkey" else "replace"
            await self._reply(chat_id, f"To {verb} your Crynux API key, open the Studio and go to Settings. {KEY_WARNING}", self._app_button("Open Settings"))
        elif cmd == "/removekey":
            if not self.ctx.creds.status(user.id)["connected"] and self.ctx.creds.status(user.id)["status"] == "not_connected":
                await self._reply(chat_id, "No Crynux key is connected to your account.")
            else:
                await self._reply(chat_id, "Remove your Crynux API key? Jobs still running will stop being tracked.",
                                  {"inline_keyboard": [[{"text": "Remove key", "callback_data": "rmkey:yes"}, {"text": "Cancel", "callback_data": "rmkey:no"}]]})
        elif cmd == "/history":
            await self._reply(chat_id, self._history(user.id), self._app_button())
        elif text and _SECRETISH.match(text):
            try:
                await self.bot.delete_message(chat_id, int(msg["message_id"]))
            except TelegramError:
                pass
            await self._reply(chat_id, f"That looked like a secret, so I tried to delete it. {KEY_WARNING} If it was your Crynux key, replace it in the Studio.", self._app_button())
        else:
            await self._reply(chat_id, "Send /help to see what I can do.")

    async def _callback(self, cb: dict) -> None:
        frm, msg = cb.get("from") or {}, cb.get("message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") != "private" or not frm.get("id") or str(frm["id"]) != str(chat.get("id")):
            return
        user = self._user_for(frm, chat)                              # the acting user is the Telegram sender, nothing else
        if cb.get("data") == "rmkey:yes":
            removed = self.ctx.creds.remove(user.id)
            await self.bot.answer_callback(cb["id"], "Key removed" if removed else "No key was connected")
            await self._reply(int(chat["id"]), "Your Crynux key has been removed." if removed else "No Crynux key was connected.")
        else:
            await self.bot.answer_callback(cb["id"], "Cancelled")

    def _history(self, user_id: str) -> str:
        with self.ctx.sessions() as s:
            rows = s.scalars(select(Generation).where(Generation.user_id == user_id).order_by(Generation.created_at.desc()).limit(5)).all()
        if not rows:
            return "You have no creations yet."
        lines = [f"{'Image' if g.kind == 'image' else 'Video'} · {g.status} · {(g.prompt or '').strip()[:40] or g.model}" for g in rows]
        return "Your recent creations:\n\n" + "\n".join(lines)
