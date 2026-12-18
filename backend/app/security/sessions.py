from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, select, update

from ..models import User, UserSession, utcnow

TOUCH_EVERY = timedelta(minutes=1)


@dataclass(frozen=True)
class SessionInfo:
    session_id: str
    user_id: str


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SessionService:
    def __init__(self, sessions, ttl_seconds: int, app_secret: str):
        self._db, self.ttl, self._secret = sessions, ttl_seconds, app_secret.encode("utf-8")

    def create(self, user_id: str) -> tuple[str, str]:
        """Returns (cookie token, session id)."""
        token = secrets.token_urlsafe(32)
        now = utcnow()
        with self._db() as s:
            row = UserSession(token_hash=_hash(token), user_id=user_id, created_at=now, last_seen_at=now,
                              expires_at=now + timedelta(seconds=self.ttl))
            s.add(row)
            s.execute(delete(UserSession).where(UserSession.expires_at < now - timedelta(days=1)))   # housekeeping
            s.commit()
            return token, row.id

    def resolve(self, token: str | None) -> SessionInfo | None:
        if not token or len(token) > 256:
            return None
        now = utcnow()
        with self._db() as s:
            row = s.scalar(select(UserSession).where(UserSession.token_hash == _hash(token)))
            if not row or row.revoked_at is not None or row.expires_at <= now:
                return None
            if now - row.last_seen_at > TOUCH_EVERY:
                s.execute(update(UserSession).where(UserSession.id == row.id).values(last_seen_at=now))
                s.commit()
            return SessionInfo(row.id, row.user_id)

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        with self._db() as s:
            s.execute(update(UserSession).where(UserSession.token_hash == _hash(token)).values(revoked_at=utcnow()))
            s.commit()

    def revoke_all(self, user_id: str) -> None:
        with self._db() as s:
            s.execute(update(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
            s.commit()

    def csrf_token(self, session_id: str) -> str:
        return hmac.new(self._secret, f"csrf:{session_id}".encode("utf-8"), hashlib.sha256).hexdigest()

    def csrf_ok(self, session_id: str, presented: str | None) -> bool:
        return bool(presented) and hmac.compare_digest(self.csrf_token(session_id), presented)
