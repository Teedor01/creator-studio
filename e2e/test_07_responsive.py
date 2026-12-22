import re

import pytest
from playwright.sync_api import expect

from conftest import WEB, shot
from helpers import generate_button, go, mode, prompt_box, slot, wait_status

ROUTES = ["/", "/image", "/video", "/creations", "/history", "/prompts", "/settings"]


@pytest.fixture(scope="module", autouse=True)
def content(stack):
    stack.mock_reset()
    stack.mock_config(queue_seconds=0.3, run_seconds=0.6)
    ids = []
    for i, (kind, extra) in enumerate([("image", {}), ("image", {"width": 864, "height": 1536}), ("video", {"duration_seconds": 2, "fps": 16})]):
        model = "Qwen/Qwen-Image-2.1" if kind == "image" else "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
        r = stack.api("POST", f"/api/generations/{'images' if kind == 'image' else 'videos'}", json={"prompt": f"Responsive sample {i} E2E-RES with a rather long description to test wrapping behaviour on narrow screens", "model": model, **extra})
        ids.append(r.json()["id"])
    bad = stack.api("POST", "/api/generations/images", json={"prompt": "Responsive failure [FAIL] E2E-RES", "model": "Qwen/Qwen-Image-2.1"}).json()["id"]
    for i in ids + [bad]:
        stack.wait_job(i)
    stack.mock_reset()


def overflow(page):
    return page.evaluate("() => [document.documentElement.scrollWidth, window.innerWidth]")


@pytest.mark.parametrize("route", ROUTES)
def test_no_horizontal_page_overflow_on_a_phone(mobile, route):
    go(mobile, route)
    mobile.wait_for_load_state("networkidle")
    mobile.wait_for_timeout(500)
    sw, iw = overflow(mobile)
    assert sw <= iw + 1, f"{route} overflows horizontally: content {sw}px in a {iw}px viewport"


def test_phone_navigation_drawer(mobile):
    expect(mobile.get_by_role("button", name="Open menu")).to_be_visible()
    expect(mobile.get_by_role("link", name="Image Studio")).to_have_count(0)        # sidebar is hidden until opened
    mobile.get_by_role("button", name="Open menu").click()
    expect(mobile.get_by_role("link", name="Image Studio")).to_be_visible()
    shot(mobile, "22-mobile-menu")
    mobile.get_by_role("link", name="Video Studio").click()
    expect(mobile.get_by_role("heading", name="Video Studio")).to_be_visible()
    expect(mobile.get_by_role("link", name="Image Studio")).to_have_count(0)        # drawer closes after navigating


def test_phone_home_and_gallery(mobile):
    mobile.wait_for_load_state("networkidle")
    shot(mobile, "23-mobile-home")
    go(mobile, "/creations")
    expect(mobile.locator("button", has_text="E2E-RES").first).to_be_visible()
    mobile.wait_for_timeout(800)
    shot(mobile, "24-mobile-gallery")
    cols = mobile.evaluate("() => { const c = [...document.querySelectorAll('main button')].filter(b => b.querySelector('img,video')); return new Set(c.map(b => Math.round(b.getBoundingClientRect().left))).size }")
    assert cols == 2                                                                  # two-column grid on a phone
    # regression: a card stretched to match a taller neighbour must keep its image at the top (buttons centre content by default)
    gaps = mobile.evaluate("""() => [...document.querySelectorAll('main button')].filter(b => b.querySelector('img,video')).map(b => {
        const t = b.querySelector('img,video').closest('div').getBoundingClientRect().top - b.getBoundingClientRect().top; return Math.round(t) })""")
    assert all(g <= 2 for g in gaps), gaps


def test_phone_creation_dialog_fits_and_scrolls(mobile):
    go(mobile, "/creations")
    mobile.locator("button", has_text="E2E-RES").first.click()
    dlg = mobile.locator("[role=dialog]")
    expect(dlg).to_be_visible()
    box = dlg.bounding_box()
    assert box["width"] <= 390 and box["y"] >= 0 and box["y"] + box["height"] <= 844 + 1
    mobile.wait_for_timeout(500)
    shot(mobile, "25-mobile-dialog")
    expect(dlg.get_by_role("button", name="Close")).to_be_visible()
    mobile.keyboard.press("Escape")
    expect(dlg).to_have_count(0)


def test_phone_image_studio_flow(mobile, stack):
    go(mobile, "/image")
    prompt_box(mobile).fill("Phone generation E2E-RES-PHONE")
    shot(mobile, "26-mobile-image-studio")
    generate_button(mobile).click()
    wait_status(mobile, "Completed")
    mobile.wait_for_timeout(600)
    r = mobile.locator('img[alt^="Phone generation"]').first.bounding_box()
    assert r and 0 <= r["x"] and r["x"] + r["width"] <= 390                            # the result is on screen, not off to the side
    shot(mobile, "27-mobile-image-result")


def test_phone_video_studio_modes_scroll_inside_their_bar(mobile):
    go(mobile, "/video")
    bar = mobile.get_by_role("tablist", name="Video mode")
    assert bar.evaluate("e => e.scrollWidth > e.clientWidth")                         # tabs scroll horizontally inside the bar
    sw, iw = overflow(mobile)
    assert sw <= iw + 1
    mobile.get_by_role("tab", name="Audio driven").scroll_into_view_if_needed()
    mobile.get_by_role("tab", name="Audio driven").click()
    expect(mobile.get_by_role("tab", name="Audio driven")).to_have_attribute("aria-selected", "true")
    shot(mobile, "28-mobile-video-studio")


def test_phone_history_table_scrolls_inside_container(mobile):
    go(mobile, "/history")
    expect(mobile.locator("tr", has_text="E2E-RES").first).to_be_visible()
    wrap = mobile.locator("table").locator("xpath=..")
    assert wrap.evaluate("e => e.scrollWidth > e.clientWidth")
    shot(mobile, "29-mobile-history")


def test_phone_prompts_and_settings(mobile):
    go(mobile, "/prompts")
    expect(mobile.get_by_role("button", name="New prompt")).to_be_visible()
    shot(mobile, "30-mobile-prompts")
    go(mobile, "/settings")
    expect(mobile.get_by_role("button", name="Test connection")).to_be_visible()
    shot(mobile, "31-mobile-settings")


def test_touch_targets_are_usable(mobile):
    go(mobile, "/image")
    small = mobile.evaluate("""() => [...document.querySelectorAll('main button, main a, main select, main input:not([type=file]):not([type=range])')]
        .filter(e => e.offsetParent !== null).map(e => [e.innerText.trim().slice(0, 20) || e.getAttribute('aria-label') || e.tagName, e.getBoundingClientRect().height])
        .filter(([, h]) => h < 28)""")
    assert not small, f"controls under 28px tall: {small}"


def test_desktop_wide_layout_and_video_studio_screens(page, stack):
    page.set_viewport_size({"width": 1920, "height": 1080})
    go(page, "/video")
    page.wait_for_load_state("networkidle")
    shot(page, "32-desktop-video-studio-wide")
    go(page, "/creations")
    expect(page.locator("button", has_text="E2E-RES").first).to_be_visible()
    page.wait_for_timeout(800)
    shot(page, "33-desktop-gallery-wide")
    go(page, "/prompts")
    page.wait_for_load_state("networkidle")
    shot(page, "16-prompt-library")
