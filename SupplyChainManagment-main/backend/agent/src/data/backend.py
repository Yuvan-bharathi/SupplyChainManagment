"""Backend switch helpers. Call sites branch on ``is_hybrid()`` so the legacy Postgres path stays untouched
until the migration is finished (then the legacy branches are deleted)."""

from __future__ import annotations

from src.config import get_settings


def is_hybrid() -> bool:
    """True when agent state lives in Redis and reference data comes from manufacturing360."""
    return get_settings().data_backend == "hybrid"
