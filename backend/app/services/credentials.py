from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from sqlalchemy import delete, select

from ..config import Settings
from ..crynux.client import CrynuxClient
from ..errors import CrynuxError, StudioHTTPError, ValidationProblem, register_secret
from ..models import UserCredential, utcnow
from ..security.crypto import CredentialCipher, DecryptionError
from ..security.ratelimit import SlidingWindowLimiter
from ..security.urls import normalize_base_url

log = logging.getLogger("studio.credentials")

MIN_KEY_LEN, MAX_KEY_LEN = 8, 512


@dataclass(frozen=True)
class ResolvedCredential:
    api_key: str
    base_url: str
    version: str

    def __repr__(self) -> str:
        return "ResolvedCredential(<redacted>)"

    __str__ = __repr__


def credential_missing() -> CrynuxError:
    return CrynuxError(
        "not_configured",
        "Crynux is not configured for your account. Connect your own Crynux API key in Settings before generating.",
        hint="Connect your own Crynux API key in Settings, then try again.",
    )


def credential_invalid() -> CrynuxError:
    return CrynuxError(
        "credential_invalid",
        "Your Crynux API key was rejected the last time it was used. Replace it in Settings, then try again.",
        hint="Open Settings, replace your Crynux API key, then use Test connection.",
    )


class ClientFactory:
    """Shared HTTP connection pools; builds a lightweight per-credential CrynuxClient."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._http = httpx.AsyncClient(transport=transport)
        self._public = httpx.AsyncClient(transport=transport)

    def make(self, base_url: str, api_key: str) -> CrynuxClient:
        st = self.settings
        return CrynuxClient(
            base_url, api_key, task_version=st.task_version, timeout=st.request_timeout, download_timeout=st.download_timeout,
            retry_base=st.retry_base_seconds, http=self._http, public=self._public, byok=True, allow_insecure=st.insecure_urls_allowed,
        )

    async def aclose(self) -> None:
        await self._http.aclose()
        await self._public.aclose()


class CredentialService:
    def __init__(self, sessions, settings: Settings, cipher: CredentialCipher, factory: ClientFactory):
        self._db, self.settings, self.cipher, self.factory = sessions, settings, cipher, factory
        self._limiter = SlidingWindowLimiter(settings.key_connect_per_minute, 60.0)
        self._listeners: list = []

    def on_change(self, fn) -> None:
        """Called with a user id whenever that user's credential is replaced or removed (cache invalidation)."""
        self._listeners.append(fn)

    def _changed(self, user_id: str) -> None:
        for fn in self._listeners:
            try:
                fn(user_id)
            except Exception:       # pragma: no cover - listeners must never break a credential operation
                log.exception("credential change listener failed")

    # ---- reading -----------------------------------------------------------------------------------
    def status(self, user_id: str) -> dict:
        """What the browser is allowed to know: whether a key is connected, never the key itself."""
        with self._db() as s:
            row = s.get(UserCredential, user_id)
        if row is None:
            return {"status": "not_connected", "connected": False, "base_url_host": None, "connected_at": None, "validated_at": None}
        iso = lambda d: d.isoformat() + "Z" if d else None  # noqa: E731
        return {
            "status": row.status, "connected": row.status == "connected", "base_url_host": row.base_url_host or None,
            "connected_at": iso(row.created_at), "validated_at": iso(row.validated_at), "last_error_code": row.last_error_code,
        }

    def version(self, user_id: str) -> str | None:
        """Changes whenever the credential is replaced. Lets caches key on it without decrypting anything."""
        with self._db() as s:
            row = s.get(UserCredential, user_id)
            return row.updated_at.isoformat() if row else None

    def resolve(self, user_id: str, *, allow_invalid: bool = False) -> ResolvedCredential:
        """Decrypt the credential of THIS user. Raises a CrynuxError the caller can show if there is none.
        `allow_invalid` is only for "Test connection", which must be able to re-check a key that was flagged invalid."""
        with self._db() as s:
            row = s.get(UserCredential, user_id)
        if row is None:
            raise credential_missing()
        if row.status != "connected" and not allow_invalid:
            raise credential_invalid()
        try:
            data = json.loads(self.cipher.decrypt(row.ciphertext, aad=user_id))
            key, url = str(data["k"]), str(data["u"])
        except (DecryptionError, ValueError, KeyError):
            log.error("Stored credential of a user could not be decrypted (wrong API_KEY_ENCRYPTION_SECRET or damaged row)")
            raise CrynuxError("credential_unreadable",
                              "Your stored Crynux key could not be read by the server. Please reconnect your key in Settings.",
                              hint="Open Settings and connect your Crynux API key again.") from None
        register_secret(key)
        return ResolvedCredential(key, url, row.updated_at.isoformat())

    def client_for(self, user_id: str, *, allow_invalid: bool = False) -> CrynuxClient:
        cred = self.resolve(user_id, allow_invalid=allow_invalid)
        return self.factory.make(cred.base_url, cred.api_key)

    # ---- writing -----------------------------------------------------------------------------------------
    def _check_format(self, api_key: str, base_url: str) -> tuple[str, str]:
        key = (api_key or "").strip()
        if not key:
            raise ValidationProblem("Enter your Crynux API key.", field="api_key", code="invalid_api_key")
        if len(key) < MIN_KEY_LEN or len(key) > MAX_KEY_LEN or any(c.isspace() or ord(c) < 33 or ord(c) > 126 for c in key):
            raise ValidationProblem("That does not look like a Crynux API key. Copy it again from your Crynux AS dashboard.",
                                    field="api_key", code="invalid_api_key")
        url = normalize_base_url(base_url, allowed_hosts=self.settings.allowed_hosts, allow_insecure=self.settings.insecure_urls_allowed)
        return key, url

    async def connect(self, user_id: str, api_key: str, base_url: str) -> dict:
        """Validate the key against Crynux with the user's own Base URL; store it encrypted only if Crynux accepts it."""
        if not self._limiter.hit(user_id):
            raise StudioHTTPError(429, "rate_limited", "Too many key submissions. Wait a minute and try again.", category="validation_error")
        key, url = self._check_format(api_key, base_url)
        register_secret(key)
        client = self.factory.make(url, key)
        try:
            await client.list_models("image")
        except CrynuxError as err:
            if err.code in ("auth",):
                raise StudioHTTPError(422, "invalid_crynux_key", "Crynux rejected this API key. Check that you copied the full key and the matching Base URL.",
                                      hint="Copy the API key and Base URL again from your Crynux AS dashboard.",
                                      details={"upstream_status": err.status_code, "upstream_message": err.upstream}) from None
            if err.code == "not_found":
                raise StudioHTTPError(422, "invalid_base_url", "Crynux could not find that Base URL. Check the endpoint token in it.",
                                      hint="Copy the Base URL again from your Crynux AS dashboard.", details={"upstream_status": err.status_code}) from None
            raise StudioHTTPError(502 if err.code != "timeout" else 504, "crynux_unreachable",
                                  f"Could not verify the key because Crynux did not answer properly. Nothing was saved. {err.message}",
                                  category=err.category, hint="Try again in a moment.", details={"upstream_status": err.status_code}) from None
        now = utcnow()
        host = urlsplit(url).netloc
        blob = self.cipher.encrypt(json.dumps({"k": key, "u": url}, separators=(",", ":")), aad=user_id)
        with self._db() as s:
            row = s.get(UserCredential, user_id)
            if row is None:
                s.add(UserCredential(user_id=user_id, ciphertext=blob, base_url_host=host, status="connected", created_at=now, updated_at=now, validated_at=now))
            else:
                row.ciphertext, row.base_url_host, row.status = blob, host, "connected"
                row.updated_at, row.validated_at, row.last_error_code = now, now, None
            s.commit()
        self._changed(user_id)
        return self.status(user_id)

    def seed(self, user_id: str, api_key: str, base_url: str) -> bool:
        """Development only: store the legacy environment credential as the LOCAL OWNER's own credential (no network call)."""
        with self._db() as s:
            if s.get(UserCredential, user_id):
                return False
        key, url = api_key.strip(), base_url.strip().rstrip("/")
        register_secret(key)
        now = utcnow()
        blob = self.cipher.encrypt(json.dumps({"k": key, "u": url}, separators=(",", ":")), aad=user_id)
        with self._db() as s:
            s.add(UserCredential(user_id=user_id, ciphertext=blob, base_url_host=urlsplit(url).netloc, status="connected", created_at=now, updated_at=now))
            s.commit()
        return True

    def remove(self, user_id: str) -> bool:
        with self._db() as s:
            res = s.execute(delete(UserCredential).where(UserCredential.user_id == user_id))
            s.commit()
        self._changed(user_id)
        return bool(res.rowcount)

    def mark_invalid(self, user_id: str, code: str = "auth") -> None:
        """Crynux rejected this user's key during a job or test. Remember it so the UI asks for a new one."""
        with self._db() as s:
            row = s.get(UserCredential, user_id)
            if row and row.status != "invalid":
                row.status, row.last_error_code, row.updated_at = "invalid", code[:40], utcnow()
                s.commit()
        self._changed(user_id)

    def mark_valid(self, user_id: str) -> None:
        with self._db() as s:
            row = s.get(UserCredential, user_id)
            if row:
                row.status, row.last_error_code, row.validated_at = "connected", None, utcnow()
                s.commit()
