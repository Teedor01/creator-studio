from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..errors import ValidationProblem
from .imaging import ImageError, sniff_image


class MediaValidationError(ValidationProblem):
    pass


EXT = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
    "video/mp4": ".mp4", "video/webm": ".webm",
    "audio/wav": ".wav", "audio/mpeg": ".mp3", "audio/ogg": ".ogg", "audio/flac": ".flac", "audio/mp4": ".m4a",
}


class MediaStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        (self.root / "media").mkdir(parents=True, exist_ok=True)
        (self.root / "uploads").mkdir(parents=True, exist_ok=True)

    def _write(self, rel: str, data: bytes) -> str:
        path = self.path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)
        return rel

    def save_media(self, gen_id: str, index: int, data: bytes, mime: str) -> str:
        return self._write(f"media/{gen_id}/{index}{EXT.get(mime, '.bin')}", data)

    def save_upload(self, upload_id: str, data: bytes, mime: str) -> str:
        return self._write(f"uploads/{upload_id}{EXT.get(mime, '.bin')}", data)

    def path(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if self.root not in p.parents and p != self.root:
            raise ValueError("Path escapes the data directory.")
        return p

    def read(self, rel: str) -> bytes:
        return self.path(rel).read_bytes()

    def delete_generation(self, gen_id: str) -> None:
        shutil.rmtree(self.path(f"media/{gen_id}"), ignore_errors=True)

    def delete_file(self, rel: str) -> None:
        try:
            self.path(rel).unlink(missing_ok=True)
        except OSError:
            pass


def validate_image_result(data: bytes) -> dict:
    if len(data) < 64:
        raise MediaValidationError("Crynux returned an empty or truncated image file.")
    try:
        mime, w, h = sniff_image(data)
    except ImageError as exc:
        raise MediaValidationError(f"The downloaded image is not valid: {exc}")
    return {"mime": mime, "width": w, "height": h, "duration": None}


def validate_video_result(data: bytes) -> dict:
    if len(data) < 1024:
        raise MediaValidationError("Crynux returned an empty or truncated video file.")
    if data[4:8] == b"ftyp":
        mime = "video/mp4"
    elif data[:4] == b"\x1a\x45\xdf\xa3":
        mime = "video/webm"
    else:
        raise MediaValidationError("The downloaded video is not a recognizable MP4 file.")
    info = {"mime": mime, "width": None, "height": None, "duration": None}
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            proc = subprocess.run(
                [ffprobe, "-v", "error", "-print_format", "json", "-show_entries",
                 "stream=width,height:format=duration", "-i", "pipe:0"],
                input=data, capture_output=True, timeout=30,
            )
            if proc.returncode != 0:
                raise MediaValidationError("The downloaded video could not be decoded (ffprobe rejected it).")
            meta = json.loads(proc.stdout or b"{}")
            for st in meta.get("streams", []):
                if st.get("width"):
                    info["width"], info["height"] = st["width"], st["height"]
                    break
            dur = (meta.get("format") or {}).get("duration")
            info["duration"] = float(dur) if dur else None
        except (subprocess.TimeoutExpired, ValueError):
            pass
    return info


def sniff_upload(data: bytes) -> tuple[str, str, int | None, int | None]:
    """Return (kind, mime, width, height) for an uploaded file or raise MediaValidationError."""
    head = data[:16]
    if head[:8] == b"\x89PNG\r\n\x1a\n" or head[:3] == b"\xff\xd8\xff" or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
        try:
            mime, w, h = sniff_image(data)
        except ImageError as exc:
            raise MediaValidationError(str(exc))
        return "image", mime, w, h
    if head[4:8] == b"ftyp":
        return ("audio", "audio/mp4", None, None) if head[8:12] in (b"M4A ", b"M4B ") else ("video", "video/mp4", None, None)
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "video", "video/webm", None, None
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio", "audio/wav", None, None
    if head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio", "audio/mpeg", None, None
    if head[:4] == b"OggS":
        return "audio", "audio/ogg", None, None
    if head[:4] == b"fLaC":
        return "audio", "audio/flac", None, None
    raise MediaValidationError("Unsupported file type. Use PNG, JPEG, WebP, MP4, WebM, WAV, MP3, OGG or FLAC.")
