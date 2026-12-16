from __future__ import annotations

import base64
import io

from PIL import Image

from ..errors import ValidationProblem

ALLOWED = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


class ImageError(ValidationProblem):
    pass


def sniff_image(data: bytes) -> tuple[str, int, int]:
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            fmt = (im.format or "").upper()
            width, height = im.size
    except Exception:
        raise ImageError("That file is not a valid image.")
    if fmt not in ALLOWED:
        raise ImageError("Unsupported image format. Use PNG, JPEG or WebP.")
    return ALLOWED[fmt], width, height


def data_url(mime: str, data: bytes) -> str:
    """Wrap the ORIGINAL bytes as a data URL. Images are never resized, recompressed or converted."""
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
