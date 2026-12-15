"""Order change requests on the hybrid backend: same lifecycle as ``src.agents.order_changes.service`` with the requests in a
Redis document store (``order_change_requests``) and the orders, reservations, planning holds and proposals in their Redis stores.

Order writes go through ``RedisOrderStore.update`` / ``update_item``, which enqueue ``order_amended`` exactly as the old
database triggers did, so a date or quantity change re-runs the pipeline without an explicit enqueue here.
"""

from __future__ import annotations

import re
import time
import uuid
from datetime import date
from typing import Any

from src.data.factory import (
    get_date_proposal_store,
    get_doc_store,
    get_inventory_store,
    get_order_store,
    get_planning_store,
    get_run_store,
)
from src.data.redis_lock import named_lock
from src.data.redis_orders import order_code
from src.platform.errors import AppError, ErrorCode
from src.platform.events import emit_event

_OPEN_PROPOSALS = ("ready_for_review", "provisional", "needs_planner_attention")


def _store() -> Any:
    return get_doc_store("order_change_requests")


def _email_domain(addr: str) -> str:
    m = re.search(r"@([\w.-]+)", addr or "")
    return m.group(1).lower() if m else ""


def match_order(intent: Any, sender: str) -> tuple[str | None, float, str]:
    orders = get_order_store()
    for ref in intent.order_refs:
        rec = orders.get(ref)
        if rec:
            return order_code(rec), 0.98, "order_reference"
    sender_domain = _email_domain(sender)
    for po in intent.po_numbers:
        hits: list[dict[str, Any]] = []
        for o in orders.list_orders():
            if str(o.get("customer_po_no") or o.get("po_number") or "").upper() != po:
                continue
            if (o.get("status") or "") in ("cancelled", "rejected"):
                continue
            email = orders.get_email(o["email_message_id"]) if o.get("email_message_id") else None
            hits.append({"order_id": order_code(o), "sender": (email or {}).get("sender"), "id": int(o["id"])})
        hits.sort(key=lambda h: -h["id"])
        if len(hits) == 1:
            same_domain = sender_domain and _email_domain(hits[0].get("sender") or "") == sender_domain
            return hits[0]["order_id"], (0.95 if same_domain else 0.75), "po_number"
        if len(hits) > 1:
            same = [h for h in hits if sender_domain and _email_domain(h.get("sender") or "") == sender_domain]
            if len(same) == 1:
                return same[0]["order_id"], 0.85, "po_number+sender_domain"
            return None, 0.3, "ambiguous_po"
    return None, 0.0, "no_match"


def assess_impact(order_id: str) -> dict[str, Any]:
    resv = get_inventory_store().reservations_for_order(order_id, active_only=True)

    def _n(kind: str, soft: bool) -> int:
        return sum(1 for r in resv if r["kind"] == kind and ((r.get("reservation_type") or "soft") == "soft") == soft)

    run = get_run_store().latest_for_order(order_id)
    props = [p for p in get_date_proposal_store().for_order(order_id) if p.get("status") != "superseded"]
    latest = max(props, key=lambda p: str(p.get("created_at")), default=None)
    res: dict[str, Any] = {
        "rm_soft": _n("rm", True), "rm_hard": _n("rm", False), "fg_soft": _n("fg", True), "fg_hard": _n("fg", False),
        "planning_holds": _planning_holds(order_id),
        "workflow_state": (run or {}).get("state"),
        "date_status": (latest or {}).get("status"),
    }
    in_production = int(res["rm_hard"]) + int(res["fg_hard"]) > 0
    notes = []
    if in_production:
        notes.append("Order holds hard reservations (in production): cancellation/reduction needs manual handling.")
    if res["date_status"] == "confirmed":
        notes.append("A delivery date was already confirmed to the customer; a change confirmation email is recommended.")
    return {**res, "in_production": in_production, "notes": notes}


def _planning_holds(order_id: str) -> int:
    store = get_planning_store()
    fn = getattr(store, "held_count_for_order", None)
    return int(fn(order_id)) if fn else 0


def create(*, change_id: str, order_id: str | None, source: str, email_message_id: str | None, change_type: str,
           po_number: str | None, requested_changes: list[dict[str, Any]], impact: dict[str, Any], match_confidence: float,
           status: str, actor: str) -> dict[str, Any] | None:
    store = _store()
    if email_message_id:
        from src.data.redis_client import get_redis, key

        # the old UNIQUE (email_message_id): one change request per email
        if not get_redis().set(key("order_change_requests", "email", email_message_id), change_id, nx=True):
            existing = get_redis().get(key("order_change_requests", "email", email_message_id))
            return store.get(existing)
    rec = {"change_id": change_id, "order_id": order_id, "source": source, "email_message_id": email_message_id,
           "change_type": change_type, "po_number": po_number, "requested_changes": requested_changes, "impact": impact,
           "match_confidence": match_confidence, "status": status, "decided_by": None, "decided_at": None,
           "applied_at": None, "decision_note": None}
    store.put(change_id, rec)
    emit_event(None, event_type="order_change.detected", entity_type="order_change", entity_id=change_id,
               order_id=order_id, payload={"change_type": change_type, "status": status,
                                           "match_basis": impact.get("match_basis")}, actor=actor)
    return store.get(change_id)


def release_order_holds(order_id: str, reason: str) -> dict[str, int]:
    inv = get_inventory_store()
    soft = inv.reservations_for_order(order_id, active_only=True, soft_only=True)
    fg = sum(1 for r in soft if r["kind"] == "fg")
    inv.release_soft_for_order(order_id, reason)
    holds = get_planning_store().release(order_id)
    return {"fg_released": fg, "rm_released": len(soft) - fg, "planning_holds_released": int(holds or 0)}


def _apply(req: dict[str, Any]) -> dict[str, Any]:
    oid = req["order_id"]
    ctype = req["change_type"]
    changes = req.get("requested_changes") or []
    orders = get_order_store()
    if orders.get(oid) is None:
        raise AppError(ErrorCode.NOT_FOUND, f"Order '{oid}' not found.")
    impact = assess_impact(oid)
    result: dict[str, Any] = {"order_id": oid, "change_type": ctype}

    if ctype == "cancel":
        if impact["in_production"]:
            raise AppError(ErrorCode.INVALID_STATE, "Order is in production (hard reservations); cancel it manually.")
        result["released"] = release_order_holds(oid, "order_cancelled")
        orders.update(oid, {"status": "cancelled"})
        props = get_date_proposal_store()
        for p in props.for_order(oid):
            if p.get("status") in _OPEN_PROPOSALS:
                props.set_status(p["proposal_id"], "superseded")
        return result

    if ctype == "date_change":
        new = next((c.get("new") for c in changes if c.get("field") == "requested_date" and c.get("new")), None)
        if not new:
            raise AppError(ErrorCode.VALIDATION_ERROR, "No new requested date in the change request.")
        new_d = date.fromisoformat(str(new)[:10])
        orders.update(oid, {"requested_date": new_d.isoformat()})  # enqueues order_amended (trigger rule)
        result["requested_date"] = new_d.isoformat()
        return result

    if ctype == "quantity_change":
        qty_changes = [c for c in changes if c.get("field") == "quantity" and c.get("new") is not None]
        if not qty_changes:
            raise AppError(ErrorCode.VALIDATION_ERROR, "No new quantity in the change request.")
        if impact["in_production"]:
            raise AppError(ErrorCode.INVALID_STATE, "Order is in production (hard reservations); change quantities manually.")
        items = orders.items(oid)
        plan: list[tuple[dict[str, Any], float]] = []
        for c in qty_changes:
            target = None
            if c.get("product"):
                p = str(c["product"]).lower()
                target = next((it for it in items if p in str(it.get("product") or "").lower()
                               or p == str(it.get("sku") or "").lower()), None)
            if target is None and len(items) == 1:
                target = items[0]
            if target is None:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Cannot tell which line the quantity change applies to; edit it manually.",
                               details={"change": c, "lines": [i["item_id"] for i in items]})
            new_q = float(c["new"])
            if new_q <= 0:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Quantity must be positive; use a cancel/line_remove request instead.")
            plan.append((target, new_q))
        # validate every line first, then release holds and write (the item write enqueues order_amended)
        result["released"] = release_order_holds(oid, "order_amended")
        applied = []
        for target, new_q in plan:
            orders.update_item(oid, target["item_id"], {"quantity": new_q})
            applied.append({"item_id": target["item_id"], "old": target["quantity"], "new": new_q})
        result["applied"] = applied
        return result

    raise AppError(ErrorCode.INVALID_STATE, f"Change type '{ctype}' must be applied manually; mark it applied after editing.")


def decide(*, change_id: str, approve: bool, actor: str, note: str = "") -> dict[str, Any]:
    store = _store()
    with named_lock(f"order_change:{change_id}", wait_s=10):
        req = store.get(change_id)
        if not req:
            raise AppError(ErrorCode.NOT_FOUND, f"Change request '{change_id}' not found.")
        if req["status"] != "pending_review":
            raise AppError(ErrorCode.INVALID_STATE, f"Change request is '{req['status']}'.")
        now = time.time()
        if not approve:
            store.update(change_id, status="rejected", decided_by=actor, decided_at=now, decision_note=note)
            emit_event(None, event_type="order_change.rejected", entity_type="order_change", entity_id=change_id,
                       order_id=req["order_id"], payload={"note": note}, actor=actor)
            return {"change_id": change_id, "status": "rejected"}
        result = _apply(req)
        store.update(change_id, status="applied", decided_by=actor, decided_at=now, applied_at=now, decision_note=note)
        emit_event(None, event_type="order_change.applied", entity_type="order_change", entity_id=change_id,
                   order_id=req["order_id"], payload=result, actor=actor)
    return {"change_id": change_id, "status": "applied", "result": result}


def assign(*, change_id: str, order_id: str, actor: str) -> dict[str, Any]:
    if get_order_store().get(order_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
    impact = assess_impact(order_id)
    store = _store()
    with named_lock(f"order_change:{change_id}", wait_s=10):
        req = store.get(change_id)
        if not req or req.get("status") != "unmatched":
            raise AppError(ErrorCode.INVALID_STATE, "Only unmatched change requests can be assigned.")
        store.update(change_id, order_id=order_id, status="pending_review", match_confidence=1.0,
                     impact={**(req.get("impact") or {}), **impact, "match_basis": f"manual:{actor}"})
    return {"change_id": change_id, "order_id": order_id, "status": "pending_review"}


def list_changes(status: str, order_id: str | None) -> list[dict[str, Any]]:
    rows = _store().by_index("status", status)
    return [r for r in rows if order_id is None or r.get("order_id") == order_id]


def new_change_id() -> str:
    return f"CHG-{uuid.uuid4().hex[:10].upper()}"
