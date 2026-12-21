from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..config import Settings
from ..models import Prompt, User, utcnow
from ..security.telegram_auth import TelegramIdentity
from ..seed_prompts import SEEDS

log = logging.getLogger("studio.users")


def seed_prompts_for(session, user_id: str) -> None:
    """Every user gets their own copy of the example prompts, so editing or deleting one never affects anyone else."""
    for title, cat, kind, text, neg, notes in SEEDS:
        session.add(Prompt(user_id=user_id, title=title, category=cat, kind=kind, text=text, negative_text=neg, notes=notes, is_example=1))


class UserService:
    def __init__(self, sessions, settings: Settings):
        self._db, self.settings = sessions, settings

    def get(self, user_id: str) -> User | None:
        with self._db() as s:
            return s.get(User, user_id)

    def by_telegram_id(self, telegram_id: int) -> User | None:
        with self._db() as s:
            return s.scalar(select(User).where(User.telegram_id == telegram_id))

    def legacy_owner(self) -> User | None:
        with self._db() as s:
            return s.scalar(select(User).where(User.provider == "legacy"))

    # ---- Telegram ---------------------------------------------------------------------------------
    def upsert_telegram(self, identity: TelegramIdentity, *, chat_id: int | None = None) -> User:
        for _ in range(2):
            try:
                return self._upsert_telegram(identity, chat_id)
            except IntegrityError:        # two first sign-ins raced; the loser simply finds the winner's row
                continue
        raise RuntimeError("could not create the user")

    def _upsert_telegram(self, identity: TelegramIdentity, chat_id: int | None) -> User:
        with self._db() as s:
            u = s.scalar(select(User).where(User.telegram_id == identity.id))
            if u is None:
                claim = None
                if self.settings.owner_telegram_id and identity.id == self.settings.owner_telegram_id:
                    # The one place pre-existing single-owner data can be reached: an explicit, operator-configured Telegram id.
                    claim = s.scalar(select(User).where(User.provider == "legacy", User.telegram_id.is_(None)))
                if claim is not None:
                    u = claim
                    u.provider = "telegram"
                    u.telegram_id = identity.id
                    log.info("Legacy owner account linked to the configured Telegram owner")
                else:
                    u = User(provider="telegram", telegram_id=identity.id)
                    s.add(u)
                    s.flush()
                    seed_prompts_for(s, u.id)
            u.telegram_username = identity.username
            u.display_name = identity.display_name
            if identity.allows_write_to_pm:
                u.telegram_can_write = 1
            if chat_id is not None:
                u.telegram_chat_id = chat_id
                u.telegram_can_write = 1
            u.last_login_at = utcnow()
            s.commit()
            return u

    def set_notifications_blocked(self, user_id: str) -> None:
        with self._db() as s:
            u = s.get(User, user_id)
            if u:
                u.telegram_can_write = 0
                s.commit()

    # ---- development accounts (never reachable in production: the route is not registered) --------------
    def dev_user(self, handle: str | None) -> User:
        with self._db() as s:
            if not handle or handle == "owner":
                u = s.scalar(select(User).where(User.provider == "legacy"))
                if u is None:
                    u = User(provider="legacy", display_name="Local owner")
                    s.add(u)
                    s.flush()
                    seed_prompts_for(s, u.id)
            else:
                u = s.scalar(select(User).where(User.dev_handle == handle))
                if u is None:
                    u = User(provider="dev", dev_handle=handle, display_name=f"dev:{handle}")
                    s.add(u)
                    s.flush()
                    seed_prompts_for(s, u.id)
            u.last_login_at = utcnow()
            s.commit()
            return u
