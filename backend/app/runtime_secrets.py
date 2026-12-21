from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from pydantic import SecretStr

from .config import Settings


def ensure_dev_secrets(settings: Settings) -> None:
    if settings.is_production:
        return
    if settings.app_secret.get_secret_value() and settings.api_key_encryption_secret.get_secret_value():
        return
    path = Path(settings.data_dir) / ".dev-secrets.json"
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text())
        except ValueError:
            data = {}
    changed = False
    for key in ("app_secret", "api_key_encryption_secret"):
        if not data.get(key):
            data[key] = secrets.token_urlsafe(48)
            changed = True
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    if not settings.app_secret.get_secret_value():
        settings.app_secret = SecretStr(data["app_secret"])
    if not settings.api_key_encryption_secret.get_secret_value():
        settings.api_key_encryption_secret = SecretStr(data["api_key_encryption_secret"])
