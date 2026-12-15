"""Redis implementation of the API idempotency store (replaces ``scm.api_idempotency``).

Same semantics as ``PostgresIdempotencyStore``:
- ``begin`` reserves the key atomically with ``SET NX EX`` (the TTL replaces the "delete expired rows" step);
  if it already exists the stored record is returned instead.
- ``complete`` stores the response, keeping the original expiry (``KEEPTTL``).
- ``abort`` removes the key only while it is still ``in_progress``.
Only the request that reserved the key calls ``complete``/``abort``, so the read-modify-write there has a single writer.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable


def _k(scope_key: str) -> str:
    return key("idem", scope_key)


class RedisIdempotencyStore:
    def begin(self, scope_key: str, fingerprint: str, ttl: timedelta) -> dict[str, Any] | None:
        r = get_redis()
        record = json.dumps({"fingerprint": fingerprint, "state": "in_progress", "status_code": None, "body": None})
        ttl_s = max(1, int(ttl.total_seconds()))
        for _ in range(3):  # the key can expire between the failed SET and the GET: reserve again
            if r.set(_k(scope_key), record, nx=True, ex=ttl_s):
                return None
            raw = r.get(_k(scope_key))
            if raw is not None:
                return json.loads(raw)
        return None

    def complete(self, scope_key: str, status_code: int, body: Any) -> None:
        r = get_redis()
        raw = r.get(_k(scope_key))
        if raw is None:
            return
        rec = json.loads(raw)
        rec.update(state="done", status_code=status_code, body=to_jsonable(body))
        r.set(_k(scope_key), json.dumps(rec, default=str), xx=True, keepttl=True)

    def abort(self, scope_key: str) -> None:
        r = get_redis()
        raw = r.get(_k(scope_key))
        if raw is not None and json.loads(raw).get("state") == "in_progress":
            r.delete(_k(scope_key))
