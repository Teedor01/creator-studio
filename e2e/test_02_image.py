import re

import pytest
from playwright.sync_api import expect

from conftest import shot
from helpers import (generate_button, go, image_prompt, make_image, model_select, prompt_box, seed_png, task_for,
                     toast_text, wait_status)


def test_full_generation_flow(page, stack, tmp_path):
    go(page, "/image")
    expect(page.get_by_text("Your images appear here")).to_be_visible()
    prompt_box(page).fill("A lighthouse at dusk E2E-IMG-1")
    page.get_by_label("Negative prompt (optional)").fill("blurry, text")
    expect(model_select(page)).to_have_value("Qwen/Qwen-Image-2.1")
    expect(page.get_by_text("Live catalog")).to_be_visible()
    page.get_by_role("button", name=re.compile("X landscape")).click()
    page.locator('input[type=range]').fill("2")
    page.get_by_text("Advanced settings").click()
    page.get_by_label("Steps").fill("6")
    page.get_by_label("Guidance scale").fill("3")
    page.get_by_placeholder("Random").fill("123")
    stack.mock_config(queue_seconds=1.5, run_seconds=3)
    generate_button(page).click()

    # loading state and progress while the job runs
    expect(page.get_by_role("progressbar")).to_be_visible()
    expect(page.get_by_text("Sent", exact=True)).to_be_visible()
    shot(page, "02-image-generating")
    wait_status(page, "Completed")
    imgs = page.locator('img[alt^="A lighthouse"]')
    expect(imgs).to_have_count(2)
    for i in range(2):
        assert imgs.nth(i).evaluate("e => e.complete && e.naturalWidth > 0")
    shot(page, "03-image-result")

    # what the studio actually sent matches the form
    t = task_for(stack, "E2E-IMG-1")
    a = t["args"]
    assert t["body_keys"] == ["queue_timeout", "min_vram", "task_args", "task_type", "task_version"] or set(t["body_keys"]) == {"queue_timeout", "min_vram", "task_args", "task_type", "task_version"}
    assert a["negative_prompt"] == "blurry, text" and a["dtype"] == "bfloat16"
    assert a["task_config"] == {"image_width": 1536, "image_height": 864, "steps": 6, "seed": 123, "num_images_per_prompt": 2, "guidance_scale": 3}
    assert t["min_vram"] == 24 and t["task_type"] == 0

    # download both images
    with page.expect_download() as d1:
        page.get_by_role("button", name="Download 1").click()
    path = d1.value.path()
    assert open(path, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    assert d1.value.suggested_filename.endswith(".png")
    with page.expect_download() as d2:
        page.get_by_role("button", name="Download 2").click()
    assert d2.value.path() != path


def test_model_choice_and_gpu_tier(page, stack):
    image_prompt(page, "Tier test E2E-IMG-2")
    # Qwen has two catalog rows (24 GB quantized, 48 GB full), so a tier picker appears
    tier = page.locator('select:has(option:text-is("48 GB"))')
    expect(tier).to_be_visible()
    tier.select_option("48")
    generate_button(page).click()
    wait_status(page, "Completed")
    t = task_for(stack, "E2E-IMG-2")
    assert t["min_vram"] == 48 and "quantization_config" not in t["args"]

    # Turbo checkpoints do not take a negative prompt, so the field is hidden
    go(page, "/image")
    expect(page.get_by_label("Negative prompt (optional)")).to_be_visible()
    model_select(page).select_option("Tongyi-MAI/Z-Image-Turbo")
    expect(page.get_by_label("Negative prompt (optional)")).to_have_count(0)


def test_custom_model_id_is_validated_by_crynux(page, stack):
    image_prompt(page, "Custom model E2E-IMG-3")
    model_select(page).select_option("__custom__")
    page.get_by_placeholder("org/model-name").fill("acme/not-loaded")
    generate_button(page).click()
    expect(page.get_by_text("Failed", exact=True).first).to_be_visible(timeout=20000)
    expect(page.get_by_text("not ready on this project").first).to_be_visible()


def test_reference_image_within_the_limit_is_sent_untouched(page, stack, tmp_path):
    image_prompt(page, "Edit this E2E-IMG-4")
    small = seed_png(tmp_path / "small.png", size=(200, 120))                 # 392 bytes, under Crynux's 1,000 byte limit
    page.locator('input[type=file]').first.set_input_files(small)
    expect(page.get_by_role("button", name="Remove")).to_be_visible()
    generate_button(page).click()
    wait_status(page, "Completed")
    t = task_for(stack, "E2E-IMG-4")
    assert len(t["args"]["images"]) == 1 and t["mode"] == "edit"


def test_invalid_reference_file_is_rejected_with_message(page, tmp_path):
    page.watch.allow.append(r"422")                       # the backend rightly rejects the file
    go(page, "/image")
    bad = tmp_path / "fake.png"
    bad.write_text("this is not an image")
    page.locator('input[type=file]').first.set_input_files(str(bad))
    expect(page.get_by_text(re.compile("not a valid image|Unsupported file type"))).to_be_visible()
    shot(page, "04-invalid-upload-toast")


def test_empty_prompt_and_oversized_dimensions(page, stack):
    go(page, "/image")
    generate_button(page).click()
    expect(page.get_by_text("Write a prompt first.")).to_be_visible()
    assert not [t for t in stack.mock_tasks() if t["args"].get("prompt") == ""]
    prompt_box(page).fill("too big E2E-IMG-5")
    page.get_by_label("Width", exact=True).fill("5000")
    generate_button(page).click()
    expect(page.get_by_text("Width 5,000 is outside the allowed range of 64 to 3,840 pixels for images.")).to_be_visible()
    page.get_by_label("Width", exact=True).fill("1024")


def test_failed_job_is_reported_and_not_a_creation(page, stack):
    image_prompt(page, "Will fail [FAIL] E2E-IMG-6")
    stack.mock_config(queue_seconds=0.5, run_seconds=1)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=20000)
    expect(page.get_by_text("Mock GPU out of memory while sampling")).to_be_visible()
    expect(page.get_by_role("button", name="Try again")).to_be_visible()
    shot(page, "05-image-failed")
    go(page, "/creations")
    page.get_by_role("tab", name="Successful").click()
    expect(page.get_by_text("Will fail")).to_have_count(0)
    page.get_by_role("tab", name="Failed").click()
    expect(page.get_by_text("Will fail")).to_be_visible()


def test_insufficient_credits_message(page, stack):
    image_prompt(page, "No credits E2E-IMG-7")
    stack.mock_config(credits_exhausted=True)
    generate_button(page).click()
    expect(page.get_by_text(re.compile("does not have enough credits"))).to_be_visible(timeout=20000)


def test_regenerate_makes_a_new_creation(page, stack):
    g = make_image(page, "Regenerate me E2E-IMG-8", stack)
    page.get_by_role("button", name="Regenerate").click()
    wait_status(page, "Completed")
    items = stack.api("GET", "/api/generations?q=E2E-IMG-8").json()
    assert items["total"] == 2
    seeds = {i["seed"] for i in items["items"]}
    assert len(seeds) == 2                                           # regenerate picks a fresh seed


def test_prompt_can_be_saved_and_reused(page, stack):
    image_prompt(page, "Saved prompt body E2E-IMG-9")
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_placeholder("Short name for this prompt").fill("E2E saved prompt")
    page.get_by_role("button", name="Save prompt").click()
    expect(page.get_by_text("Prompt saved")).to_be_visible()
    go(page, "/image")
    page.get_by_role("button", name="Library").click()
    page.get_by_placeholder("Search prompts").fill("E2E saved")
    page.get_by_role("button", name=re.compile("E2E saved prompt")).click()
    expect(prompt_box(page)).to_have_value("Saved prompt body E2E-IMG-9")
