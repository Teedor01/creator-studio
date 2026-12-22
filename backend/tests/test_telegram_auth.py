import time
from urllib.parse import parse_qsl, urlencode

import pytest

from app.main import create_app
from app.security.telegram_auth import InitDataError, TelegramNotConfigured, validate_init_data
from tests.conftest import BOT_TOKEN, make_settings
from tests.helpers_multi import init_data, tg_user

ORIGIN = "https://studio.example"


# ---- the validator itself ------------------------------------------------------------------------------
def ok(data, **kw):
    return validate_init_data(data, BOT_TOKEN, max_age_seconds=3600, **kw)


def test_valid_init_data_yields_the_signed_identity():
    ident = ok(init_data(tg_user(4242, "Grace", allows_write_to_pm=True)))
    assert ident.id == 4242 and ident.first_name == "Grace" and ident.username == "grace4242" and ident.allows_write_to_pm is True


def code(data, **kw):
    with pytest.raises(InitDataError) as e:
        validate_init_data(data, kw.pop("token", BOT_TOKEN), max_age_seconds=kw.pop("max_age", 3600), **kw)
    return e.value.code


def test_invalid_signature():
    assert code(init_data(tg_user(1), bad_hash="0" * 64)) == "invalid_signature"


def test_signed_with_another_bot_token_is_rejected():
    assert code(init_data(tg_user(1), bot_token="999:someone-elses-bot-token-xxxxxxxxxx")) == "invalid_signature"


def test_manipulated_user_data_is_rejected():
    qs = dict(parse_qsl(init_data(tg_user(1, "Mallory"))))
    qs["user"] = qs["user"].replace('"id":1', '"id":2')                   # edit the id after signing
    assert code(urlencode(qs)) == "invalid_signature"
    qs = dict(parse_qsl(init_data(tg_user(1))))
    qs["query_id"] = "tampered"
    assert code(urlencode(qs)) == "invalid_signature"


def test_an_extra_unsigned_field_is_rejected():
    assert code(init_data(tg_user(1)) + "&is_admin=1") == "invalid_signature"


def test_expired_auth_date():
    assert code(init_data(tg_user(1), auth_date=int(time.time()) - 7200)) == "expired_init_data"
    assert code(init_data(tg_user(1), auth_date=int(time.time()) - 100), max_age=60) == "expired_init_data"


def test_auth_date_in_the_future_is_rejected():
    assert code(init_data(tg_user(1), auth_date=int(time.time()) + 3600)) == "malformed_init_data"


def test_just_inside_the_window_is_accepted():
    assert ok(init_data(tg_user(1), auth_date=int(time.time()) - 3500)).id == 1


def test_missing_hash():
    assert code(init_data(tg_user(1), drop=("hash",))) == "missing_hash"


@pytest.mark.parametrize("bad", ["", "   ", "not a query string", "a=1&a=2&hash=" + "0" * 64, "user=%7Bbroken&hash=" + "0" * 64, "x" * 9000])
def test_malformed_init_data(bad):
    assert code(bad) in ("malformed_init_data", "missing_hash", "invalid_signature")


def test_duplicate_keys_are_refused():
    assert code(init_data(tg_user(1)) + "&auth_date=1") == "malformed_init_data"


@pytest.mark.parametrize("user", [None, {"first_name": "NoId"}, {"id": "7"}, {"id": 0}, {"id": -5}, {"id": True}, [1, 2]])
def test_signed_but_unusable_user_is_rejected(user):
    assert code(init_data(user)) == "malformed_init_data"


def test_missing_bot_token():
    with pytest.raises(TelegramNotConfigured):
        validate_init_data(init_data(tg_user(1)), "", max_age_seconds=3600)


# ---- endpoints in a production-configured app (HTTPS) -----------------------------------------------------------------
@pytest.fixture
def prod(make_client, tmp_path):
    def _make(**kw):
        st = make_settings(tmp_path, configured=False, app_env="production", telegram_bot_token=BOT_TOKEN, cors_origins=ORIGIN, **kw)
        return make_client(settings=st, login=False, base_url=ORIGIN)
    return _make


def login(tc, data=None):
    return tc.post("/api/auth/telegram", json={"init_data": data or init_data(tg_user(77, "Lin"))}, headers={"Origin": ORIGIN})


def test_login_sets_a_secure_httponly_host_cookie_and_returns_no_token_in_the_body(prod):
    tc = prod()
    r = login(tc)
    assert r.status_code == 200 and r.json()["user"]["provider"] == "telegram" and r.json()["credential"]["status"] == "not_connected"
    sc = r.headers["set-cookie"]
    assert sc.startswith("__Host-studio_session=") and "HttpOnly" in sc and "Secure" in sc and "SameSite=lax" in sc and "Path=/" in sc and "Domain" not in sc
    token = sc.split(";")[0].split("=", 1)[1]
    assert token not in r.text and r.headers["cache-control"] == "no-store"
    assert BOT_TOKEN not in r.text


def test_the_user_id_comes_only_from_signed_data_never_from_the_request(prod):
    tc = prod()
    r = tc.post("/api/auth/telegram", json={"init_data": init_data(tg_user(500, "Real")), "telegram_id": 1, "user": {"id": 1}}, headers={"Origin": ORIGIN})
    assert r.status_code == 200
    me = tc.get("/api/auth/session").json()["user"]
    assert me["telegram_username"] == "real500"


@pytest.mark.parametrize("make_bad,expected", [
    (lambda: init_data(tg_user(1), bad_hash="f" * 64), "invalid_signature"),
    (lambda: init_data(tg_user(1), drop=("hash",)), "missing_hash"),
    (lambda: init_data(tg_user(1), auth_date=int(time.time()) - 99999), "expired_init_data"),
    (lambda: "garbage", "malformed_init_data"),
])
def test_bad_init_data_is_refused_with_401_and_no_session(prod, make_bad, expected):
    tc = prod()
    r = login(tc, make_bad())
    assert r.status_code == 401 and r.json()["error"]["code"] == expected and "set-cookie" not in r.headers
    assert tc.get("/api/auth/session").status_code == 401


def test_missing_bot_token_means_no_sign_in_but_the_app_still_runs(make_client, tmp_path):
    st = make_settings(tmp_path, configured=False, app_env="production", telegram_bot_token="", cors_origins=ORIGIN)
    tc = make_client(settings=st, login=False, base_url=ORIGIN)
    r = login(tc)
    assert r.status_code == 503 and r.json()["error"]["code"] == "telegram_not_configured"
    assert tc.get("/api/health").status_code == 200
    assert tc.get("/api/auth/config").json() == {"telegram": False, "dev": False, "production": True, "bot_username": None}


def test_development_sign_in_does_not_exist_in_production(prod):
    tc = prod()
    r = tc.post("/api/auth/dev", json={}, headers={"Origin": ORIGIN})
    assert r.status_code == 404
    r = tc.post("/api/auth/dev", json={"handle": "owner"}, headers={"Origin": ORIGIN})
    assert r.status_code == 404 and "set-cookie" not in r.headers
    assert tc.get("/api/auth/config").json()["dev"] is False


def test_production_refuses_to_start_with_dev_auth_forced_on(tmp_path):
    with pytest.raises(RuntimeError, match="DEV_AUTH_ENABLED"):
        create_app(make_settings(tmp_path, app_env="production", dev_auth_enabled=True))


@pytest.mark.parametrize("kw,needle", [
    (dict(app_secret=""), "APP_SECRET"),
    (dict(api_key_encryption_secret=""), "API_KEY_ENCRYPTION_SECRET"),
    (dict(app_secret="short"), "APP_SECRET"),
    (dict(allow_insecure_crynux_urls=True), "ALLOW_INSECURE_CRYNUX_URLS"),
    (dict(cors_origins="*"), "CORS_ORIGINS"),
    (dict(session_cookie_secure=False), "SESSION_COOKIE_SECURE"),
])
def test_production_refuses_weak_or_missing_configuration(tmp_path, kw, needle):
    with pytest.raises(RuntimeError, match=needle):
        create_app(make_settings(tmp_path, app_env="production", **kw))


def test_production_app_secret_and_encryption_secret_must_differ(tmp_path):
    same = "the-very-same-secret-value-0123456789-abcdef"
    with pytest.raises(RuntimeError, match="different"):
        create_app(make_settings(tmp_path, app_env="production", app_secret=same, api_key_encryption_secret=same))


def test_development_generates_local_secrets_but_production_never_does(tmp_path):
    from app.config import Settings
    st = Settings(_env_file=None, data_dir=tmp_path / "d")
    create_app(st).router                                              # starts fine in development without any secrets
    assert (tmp_path / "d" / ".dev-secrets.json").exists() and len(st.app_secret.get_secret_value()) >= 32
    with pytest.raises(RuntimeError):
        create_app(Settings(_env_file=None, data_dir=tmp_path / "p", app_env="production"))


# ---- sessions, CSRF, origin, logout -----------------------------------------------------------------------------------------
def test_unauthenticated_requests_are_refused(prod):
    tc = prod()
    for path in ("/api/generations", "/api/models", "/api/settings", "/api/prompts", "/api/config/status", "/api/credits", "/api/auth/session"):
        assert tc.get(path).status_code == 401, path
    assert tc.get("/api/health").status_code == 200


def test_state_changing_requests_need_the_csrf_token(prod):
    tc = prod()
    csrf = login(tc).json()["csrf_token"]
    r = tc.put("/api/settings", json={"queue_timeout": 100}, headers={"Origin": ORIGIN})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    r = tc.put("/api/settings", json={"queue_timeout": 100}, headers={"Origin": ORIGIN, "X-CSRF-Token": "0" * 64})
    assert r.status_code == 403
    r = tc.put("/api/settings", json={"queue_timeout": 100}, headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
    assert r.status_code == 200 and r.json()["queue_timeout"] == 100
    assert tc.get("/api/settings").status_code == 200                       # reads need no token


def test_requests_from_a_foreign_origin_are_refused_even_with_a_valid_token(prod):
    tc = prod()
    csrf = login(tc).json()["csrf_token"]
    r = tc.put("/api/settings", json={"queue_timeout": 5}, headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf})
    assert r.status_code == 403 and r.json()["error"]["code"] == "origin_not_allowed"
    assert tc.put("/api/settings", json={"queue_timeout": 5}, headers={"Origin": "null", "X-CSRF-Token": csrf}).status_code == 403
    r = tc.post("/api/auth/telegram", json={"init_data": init_data(tg_user(9))}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_one_users_csrf_token_does_not_work_for_another_session(prod):
    a, b = prod(), None
    csrf_a = login(a, init_data(tg_user(1, "A"))).json()["csrf_token"]
    a.cookies.clear()
    csrf_b = login(a, init_data(tg_user(2, "B"))).json()["csrf_token"]
    r = a.put("/api/settings", json={"queue_timeout": 9}, headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a})
    assert r.status_code == 403 and csrf_a != csrf_b


def test_logout_revokes_the_session_server_side(prod):
    tc = prod()
    csrf = login(tc).json()["csrf_token"]
    stolen = dict(tc.cookies)
    assert tc.post("/api/auth/logout", headers={"Origin": ORIGIN}).status_code == 403          # needs the token too
    r = tc.post("/api/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
    assert r.status_code == 204 and "Max-Age=0" in r.headers["set-cookie"]
    tc.cookies.clear(); tc.cookies.update(stolen)                                               # replaying the old cookie must fail
    assert tc.get("/api/auth/session").status_code == 401


def test_sessions_expire(prod):
    tc = prod(session_ttl_seconds=1)
    login(tc)
    assert tc.get("/api/auth/session").status_code == 200
    time.sleep(1.2)
    assert tc.get("/api/auth/session").status_code == 401


def test_a_forged_or_garbage_cookie_is_not_a_session(prod):
    tc = prod()
    for value in ("", "x", "A" * 300, "00" * 32):
        tc.cookies.clear(); tc.cookies.set("__Host-studio_session", value)
        assert tc.get("/api/auth/session").status_code == 401


def test_session_tokens_are_not_stored_in_the_database(prod, tmp_path):
    tc = prod()
    login(tc)
    token = tc.cookies.get("__Host-studio_session")
    from tests.test_credentials_security import all_bytes
    assert token and token.encode() not in all_bytes(tmp_path / "data")


def test_samesite_none_forces_secure(make_client, tmp_path):
    st = make_settings(tmp_path, session_cookie_samesite="none", session_cookie_secure=False)
    tc = make_client(settings=st, login=False)
    r = tc.post("/api/auth/dev", json={})
    assert "Secure" in r.headers["set-cookie"] and "SameSite=none" in r.headers["set-cookie"]


def test_credential_responses_are_not_cacheable_and_have_security_headers(prod):
    tc = prod()
    login(tc)
    r = tc.get("/api/credentials")
    assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff" and "frame-ancestors" in r.headers["content-security-policy"]


def test_the_bot_token_never_appears_in_any_response(prod):
    tc = prod()
    login(tc)
    body = "".join(tc.get(p).text for p in ("/api/auth/config", "/api/auth/session", "/api/config/status", "/api/health/ready", "/api/settings"))
    assert BOT_TOKEN not in body and BOT_TOKEN.split(":")[1] not in body


def test_health_endpoints(prod):
    tc = prod()
    assert tc.get("/api/health").json() == {"status": "ok"}
    r = tc.get("/api/health/ready").json()
    assert r["status"] == "ready" and r["checks"]["database"] == "ok" and r["checks"]["data_dir"] == "ok" and r["checks"]["telegram_auth"] == "configured"
