#!/usr/bin/env python3

import json
import struct
import sys
import zlib
from pathlib import Path

limit = json.loads((Path(__file__).resolve().parent.parent / "shared" / "limits.json").read_text())["max_image_bytes"]


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


for side in (32, 24, 16, 8):
    rows = b"".join(b"\x00" + bytes(v for x in range(side) for v in (x * 255 // side, y * 255 // side, 128)) for y in range(side))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")
    if len(png) <= limit:
        out = Path(sys.argv[1] if len(sys.argv) > 1 else "tiny-input.png")
        out.write_bytes(png)
        print(f"Wrote {out} ({len(png)} bytes, {side}x{side}). Crynux allows at most {limit} bytes per image.")
        break
else:
    raise SystemExit(f"Could not make a PNG within {limit} bytes.")
