from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl

MAX_INIT_DATA_BYTES = 8192
MAX_FUTURE_SKEW_SECONDS = 300
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class InitDataError(Exception):
    """Rejected initData. `code` is stable and safe to show; `message` never contains the data itself."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class TelegramNotConfigured(InitDataError):
    def __init__(self):
        super().__init__("telegram_not_configured", "Telegram sign-in is not configured on this server (the bot token is missing).")


@dataclass(frozen=True)
class TelegramIdentity:
    id: int
    auth_date: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    language_code: str | None = None
    allows_write_to_pm: bool | None = None

    @property
    def display_name(self) -> str | None:
        name = " ".join(p for p in (self.first_name, self.last_name) if p).strip()
        return name or self.username


def compute_hash(fields: dict[str, str], bot_token: str) -> str:
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields) if k != "hash")
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()


def validate_init_data(init_data: str, bot_token: str, *, max_age_seconds: int, now: float | None = None) -> TelegramIdentity:
    if not bot_token:
        raise TelegramNotConfigured()
    if not isinstance(init_data, str) or not init_data.strip():
        raise InitDataError("malformed_init_data", "The Telegram sign-in data is empty.")
    if len(init_data.encode("utf-8")) > MAX_INIT_DATA_BYTES:
        raise InitDataError("malformed_init_data", "The Telegram sign-in data is too large.")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True, max_num_fields=64)
    except ValueError:
        raise InitDataError("malformed_init_data", "The Telegram sign-in data is malformed.") from None
    fields: dict[str, str] = {}
    for key, value in pairs:
        if key in fields:                                   # a repeated key is a manipulation attempt
            raise InitDataError("malformed_init_data", "The Telegram sign-in data is malformed.")
        fields[key] = value
    received = fields.get("hash")
    if received is None:
        raise InitDataError("missing_hash", "The Telegram sign-in data has no signature.")
    if not _HEX64.match(received):
        raise InitDataError("invalid_signature", "The Telegram sign-in signature is not valid.")
    if not hmac.compare_digest(received, compute_hash(fields, bot_token)):
        raise InitDataError("invalid_signature", "The Telegram sign-in signature is not valid.")

    # Signature is genuine from here on. Now freshness and shape.
    try:
        auth_date = int(fields["auth_date"])
    except (KeyError, ValueError):
        raise InitDataError("malformed_init_data", "The Telegram sign-in data has no valid auth_date.") from None
    age = (time.time() if now is None else now) - auth_date
    if age > max_age_seconds:
        raise InitDataError("expired_init_data", "The Telegram sign-in has expired. Close the Mini App and open it again.")
    if age < -MAX_FUTURE_SKEW_SECONDS:
        raise InitDataError("malformed_init_data", "The Telegram sign-in data has an invalid auth_date.")
    try:
        user = json.loads(fields.get("user", ""))
    except ValueError:
        raise InitDataError("malformed_init_data", "The Telegram sign-in data has no valid user.") from None
    uid = user.get("id") if isinstance(user, dict) else None
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        raise InitDataError("malformed_init_data", "The Telegram sign-in data has no valid user id.")

    def text(name: str) -> str | None:
        v = user.get(name)
        return v[:200] if isinstance(v, str) and v else None

    pm = user.get("allows_write_to_pm")
    return TelegramIdentity(
        id=uid, auth_date=auth_date, username=text("username"), first_name=text("first_name"),
        last_name=text("last_name"), language_code=text("language_code"),
        allows_write_to_pm=pm if isinstance(pm, bool) else None,
    )
