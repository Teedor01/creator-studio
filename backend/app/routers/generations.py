from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select

from ..deps import CurrentUser, current_user
from ..models import Experiment, Generation, Media
from ..schemas import ExperimentIn, ImageGenRequest, RegenerateRequest, VideoGenRequest
from ..services import serialize
from ..services.jobs import ACTIVE

router = APIRouter(prefix="/api/generations")


def _owned_generation(s, gen_id: str, user_id: str) -> Generation | None:
    """The one ownership query. A creation that is someone else's is indistinguishable from one that does not exist."""
    return s.scalar(select(Generation).where(Generation.id == gen_id, Generation.user_id == user_id))


def _detail_response(ctx, gid: str, user_id: str) -> dict:
    with ctx.sessions() as s:
        g = _owned_generation(s, gid, user_id)
        return serialize.detail(s, g, ctx.inputs)


@router.post("/images", status_code=202)
async def create_image(req: ImageGenRequest, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    gid, _ = await ctx.gens.create_image(req, user.id)
    return _detail_response(ctx, gid, user.id)


@router.post("/videos", status_code=202)
async def create_video(req: VideoGenRequest, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    gid, _ = await ctx.gens.create_video(req, user.id)
    return _detail_response(ctx, gid, user.id)


@router.post("/image-to-video", status_code=202)
async def create_image_to_video(req: VideoGenRequest, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    gid, _ = await ctx.gens.create_video(req, user.id, require_image=True)
    return _detail_response(ctx, gid, user.id)


@router.get("")
def list_generations(
    request: Request, kind: str | None = None, status: str | None = None,
    experiments: bool = False, q: str | None = None, limit: int = 60, offset: int = 0,
    user: CurrentUser = Depends(current_user),
):
    ctx = request.app.state.ctx
    limit = max(1, min(limit, 200))
    cond = [Generation.user_id == user.id]
    if kind in ("image", "video"):
        cond.append(Generation.kind == kind)
    if status == "successful":
        cond.append(Generation.status == "completed")
    elif status == "active":
        cond.append(Generation.status.in_(ACTIVE))
    elif status in ("failed", "completed", "pending", "queued", "processing"):
        cond.append(Generation.status == status)
    if experiments:
        cond.append(Generation.id.in_(select(Experiment.generation_id).where(Experiment.user_id == user.id)))
    if q:
        like = f"%{q.strip()}%"
        cond.append(or_(Generation.prompt.ilike(like), Generation.model.ilike(like)))
    with ctx.sessions() as s:
        total = s.scalar(select(func.count()).select_from(Generation).where(*cond)) or 0
        rows = s.scalars(select(Generation).where(*cond).order_by(Generation.created_at.desc()).limit(limit).offset(offset)).all()
        ids = [g.id for g in rows]
        media: dict[str, list[Media]] = {}
        exp_ids: set[str] = set()
        if ids:
            for m in s.scalars(select(Media).where(Media.generation_id.in_(ids), Media.user_id == user.id)):
                media.setdefault(m.generation_id, []).append(m)
            exp_ids = set(s.scalars(select(Experiment.generation_id).where(Experiment.generation_id.in_(ids), Experiment.user_id == user.id)))
        return {"total": total, "items": [serialize.summary(g, media.get(g.id, []), g.id in exp_ids) for g in rows]}


@router.get("/{gen_id}")
def get_generation(gen_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    with ctx.sessions() as s:
        g = _owned_generation(s, gen_id, user.id)
        if not g:
            raise HTTPException(404, "Creation not found.")
        return serialize.detail(s, g, ctx.inputs)


@router.get("/{gen_id}/media")
def list_media(gen_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    with ctx.sessions() as s:
        if not _owned_generation(s, gen_id, user.id):
            raise HTTPException(404, "Creation not found.")
        rows = s.scalars(select(Media).where(Media.generation_id == gen_id, Media.user_id == user.id).order_by(Media.idx)).all()
        return [serialize.media_dict(m) for m in rows]


@router.get("/{gen_id}/media/{index}/file")
def media_file(gen_id: str, index: int, request: Request, download: bool = False, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    with ctx.sessions() as s:
        m = s.scalar(select(Media).where(Media.generation_id == gen_id, Media.idx == index, Media.user_id == user.id))
    if not m:
        raise HTTPException(404, "That file does not exist.")
    path = ctx.store.path(m.rel_path)
    if not path.exists():
        raise HTTPException(404, "The file is missing from disk.")
    name = f"crynux-{gen_id[:8]}-{index + 1}{path.suffix}"
    return FileResponse(
        path, media_type=m.mime, filename=name if download else None,
        content_disposition_type="attachment" if download else "inline",
    )


@router.post("/{gen_id}/regenerate", status_code=202)
async def regenerate(gen_id: str, body: RegenerateRequest, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    gid, _ = await ctx.gens.regenerate(gen_id, user.id, body.same_seed, body.client_request_id)
    return _detail_response(ctx, gid, user.id)


@router.post("/{gen_id}/cancel")
def cancel_generation(gen_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    if not ctx.gens.cancel(gen_id, user.id):
        raise HTTPException(404, "Creation not found.")
    return _detail_response(ctx, gen_id, user.id)


@router.delete("/{gen_id}", status_code=204)
def delete_generation(gen_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    if not request.app.state.ctx.gens.delete(gen_id, user.id):
        raise HTTPException(404, "Creation not found.")


@router.put("/{gen_id}/experiment")
def put_experiment(gen_id: str, body: ExperimentIn, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    with ctx.sessions() as s:
        if not _owned_generation(s, gen_id, user.id):
            raise HTTPException(404, "Creation not found.")
        exp = s.scalar(select(Experiment).where(Experiment.generation_id == gen_id, Experiment.user_id == user.id))
        if exp:
            for k, v in body.model_dump().items():
                setattr(exp, k, v)
        else:
            exp = Experiment(generation_id=gen_id, user_id=user.id, **body.model_dump())
            s.add(exp)
        s.commit()
        return serialize.experiment_dict(exp)


@router.delete("/{gen_id}/experiment", status_code=204)
def delete_experiment(gen_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    with ctx.sessions() as s:
        exp = s.scalar(select(Experiment).where(Experiment.generation_id == gen_id, Experiment.user_id == user.id))
        if exp:
            s.delete(exp)
            s.commit()
