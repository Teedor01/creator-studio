from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from ..config import valid_dev_handle
from ..deps import CurrentUser, current_user, origin_allowed, session_from_request
from ..errors import StudioHTTPError
from ..security.telegram_auth import InitDataError, TelegramNotConfigured, validate_init_data

log = logging.getLogger("studio.auth")
router = APIRouter(prefix="/api/auth")


class TelegramLogin(BaseModel):
    init_data: str


class DevLogin(BaseModel):
    handle: str | None = None


def _public_user(user) -> dict:
    return {"id": user.id, "display_name": user.display_name, "provider": user.provider,
            "telegram_username": getattr(user, "telegram_username", None)}


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _start_session(request: Request, response: Response, user) -> dict:
    ctx = request.app.state.ctx
    st = ctx.settings
    token, session_id = ctx.auth_sessions.create(user.id)
    response.set_cookie(st.cookie_name, token, max_age=st.session_ttl_seconds, httponly=True, secure=st.cookie_secure,
                        samesite=st.cookie_samesite, path="/")
    _no_store(response)
    return {"user": _public_user(user), "csrf_token": ctx.auth_sessions.csrf_token(session_id), "credential": ctx.creds.status(user.id)}


@router.get("/config")
def auth_config(request: Request, response: Response):
    st = request.app.state.ctx.settings
    _no_store(response)
    return {"telegram": st.telegram_configured, "dev": st.dev_auth_allowed, "production": st.is_production,
            "bot_username": st.telegram_bot_username or None}


@router.post("/telegram")
def login_telegram(body: TelegramLogin, request: Request, response: Response):
    ctx = request.app.state.ctx
    if not origin_allowed(request):
        raise StudioHTTPError(403, "origin_not_allowed", "This request came from an origin that is not allowed.", category="auth_error")
    try:
        identity = validate_init_data(body.init_data, ctx.settings.bot_token, max_age_seconds=ctx.settings.telegram_auth_max_age_seconds)
    except TelegramNotConfigured as exc:
        raise StudioHTTPError(503, exc.code, exc.message, category="configuration_error") from None
    except InitDataError as exc:
        log.info("Telegram sign-in refused: %s", exc.code)
        raise StudioHTTPError(401, exc.code, exc.message, category="auth_error", hint="Close the Mini App and open it again from the bot.") from None
    user = ctx.users.upsert_telegram(identity)
    return _start_session(request, response, user)


@router.post("/dev")
def login_dev(body: DevLogin, request: Request, response: Response):
    """Development sign-in. Only reachable when the server is NOT in production (otherwise the route does not exist)."""
    ctx = request.app.state.ctx
    if not ctx.settings.dev_auth_allowed:
        raise StudioHTTPError(404, "not_found", "Not found.")
    if not origin_allowed(request):
        raise StudioHTTPError(403, "origin_not_allowed", "This request came from an origin that is not allowed.", category="auth_error")
    handle = (body.handle or "").strip().lower() or None
    if handle and handle != "owner" and not valid_dev_handle(handle):
        raise StudioHTTPError(422, "invalid_handle", "A development handle uses 1 to 32 letters, digits, - or _.")
    return _start_session(request, response, ctx.users.dev_user(handle))


@router.get("/session")
def session(request: Request, response: Response, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    _no_store(response)
    row = ctx.users.get(user.id)
    return {"user": _public_user(row), "csrf_token": ctx.auth_sessions.csrf_token(user.session_id), "credential": ctx.creds.status(user.id)}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    """Idempotent. Revokes the server-side session and clears the cookie. Requires the CSRF token when a session exists."""
    ctx = request.app.state.ctx
    info = session_from_request(request)
    if info is not None:
        if not origin_allowed(request) or not ctx.auth_sessions.csrf_ok(info.session_id, request.headers.get("x-csrf-token")):
            raise StudioHTTPError(403, "csrf_failed", "The request could not be verified. Reload the page and try again.", category="auth_error")
        ctx.auth_sessions.revoke(request.cookies.get(ctx.settings.cookie_name))
    st = ctx.settings
    response.delete_cookie(st.cookie_name, path="/", secure=st.cookie_secure, httponly=True, samesite=st.cookie_samesite)
    _no_store(response)
    response.status_code = 204
    return response
