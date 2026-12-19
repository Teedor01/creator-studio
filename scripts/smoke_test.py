#!/usr/bin/env python3

import argparse
import json
import struct
import sys
import time
import zlib
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path


def call(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors="replace")
        try:
            msg = json.loads(msg)["error"]["message"]
        except Exception:
            pass
        raise SystemExit(f"  HTTP {e.code} from backend: {msg}")
    except urllib.error.URLError as e:
        raise SystemExit(f"  Cannot reach the backend at {base}: {e.reason}. Is it running?")


def tiny_png(limit: int) -> bytes:
    """A small valid PNG that fits Crynux's image size limit (generated with the standard library only)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    for side in (32, 24, 16, 8):
        rows = b"".join(b"\x00" + bytes(v for x in range(side) for v in (x * 255 // side, y * 255 // side, 128)) for y in range(side))
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")
        if len(png) <= limit:
            return png
    raise SystemExit(f"Could not make a PNG within {limit} bytes.")


def upload_file(base, name, data: bytes, mime="image/png"):
    boundary = "----studiosmoke" + str(int(time.time() * 1000))
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(base + "/api/uploads", data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SystemExit("  Upload rejected by the backend: " + json.loads(e.read().decode())["error"]["message"])


def download(base, url, dest: Path):
    with urllib.request.urlopen(base + url, timeout=300) as r:
        dest.write_bytes(r.read())


def wait(base, gid, timeout, label):
    start, last = time.time(), None
    while time.time() - start < timeout:
        g = call(base, "GET", f"/api/generations/{gid}")
        state = (g["status"], g.get("phase"))
        if state != last:
            print(f"  [{int(time.time() - start):>4}s] {label}: {g['status']} ({g.get('phase')})")
            last = state
        if g["status"] in ("completed", "failed"):
            return g
        time.sleep(5)
    raise SystemExit(f"  Timed out after {timeout}s waiting for {label}. The task may still finish; check Generation History.")


def pick(models, cap=None, prefer=None):
    if prefer:
        return prefer
    for m in models:
        if cap is None or cap in m["capabilities"]:
            return m["id"]
    return models[0]["id"] if models else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="http://127.0.0.1:8000")
    ap.add_argument("--only", choices=["image", "video", "i2v"], help="Run a single test")
    ap.add_argument("--image-model")
    ap.add_argument("--video-model")
    ap.add_argument("--timeout", type=int, default=1800, help="Seconds to wait per generation")
    ap.add_argument("--out", default="smoke-test-results")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(exist_ok=True)
    report = [f"# Crynux Creator Studio smoke test\n\nRun at {datetime.now().isoformat(timespec='seconds')}\n"]
    results = {}

    print("1. Connection test")
    t = call(a.backend, "POST", "/api/config/test")
    for c in t["checks"]:
        print(f"  {'OK ' if c['ok'] else 'FAIL'} {c['name']}: {c['detail']}")
    report.append(f"## Connection\n\n- ok: {t['ok']}\n- message: {t['message']}\n" + "".join(f"- {c['name']}: {c['ok']} ({c['detail']})\n" for c in t["checks"]))
    if not t["ok"]:
        Path(out / "report.md").write_text("\n".join(report))
        raise SystemExit("\nConnection failed. Fix the key or base URL first (see README, section 'Configure your API key').")

    models = call(a.backend, "GET", "/api/models?refresh=true")
    print(f"  image models: {models['image']['source']}, {len(models['image']['models'])} found")
    print(f"  video models: {models['video']['source']}, {len(models['video']['models'])} found")
    if models["image"]["source"] != "live" or models["video"]["source"] != "live":
        print("  note: a catalog is using the documented fallback list; see Settings > Models for the error")

    def run(label, path, payload, kind):
        print(f"\n{label}")
        payload["client_request_id"] = uuid.uuid4().hex
        g = call(a.backend, "POST", path, payload)
        print(f"  submitted: generation {g['id']}")
        g = wait(a.backend, g["id"], a.timeout, label)
        entry = {"generation_id": g["id"], "model": g["model"], "status": g["status"], "task_id": g.get("crynux_task_id")}
        sec = g.get("duration_seconds")
        if g["status"] == "completed":
            files = []
            for m in g["media"]:
                ext = "png" if kind == "image" else "mp4"
                dest = out / f"{label.split('.')[0].strip()}-{g['id'][:8]}-{m['index']}.{ext}"
                download(a.backend, m["download_url"], dest)
                files.append(str(dest))
                print(f"  saved {dest} ({m['size_bytes']} bytes, {m.get('width')}x{m.get('height')})")
            entry["files"] = files
        else:
            print(f"  FAILED [{g.get('error_code')}]: {g.get('error_message')}")
            info = g.get("error_info") or {}
            for k in ("category", "stage", "upstream_status", "upstream_message", "hint"):
                if info.get(k) is not None:
                    print(f"    {k}: {info[k]}")
            entry["error"] = {"code": g.get("error_code"), "message": g.get("error_message"), "info": info}
        report.append(
            f"## {label}\n\n- generation: {g['id']}\n- model: {g['model']}\n- Crynux task id: {g.get('crynux_task_id')}\n"
            f"- status: {g['status']} (took {sec}s)\n- submitted payload (media redacted):\n\n```json\n{json.dumps(g.get('submitted'), indent=2)}\n```\n"
            f"- last Crynux status response:\n\n```json\n{json.dumps(g.get('raw_status'), indent=2)}\n```\n"
            + (f"- output files: {entry.get('files')}\n" if entry.get("files") else f"- error: {json.dumps(entry.get('error'), indent=2)}\n")
        )
        results[label] = entry
        return g

    image_gen = None
    if a.only in (None, "image", "i2v"):
        im = a.image_model or pick(models["image"]["models"], "t2i")
        image_gen = run("2. Image generation", "/api/generations/images", {
            "prompt": "A product photo of a white ceramic cup on a wooden table, soft window light",
            "model": im, "width": 1024, "height": 1024, "num_images": 1,
        }, "image")

    if a.only in (None, "video"):
        vm = a.video_model or pick(models["video"]["models"], "t2v")
        run("3. Text to video", "/api/generations/videos", {
            "prompt": "A golden retriever runs across a sunny meadow, camera tracking from the side, cinematic natural lighting",
            "model": vm, "width": 832, "height": 480, "duration_seconds": 2, "fps": 24,
        }, "video")

    if a.only in (None, "i2v"):
        limit = call(a.backend, "GET", "/api/config/status")["max_image_bytes"]
        png = tiny_png(limit)
        up = upload_file(a.backend, "smoke-input.png", png)
        print(f"\n4. Image to video: uploaded a {len(png)} byte input image (Crynux allows at most {limit}).")
        vm = a.video_model or pick(models["video"]["models"], "i2v")
        run("4. Image to video", "/api/generations/image-to-video", {
            "prompt": "The camera slowly pushes in, gentle movement, soft light",
            "model": vm, "image": {"upload_id": up["id"]},
            "width": 832, "height": 480, "duration_seconds": 2, "fps": 24,
        }, "video")

    (out / "report.md").write_text("\n".join(report))
    (out / "results.json").write_text(json.dumps(results, indent=2))
    print(f"\nReport written to {out / 'report.md'}")
    failed = [k for k, v in results.items() if v["status"] != "completed"]
    print("All requested generations completed." if not failed else f"Failed: {', '.join(failed)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
