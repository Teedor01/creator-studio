from __future__ import annotations

import os
import tempfile

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select, text

from .. import limits
from ..deps import CurrentUser, current_user
from ..models import Generation
from ..schemas import SettingsIn
from .credentials import run_connection_test

router = APIRouter(prefix="/api")


@router.get("/health")
def health():
    """Liveness: the process is up."""
    return {"status": "ok"}


@router.get("/health/ready")
def ready(request: Request, response: Response):
    """Readiness: the database answers and the data directory is writable. Reveals no secrets."""
    ctx = request.app.state.ctx
    checks = {}
    try:
        with ctx.sessions() as s:
            s.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
    try:
        fd, name = tempfile.mkstemp(dir=ctx.settings.data_dir, prefix=".ready-")
        os.close(fd)
        os.unlink(name)
        checks["data_dir"] = "ok"
    except OSError:
        checks["data_dir"] = "error"
    checks["telegram_auth"] = "configured" if ctx.settings.telegram_configured else "not_configured"
    ok = checks["database"] == "ok" and checks["data_dir"] == "ok"
    response.status_code = 200 if ok else 503
    return {"status": "ready" if ok else "unavailable", "checks": checks}


@router.get("/config/status")
def config_status(request: Request, response: Response, user: CurrentUser = Depends(current_user)):
    """The signed-in user's own connection status. Never contains the key or any part of it."""
    ctx = request.app.state.ctx
    response.headers["Cache-Control"] = "no-store"
    cred = ctx.creds.status(user.id)
    return {
        "configured": cred["connected"],
        "has_api_key": cred["status"] != "not_connected",
        "has_base_url": cred["status"] != "not_connected",
        "base_url": cred["base_url_host"],
        "credential": cred,
        "task_version": ctx.settings.task_version,
        "max_image_bytes": limits.MAX_IMAGE_BYTES,
        "warnings": [] if cred["connected"] else (["Your Crynux key was rejected. Replace it in Settings."] if cred["status"] == "invalid" else ["Connect your Crynux API key in Settings."]),
    }


@router.post("/config/test")
async def config_test(request: Request, response: Response, user: CurrentUser = Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"
    return await run_connection_test(request.app.state.ctx, user.id)


@router.get("/models")
async def models(request: Request, refresh: bool = False, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    return {
        "image": await ctx.catalog.get(user.id, "image", refresh),
        "video": await ctx.catalog.get(user.id, "video", refresh),
        "settings": ctx.app_settings.all(user.id),
    }


@router.get("/credits")
def credits(request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    with ctx.sessions() as s:
        counts = {(k, st): n for k, st, n in s.execute(select(Generation.kind, Generation.status, func.count()).where(Generation.user_id == user.id).group_by(Generation.kind, Generation.status))}
        units = 0
        for g in s.scalars(select(Generation).where(Generation.user_id == user.id, Generation.kind == "video", Generation.status == "completed")):
            cfg = ((g.submitted or {}).get("task_args") or {}).get("task_config") or {}
            try:
                units += cfg["width"] * cfg["height"] * cfg["num_frames"] * cfg["steps"]
            except KeyError:
                pass
    def n(kind, status=None):
        return sum(v for (k, st), v in counts.items() if k == kind and (status is None or st == status))
    return {
        "available": False,
        "message": "Crynux does not document a credits or usage API, so your balance cannot be shown here. Check the Crynux AS dashboard.",
        "local_usage": {
            "images_total": n("image"), "images_completed": n("image", "completed"), "images_failed": n("image", "failed"),
            "videos_total": n("video"), "videos_completed": n("video", "completed"), "videos_failed": n("video", "failed"),
            "video_fee_units_estimate": units,
            "video_fee_units_note": "width x height x frames x steps for completed videos, the unit the docs say Crynux AS bills on.",
        },
    }


@router.get("/settings")
def get_settings_route(request: Request, user: CurrentUser = Depends(current_user)):
    return request.app.state.ctx.app_settings.all(user.id)


@router.put("/settings")
def put_settings(body: SettingsIn, request: Request, user: CurrentUser = Depends(current_user)):
    values = {k: v for k, v in body.model_dump().items() if k in body.model_fields_set}
    return request.app.state.ctx.app_settings.update(user.id, values)
