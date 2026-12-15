from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any, Protocol

from ..schemas import ImageGenRequest, MediaRef, VideoGenRequest

IMAGE_TASK, VIDEO_TASK = 0, 3
IMAGE_EDIT_TOTAL_CHARS = 1_000_000  # docs: total of all image data URLs must stay under 1 MiB
VIDEO_IMAGE_MAX_CHARS = 6_000_000
RESERVED_PIPELINE_KEYS = {
    "prompt", "negative_prompt", "image", "last_image", "video", "mask_video", "width", "height",
    "num_frames", "fps", "num_inference_steps", "guidance_scale", "true_cfg_scale", "strength",
    "conditioning_scale", "generator",
}


class Inputs(Protocol):
    def image_url(self, ref: MediaRef, max_chars: int | None) -> str: ...
    def video_url(self, ref: MediaRef) -> str: ...
    def audio_url(self, ref: MediaRef) -> str: ...


@dataclass
class BuiltTask:
    task_type: int
    task_args: dict
    min_vram: int | None
    queue_timeout: int | None
    mode: str


def snap(value: int, multiple: int = 16) -> int:
    return max(multiple, int(round(value / multiple)) * multiple)


def random_seed() -> int:
    return random.randint(0, 2147483647)


def frames_for(duration_seconds: float, fps: float) -> int:
    """Frame count for a duration. Rounded to 4k+1, the layout Wan-family video models use."""
    n = max(1, round(duration_seconds * fps))
    k = max(1, round((n - 1) / 4))
    return min(1025, 4 * k + 1)


# ---- images ---------------------------------------------------------------
def image_mode(req: ImageGenRequest) -> str:
    if not req.references:
        return "t2i"
    return "img2img" if req.strength is not None else "edit"


def build_image_task(req: ImageGenRequest, inputs: Inputs, variant: dict, task_version: str) -> BuiltTask:
    defaults = variant.get("task_defaults", {})
    cfg: dict[str, Any] = {
        "image_width": snap(req.width),
        "image_height": snap(req.height),
        "steps": req.steps or defaults.get("steps") or 20,
        "seed": req.seed if req.seed is not None else random_seed(),
        "num_images_per_prompt": req.num_images,
    }
    guidance = req.guidance_scale if req.guidance_scale is not None else defaults.get("guidance_scale")
    if guidance is not None:
        cfg["guidance_scale"] = guidance
    args: dict[str, Any] = {
        "version": task_version,
        "base_model": {"name": req.model, "revision": None},
        "dtype": variant.get("dtype") or "auto",
        "prompt": req.prompt,
        "task_config": cfg,
    }
    if req.negative_prompt and req.negative_prompt.strip():
        args["negative_prompt"] = req.negative_prompt.strip()
    if req.references:
        per = IMAGE_EDIT_TOTAL_CHARS // len(req.references)
        args["images"] = [inputs.image_url(r, per) for r in req.references]
        if req.strength is not None:
            args["strength"] = req.strength
    if req.lora:
        args["lora"] = req.lora
    if variant.get("quantization_config"):
        args["quantization_config"] = variant["quantization_config"]
    if variant.get("components"):
        args["components"] = variant["components"]
    return BuiltTask(
        IMAGE_TASK, args, req.min_vram or variant.get("min_vram"), req.queue_timeout, image_mode(req)
    )


# ---- video ----------------------------------------------------------------
def video_mode(req: VideoGenRequest) -> str:
    """Mirror of the docs' input-mode priority order."""
    if req.animate:
        return "animate"
    if req.video:
        return "v2v"
    if req.references:
        return "r2v"
    if req.keyframes:
        return "keyframes"
    if req.last_image:
        return "flf2v"
    if req.audio and req.image:
        return "a2v"
    if req.image:
        return "i2v"
    return "t2v"


def validate_video_request(req: VideoGenRequest) -> str:
    """Raise ValueError with a human message for combinations the API documents as invalid."""
    has_media = any([req.image, req.last_image, req.keyframes, req.references, req.video, req.audio, req.animate])
    if not req.prompt.strip() and not has_media:
        raise ValueError("Add a prompt or at least one reference file.")
    if req.keyframes and (req.image or req.last_image):
        raise ValueError("Keyframes cannot be combined with a first or last frame image.")
    if req.last_image and not req.image:
        raise ValueError("A last frame needs a first frame image as well.")
    if req.mask_video and not (req.video or req.animate):
        raise ValueError("A mask video needs a source video or character animation.")
    if req.audio and not (req.image or any(r.type in ("image", "video") for r in req.references)):
        raise ValueError("Audio needs an image or visual reference to animate.")
    if req.references and all(r.type == "audio" for r in req.references):
        raise ValueError("References cannot be audio only. Add at least one image or video.")
    if req.animate and req.animate.mode == "replace":
        if not req.animate.background_video or not req.mask_video:
            raise ValueError("Character replacement needs a background video and a mask video.")
    if req.pipeline_args:
        bad = sorted(set(req.pipeline_args) & RESERVED_PIPELINE_KEYS)
        if bad:
            raise ValueError(f"pipeline_args cannot contain reserved keys: {', '.join(bad)}.")
    if req.loras:
        for lora in req.loras:
            if not isinstance(lora, dict) or not lora.get("model"):
                raise ValueError("Each LoRA needs a Hugging Face repo id in 'model'.")
    return video_mode(req)


def build_video_task(req: VideoGenRequest, inputs: Inputs, variant: dict, task_version: str) -> BuiltTask:
    mode = validate_video_request(req)
    defaults = variant.get("task_defaults", {})
    fps = req.fps or defaults.get("fps") or 16
    if req.num_frames:
        frames = req.num_frames
    elif req.duration_seconds:
        frames = frames_for(req.duration_seconds, fps)
    else:
        frames = defaults.get("num_frames") or 81
    cfg: dict[str, Any] = {
        "width": snap(req.width),
        "height": snap(req.height),
        "num_frames": min(1025, frames),
        "fps": fps,
        "steps": req.steps or defaults.get("steps") or 30,
        "seed": req.seed if req.seed is not None else random_seed(),
    }
    guidance = req.guidance_scale if req.guidance_scale is not None else defaults.get("guidance_scale")
    if guidance is not None:
        cfg["guidance_scale"] = guidance

    args: dict[str, Any] = {
        "version": task_version,
        "base_model": {"name": req.model, "revision": None},
        "dtype": variant.get("dtype") or "bfloat16",
        "task_config": cfg,
    }
    if req.prompt.strip():
        args["prompt"] = req.prompt.strip()
    if req.negative_prompt and req.negative_prompt.strip():
        args["negative_prompt"] = req.negative_prompt.strip()

    img = lambda ref: inputs.image_url(ref, VIDEO_IMAGE_MAX_CHARS)  # noqa: E731
    if req.image:
        args["image"] = img(req.image)
    if req.last_image:
        args["last_image"] = img(req.last_image)
    if req.keyframes:
        kfs = []
        for kf in req.keyframes:
            item: dict[str, Any] = {"image": img(kf.image), "frame_index": kf.frame_index}
            if kf.strength is not None:
                item["strength"] = kf.strength
            kfs.append(item)
        args["keyframes"] = kfs
    if req.references:
        refs = []
        for r in req.references:
            data = (
                img(r.media) if r.type == "image"
                else inputs.video_url(r.media) if r.type == "video"
                else inputs.audio_url(r.media)
            )
            refs.append({"type": r.type, "data": data})
        args["references"] = refs
    if req.video:
        args["video"] = inputs.video_url(req.video)
    if req.mask_video:
        args["mask_video"] = inputs.video_url(req.mask_video)
    if req.audio:
        args["audio"] = inputs.audio_url(req.audio)
    if req.animate:
        a = req.animate
        anim: dict[str, Any] = {"mode": a.mode}
        if a.pose_video:
            anim["pose_video"] = inputs.video_url(a.pose_video)
        if a.face_video:
            anim["face_video"] = inputs.video_url(a.face_video)
        if a.background_video:
            anim["background_video"] = inputs.video_url(a.background_video)
        if a.prev_segment_conditioning_frames:
            anim["prev_segment_conditioning_frames"] = a.prev_segment_conditioning_frames
        args["animate"] = anim
    if req.strength is not None:
        args["strength"] = req.strength
    if req.conditioning_scale is not None:
        args["conditioning_scale"] = req.conditioning_scale
    pipeline_args = req.pipeline_args if req.pipeline_args is not None else variant.get("pipeline_args")
    if pipeline_args:
        args["pipeline_args"] = pipeline_args
    if req.loras:
        args["loras"] = req.loras
    if variant.get("quantization_config"):
        args["quantization_config"] = variant["quantization_config"]
    if variant.get("components"):
        args["components"] = variant["components"]
    return BuiltTask(VIDEO_TASK, args, req.min_vram or variant.get("min_vram"), req.queue_timeout, mode)


def redact(obj: Any) -> Any:
    """Replace data URLs with a short placeholder so payloads can be stored and shown."""
    if isinstance(obj, str) and obj.startswith("data:"):
        mime = obj[5:].split(";", 1)[0]
        return f"<{mime} data URL, {len(obj)} chars>"
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj
