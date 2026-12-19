from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..config import Settings
from ..errors import scrub
from ..models import Generation, Media, Notification, User, UserSetting, utcnow
from ..services.media import MediaStore
from .bot import TelegramBot, TelegramError

log = logging.getLogger("studio.notify")
PHOTO_MAX = 9 * 1024 * 1024
FILE_MAX = 45 * 1024 * 1024


class Notifier:
    def __init__(self, sessions, settings: Settings, bot: TelegramBot | None, store: MediaStore):
        self._db, self.settings, self.bot, self.store = sessions, settings, bot, store
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task | None = None

    # ---- queueing (called from job code) ------------------------------------------------------------------
    def enqueue(self, gen_id: str, event: str) -> None:
        if self.bot is None:
            return
        with self._db() as s:
            g = s.get(Generation, gen_id)
            if not g or (event == "failed" and g.error_code == "cancelled"):
                return
            u = s.get(User, g.user_id)
            if not u or not u.telegram_id or u.telegram_can_write == 0:
                return
            pref = s.get(UserSetting, (u.id, "telegram_notifications"))
            if pref and pref.value.get("v") is False:
                return
            s.add(Notification(user_id=g.user_id, generation_id=gen_id, event=event))
            try:
                s.commit()
            except IntegrityError:
                s.rollback()
                return
        if self._wake:
            self._wake.set()

    # ---- worker -------------------------------------------------------------------------------------------------
    def start(self) -> None:
        if self.bot is None or self._task:
            return
        self._wake = asyncio.Event()
        self._task = asyncio.get_running_loop().create_task(self._run(), name="telegram-notifier")
        self._wake.set()

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await self.process_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("notification worker iteration failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=10)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def process_due(self, limit: int = 20) -> int:
        if self.bot is None:
            return 0
        with self._db() as s:
            ids = list(s.scalars(select(Notification.id).where(Notification.status == "pending", Notification.next_attempt_at <= utcnow())
                                 .order_by(Notification.created_at).limit(limit)))
        for nid in ids:
            await self._deliver(nid)
        return len(ids)

    def _finish(self, nid: str, status: str, error: str | None = None, retry_in: float | None = None) -> None:
        with self._db() as s:
            n = s.get(Notification, nid)
            if not n:
                return
            n.attempts += 1
            n.last_error = scrub(error)[:500] if error else None
            if status == "retry":
                if n.attempts >= self.settings.telegram_notify_max_attempts:
                    n.status = "failed"
                else:
                    n.next_attempt_at = utcnow() + timedelta(seconds=retry_in or min(900, 15 * 2 ** n.attempts))
            else:
                n.status = status
                if status == "sent":
                    n.sent_at = utcnow()
            s.commit()

    async def _deliver(self, nid: str) -> None:
        with self._db() as s:
            n = s.get(Notification, nid)
            g = s.get(Generation, n.generation_id) if n else None
            u = s.get(User, n.user_id) if n else None
            media = list(s.scalars(select(Media).where(Media.generation_id == g.id, Media.user_id == g.user_id).order_by(Media.idx))) if g else []
        if not (n and g and u) or g.user_id != n.user_id or u.id != n.user_id:        # ownership must line up end to end
            return self._finish(nid, "skipped", "ownership mismatch")
        chat_id = u.telegram_chat_id or u.telegram_id
        if not chat_id:
            return self._finish(nid, "skipped", "user has no Telegram chat")
        try:
            await self._send(n.event, g, media, chat_id)
            self._finish(nid, "sent")
        except TelegramError as exc:
            if exc.code == 403:
                self._mark_blocked(u.id)
            if exc.permanent:
                self._finish(nid, "failed", str(exc))
            else:
                self._finish(nid, "retry", str(exc), retry_in=exc.retry_after if (exc.retry_after or 0) > 1 else None)
        except Exception as exc:
            log.exception("notification %s failed unexpectedly", nid[:8])
            self._finish(nid, "retry", f"{type(exc).__name__}: {exc}")

    def _mark_blocked(self, user_id: str) -> None:
        with self._db() as s:
            u = s.get(User, user_id)
            if u:
                u.telegram_can_write = 0
                s.commit()

    async def _send(self, event: str, g: Generation, media: list[Media], chat_id: int) -> None:
        bot = self.bot
        label = "image" if g.kind == "image" else "video"
        if event == "started":
            await bot.send_message(chat_id, f"Your {label} is being generated with {g.model}. I will message you when it is done.")
        elif event == "failed":
            reason = scrub(g.error_message or "Crynux reported a failure.")[:600]
            await bot.send_message(chat_id, f"Your {label} could not be generated.\n\n{reason}", self._open_button())
        else:
            await bot.send_message(chat_id, f"Your {label} is ready.", self._open_button())
            for m in media[:4]:
                path = self.store.path(m.rel_path)
                if not path.exists():
                    continue
                size = path.stat().st_size
                if size > FILE_MAX:
                    await bot.send_message(chat_id, "That file is too large to send in chat. Open the studio to view and download it.", self._open_button())
                    continue
                data = path.read_bytes()
                name = f"creation-{g.id[:8]}-{m.idx + 1}{path.suffix}"
                if g.kind == "video":
                    await bot.send_video(chat_id, data, name, m.mime)
                elif size <= PHOTO_MAX and (m.width or 0) + (m.height or 0) < 10000:
                    await bot.send_photo(chat_id, data, name, m.mime)
                else:
                    await bot.send_document(chat_id, data, name, m.mime)

    def _open_button(self) -> dict | None:
        url = self.settings.telegram_mini_app_url
        return {"inline_keyboard": [[{"text": "Open Studio", "web_app": {"url": url}}]]} if url else None
