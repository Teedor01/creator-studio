from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from ..models import Experiment, Generation, Media, Prompt, Upload
from .media_inputs import MediaInputs


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def media_dict(m: Media) -> dict:
    base = f"/api/generations/{m.generation_id}/media/{m.idx}/file"
    return {
        "index": m.idx, "mime": m.mime, "size_bytes": m.size_bytes, "width": m.width,
        "height": m.height, "duration": m.duration, "url": base, "download_url": base + "?download=1",
    }


def experiment_dict(e: Experiment | None) -> dict | None:
    if not e:
        return None
    return {
        "hypothesis": e.hypothesis, "observations": e.observations, "worked": e.worked,
        "failed": e.failed, "created_at": iso(e.created_at), "updated_at": iso(e.updated_at),
    }


def _seconds(a: datetime | None, b: datetime | None) -> float | None:
    return round((b - a).total_seconds(), 1) if a and b else None


def summary(g: Generation, media: list[Media], has_experiment: bool) -> dict:
    req = (g.params or {}).get("request", {})
    return {
        "id": g.id, "kind": g.kind, "mode": g.mode, "prompt": g.prompt, "negative_prompt": g.negative_prompt,
        "model": g.model, "status": g.status, "phase": g.phase, "crynux_task_id": g.crynux_task_id,
        "error_code": g.error_code, "error_message": g.error_message, "error_info": g.error_info, "media_count": g.media_count,
        "media": [media_dict(m) for m in sorted(media, key=lambda m: m.idx)],
        "width": req.get("width"), "height": req.get("height"), "seed": req.get("seed"),
        "source_generation_id": g.source_generation_id, "prompt_id": g.prompt_id,
        "is_experiment": has_experiment,
        "created_at": iso(g.created_at), "submitted_at": iso(g.submitted_at), "completed_at": iso(g.completed_at),
        "duration_seconds": _seconds(g.created_at, g.completed_at),
    }


def references(g: Generation, inputs: MediaInputs) -> list[dict]:
    req = (g.params or {}).get("request", {})
    out: list[dict] = []
    inputs = inputs.for_user(g.user_id)

    def add(role: str, ref):
        info = inputs.public_url(ref)
        if info:
            out.append({"role": role, **info})

    for i, r in enumerate(req.get("references") or []):
        if "media" in r:
            add(f"Reference {i + 1} ({r.get('type')})", r["media"])
        else:
            add(f"Reference {i + 1}", r)
    add("First frame" if req.get("last_image") else "Source image", req.get("image"))
    add("Last frame", req.get("last_image"))
    for i, kf in enumerate(req.get("keyframes") or []):
        add(f"Keyframe at {kf.get('frame_index')}", kf.get("image"))
    add("Source video", req.get("video"))
    add("Mask video", req.get("mask_video"))
    add("Audio", req.get("audio"))
    for key, val in (req.get("animate") or {}).items():
        if isinstance(val, dict):
            add(key.replace("_", " ").capitalize(), val)
    return out


def detail(s, g: Generation, inputs: MediaInputs) -> dict:
    media = s.scalars(select(Media).where(Media.generation_id == g.id)).all()
    exp = s.get(Experiment, g.id)
    d = summary(g, list(media), exp is not None)
    d.update({
        "params": g.params, "submitted": g.submitted, "raw_status": g.raw_status,
        "references": references(g, inputs), "experiment": experiment_dict(exp),
    })
    return d


def prompt_dict(p: Prompt) -> dict:
    return {
        "id": p.id, "title": p.title, "category": p.category, "kind": p.kind, "text": p.text,
        "negative_text": p.negative_text, "notes": p.notes, "is_example": bool(p.is_example),
        "created_at": iso(p.created_at), "updated_at": iso(p.updated_at),
    }


def upload_dict(u: Upload) -> dict:
    return {
        "id": u.id, "kind": u.kind, "filename": u.filename, "mime": u.mime, "size_bytes": u.size_bytes,
        "width": u.width, "height": u.height, "url": f"/api/uploads/{u.id}/file",
    }
