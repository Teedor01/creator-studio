from __future__ import annotations

import hmac

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/telegram")


@router.post("/webhook")
async def webhook(request: Request):
    ctx = request.app.state.ctx
    secret = ctx.settings.webhook_secret
    if ctx.bot is None or not secret:
        raise HTTPException(404, "Not found.")
    given = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not hmac.compare_digest(given.encode(), secret.encode()):
        raise HTTPException(403, "Forbidden.")
    try:
        update = await request.json()
    except ValueError:
        return {"ok": True}
    if isinstance(update, dict):
        await ctx.bot_handlers.handle_update(update)
    return {"ok": True}
