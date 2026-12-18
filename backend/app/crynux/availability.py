from __future__ import annotations

import json
import os
from pathlib import Path

from ..errors import ValidationProblem


def _load() -> dict[str, dict]:
    here = Path(__file__).resolve()
    candidates = [Path(p) for p in [os.environ.get("UNSUPPORTED_MODELS_FILE")] if p]
    candidates.append(here.parents[3] / "shared" / "unsupported_models.json")      # <project>/shared (also /app/shared in Docker)
    for path in candidates:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            rules: dict[str, dict] = {}
            for entry in data.get("models", []):
                if not entry.get("reason") or not entry.get("ids"):
                    raise RuntimeError(f"{path}: every entry needs 'ids' and 'reason'")
                for mid in entry["ids"]:
                    rules[mid.strip().lower()] = entry
            return rules
    raise RuntimeError("shared/unsupported_models.json not found. It ships with the project and lists models Crynux cannot run.")


RULES: dict[str, dict] = _load()


def _key(model_id: str | None) -> str:
    key = (model_id or "").strip().lower()
    return key[len("openai/"):] if key.startswith("openai/") else key


def unsupported_entry(model_id: str | None) -> dict | None:
    return RULES.get(_key(model_id))


def unsupported_reason(model_id: str | None) -> str | None:
    entry = unsupported_entry(model_id)
    return entry["reason"] if entry else None


def check_model_supported(model_id: str | None) -> None:
    """Raise a clear local error, before anything is stored or sent, for a model Crynux cannot run."""
    entry = unsupported_entry(model_id)
    if entry:
        raise ValidationProblem(
            f"'{(model_id or '').strip()}' is not available on Crynux. {entry['reason']}",
            field="model", code="model_unsupported",
            hint="Choose a model from the Crynux model list. The studio never switches to a different model for you.",
            details={"model": (model_id or "").strip(), "name": entry.get("name")},
        )
