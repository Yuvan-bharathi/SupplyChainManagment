"""Read-only adapter for the team's ``manufacturing360`` database.

``fetch_raw`` runs plain SELECTs in a read-only session (the application never writes to manufacturing360).
``build_reference`` is a pure function that maps the raw rows onto the table shapes the agents already use
(``products``, ``materials``, ``bom_items``, ``inventory_stock`` ...), plus the tables that can be derived from real
data (finished-goods stock, supplier terms and scorecards, capacity calendar). ``sync`` stores the result in Redis, so
agents read a local copy and keep working when the team server is unreachable.

Derivation rules and assumptions are listed in ``agent_architecture_analysis/12_migration_decisions_and_plan.md``.
Assumptions made here (no source in manufacturing360): currency = DEFAULT_CURRENCY, one shift of SHIFT_HOURS per working day.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

import psycopg
from psycopg.rows import dict_row

from src.config import get_settings
from src.data import refstore
from src.data.m360_guard import ProtectedDatabaseError

DEFAULT_CURRENCY = "INR"  # manufacturing360 carries no currency
SHIFT_HOURS = 8  # matches the 8-hour batches and 960 units / 120 per hour in the data
CAPACITY_HORIZON_DAYS = 120
MIN_RECEIPTS_FOR_RISK = 3  # fewer goods receipts than this is too little history to label a supplier high or low risk

RAW_QUERIES: dict[str, str] = {
    "product": "SELECT * FROM engineering.product",
    "bill_of_materials": "SELECT * FROM engineering.bill_of_materials",
    "bom_item": "SELECT * FROM engineering.bom_item",
    "material": "SELECT * FROM supply_chain.material",
    "supplier": "SELECT * FROM supply_chain.supplier",
    "purchase_order": "SELECT * FROM supply_chain.purchase_order",
    "goods_receipt": "SELECT * FROM supply_chain.goods_receipt",
    "inventory_level": "SELECT * FROM supply_chain.inventory_level",
    "plant": "SELECT * FROM production.plant",
    "production_line": "SELECT * FROM production.production_line",
    "production_order": "SELECT * FROM production.production_order",
    "non_conformance_report": "SELECT * FROM quality.non_conformance_report",
}

# collection name -> id field
ID_FIELDS: dict[str, str] = {
    "products": "product_id",
    "materials": "material_id",
    "bill_of_materials": "bom_id",
    "bom_items": "bom_item_id",
    "plants": "plant_id",
    "suppliers": "supplier_id",
    "purchase_orders": "po_id",
    "purchase_order_lines": "po_line_id",
    "goods_receipt_notes": "grn_id",
    "grn_lines": "grn_line_id",
    "inventory_stock": "stock_id",
    "production_work_orders": "pwo_id",
    "work_centers": "work_center_id",
    "finished_goods_stock": "fg_stock_id",
    "supplier_materials": "sm_id",
    "supplier_scorecards": "scorecard_id",
    "supplier_risk_assessments": "risk_id",
    "capacity_calendar": "calendar_id",
    "uom_conversions": "conversion_id",
}


def fetch_raw(url: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """Read every needed manufacturing360 table (read-only session)."""
    url = url or get_settings().effective_manufacturing_db_url
    out: dict[str, list[dict[str, Any]]] = {}
    with psycopg.connect(url, connect_timeout=10, options="-c default_transaction_read_only=on") as conn:
        conn.read_only = True
        with conn.cursor(row_factory=dict_row) as cur:
            # Fail closed: never run anything unless the server confirms this session cannot write.
            cur.execute("SHOW transaction_read_only")
            state = cur.fetchone()
            if not state or str(next(iter(state.values()))).lower() != "on":
                raise ProtectedDatabaseError("manufacturing360 session is not read-only; refusing to run any query.")
            for name, sql in RAW_QUERIES.items():
                _assert_select(sql)
                cur.execute(sql)  # type: ignore[arg-type]
                out[name] = [dict(r) for r in cur.fetchall()]
    return out


_WRITE_WORDS = re.compile(r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|merge|call|do)\b", re.I)


def _assert_select(sql: str) -> None:
    """Only a single plain SELECT may ever be sent to manufacturing360."""
    s = sql.strip().rstrip(";")
    if not s.lower().startswith("select ") or ";" in s or _WRITE_WORDS.search(s):
        raise ProtectedDatabaseError(f"only a single SELECT may be sent to manufacturing360, refused: {sql[:60]!r}")


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _day(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _f(value: Any, default: float = 0.0) -> float:
    return float(value) if value is not None else default


def _state_of(location: str | None) -> str | None:
    """'Hosur, Tamil Nadu' -> 'Tamil Nadu'; a single token is returned as is."""
    if not location:
        return None
    return location.split(",")[-1].strip() or None


def build_reference(raw: dict[str, list[dict[str, Any]]], as_of: date) -> dict[str, list[dict[str, Any]]]:
    """Map manufacturing360 rows onto the agents' table shapes (pure function, no I/O)."""
    cur = DEFAULT_CURRENCY
    stamp = as_of.isoformat()
    products = raw.get("product", [])
    boms = raw.get("bill_of_materials", [])
    pos = raw.get("purchase_order", [])
    grns = raw.get("goods_receipt", [])
    suppliers = {s["supplier_id"]: s for s in raw.get("supplier", [])}
    po_by_id = {p["po_id"]: p for p in pos}
    bom_of_product = {b["product_id"]: b["bom_id"] for b in boms}

    price_by_material: dict[str, list[float]] = defaultdict(list)
    for p in pos:
        price_by_material[p["material_id"]].append(_f(p.get("unit_price")))

    plant_of_material: dict[str, str] = {}
    for i in sorted(raw.get("inventory_level", []), key=lambda x: str(x["inventory_id"])):
        plant_of_material.setdefault(i["material_id"], i["plant_id"])
    plant_of_po = {p["po_id"]: plant_of_material.get(p["material_id"]) for p in pos}

    out: dict[str, list[dict[str, Any]]] = {}
    out["products"] = [
        {"product_id": p["product_id"], "sku": p.get("sku"), "name": p.get("product_name"), "description": None,
         "hsn_code": None, "tenant_id": None, "plant_id": None, "lifecycle_stage": p.get("lifecycle_stage"),
         "version": p.get("version"), "created_at": stamp, "updated_at": stamp}
        for p in products
    ]
    out["materials"] = [
        {"material_id": m["material_id"], "code": m["material_id"], "name": m.get("material_name"),
         "unit_of_measure": m.get("unit_of_measure"), "material_class": m.get("category"), "tracking_level": "none",
         "shelf_life_days": None,
         "standard_cost": round(sum(price_by_material[m["material_id"]]) / len(price_by_material[m["material_id"]]), 4)
         if price_by_material.get(m["material_id"]) else None,
         "currency_code": cur, "hsn_code": None, "reorder_point": _f(m.get("reorder_point")),
         "safety_stock": _f(m.get("safety_stock")), "tenant_id": None, "plant_id": None,
         "created_at": stamp, "updated_at": stamp}
        for m in raw.get("material", [])
    ]
    out["bill_of_materials"] = [
        {"bom_id": b["bom_id"], "product_id": b["product_id"], "version": b.get("revision"), "is_active": True,
         "valid_from": _iso(b.get("effective_date")), "valid_to": None, "tenant_id": None, "plant_id": None,
         "created_at": stamp, "updated_at": stamp}
        for b in boms
    ]
    out["bom_items"] = [
        {"bom_item_id": i["bom_item_id"], "bom_id": i["bom_id"], "material_id": i["material_id"],
         "quantity": _f(i.get("quantity_per_unit")), "scrap_factor": 0.0, "unit_of_measure": i.get("unit_of_measure"),
         "tenant_id": None, "plant_id": None, "created_at": stamp, "updated_at": stamp}
        for i in raw.get("bom_item", [])
    ]
    out["plants"] = [
        {"plant_id": p["plant_id"], "name": p.get("plant_name"), "state": _state_of(p.get("location")),
         "location": p.get("location"), "plant_type": p.get("plant_type"), "gstin": None, "tenant_id": None,
         "created_at": stamp, "updated_at": stamp}
        for p in raw.get("plant", [])
    ]
    out["suppliers"] = [
        {"supplier_id": s["supplier_id"], "name": s.get("supplier_name"), "email": None, "gstin": None,
         "country": s.get("region"), "risk_tier": None, "rating": _f(s.get("rating")),
         "lead_time_days": s.get("lead_time_days"), "is_approved": bool(s.get("is_approved")),
         "tenant_id": None, "plant_id": None, "created_at": stamp, "updated_at": stamp}
        for s in suppliers.values()
    ]
    out["purchase_orders"] = [
        {"po_id": p["po_id"], "rfq_id": None, "supplier_id": p["supplier_id"], "budget_id": None, "approval_id": None,
         "total_cost": round(_f(p.get("order_qty")) * _f(p.get("unit_price")), 2), "currency_code": cur,
         "status": p.get("status"), "tenant_id": None, "plant_id": plant_of_po.get(p["po_id"]),
         "created_at": _iso(p.get("delivery_date")),
         "updated_at": _iso(p.get("delivery_date"))}
        for p in pos
    ]
    out["purchase_order_lines"] = [
        {"po_line_id": f"{p['po_id']}-L1", "po_id": p["po_id"], "material_id": p["material_id"],
         "quantity": int(_f(p.get("order_qty"))), "unit_price": _f(p.get("unit_price")),
         "promised_date": _iso(p.get("delivery_date")), "tenant_id": None, "plant_id": plant_of_po.get(p["po_id"]),
         "created_at": _iso(p.get("delivery_date")), "updated_at": _iso(p.get("delivery_date"))}
        for p in pos
    ]
    out["goods_receipt_notes"] = [
        {"grn_id": g["grn_id"], "po_id": g["po_id"], "asn_id": None, "arrival_date": _iso(g.get("received_at")),
         "status": "received", "tenant_id": None, "plant_id": plant_of_po.get(g["po_id"]), "created_at": _iso(g.get("received_at")),
         "updated_at": _iso(g.get("received_at"))}
        for g in grns
    ]
    out["grn_lines"] = [  # no per-line accept/reject detail in manufacturing360: received == accepted
        {"grn_line_id": f"{g['grn_id']}-L1", "grn_id": g["grn_id"], "po_line_id": f"{g['po_id']}-L1", "lot_id": None,
         "qty_received": int(_f(g.get("received_qty"))), "qty_accepted": int(_f(g.get("received_qty"))),
         "qty_rejected": 0, "tenant_id": None, "plant_id": None, "created_at": _iso(g.get("received_at")),
         "updated_at": _iso(g.get("received_at"))}
        for g in grns
    ]
    out["inventory_stock"] = [
        {"stock_id": i["inventory_id"], "location_id": i["plant_id"], "material_id": i["material_id"], "lot_id": None,
         "on_hand": _f(i.get("qty_on_hand")), "allocated": 0.0, "reserved": _f(i.get("qty_reserved")),
         "damaged_rejected": 0.0, "blocked": 0.0, "qc_hold": 0.0, "in_transit": 0.0, "tenant_id": None,
         "plant_id": i["plant_id"], "created_at": stamp, "updated_at": _iso(i.get("last_updated")) or stamp}
        for i in raw.get("inventory_level", [])
    ]
    orders = raw.get("production_order", [])
    out["production_work_orders"] = [
        {"pwo_id": o["order_id"], "order_id": o["order_id"], "bom_id": bom_of_product.get(o["product_id"]),
         "target_date": _iso(o.get("scheduled_end")), "status": o.get("status"),
         "start_date": _iso(o.get("scheduled_start")), "finish_date": _iso(o.get("scheduled_end")),
         "quantity": int(_f(o.get("actual_qty") if o.get("status") == "Completed" else o.get("planned_qty"))),
         "product_id": o["product_id"], "tenant_id": None, "plant_id": o["plant_id"], "created_at": stamp,
         "updated_at": stamp}
        for o in orders
    ]
    lines = raw.get("production_line", [])
    out["work_centers"] = [
        {"work_center_id": ln["line_id"], "name": ln.get("line_name"),
         "daily_capacity": int(_f(ln.get("capacity_per_hour")) * SHIFT_HOURS), "line_type": ln.get("line_type"),
         "oee_target": _f(ln.get("oee_target")), "tenant_id": None, "plant_id": ln["plant_id"],
         "created_at": stamp, "updated_at": stamp}
        for ln in lines
    ]

    # ---- derived tables (rules in doc 12, section 2.1) ----
    fg: dict[tuple[str, str], float] = defaultdict(float)
    for o in orders:
        if o.get("status") == "Completed":
            fg[(o["product_id"], o["plant_id"])] += _f(o.get("actual_qty"))
    out["finished_goods_stock"] = [
        {"fg_stock_id": n, "product_id": prod, "location_id": plant, "plant_id": plant, "on_hand": qty,
         "allocated": 0.0, "reserved": 0.0, "damaged_rejected": 0.0, "blocked": 0.0, "qc_hold": 0.0,
         "in_transit": 0.0, "is_synthetic": False, "tenant_id": None, "created_at": stamp, "updated_at": stamp}
        for n, ((prod, plant), qty) in enumerate(sorted(fg.items()), start=1)
    ]

    pairs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for p in pos:
        pairs[(p["supplier_id"], p["material_id"])].append(p)
    out["supplier_materials"] = [
        {"sm_id": f"SM-{sup}-{mat}", "supplier_id": sup, "material_id": mat,
         "current_price": round(sum(_f(x.get("unit_price")) for x in rows) / len(rows), 4), "currency_code": cur,
         "avg_lead_time": _f(suppliers.get(sup, {}).get("lead_time_days")),
         "moq": min(_f(x.get("order_qty")) for x in rows), "approved": bool(suppliers.get(sup, {}).get("is_approved")),
         "order_multiple": 1.0, "is_synthetic": False, "tenant_id": None, "plant_id": None,
         "created_at": stamp, "updated_at": stamp}
        for (sup, mat), rows in sorted(pairs.items())
    ]

    on_time: dict[str, list[bool]] = defaultdict(list)
    qty_ratio: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for g in grns:
        po = po_by_id.get(g["po_id"])
        if not po:
            continue
        got, promised = _day(g.get("received_at")), _day(po.get("delivery_date"))
        if got and promised:
            on_time[po["supplier_id"]].append(got <= promised)
        qty_ratio[po["supplier_id"]].append((_f(g.get("received_qty")), _f(po.get("order_qty"))))
    ncr: dict[str, int] = defaultdict(int)
    for n in raw.get("non_conformance_report", []):
        if n.get("supplier_id"):
            ncr[n["supplier_id"]] += 1
    scorecards, risks = [], []
    for sup in sorted(suppliers):
        flags = on_time.get(sup, [])
        qty = qty_ratio.get(sup, [])
        if not flags and not qty:
            continue
        ot = 100.0 * sum(flags) / len(flags) if flags else 100.0
        fill = min(100, round(100.0 * sum(a for a, _ in qty) / sum(b for _, b in qty))) if qty and sum(b for _, b in qty) else 100
        rej = 100.0 * ncr.get(sup, 0) / max(1, len(qty))
        scorecards.append(
            {"scorecard_id": f"SC-{sup}-{as_of:%Y-%m}", "supplier_id": sup, "period": f"{as_of:%Y-%m}",
             "on_time_pct": round(ot, 1), "fill_rate": int(fill), "reject_rate": round(rej, 2), "run_id": None,
             "tenant_id": None, "plant_id": None, "created_at": stamp, "updated_at": stamp}
        )
        n_rec = len(qty)
        if n_rec < MIN_RECEIPTS_FOR_RISK:  # too little history for a statistical rule: do not call anyone high risk
            level = "medium"
        else:
            level = "high" if (rej >= 5 or ot < 80) else "medium" if (rej >= 2 or ot < 95) else "low"
        risks.append(
            {"risk_id": f"SR-{sup}", "supplier_id": sup, "risk_level": level,
             "reason": f"derived from {n_rec} receipt(s): on-time {ot:.0f}%, reject {rej:.1f}%"
                       + ("; insufficient history" if n_rec < MIN_RECEIPTS_FOR_RISK else ""),
             "run_id": None, "tenant_id": None,
             "plant_id": None, "created_at": stamp, "updated_at": stamp}
        )
    out["supplier_scorecards"] = scorecards
    out["supplier_risk_assessments"] = risks

    days = [as_of + timedelta(days=d) for d in range(CAPACITY_HORIZON_DAYS)]
    out["capacity_calendar"] = [
        {"calendar_id": f"{ln['line_id']}-{d.isoformat()}", "work_center_id": ln["line_id"], "cal_date": d.isoformat(),
         "available_units": int(_f(ln.get("capacity_per_hour")) * SHIFT_HOURS) if d.weekday() < 5 else 0,
         "planned_units": 0, "tenant_id": None, "plant_id": ln["plant_id"], "created_at": stamp, "updated_at": stamp}
        for ln in lines for d in days
    ]
    out["uom_conversions"] = [  # identity only: manufacturing360 holds one unit of measure per material
        {"conversion_id": f"UOM-{m['material_id']}", "material_id": m["material_id"],
         "from_uom": m.get("unit_of_measure"), "to_uom": m.get("unit_of_measure"), "factor": 1.0,
         "tenant_id": None, "plant_id": None, "created_at": stamp, "updated_at": stamp}
        for m in raw.get("material", []) if m.get("unit_of_measure")
    ]
    return out


def store_reference(ref: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    """Write each collection to Redis (atomic per collection); returns row counts."""
    return {
        name: refstore.replace_collection(name, rows, ID_FIELDS[name], source="manufacturing360")
        for name, rows in ref.items()
    }


def sync(url: str | None = None, as_of: date | None = None) -> dict[str, int]:
    """Read manufacturing360 (read-only) and refresh the Redis reference collections."""
    return store_reference(build_reference(fetch_raw(url), as_of or date.today()))
