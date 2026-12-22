import asyncio
import io

import pytest

from tests.conftest import BASE, BOT_TOKEN, png_of_size
from tests.helpers_multi import Actor, TelegramFake, combined_handler

SECRET = "webhook-secret-for-tests-0123456789"
APP_URL = "https://studio.example/miniapp.html"
KEY_A = "key-of-alice-AAAAAAAAAAAA"
HDR = {"X-Telegram-Bot-Api-Secret-Token": SECRET}


@pytest.fixture
def rig(make_client, fake):
    tg = TelegramFake()
    fake.valid_keys = {KEY_A}
    tc = make_client(configured=False, login=False, handler=combined_handler(fake, tg), telegram_bot_token=BOT_TOKEN,
                     telegram_webhook_secret=SECRET, telegram_mini_app_url=APP_URL, cors_origins="http://testserver")
    return tc, tg, fake


def update(uid, text, uid_chat=None, message_id=1, **extra):
    return {"update_id": message_id + uid * 1000, "message": {"message_id": message_id, "text": text, "from": {"id": uid, "first_name": f"U{uid}"},
                                                              "chat": {"id": uid_chat or uid, "type": "private"}, **extra}}


def send(tc, upd, headers=HDR):
    return tc.post("/api/telegram/webhook", json=upd, headers=headers)


def run(tc, coro_fn):
    """Run an async method of the app's notifier on the app's own loop."""
    return tc.portal.call(coro_fn)


# ---- webhook authenticity ------------------------------------------------------------------------------------------------
def test_webhook_requires_the_secret_token(rig):
    tc, tg, _ = rig
    assert send(tc, update(1, "/start"), headers={}).status_code == 403
    assert send(tc, update(1, "/start"), headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 403
    assert tg.calls == []
    assert send(tc, update(1, "/start")).status_code == 200 and tg.calls


def test_webhook_is_disabled_without_bot_or_secret(make_client):
    tc = make_client(configured=False, login=False)                                        # no bot token at all
    assert send(tc, update(1, "/start"), headers=HDR).status_code == 404
    tc2 = make_client(configured=False, login=False, telegram_bot_token=BOT_TOKEN)         # token but no webhook secret
    assert send(tc2, update(1, "/start"), headers={"X-Telegram-Bot-Api-Secret-Token": ""}).status_code == 404


# ---- commands ----------------------------------------------------------------------------------------------------------------------
def test_start_welcomes_creates_the_user_and_offers_the_mini_app_button(rig):
    tc, tg, _ = rig
    send(tc, update(10, "/start"))
    msg = tg.of("sendMessage")[0]
    assert msg["chat_id"] == 10 and "connect your own Crynux API key" in msg["text"]
    assert msg["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"] == APP_URL
    user = tc.app.state.ctx.users.by_telegram_id(10)
    assert user and user.telegram_chat_id == 10


def test_help_studio_setkey_changekey(rig):
    tc, tg, _ = rig
    for cmd in ("/help", "/studio", "/setkey", "/changekey"):
        send(tc, update(11, cmd, message_id=hash(cmd) % 1000))
    texts = tg.texts()
    assert "/history" in texts[0] and "Open the Creator Studio" in texts[1]
    assert "Settings" in texts[2] and "Never send your Crynux API key" in texts[2] and "replace" in texts[3]


def test_removekey_needs_confirmation_and_only_removes_the_senders_key(rig):
    tc, tg, fake = rig
    a, b = Actor(tc, "A").login_telegram(21), Actor(tc, "B").login_telegram(22)
    fake.valid_keys = {KEY_A, "key-of-bob-BBBBBBBBBBBBBB"}
    for actor, key in ((a, KEY_A), (b, "key-of-bob-BBBBBBBBBBBBBB")):
        assert actor.put("/api/credentials", json={"api_key": key, "base_url": BASE}).status_code == 200
    send(tc, update(21, "/removekey"))
    assert tg.of("sendMessage")[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "rmkey:yes"
    assert a.get("/api/credentials").json()["connected"] is True                      # nothing removed yet
    cb = {"update_id": 999, "callback_query": {"id": "cb1", "from": {"id": 21}, "data": "rmkey:yes", "message": {"message_id": 5, "chat": {"id": 21, "type": "private"}}}}
    send(tc, cb)
    assert a.get("/api/credentials").json()["status"] == "not_connected" and b.get("/api/credentials").json()["connected"] is True
    forged = {"update_id": 1000, "callback_query": {"id": "cb2", "from": {"id": 21}, "data": "rmkey:yes", "message": {"message_id": 5, "chat": {"id": 22, "type": "private"}}}}
    send(tc, forged)                                                                  # sender and chat differ: ignored
    assert b.get("/api/credentials").json()["connected"] is True


def test_history_shows_only_the_senders_creations(rig):
    tc, tg, fake = rig
    a, b = Actor(tc, "A").login_telegram(31), Actor(tc, "B").login_telegram(32)
    a.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    a.post("/api/generations/images", json={"prompt": "alices-secret-prompt", "model": "m"})
    send(tc, update(32, "/history"))
    assert "no creations" in tg.texts()[-1] and "alices-secret-prompt" not in str(tg.calls)
    send(tc, update(31, "/history", message_id=2))
    assert "alices-secret-prompt" in tg.texts()[-1]


def test_a_pasted_secret_is_deleted_and_never_stored_or_echoed(rig):
    tc, tg, _ = rig
    leaked = "sk-crynux-THIS-IS-A-PASTED-KEY-1234567890"
    send(tc, update(41, leaked, message_id=77))
    assert tg.of("deleteMessage") == [{"chat_id": 41, "message_id": 77}]
    assert leaked not in str(tg.calls) and "Never send your Crynux API key" in tg.texts()[-1]
    assert tc.app.state.ctx.creds.status(tc.app.state.ctx.users.by_telegram_id(41).id)["status"] == "not_connected"


def test_group_chats_and_bots_are_ignored(rig):
    tc, tg, _ = rig
    send(tc, {"update_id": 5, "message": {"message_id": 1, "text": "/start", "from": {"id": 51}, "chat": {"id": -100, "type": "group"}}})
    send(tc, {"update_id": 6, "message": {"message_id": 1, "text": "/start", "from": {"id": 52, "is_bot": True}, "chat": {"id": 52, "type": "private"}}})
    assert tg.calls == [] and tc.app.state.ctx.users.by_telegram_id(51) is None


def test_duplicate_updates_are_processed_once(rig):
    tc, tg, _ = rig
    upd = update(61, "/help")
    send(tc, upd); send(tc, upd)
    assert len(tg.of("sendMessage")) == 1


def test_webhook_always_answers_200_even_if_telegram_is_failing(rig):
    tc, tg, _ = rig
    tg.script = [(500, {"ok": False, "description": "boom"})]
    assert send(tc, update(71, "/help")).status_code == 200


# ---- notifications -------------------------------------------------------------------------------------------------------------------
def deliver(tc):
    return tc.portal.call(tc.app.state.ctx.notifier.process_due)


def complete_job(actor, fake, **body):
    import time
    gid = actor.post("/api/generations/images", json={"prompt": "p", "model": "m", **body}).json()["id"]
    for _ in range(300):
        g = actor.get(f"/api/generations/{gid}").json()
        if g["status"] in ("completed", "failed"):
            return g
        time.sleep(0.03)
    raise AssertionError


def notif_rows(tc):
    import sqlite3
    con = sqlite3.connect(tc.app.state.ctx.settings.data_dir / "studio.db")
    return con.execute("select event, status, attempts from notifications order by created_at, event").fetchall()


def test_started_completed_and_failed_notifications_go_to_the_owner_only(rig):
    tc, tg, fake = rig
    a, b = Actor(tc, "A").login_telegram(81), Actor(tc, "B").login_telegram(82)
    a.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    g = complete_job(a, fake)
    assert g["status"] == "completed"
    deliver(tc)
    assert sorted(e for e, _, _ in notif_rows(tc)) == ["completed", "started"]
    assert {int(c["chat_id"]) for m, c in tg.calls if "chat_id" in c} == {81}                  # nothing for Bob
    assert any("being generated" in t for t in tg.texts()) and any("is ready" in t for t in tg.texts())
    assert len(tg.of("sendPhoto")) == 1
    fake.valid_keys = set()
    g = complete_job(a, fake)
    assert g["status"] == "failed"
    deliver(tc)
    assert any("could not be generated" in t for t in tg.texts()) and not any(str(KEY_A) in t for t in tg.texts())


def test_each_event_is_notified_once_even_if_the_hook_fires_twice(rig):
    tc, tg, fake = rig
    a = Actor(tc, "A").login_telegram(91)
    a.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    g = complete_job(a, fake)
    ctx = tc.app.state.ctx
    ctx.notifier.enqueue(g["id"], "completed"); ctx.notifier.enqueue(g["id"], "completed")
    deliver(tc); deliver(tc)
    assert sorted(e for e, _, _ in notif_rows(tc)) == ["completed", "started"]
    assert len(tg.of("sendPhoto")) == 1 and sum("is ready" in t for t in tg.texts()) == 1


def test_a_rate_limited_send_is_retried_later_and_succeeds(rig):
    tc, tg, fake = rig
    a = Actor(tc, "A").login_telegram(101)
    a.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    tg.script = [(429, {"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 0}})] * 1
    complete_job(a, fake)
    deliver(tc)
    rows = dict((e, (s, n)) for e, s, n in notif_rows(tc))
    assert any(s == "pending" and n == 1 for s, n in rows.values())
    ctx = tc.app.state.ctx
    from sqlalchemy import update as upd
    from app.models import Notification, utcnow
    with ctx.sessions() as s:
        s.execute(upd(Notification).values(next_attempt_at=utcnow())); s.commit()
    deliver(tc)
    assert all(s == "sent" for s, _ in dict((e, (s, n)) for e, s, n in notif_rows(tc)).values())


def test_a_user_who_blocked_the_bot_is_marked_and_not_retried(rig):
    tc, tg, fake = rig
    a = Actor(tc, "A").login_telegram(111)
    a.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    tg.script = [(403, {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"})] * 3
    complete_job(a, fake)
    deliver(tc); deliver(tc)
    statuses = [s for _, s, _ in notif_rows(tc)]
    assert "failed" in statuses and "pending" not in statuses
    assert tc.app.state.ctx.users.by_telegram_id(111).telegram_can_write == 0
    before = len(tg.calls)
    complete_job(a, fake); deliver(tc)
    assert len(tg.calls) == before                                                       # no further attempts to message a blocking user


def test_users_without_telegram_and_users_who_opt_out_get_nothing(rig):
    tc, tg, fake = rig
    web = Actor(tc, "Web").login_dev("webonly")
    web.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    complete_job(web, fake); deliver(tc)
    assert notif_rows(tc) == [] and tg.calls == []
    a = Actor(tc, "A").login_telegram(121)
    a.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    assert a.put("/api/settings", json={"telegram_notifications": False}).json()["telegram_notifications"] is False
    complete_job(a, fake); deliver(tc)
    assert notif_rows(tc) == [] and tg.calls == []


def test_cancelled_jobs_send_no_failure_message(rig):
    tc, tg, fake = rig
    fake.polls_until_done = 10_000
    a = Actor(tc, "A").login_telegram(131)
    a.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    import time
    gid = a.post("/api/generations/images", json={"prompt": "p", "model": "m"}).json()["id"]
    for _ in range(200):
        if a.get(f"/api/generations/{gid}").json()["crynux_task_id"]:
            break
        time.sleep(0.02)
    a.post(f"/api/generations/{gid}/cancel"); deliver(tc)
    assert "failed" not in [e for e, _, _ in notif_rows(tc)] and not any("could not be generated" in t for t in tg.texts())


def test_notification_sending_never_blocks_or_breaks_the_job(rig):
    tc, tg, fake = rig
    tg.script = [(500, {"ok": False, "description": "telegram is down"})] * 10
    a = Actor(tc, "A").login_telegram(141)
    a.put("/api/credentials", json={"api_key": KEY_A, "base_url": BASE})
    assert complete_job(a, fake)["status"] == "completed"                                 # delivery happens later, off the job path


def test_the_bot_token_never_appears_in_logs_or_errors(rig, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    tc, tg, _ = rig
    tg.script = [(401, {"ok": False, "error_code": 401, "description": f"Unauthorized {BOT_TOKEN}"})]
    send(tc, update(151, "/help"))
    assert BOT_TOKEN not in caplog.text and BOT_TOKEN.split(":")[1] not in caplog.text
