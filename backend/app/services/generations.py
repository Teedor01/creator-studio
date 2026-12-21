from __future__ import annotations

import copy

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select

from .. import limits
from ..config import Settings
from ..crynux import builders
from ..crynux.availability import check_model_supported
from ..crynux.catalog import Catalog
from ..errors import ValidationProblem
from ..models import Experiment, Generation, Media, Prompt, Upload, UserSetting, utcnow
from ..schemas import ImageGenRequest, MediaRef, VideoGenRequest
from .credentials import CredentialService
from .jobs import ACTIVE, JobManager
from .media import MediaStore

SETTING_KEYS = ("image_model", "video_model", "queue_timeout", "experimental_modes", "telegram_notifications")


class AppSettings:
    """Per-user application settings."""

    def __init__(self, sessions, settings: Settings):
        self.sessions, self.settings = sessions, settings

    def all(self, user_id: str) -> dict:
        out = {"image_model": None, "video_model": None, "queue_timeout": self.settings.default_queue_timeout,
               "experimental_modes": False, "telegram_notifications": True}
        with self.sessions() as s:
            for row in s.scalars(select(UserSetting).where(UserSetting.user_id == user_id)).all():
                if row.key in SETTING_KEYS:
                    out[row.key] = row.value.get("v")
        return out

    def update(self, user_id: str, values: dict) -> dict:
        with self.sessions() as s:
            for key, val in values.items():
                if key not in SETTING_KEYS:
                    continue
                row = s.get(UserSetting, (user_id, key))
                if row:
                    row.value = {"v": val}
                else:
                    s.add(UserSetting(user_id=user_id, key=key, value={"v": val}))
            s.commit()
        return self.all(user_id)


class GenerationService:
    def __init__(self, *, sessions, creds: CredentialService, catalog: Catalog, jobs: JobManager, store: MediaStore, app_settings: AppSettings):
        self.sessions, self.creds, self.catalog = sessions, creds, catalog
        self.jobs, self.store, self.app_settings = jobs, store, app_settings

    # ---- validation -----------------------------------------------------
    def _require_credential(self, user_id: str) -> None:
        """Refuse before anything is stored if this user has no usable key. There is no fallback to any other key."""
        self.creds.resolve(user_id)

    def _check_prompt(self, prompt_id: str | None, user_id: str) -> None:
        if not prompt_id:
            return
        with self.sessions() as s:
            if not s.scalar(select(Prompt.id).where(Prompt.id == prompt_id, Prompt.user_id == user_id)):
                raise ValidationProblem("The linked prompt was not found.", field="prompt_id")

    def _check_ref(self, ref: MediaRef | None, kinds: tuple[str, ...], user_id: str, label: str = "file") -> None:
        """Make sure a reference is the user's own, exists, is the right kind, and (for images) is within Crynux's size limit."""
        if ref is None:
            return
        too_big = lambda n, name: ValidationProblem(  # noqa: E731
            limits.image_too_large_message(n, f"The {label}{name}"), field=label, code="image_too_large",
            hint="Choose a smaller image. The studio never resizes or compresses images for you.",
            details={"size_bytes": n, "max_bytes": limits.MAX_IMAGE_BYTES},
        )
        with self.sessions() as s:
            if ref.upload_id:
                up = s.scalar(select(Upload).where(Upload.id == ref.upload_id, Upload.user_id == user_id))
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
                m = s.scalar(select(Media).where(Media.generation_id == ref.generation_id, Media.idx == ref.index, Media.user_id == user_id))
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

    def _existing(self, user_id: str, client_request_id: str | None) -> str | None:
        """Idempotency is per user: another user's request id can neither collide with nor reveal yours."""
        if not client_request_id:
            return None
        with self.sessions() as s:
            g = s.scalar(select(Generation).where(Generation.user_id == user_id, Generation.client_request_id == client_request_id))
            return g.id if g else None

    # ---- create ---------------------------------------------------------
    async def create_image(self, req: ImageGenRequest, user_id: str) -> tuple[str, bool]:
        """Returns (generation_id, created). created is False for a duplicate submission."""
        self._require_credential(user_id)
        check_model_supported(req.model)
        if dup := self._existing(user_id, req.client_request_id):
            return dup, False
        self._check_prompt(req.prompt_id, user_id)
        for i, r in enumerate(req.references, 1):
            self._check_ref(r, ("image",), user_id, f"reference image {i}" if len(req.references) > 1 else "reference image")
        variant = await self.catalog.resolve_variant(user_id, "image", req.model, req.min_vram)
        req.seed = req.seed if req.seed is not None else builders.random_seed()
        req.queue_timeout = req.queue_timeout or self.app_settings.all(user_id)["queue_timeout"]
        return self._insert(user_id, "image", builders.image_mode(req), req, variant), True

    async def create_video(self, req: VideoGenRequest, user_id: str, require_image: bool = False) -> tuple[str, bool]:
        self._require_credential(user_id)
        check_model_supported(req.model)
        if dup := self._existing(user_id, req.client_request_id):
            return dup, False
        if require_image and not req.image:
            raise ValidationProblem("Image to video needs a source image.", field="image")
        mode = builders.validate_video_request(req)
        self._check_prompt(req.prompt_id, user_id)
        first = "character image" if req.animate else "first frame" if req.last_image else "source image"
        self._check_ref(req.image, ("image",), user_id, first)
        self._check_ref(req.last_image, ("image",), user_id, "last frame")
        for i, kf in enumerate(req.keyframes, 1):
            self._check_ref(kf.image, ("image",), user_id, f"keyframe image {i}")
        for i, r in enumerate(req.references, 1):
            self._check_ref(r.media, (r.type,), user_id, f"reference {i} ({r.type})")
        self._check_ref(req.video, ("video",), user_id, "video")
        self._check_ref(req.mask_video, ("video",), user_id, "mask video")
        self._check_ref(req.audio, ("audio",), user_id, "audio")
        if req.animate:
            for label, ref in (("pose video", req.animate.pose_video), ("face video", req.animate.face_video), ("background video", req.animate.background_video)):
                self._check_ref(ref, ("video",), user_id, label)
        variant = await self.catalog.resolve_variant(user_id, "video", req.model, req.min_vram)
        req.seed = req.seed if req.seed is not None else builders.random_seed()
        req.queue_timeout = req.queue_timeout or self.app_settings.all(user_id)["queue_timeout"]
        return self._insert(user_id, "video", mode, req, variant), True

    def _insert(self, user_id: str, kind: str, mode: str, req, variant: dict, source_id: str | None = None) -> str:
        g = Generation(
            user_id=user_id, kind=kind, mode=mode, prompt=req.prompt, negative_prompt=req.negative_prompt,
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

    async def regenerate(self, gen_id: str, user_id: str, same_seed: bool, client_request_id: str | None) -> tuple[str, bool]:
        self._require_credential(user_id)
        if dup := self._existing(user_id, client_request_id):
            return dup, False
        with self.sessions() as s:
            g = s.scalar(select(Generation).where(Generation.id == gen_id, Generation.user_id == user_id))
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
        check_model_supported(req.model)
        self._check_prompt(req.prompt_id, user_id)
        if kind == "image":                       # the inputs are checked again: limits may have changed since it was made
            for i, r in enumerate(req.references, 1):
                self._check_ref(r, ("image",), user_id, f"reference image {i}" if len(req.references) > 1 else "reference image")
        mode = builders.image_mode(req) if kind == "image" else builders.validate_video_request(req)
        return self._insert(user_id, kind, mode, req, params.get("variant", {}), source_id=gen_id), True

    # ---- cancel / delete ------------------------------------------------
    def cancel(self, gen_id: str, user_id: str) -> bool:
        """Stop tracking a running job. Crynux documents no cancel call, so a task already sent may still run and be billed."""
        with self.sessions() as s:
            g = s.scalar(select(Generation).where(Generation.id == gen_id, Generation.user_id == user_id))
            if not g:
                return False
            if g.status not in ACTIVE:
                return True
        self.jobs.cancel(gen_id)
        sent = bool(self.jobs._get(gen_id) and self.jobs._get(gen_id).crynux_task_id)
        self.jobs.mark_cancelled(gen_id, sent)
        return True

    def delete(self, gen_id: str, user_id: str) -> bool:
        with self.sessions() as s:
            g = s.scalar(select(Generation).where(Generation.id == gen_id, Generation.user_id == user_id))
            if not g:
                return False
        self.jobs.cancel(gen_id)
        with self.sessions() as s:
            g = s.scalar(select(Generation).where(Generation.id == gen_id, Generation.user_id == user_id))
            if not g:
                return False
            for m in s.scalars(select(Media).where(Media.generation_id == gen_id, Media.user_id == user_id)).all():
                s.delete(m)
            exp = s.scalar(select(Experiment).where(Experiment.generation_id == gen_id, Experiment.user_id == user_id))
            if exp:
                s.delete(exp)
            s.delete(g)
            s.commit()
        self.store.delete_generation(gen_id)
        return True
