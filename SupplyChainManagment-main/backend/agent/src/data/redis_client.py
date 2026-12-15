"""Shared Redis client and key naming for the hybrid backend (DATA_BACKEND=hybrid).

The ``redis`` package is imported lazily so the default Postgres backend never needs it. Every key is namespaced with
``REDIS_KEY_PREFIX`` (default ``scm``) so several environments can share one Redis safely.
"""

from __future__ import annotations

import threading
from typing import Any

from src.config import get_settings

_client: Any | None = None
_lock = threading.Lock()


def get_redis() -> Any:
    """Return the process-wide Redis client (decoded string responses)."""
    global _client
    if _client is None:
        with _lock:
            if _client is None:
                import redis

                _client = redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
    return _client


def set_redis(client: Any | None) -> None:
    """Override the client (tests pass a fakeredis instance)."""
    global _client
    _client = client


def key(*parts: str | int) -> str:
    """Build a namespaced key: key('idem', 'a|b') -> 'scm:idem:a|b'."""
    return ":".join([get_settings().redis_key_prefix, *(str(p) for p in parts)])
