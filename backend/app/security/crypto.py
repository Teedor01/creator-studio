from __future__ import annotations

import base64
import os
from typing import Iterable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = "v1"
MIN_SECRET_LEN = 32
_INFO = b"crynux-creator-studio/credential-encryption/v1"


class CryptoConfigError(RuntimeError):
    """The encryption secret is missing or unusable. The message never contains the secret."""


class DecryptionError(Exception):
    """A stored value could not be decrypted (wrong secret, tampering, or wrong owner)."""


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def derive_key(secret: str) -> bytes:
    if not secret or len(secret) < MIN_SECRET_LEN:
        raise CryptoConfigError(
            f"API_KEY_ENCRYPTION_SECRET is missing or too short (at least {MIN_SECRET_LEN} characters are required)."
        )
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO).derive(secret.encode("utf-8"))


class CredentialCipher:
    def __init__(self, secret: str, previous: Iterable[str] = ()):
        self._current = AESGCM(derive_key(secret))
        self._old = [AESGCM(derive_key(p)) for p in previous if p and p.strip()]

    def encrypt(self, plaintext: str, *, aad: str) -> str:
        nonce = os.urandom(12)
        ct = self._current.encrypt(nonce, plaintext.encode("utf-8"), aad.encode("utf-8"))
        return f"{VERSION}.{_b64e(nonce)}.{_b64e(ct)}"

    def decrypt(self, token: str, *, aad: str) -> str:
        try:
            version, nonce_s, ct_s = token.split(".")
            if version != VERSION:
                raise ValueError
            nonce, ct = _b64d(nonce_s), _b64d(ct_s)
        except Exception:
            raise DecryptionError("The stored credential is not in a recognised format.") from None
        for aead in [self._current, *self._old]:
            try:
                return aead.decrypt(nonce, ct, aad.encode("utf-8")).decode("utf-8")
            except InvalidTag:
                continue
            except Exception:
                break
        raise DecryptionError("The stored credential could not be decrypted. It was encrypted with a different secret or was modified.")
