"""Repository interfaces (ports). Implementations live next to this file; callers use ``src.data.factory``.

Every method that touches a database accepts an optional ``cur`` (an open psycopg cursor). When given, the call joins
the caller's transaction (needed where a write must commit together with other statements or a NOTIFY); when omitted,
the implementation borrows its own pooled connection. Read methods that take ``cur`` require a ``dict_row`` cursor.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol


class WorkerStateRepository(Protocol):
    """Worker bookkeeping: service heartbeats and event-consumer cursors (tables: service_heartbeats, worker_cursors)."""

    def record_heartbeat(
        self,
        service_name: str,
        status: str,
        details: dict[str, Any] | None = None,
        *,
        cur: Any | None = None,
    ) -> None:
        """Upsert the heartbeat for ``service_name`` (status, details, last_heartbeat_at = now)."""

    def latest_heartbeat(self, service_names: Sequence[str], *, cur: Any | None = None) -> dict[str, Any] | None:
        """Most recent heartbeat among ``service_names`` as
        ``{service_name, status, last_heartbeat_at, age_s, details}`` (age_s in seconds), or None."""

    def get_cursor(self, worker: str) -> int:
        """Last processed event id for ``worker`` (0 when the worker has never run)."""

    def set_cursor(self, worker: str, last_event_id: int) -> None:
        """Persist the last processed event id for ``worker`` (upsert)."""
