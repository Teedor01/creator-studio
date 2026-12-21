from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import Request

from .errors import StudioHTTPError

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "x-csrf-token"


@dataclass(frozen=True)
class CurrentUser:
    id: str
    session_id: str
    provider: str
    telegram_id: int | None
    display_name: str | None


def origin_allowed(request: Request) -> bool:
    """Browsers attach Origin to cross-site and state-changing requests. If present it must be ours or an allowed origin."""
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return origin is None           # a literal "null" origin (sandboxed frames, redirects) is never accepted
    ctx = request.app.state.ctx
    origin = origin.rstrip("/")
    if origin in ctx.settings.origins:
        return True
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    return urlsplit(origin).netloc.lower() == host.lower().split(",")[0].strip()


def not_authenticated(message: str = "Sign in to continue.") -> StudioHTTPError:
    return StudioHTTPError(401, "not_authenticated", message, category="auth_error", hint="Open the studio again to sign in.")


def session_from_request(request: Request):
    ctx = request.app.state.ctx
    return ctx.auth_sessions.resolve(request.cookies.get(ctx.settings.cookie_name))


def current_user(request: Request) -> CurrentUser:
    ctx = request.app.state.ctx
    info = session_from_request(request)
    if info is None:
        raise not_authenticated()
    if request.method not in SAFE_METHODS:
        if not origin_allowed(request):
            raise StudioHTTPError(403, "origin_not_allowed", "This request came from an origin that is not allowed.", category="auth_error")
        if not ctx.auth_sessions.csrf_ok(info.session_id, request.headers.get(CSRF_HEADER)):
            raise StudioHTTPError(403, "csrf_failed", "The request could not be verified. Reload the page and try again.", category="auth_error",
                                  hint="Reload the studio so a fresh security token is issued.")
    user = ctx.users.get(info.user_id)
    if user is None:
        raise not_authenticated()
    request.state.user_id = user.id
    return CurrentUser(user.id, info.session_id, user.provider, user.telegram_id, user.display_name)
