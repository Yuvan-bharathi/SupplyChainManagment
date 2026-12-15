"""Planner approval of allocation proposals on the hybrid backend (Redis), mirroring ``src.services.allocation_approval``.

The Postgres version did everything in one transaction with row locks. Here the stock moves run under the plant lock (the
same lock every reservation write takes), the proposal under its own lock, and every reservation change is recorded so a
failure part way through is undone (released reservations restored, new ones released) before the error propagates.
Hard reservations and started orders are never touched; no write goes to manufacturing360.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.config import get_settings
from src.data import allocation_hybrid as ah
from src.data.factory import get_inventory_store
from src.data.redis_lock import named_lock
from src.engine.allocation_cost import evaluate_allocation_option
from src.engine.inventory_engine import INTAKE_ELIGIBLE_STATUSES, parse_date, to_decimal
from src.logging_setup import setup_logger

logger = setup_logger("allocation_approval")

FG_PREFIX = "FG:"


def _iso(d: dict[str, Any]) -> dict[str, Any]:
    out = dict(d)
    for k in ("created_at", "expires_at", "decided_at", "updated_at"):
        if isinstance(out.get(k), datetime):
            out[k] = out[k].isoformat()
    return out


def list_proposals(status_filter: str | None) -> list[dict[str, Any]]:
    return [_iso(p) for p in ah.list_proposals(status_filter)]


def get_proposal_detail(proposal_id: str) -> dict[str, Any] | None:
    p = ah.proposal_with_conflict(proposal_id.strip())
    return _iso(p) if p else None


def reopen_conflict_if_orders_open(conflict_id: str) -> bool:
    c = ah.conflicts().get(conflict_id)
    if not c or not c.get("order_ids"):
        return False
    if ah.open_order_count(list(c["order_ids"]), set(INTAKE_ELIGIBLE_STATUSES | {"confirmed", "promised"})) > 0:
        ah.set_conflict_status(conflict_id, "open")
        return True
    ah.set_conflict_status(conflict_id, "expired")
    return False


def _pool_sig(ctx: Any) -> str:
    parts = []
    for mid in sorted(ctx.movable_pool.keys()):
        eta = ctx.inbound_eta.get(mid)
        parts.append(f"{mid}:{ctx.movable_pool[mid]}:{eta.isoformat() if eta is not None else 'NONE'}")
    return "|".join(parts)


class _Journal:
    """Reservation changes made during one approval, so they can be undone if a later step fails."""

    def __init__(self) -> None:
        self.released: list[tuple[str, str]] = []
        self.created: list[tuple[str, str]] = []

    def undo(self) -> None:
        inv = get_inventory_store()
        for kind, rid in reversed(self.created):
            inv.release_reservation(kind, rid, "allocation_rollback")
        for kind, rid in reversed(self.released):
            inv.restore_reservation(kind, rid)


def approve(proposal_id: str, option_id: str, decided_by: str, note: str, confirmations: list[str] | None,
            eval_date: date) -> dict[str, Any]:
    """Returns the approval result, or ``{"_expired": (conflict_id, iso)}`` / ``{"_stale": ...}`` for the caller to finish."""
    from src.mcp_servers.allocation_server import build_conflict_context

    settings = get_settings()
    confs_lower = [c.strip().lower() for c in (confirmations or []) if c.strip()]
    with named_lock(f"proposal:{proposal_id}", wait_s=30):
        prop = ah.proposal_with_conflict(proposal_id)
        if not prop:
            raise ValueError(f"Proposal '{proposal_id}' not found.")
        if prop["status"] == "approved":
            if prop["decision_option"] == option_id:
                return {"proposal_id": proposal_id, "conflict_id": prop["conflict_id"], "status": "approved",
                        "decision_option": option_id, "idempotent": True}
            raise ValueError(f"Proposal '{proposal_id}' already approved with option '{prop['decision_option']}', "
                             f"cannot re-approve '{option_id}'.")
        if prop["status"] != "pending_approval":
            raise ValueError(f"Proposal '{proposal_id}' has status '{prop['status']}' and cannot be approved.")
        if prop.get("expires_at") and prop["expires_at"] < datetime.now(UTC):
            ah.update_proposal(proposal_id, status="expired")
            if reopen_conflict_if_orders_open(prop["conflict_id"]):
                return {"_expired": (prop["conflict_id"], prop["expires_at"].isoformat())}
            raise ValueError(f"Proposal '{proposal_id}' expired at {prop['expires_at'].isoformat()} (no open orders remain).")

        chosen = next((o for o in prop.get("options") or [] if o.get("option_id") == option_id), None)
        if not chosen:
            raise ValueError(f"Option '{option_id}' not found in proposal '{proposal_id}'.")
        for req_c in chosen.get("needs_planner_confirmation") or []:
            sub_tok = str(req_c).split()[-1].lower()
            if not any(sub_tok in c or str(req_c).lower() in c for c in confs_lower):
                raise ValueError(f"Missing required confirmation '{req_c}' in confirmations={confirmations}.")

        plant_id = prop["plant_id"]
        allocs = chosen.get("allocations") or []
        all_mats = set(prop.get("material_ids") or [])
        for al in allocs:
            all_mats.add(al["material_id"])
            if (al.get("substitute") or {}).get("substitute_material_id"):
                all_mats.add(al["substitute"]["substitute_material_id"])
        lock_fg = sorted({m[len(FG_PREFIX):] for m in all_mats if m.startswith(FG_PREFIX)})
        lock_rm = sorted({m for m in all_mats if not m.startswith(FG_PREFIX)})

        inv = get_inventory_store()
        with inv.plant_lock(plant_id):
            live_ctx, _ = build_conflict_context(None, prop["conflict_id"], eval_date)
            live_eval = evaluate_allocation_option(live_ctx, allocs)
            prev_sig = (prop.get("baselines") or {}).get("pool_sig")
            live_sig = _pool_sig(live_ctx)
            if (not live_eval["valid"]) or (bool(prev_sig) and prev_sig != live_sig):
                reason = "; ".join(live_eval["errors"]) if live_eval["errors"] else f"Pool/ETA changed ({prev_sig} -> {live_sig})"
                ah.update_proposal(proposal_id, status="stale", decided_by=decided_by, decided_at=datetime.now(UTC),
                                   decision_note=f"STALE: {reason}")
                return {"_stale": (prop["conflict_id"], list(prop.get("material_ids") or []), plant_id)}

            journal = _Journal()
            try:
                result = _commit(prop, proposal_id, option_id, decided_by, note, allocs, live_ctx, live_eval, plant_id,
                                 lock_fg, lock_rm, confs_lower, eval_date, settings, journal)
            except Exception:
                journal.undo()
                raise
    return result


def _commit(prop: dict[str, Any], pid: str, option_id: str, decided_by: str, note: str, allocs: list[dict[str, Any]],
            live_ctx: Any, live_eval: dict[str, Any], plant_id: str, lock_fg: list[str], lock_rm: list[str],
            confs_lower: list[str], eval_date: date, settings: Any, journal: _Journal) -> dict[str, Any]:
    inv = get_inventory_store()
    now = datetime.now(UTC)
    res_expires = now + timedelta(days=settings.reservation_ttl_days)
    competing = {o.order_id for o in live_ctx.orders}
    old_soft = {(o.order_id, mid): sq for o in live_ctx.orders for mid, sq in o.soft_held.items()}

    # release competing orders' soft reservations on the affected stock (never hard ones)
    rm_rows = inv.rm_rows(plant_id, lock_rm) if lock_rm else []
    rm_ids = {str(r["stock_id"]) for r in rm_rows}
    fg_rows = [r for r in inv.fg_rows(plant_id) if r["product_id"] in lock_fg] if lock_fg else []
    fg_ids = {str(r["fg_stock_id"]) for r in fg_rows}
    for r in inv.active_reservations():
        if r["order_id"] not in competing or (r.get("reservation_type") or "soft") != "soft":
            continue
        ref = str(r["stock_id"]) if r["kind"] == "rm" else str(r["fg_stock_id"])
        if ref in (rm_ids if r["kind"] == "rm" else fg_ids) and inv.release_reservation(r["kind"], r["reservation_id"],
                                                                                         "allocation_reallocated"):
            journal.released.append((r["kind"], r["reservation_id"]))

    # free stock after the release: RM in FEFO order without expired lots, FG by stock id
    avail_rm: dict[str, list[dict[str, Any]]] = {}
    for r in inv.rm_rows(plant_id, lock_rm) if lock_rm else []:
        exp = parse_date(r.get("expiry_date"))
        if exp is not None and exp < eval_date:
            continue
        avail_rm.setdefault(r["material_id"], []).append({"stock_id": r["stock_id"], "avail": max(Decimal(0), ah._free(r))})
    avail_fg: dict[str, list[dict[str, Any]]] = {}
    for r in sorted((x for x in inv.fg_rows(plant_id) if x["product_id"] in lock_fg), key=lambda x: str(x["fg_stock_id"])):
        avail_fg.setdefault(f"{FG_PREFIX}{r['product_id']}", []).append({"fg_stock_id": r["fg_stock_id"],
                                                                        "avail": max(Decimal(0), ah._free(r))})

    def reserve(oid: str, res: str, qty: Decimal) -> list[str]:
        rem, ids = qty, []
        buckets = avail_fg.get(res, []) if res.startswith(FG_PREFIX) else avail_rm.get(res, [])
        for b in buckets:
            if rem <= 0:
                break
            take = min(rem, b["avail"])
            if take <= 0:
                continue
            if res.startswith(FG_PREFIX):
                rid = inv.reserve_fg(order_id=oid, order_item_id=f"ITM-{oid}", fg_stock_id=b["fg_stock_id"], qty=float(take),
                                     expires_at=res_expires, plan_id=f"ALLOC-{pid}", plant_id=plant_id)
                journal.created.append(("fg", rid))
            else:
                rid = inv.reserve_rm(order_id=oid, order_item_id=f"ITM-{oid}", stock_id=b["stock_id"], qty=float(take),
                                     expires_at=res_expires, bom_id=None, plan_id=f"ALLOC-{pid}", plant_id=plant_id)
                journal.created.append(("rm", rid))
            b["avail"] -= take
            rem -= take
            ids.append(rid)
        if rem > Decimal("0.001"):
            what = "FG stock" if res.startswith(FG_PREFIX) else "stock"
            raise ValueError(f"Insufficient live {what} while committing {res} for {oid} (short {rem}).")
        return ids

    events: list[tuple[str, str, dict[str, Any]]] = []
    recipients: set[str] = set()
    displaced: dict[str, list[str]] = {}
    shortfall_tot: dict[str, Decimal] = {}
    for al in allocs:
        oid, mid = al["order_id"], al["material_id"]
        from_stk = to_decimal(al.get("from_stock_qty", 0))
        shortfall_tot[oid] = shortfall_tot.get(oid, Decimal(0)) + to_decimal(al.get("shortfall_qty", 0))
        new_ids = reserve(oid, mid, from_stk) if from_stk > 0 else []
        sub = al.get("substitute") or {}
        sub_qty = to_decimal(sub.get("qty", 0))
        if sub_qty > 0 and sub.get("substitute_material_id"):
            new_ids.extend(reserve(oid, sub["substitute_material_id"], sub_qty))
            if sub.get("substitute_id") and not any(str(sub["substitute_id"]).lower() in c for c in confs_lower):
                row = next((s for s in live_ctx.substitutes if s.substitute_id == sub["substitute_id"]), None)
                if row and row.requires_customer_approval:
                    events.append((oid, "awaiting_substitute_approval",
                                   {"substitute_id": sub["substitute_id"], "qty": float(sub_qty)}))
        before = old_soft.get((oid, mid), Decimal(0))
        if from_stk > before:
            recipients.add(oid)
            events.append((oid, "reallocated_in", {"material_id": mid, "old_qty": float(before), "new_qty": float(from_stk),
                                                   "reservation_ids": new_ids}))
        elif from_stk < before:
            displaced.setdefault(oid, []).append(mid)
            events.append((oid, "reallocated_out", {"material_id": mid, "old_qty": float(before), "new_qty": float(from_stk)}))
    delays = live_eval.get("delay_days", {})
    for oid, tot in shortfall_tot.items():
        d_days = int(delays.get(oid, 0))
        if tot > 0 or d_days > 0:
            events.append((oid, "promise_at_risk", {"shortfall_qty": float(tot), "indicative_delay_days": d_days}))

    # every stock move succeeded: record events, queue donor re-runs, close the proposal and conflict
    for oid, etype, payload in events:
        ah.add_event(oid, etype, pid, payload)
    donor_events = []
    for donor in sorted(displaced):
        mats = sorted(set(displaced[donor]))
        dedupe = f"donor_reallocated:{pid}:{donor}"
        ev_id = ah.enqueue_donor_rerun(donor, mats, plant_id, dedupe, {
            "proposal_id": pid, "conflict_id": prop["conflict_id"], "recipient_order_ids": sorted(recipients),
            "donor_order_id": donor, "material_ids": mats, "cooldown_hours": settings.reallocation_cooldown_hours})
        if ev_id is not None:
            donor_events.append({"event_id": int(ev_id), "order_id": donor, "dedupe_key": dedupe})
    ah.promote_lots(pid)
    ah.update_proposal(pid, status="approved", decided_by=decided_by, decided_at=now, decision_option=option_id,
                       decision_note=note)
    ah.set_conflict_status(prop["conflict_id"], "closed")
    return {"proposal_id": pid, "conflict_id": prop["conflict_id"], "status": "approved", "decision_option": option_id,
            "decided_by": decided_by, "events": [{"order_id": o, "event_type": e} for o, e, _ in events],
            "donor_rerun_events": donor_events, "idempotent": False}


def reject(proposal_id: str, decided_by: str, note: str) -> dict[str, Any]:
    with named_lock(f"proposal:{proposal_id}", wait_s=30):
        p = ah.proposals().get(proposal_id)
        if not p:
            raise ValueError(f"Proposal '{proposal_id}' not found.")
        if p["status"] != "pending_approval":
            raise ValueError(f"Proposal '{proposal_id}' has status '{p['status']}' and cannot be rejected.")
        ah.update_proposal(proposal_id, status="rejected", decided_by=decided_by.strip(), decided_at=datetime.now(UTC),
                           decision_note=note)
        ah.set_conflict_status(p["conflict_id"], "rejected")
    return {"proposal_id": proposal_id, "conflict_id": p["conflict_id"], "status": "rejected"}


def supersede_for_rerun(proposal_id: str) -> str:
    with named_lock(f"proposal:{proposal_id}", wait_s=30):
        p = ah.proposals().get(proposal_id)
        if not p:
            raise ValueError(f"Proposal '{proposal_id}' not found.")
        if p["status"] in ("pending_approval", "needs_information"):
            ah.update_proposal(proposal_id, status="superseded")
    return str(p["conflict_id"])


def expire_due() -> tuple[int, dict[str, list[str]], list[str]]:
    """Expire pending proposals past their TTL; returns (count, expired ids per conflict, reopened conflicts)."""
    by_cid: dict[str, list[str]] = {}
    reopened: list[str] = []
    rows = ah.expired_pending_proposals()
    for p in rows:
        ah.update_proposal(p["proposal_id"], status="expired")
        by_cid.setdefault(p["conflict_id"], []).append(p["proposal_id"])
    for cid in by_cid:
        if reopen_conflict_if_orders_open(cid):
            reopened.append(cid)
    return len(rows), by_cid, reopened


def newest_open_conflict(plant_id: str, materials: list[str]) -> str | None:
    rows = [c for c in ah.conflicts().by_index("status", "open")
            if c["plant_id"] == plant_id and set(c.get("material_ids") or []) & set(materials)]
    rows.sort(key=lambda c: -float(c["detected_at"]))
    return rows[0]["conflict_id"] if rows else None
