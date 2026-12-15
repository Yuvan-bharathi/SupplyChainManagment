"""Allocation (conflict detection, reallocation ladder, proposals, approval) data access on the hybrid backend.

Reads: orders from the Redis order store; stock and reservations from the Redis inventory store (manufacturing360 snapshot +
overlay); BOMs, purchase orders, work orders and the seeded config (cost params, commercial terms, substitutes, ASNs,
supplier delay events) from the reference snapshot; supplier ETA changes recorded by the supplier agent from Redis.
Writes (Redis only): ``allocation_conflicts``, ``allocation_proposals``, ``allocation_events`` document stores, the
``inventory_review_queue`` store, reservations through the inventory store (under the plant lock), outbox events.

Every function mirrors one SQL query of the legacy modules; the algorithm code stays in those modules.
Snapshot status values are normalised (``"Completed"`` -> ``"completed"``) before comparison with the lowercase status sets.
"""

from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.data import refstore
from src.data.factory import get_doc_store, get_inventory_store, get_order_store, get_outbox
from src.data.redis_orders import order_code
from src.engine.inventory_engine import parse_date, to_decimal

CONFLICTS = "allocation_conflicts"
PROPOSALS = "allocation_proposals"
EVENTS = "allocation_events"
_FREE_FIELDS = ("allocated", "reserved", "damaged_rejected", "blocked", "qc_hold")


def _norm(v: Any) -> str:
    return str(v or "").strip().lower().replace(" ", "_")


def _free(row: dict[str, Any]) -> Decimal:
    return to_decimal(row.get("on_hand")) - sum((to_decimal(row.get(f)) for f in _FREE_FIELDS), Decimal(0))


def conflicts() -> Any:
    return get_doc_store(CONFLICTS)


def proposals() -> Any:
    return get_doc_store(PROPOSALS)


def events() -> Any:
    return get_doc_store(EVENTS)


# ------------------------------------------------------------------------------------------------ orders
def _orders_by_code() -> dict[str, dict[str, Any]]:
    return {order_code(o): o for o in get_order_store().list_orders()}


def started_order_ids(started_or_closed: frozenset[str]) -> set[str]:
    """Orders with an in-progress/completed work order, or a started/closed status (``fetch_started_order_ids``)."""
    out = {str(w["order_id"]) for w in refstore.all_rows("production_work_orders")
           if w.get("order_id") and _norm(w.get("status")) in ("in_progress", "completed")}
    out |= {code for code, o in _orders_by_code().items() if _norm(o.get("status")) in started_or_closed}
    return out


def active_work_order_orders(statuses: frozenset[str]) -> set[str]:
    return {str(w["order_id"]) for w in refstore.all_rows("production_work_orders")
            if w.get("order_id") and _norm(w.get("status")) in statuses}


def unified_order_rows(plant_id: str, as_of_date: date, order_ids: list[str] | None,
                       eligible: frozenset[str]) -> list[dict[str, Any]]:
    """Competing order lines (``fetch_unified_order_rows``): every order is an intake order in hybrid mode."""
    from src.data.views_hybrid import item_product_resolver
    from src.engine.plant_resolver import resolve_plant

    resolve = item_product_resolver()
    orders = _orders_by_code()
    if order_ids is not None:
        picked = [orders[o] for o in order_ids if o in orders]
    else:
        picked = [o for o in orders.values() if o.get("email_message_id") and o.get("status") in eligible]
    picked.sort(key=lambda o: (str(o.get("created_at") or ""), int(o["id"])))
    rows: list[dict[str, Any]] = []
    for o in picked:
        code = order_code(o)
        if order_ids is None:
            rp, _ = resolve_plant(None, order_id=code, source="intake", order_plant_id=o.get("plant_id"),
                                  ship_to=o.get("ship_to_address") or o.get("ship_to"))
            if rp != plant_id:
                continue
        cust = str(o.get("customer_id") or "").strip() or str(o.get("client_name") or "").strip() or code
        for it in o.get("items") or []:
            pid = resolve(o, it)
            if not pid:
                continue
            eff = parse_date(it.get("expected_delivery_date")) or parse_date(o.get("requested_date")) \
                or (as_of_date + timedelta(days=30))
            rows.append({
                "order_id": code, "customer_id": cust, "client_name": o.get("client_name"),
                "requested_date": eff.isoformat(), "total_amount": o.get("total_amount") or 0, "status": o.get("status"),
                "priority": str(o.get("priority") or "").strip() or "normal", "plant_id": plant_id,
                "created_at": o.get("created_at"), "item_id": it["item_id"], "product_id": pid, "sku": it.get("sku"),
                "product": it.get("product"), "quantity": it.get("quantity"), "bom_id": it.get("bom_id"),
                "expected_delivery_date": it.get("expected_delivery_date"),
            })
    return rows


def order_meta(order_id: str) -> dict[str, Any] | None:
    o = get_order_store().find_by_ref(order_id)
    if not o:
        return None
    return {"customer_id": str(o.get("customer_id") or "").strip() or str(o.get("client_name") or "").strip() or order_id,
            "priority": str(o.get("priority") or "").strip() or "normal", "total_amount": o.get("total_amount") or 0,
            "requested_date": o.get("requested_date"), "status": o.get("status") or "extracted"}


def donor_order_headers(donor_oids: list[str], plant_id: str) -> dict[str, dict[str, Any]]:
    orders = _orders_by_code()
    out = {}
    for oid in donor_oids:
        o = orders.get(oid)
        if not o or not o.get("email_message_id"):
            continue
        out[oid] = {"order_id": oid,
                    "customer_id": str(o.get("customer_id") or "").strip() or str(o.get("client_name") or "").strip() or oid,
                    "priority": str(o.get("priority") or "").strip() or "normal", "total_amount": o.get("total_amount") or 0,
                    "requested_date": o.get("requested_date"), "status": o.get("status") or "extracted",
                    "plant_id": str(o.get("plant_id") or "").strip() or plant_id,
                    "total_qty": sum(float(i.get("quantity") or 0) for i in o.get("items") or [])}
    return out


def open_order_count(order_ids: list[str], open_statuses: set[str]) -> int:
    orders = _orders_by_code()
    return sum(1 for oid in order_ids if oid in orders and orders[oid].get("email_message_id")
               and orders[oid].get("status") in open_statuses)


# ------------------------------------------------------------------------------------------------ reference
def cost_params_dict() -> dict[str, Any]:
    return {r["param"]: r["value"] for r in refstore.all_rows("allocation_cost_params")}


def commercial_terms_rows(customer_ids: list[str]) -> list[dict[str, Any]]:
    want = set(customer_ids)
    return [r for r in refstore.all_rows("customer_commercial_terms") if r["customer_id"] in want]


def active_bom_rows(as_of_date: date | None, material_ids: list[str] | None = None,
                    product_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """(bom_id, product_id, material_id, quantity, scrap_factor) of active BOMs, valid on ``as_of_date`` when given."""
    boms = {}
    for b in refstore.all_rows("bill_of_materials"):
        vf, vt = parse_date(b.get("valid_from")), parse_date(b.get("valid_to"))
        valid = as_of_date is None or ((vf is None or vf <= as_of_date) and (vt is None or vt >= as_of_date))
        if b.get("is_active") and valid:
            if product_ids is None or b["product_id"] in product_ids:
                boms[b["bom_id"]] = b
    out = []
    for bi in refstore.all_rows("bom_items"):
        hdr = boms.get(bi["bom_id"])
        if hdr and (material_ids is None or bi["material_id"] in material_ids):
            out.append({"bom_id": bi["bom_id"], "product_id": hdr["product_id"], "material_id": bi["material_id"],
                        "quantity": bi["quantity"], "scrap_factor": bi.get("scrap_factor") or 0})
    return out


def substitute_rows(material_ids: list[str], product_ids: list[str] | None) -> list[dict[str, Any]]:
    mats = set(material_ids)
    prods = set(product_ids) if product_ids is not None else None
    return [r for r in refstore.all_rows("approved_substitutes") if r["material_id"] in mats
            and (r.get("product_id") is None or prods is None or r["product_id"] in prods)]


def material_free_qty(material_ids: list[str], plant_id: str, as_of_date: date | None) -> dict[str, Decimal]:
    """Free stock per material at the plant, ignoring expired lots when ``as_of_date`` is given."""
    out: dict[str, Decimal] = defaultdict(Decimal)
    for r in get_inventory_store().rm_rows(plant_id, list(material_ids)):
        exp = parse_date(r.get("expiry_date"))
        if as_of_date is not None and exp is not None and exp < as_of_date:
            continue
        out[r["material_id"]] += max(Decimal(0), _free(r))
    return out


# ------------------------------------------------------------------------------------------------ reservations
def _active_reservations() -> list[dict[str, Any]]:
    return get_inventory_store().active_reservations()


def reservation_maps(plant_id: str) -> tuple[dict[tuple[str, str], Decimal], dict[tuple[str, str], Decimal]]:
    """Soft and hard RM reservation totals per (order, material) at the plant."""
    stock_mat = {str(r["stock_id"]): r["material_id"] for r in get_inventory_store().rm_rows(plant_id)}
    soft: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    hard: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for r in _active_reservations():
        if r["kind"] != "rm" or str(r["stock_id"]) not in stock_mat:
            continue
        target = hard if (r.get("reservation_type") or "soft") == "hard" else soft
        target[(r["order_id"], stock_mat[str(r["stock_id"])])] += to_decimal(r["quantity"])
    return dict(soft), dict(hard)


def fg_free_by_product(plant_id: str) -> dict[str, Decimal]:
    out: dict[str, Decimal] = defaultdict(Decimal)
    for r in get_inventory_store().fg_rows(plant_id):
        out[r["product_id"]] += max(Decimal(0), _free(r))
    return dict(out)


def donor_reservation_rows(product_ids: list[str], material_ids: list[str], exclude_order_id: str,
                           plant_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    inv = get_inventory_store()
    fg_by_id = {str(r["fg_stock_id"]): r for r in inv.fg_rows(plant_id) if r["product_id"] in product_ids}
    rm_by_id = {str(r["stock_id"]): r for r in inv.rm_rows(plant_id, list(material_ids))} if material_ids else {}
    now = time.time()
    fg_raw, rm_raw = [], []
    for r in _active_reservations():
        if r["order_id"] == exclude_order_id or float(r.get("expires_at") or now + 1) <= now:
            continue
        common = {"reservation_id": r["reservation_id"], "plant_id": plant_id, "order_id": r["order_id"],
                  "quantity": r["quantity"], "reservation_type": r.get("reservation_type") or "soft",
                  "expires_at": datetime.fromtimestamp(float(r["expires_at"]), UTC) if r.get("expires_at") else None,
                  "released_at": None}
        if r["kind"] == "fg" and str(r["fg_stock_id"]) in fg_by_id:
            fg_raw.append({**common, "product_id": fg_by_id[str(r["fg_stock_id"])]["product_id"],
                           "stock_ref_id": str(r["fg_stock_id"])})
        elif r["kind"] == "rm" and str(r["stock_id"]) in rm_by_id:
            rm_raw.append({**common, "material_id": rm_by_id[str(r["stock_id"])]["material_id"],
                           "stock_ref_id": str(r["stock_id"])})
    return fg_raw, rm_raw


# ------------------------------------------------------------------------------------------------ inbound
def _latest_delays() -> dict[str, tuple[Any, Any]]:
    """Latest (new_date, old_date) per PO: seeded supplier delay events plus ETA changes the supplier agent recorded."""
    rows = [(str(e.get("created_at") or ""), str(e.get("event_id")), e["po_id"], e.get("new_date"), e.get("old_date"))
            for e in refstore.all_rows("supplier_delay_events")]
    for u in get_doc_store("supplier_eta_updates").all():
        rows.append((datetime.fromtimestamp(float(u["created_at"]), UTC).isoformat(), str(u["eta_update_id"]), u["po_id"],
                     u.get("new_eta"), u.get("previous_eta")))
    out: dict[str, tuple[Any, Any]] = {}
    for _, _, po, new, old in sorted(rows):
        out[po] = (new, old)
    return out


def inbound_po_rows(material_ids: list[str], plant_id: str, active_statuses: frozenset[str]) -> list[dict[str, Any]]:
    """Open PO lines for the materials at the plant with ASN and latest delay (the inbound-ETA query)."""
    pos = {p["po_id"]: p for p in refstore.all_rows("purchase_orders") if _norm(p.get("status")) in active_statuses}
    asn_by_id = {a["asn_id"]: a for a in refstore.all_rows("asns")}
    asl_by_line: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for asl in refstore.all_rows("asn_lines"):
        asl_by_line[asl["po_line_id"]].append(asl)
    delays = _latest_delays()
    out = []
    for ln in refstore.all_rows("purchase_order_lines"):
        po = pos.get(ln["po_id"])
        if po is None or ln["material_id"] not in material_ids or (ln.get("plant_id") or po.get("plant_id")) != plant_id:
            continue
        new, old = delays.get(po["po_id"], (None, None))
        asn_lines: list[dict[str, Any] | None] = list(asl_by_line.get(ln["po_line_id"]) or []) or [None]
        for al in asn_lines:
            a = asn_by_id.get(al["asn_id"]) if al else None
            out.append({"material_id": ln["material_id"], "po_id": po["po_id"], "po_qty": ln.get("quantity"),
                        "promised_date": ln.get("promised_date"), "asn_id": a["asn_id"] if a else None,
                        "asn_eta": a.get("eta") if a else None, "asn_qty": al.get("quantity") if al else None,
                        "delayed_eta": new, "orig_eta": old})
    return out


def fg_work_order_rows(product_ids: list[str], plant_id: str) -> list[dict[str, Any]]:
    bom_prod = {b["bom_id"]: b["product_id"] for b in refstore.all_rows("bill_of_materials")}
    out = []
    for w in refstore.all_rows("production_work_orders"):
        pid = bom_prod.get(w.get("bom_id"))
        if pid in product_ids and (str(w.get("plant_id") or "").strip() or plant_id) == plant_id \
                and _norm(w.get("status")) in ("planned", "in_progress"):
            out.append({"product_id": pid, "pwo_id": w["pwo_id"], "quantity": w.get("quantity"),
                        "eta_date": w.get("finish_date") or w.get("target_date")})
    return out


# ------------------------------------------------------------------------------------------------ snapshots
def material_pool_snapshots(snaps: dict[str, Any], material_ids: list[str], plant_id: str, as_of_date: date,
                            started: set[str], active_po_statuses: frozenset[str]) -> None:
    """Fill ``MaterialPoolSnapshot`` objects in place (the four queries of ``get_material_pool_snapshots_batch``)."""
    inv = get_inventory_store()
    stock_to_mat: dict[str, str] = {}
    for row in inv.rm_rows(plant_id, list(material_ids)):
        snap = snaps[row["material_id"]]
        stock_to_mat[str(row["stock_id"])] = row["material_id"]
        snap.blocked_qty += to_decimal(row.get("blocked"))
        snap.qc_hold_qty += to_decimal(row.get("qc_hold"))
        snap.damaged_rejected_qty += to_decimal(row.get("damaged_rejected"))
        snap.in_transit_qty += to_decimal(row.get("in_transit"))
        exp = parse_date(row.get("expiry_date"))
        if exp is not None and exp < as_of_date:
            snap.expired_qty += max(Decimal(0), _free(row))
        else:
            snap.free_available += max(Decimal(0), _free(row))
    for r in _active_reservations():
        if r["kind"] != "rm" or str(r["stock_id"]) not in stock_to_mat:
            continue
        snap = snaps[stock_to_mat[str(r["stock_id"])]]
        _add_reservation(snap, r, started)
    for r in inbound_po_rows(material_ids, plant_id, active_po_statuses):
        delayed, asn_eta, promised = parse_date(r["delayed_eta"]), parse_date(r["asn_eta"]), parse_date(r["promised_date"])
        eff = delayed or asn_eta or promised
        if eff is None:
            continue
        snap = snaps[r["material_id"]]
        if snap.earliest_inbound_eta is None or eff < snap.earliest_inbound_eta:
            snap.earliest_inbound_eta = eff
        snap.inbound_etas.append({"po_id": r["po_id"], "asn_id": r["asn_id"], "qty": float(to_decimal(r["asn_qty"] or r["po_qty"])),
                                  "eta": eff.isoformat(), "delayed_from": r["orig_eta"] if delayed else None})
    for mid in material_ids:
        other = Decimal(0)
        for row in inv.rm_rows(None, [mid]):
            exp = parse_date(row.get("expiry_date"))
            if row.get("plant_id") != plant_id and (exp is None or exp >= as_of_date):
                other += max(Decimal(0), _free(row))
        snaps[mid].other_plant_available_qty = other


def fg_pool_snapshots(snaps: dict[str, Any], product_ids: list[str], plant_id: str, started: set[str],
                      prefix: str) -> None:
    inv = get_inventory_store()
    fg_to_prod: dict[str, str] = {}
    for row in inv.fg_rows(plant_id):
        if row["product_id"] not in product_ids:
            continue
        snap = snaps[f"{prefix}{row['product_id']}"]
        fg_to_prod[str(row["fg_stock_id"])] = row["product_id"]
        snap.blocked_qty += to_decimal(row.get("blocked"))
        snap.qc_hold_qty += to_decimal(row.get("qc_hold"))
        snap.damaged_rejected_qty += to_decimal(row.get("damaged_rejected"))
        snap.in_transit_qty += to_decimal(row.get("in_transit"))
        snap.free_available += max(Decimal(0), _free(row))
    now = time.time()
    for r in _active_reservations():
        if r["kind"] != "fg" or str(r["fg_stock_id"]) not in fg_to_prod:
            continue
        if r.get("expires_at") is not None and float(r["expires_at"]) <= now:
            continue
        _add_reservation(snaps[f"{prefix}{fg_to_prod[str(r['fg_stock_id'])]}"], r, started)
    for w in fg_work_order_rows(product_ids, plant_id):
        eta = parse_date(w["eta_date"])
        if eta is None:
            continue
        snap = snaps[f"{prefix}{w['product_id']}"]
        if snap.earliest_inbound_eta is None or eta < snap.earliest_inbound_eta:
            snap.earliest_inbound_eta = eta
        snap.inbound_etas.append({"pwo_id": w["pwo_id"], "qty": float(to_decimal(w["quantity"])), "eta": eta.isoformat()})


def _add_reservation(snap: Any, r: dict[str, Any], started: set[str]) -> None:
    oid, qty = r["order_id"], to_decimal(r["quantity"])
    if (r.get("reservation_type") or "soft") == "hard":
        snap.hard_reserved_qty += qty
        snap.hard_reserved_by_order[oid] = snap.hard_reserved_by_order.get(oid, Decimal(0)) + qty
    elif oid in started:
        snap.started_soft_qty += qty
        snap.started_soft_by_order[oid] = snap.started_soft_by_order.get(oid, Decimal(0)) + qty
    else:
        snap.movable_soft_qty += qty
        snap.movable_soft_by_order[oid] = snap.movable_soft_by_order.get(oid, Decimal(0)) + qty


# ------------------------------------------------------------------------------------------------ conflicts & proposals
def _ts(v: Any) -> float:
    if isinstance(v, datetime):
        return v.timestamp()
    return float(v) if v is not None else 0.0


def conflict_out(c: dict[str, Any]) -> dict[str, Any]:
    out = dict(c)
    for k in ("detected_at", "updated_at"):
        if out.get(k) is not None:
            out[k] = datetime.fromtimestamp(_ts(out[k]), UTC)
    return out


def proposal_out(p: dict[str, Any]) -> dict[str, Any]:
    out = dict(p)
    for k in ("created_at", "expires_at", "decided_at"):
        if out.get(k) is not None:
            out[k] = datetime.fromtimestamp(_ts(out[k]), UTC)
    return out


def get_conflict(conflict_id: str) -> dict[str, Any] | None:
    c = conflicts().get(conflict_id)
    return conflict_out(c) if c else None


def active_conflicts(plant_id: str) -> list[dict[str, Any]]:
    return [c for s in ("open", "proposal_ready") for c in conflicts().by_index("status", s) if c["plant_id"] == plant_id]


def create_conflict(conflict_id: str, plant_id: str, material_ids: list[str], order_ids: list[str], orderset_hash: str,
                    trigger: str, status: str) -> None:
    now = time.time()
    conflicts().put(conflict_id, {"conflict_id": conflict_id, "plant_id": plant_id, "material_ids": list(material_ids),
                                  "order_ids": list(order_ids), "orderset_hash": orderset_hash, "trigger": trigger,
                                  "status": status, "detected_at": now, "updated_at": now})


def set_conflict_status(conflict_id: str, status: str) -> None:
    conflicts().update(conflict_id, status=status, updated_at=time.time())


def proposals_for_conflict(conflict_id: str, statuses: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    rows = [p for p in proposals().by_index("conflict_id", conflict_id) if statuses is None or p["status"] in statuses]
    return sorted(rows, key=lambda p: -float(p["created_at"]))


def supersede_open_proposals(conflict_id: str) -> list[str]:
    out = []
    for p in proposals_for_conflict(conflict_id, ("pending_approval", "needs_information")):
        proposals().update(p["proposal_id"], status="superseded")
        out.append(p["proposal_id"])
    return out


def create_proposal(rec: dict[str, Any]) -> None:
    """Store a proposal; the conflict's plant, orders and materials are copied on for the list and inbox views."""
    exp = rec.get("expires_at")
    c = conflicts().get(rec["conflict_id"]) or {}
    proposals().put(rec["proposal_id"], {
        "plant_id": c.get("plant_id"), "order_ids": list(c.get("order_ids") or []),
        "material_ids": list(c.get("material_ids") or []),
        "risk_signals": [], "verifier_report": {}, "tool_trace": [], "decided_by": None, "decided_at": None,
        "decision_option": None, "decision_note": None, "model_id": None, "llm_calls": None, "repair_count": None,
        "duration_ms": None, "prompt_version": None, **rec, "expires_at": _ts(exp) if exp is not None else None,
    })


def update_proposal(proposal_id: str, **changes: Any) -> None:
    """Update a proposal; status changes fire the events the migration 030/032 triggers fired."""
    if "decided_at" in changes and changes["decided_at"] is not None:
        changes["decided_at"] = _ts(changes["decided_at"])
    old = proposals().get(proposal_id)
    new = proposals().update(proposal_id, **changes)
    if old and new and old["status"] == "pending_approval" and new["status"] != old["status"]:
        _after_status_change(new)


def _after_status_change(p: dict[str, Any]) -> None:
    """``fn_trg_proposal_decision_update`` (approved / rejected) and ``fn_trg_proposal_expired_update`` (expired)."""
    from src.config import get_settings
    from src.data.factory import get_run_store

    c = conflicts().get(p["conflict_id"]) or {}
    plant = str(c.get("plant_id") or "") or get_settings().default_plant_id
    mats = list(c.get("material_ids") or [])
    if p["status"] == "expired":
        get_outbox().enqueue(event_type="proposal_expired", order_id=p["conflict_id"], source="dataset",
                             material_id=mats[0] if mats else None, plant_id=plant,
                             dedupe_key=f"proposal_expired:{p['proposal_id']}")
        return
    if p["status"] not in ("approved", "rejected"):
        return
    etype = "allocation_approved" if p["status"] == "approved" else "allocation_rejected"
    order_ids = list(c.get("order_ids") or [])
    waiting = get_run_store().awaiting(proposal_ids=[p["proposal_id"]], order_ids=order_ids)
    target = waiting[-1]["order_id"] if waiting else (order_ids[-1] if order_ids else None)
    get_outbox().enqueue(event_type=etype, order_id=target, source="orchestrator", material_id=mats[0] if mats else None,
                         plant_id=plant, dedupe_key=f"{etype}:{p['proposal_id']}",
                         payload={"proposal_id": p["proposal_id"], "conflict_id": p["conflict_id"],
                                  "decision_option": p.get("decision_option"), "decided_by": p.get("decided_by"),
                                  "order_ids": order_ids})


def get_proposal(proposal_id: str) -> dict[str, Any] | None:
    p = proposals().get(proposal_id)
    return proposal_out(p) if p else None


def proposal_with_conflict(proposal_id: str) -> dict[str, Any] | None:
    p = proposals().get(proposal_id)
    if not p:
        return None
    c = conflicts().get(p["conflict_id"]) or {}
    return {**proposal_out(p), "plant_id": c.get("plant_id"), "material_ids": c.get("material_ids") or [],
            "order_ids": c.get("order_ids") or [], "conflict_trigger": c.get("trigger"), "conflict_status": c.get("status"),
            "trigger": c.get("trigger")}


def list_proposals(status: str | None) -> list[dict[str, Any]]:
    rows = proposals().by_index("status", status) if status else proposals().all()
    out = []
    for p in sorted(rows, key=lambda x: -float(x["created_at"])):
        full = proposal_with_conflict(p["proposal_id"]) or {}
        out.append({k: full.get(k) for k in ("proposal_id", "conflict_id", "plant_id", "material_ids", "order_ids", "status",
                                            "recommended_option", "mode", "model_id", "created_at", "expires_at",
                                            "decided_by", "decided_at", "decision_option")})
    return out


def pending_proposal_ids(proposal_ids: list[str]) -> list[str]:
    return [pid for pid in proposal_ids if (proposals().get(pid) or {}).get("status") == "pending_approval"]


def add_event(order_id: str, event_type: str, proposal_id: str, payload: dict[str, Any]) -> None:
    eid = f"AEV-{uuid.uuid4().hex[:12].upper()}"
    events().put(eid, {"event_id": eid, "order_id": order_id, "event_type": event_type, "proposal_id": proposal_id,
                       "payload": payload})


def cooldown_blocked_recipients(new_order_id: str, cooldown_hours: int) -> set[str]:
    """Orders that received stock displaced from ``new_order_id`` within the cooldown window."""
    if cooldown_hours <= 0:
        return set()
    since = time.time() - cooldown_hours * 3600
    out_props = {e["proposal_id"] for e in events().by_index("order_id", new_order_id) if e["event_type"] == "reallocated_out"}
    out = set()
    for pid in out_props:
        for e in events().by_index("proposal_id", pid):
            if e["event_type"] == "reallocated_in" and e["order_id"] != new_order_id and float(e["created_at"]) >= since:
                out.add(e["order_id"])
    return out


def add_review(conflict_id: str, proposal_id: str | None, order_id: str | None, reason: str,
               missing_fields: Any = None, errors: Any = None) -> str:
    rev_id = f"REV-{uuid.uuid4().hex[:10].upper()}"
    get_doc_store("inventory_review_queue").put(rev_id, {
        "review_id": rev_id, "conflict_id": conflict_id, "proposal_id": proposal_id, "order_id": order_id,
        "reason": reason, "missing_fields": missing_fields or [], "errors": errors or [], "status": "open"})
    return rev_id


def enqueue_donor_rerun(donor_oid: str, material_ids: list[str], plant_id: str, dedupe_key: str,
                        payload: dict[str, Any]) -> int | None:
    return get_outbox().enqueue(event_type="donor_reallocated", order_id=donor_oid, source="intake",
                                material_id=material_ids[0] if material_ids else None, plant_id=plant_id,
                                dedupe_key=dedupe_key, payload=payload)


def promote_lots(proposal_id: str) -> int:
    """Lots waiting on ``proposal_id`` become allocated (``UPDATE scm.inventory_lots ... WHERE proposal_id``)."""
    from src.data.redis_client import get_redis, key

    r = get_redis()
    n = 0
    for k in r.scan_iter(match=key("lots", "rec", "*")):
        raw = r.get(k)
        if not raw:
            continue
        lot = json.loads(raw)
        if str(lot.get("proposal_id") or "") != proposal_id:
            continue
        flags = [f for f in (lot.get("flags") or []) if f != "reallocation_pending"]
        if "reallocation_approved" not in flags:
            flags.append("reallocation_approved")
        lot.update(status="allocated", flags=flags, updated_at=time.time())
        r.set(k, json.dumps(lot, default=str))
        n += 1
    return n


def date_proposal_orders_with_material(material_id: str | None) -> list[str]:
    from src.data.factory import get_date_proposal_store

    out = set()
    for p in get_date_proposal_store().recent(limit=100_000, statuses=("ready_for_review", "provisional",
                                                                         "needs_planner_attention")):
        if material_id is None or material_id in json.dumps(p.get("lots") or [], default=str):
            out.add(p["order_id"])
    return sorted(out)


def supersede_for_plant_material(plant_id: str, material_id: str | None) -> dict[str, list[str]]:
    """Supersede pending proposals of the plant's conflicts touching ``material_id`` and reopen those conflicts."""
    out: dict[str, list[str]] = {}
    for c in conflicts().all():
        if c["plant_id"] != plant_id or (material_id is not None and material_id not in (c.get("material_ids") or [])):
            continue
        sup = supersede_open_proposals(c["conflict_id"])
        if sup:
            out[c["conflict_id"]] = sup
            if c["status"] == "proposal_ready":
                set_conflict_status(c["conflict_id"], "open")
    return out


def expired_pending_proposals() -> list[dict[str, Any]]:
    now = time.time()
    return [p for p in proposals().by_index("status", "pending_approval")
            if p.get("expires_at") is not None and float(p["expires_at"]) < now]


def materials_used_by_other_orders(order_id: str, materials: list[str], plant_id: str,
                                   eligible: frozenset[str]) -> bool:
    """``materials_shared_with_other_orders``: another order holds them at the plant, or an eligible order's BOM needs them."""
    if not materials:
        return False
    stock_mat = {str(r["stock_id"]): r["material_id"] for r in get_inventory_store().rm_rows(plant_id, list(materials))}
    if any(r["kind"] == "rm" and r["order_id"] != order_id and str(r["stock_id"]) in stock_mat
           for r in _active_reservations()):
        return True
    from src.data.views_hybrid import item_product_resolver

    resolve = item_product_resolver()
    using = {b["product_id"] for b in active_bom_rows(None, materials)}  # the legacy query checks is_active only
    for code, o in _orders_by_code().items():
        if code == order_id or not o.get("email_message_id") or o.get("status") not in eligible:
            continue
        if (str(o.get("plant_id") or "").strip() or plant_id) != plant_id:
            continue
        if any(resolve(o, it) in using for it in o.get("items") or []):
            return True
    return False
