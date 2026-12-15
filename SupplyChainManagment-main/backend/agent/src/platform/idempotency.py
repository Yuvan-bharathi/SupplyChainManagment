"""Idempotency-Key support for state-changing API actions (approve, confirm, send, retry...).

Semantics (aligned with the IETF ``Idempotency-Key`` draft):
- Same key + same request fingerprint  -> the stored response is replayed; the action does NOT run again.
- Same key + different fingerprint      -> 422 IDEMPOTENCY_KEY_REUSED.
- Same key while the first call runs    -> 409 CONFLICT (client should retry later).
Keys are scoped per principal + route, so two users can never collide.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from src.platform.errors import AppError, ErrorCode


class IdempotencyStore(Protocol):
    def begin(self, scope_key: str, fingerprint: str, ttl: timedelta) -> dict[str, Any] | None:
        """Reserve the key. Returns the existing record if one exists, else None (reserved)."""

    def complete(self, scope_key: str, status_code: int, body: Any) -> None: ...

    def abort(self, scope_key: str) -> None: ...


class InMemoryIdempotencyStore:
    """Process-local store for tests and single-node local runs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: dict[str, dict[str, Any]] = {}

    def begin(self, scope_key: str, fingerprint: str, ttl: timedelta) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        with self._lock:
            row = self._rows.get(scope_key)
            if row and row["expires_at"] > now:
                return dict(row)
            self._rows[scope_key] = {
                "fingerprint": fingerprint,
                "state": "in_progress",
                "status_code": None,
                "body": None,
                "expires_at": now + ttl,
            }
            return None

    def complete(self, scope_key: str, status_code: int, body: Any) -> None:
        with self._lock:
            if scope_key in self._rows:
                self._rows[scope_key].update(state="done", status_code=status_code, body=body)

    def abort(self, scope_key: str) -> None:
        with self._lock:
            self._rows.pop(scope_key, None)


class PostgresIdempotencyStore:
    """Durable store in ``scm.api_idempotency`` (migration 050); safe across API replicas."""

    def begin(self, scope_key: str, fingerprint: str, ttl: timedelta) -> dict[str, Any] | None:
        from psycopg.rows import dict_row

        from src.platform.db import connection

        with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("DELETE FROM scm.api_idempotency WHERE scope_key = %s AND expires_at <= now();", (scope_key,))
            cur.execute(
                """
                INSERT INTO scm.api_idempotency (scope_key, fingerprint, state, expires_at)
                VALUES (%s, %s, 'in_progress', now() + %s)
                ON CONFLICT (scope_key) DO NOTHING
                RETURNING scope_key;
                """,
                (scope_key, fingerprint, ttl),
            )
            if cur.fetchone():
                return None
            cur.execute(
                "SELECT fingerprint, state, status_code, body FROM scm.api_idempotency WHERE scope_key = %s;",
                (scope_key,),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def complete(self, scope_key: str, status_code: int, body: Any) -> None:
        from src.platform.db import dumps, execute

        execute(
            "UPDATE scm.api_idempotency SET state='done', status_code=%s, body=%s::jsonb, completed_at=now() "
            "WHERE scope_key=%s;",
            (status_code, dumps(body), scope_key),
        )

    def abort(self, scope_key: str) -> None:
        from src.platform.db import execute

        execute("DELETE FROM scm.api_idempotency WHERE scope_key=%s AND state='in_progress';", (scope_key,))


_store: IdempotencyStore | None = None


def get_store() -> IdempotencyStore:
    global _store
    if _store is None:
        from src.config import get_settings

        if get_settings().data_backend == "hybrid":
            from src.data.redis_idempotency import RedisIdempotencyStore

            _store = RedisIdempotencyStore()
        else:
            _store = PostgresIdempotencyStore()
    return _store


def set_store(store: IdempotencyStore | None) -> None:
    """Override the store (tests)."""
    global _store
    _store = store


def fingerprint(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def run_idempotent(
    *,
    key: str | None,
    principal_subject: str,
    route: str,
    payload: Any,
    action: Callable[[], Any],
    ttl_hours: int = 24,
) -> Any:
    """Execute ``action`` at most once per (principal, route, key). Without a key it simply runs."""
    if not key:
        return action()
    key = key.strip()
    if not (8 <= len(key) <= 128):
        raise AppError(ErrorCode.VALIDATION_ERROR, "Idempotency-Key must be 8-128 characters.")

    scope_key = f"{principal_subject}|{route}|{key}"
    fp = fingerprint(payload)
    store = get_store()
    existing = store.begin(scope_key, fp, timedelta(hours=ttl_hours))
    if existing is not None:
        if existing.get("fingerprint") != fp:
            raise AppError(
                ErrorCode.IDEMPOTENCY_KEY_REUSED,
                "Idempotency-Key was already used with a different request body.",
            )
        if existing.get("state") != "done":
            raise AppError(ErrorCode.CONFLICT, "A request with this Idempotency-Key is still in progress.")
        return existing.get("body")

    try:
        result = action()
    except Exception:
        store.abort(scope_key)
        raise
    store.complete(scope_key, 200, result)
    return result
