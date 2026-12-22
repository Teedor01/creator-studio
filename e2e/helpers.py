import re
import time

from playwright.sync_api import Page, expect

from conftest import API, WEB


def go(page: Page, path: str):
    page.goto(WEB + path)


def nav(page: Page, label: str):
    page.get_by_role("link", name=label).first.click()


def generate_button(page: Page):
    return page.get_by_role("button", name=re.compile(r"^Generate"))


def prompt_box(page: Page):
    return page.locator("textarea").first


def wait_status(page: Page, text: str, timeout=45000):
    expect(page.get_by_text(text, exact=True).first).to_be_visible(timeout=timeout)


def image_prompt(page: Page, prompt: str):
    go(page, "/image")
    expect(page.get_by_role("heading", name="Image Studio")).to_be_visible()
    prompt_box(page).fill(prompt)


def make_image(page: Page, prompt: str, stack, count: int | None = None):
    """Generate one image through the UI and return the finished generation record."""
    image_prompt(page, prompt)
    generate_button(page).click()
    wait_status(page, "Completed")
    items = stack.api("GET", "/api/generations?q=" + prompt.replace(" ", "%20")).json()["items"]
    return items[0]


def seed_png(path, size=(200, 120), noise=False):
    from PIL import Image
    import os
    img = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)) if noise else Image.new("RGB", size, (30, 120, 200))
    img.save(path)
    return str(path)


def model_select(page: Page):
    return page.locator('select:has(option:text-is("Other model id..."))').first


def task_for(stack, needle: str) -> dict:
    """The mock's record of the task whose prompt contains `needle`."""
    for _ in range(40):
        for t in reversed(stack.mock_tasks()):
            if needle in t["args"].get("prompt", ""):
                return t
        time.sleep(0.25)
    raise AssertionError(f"mock never received a task containing {needle!r}")


def toast_text(page: Page) -> str:
    return page.locator('[aria-live="polite"]').last.inner_text()


def slot(page: Page, label: str):
    """The hidden file input inside the Dropzone whose caption is `label`."""
    return page.locator(f"xpath=//span[normalize-space()='{label}']/following-sibling::div//input[@type='file']")


def mode(page: Page, label: str):
    page.get_by_role("tab", name=label).click()


def video_prompt(page: Page, text: str):
    go(page, "/video")
    expect(page.get_by_role("heading", name="Video Studio")).to_be_visible()
    prompt_box(page).fill(text)


def video_model(page: Page):
    return model_select(page)


def video_ready(page: Page) -> dict:
    """Wait for the first <video> to load and actually play a little; return its facts."""
    return page.locator("video").first.evaluate("""async v => {
        if (v.readyState < 2) await new Promise(r => { v.addEventListener('loadeddata', r, {once: true}); setTimeout(r, 10000) })
        v.muted = true
        let played = false
        try { await v.play(); await new Promise(r => setTimeout(r, 700)); played = v.currentTime > 0 } catch (e) {}
        return { ready: v.readyState, w: v.videoWidth, h: v.videoHeight, d: v.duration, played }
    }""")


# ---- exact-size images for the upload limit tests ---------------------------------------------
def png_of_size(n: int) -> bytes:
    """A valid PNG of exactly n bytes (padded with an ancillary tEXt chunk that decoders ignore)."""
    import io
    import struct
    import zlib

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (30, 120, 200)).save(buf, "PNG")
    base = buf.getvalue()
    if n == len(base):
        return base
    need = n - len(base)
    assert need >= 14, f"cannot make a valid PNG of {n} bytes"
    iend = base.rfind(b"\x00\x00\x00\x00IEND")
    data = b"k\x00" + b"x" * (need - 12 - 2)
    chunk = struct.pack(">I", len(data)) + b"tEXt" + data + struct.pack(">I", zlib.crc32(b"tEXt" + data))
    out = base[:iend] + chunk + base[iend:]
    assert len(out) == n
    return out


def file_payload(size: int, name: str = "img.png", mime: str = "image/png") -> dict:
    """A file for set_input_files(): exactly `size` bytes."""
    return {"name": name, "mimeType": mime, "buffer": png_of_size(size)}


def mock_state(stack) -> dict:
    from conftest import MOCK_PORT
    return stack.client.get(f"http://127.0.0.1:{MOCK_PORT}/__mock/state").json()


def watch_requests(page) -> list:
    reqs: list = []
    page.on("request", lambda r: reqs.append((r.method, r.url)))
    return reqs


def upload_posts(reqs) -> list:
    return [r for r in reqs if r[0] == "POST" and r[1].endswith("/api/uploads")]


def generation_posts(reqs) -> list:
    return [r for r in reqs if r[0] == "POST" and "/api/generations/" in r[1] and not r[1].endswith("/regenerate")]


def error_texts(page):
    return page.get_by_test_id("error-message")
