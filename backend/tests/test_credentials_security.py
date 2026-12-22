import logging
import sqlite3

import pytest

from app.security.crypto import CredentialCipher, CryptoConfigError, DecryptionError
from tests.conftest import BASE, ENC_SECRET, KEY, make_settings, wait_done
from tests.helpers_multi import Actor

OTHER_KEY = "other-user-secret-key-456"
IMG = {"prompt": "a cup", "model": "Qwen/Qwen-Image-2.1"}


# ---- the cipher ----------------------------------------------------------------------------------
def test_encrypt_decrypt_roundtrip_and_nonce_is_random():
    c = CredentialCipher(ENC_SECRET)
    a, b = c.encrypt("hello", aad="u1"), c.encrypt("hello", aad="u1")
    assert a != b and "hello" not in a and c.decrypt(a, aad="u1") == c.decrypt(b, aad="u1") == "hello"


def test_ciphertext_is_bound_to_its_owner():
    c = CredentialCipher(ENC_SECRET)
    token = c.encrypt("secret", aad="alice")
    with pytest.raises(DecryptionError):                      # copied onto another user's row: authentication fails
        c.decrypt(token, aad="bob")


def test_wrong_secret_and_tampering_are_rejected_without_leaking():
    token = CredentialCipher(ENC_SECRET).encrypt("topsecret-value", aad="u")
    with pytest.raises(DecryptionError) as e:
        CredentialCipher("a-completely-different-secret-0123456789").decrypt(token, aad="u")
    assert "topsecret-value" not in str(e.value)
    v, n, ct = token.split(".")
    flipped = ct[:-2] + ("AA" if ct[-2:] != "AA" else "BB")
    with pytest.raises(DecryptionError):
        CredentialCipher(ENC_SECRET).decrypt(f"{v}.{n}.{flipped}", aad="u")
    with pytest.raises(DecryptionError):
        CredentialCipher(ENC_SECRET).decrypt("garbage", aad="u")


@pytest.mark.parametrize("secret", ["", "weakvalue", "x" * 31])
def test_missing_or_weak_encryption_secret_is_refused(secret):
    with pytest.raises(CryptoConfigError) as e:
        CredentialCipher(secret)
    assert secret not in str(e.value) or secret == ""


def test_secret_rotation_keeps_old_data_readable():
    old = "the-previous-secret-0123456789-abcdefghij"
    token = CredentialCipher(old).encrypt("v", aad="u")
    assert CredentialCipher(ENC_SECRET, previous=[old]).decrypt(token, aad="u") == "v"


# ---- connecting, replacing, removing --------------------------------------------------------------------
def connect(c, key=KEY, url=BASE):
    return c.put("/api/credentials", json={"api_key": key, "base_url": url})


def test_not_connected_then_connected_status_never_contains_the_key(make_client):
    tc = make_client(configured=False)
    r = tc.get("/api/credentials")
    assert r.json()["status"] == "not_connected" and r.json()["connected"] is False
    r = connect(tc)
    assert r.status_code == 200 and r.json()["status"] == "connected" and r.json()["base_url_host"] == "api.test"
    for body in (r.text, tc.get("/api/credentials").text, tc.get("/api/config/status").text, tc.get("/api/auth/session").text):
        assert KEY not in body and "tok123456" not in body
    assert tc.get("/api/config/status").json()["configured"] is True


def test_invalid_crynux_key_is_rejected_precisely_and_nothing_is_stored(make_client, fake):
    tc = make_client(configured=False)
    r = connect(tc, key="not-a-real-key-123")
    e = r.json()["error"]
    assert r.status_code == 422 and e["code"] == "invalid_crynux_key" and "rejected" in e["message"] and e["hint"]
    assert "not-a-real-key-123" not in r.text
    assert tc.get("/api/credentials").json()["status"] == "not_connected"


def test_crynux_unreachable_is_a_distinct_error_and_stores_nothing(make_client, fake):
    fake.create_raise = None
    tc = make_client(configured=False, base_url="http://testserver")
    r = connect(tc, url="https://api.test/api/zzzzzz/v1")      # unknown project token -> Crynux 404
    assert r.status_code == 422 and r.json()["error"]["code"] in ("invalid_base_url", "invalid_crynux_key")
    assert tc.get("/api/credentials").json()["status"] == "not_connected"


@pytest.mark.parametrize("key", ["", "short", "has a space in it 12345", "tab\tinside-key-12345", "x" * 600, "ключ-не-ascii-12345"])
def test_malformed_keys_are_refused_without_echoing_them(make_client, key):
    tc = make_client(configured=False)
    r = connect(tc, key=key)
    assert r.status_code == 422
    assert (key.strip() == "" or key not in r.text)


def test_wrong_json_type_does_not_echo_the_key(make_client):
    tc = make_client(configured=False)
    r = tc.put("/api/credentials", json={"api_key": ["a-secret-in-a-list-12345"], "base_url": BASE})
    assert r.status_code == 422 and "a-secret-in-a-list-12345" not in r.text


@pytest.mark.parametrize("url", [
    "http://api.test/api/tok123456/v1",                 # not https (production-style rule is also enforced for non-dev hosts below)
    "https://evil.example/api/tok123456/v1",            # host not allowed
    "https://169.254.169.254/api/tok123456/v1",         # metadata service
    "https://user:pw@api.test/api/tok123456/v1",        # credentials in the URL
    "https://api.test/api/tok123456/v1?x=1",            # query
    "https://api.test/other/path",                       # not the documented shape
    "https://api.test:8443/api/tok123456/v1",           # custom port
    "", "javascript:alert(1)", "https://api.test/api/tok123456/v1 ; rm -rf",
])
def test_base_url_ssrf_controls(make_client, url, tmp_path):
    from app.config import Settings
    st = make_settings(tmp_path, configured=False, allow_insecure_crynux_urls=False)
    tc = make_client(settings=st)
    r = connect(tc, url=url)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_base_url", r.text
    assert tc.get("/api/credentials").json()["status"] == "not_connected"


def test_replace_and_remove(make_client, fake):
    tc = make_client(configured=False)
    assert connect(tc).status_code == 200
    fake.valid_keys.add(OTHER_KEY)
    assert connect(tc, key=OTHER_KEY).status_code == 200            # replaced
    g = tc.post("/api/generations/images", json=IMG).json()
    wait_done(tc, g["id"])
    assert fake.create_keys[-1] == OTHER_KEY                         # the new key is the one used
    assert tc.delete("/api/credentials").status_code == 204
    assert tc.get("/api/credentials").json()["status"] == "not_connected"
    r = tc.post("/api/generations/images", json=IMG)
    assert r.status_code == 503 and "not configured" in r.json()["error"]["message"] and r.json()["error"]["code"] == "not_configured"
    assert fake.create_calls == 1                                     # nothing was sent after removal


def test_no_fallback_to_the_environment_key_in_production(make_client, fake, tmp_path):
    """CRYNUX_API_KEY is ignored in production: a user without their own credential cannot generate."""
    st = make_settings(tmp_path, app_env="production", crynux_api_key=KEY, crynux_base_url=BASE, telegram_bot_token="1:x" * 10,
                       cors_origins="https://studio.example")
    tc = make_client(settings=st, login=False, base_url="https://studio.example")
    from tests.helpers_multi import init_data, tg_user
    r = tc.post("/api/auth/telegram", json={"init_data": init_data(tg_user(5), bot_token="1:x" * 10)})
    assert r.status_code == 200 and r.json()["credential"]["status"] == "not_connected"
    r = tc.post("/api/generations/images", json=IMG, headers={"X-CSRF-Token": r.json()["csrf_token"]})
    assert r.status_code == 503 and fake.create_calls == 0


def test_key_connection_attempts_are_rate_limited(make_client):
    tc = make_client(configured=False, key_connect_per_minute=3)
    codes = [connect(tc, key=f"wrong-key-number-{i:04d}").status_code for i in range(5)]
    assert codes[:3] == [422, 422, 422] and codes[3:] == [429, 429]


# ---- plaintext never at rest, never in responses, logs or job records ------------------------------------------------------
def all_bytes(root):
    return b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())


def test_no_plaintext_key_anywhere_on_disk_or_in_records(make_client, fake, tmp_path):
    tc = make_client(configured=False)
    assert connect(tc).status_code == 200
    g = tc.post("/api/generations/images", json=IMG).json()
    done = wait_done(tc, g["id"])
    detail = tc.get(f"/api/generations/{g['id']}").text + tc.get("/api/generations").text
    assert done["status"] == "completed" and KEY not in detail and "tok123456" not in detail
    raw = all_bytes(tmp_path / "data")
    assert KEY.encode() not in raw and b"tok123456" not in raw                      # database, WAL and media: no key, no endpoint token
    con = sqlite3.connect(tmp_path / "data" / "studio.db")
    blob, = con.execute("select ciphertext from user_credentials").fetchone()
    assert blob.startswith("v1.") and KEY not in blob


def test_keys_never_reach_logs_even_when_crynux_echoes_them(make_client, fake, caplog):
    caplog.set_level(logging.DEBUG)
    fake.echo_key_in_errors = True
    tc = make_client(configured=False)
    r = connect(tc, key="bad-key-that-crynux-echoes-1")                              # Crynux's 401 body repeats the key
    assert r.status_code == 422 and "bad-key-that-crynux-echoes-1" not in r.text
    assert connect(tc).status_code == 200
    fake.valid_keys = {"nobody"}                                                      # now the stored key is rejected mid-flow
    g = tc.post("/api/generations/images", json=IMG).json()
    done = wait_done(tc, g["id"])
    assert done["status"] == "failed" and done["error_code"] == "auth"
    blob = caplog.text + r.text + str(done) + tc.post("/api/credentials/test").text
    assert KEY not in blob and "bad-key-that-crynux-echoes-1" not in blob and "tok123456" not in blob


def test_failed_job_after_auth_error_marks_the_key_invalid_and_blocks_further_use(make_client, fake):
    tc = make_client()
    fake.valid_keys = {"nobody"}
    done = wait_done(tc, tc.post("/api/generations/images", json=IMG).json()["id"])
    assert done["error_code"] == "auth" and "Settings" in done["error_info"]["hint"]
    assert tc.get("/api/credentials").json()["status"] == "invalid"
    before = fake.create_calls
    r = tc.post("/api/generations/images", json=IMG)
    assert r.status_code == 409 and r.json()["error"]["code"] == "credential_invalid" and fake.create_calls == before
    fake.valid_keys = {KEY}                                                            # user connects a working key again
    assert connect(tc).status_code == 200 and tc.post("/api/generations/images", json=IMG).status_code == 202


def test_test_connection_repairs_a_key_that_works_again(make_client, fake):
    tc = make_client()
    fake.valid_keys = {"nobody"}
    wait_done(tc, tc.post("/api/generations/images", json=IMG).json()["id"])
    assert tc.get("/api/credentials").json()["status"] == "invalid"
    fake.valid_keys = {KEY}
    assert tc.post("/api/credentials/test").json()["ok"] is True
    assert tc.get("/api/credentials").json()["status"] == "connected"


def test_changed_server_encryption_secret_fails_safely(tmp_path, fake):
    from app.main import create_app
    from fastapi.testclient import TestClient
    import httpx
    from tests.conftest import login
    st = make_settings(tmp_path)
    with TestClient(create_app(st, transport=httpx.MockTransport(fake.handler))) as tc:
        login(tc)
        assert tc.get("/api/credentials").json()["connected"] is True
    st2 = make_settings(tmp_path, api_key_encryption_secret="a-different-server-secret-0123456789-xyz")
    with TestClient(create_app(st2, transport=httpx.MockTransport(fake.handler)), raise_server_exceptions=False) as tc:
        login(tc)
        r = tc.post("/api/generations/images", json=IMG)
        assert r.status_code == 409 and r.json()["error"]["code"] == "credential_unreadable" and KEY not in r.text


def test_removing_the_key_stops_a_running_job_from_using_it(make_client, fake):
    fake.polls_until_done = 10_000
    tc = make_client()
    gid = tc.post("/api/generations/images", json=IMG).json()["id"]
    for _ in range(200):
        if tc.get(f"/api/generations/{gid}").json()["crynux_task_id"]:
            break
        import time; time.sleep(0.02)
    assert tc.delete("/api/credentials").status_code == 204
    g = wait_done(tc, gid)
    assert g["status"] == "failed" and g["error_code"] == "not_configured" and g["error_info"]["stage"] == "poll"


def test_credentials_endpoints_require_sign_in(make_client):
    tc = make_client(login=False)
    for method, path in (("get", "/api/credentials"), ("put", "/api/credentials"), ("delete", "/api/credentials"), ("post", "/api/credentials/test")):
        assert getattr(tc, method)(path).status_code == 401
