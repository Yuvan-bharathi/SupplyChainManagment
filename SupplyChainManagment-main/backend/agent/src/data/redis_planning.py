"""Redis store for planning: tentative capacity holds and planning results (replaces ``scm.planning_tentative_load`` and
``scm.planning_results``).

Layout under REDIS_KEY_PREFIX: ``plan:result:<request_id>`` (JSON, created once per request id = idempotent),
``plan:load:<load_id>`` (JSON row), ``plan:held:<plant_id>`` (set of held load ids), ``plan:order:<order_id>`` (set of load ids),
``plan:loadseq`` counter, ``plan:loaddedupe:<key>`` (the old unique index: one hold per plan, lot, work centre and day).
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import date
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable


class RedisPlanningStore:
    # ---------------------------------------------------------------- results
    def get_result(self, request_id: str) -> dict[str, Any] | None:
        raw = get_redis().get(key("plan", "result", request_id))
        return json.loads(raw) if raw else None

    def save_result(self, rec: dict[str, Any]) -> bool:
        """Store once per request id (ON CONFLICT DO NOTHING); returns False if it already existed."""
        row = {**to_jsonable(rec), "created_at": time.time(), "updated_at": time.time()}
        ok = get_redis().set(key("plan", "result", rec["request_id"]), json.dumps(row, default=str), nx=True)
        if ok:
            get_redis().sadd(key("plan", "results", rec["order_id"]), rec["request_id"])
        return bool(ok)

    # ---------------------------------------------------------------- tentative load
    def held_units(self, plant_id: str, exclude_order: str, exclude_lots: list[str]) -> dict[tuple[str, date], float]:
        """Held units per (work centre, day) at ``plant_id``, ignoring the order's own holds for ``exclude_lots``."""
        r = get_redis()
        ids = sorted(r.smembers(key("plan", "held", plant_id)), key=int)
        out: dict[tuple[str, date], float] = defaultdict(float)
        for raw in (r.mget([key("plan", "load", i) for i in ids]) if ids else []):
            if not raw:
                continue
            row = json.loads(raw)
            if row["status"] != "held" or (row["order_id"] == exclude_order and row["lot_id"] in exclude_lots):
                continue
            out[(str(row["work_center_id"]), date.fromisoformat(row["load_date"]))] += float(row["units"])
        return out

    def add_loads(self, rows: list[tuple[Any, ...]]) -> int:
        """rows: (plan_id, request_id, order_id, lot_id, plant_id, work_center_id, load_date, units)."""
        r = get_redis()
        n = 0
        for plan_id, request_id, order_id, lot_id, plant_id, wc_id, load_date, units in rows:
            day = load_date.isoformat() if isinstance(load_date, date) else str(load_date)
            if not r.set(key("plan", "loaddedupe", f"{plan_id}|{lot_id}|{wc_id}|{day}"), 1, nx=True):
                continue  # ON CONFLICT DO NOTHING
            lid = int(r.incr(key("plan", "loadseq")))
            rec = {"load_id": lid, "plan_id": plan_id, "request_id": request_id, "order_id": order_id, "lot_id": lot_id,
                   "plant_id": plant_id, "work_center_id": wc_id, "load_date": day, "units": float(units),
                   "status": "held", "created_at": time.time(), "released_at": None}
            pipe = r.pipeline()
            pipe.set(key("plan", "load", lid), json.dumps(rec))
            pipe.sadd(key("plan", "held", plant_id), lid)
            pipe.sadd(key("plan", "order", order_id), lid)
            pipe.execute()
            n += 1
        return n

    def held_count_for_order(self, order_id: str) -> int:
        r = get_redis()
        ids = list(r.smembers(key("plan", "order", order_id)))
        return sum(1 for raw in (r.mget([key("plan", "load", i) for i in ids]) if ids else [])
                   if raw and json.loads(raw)["status"] == "held")

    def release(self, order_id: str, lot_ids: list[str] | None = None) -> int:
        """Release the order's held tentative load (optionally only for some lots); returns the number released."""
        r = get_redis()
        ids = sorted(r.smembers(key("plan", "order", order_id)), key=int)
        n = 0
        for lid, raw in zip(ids, r.mget([key("plan", "load", i) for i in ids]) if ids else [], strict=False):
            if not raw:
                continue
            row = json.loads(raw)
            if row["status"] != "held" or (lot_ids and row["lot_id"] not in lot_ids):
                continue
            row.update(status="released", released_at=time.time())
            pipe = r.pipeline()
            pipe.set(key("plan", "load", lid), json.dumps(row))
            pipe.srem(key("plan", "held", row["plant_id"]), lid)
            pipe.execute()
            n += 1
        return n
