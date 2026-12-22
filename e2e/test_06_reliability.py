import os
import re
import signal
import sqlite3
import time

import pytest
from playwright.sync_api import expect

from conftest import wait_http, API, shot
from helpers import error_texts, generate_button, go, image_prompt, prompt_box, task_for, wait_status


def submit(stack, prompt, kind="image", **extra):
    model = "Qwen/Qwen-Image-2.1" if kind == "image" else "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
    r = stack.api("POST", f"/api/generations/{'images' if kind == 'image' else 'videos'}", json={"prompt": prompt, "model": model, **extra})
    assert r.status_code == 202, r.text
    return r.json()["id"]


def db_ok(stack):
    con = sqlite3.connect(stack.data_dir / "studio.db")
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        orphans = con.execute("SELECT count(*) FROM media WHERE generation_id NOT IN (SELECT id FROM generations)").fetchone()[0]
        assert orphans == 0
    finally:
        con.close()


def test_slow_responses_do_not_break_the_flow(page, stack):
    stack.mock_config(latency_ms=1200, queue_seconds=1, run_seconds=2)
    image_prompt(page, "Slow network E2E-REL-1")
    generate_button(page).click()
    expect(page.get_by_role("progressbar")).to_be_visible(timeout=15000)                          # progress shows despite slow responses
    wait_status(page, "Completed", timeout=90000)
    expect(page.locator('img[alt^="Slow network"]')).to_be_visible()


def test_long_running_job_shows_progress_and_survives_navigation(page, stack):
    stack.mock_config(queue_seconds=2, run_seconds=9)
    image_prompt(page, "Long job E2E-REL-2")
    generate_button(page).click()
    expect(page.get_by_text("Queued", exact=True).first).to_be_visible()
    clock = page.get_by_label("Elapsed time")
    first = clock.inner_text()
    page.wait_for_timeout(2500)
    assert clock.inner_text() != first                                  # the clock ticks
    expect(page.get_by_text("validating")).to_be_visible(timeout=15000)                           # live phase from Crynux
    go(page, "/history")                                                                          # leave the page mid-job
    expect(page.locator("tr", has_text="E2E-REL-2")).to_contain_text("Completed", timeout=30000)


def test_dropped_connections_and_server_errors_are_retried(page, stack):
    image_prompt(page, "Flaky network E2E-REL-3")
    stack.mock_config(queue_seconds=1, run_seconds=2)
    generate_button(page).click()
    page.wait_for_timeout(500)
    stack.mock_config(break_n=2, drop_status_n=2, rate_limit_n=2)          # polls now hit drops, 503s and 429s
    wait_status(page, "Completed", timeout=60000)
    assert "Traceback" not in stack.backend.text()


def test_connection_dropped_while_creating_a_task_fails_clearly(page, stack):
    image_prompt(page, "Drop on create E2E-REL-4")
    stack.mock_config(break_n=1)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=20000)
    expect(error_texts(page).first).to_contain_text(re.compile("Network error: could not reach the Crynux service|connection to Crynux|timed out"))
    stack.mock_reset()
    page.get_by_role("button", name="Try again").click()
    wait_status(page, "Completed")


@pytest.mark.parametrize("marker,expected", [
    ("[NOID]", "no task id was returned"),
    ("[CORRUPT]", "not valid"),
    ("[NOMEDIA]", "could not be downloaded"),
])
def test_invalid_crynux_responses_fail_cleanly(page, stack, marker, expected):
    image_prompt(page, f"Bad response {marker} E2E-REL-5")
    stack.mock_config(queue_seconds=0.5, run_seconds=1)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=30000)
    expect(page.get_by_text(re.compile(expected)).first).to_be_visible()
    gens = stack.api("GET", f"/api/generations?q=Bad%20response%20{marker}").json()["items"]
    assert gens[0]["status"] == "failed" and gens[0]["media_count"] == 0                          # never saved as a creation


def test_garbled_status_response_does_not_hang_forever(page, stack):
    image_prompt(page, "Garbled status [BADSTATUS] E2E-REL-6")
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=40000)
    expect(page.get_by_text(re.compile("could not understand"))).to_be_visible()


def test_non_json_gateway_error_on_create(page, stack):
    image_prompt(page, "HTML error E2E-REL-7")
    stack.mock_config(invalid_json_n=1)
    generate_button(page).click()
    expect(page.get_by_text("This generation failed")).to_be_visible(timeout=20000)
    assert "Traceback" not in stack.backend.text()


def test_missing_media_file_is_handled_gracefully(page, stack):
    gid = submit(stack, "Vanishing file E2E-REL-8")
    stack.wait_job(gid)
    files = list((stack.data_dir / "media" / gid).glob("*"))
    assert files
    for f in files:
        f.unlink()
    assert stack.api("GET", f"/api/generations/{gid}/media/0/file").status_code == 404
    go(page, "/creations")
    page.watch.allow.append(r"404")
    card = page.locator("button", has_text="E2E-REL-8").first
    expect(card).to_contain_text("File missing")                                                  # a placeholder, not a broken image icon
    shot(page, "20-missing-file-card")
    card.click()
    expect(page.locator("[role=dialog]")).to_contain_text("missing")
    expect(page.locator("[role=dialog]").get_by_role("button", name="Regenerate")).to_be_visible()  # a way forward
    page.keyboard.press("Escape")
    stack.api("DELETE", f"/api/generations/{gid}")                                                # leave no broken creation behind


def test_missing_reference_file_fails_the_job_with_a_clear_reason(stack):
    stack.mock_config(tiny_images=True)                                # a generated image small enough to be reused as an input
    src = submit(stack, "Reference source E2E-REL-9")
    stack.wait_job(src)
    for f in (stack.data_dir / "media" / src).glob("*"):
        f.unlink()
    gid = submit(stack, "Needs the vanished file E2E-REL-9b", kind="video", image={"generation_id": src, "index": 0})
    g = stack.wait_job(gid)
    assert g["status"] == "failed" and "missing" in g["error_message"].lower()
    stack.api("DELETE", f"/api/generations/{gid}"); stack.api("DELETE", f"/api/generations/{src}")


def test_backend_restart_mid_job_resumes_and_completes(page, stack):
    stack.mock_config(queue_seconds=2, run_seconds=9)
    page.watch.allow += [r"500|ERR_|502|503"]                                                      # proxy errors while the backend is down
    gid = submit(stack, "Survives restart E2E-REL-10")
    for _ in range(40):
        if stack.api("GET", f"/api/generations/{gid}").json()["status"] in ("queued", "processing"):
            break
        time.sleep(0.2)
    go(page, "/history")
    stack.restart_backend()                                            # job is in flight at Crynux
    g = stack.wait_job(gid, timeout=60)
    assert g["status"] == "completed" and g["media_count"] == 1
    expect(page.locator("tr", has_text="E2E-REL-10")).to_contain_text("Completed", timeout=20000)    # the open page recovers by itself
    db_ok(stack)


def test_hard_kill_does_not_corrupt_saved_data(page, stack):
    page.watch.allow += [r"500|ERR_|502|503"]
    keep = submit(stack, "Saved before kill E2E-REL-11")
    stack.wait_job(keep)
    stack.mock_config(queue_seconds=2, run_seconds=6)
    inflight = [submit(stack, f"In flight {i} E2E-REL-11") for i in range(3)]
    for g in inflight:                                                  # wait until Crynux has accepted each task
        for _ in range(50):
            if stack.api("GET", f"/api/generations/{g}").json()["crynux_task_id"]:
                break
            time.sleep(0.1)
    stack.backend.kill()                                                # no graceful shutdown
    stack.restart_backend()
    db_ok(stack)
    assert stack.api("GET", f"/api/generations/{keep}").json()["status"] == "completed"
    for g in inflight:
        assert stack.wait_job(g, timeout=60)["status"] == "completed"
    page.goto(page.url)


def test_browser_refresh_during_generation_keeps_the_job(page, stack):
    stack.mock_config(queue_seconds=2, run_seconds=8)
    image_prompt(page, "Refresh mid job E2E-REL-12")
    generate_button(page).click()
    expect(page.get_by_text("Queued", exact=True).first).to_be_visible()
    page.reload()
    expect(prompt_box(page)).not_to_have_value("")                     # ... and the job panel is still there:
    expect(page.get_by_role("progressbar")).to_be_visible(timeout=10000)
    wait_status(page, "Completed", timeout=60000)
    assert len([t for t in stack.mock_tasks() if "E2E-REL-12" in t["args"]["prompt"]]) == 1


def test_double_click_creates_exactly_one_task(page, stack):
    image_prompt(page, "Double click E2E-REL-13")
    page.get_by_role("button", name=re.compile("^Generate")).evaluate("b => { b.click(); b.click(); b.click() }")
    wait_status(page, "Completed")
    assert len([t for t in stack.mock_tasks() if "E2E-REL-13" in t["args"]["prompt"]]) == 1
    assert stack.api("GET", "/api/generations?q=E2E-REL-13").json()["total"] == 1


def test_same_request_id_is_never_submitted_twice(stack):
    body = {"prompt": "Idempotent E2E-REL-14", "model": "Qwen/Qwen-Image-2.1", "client_request_id": "fixed-id-14"}
    a = stack.api("POST", "/api/generations/images", json=body).json()["id"]
    b = stack.api("POST", "/api/generations/images", json=body).json()["id"]
    assert a == b
    stack.wait_job(a)
    assert len([t for t in stack.mock_tasks() if "E2E-REL-14" in t["args"]["prompt"]]) == 1


def test_many_concurrent_jobs_all_complete_without_collisions(stack):
    stack.mock_config(queue_seconds=0.5, run_seconds=2)
    ids = [submit(stack, f"Parallel {i} E2E-REL-15", num_images=2) for i in range(8)]
    for g in ids:
        assert stack.wait_job(g, timeout=90)["media_count"] == 2
    files = [p for i in ids for p in (stack.data_dir / "media" / i).glob("*")]
    assert len(files) == 16 and len({str(p) for p in files}) == 16
    db_ok(stack)


def test_backend_down_is_communicated_and_recovers(page, stack):
    page.watch.allow += [r"500|ERR_|502|503"]
    stack.wait_job(submit(stack, "Outage canary E2E-REL-16"))
    go(page, "/creations")
    expect(page.locator("button", has_text="E2E-REL").first).to_be_visible()
    stack.backend.stop()
    page.goto(page.url)                                                # a fresh load with the backend down
    expect(page.get_by_text(re.compile("Cannot reach the studio backend"))).to_be_visible(timeout=15000)
    expect(page.get_by_text("No creations match")).to_have_count(0)    # an outage must not look like an empty gallery
    shot(page, "21-backend-down")
    stack.backend.start(truncate=False)
    wait_http(f"{API}/api/health")
    expect(page.locator("button", has_text="E2E-REL").first).to_be_visible(timeout=20000)         # recovers without a manual reload
    expect(page.get_by_text(re.compile("Cannot reach the studio backend"))).to_have_count(0)
