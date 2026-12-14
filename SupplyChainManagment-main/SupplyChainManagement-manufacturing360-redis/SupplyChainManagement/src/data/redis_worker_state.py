"""Redis implementation of WorkerStateRepository (replaces scm.service_heartbeats and scm.worker_cursors).

Layout (all keys under REDIS_KEY_PREFIX):
- ``worker:hb:<service>``     hash {service_name, status, last_heartbeat_at (epoch s), details (JSON)}
- ``worker:cursor:<worker>``  string, last processed event id
Times use the Redis server clock (TIME) for both writes and age calculation, so every process agrees on ``age_s``.
The optional ``cur`` argument exists only for interface compatibility with the Postgres version and is ignored.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from src.data.redis_client import get_redis, key


def _now(r: Any) -> float:
    sec, usec = r.time()
    return float(sec) + float(usec) / 1_000_000.0


class RedisWorkerStateRepository:
    def record_heartbeat(
        self,
        service_name: str,
        status: str,
        details: dict[str, Any] | None = None,
        *,
        cur: Any | None = None,
    ) -> None:
        r = get_redis()
        r.hset(
            key("worker", "hb", service_name),
            mapping={
                "service_name": service_name,
                "status": status,
                "last_heartbeat_at": repr(_now(r)),
                "details": json.dumps(details or {}, default=str),
            },
        )

    def latest_heartbeat(self, service_names: Sequence[str], *, cur: Any | None = None) -> dict[str, Any] | None:
        r = get_redis()
        best: dict[str, str] | None = None
        for name in service_names:
            row = r.hgetall(key("worker", "hb", name))
            if row and (best is None or float(row["last_heartbeat_at"]) > float(best["last_heartbeat_at"])):
                best = row
        if best is None:
            return None
        beat = float(best["last_heartbeat_at"])
        return {
            "service_name": best["service_name"],
            "status": best["status"],
            "last_heartbeat_at": datetime.fromtimestamp(beat, UTC),
            "age_s": max(0.0, _now(r) - beat),
            "details": json.loads(best.get("details") or "{}"),
        }

    def get_cursor(self, worker: str) -> int:
        value = get_redis().get(key("worker", "cursor", worker))
        return int(value) if value is not None else 0

    def set_cursor(self, worker: str, last_event_id: int) -> None:
        get_redis().set(key("worker", "cursor", worker), int(last_event_id))
