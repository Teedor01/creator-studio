from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import timedelta

from sqlalchemy import select

from ..config import Settings
from ..crynux import builders
from ..crynux.client import CrynuxClient, CrynuxError, TaskStatus
from ..errors import ValidationProblem, scrub
from ..models import Generation, Media, utcnow
from ..schemas import ImageGenRequest, VideoGenRequest
from . import media as media_mod
from .media import MediaStore, MediaValidationError
from .media_inputs import MediaInputs

log = logging.getLogger("studio.jobs")

ACTIVE = ("pending", "queued", "processing")
NON_RETRYABLE_POLL = ("auth", "not_found", "invalid_request", "not_configured", "credits", "model_unavailable", "too_large")
UNUSABLE_STATUS_LIMIT = 5


def map_status(st: TaskStatus) -> str:
    if st.status == "failed":
        return "failed"
    if st.status == "success":
        return "processing"
    return "queued" if (st.phase or "") == "queued" else "processing"


def operation_name(kind: str, mode: str) -> str:
    if kind == "image":
        return "Image editing" if mode in ("edit", "img2img") else "Image generation"
    return "Video editing" if mode == "v2v" else "Video generation"


def info_from_crynux(err: CrynuxError, stage: str, **extra) -> dict:
    d = {"category": err.category, "code": err.code, "stage": stage, "upstream_status": err.status_code,
         "upstream_message": err.upstream, "details": err.details, "hint": err.hint, "retryable": err.retryable, **extra}
    return {k: v for k, v in d.items() if v is not None}


class JobManager:
    def __init__(self, *, sessions, client: CrynuxClient, store: MediaStore, inputs: MediaInputs, settings: Settings):
        self.sessions = sessions
        self.client = client
        self.store = store
        self.inputs = inputs
        self.settings = settings
        self._tasks: dict[str, asyncio.Task] = {}
        self._submit_sem = asyncio.Semaphore(settings.max_concurrent_submits)

    # ---- lifecycle ------------------------------------------------------
    def resume_all(self) -> None:
        """Resume polling for jobs that were in flight when the backend stopped."""
        with self.sessions() as s:
            rows = s.scalars(select(Generation).where(Generation.status.in_(ACTIVE))).all()
        for g in rows:
            if g.crynux_task_id:
                self.kick(g.id)
            else:
                self._fail(
                    g.id, "interrupted",
                    "The studio stopped before this job was sent to Crynux, so nothing was submitted or charged. Regenerate to try again.",
                    {"category": "internal_error", "stage": "startup", "hint": "Press Regenerate to submit it again."},
                )

    def kick(self, gen_id: str) -> None:
        existing = self._tasks.get(gen_id)
        if existing and not existing.done():
            return
        task = asyncio.get_running_loop().create_task(self._run(gen_id), name=f"job-{gen_id}")
        self._tasks[gen_id] = task
        task.add_done_callback(lambda _t, gid=gen_id: self._tasks.pop(gid, None))

    def cancel(self, gen_id: str) -> None:
        task = self._tasks.pop(gen_id, None)
        if task and not task.done():
            task.cancel()

    async def shutdown(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    # ---- db helpers -----------------------------------------------------
    def _get(self, gen_id: str) -> Generation | None:
        with self.sessions() as s:
            return s.get(Generation, gen_id)

    def _update(self, gen_id: str, **fields) -> None:
        with self.sessions() as s:
            g = s.get(Generation, gen_id)
            if g:
                for k, v in fields.items():
                    setattr(g, k, v)
                s.commit()

    def _fail(self, gen_id: str, code: str, message: str, info: dict | None = None) -> None:
        message = scrub(message, [self.client._api_key])
        log.warning("job %s failed [%s/%s] stage=%s: %s", gen_id[:8], (info or {}).get("category"), code, (info or {}).get("stage"), message[:400])
        info = {"code": code, **(info or {})}
        self._update(gen_id, status="failed", phase="failed", error_code=code, error_message=message, error_info=info, completed_at=utcnow())

    def _fail_crynux(self, gen_id: str, err: CrynuxError, stage: str, op: str, *, message: str | None = None, **extra) -> None:
        self._fail(gen_id, err.code, message or err.for_operation(op), info_from_crynux(err, stage, **extra))

    # ---- main flow ------------------------------------------------------
    async def _run(self, gen_id: str) -> None:
        try:
            g = self._get(gen_id)
            if g is None:
                return
            if not g.crynux_task_id and not await self._submit(g):
                return
            await self._poll(gen_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            eid = uuid.uuid4().hex[:8]
            log.exception("job %s crashed (error id %s)", gen_id, eid)
            self._fail(
                gen_id, "internal_error",
                f"Internal error in the studio ({type(exc).__name__}: {scrub(str(exc), [self.client._api_key])[:300]}). Error id {eid}; the backend log has the full details.",
                {"category": "internal_error", "stage": "internal", "error_id": eid, "hint": f"This is a bug in the studio, not a problem with your request. Look for error id {eid} in the backend log."},
            )

    def _build(self, g: Generation) -> builders.BuiltTask:
        req, variant = g.params.get("request", {}), g.params.get("variant", {})
        if g.kind == "image":
            return builders.build_image_task(ImageGenRequest.model_validate(req), self.inputs, variant, self.settings.task_version)
        return builders.build_video_task(VideoGenRequest.model_validate(req), self.inputs, variant, self.settings.task_version)

    async def _submit(self, g: Generation) -> bool:
        op = operation_name(g.kind, g.mode)
        try:
            built = await asyncio.to_thread(self._build, g)
        except ValidationProblem as exc:
            self._fail(g.id, getattr(exc, "code", "invalid_input"), f"{op} failed: {exc}",
                       {"category": "validation_error", "stage": "input", "hint": getattr(exc, "hint", None) or "Fix the input named in the message and press Regenerate.",
                        "details": getattr(exc, "details", None)})
            return False
        self._update(g.id, submitted={
            "task_type": built.task_type, "min_vram": built.min_vram,
            "queue_timeout": built.queue_timeout, "task_args": builders.redact(built.task_args),
        })
        async with self._submit_sem:
            try:
                task_id = await self.client.create_task(
                    task_type=built.task_type, task_args=built.task_args,
                    min_vram=built.min_vram, queue_timeout=built.queue_timeout,
                )
            except CrynuxError as err:
                self._fail_crynux(g.id, err, "submit", op)
                return False
        self._update(g.id, crynux_task_id=task_id, status="queued", phase="queued", submitted_at=utcnow())
        return True

    async def _poll(self, gen_id: str) -> None:
        g = self._get(gen_id)
        assert g and g.crynux_task_id
        op = operation_name(g.kind, g.mode)
        qt = (g.params.get("request") or {}).get("queue_timeout") or 0
        deadline = (g.submitted_at or g.created_at) + timedelta(seconds=max(self.settings.job_max_seconds, qt + 3600))
        interval, unchanged, last_phase, errors, unusable = self.settings.poll_interval, 0, None, 0, 0
        warned = False
        while True:
            if utcnow() > deadline:
                self._fail(gen_id, "timeout", f"{op} failed: Crynux did not finish this task within the allowed time ({self.settings.job_max_seconds // 3600} h).",
                           {"category": "timeout", "stage": "poll", "hint": "Check the task in your Crynux dashboard. Regenerate to try again."})
                return
            try:
                st = await self.client.get_status(g.crynux_task_id)
                errors = 0
            except CrynuxError as err:
                if err.code in NON_RETRYABLE_POLL:
                    self._fail_crynux(gen_id, err, "poll", op, message=f"{op} failed while checking the task status. {err.message}", task_id=g.crynux_task_id)
                    return
                errors += 1
                if errors >= self.settings.poll_max_consecutive_errors:
                    self._fail_crynux(
                        gen_id, err, "poll", op, attempts=errors, task_id=g.crynux_task_id,
                        message=f"{op} failed: lost contact with Crynux while checking the task status ({errors} failed checks in a row). Last error: {err.message} "
                                "The task may still finish on Crynux; check your Crynux dashboard.",
                    )
                    return
                warned = True        # keep the original error visible while we keep trying
                self._update(gen_id, error_info={**info_from_crynux(err, "poll"), "transient": True, "attempt": errors, "message": err.message})
                await asyncio.sleep(min(60.0, self.settings.poll_interval * (2 ** min(errors, 4))))
                continue

            if not st.status:
                # A 200 response with no usable status. Tolerate a few, then fail with the raw payload kept.
                unusable += 1
                self._update(gen_id, raw_status=st.raw, last_polled_at=utcnow())
                if unusable >= UNUSABLE_STATUS_LIMIT:
                    seen = scrub(str(st.raw)[:300], [self.client._api_key])
                    self._fail(gen_id, "bad_response",
                               f"{op} failed: Crynux returned a task status the studio could not understand ({unusable} responses without a status). Last response: {seen}",
                               {"category": "api_error", "stage": "poll", "details": {"last_response": st.raw}, "task_id": g.crynux_task_id,
                                "hint": "Crynux returned something unexpected. Open the technical details and report them if it persists."})
                    return
                await asyncio.sleep(interval)
                continue
            unusable = 0
            changes: dict = {}
            if warned:
                changes["error_info"] = None          # recovered: drop the transient warning
                warned = False
            self._update(gen_id, status=map_status(st), phase=st.phase or st.status, raw_status=st.raw, last_polled_at=utcnow(), **changes)
            if st.status == "failed":
                reason = st.error_message or "Crynux reported the task as failed but gave no error message."
                self._fail(gen_id, "generation_failed", f"{op} failed: {reason}",
                           {"category": "api_error", "stage": "generation", "upstream_message": reason, "task_id": g.crynux_task_id,
                            "details": {"crynux_status": st.status, "crynux_phase": st.phase},
                            "hint": "Crynux's node reported this failure. Adjust the settings named in the message, or press Regenerate."})
                return
            if st.status == "success":
                await self._finalize(gen_id, g, st, op)
                return
            if st.phase == last_phase:
                unchanged += 1
            else:
                unchanged, last_phase, interval = 0, st.phase, self.settings.poll_interval
            if unchanged and unchanged % 3 == 0:
                interval = min(self.settings.poll_max_interval, interval * 1.5)
            await asyncio.sleep(interval)

    async def _finalize(self, gen_id: str, g: Generation, st: TaskStatus, op: str) -> None:
        count = 1
        if g.kind == "image":
            count = len(st.result_urls) or int((g.params.get("request") or {}).get("num_images", 1))
        saved: list[dict] = []
        for i in range(count):
            data: bytes | None = None
            last_err: CrynuxError | None = None
            for attempt in range(3):
                try:
                    fallback = st.result_urls[i] if i < len(st.result_urls) else None
                    data = await self.client.download(g.kind, g.crynux_task_id, i, fallback)
                    break
                except CrynuxError as err:
                    last_err = err
                    if err.code in ("auth", "not_configured"):
                        break
                    await asyncio.sleep(self.client.retry_base * (attempt + 1))
            if data is None:
                if i == 0 and last_err:
                    self._fail_crynux(gen_id, last_err, "download", op, task_id=g.crynux_task_id,
                                      message=f"{op} failed: Crynux reported success but the result file could not be downloaded. {last_err.message}")
                    return
                break
            try:
                validator = media_mod.validate_image_result if g.kind == "image" else media_mod.validate_video_result
                info = await asyncio.to_thread(validator, data)
            except MediaValidationError as exc:
                self._fail(gen_id, "invalid_result", f"{op} failed: the downloaded result is not usable. {exc} (received {len(data):,} bytes)",
                           {"category": "api_error", "stage": "validate", "task_id": g.crynux_task_id, "details": {"received_bytes": len(data)},
                            "hint": "Crynux returned a damaged or unexpected file. Press Regenerate."})
                return
            rel = await asyncio.to_thread(self.store.save_media, gen_id, i, data, info["mime"])
            saved.append({"idx": i, "rel_path": rel, "size_bytes": len(data), **info})

        with self.sessions() as s:
            for item in saved:
                s.add(Media(generation_id=gen_id, **item))
            row = s.get(Generation, gen_id)
            if row:
                row.status, row.phase, row.media_count = "completed", "success", len(saved)
                row.error_code = row.error_message = row.error_info = None
                row.completed_at = utcnow()
            s.commit()
