import re

import pytest
from playwright.sync_api import expect

from conftest import MOCK_BASE, MOCK_KEY, MOCK_PORT, shot
from helpers import generate_button, go, model_select, nav, prompt_box


@pytest.fixture
def reconfigure(stack):
    """Restart the backend with different environment; restore the healthy setup afterwards."""
    def _do(**env):
        stack.restart_backend(env)
    yield _do
    stack.mock_reset()
    stack.restart_backend()


def test_connection_test_and_model_catalogs(page, stack):
    go(page, "/settings")
    expect(page.get_by_text("API key is set")).to_be_visible()
    expect(page.get_by_text("tokm***")).to_be_visible()                 # project token is masked
    page.get_by_role("button", name="Test connection").click()
    expect(page.get_by_text("Connected", exact=True)).to_be_visible()
    expect(page.get_by_text("The API key authenticated successfully.")).to_be_visible()
    expect(page.get_by_text("OK: image model catalog")).to_be_visible()
    expect(page.get_by_text("OK: video model catalog")).to_be_visible()
    expect(page.get_by_text("Live from Crynux")).to_have_count(2)
    expect(page.locator("li", has_text="Lightricks/LTX-Video-0.9.8")).to_be_visible()
    expect(page.get_by_text("24 / 48 GB").first).to_be_visible()        # two tiers of Qwen
    expect(page.get_by_text("Credits and usage")).to_be_visible()
    expect(page.get_by_text("does not document a credits or usage API")).to_be_visible()
    shot(page, "17-settings")


def test_defaults_are_saved_and_applied(page, stack):
    go(page, "/settings")
    page.locator("select").nth(0).select_option("Tongyi-MAI/Z-Image-Turbo")
    page.locator("select").nth(1).select_option("Wan-AI/Wan2.1-VACE-14B-Diffusers")
    page.get_by_label("Queue timeout (seconds)").fill("900")
    page.get_by_role("button", name="Save settings").click()
    expect(page.get_by_text("Settings saved")).to_be_visible()
    page.reload()
    expect(page.locator("select").nth(0)).to_have_value("Tongyi-MAI/Z-Image-Turbo")
    go(page, "/image")
    expect(model_select(page)).to_have_value("Tongyi-MAI/Z-Image-Turbo")
    prompt_box(page).fill("Queue timeout check E2E-SET-1")
    generate_button(page).click()
    page.get_by_text("Completed", exact=True).first.wait_for(timeout=45000)
    t = [t for t in stack.mock_tasks() if "E2E-SET-1" in t["args"]["prompt"]][0]
    assert t["queue_timeout"] == 900
    stack.api("PUT", "/api/settings", json={"image_model": None, "video_model": None, "queue_timeout": 3600})


def test_missing_configuration_is_explained(page, stack, reconfigure):
    page.watch.allow += [r"503|500|ERR_"]          # 500 (Vite proxy) or ERR_CONNECTION_REFUSED (production build) while the backend restarts under the open page
    reconfigure(CRYNUX_API_KEY="", CRYNUX_BASE_URL="")
    go(page, "/")
    expect(page.get_by_text("Crynux is not connected yet")).to_be_visible()
    expect(page.get_by_text("CRYNUX_API_KEY is not set.")).to_be_visible()
    expect(page.get_by_text("API key missing")).to_be_visible()
    shot(page, "18-not-configured")
    go(page, "/settings")
    page.get_by_role("button", name="Test connection").click()
    expect(page.get_by_text("Set CRYNUX_API_KEY and CRYNUX_BASE_URL in .env")).to_be_visible()
    go(page, "/image")
    expect(page.get_by_text("Documented list")).to_be_visible()            # catalog falls back, labelled as such
    expect(page.get_by_text(re.compile("Showing the models named in the Crynux docs instead"))).to_be_visible()
    prompt_box(page).fill("no config E2E-SET-2")
    generate_button(page).click()
    expect(page.get_by_text("Image generation could not be submitted")).to_be_visible()
    expect(page.get_by_test_id("error-message").filter(has_text="Crynux is not configured. Set CRYNUX_API_KEY").last).to_be_visible()
    assert not [t for t in stack.mock_tasks() if "E2E-SET-2" in t["args"]["prompt"]]


def test_invalid_api_key_is_explained(page, stack, reconfigure):
    page.watch.allow += [r"40[13]|50\d|ERR_"]
    reconfigure(CRYNUX_API_KEY="definitely-wrong")
    go(page, "/settings")
    page.get_by_role("button", name="Test connection").click()
    expect(page.get_by_text("Connection problem")).to_be_visible()
    expect(page.get_by_text(re.compile("Authentication failed: check your Crynux API configuration")).first).to_be_visible()
    expect(page.get_by_text(re.compile("invalid api key")).first).to_be_visible()                  # the service's own words
    shot(page, "19-invalid-key")
    go(page, "/image")
    prompt_box(page).fill("bad key E2E-SET-3")
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=20000)
    expect(page.get_by_text(re.compile("Authentication failed")).first).to_be_visible()
    assert "definitely-wrong" not in page.content()


def test_unreachable_endpoint_and_malformed_base_url(page, stack, reconfigure):
    page.watch.allow += [r"502|50\d|ERR_"]
    reconfigure(CRYNUX_BASE_URL="http://127.0.0.1:9/api/tok123456/v1")      # nothing listens on port 9
    go(page, "/settings")
    page.get_by_role("button", name="Test connection").click()
    expect(page.get_by_text(re.compile("could not reach the Crynux service")).first).to_be_visible(timeout=30000)
    reconfigure(CRYNUX_BASE_URL="http://127.0.0.1:%d" % MOCK_PORT)          # host only, no project path
    go(page, "/settings")
    expect(page.get_by_text(re.compile("does not look like a project Base URL"))).to_be_visible()


def test_empty_or_unusable_catalog_falls_back_with_explanation(page, stack):
    stack.mock_config(empty_catalog=True)
    go(page, "/settings")
    page.get_by_role("button", name="Refresh").click()
    expect(page.get_by_text("Documented fallback")).to_have_count(2, timeout=10000)
    expect(page.get_by_text(re.compile("returned no loaded models")).first).to_be_visible()
    stack.mock_config(empty_catalog=False, invalid_json_n=2)
    page.get_by_role("button", name="Refresh").click()
    expect(page.get_by_text(re.compile("not valid JSON|did not return|Crynux returned")).first).to_be_visible(timeout=10000)
    stack.mock_reset()
    page.get_by_role("button", name="Refresh").click()
    expect(page.get_by_text("Live from Crynux")).to_have_count(2, timeout=10000)


def test_credentials_never_reach_the_browser(page, stack):
    seen = []

    def on_response(r):
        if r.url.endswith("/file"):
            return
        try:
            seen.append((r.url, r.text()))
        except Exception:
            pass
    page.on("response", on_response)
    go(page, "/image")
    prompt_box(page).fill("Secrecy sweep E2E-SET-4")
    generate_button(page).click()
    page.get_by_text("Completed", exact=True).first.wait_for(timeout=45000)
    page.get_by_role("button", name="Details").click()
    for path in ("/video", "/creations", "/history", "/prompts", "/settings", "/"):
        go(page, path)
        page.wait_for_load_state("networkidle")
    page.get_by_role("button", name="Test connection").click() if page.get_by_role("button", name="Test connection").count() else None
    assert len(seen) > 20
    for url, body in seen:
        assert MOCK_KEY not in body, f"API key leaked in {url}"
        assert "tokmock1234" not in body, f"unmasked endpoint token leaked in {url}"
    dump = page.evaluate("JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage), document.cookie])")
    assert MOCK_KEY not in dump and MOCK_KEY not in page.content()
    assert MOCK_KEY not in stack.backend.text()
    for p in stack.data_dir.rglob("*.db"):
        assert MOCK_KEY.encode() not in p.read_bytes()
    # the key is not even a field the API can return
    assert "api_key" not in stack.api("GET", "/api/config/status").text.replace("has_api_key", "")
