import re

import httpx
from playwright.sync_api import expect

from conftest import API, WEB, shot
from helpers import go, nav


def test_services_respond(stack):
    assert httpx.get(f"{API}/api/health").json() == {"status": "ok"}
    assert httpx.get(WEB).status_code == 200
    # the Vite proxy reaches the backend
    assert httpx.get(f"{WEB}/api/health").json() == {"status": "ok"}


def test_home_loads_with_clean_console(page):
    expect(page).to_have_title("Crynux Creator Studio")
    expect(page.get_by_role("heading", name="What are you making today?")).to_be_visible()
    expect(page.get_by_text("API key configured")).to_be_visible()
    expect(page.get_by_role("link", name=re.compile("Image generation"))).to_be_visible()
    expect(page.get_by_role("link", name=re.compile("Video generation"))).to_be_visible()
    page.wait_for_load_state("networkidle")
    shot(page, "01-create-home")


def test_navigation_reaches_every_page(page):
    pages = [("Image Studio", "Image Studio"), ("Video Studio", "Video Studio"), ("My Creations", "My Creations"),
             ("Generation History", "Generation History"), ("Prompt Library", "Prompt Library"), ("Settings", "Settings"), ("Create", "What are you making today?")]
    for link, heading in pages:
        nav(page, link)
        expect(page.get_by_role("heading", name=heading).first).to_be_visible()


def test_deep_links_and_unknown_route(page):
    go(page, "/history")
    expect(page.get_by_role("heading", name="Generation History")).to_be_visible()
    go(page, "/nope")
    expect(page.get_by_text("That page does not exist")).to_be_visible()


def test_backend_log_is_clean(stack, page):
    page.wait_for_load_state("networkidle")
    log = stack.backend.text()
    assert "Traceback" not in log and " ERROR " not in log, log[-2000:]
