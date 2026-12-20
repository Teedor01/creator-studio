from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select

from .. import limits
from ..deps import CurrentUser, current_user
from ..errors import StudioHTTPError
from ..models import Upload, new_id
from ..services import serialize
from ..services.media import MediaValidationError, sniff_upload

router = APIRouter(prefix="/api/uploads")


@router.post("", status_code=201)
async def upload(request: Request, file: UploadFile = File(...), user: CurrentUser = Depends(current_user)):
    """Store a reference file for the signed-in user. The file's real bytes are inspected: its name and declared type are ignored.

    Images larger than Crynux's image limit (shared/limits.json) are rejected here, never resized.
    """
    ctx = request.app.state.ctx
    limit = ctx.settings.max_upload_mb * 1024 * 1024
    name = (file.filename or "upload")[:200]
    data = bytearray()
    while chunk := await file.read(1024 * 1024):
        data.extend(chunk)
        if len(data) > limit:
            raise StudioHTTPError(413, "file_too_large", f"Upload rejected: '{name}' is larger than the {ctx.settings.max_upload_mb} MB upload limit.",
                                  details={"max_bytes": limit}, hint="Choose a smaller file.")
    if not data:
        raise StudioHTTPError(422, "empty_file", f"Upload rejected: '{name}' is empty.", hint="Choose a different file.")
    try:
        kind, mime, w, h = sniff_upload(bytes(data))
    except MediaValidationError as exc:
        raise StudioHTTPError(422, "unsupported_file", f"Upload rejected: {exc} ('{name}', {len(data):,} bytes)",
                              hint="Use a valid PNG, JPEG or WebP image, an MP4 or WebM video, or a WAV, MP3, OGG or FLAC audio file.")
    if kind == "image" and len(data) > limits.MAX_IMAGE_BYTES:
        raise StudioHTTPError(413, "image_too_large", limits.image_too_large_message(len(data)),
                              details={"size_bytes": len(data), "max_bytes": limits.MAX_IMAGE_BYTES, "filename": name},
                              hint="Choose a smaller image. The studio never resizes or compresses images for you.")
    uid = new_id()
    rel = ctx.store.save_upload(uid, bytes(data), mime)
    row = Upload(id=uid, user_id=user.id, kind=kind, filename=name, rel_path=rel, mime=mime, size_bytes=len(data), width=w, height=h)
    with ctx.sessions() as s:
        s.add(row)
        s.commit()
    return serialize.upload_dict(row)


def _owned(ctx, upload_id: str, user_id: str) -> Upload | None:
    with ctx.sessions() as s:
        return s.scalar(select(Upload).where(Upload.id == upload_id, Upload.user_id == user_id))


@router.get("/{upload_id}/file")
def upload_file(upload_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    up = _owned(ctx, upload_id, user.id)
    if not up:
        raise HTTPException(404, "Upload not found.")      # same answer whether it is missing or someone else's
    return FileResponse(ctx.store.path(up.rel_path), media_type=up.mime)


@router.delete("/{upload_id}", status_code=204)
def delete_upload(upload_id: str, request: Request, user: CurrentUser = Depends(current_user)):
    ctx = request.app.state.ctx
    with ctx.sessions() as s:
        up = s.scalar(select(Upload).where(Upload.id == upload_id, Upload.user_id == user.id))
        if up:
            ctx.store.delete_file(up.rel_path)
            s.delete(up)
            s.commit()
