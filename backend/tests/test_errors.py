import json
import logging

import httpx
import pytest

from app.crynux.client import CrynuxClient, CrynuxError, parse_error_body

KEY = "sk-test-SECRET-key-9876"
BASE = "https://api.test/api/tokabcdef123/v1"


def client(handler, **kw):
    return CrynuxClient(BASE, KEY, retry_base=0.0, transport=httpx.MockTransport(handler), **kw)


def resp(status, body=None, text=None, headers=None):
    if text is not None:
        return httpx.Response(status, text=text, headers=headers)
    return httpx.Response(status, json=body, headers=headers)


async def fail(c, call="list"):
    with pytest.raises(CrynuxError) as e:
        if call == "create":
            await c.create_task(task_type=0, task_args={"a": 1}, min_vram=None, queue_timeout=None)
        elif call == "status":
            await c.get_status("t1")
        else:
            await c.list_models("image")
    return e.value


# ---- every error body shape keeps the actual message ------------------------------------------
@pytest.mark.parametrize("text,expected,fmt", [
    ('{"error":{"message":"task_config.height (464) must be divisible by 32.","type":"invalid_request_error"}}', "task_config.height (464) must be divisible by 32.", "json"),
    ('{"detail":[{"loc":["body","task_config","height"],"msg":"value is not a valid integer"}]}', "task_config.height: value is not a valid integer", "json"),
    ('{"detail":"Not authenticated"}', "Not authenticated", "json"),
    ('{"message":"Forbidden by policy","code":403}', "Forbidden by policy", "json"),
    ('{"error":"bad key"}', "bad key", "json"),
    ('{"errors":["first problem","second problem"]}', "first problem; second problem", "json"),
    ('{"data":{"error_message":"nested failure"}}', "nested failure", "json"),
    ('{"unknown":"shape"}', '{"unknown": "shape"}', "json-unrecognized"),
    ("plain text failure", "plain text failure", "text"),
    ("<html><head><title>502 Bad Gateway</title></head><body>nginx</body></html>", "HTML error page: 502 Bad Gateway", "html"),
    ("", None, "empty"),
])
def test_parse_error_body_handles_every_shape(text, expected, fmt):
    msg, kind = parse_error_body(text)
    assert kind == fmt
    assert (msg is None) if expected is None else msg.startswith(expected)


# ---- classification keeps status, message and details -----------------------------------------
async def test_validation_error_keeps_the_exact_upstream_text():
    body = {"error": {"message": "task_config.height (464) must be divisible by 32."}}
    err = await fail(client(lambda r: resp(400, body)), "create")
    assert (err.code, err.category, err.status_code) == ("invalid_request", "validation_error", 400)
    assert err.upstream == "task_config.height (464) must be divisible by 32."
    assert err.for_operation("Image generation") == "Image generation failed: task_config.height (464) must be divisible by 32."
    assert "(HTTP 400)" in err.message and err.hint and "multiples of 32" in err.hint
    assert err.details["http_status"] == 400 and "divisible by 32" in err.details["body"]


async def test_authentication_error():
    err = await fail(client(lambda r: resp(401, {"error": {"message": "invalid api key"}})))
    assert (err.code, err.category, err.status_code) == ("auth", "api_error", 401)
    assert err.message.startswith("Authentication failed: check your Crynux API configuration.")
    assert "invalid api key" in err.message and "HTTP 401" in err.message
    assert "CRYNUX_API_KEY" in err.hint


async def test_server_error_is_retried_for_reads_then_reported_with_its_message():
    calls = []
    def h(r):
        calls.append(1); return resp(500, {"error": {"message": "worker pool exhausted"}})
    err = await fail(client(h), "status")
    assert len(calls) == 4                                          # reads are retried
    assert (err.code, err.category, err.status_code, err.retryable) == ("server", "api_error", 500, True)
    assert err.message == "Crynux server error (HTTP 500 Internal Server Error): worker pool exhausted"


async def test_creating_a_task_is_never_retried_after_the_server_answered():
    calls = []
    def h(r):
        calls.append(1); return resp(503, text="overloaded")
    err = await fail(client(h), "create")
    assert len(calls) == 1 and err.status_code == 503 and "overloaded" in err.message     # a retry could double-charge


@pytest.mark.parametrize("status,code,category", [(504, "timeout", "timeout"), (408, "timeout", "timeout"), (402, "credits", "api_error"),
                                                  (429, "rate_limit", "api_error"), (404, "not_found", "api_error"), (413, "too_large", "validation_error")])
async def test_status_codes_map_to_specific_errors(status, code, category):
    err = await fail(client(lambda r: resp(status, {"error": {"message": "upstream said so"}})))
    assert (err.code, err.category, err.status_code) == (code, category, status)
    assert "upstream said so" in err.message and f"HTTP {status}" in err.message


async def test_model_unavailable():
    err = await fail(client(lambda r: resp(400, {"error": {"message": "model Foo/Bar is not ready on this project"}})), "create")
    assert err.code == "model_unavailable" and err.message.startswith("Model unavailable: the selected model is not currently available.")
    assert "Foo/Bar is not ready" in err.message


@pytest.mark.parametrize("fmt_body", [dict(text="<html><title>502 Bad Gateway</title><body>x</body></html>"), dict(text=""), dict(text="not json at all")])
async def test_unexpected_error_formats_do_not_crash(fmt_body):
    err = await fail(client(lambda r: resp(502, **fmt_body)))
    assert err.code == "server" and err.status_code == 502 and "HTTP 502" in err.message


async def test_unexpected_success_body_is_reported_with_what_was_received():
    err = await fail(client(lambda r: resp(200, text="<html>maintenance</html>")), "status")
    assert err.code == "bad_response" and err.status_code == 200
    assert "not valid JSON" in err.message and "maintenance" in err.message
    err = await fail(client(lambda r: resp(200, {"data": {"note": "no id"}})), "create")
    assert err.code == "bad_response" and "no task id was returned" in err.message and "no id" in err.message


async def test_retry_after_header_is_kept():
    err = await fail(client(lambda r: resp(429, {"error": {"message": "slow down"}}, headers={"Retry-After": "7", "X-Request-Id": "req-42"})))
    assert err.details["retry_after"] == "7" and err.details["x_request_id"] == "req-42" and "7 s" in err.hint


# ---- network and timeouts are told apart from API errors --------------------------------------
async def test_connection_failure_is_a_network_error():
    def h(r): raise httpx.ConnectError("All connection attempts failed")
    err = await fail(client(h))
    assert (err.code, err.category) == ("network", "network_error")
    assert "could not reach the Crynux service" in err.message and "All connection attempts failed" in err.message
    assert err.status_code is None


async def test_read_timeout_on_create_is_a_timeout_and_is_not_retried():
    calls = []
    def h(r):
        calls.append(1); raise httpx.ReadTimeout("slow")
    err = await fail(client(h, timeout=7), "create")
    assert len(calls) == 1 and (err.code, err.category) == ("timeout", "timeout")
    assert err.message.startswith("Request timed out: the generation service did not respond in time")
    assert "7 s" in err.message and "may or may not have been created" in err.message


async def test_read_timeout_on_a_read_is_retried():
    calls = []
    def h(r):
        calls.append(1); raise httpx.ReadTimeout("slow")
    err = await fail(client(h), "status")
    assert len(calls) == 4 and err.category == "timeout"


async def test_dropped_connection_after_sending():
    def h(r): raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
    err = await fail(client(h), "create")
    assert err.code == "network" and "Server disconnected" in err.message and "may or may not have been created" in err.message


# ---- secrets never leak -----------------------------------------------------------------------
async def test_secrets_are_scrubbed_from_messages_details_and_logs(caplog):
    leak = {"error": {"message": f"bad credentials for key {KEY} via Authorization: Bearer {KEY} at /api/tokabcdef123/v1/models"}}
    with caplog.at_level(logging.DEBUG):
        err = await fail(client(lambda r: resp(401, leak)))
    blob = json.dumps(err.to_dict()) + err.message + caplog.text
    assert KEY not in blob and "tokabcdef123" not in blob
    assert "***" in err.message


async def test_not_configured():
    c = CrynuxClient("", "", transport=httpx.MockTransport(lambda r: resp(200, {})))
    err = await fail(c)
    assert err.code == "not_configured" and err.category == "configuration_error" and ".env" in err.message
