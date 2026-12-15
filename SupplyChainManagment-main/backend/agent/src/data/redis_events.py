"""Redis domain-event log (replaces ``scm.domain_events`` and ``fn_emit_domain_event``).

Append-only, ordered by an integer event id (INCR) so cursor consumers (webhooks, comms drafter, SSE) keep working with
``event_id > cursor`` exactly as before. Layout under REDIS_KEY_PREFIX:
- ``events:seq``                 counter
- ``events:domain:<id>``         JSON record
- ``events:index``               sorted set (score = id) of all events
- ``events:order:<order_id>``    sorted set of that order's events
Each emit also publishes a small wake-up message on ``events:wake`` (Postgres NOTIFY 'domain_events' equivalent).
Postgres triggers used to emit events implicitly; in the Redis repositories those writes call ``emit`` explicitly.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable

_ROW_FIELDS = ("event_id", "event_type", "schema_version", "entity_type", "entity_id", "order_id", "plant_id", "payload",
               "actor", "created_at")


def _out(rec: dict[str, Any]) -> dict[str, Any]:
    row = {f: rec.get(f) for f in _ROW_FIELDS}
    row["created_at"] = datetime.fromtimestamp(float(rec["created_at"]), UTC)
    return row


class RedisDomainEvents:
    def emit(
        self,
        *,
        event_type: str,
        entity_type: str,
        entity_id: str,
        order_id: str | None = None,
        plant_id: str | None = None,
        payload: dict[str, Any] | None = None,
        actor: str = "system",
    ) -> int:
        r = get_redis()
        eid = int(r.incr(key("events", "seq")))
        rec = {
            "event_id": eid, "event_type": event_type, "schema_version": 1, "entity_type": entity_type,
            "entity_id": entity_id, "order_id": order_id, "plant_id": plant_id,
            "payload": to_jsonable(payload or {}), "actor": actor or "system", "created_at": time.time(),
        }
        pipe = r.pipeline()
        pipe.set(key("events", "domain", eid), json.dumps(rec, default=str))
        pipe.zadd(key("events", "index"), {str(eid): eid})
        if order_id:
            pipe.zadd(key("events", "order", order_id), {str(eid): eid})
        pipe.publish(key("events", "wake"), json.dumps({"event_id": eid, "event_type": event_type, "order_id": order_id}))
        pipe.execute()
        return eid

    def scan(self, *, after_id: int = 0, order_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """Up to ``limit`` events with id > ``after_id`` in id order, optionally for one order."""
        r = get_redis()
        index = key("events", "order", order_id) if order_id else key("events", "index")
        ids = r.zrangebyscore(index, f"({int(after_id)}", "+inf", start=0, num=int(limit))
        if not ids:
            return []
        raws = r.mget([key("events", "domain", i) for i in ids])
        return [_out(json.loads(x)) for x in raws if x]

    def max_id(self) -> int:
        top = get_redis().zrevrange(key("events", "index"), 0, 0, withscores=True)
        return int(top[0][1]) if top else 0
