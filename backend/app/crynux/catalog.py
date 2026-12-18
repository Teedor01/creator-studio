from __future__ import annotations

import logging
import time
from typing import Any

from ..errors import CrynuxError
from .availability import unsupported_reason

log = logging.getLogger("studio.catalog")


def nf4(components: list[str]) -> dict:
    return {
        "quant_method": "bitsandbytes",
        "components_to_quantize": components,
        "quant_kwargs": {
            "load_in_4bit": True,
            "bnb_4bit_quant_type": "nf4",
            "bnb_4bit_compute_dtype": "bfloat16",
            "bnb_4bit_use_double_quant": False,
        },
    }


# Example configurations taken from the official Crynux docs (24 GB tier unless noted).
DOC_PRESETS: dict[str, dict] = {
    "qwen/qwen-image-2.1": {
        "kind": "image", "id": "Qwen/Qwen-Image-2.1", "min_vram": 24, "dtype": "bfloat16",
        "quantization_config": nf4(["transformer", "text_encoder"]),
        "task_defaults": {"steps": 8},
    },
    "tongyi-mai/z-image-turbo": {
        "kind": "image", "id": "Tongyi-MAI/Z-Image-Turbo", "min_vram": 24, "dtype": "bfloat16",
        "quantization_config": nf4(["transformer"]),
        "task_defaults": {"steps": 9},
    },
    "black-forest-labs/flux.2-klein-4b": {
        "kind": "image", "id": "black-forest-labs/FLUX.2-klein-4B", "min_vram": 80, "dtype": "bfloat16",
        "quantization_config": None,
        "task_defaults": {"steps": 4, "guidance_scale": 1},
    },
    "wan-ai/wan2.2-ti2v-5b-diffusers": {
        "kind": "video", "id": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "min_vram": 24, "dtype": "bfloat16",
        "quantization_config": nf4(["transformer", "text_encoder"]),
        "task_defaults": {"steps": 20, "guidance_scale": 5.0, "fps": 24, "num_frames": 49, "width": 832, "height": 480},
        "capabilities": ["t2v", "i2v"],
    },
    "wan-ai/wan2.1-flf2v-14b-720p-diffusers": {
        "kind": "video", "id": "Wan-AI/Wan2.1-FLF2V-14B-720P-Diffusers", "min_vram": 24, "dtype": "bfloat16",
        "quantization_config": nf4(["transformer", "text_encoder"]),
        "task_defaults": {"steps": 30, "guidance_scale": 5.5, "fps": 16, "num_frames": 81, "width": 832, "height": 480},
        "capabilities": ["flf2v"],
    },
    "wan-ai/wan2.2-t2v-a14b-diffusers": {
        "kind": "video", "id": "Wan-AI/Wan2.2-T2V-A14B-Diffusers", "min_vram": 32, "dtype": "bfloat16",
        "quantization_config": nf4(["transformer", "transformer_2", "text_encoder"]),
        "task_defaults": {"steps": 40, "guidance_scale": 4.0, "fps": 16, "num_frames": 81, "width": 832, "height": 480},
        "pipeline_args": {"guidance_scale_2": 3.0},
        "capabilities": ["t2v"],
    },
    "wan-ai/wan2.2-i2v-a14b-diffusers": {
        "kind": "video", "id": "Wan-AI/Wan2.2-I2V-A14B-Diffusers", "min_vram": 32, "dtype": "bfloat16",
        "quantization_config": nf4(["transformer", "transformer_2", "text_encoder"]),
        "task_defaults": {"steps": 40, "guidance_scale": 4.0, "fps": 16, "num_frames": 81, "width": 832, "height": 480},
        "pipeline_args": {"guidance_scale_2": 3.0},
        "capabilities": ["i2v", "flf2v"],
    },
}


def infer_capabilities(kind: str, model_id: str) -> tuple[list[str], str]:
    """Return (capabilities, source) where source is 'docs' or 'inferred'."""
    name = model_id.lower()
    preset = DOC_PRESETS.get(name)
    if preset and preset.get("capabilities"):
        return list(preset["capabilities"]), "docs"
    if kind == "image":
        if "qwen-image" in name or "flux.2" in name:
            return ["t2i", "edit"], "docs"
        if "z-image" in name or "stable-diffusion" in name or "sd3" in name:
            return ["t2i", "img2img"], "docs"
        return ["t2i"], "inferred"
    caps: list[str] = []
    if "ti2v" in name:
        caps = ["t2v", "i2v"]
    elif "flf2v" in name:
        caps = ["flf2v"]
    elif "vace" in name:
        caps = ["t2v", "r2v", "v2v"]
    elif "animate" in name:
        caps = ["animate"]
    elif "s2v" in name or "audio" in name:
        caps = ["a2v"]
    elif "ltx" in name:
        caps = ["t2v", "i2v", "keyframes"]
    elif "i2v" in name:
        caps = ["i2v"] + (["flf2v"] if "a14b" in name else [])
    elif "t2v" in name:
        caps = ["t2v"]
    else:
        caps = ["t2v"]
    return caps, "inferred"


def supports_negative_prompt(kind: str, model_id: str) -> bool:
    n = model_id.lower()
    return not ("turbo" in n or "klein" in n)


def extract_rows(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("data", "models", "items", "result"):
            val = payload.get(key)
            if isinstance(val, list):
                return [r for r in val if isinstance(r, dict)]
            if isinstance(val, dict):
                inner = extract_rows(val)
                if inner:
                    return inner
    return []


def _row_id(row: dict) -> str | None:
    base = row.get("base_model")
    for cand in (row.get("id"), row.get("name"), row.get("model"), base.get("name") if isinstance(base, dict) else base):
        if isinstance(cand, str) and cand.strip():
            return cand.strip()
    return None


def _variant_from_row(row: dict) -> dict:
    v = {
        "min_vram": row.get("min_vram"),
        "dtype": row.get("dtype") or row.get("execution_dtype"),
        "quantization_config": row.get("quantization_config"),
        "components": row.get("components"),
        "loras": row.get("loras") or row.get("lora"),
    }
    return {k: val for k, val in v.items() if val is not None}


def _doc_variant(preset: dict) -> dict:
    v = {
        "min_vram": preset.get("min_vram"),
        "dtype": preset.get("dtype"),
        "quantization_config": preset.get("quantization_config"),
    }
    return {k: val for k, val in v.items() if val is not None}


def _model_entry(kind: str, model_id: str, variants: list[dict], source: str) -> dict:
    preset = DOC_PRESETS.get(model_id.lower(), {})
    caps, caps_src = infer_capabilities(kind, model_id)
    variants = sorted(variants or [{}], key=lambda v: (v.get("min_vram") is None, v.get("min_vram") or 0))
    return {
        "id": model_id,
        "kind": kind,
        "source": source,
        "variants": variants,
        "capabilities": caps,
        "capabilities_source": caps_src,
        "negative_prompt": supports_negative_prompt(kind, model_id),
        "task_defaults": preset.get("task_defaults", {}),
        "pipeline_args": preset.get("pipeline_args"),
        "unsupported_reason": unsupported_reason(model_id),     # set for ids Crynux cannot run, even if a catalog lists them
    }


def documented_models(kind: str) -> list[dict]:
    return [
        _model_entry(kind, p["id"], [_doc_variant(p)], "documented")
        for p in DOC_PRESETS.values()
        if p["kind"] == kind
    ]


class Catalog:
    """Model catalog, cached PER USER: a user's project decides which models are loaded for them."""

    MAX_ENTRIES = 512

    def __init__(self, creds, ttl: int = 300):
        self.creds = creds
        self.ttl = ttl
        self._cache: dict[tuple[str, str], tuple[float, dict, str | None]] = {}
        creds.on_change(self.invalidate)

    def invalidate(self, user_id: str) -> None:
        for key in [k for k in self._cache if k[0] == user_id]:
            self._cache.pop(key, None)

    async def get(self, user_id: str, kind: str, refresh: bool = False) -> dict:
        version = self.creds.version(user_id)
        cached = self._cache.get((user_id, kind))
        if cached and not refresh and cached[2] == version and time.time() - cached[0] < self.ttl:
            return cached[1]
        result = await self._load(user_id, kind)
        ttl_ok = result["source"] == "live"
        self._cache[(user_id, kind)] = (time.time() if ttl_ok else time.time() - self.ttl + 20, result, version)
        while len(self._cache) > self.MAX_ENTRIES:
            self._cache.pop(next(iter(self._cache)), None)
        return result

    async def _load(self, user_id: str, kind: str) -> dict:
        error: dict | None = None
        try:
            client = self.creds.client_for(user_id)
        except CrynuxError as exc:
            error = exc.to_dict()
        else:
            try:
                rows = extract_rows(await client.list_models(kind))
                grouped: dict[str, list[dict]] = {}
                for row in rows:
                    mid = _row_id(row)
                    if mid:
                        grouped.setdefault(mid, []).append(_variant_from_row(row))
                if grouped:
                    models = [_model_entry(kind, mid, vs, "live") for mid, vs in grouped.items()]
                    return {"kind": kind, "source": "live", "models": models, "error": None, "fetched_at": time.time()}
                error = {"code": "empty_catalog", "message": "Crynux returned no loaded models for this project."}
            except CrynuxError as exc:       # the catalog is a soft fallback: it never flags a key, jobs and "Test connection" do
                error = exc.to_dict()
        return {
            "kind": kind,
            "source": "documented",
            "models": documented_models(kind),
            "error": error,
            "fetched_at": time.time(),
        }

    async def resolve_variant(self, user_id: str, kind: str, model: str, min_vram: int | None = None) -> dict:
        """Settings to submit with a model: dtype, quantization, components, defaults."""
        try:
            cat = await self.get(user_id, kind)
        except Exception:  # catalog problems must never block a submission
            cat = {"models": []}
        entry = next((m for m in cat["models"] if m["id"].lower() == model.lower()), None)
        preset = DOC_PRESETS.get(model.lower())
        variant: dict = {}
        if entry:
            vs = entry["variants"]
            chosen = next((v for v in vs if min_vram and v.get("min_vram") == min_vram), vs[0] if vs else {})
            variant = dict(chosen)
        if preset:
            trust_row = bool(entry and entry["source"] == "live" and variant.get("dtype"))
            if not trust_row:
                for k, v in _doc_variant(preset).items():
                    variant.setdefault(k, v)
            variant["task_defaults"] = preset.get("task_defaults", {})
            if preset.get("pipeline_args"):
                variant["pipeline_args"] = preset["pipeline_args"]
        if min_vram:
            variant["min_vram"] = min_vram
        return variant
