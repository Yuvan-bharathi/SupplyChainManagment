"""Small generic document store on Redis for agent-owned records that need little more than get / put / update / list by an index.

One ``DocStore(namespace)`` replaces a simple table: records are JSON under ``<ns>:rec:<id>``; ``<ns>:all`` is a sorted set scored by
creation time (stable listing); optional secondary indexes are sets ``<ns>:idx:<name>:<value>`` of record ids. Times are epoch floats.
Used for RFQ recommendations, risk alerts, quotes, drafts, documents and similar tables.
"""

from __future__ import annotations

import json
import time
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable


class DocStore:
    def __init__(self, namespace: str, indexes: tuple[str, ...] = ()) -> None:
        self.ns = namespace
        self.indexes = indexes

    def _rec(self, rid: Any) -> str:
        return key(self.ns, "rec", rid)

    def get(self, rid: Any) -> dict[str, Any] | None:
        raw = get_redis().get(self._rec(rid))
        return json.loads(raw) if raw else None

    def put(self, rid: Any, rec: dict[str, Any], *, nx: bool = False) -> bool:
        """Create or replace record ``rid``; with ``nx`` only create (returns False if it already existed)."""
        r = get_redis()
        now = time.time()
        row = {**to_jsonable(rec), "created_at": rec.get("created_at") or now, "updated_at": now}
        if nx and not r.set(self._rec(rid), json.dumps(row, default=str), nx=True):
            return False
        pipe = r.pipeline()
        if not nx:
            pipe.set(self._rec(rid), json.dumps(row, default=str))
        pipe.zadd(key(self.ns, "all"), {str(rid): row["created_at"]})
        for name in self.indexes:
            if rec.get(name) is not None:
                pipe.sadd(key(self.ns, "idx", name, rec[name]), str(rid))
        pipe.execute()
        return True

    def update(self, rid: Any, **changes: Any) -> dict[str, Any] | None:
        """Merge ``changes`` into the record, keeping indexes in step; returns the new record or None."""
        old = self.get(rid)
        if old is None:
            return None
        new = {**old, **to_jsonable(changes), "updated_at": time.time()}
        r = get_redis()
        pipe = r.pipeline()
        pipe.set(self._rec(rid), json.dumps(new, default=str))
        for name in self.indexes:
            if old.get(name) != new.get(name):
                if old.get(name) is not None:
                    pipe.srem(key(self.ns, "idx", name, old[name]), str(rid))
                if new.get(name) is not None:
                    pipe.sadd(key(self.ns, "idx", name, new[name]), str(rid))
        pipe.execute()
        return new

    def _load(self, ids: list[str]) -> list[dict[str, Any]]:
        r = get_redis()
        return [json.loads(x) for x in (r.mget([self._rec(i) for i in ids]) if ids else []) if x]

    def by_index(self, name: str, value: Any) -> list[dict[str, Any]]:
        """Records whose indexed field ``name`` equals ``value``, oldest first."""
        ids = list(get_redis().smembers(key(self.ns, "idx", name, value)))
        return sorted(self._load(ids), key=lambda x: (x["created_at"], str(x.get("id", ""))))

    def all(self, *, newest_first: bool = False, limit: int | None = None) -> list[dict[str, Any]]:
        r = get_redis()
        rng = r.zrevrange if newest_first else r.zrange
        ids = rng(key(self.ns, "all"), 0, (limit - 1) if limit else -1)
        return self._load(ids)

    def count(self) -> int:
        return int(get_redis().zcard(key(self.ns, "all")))
