"""Postgres implementation of WorkerStateRepository: the SQL previously inlined in progress.py, consumer.py,
api.py and agents/communications/agent.py, moved here unchanged."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any


@contextmanager
def _cursor(cur: Any | None) -> Iterator[Any]:
    """Join the caller's cursor, or borrow a pooled connection with its own transaction."""
    if cur is not None:
        yield cur
        return
    from psycopg.rows import dict_row

    from src.mcp_servers.inventory_server import get_inv_connection

    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as own:
        yield own


class PostgresWorkerStateRepository:
    def record_heartbeat(
        self,
        service_name: str,
        status: str,
        details: dict[str, Any] | None = None,
        *,
        cur: Any | None = None,
    ) -> None:
        with _cursor(cur) as c:
            c.execute(
                """
                INSERT INTO scm.service_heartbeats (service_name, status, last_heartbeat_at, details, updated_at)
                VALUES (%s, %s, now(), %s::jsonb, now())
                ON CONFLICT (service_name) DO UPDATE SET
                    status = EXCLUDED.status,
                    last_heartbeat_at = now(),
                    details = EXCLUDED.details,
                    updated_at = now();
                """,
                (service_name, status, json.dumps(details or {}, default=str)),
            )

    def latest_heartbeat(self, service_names: Sequence[str], *, cur: Any | None = None) -> dict[str, Any] | None:
        with _cursor(cur) as c:
            c.execute(
                """
                SELECT service_name, status, last_heartbeat_at,
                       EXTRACT(EPOCH FROM (now() - last_heartbeat_at)) AS age_s,
                       details
                FROM scm.service_heartbeats
                WHERE service_name = ANY(%s)
                ORDER BY last_heartbeat_at DESC
                LIMIT 1;
                """,
                (list(service_names),),
            )
            row = c.fetchone()
            return dict(row) if row else None

    def get_cursor(self, worker: str) -> int:
        with _cursor(None) as c:
            c.execute("SELECT last_event_id FROM scm.worker_cursors WHERE worker = %s;", (worker,))
            row = c.fetchone()
            return int(row["last_event_id"]) if row else 0

    def set_cursor(self, worker: str, last_event_id: int) -> None:
        with _cursor(None) as c:
            c.execute(
                "INSERT INTO scm.worker_cursors (worker, last_event_id) VALUES (%s, %s) "
                "ON CONFLICT (worker) DO UPDATE SET last_event_id = EXCLUDED.last_event_id, updated_at = now();",
                (worker, last_event_id),
            )
