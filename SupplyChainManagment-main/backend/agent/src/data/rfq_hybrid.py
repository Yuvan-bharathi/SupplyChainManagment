"""RFQ data loading on the Redis reference collections (manufacturing360 snapshot + synthetic seed).

Mirrors the SQL the RFQ candidate builder, lead-time model and RFQ tool session ran, returning the same row shapes.
Derivation (no source in manufacturing360): a purchase order's order date is its promised date minus the supplier's master
lead time, so observed lead time = master lead time + real slip (goods receipt vs promise).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from src.data import refstore


def _lower(v: Any) -> str:
    return str(v or "").strip().lower()


def currency_rates() -> dict[str, float]:
    return {str(c["currency_code"]).upper(): float(c.get("rate_to_inr") or 1.0) for c in refstore.all_rows("currencies")}


def approved_supplier_rows(material_id: str) -> list[dict[str, Any]]:
    """Approved supplier offers for a material joined with the supplier (same columns as the SQL join)."""
    sup = {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}
    out = []
    for sm in refstore.all_rows("supplier_materials"):
        if sm["material_id"] != material_id or not sm.get("approved") or sm["supplier_id"] not in sup:
            continue
        s = sup[sm["supplier_id"]]
        out.append({
            "supplier_id": sm["supplier_id"], "supplier_name": s.get("name"),
            "sup_risk_tier": s.get("risk_tier") or "medium", "current_price": float(sm["current_price"]),
            "currency_code": sm.get("currency_code") or "INR",
            "avg_lead_time": float(sm["avg_lead_time"] if sm.get("avg_lead_time") is not None else 7),
            "moq": float(sm["moq"] if sm.get("moq") is not None else 1),
            "order_multiple": float(sm["order_multiple"] if sm.get("order_multiple") is not None else 1),
            "approved": True,
        })
    return sorted(out, key=lambda r: r["supplier_id"])


def latest_risk(supplier_ids: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in sorted(refstore.all_rows("supplier_risk_assessments"), key=lambda x: str(x.get("updated_at"))):
        if r["supplier_id"] in supplier_ids:
            out[r["supplier_id"]] = {"supplier_id": r["supplier_id"], "risk_level": _lower(r.get("risk_level")),
                                     "reason": r.get("reason")}
    return out


def latest_scorecards(supplier_ids: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in sorted(refstore.all_rows("supplier_scorecards"), key=lambda x: (str(x.get("period")), str(x.get("updated_at")))):
        if r["supplier_id"] in supplier_ids:
            out[r["supplier_id"]] = r
    return out


def quotes_for(supplier_ids: list[str]) -> list[dict[str, Any]]:
    return [q for q in refstore.all_rows("supplier_quotes") if q["supplier_id"] in supplier_ids and float(q.get("price") or 0) > 0]


def open_po_delay_signals(supplier_ids: list[str], material_id: str) -> list[dict[str, Any]]:
    """Open POs (not closed/cancelled/received) for the material with a logged supplier delay, newest delay first."""
    po = {p["po_id"]: p for p in refstore.all_rows("purchase_orders")}
    lines = {ln["po_id"]: ln for ln in refstore.all_rows("purchase_order_lines") if ln["material_id"] == material_id}
    out = []
    for d in refstore.all_rows("supplier_delay_events"):
        p, ln = po.get(d["po_id"]), lines.get(d["po_id"])
        if p and ln and p["supplier_id"] in supplier_ids and _lower(p.get("status")) not in ("closed", "cancelled", "received"):
            out.append({"supplier_id": p["supplier_id"], "po_id": p["po_id"], "material_id": material_id,
                        "promised_date": ln.get("promised_date"), "old_date": d.get("old_date"),
                        "new_date": d.get("new_date"), "created_at": d.get("created_at")})
    return sorted(out, key=lambda x: str(x["created_at"]), reverse=True)


def material_plants() -> dict[str, str]:
    """material -> plant that holds its stock (manufacturing360 keeps one stock row per material and plant)."""
    out: dict[str, str] = {}
    for s in refstore.all_rows("inventory_stock"):
        out.setdefault(s["material_id"], s["plant_id"])
    return out


def po_observation_rows() -> list[dict[str, Any]]:
    """Completed PO lines with goods receipts: the rows ``load_po_observations`` turns into observations."""
    pos = {p["po_id"]: p for p in refstore.all_rows("purchase_orders")}
    sup = {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}
    grn_by_id = {g["grn_id"]: g for g in refstore.all_rows("goods_receipt_notes")}
    recv: dict[str, dict[str, Any]] = defaultdict(lambda: {"received": 0.0, "rejected": 0.0, "arrival": None})
    for gl in refstore.all_rows("grn_lines"):
        g = grn_by_id.get(gl["grn_id"])
        if not g or not g.get("arrival_date"):
            continue
        agg = recv[gl["po_line_id"]]
        agg["received"] += float(gl.get("qty_received") or 0)
        agg["rejected"] += float(gl.get("qty_rejected") or 0)
        agg["arrival"] = min(filter(None, [agg["arrival"], g["arrival_date"]]))
    plants = material_plants()
    rows = []
    for ln in refstore.all_rows("purchase_order_lines"):
        got, po = recv.get(ln["po_line_id"]), pos.get(ln["po_id"])
        if not got or not po or not ln.get("promised_date"):
            continue
        lead = float((sup.get(po["supplier_id"]) or {}).get("lead_time_days") or 0)
        rows.append({
            "po_line_id": ln["po_line_id"], "po_id": ln["po_id"], "plant_id": plants.get(ln["material_id"]) or "",
            "supplier_id": po["supplier_id"], "material_id": ln["material_id"], "promised_date": ln["promised_date"],
            "lead_time_days": lead, "arrival_date": got["arrival"], "ordered_qty": float(ln.get("quantity") or 1),
            "received_qty": got["received"], "rejected_qty": got["rejected"],
        })
    return rows


def supplier_history(supplier_id: str, material_id: str | None) -> dict[str, list[dict[str, Any]]]:
    sc = sorted((r for r in refstore.all_rows("supplier_scorecards") if r["supplier_id"] == supplier_id),
                key=lambda r: str(r.get("period")), reverse=True)[:6]
    rk = sorted((r for r in refstore.all_rows("supplier_risk_assessments") if r["supplier_id"] == supplier_id),
                key=lambda r: str(r.get("updated_at")), reverse=True)[:3]
    return {"scorecards": sc, "risk": rk}


def past_quotes(material_id: str, supplier_id: str | None) -> list[dict[str, Any]]:
    """Historical quotes for a material (via its RFQ), newest first, at most 10."""
    out = [q for q in refstore.all_rows("supplier_quotes")
           if q.get("material_id") == material_id and (not supplier_id or q["supplier_id"] == supplier_id)]
    return sorted(out, key=lambda x: (str(x.get("created_at")), str(x["quote_id"])), reverse=True)[:10]
