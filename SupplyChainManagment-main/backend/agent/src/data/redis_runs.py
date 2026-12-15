"""Redis store for orchestration runs and inventory lots (replaces ``scm.order_orchestration_runs`` and ``scm.inventory_lots``).

``upsert`` keeps the SQL upsert's COALESCE rules (plant, plant_source, date_proposal_id, inventory_result, summary keep their
previous value when the new one is empty) and reproduces the trigger ``trg_orch_run_domain_event``: a new run, or a run whose
state changed, emits the domain event ``order.<state>`` (payload run_id, state, previous_state, failed_stage, summary).
Layout under REDIS_KEY_PREFIX: ``runs:rec:<run_id>`` JSON, ``runs:all`` and ``runs:order:<order_id>`` (zsets scored by
updated_at), ``runs:state:<state>`` (set of run ids); ``lots:rec:<lot_id>`` JSON, ``lots:run:<run_id>`` (set).
Returned rows use the old column names, with created_at/updated_at as aware datetimes.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable

_LOT_UPDATE = ("run_id", "qty", "status", "fg_origin_warehouse_id", "bom_id", "reserved_refs", "donor_orders",
               "proposal_id", "shortfalls", "next_agents", "flags")


def _row(rec: dict[str, Any]) -> dict[str, Any]:
    out = dict(rec)
    for f in ("created_at", "updated_at"):
        out[f] = datetime.fromtimestamp(float(rec[f]), UTC)
    return out


class RedisRunStore:
    # ---------------------------------------------------------------- writes
    def upsert(self, s: dict[str, Any]) -> dict[str, Any]:
        r = get_redis()
        rid, now = str(s["run_id"]), time.time()
        raw = r.get(key("runs", "rec", rid))
        old = json.loads(raw) if raw else None
        new_inv = to_jsonable(s.get("inventory_result")) if s.get("inventory_result") is not None else None
        if old is None:
            rec = {
                "run_id": rid, "order_id": s["order_id"], "event_id": s.get("event_id"), "plant_id": s.get("plant_id"),
                "plant_source": s.get("plant_source"), "state": s["state"], "failed_stage": s.get("failed_stage"),
                "date_proposal_id": s.get("date_proposal_id"), "inventory_result": new_inv,
                "pending_agents": list(s.get("pending_agents") or []),
                "pending_proposal_ids": list(s.get("pending_proposal_ids") or []),
                "skipped_steps": list(s.get("skipped_steps") or []), "summary": s.get("summary"),
                "last_error": s.get("last_error"), "created_at": now, "updated_at": now,
            }
        else:
            rec = dict(old)
            rec.update(
                plant_id=s.get("plant_id") or old.get("plant_id"),
                plant_source=s.get("plant_source") or old.get("plant_source"),
                state=s["state"], failed_stage=s.get("failed_stage"),
                date_proposal_id=s.get("date_proposal_id") or old.get("date_proposal_id"),
                inventory_result=new_inv if new_inv is not None else old.get("inventory_result"),
                pending_agents=list(s.get("pending_agents") or []),
                pending_proposal_ids=list(s.get("pending_proposal_ids") or []),
                skipped_steps=list(s.get("skipped_steps") or []),
                summary=s.get("summary") if s.get("summary") is not None else old.get("summary"),
                last_error=s.get("last_error"), updated_at=now,
            )
        pipe = r.pipeline()
        pipe.set(key("runs", "rec", rid), json.dumps(rec, default=str))
        pipe.zadd(key("runs", "all"), {rid: now})
        pipe.zadd(key("runs", "order", rec["order_id"]), {rid: now})
        if old and old["state"] != rec["state"]:
            pipe.srem(key("runs", "state", old["state"]), rid)
        pipe.sadd(key("runs", "state", rec["state"]), rid)
        pipe.execute()
        if old is None or old["state"] != rec["state"]:  # trigger equivalent
            from src.data.factory import get_domain_events

            get_domain_events().emit(
                event_type=f"order.{rec['state']}", entity_type="order", entity_id=rec["order_id"],
                order_id=rec["order_id"], plant_id=rec.get("plant_id"),
                payload={"run_id": rid, "state": rec["state"], "previous_state": old["state"] if old else None,
                         "failed_stage": rec.get("failed_stage"), "summary": rec.get("summary")},
            )
        for lot in (s.get("inventory_result") or {}).get("lots") or []:
            self.upsert_lot(rid, s["order_id"], lot)
        return _row(rec)

    def upsert_lot(self, run_id: str, order_id: str, lot: dict[str, Any]) -> None:
        r = get_redis()
        raw = r.get(key("lots", "rec", lot["lot_id"]))
        now = time.time()
        if raw:
            rec = json.loads(raw)
            rec.update({f: to_jsonable(lot.get(f)) for f in _LOT_UPDATE if f != "run_id"}, run_id=run_id, updated_at=now)
            rec["qty"] = float(lot["qty"])
            for f in ("reserved_refs", "donor_orders", "shortfalls", "next_agents", "flags"):
                rec[f] = to_jsonable(lot.get(f) or [])
        else:
            rec = {
                "lot_id": lot["lot_id"], "run_id": run_id, "order_id": order_id, "order_item_id": lot["order_item_id"],
                "product_id": lot["product_id"], "qty": float(lot["qty"]), "source": lot["source"],
                "status": lot["status"], "fg_origin_warehouse_id": lot.get("fg_origin_warehouse_id"),
                "bom_id": lot.get("bom_id"), "proposal_id": lot.get("proposal_id"), "created_at": now, "updated_at": now,
                **{f: to_jsonable(lot.get(f) or []) for f in ("reserved_refs", "donor_orders", "shortfalls", "next_agents", "flags")},
            }
        pipe = r.pipeline()
        pipe.set(key("lots", "rec", lot["lot_id"]), json.dumps(rec, default=str))
        pipe.sadd(key("lots", "run", run_id), lot["lot_id"])
        pipe.sadd(key("lots", "order", order_id), lot["lot_id"])
        pipe.execute()

    def set_date_proposal(self, run_id: str, proposal_id: str) -> None:
        """Link a date proposal to its run (no state change, so no order.* event)."""
        raw = get_redis().get(key("runs", "rec", run_id))
        if raw:
            rec = json.loads(raw)
            rec.update(date_proposal_id=proposal_id, updated_at=time.time())
            get_redis().set(key("runs", "rec", run_id), json.dumps(rec, default=str))

    def set_state(self, run_id: str, state: str) -> dict[str, Any] | None:
        """Move a run to ``state`` (confirmed / rejected ...) and emit ``order.<state>`` like the run trigger."""
        raw = get_redis().get(key("runs", "rec", run_id))
        if not raw:
            return None
        rec = json.loads(raw)
        return self.upsert({**rec, "inventory_result": None, "state": state, "failed_stage": rec.get("failed_stage")})

    # ---------------------------------------------------------------- reads
    def _load(self, ids: list[str]) -> list[dict[str, Any]]:
        r = get_redis()
        return [json.loads(x) for x in (r.mget([key("runs", "rec", i) for i in ids]) if ids else []) if x]

    def get(self, run_id: str) -> dict[str, Any] | None:
        recs = self._load([run_id])
        return _row(recs[0]) if recs else None

    def latest_for_order(self, order_id: str) -> dict[str, Any] | None:
        ids = get_redis().zrevrange(key("runs", "order", order_id), 0, 0)
        recs = self._load(ids)
        return _row(recs[0]) if recs else None

    def for_order_event(self, order_id: str, event_id: Any) -> dict[str, Any] | None:
        """Latest run of ``order_id`` created for outbox event ``event_id``."""
        ids = get_redis().zrevrange(key("runs", "order", order_id), 0, -1)
        for rec in self._load(ids):
            if rec.get("event_id") == event_id:
                return _row(rec)
        return None

    def runs_for_order(self, order_id: str) -> list[dict[str, Any]]:
        return [_row(x) for x in self._load(get_redis().zrevrange(key("runs", "order", order_id), 0, -1))]

    def awaiting(
        self,
        *,
        proposal_ids: list[str] | None = None,
        order_ids: list[str] | None = None,
        state: str = "awaiting_planner_approval",
    ) -> list[dict[str, Any]]:
        """Runs in ``state`` that wait on any of ``proposal_ids`` or belong to any of ``order_ids``, oldest first."""
        ids = sorted(get_redis().smembers(key("runs", "state", state)))
        want_p, want_o = set(proposal_ids or []), set(order_ids or [])
        rows = [
            x for x in self._load(ids)
            if (want_p & set(x.get("pending_proposal_ids") or [])) or (x["order_id"] in want_o)
        ]
        return [_row(x) for x in sorted(rows, key=lambda x: x["updated_at"])]

    def recent(self, limit: int = 8) -> list[dict[str, Any]]:
        return [_row(x) for x in self._load(get_redis().zrevrange(key("runs", "all"), 0, limit - 1))]

    def stuck_count(self, minutes: int = 30) -> int:
        cutoff = time.time() - minutes * 60
        ids = get_redis().zrangebyscore(key("runs", "all"), "-inf", cutoff)
        return sum(1 for x in self._load(ids) if x["state"] in ("received", "inventory_check", "pending_other_agents"))

    def counts_since(self, hours: int) -> dict[str, int]:
        since = time.time() - hours * 3600
        recs = [x for x in self._load(get_redis().zrange(key("runs", "all"), 0, -1)) if x["created_at"] >= since]
        orders = {x["order_id"] for x in recs}
        return {
            "orders": len(orders),
            "confirmed": len({x["order_id"] for x in recs if x["state"] == "confirmed"}),
            "needs_attention": len({x["order_id"] for x in recs if x["state"] in ("failed", "needs_planner_attention")}),
        }

    def lots_for_run(self, run_id: str) -> list[dict[str, Any]]:
        r = get_redis()
        ids = sorted(r.smembers(key("lots", "run", run_id)))
        return [json.loads(x) for x in (r.mget([key("lots", "rec", i) for i in ids]) if ids else []) if x]
