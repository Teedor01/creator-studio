from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LEN = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    # ---- environment and application secrets ---------------------------------------------
    app_env: str = "development"                       # development | production
    app_secret: SecretStr = SecretStr("")              # signs CSRF tokens
    api_key_encryption_secret: SecretStr = SecretStr("")   # AES-256-GCM key material for stored Crynux credentials
    api_key_encryption_secret_previous: SecretStr = SecretStr("")  # comma separated old secrets, decrypt-only (rotation)

    # ---- Crynux ------------------------------------------------------------------------
    crynux_api_key: SecretStr = SecretStr("")          # DEVELOPMENT ONLY: seeds the local owner's credential
    crynux_base_url: str = ""                          # DEVELOPMENT ONLY: see above
    crynux_allowed_hosts: str = "api.crynux-as.xyz"    # hosts a user-supplied Base URL may point at
    allow_insecure_crynux_urls: bool | None = None     # http / loopback Base URLs. Default: on in development, never in production
    task_version: str = "3.8.0"
    default_queue_timeout: int = 3600
    request_timeout: float = 120.0
    download_timeout: float = 300.0
    poll_interval: float = 5.0
    poll_max_interval: float = 15.0
    job_max_seconds: int = 14400
    max_upload_mb: int = 50
    max_concurrent_submits: int = 4
    poll_max_consecutive_errors: int = 12
    catalog_ttl_seconds: int = 300
    retry_base_seconds: float = 1.0

    # ---- authentication and sessions -------------------------------------------------------
    dev_auth_enabled: bool | None = None               # default: on in development, forced off in production
    session_ttl_seconds: int = 12 * 3600
    session_cookie_samesite: str = "lax"               # lax | strict | none (none is needed for Telegram Web iframes)
    session_cookie_secure: bool | None = None          # default: on in production, off in development
    key_connect_per_minute: int = 6                    # API key submissions per user per minute
    owner_telegram_id: int | None = None               # Telegram user allowed to claim the pre-existing single-owner data

    # ---- Telegram ------------------------------------------------------------------------
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_bot_username: str = ""
    telegram_mini_app_url: str = ""
    telegram_webhook_secret: SecretStr = SecretStr("")
    telegram_auth_max_age_seconds: int = 3600
    telegram_api_base: str = "https://api.telegram.org"
    telegram_notify_max_attempts: int = 6

    # ---- storage, serving, logging ------------------------------------------------------------
    data_dir: Path = Path("./data")
    database_url: str = ""
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    frontend_dist: Path | None = None
    log_level: str = "INFO"

    # ---- derived ----------------------------------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in ("production", "prod")

    @property
    def dev_auth_allowed(self) -> bool:
        if self.is_production:
            return False
        return True if self.dev_auth_enabled is None else self.dev_auth_enabled

    @property
    def insecure_urls_allowed(self) -> bool:
        if self.is_production:
            return False
        return True if self.allow_insecure_crynux_urls is None else self.allow_insecure_crynux_urls

    @property
    def cookie_secure(self) -> bool:
        if self.is_production or self.session_cookie_samesite.lower() == "none":
            return True
        return bool(self.session_cookie_secure)

    @property
    def cookie_samesite(self) -> str:
        v = self.session_cookie_samesite.strip().lower()
        return v if v in ("lax", "strict", "none") else "lax"

    @property
    def cookie_name(self) -> str:
        return "__Host-studio_session" if self.cookie_secure else "studio_session"

    @property
    def bot_token(self) -> str:
        return self.telegram_bot_token.get_secret_value().strip()

    @property
    def telegram_configured(self) -> bool:
        return bool(self.bot_token)

    @property
    def webhook_secret(self) -> str:
        return self.telegram_webhook_secret.get_secret_value().strip()

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.data_dir / 'studio.db').resolve()}"

    @property
    def origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip() and o.strip() != "*"]

    @property
    def allowed_hosts(self) -> set[str]:
        return {h.strip().lower() for h in self.crynux_allowed_hosts.split(",") if h.strip()}

    @property
    def legacy_seed(self) -> tuple[str, str] | None:
        """(api_key, base_url) from the environment, for the development-only local owner seed."""
        key, url = self.crynux_api_key.get_secret_value().strip(), self.crynux_base_url.strip().rstrip("/")
        if self.is_production or not (key and url):
            return None
        return key, url

    def production_errors(self) -> list[str]:
        """Problems that make a production start unsafe. A non-empty list stops the application."""
        if not self.is_production:
            return []
        out: list[str] = []
        app_s, enc_s = self.app_secret.get_secret_value(), self.api_key_encryption_secret.get_secret_value()
        if len(app_s) < MIN_SECRET_LEN:
            out.append(f"APP_SECRET must be set to a random value of at least {MIN_SECRET_LEN} characters.")
        if len(enc_s) < MIN_SECRET_LEN:
            out.append(f"API_KEY_ENCRYPTION_SECRET must be set to a random value of at least {MIN_SECRET_LEN} characters.")
        if app_s and app_s == enc_s:
            out.append("APP_SECRET and API_KEY_ENCRYPTION_SECRET must be different values.")
        if self.dev_auth_enabled:
            out.append("DEV_AUTH_ENABLED must not be true in production.")
        if self.allow_insecure_crynux_urls:
            out.append("ALLOW_INSECURE_CRYNUX_URLS must not be true in production.")
        if "*" in [o.strip() for o in self.cors_origins.split(",")]:
            out.append("CORS_ORIGINS must list explicit origins; '*' is not allowed with credentialed requests.")
        if self.session_cookie_secure is False:
            out.append("SESSION_COOKIE_SECURE=false is not allowed in production.")
        return out

    def warnings(self) -> list[str]:
        """Non-fatal configuration notes, logged at startup."""
        out: list[str] = []
        if self.is_production:
            if self.crynux_api_key.get_secret_value().strip():
                out.append("CRYNUX_API_KEY is set but ignored in production: every user connects their own key (BYOK).")
            if not self.telegram_configured:
                out.append("TELEGRAM_BOT_TOKEN is not set: nobody can sign in until it is configured.")
        if self.telegram_configured:
            if not self.webhook_secret:
                out.append("TELEGRAM_WEBHOOK_SECRET is not set: the bot webhook endpoint is disabled.")
            if not self.telegram_mini_app_url:
                out.append("TELEGRAM_MINI_APP_URL is not set: the bot cannot offer a button that opens the Mini App.")
        if self.is_production and not self.origins:
            out.append("CORS_ORIGINS is empty: only same-origin requests will be accepted.")
        return out


_SAFE_HANDLE = re.compile(r"^[a-z0-9_-]{1,32}$")


def valid_dev_handle(handle: str) -> bool:
    return bool(_SAFE_HANDLE.match(handle))


@lru_cache
def get_settings() -> Settings:
    return Settings()
