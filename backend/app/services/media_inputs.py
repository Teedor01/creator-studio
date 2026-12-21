from __future__ import annotations

import base64

from sqlalchemy import select

from .. import limits
from ..errors import ValidationProblem
from ..models import Media, Upload
from ..schemas import MediaRef
from . import imaging
from .media import MediaStore


class InputError(ValidationProblem):
    pass


class MediaInputs:
    def __init__(self, sessions, store: MediaStore):
        self.sessions = sessions
        self.store = store

    def for_user(self, user_id: str) -> "ScopedInputs":
        return ScopedInputs(self, user_id)

    def locate(self, ref: MediaRef, user_id: str) -> tuple[str, str, str]:
        """Return (rel_path, mime, kind) for a reference OWNED BY user_id or raise InputError."""
        with self.sessions() as s:
            if ref.upload_id:
                up = s.scalar(select(Upload).where(Upload.id == ref.upload_id, Upload.user_id == user_id))
                if not up:
                    raise InputError("A reference file is missing. Upload it again.")
                return up.rel_path, up.mime, up.kind
            m = s.scalar(select(Media).where(Media.generation_id == ref.generation_id, Media.idx == ref.index, Media.user_id == user_id))
            if not m:
                raise InputError("The source creation no longer has that output file.")
            return m.rel_path, m.mime, m.mime.split("/")[0]

    def _read(self, ref: MediaRef, expect: str, user_id: str) -> tuple[bytes, str]:
        rel, mime, kind = self.locate(ref, user_id)
        if kind != expect:
            raise InputError(f"Expected {expect} input but the referenced file is {kind}.")
        try:
            return self.store.read(rel), mime
        except FileNotFoundError:
            raise InputError("A reference file is missing from disk. Upload it again.")


class ScopedInputs:
    """The object handed to the payload builders: it can only ever read the owning user's files."""

    def __init__(self, inputs: MediaInputs, user_id: str):
        self._inputs, self.user_id = inputs, user_id

    def image_url(self, ref: MediaRef) -> str:
        data, mime = self._inputs._read(ref, "image", self.user_id)
        if len(data) > limits.MAX_IMAGE_BYTES:      # last line of defence; uploads and requests are checked earlier
            raise InputError(limits.image_too_large_message(len(data), "A reference image"), field="image", code="image_too_large")
        return imaging.data_url(mime, data)

    def _plain(self, ref: MediaRef, kind: str) -> str:
        data, mime = self._inputs._read(ref, kind, self.user_id)
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"

    def video_url(self, ref: MediaRef) -> str:
        return self._plain(ref, "video")

    def audio_url(self, ref: MediaRef) -> str:
        return self._plain(ref, "audio")

    def public_url(self, ref: MediaRef | dict | None) -> dict | None:
        """Display info for a reference (used by before/after views)."""
        if not ref:
            return None
        ref = ref if isinstance(ref, MediaRef) else MediaRef.model_validate(ref)
        try:
            rel, mime, kind = self._inputs.locate(ref, self.user_id)
        except InputError:
            return None
        if ref.upload_id:
            return {"kind": kind, "url": f"/api/uploads/{ref.upload_id}/file"}
        return {"kind": kind, "url": f"/api/generations/{ref.generation_id}/media/{ref.index}/file"}
