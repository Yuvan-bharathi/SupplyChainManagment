"""Redis inventory state: check plans, check runs, the live stock overlay, reservations, alerts and the unmapped-product queue.

Stock model: manufacturing360 is read-only, so the *base* quantities live in the Redis reference collections
(``finished_goods_stock``, ``inventory_stock``, loaded by ``src.data.m360``) and everything the agents change lives in a
small *overlay* (``stockx:<kind>:<id>`` hash with float deltas per bucket). The effective row is ``base + overlay``.
The per-plant advisory lock of the Postgres version (``pg_advisory_xact_lock(hashtext(plant))``) is a Redis lock
(``lock:plant:<plant>``) taken around read-check-write sections, so concurrent orders cannot oversell.
Layout under REDIS_KEY_PREFIX: ``inv:plan:<id>`` (7-day TTL), ``inv:run:<request_id>``, ``resv:<kind>:<id>``,
``resv:order:<order_id>`` (set of ``kind:id``), ``stockx:fg|rm:<id>``, ``alert:<id>``, ``repl:<id>``, ``unmapped:<order>|<item>``.
Known deviation: reservations are soft counters on the overlay; hard allocations/commits arrive with the allocation slice.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from src.data import refstore
from src.data.redis_client import get_redis, key
from src.data.redis_lock import named_lock
from src.platform.db import to_jsonable

PLAN_TTL_S = 7 * 24 * 3600
_BUCKETS = ("on_hand", "allocated", "reserved", "damaged_rejected", "blocked", "qc_hold", "in_transit")


def _now() -> float:
    return time.time()


class RedisInventoryStore:
    # ------------------------------------------------------------------ plans
    def create_plan(self, plan_id: str, request_id: str, order_id: str, payload: dict[str, Any], expires_at: datetime) -> None:
        rec = {"plan_id": plan_id, "request_id": request_id, "order_id": order_id, "payload": to_jsonable(payload),
               "status": "draft", "created_at": _now(), "expires_at": expires_at.timestamp()}
        get_redis().set(key("inv", "plan", plan_id), json.dumps(rec, default=str), ex=PLAN_TTL_S)

    def get_plan(self, plan_id: str) -> dict[str, Any] | None:
        raw = get_redis().get(key("inv", "plan", plan_id))
        return json.loads(raw) if raw else None

    def save_plan(self, plan_id: str, *, payload: dict[str, Any] | None = None, status: str | None = None) -> None:
        rec = self.get_plan(plan_id)
        if rec is None:
            raise ValueError(f"Plan '{plan_id}' not found.")
        if payload is not None:
            rec["payload"] = to_jsonable(payload)
        if status is not None:
            rec["status"] = status
        get_redis().set(key("inv", "plan", plan_id), json.dumps(rec, default=str), ex=PLAN_TTL_S)

    # ------------------------------------------------------------------ check runs (inventory_check_runs)
    def get_run(self, request_id: str) -> dict[str, Any] | None:
        raw = get_redis().get(key("inv", "run", request_id))
        return json.loads(raw) if raw else None

    def upsert_run(self, request_id: str, *, create_fields: dict[str, Any], update_fields: dict[str, Any]) -> dict[str, Any]:
        """Insert with ``create_fields`` or, when the request already has a run, apply only ``update_fields``."""
        r = get_redis()
        rec = self.get_run(request_id)
        if rec is None:
            rec = {"run_id": f"RUN-INV-{uuid.uuid4().hex[:12].upper()}", "request_id": request_id, "created_at": _now(),
                   **to_jsonable(create_fields)}
            r.zadd(key("inv", "runs"), {request_id: rec["created_at"]})
        else:
            rec.update(to_jsonable(update_fields))
        r.set(key("inv", "run", request_id), json.dumps(rec, default=str))
        return rec

    # ------------------------------------------------------------------ stock views (base + overlay)
    def _overlays(self, kind: str, row_ids: list[Any]) -> list[dict[str, float]]:
        """Overlay hashes for many rows in one round trip."""
        if not row_ids:
            return []
        pipe = get_redis().pipeline(transaction=False)
        for rid in row_ids:
            pipe.hgetall(key("stockx", kind, rid))
        return [{k: float(v) for k, v in raw.items()} for raw in pipe.execute()]

    @staticmethod
    def _apply(base: dict[str, Any], overlay: dict[str, float]) -> dict[str, Any]:
        row = dict(base)
        for k, v in overlay.items():
            row[k] = float(row.get(k) or 0) + v
        for b in _BUCKETS:
            row[b] = float(row.get(b) or 0)
        return row

    def fg_rows(self, plant_id: str | None = None) -> list[dict[str, Any]]:
        rows = [r for r in refstore.all_rows("finished_goods_stock") if plant_id is None or r.get("plant_id") == plant_id]
        return [self._apply(r, o) for r, o in zip(rows, self._overlays("fg", [r["fg_stock_id"] for r in rows]), strict=True)]

    def rm_rows(self, plant_id: str | None = None, material_ids: list[str] | None = None) -> list[dict[str, Any]]:
        lots = {x["lot_id"]: x for x in refstore.all_rows("material_lots")}
        rows = [r for r in refstore.all_rows("inventory_stock")
                if (plant_id is None or r.get("plant_id") == plant_id)
                and (material_ids is None or r["material_id"] in material_ids)]
        out = []
        for r, o in zip(rows, self._overlays("rm", [r["stock_id"] for r in rows]), strict=True):
            row = self._apply(r, o)
            row["expiry_date"] = (lots.get(r.get("lot_id")) or {}).get("expiry_date")
            out.append(row)
        # FEFO: earliest expiry first, rows without expiry last, then stock id
        return sorted(out, key=lambda x: (x["expiry_date"] is None, x["expiry_date"] or "", str(x["stock_id"])))

    def adjust(self, kind: str, row_id: Any, **deltas: float) -> None:
        pipe = get_redis().pipeline()
        for field, delta in deltas.items():
            pipe.hincrbyfloat(key("stockx", kind, row_id), field, float(delta))
        pipe.execute()

    @contextmanager
    def plant_lock(self, plant_id: str, *, wait_s: float = 120.0, ttl_ms: int = 120_000) -> Iterator[None]:
        """Mutual exclusion per plant (``SET NX PX`` to acquire, compare-and-delete to release; no Lua needed).

        Raises TimeoutError if the lock cannot be acquired within ``wait_s``; the lock also expires after ``ttl_ms``
        so a crashed worker can never block a plant forever."""
        with named_lock(f"plant:{plant_id}", wait_s=wait_s, ttl_ms=ttl_ms):
            yield

    # ------------------------------------------------------------------ reservations
    def _add_reservation(self, kind: str, rec: dict[str, Any]) -> str:
        r = get_redis()
        pipe = r.pipeline()
        pipe.set(key("resv", kind, rec["reservation_id"]), json.dumps(to_jsonable(rec), default=str))
        pipe.sadd(key("resv", "order", rec["order_id"]), f"{kind}:{rec['reservation_id']}")
        pipe.execute()
        return str(rec["reservation_id"])

    def reserve_fg(self, *, order_id: str, order_item_id: str, fg_stock_id: Any, qty: float, expires_at: datetime,
                   plan_id: str, plant_id: str) -> str:
        rid = f"RSV-FG-{uuid.uuid4().hex[:8].upper()}"
        self._add_reservation("fg", {
            "reservation_id": rid, "order_id": order_id, "order_item_id": order_item_id, "fg_stock_id": fg_stock_id,
            "quantity": float(qty), "reservation_type": "soft", "expires_at": expires_at.timestamp(), "released_at": None,
            "released_reason": None, "plan_id": plan_id, "plant_id": plant_id, "created_at": _now()})
        self.adjust("fg", fg_stock_id, reserved=qty)
        return rid

    def reserve_rm(self, *, order_id: str, order_item_id: str, stock_id: Any, qty: float, expires_at: datetime,
                   bom_id: str | None, plan_id: str, plant_id: str) -> str:
        rid = f"RSV-RM-{uuid.uuid4().hex[:8].upper()}"
        self._add_reservation("rm", {
            "reservation_id": rid, "order_id": order_id, "order_item_id": order_item_id, "stock_id": stock_id,
            "quantity": float(qty), "reservation_type": "soft", "expires_at": expires_at.timestamp(), "released_at": None,
            "released_reason": None, "bom_id": bom_id, "plan_id": plan_id, "plant_id": plant_id, "created_at": _now()})
        self.adjust("rm", stock_id, reserved=qty)
        return rid

    def reservations_for_order(self, order_id: str, *, active_only: bool = True, soft_only: bool = False) -> list[dict[str, Any]]:
        r = get_redis()
        out = []
        for ref in sorted(r.smembers(key("resv", "order", order_id))):
            kind, rid = ref.split(":", 1)
            raw = r.get(key("resv", kind, rid))
            if not raw:
                continue
            rec = {**json.loads(raw), "kind": kind}
            if active_only and rec.get("released_at") is not None:
                continue
            if soft_only and rec.get("reservation_type") != "soft":
                continue
            out.append(rec)
        return sorted(out, key=lambda x: x["reservation_id"])

    def active_reservations(self) -> list[dict[str, Any]]:
        """Every unreleased reservation (finished goods and raw material) with its ``kind``, ordered by reservation id."""
        r = get_redis()
        out = []
        for kind in ("fg", "rm"):
            keys = list(r.scan_iter(match=key("resv", kind, "RSV-*")))
            for raw in (r.mget(keys) if keys else []):
                if raw:
                    rec = json.loads(raw)
                    if rec.get("released_at") is None:
                        out.append({**rec, "kind": kind})
        return sorted(out, key=lambda x: x["reservation_id"])

    def release_reservation(self, kind: str, reservation_id: str, reason: str) -> dict[str, Any] | None:
        """Release one active reservation and return its stock; the caller holds the plant lock."""
        r = get_redis()
        raw = r.get(key("resv", kind, reservation_id))
        if not raw:
            return None
        rec = json.loads(raw)
        if rec.get("released_at") is not None:
            return None
        rec.update(released_at=_now(), released_reason=reason)
        r.set(key("resv", kind, reservation_id), json.dumps(rec, default=str))
        self.adjust(kind, rec["fg_stock_id"] if kind == "fg" else rec["stock_id"], reserved=-float(rec["quantity"]))
        return rec

    def restore_reservation(self, kind: str, reservation_id: str) -> None:
        """Undo ``release_reservation`` (compensation when a multi-step commit fails part way)."""
        r = get_redis()
        raw = r.get(key("resv", kind, reservation_id))
        if not raw:
            return
        rec = json.loads(raw)
        if rec.get("released_at") is None:
            return
        rec.update(released_at=None, released_reason=None)
        r.set(key("resv", kind, reservation_id), json.dumps(rec, default=str))
        self.adjust(kind, rec["fg_stock_id"] if kind == "fg" else rec["stock_id"], reserved=float(rec["quantity"]))

    def release_expired(self, now: float | None = None) -> dict[str, int]:
        """Release every active reservation past its TTL and return the stock (the hourly reservation cleaner).

        Each reservation is re-read under its plant's lock, so a concurrent release or re-run cannot double-count."""
        r = get_redis()
        now = time.time() if now is None else now
        candidates: dict[str, list[tuple[str, str]]] = {}
        for kind in ("fg", "rm"):
            for k in r.scan_iter(match=key("resv", kind, "RSV-*")):
                raw = r.get(k)
                if not raw:
                    continue
                rec = json.loads(raw)
                if rec.get("released_at") is None and float(rec.get("expires_at") or now) < now:
                    candidates.setdefault(str(rec.get("plant_id")), []).append((kind, rec["reservation_id"]))
        out = {"fg_released": 0, "rm_released": 0}
        for plant_id, refs in sorted(candidates.items()):
            with self.plant_lock(plant_id):
                for kind, rid in sorted(refs):
                    raw = r.get(key("resv", kind, rid))
                    if not raw:
                        continue
                    rec = json.loads(raw)
                    if rec.get("released_at") is not None:
                        continue
                    rec.update(released_at=_now(), released_reason="ttl_expired")
                    r.set(key("resv", kind, rid), json.dumps(rec, default=str))
                    self.adjust(kind, rec["fg_stock_id"] if kind == "fg" else rec["stock_id"], reserved=-float(rec["quantity"]))
                    out[f"{kind}_released"] += 1
        return out

    def release_soft_for_order(self, order_id: str, reason: str) -> int:
        """Release the order's active soft reservations and return the stock (amendment / rerun recalculation)."""
        r = get_redis()
        n = 0
        for rec in self.reservations_for_order(order_id, active_only=True, soft_only=True):
            kind = rec.pop("kind")
            rec.update(released_at=_now(), released_reason=reason)
            r.set(key("resv", kind, rec["reservation_id"]), json.dumps(rec, default=str))
            sid = rec["fg_stock_id"] if kind == "fg" else rec["stock_id"]
            self.adjust(kind, sid, reserved=-float(rec["quantity"]))
            n += 1
        return n

    # ------------------------------------------------------------------ alerts, proposals, unmapped queue
    def supersede_open_alerts(self, order_id: str) -> int:
        r = get_redis()
        n = 0
        for aid in r.smembers(key("alert", "order", order_id)):
            raw = r.get(key("alert", aid))
            rec = json.loads(raw) if raw else None
            if rec and rec.get("status") == "open":
                rec.update(status="superseded", updated_at=_now())
                r.set(key("alert", aid), json.dumps(rec, default=str))
                n += 1
        return n

    def add_shortage_alert(self, *, material_id: str, order_id: str, shortage_date: str, qty_short: float, plant_id: str,
                           run_id: str | None = None) -> str:
        aid = f"ALR-INV-{uuid.uuid4().hex[:8].upper()}"
        rec = {"alert_id": aid, "material_id": material_id, "order_id": order_id, "shortage_date": shortage_date,
               "qty_short": float(qty_short), "alert_type": "shortage", "status": "open", "run_id": run_id,
               "tenant_id": None, "plant_id": plant_id, "created_at": _now(), "updated_at": _now()}
        pipe = get_redis().pipeline()
        pipe.set(key("alert", aid), json.dumps(rec, default=str))
        pipe.sadd(key("alert", "order", order_id), aid)
        pipe.sadd(key("alert", "all"), aid)
        pipe.execute()
        return aid

    def add_replenishment(self, *, material_id: str, qty_needed: float, rationale: str, plant_id: str,
                          order_id: str | None = None) -> str:
        pid = f"PRP-INV-{uuid.uuid4().hex[:8].upper()}"
        rec = {"proposal_id": pid, "material_id": material_id, "qty_needed": float(qty_needed), "rationale": rationale,
               "status": "proposed", "run_id": None, "order_id": order_id, "tenant_id": None, "plant_id": plant_id, "created_at": _now(),
               "updated_at": _now()}
        pipe = get_redis().pipeline()
        pipe.set(key("repl", pid), json.dumps(rec, default=str))
        pipe.sadd(key("repl", "all"), pid)
        if order_id:
            pipe.sadd(key("repl", "order", order_id), pid)
        pipe.execute()
        return pid

    def replenishments_for_order(self, order_id: str) -> list[dict[str, Any]]:
        r = get_redis()
        ids = sorted(r.smembers(key("repl", "order", order_id)))
        return [json.loads(x) for x in (r.mget([key("repl", i) for i in ids]) if ids else []) if x]

    def alerts_for_order(self, order_id: str, status: str | None = None) -> list[dict[str, Any]]:
        r = get_redis()
        ids = sorted(r.smembers(key("alert", "order", order_id)))
        rows = [json.loads(x) for x in (r.mget([key("alert", i) for i in ids]) if ids else []) if x]
        return [a for a in rows if status is None or a.get("status") == status]

    def all_alerts(self) -> list[dict[str, Any]]:
        r = get_redis()
        ids = sorted(r.smembers(key("alert", "all")))
        return [json.loads(x) for x in (r.mget([key("alert", i) for i in ids]) if ids else []) if x]

    def open_alert_count(self) -> tuple[int, int]:
        """(open alerts, distinct orders affected) across all orders."""
        rows = self.all_alerts()
        open_rows = [a for a in rows if a.get("status") == "open"]
        return len(open_rows), len({a["order_id"] for a in open_rows})

    def latest_run_for_order(self, order_id: str) -> dict[str, Any] | None:
        """Newest inventory check run of the order that has a result (the ``inventory_check_runs`` lookup)."""
        r = get_redis()
        ids = r.zrevrange(key("inv", "runs"), 0, -1)
        for raw in (r.mget([key("inv", "run", i) for i in ids]) if ids else []):
            if raw:
                rec = json.loads(raw)
                if rec.get("order_id") == order_id and rec.get("result") is not None:
                    return rec
        return None

    def upsert_unmapped(self, item_id: str, order_id: str, sku: str | None, product_text: str) -> None:
        rec = {"item_id": item_id, "order_id": order_id, "sku": sku, "product_text": product_text, "status": "open",
               "created_at": _now(), "resolved_by": None, "resolved_at": None}
        pipe = get_redis().pipeline()
        pipe.set(key("unmapped", f"{order_id}|{item_id}"), json.dumps(rec, default=str))
        pipe.sadd(key("unmapped", "all"), f"{order_id}|{item_id}")
        pipe.execute()

    def unmapped_all(self) -> list[dict[str, Any]]:
        r = get_redis()
        ids = sorted(r.smembers(key("unmapped", "all")))
        return [json.loads(x) for x in (r.mget([key("unmapped", i) for i in ids]) if ids else []) if x]

    def unmapped_open(self) -> list[dict[str, Any]]:
        return [x for x in self.unmapped_all() if x.get("status") == "open"]

    # ------------------------------------------------------------------ lots written by the inventory result
    def save_lots(self, order_id: str, lots: list[dict[str, Any]]) -> None:
        """Upsert the order's lots; lots not in this result and still positive are zeroed and flagged superseded."""
        r = get_redis()
        now = _now()
        active = {lot["lot_id"] for lot in lots}
        for lot in lots:
            raw = r.get(key("lots", "rec", lot["lot_id"]))
            rec = json.loads(raw) if raw else {"lot_id": lot["lot_id"], "run_id": None, "created_at": now}
            rec.update({
                "order_id": order_id, "order_item_id": lot["order_item_id"], "product_id": lot["product_id"],
                "qty": float(lot["qty"]), "source": lot["source"], "status": lot["status"],
                "fg_origin_warehouse_id": lot.get("fg_origin_warehouse_id"), "bom_id": lot.get("bom_id"),
                "proposal_id": lot.get("proposal_id"), "updated_at": now,
                **{f: to_jsonable(lot.get(f) or []) for f in ("reserved_refs", "donor_orders", "shortfalls", "next_agents", "flags")},
            })
            r.set(key("lots", "rec", lot["lot_id"]), json.dumps(rec, default=str))
            r.sadd(key("lots", "order", order_id), lot["lot_id"])
        for lid in r.smembers(key("lots", "order", order_id)):
            if lid in active:
                continue
            raw = r.get(key("lots", "rec", lid))
            rec = json.loads(raw) if raw else None
            if rec and float(rec.get("qty") or 0) > 0:
                rec.update(qty=0.0, flags=[*(rec.get("flags") or []), "superseded"], updated_at=now)
                r.set(key("lots", "rec", lid), json.dumps(rec, default=str))

    def lots_for_order(self, order_id: str) -> list[dict[str, Any]]:
        r = get_redis()
        ids = sorted(r.smembers(key("lots", "order", order_id)))
        return [json.loads(x) for x in (r.mget([key("lots", "rec", i) for i in ids]) if ids else []) if x]


def iso_now() -> str:
    return datetime.now(UTC).isoformat()
