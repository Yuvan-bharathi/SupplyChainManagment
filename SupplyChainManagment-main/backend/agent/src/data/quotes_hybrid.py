"""Quote agent data access on the hybrid backend.

Inputs come from the manufacturing360 snapshot (BOM, materials, approved supplier materials) plus the Redis stock overlay
(free finished goods and raw material) and the Redis order store (sold-price history). Quotes live in the ``quotes``
document store. Supplier lead time: the P80 statistics table is not rebuilt in Redis yet, so the quote uses the shortest
approved supplier-master lead time, which is the same fallback the Postgres query used when no P80 statistic existed.
"""

from __future__ import annotations

import math
import time
from decimal import Decimal
from typing import Any

from src.agents.quotes.engine import LineInputs
from src.config import get_settings
from src.data import refstore
from src.data.factory import get_doc_store, get_inventory_store, get_order_store
from src.data.redis_lock import named_lock
from src.platform.errors import AppError, ErrorCode
from src.platform.events import emit_event

_FREE_FIELDS = ("allocated", "reserved", "damaged_rejected", "blocked", "qc_hold")


def _dec(v: Any) -> Decimal:
    return Decimal(str(v)) if v is not None else Decimal(0)


def _free(row: dict[str, Any]) -> Decimal:
    return max(Decimal(0), _dec(row.get("on_hand")) - sum((_dec(row.get(f)) for f in _FREE_FIELDS), Decimal(0)))


def gather_line_inputs(product_id: str, qty: Decimal, plant_id: str, target_price: Decimal | None) -> LineInputs:
    s = get_settings()
    inv = get_inventory_store()
    fg_free = sum((_free(r) for r in inv.fg_rows(plant_id) if r["product_id"] == product_id), Decimal(0))
    boms = sorted((b for b in refstore.all_rows("bill_of_materials")
                   if b["product_id"] == product_id and b.get("is_active", True) is not False),
                  key=lambda b: (b.get("version") is None, str(b.get("version") or "")), reverse=True)
    bom_ids = {b["bom_id"] for b in boms}
    items = [bi for bi in refstore.all_rows("bom_items") if bi["bom_id"] in bom_ids]
    cost_of = {m["material_id"]: m.get("standard_cost") for m in refstore.all_rows("materials")}
    sm = refstore.all_rows("supplier_materials")
    buildable = Decimal(0)
    unit_cost: Decimal | None = None
    short_leads: list[int] = []
    remaining = max(Decimal(0), qty - fg_free)
    if items:
        per_unit_units: list[Decimal] = []
        cost = Decimal(0)
        cost_known = True
        for it in items:
            need_per_unit = _dec(it["quantity"]) * (Decimal(1) + _dec(it.get("scrap_factor") or 0))
            if need_per_unit <= 0:
                continue
            free = sum((_free(r) for r in inv.rm_rows(plant_id, [it["material_id"]])), Decimal(0))
            per_unit_units.append(Decimal(math.floor(free / need_per_unit)))
            std = cost_of.get(it["material_id"])
            if std is None:
                cost_known = False
            else:
                cost += need_per_unit * _dec(std)
            if free < need_per_unit * remaining:
                from src.data.stats_hybrid import min_p80_for_material

                p80 = min_p80_for_material(it["material_id"])  # the daily P80 statistic, as in the Postgres query
                if p80 is not None:
                    short_leads.append(int(math.ceil(p80)))
                    continue
                leads = [float(x["avg_lead_time"]) for x in sm if x["material_id"] == it["material_id"]
                         and x.get("approved", True) is not False and x.get("avg_lead_time") is not None]
                short_leads.append(int(math.ceil(min(leads))) if leads else -1)
        buildable = min(per_unit_units) if per_unit_units else Decimal(0)
        unit_cost = cost if cost_known and cost > 0 else None
    purchase_lead = None if (not short_leads or -1 in short_leads) else max(short_leads)
    from src.data.views_hybrid import item_product_resolver

    resolve = item_product_resolver()
    sold = [(str(o.get("created_at") or ""), it) for o in get_order_store().list_orders() for it in (o.get("items") or [])
            if it.get("unit_price") is not None and resolve(o, it) == product_id]
    sold.sort(key=lambda x: x[0], reverse=True)
    hist = [_dec(it["unit_price"]) for _, it in sold[: s.quote_price_history_lines]]
    return LineInputs(product_id=product_id, quantity=qty, fg_free=fg_free, buildable_units=buildable,
                      purchase_lead_days_p80=purchase_lead, price_history=hist, unit_cost=unit_cost,
                      target_price=target_price)


def get_enquiry(enquiry_id: int) -> dict[str, Any] | None:
    return get_order_store().get_enquiry(enquiry_id)


def save_quote(rec: dict[str, Any], actor: str) -> None:
    store = get_doc_store("quotes")
    with named_lock(f"quotes:enquiry:{rec['enquiry_id']}", wait_s=10):
        for q in store.by_index("enquiry_id", rec["enquiry_id"]):
            if q.get("status") == "draft":
                store.update(q["quote_id"], status="superseded")
        store.put(rec["quote_id"], {**rec, "status": "draft", "decided_by": None, "decided_at": None})
    emit_event(None, event_type="quote.created", entity_type="quote", entity_id=rec["quote_id"],
               payload={"enquiry_id": rec["enquiry_id"], "total_amount": rec["total_amount"],
                        "confidence": rec["confidence"]}, actor=actor)


def get_quote(quote_id: str) -> dict[str, Any] | None:
    return get_doc_store("quotes").get(quote_id)


def approve(quote_id: str, actor: str, line_prices: dict[str, float] | None) -> tuple[dict[str, Any], list[dict[str, Any]], float]:
    from src.services.feedback import FeedbackRecord, record_feedback

    store = get_doc_store("quotes")
    with named_lock(f"quotes:{quote_id}", wait_s=10):
        q = store.get(quote_id)
        if not q:
            raise AppError(ErrorCode.NOT_FOUND, f"Quote '{quote_id}' not found.")
        if q["status"] != "draft":
            raise AppError(ErrorCode.INVALID_STATE, f"Quote is '{q['status']}'.")
        lines = q["lines"]
        edits = []
        for ln in lines:
            new_price = (line_prices or {}).get(ln["product_id"])
            if new_price is not None:
                if new_price <= 0:
                    raise AppError(ErrorCode.VALIDATION_ERROR, "Prices must be positive.")
                edits.append((ln["product_id"], ln.get("unit_price"), new_price, ln.get("price_basis")))
                ln["unit_price"] = round(float(new_price), 2)
                ln["line_total"] = round(float(new_price) * float(ln["quantity"]), 2)
                ln["flags"] = [f for f in ln.get("flags", []) if f != "price_requires_review"]
            if ln.get("unit_price") is None:
                raise AppError(ErrorCode.VALIDATION_ERROR, f"Line {ln['product_id']} has no price; provide line_prices.")
        total = round(sum(float(ln["line_total"]) for ln in lines), 2)
        for pid, old, new, basis in edits:
            record_feedback(FeedbackRecord(agent="quote", feedback_type="quote_edit", entity_type="quote",
                                           entity_id=quote_id, field_name=f"unit_price.{pid}", agent_value=old,
                                           human_value=new, actor=actor, context={"price_basis": basis}))
        store.update(quote_id, status="approved", lines=lines, total_amount=total, decided_by=actor, decided_at=time.time())
        if q.get("enquiry_id"):
            get_order_store().set_enquiry_status(int(q["enquiry_id"]), "quoted", only_from=("new",))
    emit_event(None, event_type="quote.approved", entity_type="quote", entity_id=quote_id,
               payload={"total_amount": total}, actor=actor)
    return q, lines, total
