"""Redis store for transport plans (replaces ``scm.transport_plans``): one plan per request id (idempotent), indexed by order.

Layout under REDIS_KEY_PREFIX: ``transport:plan:<request_id>`` (JSON, written once), ``transport:order:<order_id>`` (set of request ids).
"""

from __future__ import annotations

import json
import time
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable


class RedisTransportStore:
    def get(self, request_id: str) -> dict[str, Any] | None:
        raw = get_redis().get(key("transport", "plan", request_id))
        return json.loads(raw) if raw else None

    def save(self, row: dict[str, Any]) -> bool:
        """Insert once per request id (ON CONFLICT DO NOTHING); returns False if it already existed."""
        rec = {**to_jsonable(row), "created_at": time.time(), "updated_at": time.time()}
        r = get_redis()
        if not r.set(key("transport", "plan", row["request_id"]), json.dumps(rec, default=str), nx=True):
            return False
        r.sadd(key("transport", "order", row["order_id"]), row["request_id"])
        return True

    def for_order(self, order_id: str) -> list[dict[str, Any]]:
        r = get_redis()
        ids = sorted(r.smembers(key("transport", "order", order_id)))
        return [json.loads(x) for x in (r.mget([key("transport", "plan", i) for i in ids]) if ids else []) if x]
