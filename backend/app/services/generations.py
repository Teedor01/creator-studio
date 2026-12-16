from __future__ import annotations

import copy

from sqlalchemy import select

from .. import limits
from ..config import Settings
from ..errors import ValidationProblem
from ..crynux import builders
from ..crynux.catalog import Catalog
from ..crynux.client import CrynuxClient, CrynuxError
from pydantic import ValidationError as PydanticValidationError
from ..models import AppSetting, Experiment, Generation, Media, Upload
from ..schemas import ImageGenRequest, MediaRef, VideoGenRequest
from .jobs import JobManager
from .media import MediaStore

SETTING_KEYS = ("image_model", "video_model", "queue_timeout", "experimental_modes")


class AppSettings:
    def __init__(self, sessions, settings: Settings):
        self.sessions, self.settings = sessions, settings

    def all(self) -> dict:
        out = {"image_model": None, "video_model": None, "queue_timeout": self.settings.default_queue_timeout, "experimental_modes": False}
        with self.sessions() as s:
            for row in s.scalars(select(AppSetting)).all():
                if row.key in SETTING_KEYS:
                    out[row.key] = row.value.get("v")
        return out

    def update(self, values: dict) -> dict:
        with self.sessions() as s:
            for key, val in values.items():
                if key not in SETTING_KEYS:
                    continue
                row = s.get(AppSetting, key)
                if row:
                    row.value = {"v": val}
                else:
                    s.add(AppSetting(key=key, value={"v": val}))
            s.commit()
        return self.all()


class GenerationService:
    def __init__(self, *, sessions, client: CrynuxClient, catalog: Catalog, jobs: JobManager, store: MediaStore, app_settings: AppSettings):
        self.sessions, self.client, self.catalog = sessions, client, catalog
        self.jobs, self.store, self.app_settings = jobs, store, app_settings

    # ---- validation -----------------------------------------------------
    def _require_configured(self) -> None:
        if not self.client.configured:
            raise CrynuxError("not_configured", "Crynux is not configured. Set CRYNUX_API_KEY and CRYNUX_BASE_URL in .env and restart the backend.")

    def _check_ref(self, ref: MediaRef | None, kinds: tuple[str, ...], label: str = "file") -> None:
        """Make sure a reference exists, is the right kind, and (for images) is within Crynux's size limit."""
        if ref is None:
            return
        too_big = lambda n, name: ValidationProblem(  # noqa: E731
            limits.image_too_large_message(n, f"The {label}{name}"), field=label, code="image_too_large",
            hint="Choose a smaller image. The studio never resizes or compresses images for you.",
            details={"size_bytes": n, "max_bytes": limits.MAX_IMAGE_BYTES},
        )
        with self.sessions() as s:
            if ref.upload_id:
                up = s.get(Upload, ref.upload_id)
                if not up:
                    raise ValidationProblem(f"The {label} was not found. Upload it again.", field=label)
                if up.kind not in kinds:
                    raise ValidationProblem(f"The {label} is a {up.kind} file, but a {' or '.join(kinds)} is needed there.", field=label)
                if up.kind == "image":
                    try:
                        actual = self.store.path(up.rel_path).stat().st_size      # the real file, not the recorded size
                    except OSError:
                        actual = up.size_bytes
                    if max(actual, up.size_bytes) > limits.MAX_IMAGE_BYTES:
                        raise too_big(max(actual, up.size_bytes), f" '{up.filename}'")
            else:
                m = s.scalar(select(Media).where(Media.generation_id == ref.generation_id, Media.idx == ref.index))
                if not m:
                    raise ValidationProblem(f"The {label} (an earlier creation) was not found or has no output yet.", field=label)
                media_kind = m.mime.split("/")[0]
                if media_kind not in kinds:
                    raise ValidationProblem(f"The {label} is {'an' if media_kind == 'image' else 'a'} {media_kind} from an earlier creation, but a {' or '.join(kinds)} is needed there.", field=label)
                if media_kind == "image":
                    try:
                        actual = self.store.path(m.rel_path).stat().st_size
                    except OSError:
                        actual = m.size_bytes
                    if max(actual, m.size_bytes) > limits.MAX_IMAGE_BYTES:
                        raise too_big(max(actual, m.size_bytes), f" from creation {ref.generation_id[:8]}")

    def _existing(self, client_request_id: str | None) -> str | None:
        if not client_request_id:
            return None
        with self.sessions() as s:
            g = s.scalar(select(Generation).where(Generation.client_request_id == client_request_id))
            return g.id if g else None

    # ---- create ---------------------------------------------------------
    async def create_image(self, req: ImageGenRequest) -> tuple[str, bool]:
        """Returns (generation_id, created). created is False for a duplicate submission."""
        self._require_configured()
        if dup := self._existing(req.client_request_id):
            return dup, False
        for i, r in enumerate(req.references, 1):
            self._check_ref(r, ("image",), f"reference image {i}" if len(req.references) > 1 else "reference image")
        variant = await self.catalog.resolve_variant("image", req.model, req.min_vram)
        req.seed = req.seed if req.seed is not None else builders.random_seed()
        req.queue_timeout = req.queue_timeout or self.app_settings.all()["queue_timeout"]
        return self._insert("image", builders.image_mode(req), req, variant), True

    async def create_video(self, req: VideoGenRequest, require_image: bool = False) -> tuple[str, bool]:
        self._require_configured()
        if dup := self._existing(req.client_request_id):
            return dup, False
        if require_image and not req.image:
            raise ValidationProblem("Image to video needs a source image.", field="image")
        mode = builders.validate_video_request(req)
        first = "character image" if req.animate else "first frame" if req.last_image else "source image"
        self._check_ref(req.image, ("image",), first)
        self._check_ref(req.last_image, ("image",), "last frame")
        for i, kf in enumerate(req.keyframes, 1):
            self._check_ref(kf.image, ("image",), f"keyframe image {i}")
        for i, r in enumerate(req.references, 1):
            self._check_ref(r.media, (r.type,), f"reference {i} ({r.type})")
        self._check_ref(req.video, ("video",), "video")
        self._check_ref(req.mask_video, ("video",), "mask video")
        self._check_ref(req.audio, ("audio",), "audio")
        if req.animate:
            for label, ref in (("pose video", req.animate.pose_video), ("face video", req.animate.face_video), ("background video", req.animate.background_video)):
                self._check_ref(ref, ("video",), label)
        variant = await self.catalog.resolve_variant("video", req.model, req.min_vram)
        req.seed = req.seed if req.seed is not None else builders.random_seed()
        req.queue_timeout = req.queue_timeout or self.app_settings.all()["queue_timeout"]
        return self._insert("video", mode, req, variant), True

    def _insert(self, kind: str, mode: str, req, variant: dict, source_id: str | None = None) -> str:
        g = Generation(
            kind=kind, mode=mode, prompt=req.prompt, negative_prompt=req.negative_prompt,
            model=req.model, status="pending", phase="pending",
            client_request_id=req.client_request_id, prompt_id=req.prompt_id,
            source_generation_id=source_id,
            params={"request": req.model_dump(mode="json", exclude={"client_request_id"}), "variant": variant},
        )
        with self.sessions() as s:
            s.add(g)
            s.commit()
            gid = g.id
        self.jobs.kick(gid)
        return gid

    async def regenerate(self, gen_id: str, same_seed: bool, client_request_id: str | None) -> tuple[str, bool]:
        self._require_configured()
        if dup := self._existing(client_request_id):
            return dup, False
        with self.sessions() as s:
            g = s.get(Generation, gen_id)
            if not g:
                raise LookupError("Creation not found.")
            params = copy.deepcopy(g.params or {})
            kind = g.kind
        raw = params.get("request")
        if not raw:
            raise ValidationProblem("This creation has no stored settings to regenerate from.")
        raw["client_request_id"] = client_request_id
        raw["seed"] = raw.get("seed") if same_seed else builders.random_seed()
        try:
            req = ImageGenRequest.model_validate(raw) if kind == "image" else VideoGenRequest.model_validate(raw)
        except PydanticValidationError as exc:
            raise ValidationProblem(f"The stored settings of this creation are no longer valid: {exc.errors()[0]['loc']}: {exc.errors()[0]['msg']}") from exc
        if kind == "image":                       # the inputs are checked again: limits may have changed since it was made
            for i, r in enumerate(req.references, 1):
                self._check_ref(r, ("image",), f"reference image {i}" if len(req.references) > 1 else "reference image")
        mode = builders.image_mode(req) if kind == "image" else builders.validate_video_request(req)
        return self._insert(kind, mode, req, params.get("variant", {}), source_id=gen_id), True

    # ---- delete ---------------------------------------------------------
    def delete(self, gen_id: str) -> bool:
        self.jobs.cancel(gen_id)
        with self.sessions() as s:
            g = s.get(Generation, gen_id)
            if not g:
                return False
            for m in s.scalars(select(Media).where(Media.generation_id == gen_id)).all():
                s.delete(m)
            exp = s.get(Experiment, gen_id)
            if exp:
                s.delete(exp)
            s.delete(g)
            s.commit()
        self.store.delete_generation(gen_id)
        return True
