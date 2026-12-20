from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import or_, select

from ..deps import CurrentUser, current_user
from ..models import Prompt
from ..schemas import PromptIn
from ..seed_prompts import CATEGORIES
from ..services import serialize

router = APIRouter(prefix="/api/prompts")


def _owned(s, prompt_id: str, user_id: str) -> Prompt | None:
    return s.scalar(select(Prompt).where(Prompt.id == prompt_id, Prompt.user_id == user_id))


@router.get("/categories")
def categories(request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.ctx.sessions() as s:
        used = set(s.scalars(select(Prompt.category).where(Prompt.user_id == user.id)))
    return sorted(set(CATEGORIES) | used, key=lambda c: (c not in CATEGORIES, CATEGORIES.index(c) if c in CATEGORIES else 0, c))


@router.get("")
def list_prompts(request: Request, category: str | None = None, kind: str | None = None, q: str | None = None, user: CurrentUser = Depends(current_user)):
    cond = [Prompt.user_id == user.id]
    if category:
        cond.append(Prompt.category == category)
    if kind in ("image", "video"):
        cond.append(Prompt.kind.in_((kind, "any")))
    if q:
        like = f"%{q.strip()}%"
        cond.append(or_(Prompt.title.ilike(like), Prompt.text.ilike(like)))
    with request.app.state.ctx.sessions() as s:
        rows = s.scalars(select(Prompt).where(*cond).order_by(Prompt.is_example, Prompt.updated_at.desc())).all()
        return [serialize.prompt_dict(p) for p in rows]


@router.post("", status_code=201)
def create_prompt(body: PromptIn, request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.ctx.sessions() as s:
        p = Prompt(user_id=user.id, **body.model_dump())
        s.add(p)
        s.commit()
        return serialize.prompt_dict(p)


@router.put("/{prompt_id}")
def update_prompt(prompt_id: str, body: PromptIn, request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.ctx.sessions() as s:
        p = _owned(s, prompt_id, user.id)
        if not p:
            raise HTTPException(404, "Prompt not found.")
        for k, v in body.model_dump().items():
            setattr(p, k, v)
        p.is_example = 0
        s.commit()
        return serialize.prompt_dict(p)


@router.post("/{prompt_id}/duplicate", status_code=201)
def duplicate_prompt(prompt_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.ctx.sessions() as s:
        p = _owned(s, prompt_id, user.id)
        if not p:
            raise HTTPException(404, "Prompt not found.")
        copy = Prompt(user_id=user.id, title=f"{p.title} (copy)", category=p.category, kind=p.kind, text=p.text, negative_text=p.negative_text, notes=p.notes)
        s.add(copy)
        s.commit()
        return serialize.prompt_dict(copy)


@router.delete("/{prompt_id}", status_code=204)
def delete_prompt(prompt_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    with request.app.state.ctx.sessions() as s:
        p = _owned(s, prompt_id, user.id)
        if p:
            s.delete(p)
            s.commit()
