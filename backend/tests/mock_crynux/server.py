from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import random
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from PIL import Image, ImageDraw

KEY = os.environ.get("MOCK_CRYNUX_KEY", "mock-key-123")
# The image size limit comes from the same shared file the studio uses.
MAX_IMAGE_BYTES = json.loads((Path(__file__).resolve().parents[3] / "shared" / "limits.json").read_text())["max_image_bytes"]
TOKEN = "tokmock1234"
PREFIX = f"/api/{TOKEN}/v1"
CACHE = Path(tempfile.gettempdir()) / "mock-crynux-cache"
CACHE.mkdir(exist_ok=True)

NF4 = {"quant_method": "bitsandbytes", "components_to_quantize": ["transformer", "text_encoder"],
       "quant_kwargs": {"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_compute_dtype": "bfloat16"}}
CATALOG = {
    "image": [
        {"id": "Qwen/Qwen-Image-2.1", "min_vram": 24, "dtype": "bfloat16", "quantization_config": NF4},
        {"id": "Qwen/Qwen-Image-2.1", "min_vram": 48, "dtype": "bfloat16"},
        {"id": "Tongyi-MAI/Z-Image-Turbo", "min_vram": 24, "dtype": "bfloat16"},
        {"id": "black-forest-labs/FLUX.2-klein-4B", "min_vram": 80, "dtype": "bfloat16"},
        # A loaded model whose catalog row carries no dtype: "auto" has nothing to resolve against.
        {"id": "gpt-image-2.5-sunburst", "min_vram": 24},
        # Simulation only (not evidence of any real Crynux catalog): an id that a catalog may LIST but that has no
        # Hugging Face repo behind it. Real Crynux answered this id with the error raised in validate().
        {"id": "gpt-image-2.5-flare", "min_vram": 24, "dtype": "bfloat16"},
    ],
    "video": [
        {"id": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "min_vram": 24, "dtype": "bfloat16", "quantization_config": NF4},
        {"id": "Wan-AI/Wan2.1-FLF2V-14B-720P-Diffusers", "min_vram": 24, "dtype": "bfloat16", "quantization_config": NF4},
        {"id": "Lightricks/LTX-Video-0.9.8", "min_vram": 24, "dtype": "bfloat16"},
        {"id": "Wan-AI/Wan2.1-VACE-14B-Diffusers", "min_vram": 48, "dtype": "bfloat16"},
        {"id": "Wan-AI/Wan2.2-Animate-14B-Diffusers", "min_vram": 48, "dtype": "bfloat16"},
        {"id": "Wan-AI/Wan2.2-S2V-14B-Diffusers", "min_vram": 48, "dtype": "bfloat16"},
    ],
}
RESERVED = {"prompt", "negative_prompt", "image", "last_image", "video", "mask_video", "width", "height",
            "num_frames", "fps", "num_inference_steps", "guidance_scale", "true_cfg_scale", "strength",
            "conditioning_scale", "generator"}

DEFAULTS = {"latency_ms": 0, "queue_seconds": 1.0, "run_seconds": 2.0, "drop_status_n": 0, "break_n": 0,
            "rate_limit_n": 0, "credits_exhausted": False, "invalid_json_n": 0, "empty_catalog": False,
            "error_format": "openai", "size_multiple": 0, "tiny_images": False, "create_status": 0, "create_delay_s": 0.0,
            "status_error_code": 0}


class State:
    def __init__(self):
        self.reset()

    def reset(self):
        self.cfg = dict(DEFAULTS)
        self.tasks: dict[str, dict] = {}
        self.create_attempts = 0
        self.oversize_rejected = 0

    def take(self, key: str) -> bool:
        if self.cfg.get(key, 0) > 0:
            self.cfg[key] -= 1
            return True
        return False


S = State()
app = FastAPI(title="Mock Crynux AS")


def err(status: int, message: str) -> Response:
    """Error response in the shape selected by cfg.error_format, so the studio's parsing can be exercised."""
    fmt = S.cfg.get("error_format", "openai")
    if fmt == "detail": return JSONResponse(status_code=status, content={"detail": message})
    if fmt == "detail_list":
        return JSONResponse(status_code=status, content={"detail": [{"loc": ["body", "task_args"], "msg": message, "type": "value_error"}]})
    if fmt == "message": return JSONResponse(status_code=status, content={"message": message, "code": status})
    if fmt == "text": return Response(message, status_code=status, media_type="text/plain")
    if fmt == "html":
        return Response(f"<html><head><title>{status} Error</title></head><body><h1>{status} Error</h1><p>{message}</p></body></html>", status_code=status, media_type="text/html")
    if fmt == "empty": return Response(status_code=status)
    return JSONResponse(status_code=status, content={"error": {"message": message, "type": "invalid_request_error"}})


def video_modes(name: str) -> set[str]:
    n = name.lower()
    if "ti2v" in n: return {"t2v", "i2v"}
    if "flf2v" in n: return {"flf2v"}
    if "ltx" in n: return {"t2v", "i2v", "keyframes"}
    if "vace" in n: return {"t2v", "r2v", "v2v"}
    if "animate" in n: return {"animate"}
    if "s2v" in n: return {"a2v"}
    return {"t2v"}


def derive_mode(a: dict) -> str:
    if a.get("animate"): return "animate"
    if a.get("video"): return "v2v"
    if a.get("references"): return "r2v"
    if a.get("keyframes"): return "keyframes"
    if a.get("last_image"): return "flf2v"
    if a.get("audio") and a.get("image"): return "a2v"
    if a.get("image"): return "i2v"
    return "t2v"


def redact(o):
    if isinstance(o, str) and o.startswith("data:"):
        return f"<{o[5:].split(';')[0]} {len(o)} chars>"
    if isinstance(o, dict): return {k: redact(v) for k, v in o.items()}
    if isinstance(o, list): return [redact(v) for v in o]
    return o


def check_media(o, prefix: str, field: str):
    if not isinstance(o, str) or not o.startswith(f"data:{prefix}/") or ";base64," not in o:
        raise ValueError(f"{field} must be a base64 data URL of type {prefix}/*")
    if prefix == "image":
        size = len(base64.b64decode(o.split(";base64,", 1)[1]))
        if size > MAX_IMAGE_BYTES:
            S.oversize_rejected += 1
            raise ValueError(f"{field}: image exceeds the maximum allowed size of {MAX_IMAGE_BYTES} bytes (got {size} bytes)")


def validate(task_type: int, a: dict) -> tuple[str, str | None]:
    """Return (kind/mode, error). Mirrors the documented rules for ImageTaskArgs and VideoTaskArgs."""
    for f in ("version", "base_model", "task_config"):
        if f not in a: raise ValueError(f"task_args.{f} is required")
    name = (a["base_model"] or {}).get("name")
    kind = "image" if task_type == 0 else "video"
    if name and name.lower() == "gpt-image-2.5-flare":
        raise ValueError("invalid base model: huggingface model not found")
    if not name or name not in {m["id"] for m in CATALOG[kind]}:
        raise ValueError(f"model {name} is not ready on this project")
    # Crynux resolves dtype "auto" from the loaded-models row; with no dtype to resolve it rejects the task.
    dtype = a.get("dtype", "auto")
    if dtype == "auto":
        dtype = next((m.get("dtype") for m in CATALOG[kind] if m["id"] == name and m.get("dtype")), None)
    if dtype not in ("float16", "bfloat16", "float32"):
        raise ValueError("invalid execution configuration: dtype must be float16, bfloat16, or float32")
    cfg = a["task_config"]
    if task_type == 0:
        if not str(a.get("prompt", "")).strip(): raise ValueError("prompt is required")
        for f in ("image_width", "image_height", "steps"):
            if not isinstance(cfg.get(f), int) or cfg[f] <= 0: raise ValueError(f"task_config.{f} must be a positive integer")
        if cfg["image_width"] % 8 or cfg["image_height"] % 8 or max(cfg["image_width"], cfg["image_height"]) > 3840:
            raise ValueError("image dimensions must be multiples of 8 and at most 3840")
        mult = S.cfg["size_multiple"]
        for f in ("image_width", "image_height"):
            if mult and cfg[f] % mult: raise ValueError(f"task_config.{f} ({cfg[f]}) must be divisible by {mult}.")
        if not 1 <= cfg.get("num_images_per_prompt", 1) <= 10: raise ValueError("num_images_per_prompt must be 1..10")
        if "turbo" in name.lower() and str(a.get("negative_prompt", "")).strip():
            raise ValueError("negative_prompt is not supported by distilled Turbo checkpoints")
        imgs = a.get("images") or []
        if len(imgs) > 16: raise ValueError("at most 16 images")
        for i in imgs: check_media(i, "image", "images[]")
        return "edit" if imgs else "t2i", None
    # video
    for f in ("width", "height", "num_frames", "steps"):
        if not isinstance(cfg.get(f), int) or cfg[f] <= 0: raise ValueError(f"task_config.{f} must be a positive integer")
    if max(cfg["width"], cfg["height"]) > 4096 or cfg["num_frames"] > 1025: raise ValueError("video size or num_frames too large")
    mult = S.cfg["size_multiple"]
    for f in ("width", "height"):
        if mult and cfg[f] % mult: raise ValueError(f"task_config.{f} ({cfg[f]}) must be divisible by {mult}.")
    for f in ("image", "last_image"):
        if a.get(f): check_media(a[f], "image", f)
    for f in ("video", "mask_video"):
        if a.get(f): check_media(a[f], "video", f)
    if a.get("audio"): check_media(a["audio"], "audio", "audio")
    for kf in a.get("keyframes") or []: check_media(kf.get("image"), "image", "keyframes[].image")
    for r in a.get("references") or []: check_media(r.get("data"), r.get("type", "?"), "references[].data")
    if a.get("keyframes") and (a.get("image") or a.get("last_image")): raise ValueError("keyframes cannot be combined with image or last_image")
    if a.get("last_image") and not a.get("image"): raise ValueError("last_image requires image")
    if a.get("mask_video") and not (a.get("video") or a.get("animate")): raise ValueError("mask_video requires video or animate")
    an = a.get("animate")
    if an and an.get("mode") == "replace" and not (an.get("background_video") and a.get("mask_video")):
        raise ValueError("animate replace requires background_video and mask_video")
    if a.get("audio") and not (a.get("image") or a.get("references")): raise ValueError("audio requires image or references")
    bad = set(a.get("pipeline_args") or {}) & RESERVED
    if bad: raise ValueError(f"pipeline_args contains reserved keys: {sorted(bad)}")
    if not str(a.get("prompt", "")).strip() and not any(a.get(k) for k in ("image", "keyframes", "references", "video", "animate")):
        raise ValueError("prompt or media is required")
    mode = derive_mode(a)
    if mode not in video_modes(name): raise ValueError(f"model {name} does not support {mode} generation")
    return mode, None


class Chaos:
    """Pure ASGI middleware: latency, rate limiting, dropped connections, non-JSON bodies."""

    def __init__(self, inner): self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith("/__mock") or scope["path"].startswith("/files"):
            return await self.inner(scope, receive, send)
        if scope["method"] == "POST" and scope["path"].endswith("/inference_tasks"):
            S.create_attempts += 1
        if S.cfg["latency_ms"]: await asyncio.sleep(S.cfg["latency_ms"] / 1000)
        if S.take("break_n"):
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json"), (b"content-length", b"500")]})
            await send({"type": "http.response.body", "body": b'{"da', "more_body": False})
            return
        if S.take("rate_limit_n"):
            return await err(429, "rate limit exceeded")(scope, receive, send)
        if S.take("invalid_json_n"):
            return await Response("<html>gateway exploded</html>", media_type="text/html")(scope, receive, send)
        auth = dict(scope["headers"]).get(b"authorization", b"").decode()
        if auth != f"Bearer {KEY}":
            return await err(401, "invalid api key")(scope, receive, send)
        return await self.inner(scope, receive, send)


app.add_middleware(Chaos)


# ---- media generation ---------------------------------------------------------------------
def make_png(w: int, h: int, label: str, seed: int) -> bytes:
    rnd = random.Random(seed)
    if S.cfg["tiny_images"]:                       # a few hundred bytes: small enough to be reused as an input
        img = Image.new("RGB", (24, 24), tuple(rnd.randint(30, 220) for _ in range(3)))
        buf = io.BytesIO(); img.save(buf, "PNG", optimize=True); return buf.getvalue()
    k = min(1.0, 1024 / max(w, h))
    w, h = max(64, int(w * k)), max(64, int(h * k))
    img = Image.new("RGB", (w, h))
    c1 = tuple(rnd.randint(30, 200) for _ in range(3)); c2 = tuple(rnd.randint(30, 200) for _ in range(3))
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        row = tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3))
        for x in range(w): px[x, y] = row
    d = ImageDraw.Draw(img)
    d.rectangle([w // 8, h // 3, w * 7 // 8, h * 2 // 3], outline=(255, 255, 255), width=3)
    d.text((w // 8 + 12, h // 3 + 12), label[:60], fill=(255, 255, 255))
    d.text((w // 8 + 12, h // 3 + 32), f"{w}x{h} seed {seed}", fill=(255, 255, 255))
    buf = io.BytesIO(); img.save(buf, "PNG"); return buf.getvalue()


def make_mp4(w: int, h: int, frames: int, fps: float) -> bytes:
    frames = min(frames, 72); fps = min(max(fps, 8), 30)
    k = min(1.0, 640 / max(w, h))
    w, h = int(w * k), int(h * k)
    w -= w % 2; h -= h % 2
    key = hashlib.md5(f"{w}x{h}-{frames}-{fps}".encode()).hexdigest()
    out = CACHE / f"{key}.mp4"
    if not out.exists():
        tmp = out.with_suffix(".tmp.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate={fps}:duration={frames / fps:.2f}",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)], check=True)
        tmp.replace(out)
    return out.read_bytes()


# ---- task lifecycle -----------------------------------------------------------------------
def task_state(t: dict) -> dict:
    p = t["prompt"]
    elapsed = time.time() - t["created"]
    q, r = S.cfg["queue_seconds"], (25.0 if "[SLOW]" in p else S.cfg["run_seconds"])
    base = {"id": t["id"], "task_type": t["task_type"]}
    if "[BADSTATUS]" in p: return {**base, "unexpected": True}
    if elapsed < q: return {**base, "status": "running", "phase": "queued"}
    if elapsed < q + r:
        phase = ["running", "running", "validating"][min(2, int((elapsed - q) / r * 3))]
        return {**base, "status": "running", "phase": phase, "estimated_completion_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t["created"] + q + r))}
    if "[FAIL]" in p: return {**base, "status": "failed", "phase": "failed", "error_message": "Mock GPU out of memory while sampling"}
    return {**base, "status": "success", "phase": "success"}


@app.get(PREFIX + "/models/{kind}")
def models(kind: str):
    if kind not in CATALOG: return err(404, "unknown model kind")
    if S.cfg["empty_catalog"]: return {"data": []}
    return {"data": CATALOG[kind]}


@app.post(PREFIX + "/inference_tasks")
async def create(request: Request):
    if S.cfg["create_delay_s"]: await asyncio.sleep(S.cfg["create_delay_s"])
    if S.cfg["create_status"]: return err(S.cfg["create_status"], "mock failure while creating the task")
    if S.cfg["credits_exhausted"]: return err(402, "insufficient credits")
    try: body = await request.json()
    except Exception: return err(400, "body must be JSON")
    if body.get("task_type") not in (0, 3): return err(400, "task_type must be 0 or 3")
    if not isinstance(body.get("task_args"), str): return err(400, "task_args must be a JSON string")
    if not body.get("task_version"): return err(400, "task_version is required")
    if "task_fee" in body: return err(400, "task_fee must not be sent")
    try:
        args = json.loads(body["task_args"])
        mode, _ = validate(body["task_type"], args)
    except (ValueError, TypeError, json.JSONDecodeError) as e:
        return err(400, str(e))
    prompt = str(args.get("prompt", ""))
    if "[NOID]" in prompt: return {"data": {"note": "no id here"}}
    tid = "mock-" + uuid.uuid4().hex[:12]
    S.tasks[tid] = {"id": tid, "task_type": body["task_type"], "args": args, "prompt": prompt, "mode": mode,
                    "created": time.time(), "polls": 0, "body_keys": sorted(body), "min_vram": body.get("min_vram"),
                    "queue_timeout": body.get("queue_timeout")}
    return {"data": {"id": tid}}


@app.get(PREFIX + "/inference_tasks/{tid}")
def status(tid: str, request: Request):
    t = S.tasks.get(tid)
    if not t: return err(404, "task not found")
    if S.take("drop_status_n"): return Response("upstream busy", status_code=503)
    if S.cfg["status_error_code"]: return err(S.cfg["status_error_code"], "upstream gateway failure while reading task status")
    t["polls"] += 1
    st = task_state(t)
    if st.get("status") == "success":
        base = str(request.base_url).rstrip("/")
        if t["task_type"] == 0:
            n = t["args"]["task_config"].get("num_images_per_prompt", 1)
            st["result_download_urls"] = [f"{base}/files/{tid}/{i}" for i in range(n)]
        else:
            st["result_download_url"] = f"{base}/files/{tid}/video"
    return {"data": st}


def result_bytes(t: dict, kind: str, index: int):
    if "[NOMEDIA]" in t["prompt"]: return None
    if task_state(t).get("status") != "success": return None
    if "[CORRUPT]" in t["prompt"]: return b"this is not media " * 200
    cfg = t["args"]["task_config"]
    if kind == "image":
        return make_png(cfg["image_width"], cfg["image_height"], t["prompt"], cfg.get("seed", 0) + index)
    return make_mp4(cfg["width"], cfg["height"], cfg["num_frames"], cfg.get("fps", 16))


def serve(tid: str, kind: str, index: int):
    t = S.tasks.get(tid)
    if not t: return err(404, "task not found")
    data = result_bytes(t, kind, index)
    if data is None: return err(404, "result not available")
    return Response(data, media_type="image/png" if kind == "image" else "video/mp4")


@app.get(PREFIX + "/inference_tasks/{tid}/images/{i}")
def dl_image(tid: str, i: int): return serve(tid, "image", i)


@app.get(PREFIX + "/inference_tasks/{tid}/video")
def dl_video(tid: str): return serve(tid, "video", 0)


@app.get("/files/{tid}/{name}")
def public_file(tid: str, name: str):  # public result URLs need no auth
    return serve(tid, "video" if name == "video" else "image", int(name) if name.isdigit() else 0)


# ---- control plane ------------------------------------------------------------------------
@app.post("/__mock/config")
async def set_config(request: Request):
    S.cfg.update(await request.json()); return S.cfg


@app.post("/__mock/reset")
def reset():
    S.reset(); return {"ok": True}


@app.get("/__mock/state")
def state(): return {"config": S.cfg, "tasks": len(S.tasks), "create_attempts": S.create_attempts, "oversize_rejected": S.oversize_rejected}


@app.get("/__mock/tasks")
def tasks():
    return [{"id": t["id"], "task_type": t["task_type"], "mode": t["mode"], "args": redact(t["args"]),
             "polls": t["polls"], "min_vram": t["min_vram"], "queue_timeout": t["queue_timeout"], "body_keys": t["body_keys"]}
            for t in S.tasks.values()]
