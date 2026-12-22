import re

import httpx
import pytest
from playwright.sync_api import expect

from conftest import API, MOCK_PORT, shot
from helpers import (error_texts, file_payload, generate_button, generation_posts, go, image_prompt, mock_state, mode, prompt_box,
                     slot, task_for, upload_posts, video_prompt, wait_status, watch_requests)

LIMIT = 1000


@pytest.fixture
def reconfigure(stack):
    """Restart the backend with different settings; restore the healthy setup afterwards."""
    def _do(**env):
        stack.restart_backend(env)
    yield _do
    stack.mock_reset()
    stack.restart_backend()


def msg_for(size_text: str, subject: str = "This image") -> str:
    return f"{subject} is {size_text}. Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing."


# =========================================================================================================
# 1,000 byte image limit
# =========================================================================================================
WORKFLOWS = [
    # id, page, mode tab (or None), slot label, where the rejection note appears: "slot" or "inputs"
    ("image-edit-reference", "/image", None, "Add a reference image", "inputs"),
    ("image-to-video", "/video", "Image to video", "Source image", "slot"),
    ("first-frame", "/video", "First and last frame", "First frame", "slot"),
    ("last-frame", "/video", "First and last frame", "Last frame", "slot"),
    ("keyframe", "/video", "Keyframes", "Add keyframe image", "inputs"),
    ("video-reference-image", "/video", "References", "Add a reference", "inputs"),
    ("character-image", "/video", "Character animation", "Character image", "slot"),
    ("audio-driven-image", "/video", "Audio driven", "Image", "slot"),
]


def open_workflow(page, path, mode_tab, prompt):
    go(page, path)
    if path == "/video":
        expect(page.get_by_role("heading", name="Video Studio")).to_be_visible()
        if mode_tab:
            mode(page, mode_tab)
    else:
        expect(page.get_by_role("heading", name="Image Studio")).to_be_visible()
    prompt_box(page).fill(prompt)


def note_for(page, label, where):
    if where == "slot":
        return page.locator(f"xpath=//span[normalize-space()='{label}']/parent::div").get_by_test_id("upload-error")
    return page.locator("section", has=page.get_by_text(re.compile("^Inputs$|^Reference images$"))).get_by_test_id("upload-error")


@pytest.mark.parametrize("wid,path,mode_tab,label,where", WORKFLOWS, ids=[w[0] for w in WORKFLOWS])
def test_oversized_image_is_blocked_in_every_workflow(page, stack, wid, path, mode_tab, label, where):
    before = mock_state(stack)
    reqs = watch_requests(page)
    open_workflow(page, path, mode_tab, f"Oversize {wid} E2E-LIM")
    slot(page, label).set_input_files(file_payload(LIMIT + 1, "edge.png"))

    note = note_for(page, label, where)                                        # shown beside the upload component
    expect(note).to_be_visible()
    expect(note).to_contain_text("edge.png: " + msg_for("1,001 bytes"))
    expect(generate_button(page)).to_be_disabled()                             # Generate cannot proceed
    expect(page.get_by_test_id("generate-blocked")).to_be_visible()
    expect(note.get_by_role("button", name="Remove and choose another")).to_be_visible()

    page.wait_for_timeout(400)
    assert upload_posts(reqs) == [], "the oversized image was uploaded to the studio backend"
    assert generation_posts(reqs) == []
    after = mock_state(stack)
    assert after["create_attempts"] == before["create_attempts"], "Crynux received a task creation request"
    assert after["oversize_rejected"] == before["oversize_rejected"] == 0

    note.get_by_role("button", name="Remove and choose another").click()      # removing it frees the button
    expect(note).to_have_count(0)
    expect(generate_button(page)).to_be_enabled()


@pytest.mark.parametrize("wid,path,mode_tab,label,where", WORKFLOWS, ids=[w[0] for w in WORKFLOWS])
def test_image_of_exactly_1000_bytes_is_accepted_and_generates(page, stack, wid, path, mode_tab, label, where):
    reqs = watch_requests(page)
    open_workflow(page, path, mode_tab, f"Exactly 1000 {wid} E2E-LIM")
    slot(page, label).set_input_files(file_payload(LIMIT, "edge.png"))
    if wid == "first-frame":
        slot(page, "Last frame").set_input_files(file_payload(LIMIT, "last.png"))
    if wid == "last-frame":
        slot(page, "First frame").set_input_files(file_payload(LIMIT, "first.png"))
    if wid == "audio-driven-image":
        import wave
        import io
        w = io.BytesIO()
        with wave.open(w, "wb") as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(8000); f.writeframes(b"\0\0" * 800)
        slot(page, "Audio track").set_input_files({"name": "t.wav", "mimeType": "audio/wav", "buffer": w.getvalue()})
    expect(page.get_by_test_id("upload-error")).to_have_count(0)
    expect(generate_button(page)).to_be_enabled()
    generate_button(page).click()
    wait_status(page, "Completed", timeout=60000)
    assert len(upload_posts(reqs)) >= 1
    assert mock_state(stack)["oversize_rejected"] == 0
    t = task_for(stack, f"Exactly 1000 {wid} E2E-LIM")
    assert t["task_type"] in (0, 3)


def test_the_exact_message_for_a_large_image_and_the_full_remove_and_retry_loop(page, stack):
    before = mock_state(stack)["create_attempts"]
    reqs = watch_requests(page)
    image_prompt(page, "Big image E2E-LIM-2")
    slot(page, "Add a reference image").set_input_files(file_payload(250_880, "photo.png"))
    expect(page.get_by_test_id("upload-error")).to_contain_text("photo.png: This image is 245 KB (250,880 bytes). Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing.")
    page.get_by_test_id("upload-error").scroll_into_view_if_needed()
    page.evaluate("window.scrollBy(0, -160)")
    shot(page, "34-upload-rejected")
    expect(generate_button(page)).to_be_disabled()
    expect(page.get_by_role("img", name="photo.png")).to_be_visible()          # the rejected image stays visible so it can be recognised
    page.get_by_role("button", name="Remove and choose another").click()
    expect(generate_button(page)).to_be_enabled()
    slot(page, "Add a reference image").set_input_files(file_payload(LIMIT, "ok.png"))
    expect(page.get_by_test_id("upload-error")).to_have_count(0)
    generate_button(page).click()
    wait_status(page, "Completed")
    assert upload_posts(reqs) and len(upload_posts(reqs)) == 1                 # only the valid image was ever uploaded
    assert mock_state(stack)["create_attempts"] == before + 1


def test_the_name_and_declared_type_do_not_decide(page, stack):
    reqs = watch_requests(page)
    image_prompt(page, "Disguised E2E-LIM-3")
    slot(page, "Add a reference image").set_input_files(file_payload(5000, "tiny.txt", "text/plain"))     # big image pretending to be text
    expect(page.get_by_test_id("upload-error")).to_contain_text("This image is 5 KB (5,000 bytes)")
    assert upload_posts(reqs) == []
    page.get_by_role("button", name="Remove and choose another").click()
    slot(page, "Add a reference image").set_input_files(file_payload(900, "notes.txt", "text/plain"))      # small image named like text
    expect(page.get_by_test_id("upload-error")).to_have_count(0)
    expect(generate_button(page)).to_be_enabled()
    assert len(upload_posts(reqs)) == 1


def test_the_backend_rejects_oversized_uploads_on_its_own(stack):
    """Frontend checks are not enough: calling the API directly is refused too, and Crynux is never contacted."""
    before = mock_state(stack)
    big = stack.api("POST", "/api/uploads", files={"file": ("big.png", file_payload(LIMIT + 1)["buffer"], "image/png")})
    e = big.json()["error"]
    assert big.status_code == 413 and e["code"] == "image_too_large" and e["category"] == "validation_error"
    assert e["message"] == msg_for("1,001 bytes")
    assert stack.api("POST", "/api/uploads", files={"file": ("ok.png", file_payload(LIMIT)["buffer"], "image/png")}).status_code == 201
    disguised = stack.api("POST", "/api/uploads", files={"file": ("tiny.txt", file_payload(5000)["buffer"], "text/plain")})
    assert disguised.status_code == 413
    junk = stack.api("POST", "/api/uploads", files={"file": ("x.png", b"not an image at all", "image/png")})
    assert junk.status_code == 422 and junk.json()["error"]["code"] == "unsupported_file"
    after = mock_state(stack)
    assert after["create_attempts"] == before["create_attempts"] and after["oversize_rejected"] == 0


def test_generation_requests_referencing_oversized_images_are_refused_by_the_backend(page, stack):
    """A normal (large) generated image cannot be reused as an input, even by calling the API directly."""
    r = stack.api("POST", "/api/generations/images", json={"prompt": "Large source E2E-LIM-5", "model": "Qwen/Qwen-Image-2.1"})
    gid = r.json()["id"]
    stack.wait_job(gid)
    before = mock_state(stack)["create_attempts"]
    for path, body in [
        ("/api/generations/images", {"prompt": "x", "model": "Qwen/Qwen-Image-2.1", "references": [{"generation_id": gid}]}),
        ("/api/generations/videos", {"prompt": "x", "model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "image": {"generation_id": gid}}),
        ("/api/generations/image-to-video", {"prompt": "x", "model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "image": {"generation_id": gid}}),
    ]:
        resp = stack.api("POST", path, json=body)
        e = resp.json()["error"]
        assert resp.status_code == 422 and e["code"] == "image_too_large", (path, resp.text)
        assert "maximum of 1,000 bytes" in e["message"]
    assert mock_state(stack)["create_attempts"] == before


def test_previously_generated_images_obey_the_limit_in_the_picker(page, stack):
    big_id = stack.api("POST", "/api/generations/images", json={"prompt": "Picker large E2E-LIM-6", "model": "Qwen/Qwen-Image-2.1"}).json()["id"]
    stack.wait_job(big_id)
    video_prompt(page, "From a creation E2E-LIM-6")
    mode(page, "Image to video")
    page.get_by_role("button", name="From creations").click()
    dlg = page.locator("[role=dialog]")
    expect(dlg.get_by_test_id("picker-limit-note")).to_contain_text("at most 1,000 bytes")
    expect(dlg.get_by_test_id("picker-limit-note")).to_contain_text("None of your creations is small enough")
    tile = dlg.get_by_role("button", name=re.compile("^Too large: "))
    expect(tile.first).to_be_disabled()
    shot(page, "35-picker-limit")
    page.keyboard.press("Escape")
    # a small image (as the mock produces when told to) is usable
    stack.mock_config(tiny_images=True)
    small_id = stack.api("POST", "/api/generations/images", json={"prompt": "Picker small E2E-LIM-6", "model": "Qwen/Qwen-Image-2.1"}).json()["id"]
    stack.wait_job(small_id)
    page.get_by_role("button", name="From creations").click()
    dlg.get_by_role("button", name="Use this image").first.click()
    expect(page.get_by_role("button", name="Remove Source image")).to_be_visible()
    expect(page.get_by_test_id("upload-error")).to_have_count(0)
    generate_button(page).click()
    wait_status(page, "Completed", timeout=60000)


def test_make_video_shortcut_refuses_a_large_image_and_explains(page, stack):
    gid = stack.api("POST", "/api/generations/images", json={"prompt": "Shortcut large E2E-LIM-7", "model": "Qwen/Qwen-Image-2.1"}).json()["id"]
    stack.wait_job(gid)
    go(page, "/creations")
    page.get_by_text("Shortcut large E2E-LIM-7").first.click()
    page.get_by_role("button", name="Make video").click()
    note = page.get_by_test_id("make-video-blocked")
    expect(note).to_contain_text("The image of this creation is")
    expect(note).to_contain_text("Crynux allows a maximum of 1,000 bytes")
    expect(page.get_by_role("heading", name="Image Studio")).to_have_count(0)
    assert page.url.endswith("/creations")                                    # no navigation happened


def test_the_limit_is_visible_to_users(page):
    go(page, "/settings")
    expect(page.get_by_text(re.compile("Image input limit"))).to_be_visible()
    expect(page.get_by_text("1,000 bytes").first).to_be_visible()
    go(page, "/image")
    expect(page.get_by_text(re.compile("must be 1,000 bytes or smaller. Larger images are rejected, never resized"))).to_be_visible()
    expect(page.get_by_text("Images: 1,000 bytes at most")).to_be_visible()


# =========================================================================================================
# Error reporting
# =========================================================================================================
def set_height(page, value: int):
    page.get_by_label("Height", exact=True).fill(str(value))


def history_message(page, needle: str, expected: str):
    go(page, "/history")
    row = page.locator("tr", has_text=needle)
    expect(row).to_contain_text(expected)                                      # the reason is in the table...
    row.click()
    expect(page.locator("[role=dialog]").get_by_test_id("error-message")).to_have_text(expected)   # ...and opens in full


def test_crynux_validation_error_is_shown_verbatim_and_survives_in_history(page, stack, reconfigure):
    page.watch.allow += [r"500|ERR_|50\d"]
    video_prompt(page, "Size rule video E2E-ERR-1")
    set_height(page, 464)
    stack.mock_config(size_multiple=32)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=30000)
    exact = "Video generation failed: task_config.height (464) must be divisible by 32."
    expect(error_texts(page).first).to_have_text(exact)
    expect(page.get_by_text(re.compile("Validation error · HTTP 400"))).to_be_visible()
    expect(page.get_by_text(re.compile("while submitting the task"))).to_be_visible()
    expect(page.get_by_text(re.compile("multiples of 32"))).to_be_visible()                        # an instruction, not just a complaint
    page.get_by_text("Technical details").click()
    expect(page.locator("pre").first).to_contain_text("divisible by 32")                          # the raw response is available
    shot(page, "36-validation-error")
    history_message(page, "Size rule video E2E-ERR-1", exact)
    page.reload()                                                                                   # after a refresh...
    page.locator("tr", has_text="Size rule video E2E-ERR-1").click()
    expect(page.locator("[role=dialog]").get_by_test_id("error-message")).to_have_text(exact)
    stack.restart_backend()                                                                          # ...and after a backend restart
    page.reload()
    page.locator("tr", has_text="Size rule video E2E-ERR-1").click()
    expect(page.locator("[role=dialog]").get_by_test_id("error-message")).to_have_text(exact)


def test_image_validation_error_names_the_image_field(page, stack):
    image_prompt(page, "Size rule image E2E-ERR-2")
    set_height(page, 464)
    stack.mock_config(size_multiple=32)
    generate_button(page).click()
    expect(error_texts(page).first).to_have_text("Image generation failed: task_config.image_height (464) must be divisible by 32.", timeout=30000)


def test_try_again_works_once_the_cause_is_fixed(page, stack):
    video_prompt(page, "Retry after fix E2E-ERR-3")
    set_height(page, 464)
    stack.mock_config(size_multiple=32)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=30000)
    stack.mock_config(size_multiple=0)
    page.get_by_role("button", name="Try again").click()
    wait_status(page, "Completed", timeout=60000)


def test_authentication_error(page, stack, reconfigure):
    page.watch.allow += [r"40[13]|50\d|ERR_"]
    reconfigure(CRYNUX_API_KEY="definitely-wrong-key")
    image_prompt(page, "Bad key E2E-ERR-4")
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=30000)
    expect(error_texts(page).filter(has_text="Authentication failed").first).to_have_text(
        "Authentication failed: check your Crynux API configuration. Crynux said: invalid api key (HTTP 401).")
    expect(page.get_by_text(re.compile("API error · HTTP 401 · code: auth · while submitting the task"))).to_be_visible()
    expect(page.get_by_text(re.compile("Check CRYNUX_API_KEY and CRYNUX_BASE_URL")).first).to_be_visible()
    assert "definitely-wrong-key" not in page.content()
    go(page, "/settings")
    page.get_by_role("button", name="Test connection").click()
    expect(page.get_by_text("Connection problem")).to_be_visible()
    expect(page.get_by_text(re.compile("API error · HTTP 401")).first).to_be_visible()
    expect(error_texts(page).filter(has_text="invalid api key").first).to_be_visible()
    shot(page, "37-auth-error")


def test_server_error(page, stack):
    image_prompt(page, "Server error E2E-ERR-5")
    stack.mock_config(create_status=500)
    generate_button(page).click()
    expect(error_texts(page).first).to_have_text("Crynux server error (HTTP 500 Internal Server Error): mock failure while creating the task", timeout=30000)
    expect(page.get_by_text(re.compile("API error · HTTP 500"))).to_be_visible()
    assert mock_state(stack)["create_attempts"] == 1                                               # never retried blindly


@pytest.mark.parametrize("fmt,needle", [("html", "HTML error page: 502 Error"), ("text", "mock failure while creating the task"),
                                        ("detail_list", "task_args: mock failure while creating the task"), ("empty", "no error message")])
def test_unexpected_error_formats_still_show_something_useful(page, stack, fmt, needle):
    image_prompt(page, f"Odd format {fmt} E2E-ERR-6")
    stack.mock_config(create_status=502, error_format=fmt)
    generate_button(page).click()
    expect(error_texts(page).first).to_contain_text(needle, timeout=30000)
    expect(error_texts(page).first).to_contain_text("HTTP 502")


def test_success_response_without_a_task_id(page, stack):
    image_prompt(page, "No id [NOID] E2E-ERR-7")
    generate_button(page).click()
    expect(error_texts(page).first).to_contain_text("Unexpected response from Crynux (HTTP 200): the request was accepted but no task id was returned", timeout=30000)


def test_network_failure(page, stack, reconfigure):
    page.watch.allow += [r"50\d|ERR_"]
    reconfigure(CRYNUX_BASE_URL="http://127.0.0.1:9/api/tok123456/v1")
    image_prompt(page, "Network down E2E-ERR-8")
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=60000)
    expect(error_texts(page).filter(has_text="Network error").first).to_contain_text("Network error: could not reach the Crynux service")
    expect(page.get_by_text(re.compile("Network error · code: network · while submitting the task"))).to_be_visible()
    expect(page.get_by_text(re.compile("Check your internet connection and CRYNUX_BASE_URL")).first).to_be_visible()


def test_timeout(page, stack, reconfigure):
    page.watch.allow += [r"50\d|ERR_"]
    reconfigure(REQUEST_TIMEOUT="1")
    page.reload()
    image_prompt(page, "Timeout E2E-ERR-9")
    stack.mock_config(create_delay_s=4)
    generate_button(page).click()
    expect(error_texts(page).first).to_contain_text(
        "Request timed out: the generation service did not respond in time (no answer within 1 s).", timeout=40000)
    expect(page.get_by_text(re.compile("Timeout · code: timeout"))).to_be_visible()
    expect(page.get_by_text(re.compile("may or may not have been created")).first).to_be_visible()
    assert mock_state(stack)["create_attempts"] == 1


def test_polling_fails_after_a_successful_submission(page, stack, reconfigure):
    page.watch.allow += [r"50\d|ERR_"]
    reconfigure(POLL_MAX_CONSECUTIVE_ERRORS="3", RETRY_BASE_SECONDS="0.05")
    image_prompt(page, "Poll failure E2E-ERR-10")
    stack.mock_config(status_error_code=500, queue_seconds=0.2, run_seconds=0.4)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=60000)
    text = error_texts(page).first
    expect(text).to_contain_text("lost contact with Crynux while checking the task status (3 failed checks in a row)")
    expect(text).to_contain_text("upstream gateway failure while reading task status")                 # the last real error is kept
    expect(text).to_contain_text("HTTP 500")
    expect(page.get_by_text(re.compile("while checking task status"))).to_be_visible()
    assert any("Poll failure E2E-ERR-10" in t["args"]["prompt"] for t in stack.mock_tasks())           # it was submitted
    history_message(page, "Poll failure E2E-ERR-10", text.inner_text())


def test_failing_status_checks_are_visible_while_the_job_keeps_trying(page, stack, reconfigure):
    page.watch.allow += [r"50\d|ERR_"]
    reconfigure(POLL_MAX_CONSECUTIVE_ERRORS="200")
    image_prompt(page, "Flaky status E2E-ERR-11")
    stack.mock_config(status_error_code=503, queue_seconds=0.2, run_seconds=0.4)
    generate_button(page).click()
    expect(page.get_by_text(re.compile("Having trouble checking the task status"))).to_be_visible(timeout=40000)
    expect(error_texts(page).first).to_contain_text("upstream gateway failure while reading task status")
    expect(page.get_by_text("This generation failed")).to_have_count(0)                              # still running, not failed
    shot(page, "38-status-check-warning")
    stack.mock_config(status_error_code=0)
    wait_status(page, "Completed", timeout=60000)
    expect(page.get_by_text(re.compile("Having trouble checking the task status"))).to_have_count(0)  # recovered: the warning is gone


def test_a_task_that_fails_on_crynux_keeps_its_reason_and_is_never_a_creation(page, stack):
    image_prompt(page, "Node failure [FAIL] E2E-ERR-12")
    stack.mock_config(queue_seconds=0.3, run_seconds=0.6)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=30000)
    exact = "Image generation failed: Mock GPU out of memory while sampling"
    expect(error_texts(page).first).to_have_text(exact)
    expect(page.get_by_text(re.compile("API error · code: generation_failed · while running on Crynux"))).to_be_visible()
    g = stack.api("GET", "/api/generations?q=E2E-ERR-12").json()["items"][0]
    assert g["status"] == "failed" and g["media_count"] == 0
    go(page, "/creations")
    page.get_by_role("tab", name="Successful").click()
    expect(page.get_by_text("Node failure")).to_have_count(0)
    history_message(page, "Node failure [FAIL] E2E-ERR-12", exact)


def test_download_failure_is_explained(page, stack):
    gid = stack.api("POST", "/api/generations/images", json={"prompt": "Vanishing download E2E-ERR-13", "model": "Qwen/Qwen-Image-2.1"}).json()["id"]
    stack.wait_job(gid)
    for f in (stack.data_dir / "media" / gid).glob("*"):
        f.unlink()
    page.watch.allow.append(r"404")
    go(page, "/creations")
    page.get_by_text("Vanishing download E2E-ERR-13").first.click()
    dlg = page.locator("[role=dialog]")
    dlg.get_by_role("button", name="Download").click()
    expect(dlg.get_by_test_id("error-message").filter(has_text="Download failed")).to_have_text("Download failed: The file is missing from disk.")
    stack.api("DELETE", f"/api/generations/{gid}")


def test_submission_error_stays_on_screen_with_a_retry(page, stack):
    image_prompt(page, "Bad width E2E-ERR-14")
    reqs = watch_requests(page)
    page.get_by_label("Width", exact=True).fill("5000")
    generate_button(page).click()
    err = error_texts(page).first
    expect(err).to_have_text("Width 5,000 is outside the allowed range of 64 to 3,840 pixels for images.")     # the number the user typed
    expect(page.get_by_text("Image generation could not be submitted")).to_be_visible()
    expect(page.get_by_text(re.compile("Validation error"))).to_be_visible()
    assert generation_posts(reqs) == []                                                              # caught locally: nothing was sent
    page.wait_for_timeout(9000)                                                                      # persistent: unlike a toast it does not fade
    expect(err).to_be_visible()
    page.get_by_label("Width", exact=True).fill("1024")
    page.get_by_role("button", name="Try again").click()                                             # retry with the corrected value
    wait_status(page, "Completed")
    expect(page.get_by_text("Image generation could not be submitted")).to_have_count(0)


def test_backend_validation_errors_name_the_field_and_the_value(page, stack):
    """The studio backend's own validation (not just the browser's) is shown in full."""
    r = stack.api("POST", "/api/generations/images", json={"prompt": "x", "model": "m", "width": 5000})
    e = r.json()["error"]
    assert r.status_code == 422 and e["category"] == "validation_error" and e["field"] == "width"
    assert e["message"] == "Invalid request: width: Input should be less than or equal to 3840 (got 5000)"


def test_copy_error_details(page, stack):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    image_prompt(page, "Copy me [FAIL] E2E-ERR-15")
    stack.mock_config(queue_seconds=0.3, run_seconds=0.6)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=30000)
    page.get_by_role("button", name="Copy error details").click()
    expect(page.get_by_role("button", name="Copied")).to_be_visible()
    text = page.evaluate("navigator.clipboard.readText()")
    assert "Image generation failed: Mock GPU out of memory while sampling" in text and "stage: generation" in text and "job: " in text


def test_model_catalog_problem_shows_the_reason(page, stack, reconfigure):
    page.watch.allow += [r"40[13]|50\d|ERR_"]
    reconfigure(CRYNUX_API_KEY="wrong")
    go(page, "/image")
    expect(page.get_by_text("Documented list")).to_be_visible()
    warn = page.get_by_text(re.compile("Could not read the live model catalog")).first
    expect(warn).to_be_visible()
    expect(error_texts(page).filter(has_text="Authentication failed").first).to_contain_text("invalid api key")
    expect(page.get_by_text(re.compile("API error · HTTP 401")).first).to_be_visible()
