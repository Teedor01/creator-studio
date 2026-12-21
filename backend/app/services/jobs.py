from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import timedelta

from sqlalchemy import select

from sqlalchemy import update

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
NON_RETRYABLE_POLL = ("auth", "not_found", "invalid_request", "not_configured", "credential_invalid", "credential_unreadable", "credits", "model_unavailable", "too_large")
UNUSABLE_STATUS_LIMIT = 5

# Crynux's documented status phases while a task is alive. The terminal state reports phase "failed", which says nothing
# about WHERE the task was when it failed, so the poll loop remembers the last live phase itself.
LIVE_PHASES = ("queued", "running", "validating", "uploading", "finalizing")
TIMEOUT_WORDS = re.compile(r"time[ds]?[\s_-]*out", re.I)
TIMEOUT_KIND = {"queued": "queue", "running": "execution", "validating": "result_delivery", "uploading": "result_delivery", "finalizing": "result_delivery"}


def fmt_seconds(n: float) -> str:
    n = int(round(n))
    if n < 120:
        return f"{n} s"
    if n < 7200:
        return f"{n // 60} min {n % 60} s" if n % 60 else f"{n // 60} min"
    return f"{n / 3600:.1f} h"


def describe_crynux_timeout(op: str, upstream: str, last_phase: str | None, elapsed: float, queue_timeout: int | None) -> tuple[str, str, str]:
    """(timeout_kind, message, hint) for a task that CRYNUX reported as failed with a timeout. Not a studio timeout.

    Crynux's docs (Task State Transitions) abort a task with a timeout in three situations: its queue deadline passes
    while it is still queued (no node involved, full refund), a started task runs past its execution deadline, or
    result upload or validation runs late. The status API reports only the phase, so that is what decides the wording.
    """
    kind = TIMEOUT_KIND.get(last_phase or "", "unknown")
    seen = f"last status the studio saw: '{last_phase}', {fmt_seconds(elapsed)} after submission" if last_phase else "the studio never saw it in a live state"
    said = f' Crynux said: "{upstream}".'
    if kind == "queue":
        budget = f" The queue wait budget sent with this task was {fmt_seconds(queue_timeout)}." if queue_timeout else ""
        return (kind, f"{op} failed: Crynux reported a timeout, not a studio timeout. The task was still waiting in the queue, so no node had started it ({seen}).{said}",
                f"This was a Crynux queue timeout, not a studio timeout.{budget} Crynux's documentation says a task aborted in the queue is refunded in full. "
                "Press Regenerate to try again, or raise the queue timeout in Settings if you are willing to wait longer. The studio has not changed any setting.")
    if kind == "execution":
        return (kind, f"{op} failed: Crynux reported a timeout, not a studio timeout. A node was running the task ({seen}). That time covers the node downloading and loading the model "
                      f"as well as generating the image, and Crynux's status does not say which.{said}",
                "This limit is set by Crynux (an estimate for the node's GPU and the model configuration), not by the studio, and no studio setting can raise it. "
                "Regenerating may reach a different node. The studio did not change your settings; if it keeps happening, try a smaller size or fewer steps yourself. "
                "Crynux's documentation does not say whether Credits are refunded for an execution timeout, so check your Crynux dashboard before regenerating.")
    if kind == "result_delivery":
        return (kind, f"{op} failed: Crynux reported a timeout, not a studio timeout. The result was being delivered ({seen}). The node may have finished generating, but validation or upload did not complete in time.{said}",
                "This was a Crynux timeout after the generation step, not a studio timeout. Check your Crynux dashboard for the task, then press Regenerate to try again.")
    return (kind, f"{op} failed: Crynux reported a timeout, not a studio timeout, but {seen}, so it cannot say whether that happened in the queue, on the node or while delivering the result.{said}",
            "This was reported by Crynux, not by the studio. Check the task in your Crynux dashboard, then press Regenerate to try again.")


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
    d = {"category": err.category, "code": err.code, "stage": stage, "source": "http_request" if err.code == "timeout" else None, "upstream_status": err.status_code,
         "upstream_message": err.upstream, "details": err.details, "hint": err.hint, "retryable": err.retryable, **extra}
    return {k: v for k, v in d.items() if v is not None}


class JobManager:
    """Runs jobs in the background. A job carries its owner (Generation.user_id); every Crynux call it makes uses a client
    built from THAT user's credential, resolved again for every step, so replacing or removing a key takes effect at once."""

    def __init__(self, *, sessions, creds, store: MediaStore, inputs: MediaInputs, settings: Settings):
        self.sessions = sessions
        self.creds = creds
        self.store = store
        self.inputs = inputs
        self.settings = settings
        self._tasks: dict[str, asyncio.Task] = {}
        self._submit_sem = asyncio.Semaphore(settings.max_concurrent_submits)
        self.on_event = None          # optional callback(generation_id, event) for notifications; must be cheap and never raise

    def _emit(self, gen_id: str, event: str) -> None:
        if self.on_event:
            try:
                self.on_event(gen_id, event)
            except Exception:
                log.exception("job event hook failed (ignored)")

    def _client(self, user_id: str) -> CrynuxClient:
        return self.creds.client_for(user_id)

    # ---- lifecycle ------------------------------------------------------
    def resume_all(self) -> None:
        """Resume polling for jobs that were in flight when the backend stopped."""
        with self.sessions() as s:
            rows = s.scalars(select(Generation).where(Generation.status.in_(ACTIVE))).all()
        for g in rows:
            if g.crynux_task_id:
                self.kick(g.id)
            elif g.submit_claimed_at:
                # The paid request may have left before the studio stopped. Never resubmit automatically.
                self._fail(
                    g.id, "interrupted",
                    "The studio stopped while this job was being sent to Crynux. It may or may not have been created and charged; check your Crynux dashboard before regenerating.",
                    {"category": "internal_error", "stage": "startup", "hint": "Check your Crynux dashboard, then press Regenerate if the task is not there."},
                )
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
        message = scrub(message)
        log.warning("job %s failed [%s/%s] stage=%s: %s", gen_id[:8], (info or {}).get("category"), code, (info or {}).get("stage"), message[:400])
        info = {"code": code, **(info or {})}
        self._update(gen_id, status="failed", phase="failed", error_code=code, error_message=message, error_info=info, completed_at=utcnow())
        self._emit(gen_id, "failed")

    def _fail_crynux(self, gen_id: str, err: CrynuxError, stage: str, op: str, *, message: str | None = None, **extra) -> None:
        if err.code == "auth":                      # Crynux rejected THIS owner's key: remember it so the UI asks for a new one
            g = self._get(gen_id)
            if g:
                self.creds.mark_invalid(g.user_id)
        self._fail(gen_id, err.code, message or err.for_operation(op), info_from_crynux(err, stage, **extra))

    def mark_cancelled(self, gen_id: str, sent: bool) -> None:
        note = " It was already sent to Crynux, which documents no way to cancel a task, so it may still run there and be billed." if sent else " It had not been sent to Crynux yet."
        self._update(gen_id, status="failed", phase="cancelled", error_code="cancelled", error_message="Stopped by you." + note,
                     error_info={"code": "cancelled", "category": "cancelled", "stage": "cancel", "hint": "You can regenerate it at any time."}, completed_at=utcnow())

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
                f"Internal error in the studio ({type(exc).__name__}: {scrub(str(exc))[:300]}). Error id {eid}; the backend log has the full details.",
                {"category": "internal_error", "stage": "internal", "error_id": eid, "hint": f"This is a bug in the studio, not a problem with your request. Look for error id {eid} in the backend log."},
            )

    def _build(self, g: Generation) -> builders.BuiltTask:
        req, variant = g.params.get("request", {}), g.params.get("variant", {})
        inputs = self.inputs.for_user(g.user_id)          # can only read the owner's files
        if g.kind == "image":
            return builders.build_image_task(ImageGenRequest.model_validate(req), inputs, variant, self.settings.task_version)
        return builders.build_video_task(VideoGenRequest.model_validate(req), inputs, variant, self.settings.task_version)

    def _claim(self, gen_id: str) -> bool:
        """Atomically take the right to submit this job. Guarantees the paid request is made at most once."""
        with self.sessions() as s:
            res = s.execute(update(Generation).where(Generation.id == gen_id, Generation.crynux_task_id.is_(None), Generation.submit_claimed_at.is_(None))
                            .values(submit_claimed_at=utcnow()))
            s.commit()
            return res.rowcount == 1

    async def _submit(self, g: Generation) -> bool:
        op = operation_name(g.kind, g.mode)
        try:
            built = await asyncio.to_thread(self._build, g)
        except ValidationProblem as exc:
            self._fail(g.id, getattr(exc, "code", "invalid_input"), f"{op} failed: {exc}",
                       {"category": "validation_error", "stage": "input", "hint": getattr(exc, "hint", None) or "Fix the input named in the message and press Regenerate.",
                        "details": getattr(exc, "details", None)})
            return False
        try:
            client = self._client(g.user_id)               # the OWNER's key; missing or rejected keys stop the job here
        except CrynuxError as err:
            self._fail_crynux(g.id, err, "submit", op)
            return False
        if not self._claim(g.id):
            log.warning("job %s was already claimed for submission; not submitting again", g.id[:8])
            return False
        self._update(g.id, submitted={
            "task_type": built.task_type, "min_vram": built.min_vram,
            "queue_timeout": built.queue_timeout, "task_args": builders.redact(built.task_args),
        })
        async with self._submit_sem:
            try:
                task_id = await client.create_task(
                    task_type=built.task_type, task_args=built.task_args,
                    min_vram=built.min_vram, queue_timeout=built.queue_timeout,
                )
            except CrynuxError as err:
                self._fail_crynux(g.id, err, "submit", op)
                return False
        self._update(g.id, crynux_task_id=task_id, status="queued", phase="queued", submitted_at=utcnow())
        self._emit(g.id, "started")
        return True

    async def _poll(self, gen_id: str) -> None:
        g = self._get(gen_id)
        assert g and g.crynux_task_id
        op = operation_name(g.kind, g.mode)
        qt = (g.params.get("request") or {}).get("queue_timeout") or 0
        started = g.submitted_at or g.created_at
        wait_limit = max(self.settings.job_max_seconds, qt + 3600)
        deadline = started + timedelta(seconds=wait_limit)
        interval, unchanged, last_phase, errors, unusable = self.settings.poll_interval, 0, None, 0, 0
        warned = False
        # What the studio actually saw, for failure reports. The final failed status reports phase "failed" and nothing else.
        resumed = g.last_polled_at is not None            # polling restarted after a backend restart: earlier phases are not known
        # g.phase is only a real observation after a poll; right after submission it is the studio's own 'queued' placeholder
        live_phase = g.phase if resumed and g.phase in LIVE_PHASES else None
        phase_first_seen: dict[str, float] = {}
        queue_timeout = (g.submitted or {}).get("queue_timeout")

        def seen_facts() -> dict:
            return {"last_phase_seen": live_phase, "seconds_since_submit": round((utcnow() - started).total_seconds(), 1),
                    "phase_first_seen_s": dict(phase_first_seen), "timeline_from": "resume" if resumed else "submit"}

        while True:
            if utcnow() > deadline:
                self._fail(gen_id, "timeout",
                           f"{op} failed: the studio stopped waiting. Crynux had not finished this task {fmt_seconds(wait_limit)} after it was submitted "
                           f"(last status the studio saw: '{live_phase or 'none'}'). This is the studio's own wait limit, not a timeout reported by Crynux.",
                           {"category": "timeout", "stage": "poll", "source": "studio_polling", "task_id": g.crynux_task_id,
                            "details": {"wait_limit_seconds": wait_limit, **seen_facts()},
                            "hint": "The task may still be running, or may have finished, on Crynux. Check it in your Crynux dashboard before regenerating, so you are not charged twice."})
                return
            try:
                st = await self._client(g.user_id).get_status(g.crynux_task_id)      # resolved each time: a removed key stops the job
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
                    seen = scrub(str(st.raw)[:300])
                    self._fail(gen_id, "bad_response",
                               f"{op} failed: Crynux returned a task status the studio could not understand ({unusable} responses without a status). Last response: {seen}",
                               {"category": "api_error", "stage": "poll", "details": {"last_response": st.raw}, "task_id": g.crynux_task_id,
                                "hint": "Crynux returned something unexpected. Open the technical details and report them if it persists."})
                    return
                await asyncio.sleep(interval)
                continue
            unusable = 0
            if st.phase in LIVE_PHASES:
                live_phase = st.phase
                phase_first_seen.setdefault(st.phase, round((utcnow() - started).total_seconds(), 1))
            changes: dict = {}
            if warned:
                changes["error_info"] = None          # recovered: drop the transient warning
                warned = False
            self._update(gen_id, status=map_status(st), phase=st.phase or st.status, raw_status=st.raw, last_polled_at=utcnow(), **changes)
            if st.status == "failed":
                reason = st.error_message or "Crynux reported the task as failed but gave no error message."
                facts = {"crynux_status": st.status, "crynux_phase": st.phase, **seen_facts()}
                if st.error_message and TIMEOUT_WORDS.search(st.error_message):
                    # Crynux itself timed the task out. Distinct from the studio's own wait limit (stage "poll") and from a
                    # request to Crynux that got no answer (code "timeout").
                    kind, message, hint = describe_crynux_timeout(op, st.error_message, live_phase, facts["seconds_since_submit"], queue_timeout)
                    self._fail(gen_id, "crynux_timeout", message,
                               {"category": "timeout", "stage": "generation", "source": "crynux", "timeout_kind": kind, "upstream_message": reason,
                                "task_id": g.crynux_task_id, "details": {**facts, "queue_timeout_seconds": queue_timeout}, "hint": hint})
                    return
                self._fail(gen_id, "generation_failed", f"{op} failed: {reason}",
                           {"category": "api_error", "stage": "generation", "upstream_message": reason, "task_id": g.crynux_task_id,
                            "details": facts,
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
                    client = self._client(g.user_id)
                    data = await client.download(g.kind, g.crynux_task_id, i, fallback)
                    break
                except CrynuxError as err:
                    last_err = err
                    if err.code in ("auth", "not_configured", "credential_invalid", "credential_unreadable"):
                        break
                    await asyncio.sleep(self.settings.retry_base_seconds * (attempt + 1))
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
                s.add(Media(generation_id=gen_id, user_id=g.user_id, **item))
            row = s.get(Generation, gen_id)
            if row:
                row.status, row.phase, row.media_count = "completed", "success", len(saved)
                row.error_code = row.error_message = row.error_info = None
                row.completed_at = utcnow()
            s.commit()
        self._emit(gen_id, "completed")
