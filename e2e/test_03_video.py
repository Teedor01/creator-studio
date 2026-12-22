import re
import subprocess
import wave
import struct
import math

import pytest
from playwright.sync_api import expect

from conftest import shot
from helpers import (error_texts, generate_button, go, mode, model_select, prompt_box, seed_png, slot, task_for, toast_text,
                     video_prompt, video_ready, wait_status)


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    out = {"png_a": seed_png(d / "a.png", (320, 180)), "png_b": seed_png(d / "b.png", (320, 180)), "png_c": seed_png(d / "c.png", (180, 320))}
    mp4 = d / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=16:duration=2", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(mp4)], check=True)
    out["mp4"] = str(mp4)
    wav = d / "tone.wav"
    with wave.open(str(wav), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(16000)))
    out["wav"] = str(wav)
    return out


def finish(page, text="Completed"):
    wait_status(page, text, timeout=60000)


def test_text_to_video_full_flow(page, stack, tmp_path):
    video_prompt(page, "A fox runs through snow E2E-VID-1")
    page.get_by_role("button", name="slow push in").click()
    expect(prompt_box(page)).to_have_value(re.compile(r"snow E2E-VID-1, slow push in"))
    page.get_by_role("button", name=re.compile("Vertical video")).click()
    page.get_by_label("Duration (seconds)").fill("2")
    page.get_by_label("Frames per second").fill("24")
    expect(page.get_by_text(re.compile(r"49 frames at 24 fps"))).to_be_visible()
    stack.mock_config(queue_seconds=1.5, run_seconds=3)
    generate_button(page).click()
    expect(page.get_by_role("progressbar")).to_be_visible()
    shot(page, "06-video-generating")
    finish(page)
    facts = video_ready(page)
    assert facts["ready"] >= 2 and facts["w"] > 0 and facts["d"] > 1 and facts["played"], facts
    shot(page, "07-video-result")
    t = task_for(stack, "E2E-VID-1")
    cfg = t["args"]["task_config"]
    assert t["task_type"] == 3 and t["mode"] == "t2v"
    assert (cfg["width"], cfg["height"], cfg["num_frames"], cfg["fps"]) == (480, 832, 49, 24)
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download").click()
    data = open(dl.value.path(), "rb").read()
    assert data[4:8] == b"ftyp" and dl.value.suggested_filename.endswith(".mp4")


def test_image_to_video_with_upload_and_before_after(page, stack, files):
    video_prompt(page, "Animate this E2E-VID-2")
    mode(page, "Image to video")
    slot(page, "Source image").set_input_files(files["png_c"])           # portrait source, 180x320
    expect(page.get_by_role("button", name="Remove Source image")).to_be_visible()
    # "Match the video shape to the image" turns the default 832x480 into a portrait size
    expect(page.get_by_label("Width", exact=True)).to_have_value("464")      # 832 * 180/320, snapped to 16
    expect(page.get_by_label("Height", exact=True)).to_have_value("832")
    generate_button(page).click()
    finish(page)
    expect(page.get_by_text("Before", exact=True)).to_be_visible()
    expect(page.get_by_text("After", exact=True)).to_be_visible()
    assert video_ready(page)["played"]
    shot(page, "08-image-to-video-before-after")
    t = task_for(stack, "E2E-VID-2")
    assert t["mode"] == "i2v" and t["args"]["image"].startswith("<image/")


def test_image_to_video_from_an_existing_creation(page, stack):
    stack.mock_config(tiny_images=True)                                  # generated images must be within the input limit to be reused
    r = stack.api("POST", "/api/generations/images", json={"prompt": "Source still E2E-VID-3", "model": "Qwen/Qwen-Image-2.1"})
    assert stack.wait_job(r.json()["id"])["status"] == "completed"
    video_prompt(page, "Bring it to life E2E-VID-3b")
    mode(page, "Image to video")
    page.get_by_role("button", name="From creations").click()
    page.locator('[role=dialog] img').first.click()
    expect(page.get_by_role("button", name="Remove Source image")).to_be_visible()
    generate_button(page).click()
    finish(page)
    t = task_for(stack, "E2E-VID-3b")
    assert t["mode"] == "i2v"


def test_first_and_last_frame(page, stack, files):
    video_prompt(page, "Morph E2E-VID-4")
    mode(page, "First and last frame")
    expect(page.get_by_text(re.compile("Switched to Wan-AI/Wan2.1-FLF2V"))).to_be_visible()
    slot(page, "First frame").set_input_files(files["png_a"])
    generate_button(page).click()
    expect(page.get_by_text("Add both the first and last frame.")).to_be_visible()      # validation before submit
    slot(page, "Last frame").set_input_files(files["png_b"])
    generate_button(page).click()
    finish(page)
    t = task_for(stack, "E2E-VID-4")
    assert t["mode"] == "flf2v" and t["args"]["image"].startswith("<image/") and t["args"]["last_image"].startswith("<image/")


def test_keyframes(page, stack, files):
    video_prompt(page, "Keyframed E2E-VID-5")
    mode(page, "Keyframes")
    expect(model_select(page)).to_have_value(re.compile("LTX"))
    slot(page, "Add keyframe image").set_input_files(files["png_a"])
    slot(page, "Add keyframe image").set_input_files(files["png_b"])
    expect(page.get_by_label("Frame (-1 = last)")).to_have_count(2)
    page.get_by_label("Strength 0-1").first.fill("0.8")
    shot(page, "09-keyframes-inputs")
    generate_button(page).click()
    finish(page)
    kfs = task_for(stack, "E2E-VID-5")["args"]["keyframes"]
    assert [k["frame_index"] for k in kfs] == [0, -1] and kfs[0]["strength"] == 0.8


def test_character_and_style_references(page, stack, files):
    video_prompt(page, "Same character walking E2E-VID-6")
    mode(page, "References")
    expect(model_select(page)).to_have_value(re.compile("VACE"))
    slot(page, "Add a reference").set_input_files(files["png_a"])
    slot(page, "Add a reference").set_input_files(files["mp4"])
    generate_button(page).click()
    finish(page)
    t = task_for(stack, "E2E-VID-6")
    assert t["mode"] == "r2v" and [r["type"] for r in t["args"]["references"]] == ["image", "video"]


def test_video_editing_and_regeneration(page, stack, files):
    video_prompt(page, "Make it watercolor E2E-VID-7")
    mode(page, "Edit video")
    slot(page, "Video to edit").set_input_files(files["mp4"])
    slot(page, "Mask video (optional)").set_input_files(files["mp4"])
    page.get_by_label("Strength (0-1)").fill("0.6")
    generate_button(page).click()
    finish(page)
    t = task_for(stack, "E2E-VID-7")
    assert t["mode"] == "v2v" and t["args"]["strength"] == 0.6 and t["args"]["mask_video"].startswith("<video/")
    before = len(stack.mock_tasks())
    page.get_by_role("button", name="Regenerate").click()
    for _ in range(60):                                                # the old result stays on screen until the new job loads
        if len(stack.mock_tasks()) > before:
            break
        page.wait_for_timeout(250)
    page.wait_for_timeout(1500)                                        # long enough for a duplicate to show up if there were one
    assert len(stack.mock_tasks()) == before + 1                      # one new task, not a duplicate
    finish(page)


def test_character_animation_and_replacement(page, stack, files):
    video_prompt(page, "Dancer E2E-VID-8")
    mode(page, "Character animation")
    expect(model_select(page)).to_have_value(re.compile("Animate"))
    generate_button(page).click()
    expect(page.get_by_text("Add a character image or a pose or face video.")).to_be_visible()
    slot(page, "Character image").set_input_files(files["png_a"])
    slot(page, "Pose video").set_input_files(files["mp4"])
    generate_button(page).click()
    finish(page)
    a = task_for(stack, "E2E-VID-8")["args"]
    assert a["animate"]["mode"] == "animate" and a["animate"]["pose_video"].startswith("<video/")
    # replacement needs a background and a mask; the UI says so before sending anything
    video_prompt(page, "Swap E2E-VID-8b")
    mode(page, "Character animation")
    page.locator("select").filter(has=page.get_by_text("Replace a character in a scene")).select_option("replace")
    slot(page, "Character image").set_input_files(files["png_a"])
    generate_button(page).click()
    expect(page.get_by_text("Replacement needs a background video and a mask video.")).to_be_visible()
    slot(page, "Background video").set_input_files(files["mp4"])
    slot(page, "Mask video").set_input_files(files["mp4"])
    generate_button(page).click()
    finish(page)
    assert task_for(stack, "E2E-VID-8b")["args"]["animate"]["mode"] == "replace"


def test_audio_driven_video(page, stack, files):
    video_prompt(page, "Talking head E2E-VID-9")
    mode(page, "Audio driven")
    expect(model_select(page)).to_have_value(re.compile("S2V"))
    slot(page, "Image").set_input_files(files["png_a"])
    slot(page, "Audio track").set_input_files(files["wav"])
    expect(page.locator("audio")).to_be_visible()
    generate_button(page).click()
    finish(page)
    t = task_for(stack, "E2E-VID-9")
    assert t["mode"] == "a2v" and t["args"]["audio"].startswith("<audio/")


def test_wrong_file_type_in_a_slot_is_explained(page, files):
    video_prompt(page, "x")
    mode(page, "Edit video")
    slot(page, "Video to edit").set_input_files(files["png_a"])
    expect(page.get_by_text(re.compile("That is an image file. This slot needs a video"))).to_be_visible()


def test_unsupported_modes_are_flagged_and_experimental_mode_is_honest(page, stack, files):
    video_prompt(page, "Keyframes on the wrong model E2E-VID-10")
    # force a model that does not list keyframes
    model_select(page).select_option("Wan-AI/Wan2.2-TI2V-5B-Diffusers")
    kf_tab = page.get_by_role("tab", name="Keyframes")
    expect(kf_tab).to_have_attribute("title", re.compile("does not list this mode"))
    mode(page, "Keyframes")                                      # auto-switches to a model that supports it
    expect(model_select(page)).to_have_value(re.compile("LTX"))
    model_select(page).select_option("Wan-AI/Wan2.2-TI2V-5B-Diffusers")
    expect(page.get_by_text(re.compile(r'does not list the "Keyframes" mode'))).to_be_visible()
    page.wait_for_timeout(400)                                   # CSS transitions settle
    states = page.get_by_role("tab").evaluate_all("els => els.map(e => [e.innerText.trim(), e.getAttribute('aria-selected'), getComputedStyle(e).borderColor])")
    assert [t[0] for t in states if t[1] == "true"] == ["Keyframes"], states
    assert [t[2] for t in states if t[0] == "Text to video"] == ["rgb(42, 50, 62)"], states     # only the active mode is accented
    shot(page, "10-unsupported-mode-warning")
    # with the experimental switch on, the studio lets you try, and Crynux's rejection is shown as-is
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("switch", name="Experimental modes").click()
    page.get_by_role("button", name="Save settings").click()
    expect(page.get_by_text("Settings saved")).to_be_visible()
    video_prompt(page, "Keyframes on the wrong model E2E-VID-10")
    mode(page, "Keyframes")
    model_select(page).select_option("Wan-AI/Wan2.2-TI2V-5B-Diffusers")
    expect(page.get_by_text(re.compile(r'does not list the'))).to_have_count(0)
    slot(page, "Add keyframe image").set_input_files(files["png_a"])
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=20000)
    expect(error_texts(page).filter(has_text="does not support keyframes").first).to_be_visible()
    shot(page, "11-experimental-mode-rejected")
    stack.api("PUT", "/api/settings", json={"experimental_modes": False})


def test_parameter_validation(page, stack):
    page.watch.allow.append(r"422")
    video_prompt(page, "")
    generate_button(page).click()
    expect(page.get_by_text("Write a prompt or add a reference file.")).to_be_visible()
    prompt_box(page).fill("validation E2E-VID-11")
    mode(page, "Image to video")
    generate_button(page).click()
    expect(page.get_by_text("Add a source image.")).to_be_visible()
    mode(page, "Text to video")
    page.get_by_text("Advanced settings").click()
    page.get_by_label("Pipeline arguments (JSON)").fill("{not json")
    generate_button(page).click()
    expect(page.get_by_text("Pipeline arguments is not valid JSON.")).to_be_visible()
    page.get_by_label("Pipeline arguments (JSON)").fill('{"width": 1}')
    generate_button(page).click()
    expect(page.get_by_text(re.compile("reserved keys"))).to_be_visible()
    page.get_by_label("Pipeline arguments (JSON)").fill("")
    page.get_by_label("Exact frame count").fill("5000")
    generate_button(page).click()
    expect(error_texts(page).filter(has_text=re.compile("num_frames", re.I)).first).to_contain_text("Invalid request: num_frames: Input should be less than or equal to 1025 (got 5000)")
    assert not [t for t in stack.mock_tasks() if "E2E-VID-11" in t["args"].get("prompt", "")]


def test_failed_video_job(page, stack):
    video_prompt(page, "Breaks [FAIL] E2E-VID-12")
    stack.mock_config(queue_seconds=0.5, run_seconds=1)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=20000)
    expect(page.get_by_text("Mock GPU out of memory while sampling")).to_be_visible()


def test_make_video_shortcut_from_image_dialog(page, stack):
    stack.mock_config(tiny_images=True)
    r = stack.api("POST", "/api/generations/images", json={"prompt": "Shortcut still E2E-VID-13", "model": "Qwen/Qwen-Image-2.1"})
    stack.wait_job(r.json()["id"])
    go(page, "/creations")
    page.get_by_text("Shortcut still E2E-VID-13").first.click()
    page.get_by_role("button", name="Make video").click()
    expect(page.get_by_role("heading", name="Video Studio")).to_be_visible()
    expect(page.get_by_role("tab", name="Image to video")).to_have_attribute("aria-selected", "true")
    expect(page.get_by_role("button", name="Remove Source image")).to_be_visible()
