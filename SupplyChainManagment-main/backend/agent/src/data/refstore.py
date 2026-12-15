"""Reference-data store in Redis: small, mostly read-only collections (products, materials, suppliers, seeded history...).

Each collection is one Redis hash ``<prefix>:ref:<name>`` mapping row id -> JSON row. ``replace_collection`` swaps a whole
collection atomically (build under a temp key, RENAME), so readers never see a half-loaded collection. A
``<prefix>:ref:_meta`` hash records source, row count and load time per collection.
Collections are tiny (tens to hundreds of rows), so filtering is done in Python after reading the hash.
"""

from __future__ import annotations

import json
import time
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable


def _k(name: str) -> str:
    return key("ref", name)


def replace_collection(name: str, rows: list[dict[str, Any]], id_field: str, *, source: str) -> int:
    """Atomically replace collection ``name`` with ``rows``; returns the row count."""
    r = get_redis()
    mapping = {str(row[id_field]): json.dumps(to_jsonable(row)) for row in rows}
    tmp = _k(name) + ":tmp"
    pipe = r.pipeline()
    pipe.delete(tmp)
    if mapping:
        pipe.hset(tmp, mapping=mapping)
        pipe.rename(tmp, _k(name))
    else:
        pipe.delete(_k(name))
    pipe.hset(
        key("ref", "_meta"),
        name,
        json.dumps({"source": source, "rows": len(mapping), "loaded_at": time.time(), "id_field": id_field}),
    )
    pipe.execute()
    return len(mapping)


def all_rows(name: str) -> list[dict[str, Any]]:
    """Every row of the collection, ordered by id."""
    raw = get_redis().hgetall(_k(name))
    return [json.loads(raw[i]) for i in sorted(raw)]


def get_row(name: str, row_id: str) -> dict[str, Any] | None:
    raw = get_redis().hget(_k(name), str(row_id))
    return json.loads(raw) if raw else None


def find(name: str, **equals: Any) -> list[dict[str, Any]]:
    """Rows where every given field equals the given value."""
    return [row for row in all_rows(name) if all(row.get(f) == v for f, v in equals.items())]


def meta() -> dict[str, dict[str, Any]]:
    """Per-collection load metadata (source, rows, loaded_at)."""
    return {n: json.loads(v) for n, v in get_redis().hgetall(key("ref", "_meta")).items()}
