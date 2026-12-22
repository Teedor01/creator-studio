from datetime import timedelta

import pytest

from app.crynux.client import CrynuxError
from app.services import jobs as jobs_mod
from tests.conftest import wait_done


def submit(tc, **kw):
    r = tc.post("/api/generations/images", json={"prompt": "a red balloon", "model": "Qwen/Qwen-Image-2.1", "width": 1024, "height": 1024, "steps": 8, "seed": 7, **kw})
    assert r.status_code == 202, r.text
    return r.json()["id"]


# ---- node/Crynux-reported timeouts: where was the task? ----------------------------------------------------------------
@pytest.mark.parametrize("script,kind,phase,words", [
    (["queued", "queued"], "queue", "queued", "still waiting in the queue, so no node had started it"),
    (["queued", "running", "running"], "execution", "running", "A node was running the task"),
    (["queued", "running", "validating", "uploading"], "result_delivery", "uploading", "The result was being delivered"),
    ([], "unknown", None, "never saw it in a live state"),
])
def test_crynux_reported_timeout_says_where_it_happened(client, fake, script, kind, phase, words):
    fake.script, fake.fail_with = script, "timeout"
    g = wait_done(client, submit(client))
    info = g["error_info"]
    assert g["status"] == "failed" and g["error_code"] == "crynux_timeout"
    assert (info["category"], info["stage"], info["source"], info["timeout_kind"]) == ("timeout", "generation", "crynux", kind)
    assert info["upstream_message"] == "timeout" and info["details"]["last_phase_seen"] == phase
    assert info["details"]["crynux_status"] == "failed" and info["details"]["crynux_phase"] == "failed"      # what Crynux itself reported
    assert words in g["error_message"] and 'Crynux said: "timeout"' in g["error_message"]
    assert "Crynux reported a timeout, not a studio timeout" in g["error_message"]


def test_queue_timeout_report_names_the_budget_that_was_sent(client, fake):
    fake.script, fake.fail_with = ["queued"], "timeout"
    g = wait_done(client, submit(client, queue_timeout=1800))
    assert g["error_info"]["details"]["queue_timeout_seconds"] == 1800 == next(iter(fake.tasks.values()))["body"]["queue_timeout"]
    assert "30 min" in g["error_info"]["hint"] and "refunded in full" in g["error_info"]["hint"]


def test_execution_timeout_does_not_promise_a_refund_or_a_longer_limit(client, fake):
    fake.script, fake.fail_with = ["queued", "running"], "timeout"
    g = wait_done(client, submit(client))
    hint = g["error_info"]["hint"]
    assert "set by Crynux" in hint and "no studio setting can raise it" in hint and "does not say whether Credits are refunded" in hint
    assert "downloading and loading the model" in g["error_message"]          # loading vs inference is not distinguishable from the status API


def test_other_node_failures_keep_their_existing_shape(client, fake):
    fake.script, fake.fail_with = ["queued", "running"], "CUDA out of memory"
    g = wait_done(client, submit(client))
    info = g["error_info"]
    assert g["error_code"] == "generation_failed" and info["category"] == "api_error" and info["stage"] == "generation"
    assert "source" not in info and "timeout_kind" not in info
    assert g["error_message"] == "Image generation failed: CUDA out of memory"
    assert info["details"]["last_phase_seen"] == "running"                  # additive: where it was when it failed


# ---- the studio's own wait limit and request timeouts are different things ---------------------------------------------
def test_studio_wait_limit_is_labelled_as_the_studios_and_states_its_real_length(client, fake, monkeypatch):
    fake.polls_until_done = 10_000                                          # Crynux keeps answering "running"
    real = jobs_mod.utcnow
    calls = {"n": 0}

    def later():
        calls["n"] += 1
        return real() + timedelta(hours=20 if calls["n"] > 12 else 0)       # jump past any wait limit after a few polls
    monkeypatch.setattr(jobs_mod, "utcnow", later)
    g = wait_done(client, submit(client, queue_timeout=43200))             # wait limit = queue budget + 1 h = 13 h, not the 4 h default
    info = g["error_info"]
    assert g["error_code"] == "timeout" and (info["category"], info["stage"], info["source"]) == ("timeout", "poll", "studio_polling")
    assert "the studio stopped waiting" in g["error_message"] and "not a timeout reported by Crynux" in g["error_message"]
    assert "13.0 h" in g["error_message"] and "4 h" not in g["error_message"] and info["details"]["wait_limit_seconds"] == 46800
    assert "before regenerating" in info["hint"]


def test_request_timeouts_are_labelled_as_no_answer_from_crynux():
    info = jobs_mod.info_from_crynux(CrynuxError("timeout", "Request timed out", retryable=True), "poll")
    assert info["source"] == "http_request" and info["category"] == "timeout"
    assert "source" not in jobs_mod.info_from_crynux(CrynuxError("network", "down", retryable=True), "poll")


# ---- slow jobs are not failed ------------------------------------------------------------------------------------------
def test_a_slow_queue_and_run_is_not_marked_failed(client, fake):
    fake.script = ["queued"] * 25 + ["running"] * 25 + ["validating"] * 3
    g = wait_done(client, submit(client), timeout=60)
    assert g["status"] == "completed" and g["media_count"] == 1 and g["error_code"] is None
    assert next(iter(fake.tasks.values()))["polls"] > 50


def test_transient_status_errors_do_not_fail_a_running_job(client, fake):
    fake.status_flaky, fake.script = 5, ["queued", "running", "running"]
    g = wait_done(client, submit(client))
    assert g["status"] == "completed" and g["error_info"] is None


# ---- no unintended duplicate jobs -------------------------------------------------------------------------------------
def test_a_timed_out_job_is_never_resubmitted_by_the_studio(client, fake):
    fake.script, fake.fail_with = ["queued", "running"], "timeout"
    gid = submit(client)
    wait_done(client, gid)
    import time
    time.sleep(0.3)                                                          # a retry would have fired by now
    assert fake.create_calls == 1 and len(fake.tasks) == 1
    assert len(client.get("/api/generations").json()["items"]) == 1


def test_regenerate_is_explicit_idempotent_per_request_and_keeps_the_settings(client, fake):
    fake.script, fake.fail_with = ["queued", "running"], "timeout"
    gid = submit(client)
    first = wait_done(client, gid)
    body = {"same_seed": True, "client_request_id": "click-1"}
    a = client.post(f"/api/generations/{gid}/regenerate", json=body)
    b = client.post(f"/api/generations/{gid}/regenerate", json=body)         # a double click: the same request id
    assert a.status_code == 202 and a.json()["id"] == b.json()["id"] != gid
    new = wait_done(client, a.json()["id"])
    assert fake.create_calls == 2                                            # the original plus exactly one regeneration
    assert new["params"]["request"]["steps"] == first["params"]["request"]["steps"] == 8       # settings are not changed silently
    assert (new["params"]["request"]["width"], new["params"]["request"]["height"]) == (1024, 1024)
    c = client.post(f"/api/generations/{gid}/regenerate", json={"same_seed": True, "client_request_id": "click-2"})
    assert c.status_code == 202 and c.json()["id"] not in (gid, a.json()["id"])      # a new click is a new, deliberate job


# ---- a backend restart in the middle of a job ---------------------------------------------------------------------------
def test_timeout_after_a_backend_restart_uses_the_phase_seen_before_the_restart(tmp_path, fake):
    import time
    from tests.test_api import _restartable
    from tests.conftest import wait_done as wait
    fake.polls_until_done = 10_000                                           # queued, then running, never finishing
    a = _restartable(tmp_path, fake)
    gid = a.post("/api/generations/images", json={"prompt": "survive", "model": "m"}).json()["id"]
    for _ in range(300):
        if a.get(f"/api/generations/{gid}").json()["phase"] == "running":
            break
        time.sleep(0.02)
    assert a.get(f"/api/generations/{gid}").json()["phase"] == "running"
    a.__exit__(None, None, None)                                             # backend stops mid-job
    fake.fail_with = "timeout"                                               # while it was down, Crynux timed the task out
    b = _restartable(tmp_path, fake)
    try:
        g = wait(b, gid)
        info = g["error_info"]
        assert g["error_code"] == "crynux_timeout" and info["timeout_kind"] == "execution" and info["details"]["last_phase_seen"] == "running"
        assert info["details"]["timeline_from"] == "resume"                  # the report says its timeline starts at the restart
        assert fake.create_calls == 1                                        # resumed, never resubmitted
    finally:
        b.__exit__(None, None, None)
