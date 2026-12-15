"""Read-only copilot tools on the hybrid backend (Redis stores + manufacturing360 snapshot); answers are logged in the
``copilot_queries`` document store."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from src.data import refstore
from src.data.factory import get_date_proposal_store, get_doc_store, get_inventory_store, get_order_store
from src.data.redis_orders import order_code

_FREE_FIELDS = ("allocated", "reserved", "damaged_rejected", "blocked", "qc_hold")


def orders_using_material(material_id: str) -> list[dict[str, Any]]:
    from src.data.views_hybrid import all_overview_rows, item_product_resolver

    boms = {b["bom_id"]: b["product_id"] for b in refstore.all_rows("bill_of_materials") if b.get("is_active", True) is not False}
    qty_per_product = {boms[bi["bom_id"]]: bi["quantity"] for bi in refstore.all_rows("bom_items")
                       if bi["material_id"] == material_id and bi["bom_id"] in boms}
    overview = {r["order_id"]: r for r in all_overview_rows()}
    resolve = item_product_resolver()
    out = []
    for o in get_order_store().list_orders():
        code = order_code(o)
        ov = overview.get(code) or {}
        if (o.get("status") or "") in ("cancelled", "rejected") or (ov.get("workflow_state") or "") == "rejected":
            continue
        for pid in {resolve(o, i) for i in o.get("items") or []}:
            if pid in qty_per_product:
                out.append({"order_id": code, "client_name": o.get("client_name"), "customer_id": o.get("customer_id"),
                            "requested_date": o.get("requested_date"), "workflow_state": ov.get("workflow_state"),
                            "qty_per_unit": qty_per_product[pid]})
    out.sort(key=lambda r: (r["requested_date"] is None, str(r["requested_date"] or "")))
    return out[:50]


def _sum(rows: list[dict[str, Any]], with_transit: bool) -> list[dict[str, Any]]:
    agg: dict[Any, dict[str, float]] = defaultdict(lambda: {"on_hand": 0.0, "reserved": 0.0, "free": 0.0, "in_transit": 0.0})
    for r in rows:
        a = agg[r.get("plant_id")]
        on_hand = float(r.get("on_hand") or 0)
        a["on_hand"] += on_hand
        a["reserved"] += float(r.get("reserved") or 0)
        a["free"] += max(0.0, on_hand - sum(float(r.get(f) or 0) for f in _FREE_FIELDS))
        a["in_transit"] += float(r.get("in_transit") or 0)
    return [{"plant_id": p, **({k: v for k, v in a.items() if with_transit or k != "in_transit"})} for p, a in agg.items()]


def get_stock(item_id: str, plant_id: str | None) -> dict[str, Any]:
    inv = get_inventory_store()
    plant = plant_id.upper() if plant_id else None
    fg = [r for r in inv.fg_rows(plant) if r["product_id"] == item_id]
    rm = inv.rm_rows(plant, [item_id])
    return {"item_id": item_id, "finished_goods": _sum(fg, False), "raw_material": _sum(rm, True)}


def get_alerts(severity: str | None, alert_type: str | None) -> list[dict[str, Any]]:
    from src.data.risk_hybrid import list_alerts

    rows = list_alerts(status="active", severity=severity, alert_type=alert_type, order_id=None, plant_id=None)
    rows.sort(key=lambda a: -float(a.get("first_seen_at") or 0))
    keep = ("alert_id", "alert_type", "severity", "title", "order_id", "material_id", "supplier_id", "suggested_actions")
    return [{k: a.get(k) for k in keep} for a in rows[:30]]


def pending_decisions() -> dict[str, Any]:
    alloc = sorted((p for p in get_doc_store("allocation_proposals").all() if p.get("status") == "pending_approval"),
                   key=lambda p: str(p.get("expires_at")))[:20]
    dps = sorted(get_date_proposal_store().recent(limit=100_000, statuses=("ready_for_review", "provisional",
                                                                            "needs_planner_attention")),
                 key=lambda p: str(p.get("created_at")))[:20]
    changes = sorted((c for c in get_doc_store("order_change_requests").all() if c.get("status") in ("pending_review", "unmatched")),
                     key=lambda c: float(c["created_at"]))[:20]
    drafts = get_doc_store("communication_drafts").by_index("status", "pending_review")[:20]
    return {
        "allocation_proposals": [{k: p.get(k) for k in ("proposal_id", "conflict_id", "expires_at")} for p in alloc],
        "date_proposals": [{k: p.get(k) for k in ("order_id", "proposal_id", "status", "complete_delivery_date")} for p in dps],
        "change_requests": [{k: c.get(k) for k in ("change_id", "order_id", "change_type")} for c in changes],
        "drafts": [{k: d.get(k) for k in ("draft_id", "kind", "order_id")} for d in drafts],
    }


def save_query(rec: dict[str, Any]) -> None:
    get_doc_store("copilot_queries").put(rec["query_id"], {**rec, "rating": None})


def rate(query_id: str, helpful: bool, actor: str) -> bool:
    store = get_doc_store("copilot_queries")
    q = store.get(query_id)
    if not q or q.get("asked_by") != actor:
        return False
    store.update(query_id, rating=1 if helpful else -1)
    return True
