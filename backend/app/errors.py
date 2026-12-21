from __future__ import annotations

import logging
import re
from typing import Any


class ValidationProblem(ValueError):
    """A deliberate, user-fixable validation failure raised by the studio itself."""

    def __init__(self, message: str, *, field: str | None = None, hint: str | None = None, code: str = "invalid_request", details: dict | None = None):
        super().__init__(message)
        self.message, self.field, self.hint, self.code, self.details = message, field, hint, code, details


class StudioHTTPError(Exception):
    """An HTTP error the studio's own API returns deliberately (for example an oversized upload)."""

    def __init__(self, status: int, code: str, message: str, *, category: str = "validation_error", hint: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.category, self.hint, self.details = status, code, message, category, hint, details


CATEGORY_FOR = {
    "invalid_request": "validation_error", "model_unavailable": "validation_error", "too_large": "validation_error",
    "network": "network_error", "timeout": "timeout", "not_configured": "configuration_error",
}


class CrynuxError(Exception):
    """A failure talking to Crynux, with the upstream status, message and response details preserved."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        detail: Any = None,           # kept for older callers
        category: str | None = None,
        upstream: str | None = None,
        details: dict | None = None,
        hint: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.upstream = upstream if upstream is not None else (str(detail) if detail else None)
        self.details = details
        self.hint = hint
        self.category = category or CATEGORY_FOR.get(code, "api_error")

    @property
    def detail(self):
        return self.upstream

    def for_operation(self, operation: str) -> str:
        """Message for a job: Crynux's own validation text is shown as '<Operation> failed: <text>'."""
        if self.code == "invalid_request" and self.upstream:
            return f"{operation} failed: {self.upstream}"
        return self.message

    def to_dict(self) -> dict:
        return {
            "code": self.code, "category": self.category, "message": self.message, "upstream_status": self.status_code,
            "upstream_message": self.upstream, "details": self.details, "hint": self.hint, "retryable": self.retryable,
        }


_TOKEN_PATH = re.compile(r"(/api/)([^/\s]{5,})")
_BEARER = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/=]{6,}")
_BOT_PATH = re.compile(r"(?i)(/bot)\d{3,}:[A-Za-z0-9_\-]{10,}")           # Telegram Bot API URLs embed the bot token
_JSON_SECRET = re.compile(r"""(?i)(["']?(?:api[_-]?key|init[_-]?data|bot[_-]?token|authorization)["']?\s*[:=]\s*["']?)[^"'\s,}&]{4,}""")


def scrub(text: str, secrets: list[str] | None = None) -> str:
    """Remove API keys, bearer tokens and the endpoint token from text that may reach logs or the UI."""
    for s in secrets or []:
        if s and len(s) >= 4:
            text = text.replace(s, "***")
    text = _BEARER.sub(r"\1***", text)
    text = _BOT_PATH.sub(r"\1***", text)
    text = _JSON_SECRET.sub(r"\1***", text)
    return _TOKEN_PATH.sub(lambda m: m.group(1) + m.group(2)[:4] + "***", text)


BYOK_HINTS = {
    "auth": "Your Crynux API key was rejected. Open Settings, replace your key, then use Test connection.",
    "not_found": "Check that your Base URL is your project's Base URL (https://api.crynux-as.xyz/api/<endpoint_token>/v1). You can replace it in Settings.",
    "network": "Check your internet connection, then retry.",
    "not_configured": "Connect your own Crynux API key in Settings, then try again.",
}


def hint_for(code: str, upstream: str | None, status: int | None = None, retry_after: str | None = None, byok: bool = False) -> str | None:
    up = upstream or ""
    if byok and code in BYOK_HINTS:
        return BYOK_HINTS[code]
    if code == "auth":
        return "Check CRYNUX_API_KEY and CRYNUX_BASE_URL in .env, restart the backend, then use Settings, Test connection."
    if code == "credits":
        return "Add credits to your Crynux account, then retry."
    if code == "rate_limit":
        return "Wait a moment, then retry." + (f" Crynux asked for {retry_after} s." if retry_after else "")
    if code == "model_unavailable":
        if "huggingface model not found" in up.lower():       # the id is not a Hugging Face repo: a fresh catalog cannot change that
            return "Crynux found no Hugging Face repository with this model id, so refreshing the model list will not help. Choose a model Crynux supports, or check the id."
        return "Choose a different model, or refresh the model list in Settings."
    if code == "not_found":
        return "Check that CRYNUX_BASE_URL is your project's Base URL (https://api.crynux-as.xyz/api/<endpoint_token>/v1)."
    if code == "network":
        return "Check your internet connection and CRYNUX_BASE_URL, then retry."
    if code == "timeout":
        return "The request may still have reached Crynux. Check Generation History before retrying so you are not charged twice."
    if code == "server":
        return "This is a problem on the Crynux side. Retry in a few minutes."
    if code == "bad_response":
        return "Crynux returned something the studio does not understand. Open the technical details and report them if it persists."
    if code == "not_configured":
        return "Set CRYNUX_API_KEY and CRYNUX_BASE_URL in .env and restart the backend."
    if code == "invalid_request":
        m = re.search(r"divisible by (\d+)", up) or re.search(r"multiple of (\d+)", up)
        if m:
            return f"Change the width and height to multiples of {m.group(1)} (the Format settings allow custom sizes)."
        return "Change the setting named in the message and try again."
    return None


SECRETS: dict[str, None] = {}      # insertion ordered, bounded: every user's key is registered when it is used
MAX_SECRETS = 4096


def register_secret(value: str) -> None:
    """Remember a secret so it is redacted from every log record and error text."""
    if value and len(value) >= 4:
        SECRETS.pop(value, None)
        SECRETS[value] = None
        while len(SECRETS) > MAX_SECRETS:
            SECRETS.pop(next(iter(SECRETS)), None)


class ScrubFilter(logging.Filter):
    """Redacts API keys, bearer tokens and the endpoint token from log records, at any log level."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = scrub(record.getMessage(), list(SECRETS))
            record.args = None
        except Exception:        # never let logging hygiene break logging
            pass
        return True
