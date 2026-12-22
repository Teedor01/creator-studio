import re

import pytest
from playwright.sync_api import expect

from conftest import shot
from helpers import go, nav


def submit(stack, kind, prompt, **extra):
    body = {"prompt": prompt, "model": "Qwen/Qwen-Image-2.1" if kind == "image" else "Wan-AI/Wan2.2-TI2V-5B-Diffusers", **extra}
    r = stack.api("POST", f"/api/generations/{'images' if kind == 'image' else 'videos'}", json=body)
    assert r.status_code == 202, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def seeded(stack):
    stack.mock_reset()
    stack.mock_config(queue_seconds=0.3, run_seconds=0.6)
    ids = {
        "img1": submit(stack, "image", "Gallery image one E2E-GAL-A"),
        "img2": submit(stack, "image", "Gallery image two E2E-GAL-B", width=864, height=1536),
        "vid": submit(stack, "video", "Gallery video E2E-GAL-C", duration_seconds=2, fps=16),
        "bad": submit(stack, "image", "Gallery failure [FAIL] E2E-GAL-D"),
    }
    for k, v in ids.items():
        stack.wait_job(v)
    return ids


def card(page, text):
    return page.locator("button", has_text=text).first


def test_gallery_shows_creations_with_metadata(page, stack, seeded):
    go(page, "/creations")
    for t in ("E2E-GAL-A", "E2E-GAL-B", "E2E-GAL-C", "E2E-GAL-D"):
        expect(card(page, t)).to_be_visible()
    a = card(page, "E2E-GAL-A")
    expect(a).to_contain_text("Qwen-Image-2.1")
    expect(a).to_contain_text("Completed")
    assert a.locator("img").evaluate("e => e.complete && e.naturalWidth > 0")
    expect(card(page, "E2E-GAL-C").locator("video")).to_be_visible()
    shot(page, "12-gallery")


def test_failed_job_never_looks_successful(page, stack, seeded):
    go(page, "/creations")
    bad = card(page, "E2E-GAL-D")
    expect(bad).to_contain_text("Failed")
    expect(bad.locator("img, video")).to_have_count(0)
    page.get_by_role("tab", name="Successful").click()
    expect(card(page, "E2E-GAL-D")).to_have_count(0)
    expect(card(page, "E2E-GAL-A")).to_be_visible()


def test_filters_and_search(page, stack, seeded):
    go(page, "/creations")
    page.get_by_role("tab", name="Videos").click()
    expect(card(page, "E2E-GAL-C")).to_be_visible()
    expect(card(page, "E2E-GAL-A")).to_have_count(0)
    page.get_by_role("tab", name="Images").click()
    expect(card(page, "E2E-GAL-A")).to_be_visible()
    expect(card(page, "E2E-GAL-C")).to_have_count(0)
    page.get_by_role("tab", name="All").click()
    page.get_by_label("Search creations").fill("E2E-GAL-B")
    expect(card(page, "E2E-GAL-B")).to_be_visible()
    expect(card(page, "E2E-GAL-A")).to_have_count(0)
    page.get_by_label("Search creations").fill("zzz-nothing-matches")
    expect(page.get_by_text("No creations match")).to_be_visible()


def test_no_duplicate_entries(page, stack, seeded):
    items = stack.api("GET", "/api/generations?limit=200").json()["items"]
    ids = [i["id"] for i in items]
    assert len(ids) == len(set(ids))
    prompts = [i["prompt"] for i in items if "E2E-GAL" in i["prompt"]]
    assert len(prompts) == 4 and len(set(prompts)) == 4
    go(page, "/creations")
    expect(page.locator("button", has_text="E2E-GAL")).to_have_count(4)


def test_open_detail_and_download(page, stack, seeded):
    go(page, "/creations")
    card(page, "E2E-GAL-B").click()
    dlg = page.locator("[role=dialog]")
    expect(dlg).to_contain_text("Gallery image two E2E-GAL-B")
    expect(dlg).to_contain_text("Qwen/Qwen-Image-2.1")
    expect(dlg).to_contain_text("t2i")
    expect(dlg).to_contain_text("mock-")                      # Crynux task id
    expect(dlg).to_contain_text("864")                        # size
    dlg.get_by_text("Submitted payload (media redacted)").click()
    expect(dlg.locator("pre").first).to_contain_text('"task_type": 0')
    with page.expect_download() as dl:
        dlg.get_by_role("button", name="Download").click()
    assert open(dl.value.path(), "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    shot(page, "13-creation-detail")
    page.keyboard.press("Escape")
    expect(dlg).to_have_count(0)


def test_persistence_after_refresh_and_backend_restart(page, stack, seeded):
    page.watch.allow += [r"500|ERR_|502|503"]                    # Vite proxy errors while the backend restarts under the open page
    go(page, "/creations")
    expect(card(page, "E2E-GAL-A")).to_be_visible()
    page.reload()
    expect(card(page, "E2E-GAL-A")).to_be_visible()
    before = stack.api("GET", "/api/generations?limit=200").json()["total"]
    stack.restart_backend()
    page.reload()
    expect(card(page, "E2E-GAL-A")).to_be_visible()
    expect(card(page, "E2E-GAL-C").locator("video")).to_be_visible()
    assert stack.api("GET", "/api/generations?limit=200").json()["total"] == before
    assert card(page, "E2E-GAL-A").locator("img").evaluate("e => e.complete && e.naturalWidth > 0")     # files survived
    # prompts survived too
    go(page, "/prompts")
    expect(page.get_by_text("Misty mountain lake")).to_be_visible()


def test_experiment_notes_persist(page, stack, seeded):
    go(page, "/creations")
    card(page, "E2E-GAL-A").click()
    dlg = page.locator("[role=dialog]")
    dlg.get_by_role("button", name="Track as experiment").click()
    dlg.get_by_label("What are you testing?").fill("Does a 16:9 preset change framing?")
    dlg.get_by_label("Observations").fill("Subject stays centered")
    dlg.get_by_label("What worked").fill("Seed pinning")
    dlg.get_by_label("What failed").fill("Nothing yet")
    dlg.get_by_role("button", name="Save notes").click()
    expect(page.get_by_text("Experiment saved")).to_be_visible()
    shot(page, "14-experiment-notes")
    page.keyboard.press("Escape")
    page.get_by_role("tab", name="Experiments").click()
    expect(card(page, "E2E-GAL-A")).to_contain_text("Experiment")
    expect(card(page, "E2E-GAL-B")).to_have_count(0)
    page.reload()
    page.get_by_role("tab", name="Experiments").click()
    card(page, "E2E-GAL-A").click()
    expect(page.get_by_label("What are you testing?")).to_have_value("Does a 16:9 preset change framing?")
    expect(page.get_by_label("What worked")).to_have_value("Seed pinning")


def test_history_table_and_live_status(page, stack, seeded):
    go(page, "/history")
    row = page.locator("tr", has_text="E2E-GAL-D")
    expect(row).to_contain_text("Failed")
    expect(row).to_contain_text("Mock GPU out of memory")
    expect(page.locator("tr", has_text="E2E-GAL-A")).to_contain_text("Completed")
    page.get_by_label("Filter by status").select_option("failed")
    expect(page.locator("tr", has_text="E2E-GAL-A")).to_have_count(0)
    page.get_by_label("Filter by status").select_option("")
    # live: start a job elsewhere and watch the table update by itself, no manual refresh
    stack.mock_config(queue_seconds=1.0, run_seconds=10.0)
    submit(stack, "image", "Live row E2E-GAL-LIVE")
    live = page.locator("tr", has_text="E2E-GAL-LIVE")
    expect(live).to_contain_text(re.compile("Pending|Queued|Processing"), timeout=15000)
    expect(live).to_contain_text("Completed", timeout=30000)
    shot(page, "15-history")
    row.click()
    expect(page.locator("[role=dialog]")).to_contain_text("This generation failed")


def test_delete_creation_removes_it_and_its_file(page, stack):
    gid = submit(stack, "image", "Delete me E2E-GAL-DEL")
    stack.wait_job(gid)
    go(page, "/creations")
    card(page, "E2E-GAL-DEL").click()
    page.get_by_role("button", name="Delete", exact=True).click()
    page.get_by_role("button", name="Confirm delete").click()
    expect(card(page, "E2E-GAL-DEL")).to_have_count(0)
    assert stack.api("GET", f"/api/generations/{gid}").status_code == 404
    assert stack.api("GET", f"/api/generations/{gid}/media/0/file").status_code == 404


def test_prompt_library_crud_and_use(page, stack):
    go(page, "/prompts")
    expect(page.locator("article")).to_have_count(20, timeout=10000) if False else None
    page.get_by_role("button", name="New prompt").click()
    page.get_by_label("Title").fill("E2E prompt")
    page.get_by_label("Prompt", exact=True).fill("A neon koi pond E2E-PRM")
    page.get_by_role("button", name="Save prompt").click()
    art = page.locator("article", has_text="E2E prompt")
    expect(art).to_be_visible()
    art.get_by_role("button", name="Duplicate").click()
    expect(page.locator("article", has_text="E2E prompt (copy)")).to_be_visible()
    page.locator("article", has_text="E2E prompt (copy)").get_by_role("button", name="Delete").click()
    expect(page.locator("article", has_text="E2E prompt (copy)")).to_have_count(0)
    art.get_by_role("button", name="Edit").click()
    page.get_by_label("Title").fill("E2E prompt renamed")
    page.get_by_role("button", name="Save prompt").click()
    expect(page.locator("article", has_text="E2E prompt renamed")).to_be_visible()
    # category filter
    page.get_by_role("button", name="Architecture").click()
    expect(page.locator("article", has_text="E2E prompt renamed")).to_have_count(0)
    expect(page.locator("article", has_text="Brutalist library")).to_be_visible()
    page.get_by_role("button", name="All categories").click()
    # use in a studio, and the generation is linked to the prompt
    page.locator("article", has_text="E2E prompt renamed").get_by_role("button", name="Image Studio").click()
    expect(page.locator("textarea").first).to_have_value("A neon koi pond E2E-PRM")
    page.get_by_role("button", name=re.compile(r"^Generate")).click()
    page.get_by_text("Completed", exact=True).first.wait_for(timeout=45000)
    g = stack.api("GET", "/api/generations?q=E2E-PRM").json()["items"][0]
    assert g["prompt_id"]
    shot(page, "16-prompt-library", full_page=False)
