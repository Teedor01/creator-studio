from __future__ import annotations

import json
import os
from pathlib import Path


def _load() -> dict:
    here = Path(__file__).resolve()
    candidates = [Path(p) for p in [os.environ.get("LIMITS_FILE")] if p]
    candidates.append(here.parents[2] / "shared" / "limits.json")      # <project>/shared/limits.json (also /app/shared in Docker)
    for path in candidates:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data.get("max_image_bytes"), int) or data["max_image_bytes"] <= 0:
                raise RuntimeError(f"{path}: max_image_bytes must be a positive integer")
            return data
    raise RuntimeError("shared/limits.json not found. It defines the Crynux image size limit and must ship with the project.")


MAX_IMAGE_BYTES: int = _load()["max_image_bytes"]


def format_bytes(n: int) -> str:
    """'1,001 bytes', '245 KB (250,880 bytes)', '1.4 MB (1,468,006 bytes)'. Same rules as the frontend."""
    if n < 1024:
        return f"{n:,} bytes"
    if n < 1024 * 1024:
        return f"{round(n / 1024):,} KB ({n:,} bytes)"
    return f"{n / 1024 / 1024:.1f} MB ({n:,} bytes)"


def image_too_large_message(n: int, subject: str = "This image") -> str:
    return (
        f"{subject} is {format_bytes(n)}. Crynux allows a maximum of {MAX_IMAGE_BYTES:,} bytes. "
        "Please choose a smaller image before continuing."
    )
