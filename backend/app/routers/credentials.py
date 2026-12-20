from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ..crynux.catalog import extract_rows
from ..crynux.client import CrynuxError
from ..deps import CurrentUser, current_user
from ..schemas import CredentialIn

router = APIRouter(prefix="/api/credentials")


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.get("")
def get_status(request: Request, response: Response, user: CurrentUser = Depends(current_user)):
    _no_store(response)
    return request.app.state.ctx.creds.status(user.id)


@router.put("")
async def connect(body: CredentialIn, request: Request, response: Response, user: CurrentUser = Depends(current_user)):
    _no_store(response)
    return await request.app.state.ctx.creds.connect(user.id, body.api_key, body.base_url)


@router.delete("", status_code=204)
def remove(request: Request, response: Response, user: CurrentUser = Depends(current_user)):
    request.app.state.ctx.creds.remove(user.id)
    _no_store(response)
    response.status_code = 204
    return response


async def run_connection_test(ctx, user_id: str) -> dict:
    """Re-check the stored key against both Crynux catalogs. A pass repairs a key that was marked invalid."""
    try:
        client = ctx.creds.client_for(user_id, allow_invalid=True)
    except CrynuxError as err:
        return {"ok": False, "configured": err.code != "not_configured", "message": err.message, "error": err.to_dict(), "checks": []}
    checks = []
    for kind in ("image", "video"):
        try:
            rows = extract_rows(await client.list_models(kind))
            checks.append({"name": f"{kind} model catalog", "ok": True, "detail": f"{len(rows)} loaded model rows"})
        except CrynuxError as err:
            if err.code == "auth":
                ctx.creds.mark_invalid(user_id)
            checks.append({"name": f"{kind} model catalog", "ok": False, "code": err.code, "detail": err.message, "error": err.to_dict()})
    ok = all(c["ok"] for c in checks)
    if ok:
        ctx.creds.mark_valid(user_id)
    return {
        "ok": ok, "configured": True,
        "message": "Connected. The API key authenticated successfully." if ok else next(c["detail"] for c in checks if not c["ok"]),
        "error": None if ok else next(c["error"] for c in checks if not c["ok"]),
        "checks": checks,
    }


@router.post("/test")
async def test(request: Request, response: Response, user: CurrentUser = Depends(current_user)):
    _no_store(response)
    return await run_connection_test(request.app.state.ctx, user.id)
