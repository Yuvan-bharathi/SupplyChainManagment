"""Quote service: enquiry -> grounded quote draft -> human approval -> customer email draft."""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from psycopg.rows import dict_row

from src.agents.quotes.engine import LeadParams, LineInputs, quote_line, summarise
from src.config import get_settings
from src.data.backend import is_hybrid
from src.engine.inventory_engine import load_product_catalog, resolve_product_id
from src.platform.db import connection, fetch_one, to_jsonable
from src.platform.errors import AppError, ErrorCode
from src.platform.events import emit_event

_FREE = "(COALESCE(on_hand,0) - COALESCE(allocated,0) - COALESCE(reserved,0) - COALESCE(damaged_rejected,0) - COALESCE(blocked,0) - COALESCE(qc_hold,0))"


def _dec(v: Any) -> Decimal:
    return Decimal(str(v)) if v is not None else Decimal(0)


@contextmanager
def _read_cursor() -> Iterator[Any]:
    """A read cursor on the legacy database; nothing in hybrid mode (the catalogue and stock come from Redis)."""
    if is_hybrid():
        yield None
        return
    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        yield cur


def gather_line_inputs(cur: Any, product_id: str, qty: Decimal, plant_id: str, target_price: Decimal | None) -> LineInputs:
    s = get_settings()
    cur.execute(f"SELECT COALESCE(SUM(GREATEST(0, {_FREE})), 0) AS free FROM scm.finished_goods_stock "
                "WHERE product_id = %s AND plant_id = %s;", (product_id, plant_id))
    fg_free = _dec(cur.fetchone()["free"])

    cur.execute(
        "SELECT bi.material_id, bi.quantity, COALESCE(bi.scrap_factor, 0) AS scrap, m.standard_cost "
        "FROM scm.bill_of_materials b JOIN scm.bom_items bi ON bi.bom_id = b.bom_id "
        "LEFT JOIN scm.materials m ON m.material_id = bi.material_id "
        "WHERE b.product_id = %s AND COALESCE(b.is_active, TRUE) ORDER BY b.version DESC NULLS LAST;",
        (product_id,),
    )
    bom = cur.fetchall()
    buildable = Decimal(0)
    unit_cost: Decimal | None = None
    short_leads: list[int] = []
    remaining = max(Decimal(0), qty - fg_free)
    if bom:
        per_unit_units: list[Decimal] = []
        cost = Decimal(0)
        cost_known = True
        for it in bom:
            need_per_unit = _dec(it["quantity"]) * (Decimal(1) + _dec(it["scrap"]))
            if need_per_unit <= 0:
                continue
            cur.execute(f"SELECT COALESCE(SUM(GREATEST(0, {_FREE})), 0) AS free FROM scm.inventory_stock "
                        "WHERE material_id = %s AND plant_id = %s;", (it["material_id"], plant_id))
            free = _dec(cur.fetchone()["free"])
            per_unit_units.append(Decimal(math.floor(free / need_per_unit)))
            if it.get("standard_cost") is None:
                cost_known = False
            else:
                cost += need_per_unit * _dec(it["standard_cost"])
            if free < need_per_unit * remaining:
                cur.execute(
                    "SELECT MIN(lead_p80) AS p80 FROM scm.supplier_lead_time_stats WHERE material_id = %s AND lead_p80 IS NOT NULL;",
                    (it["material_id"],),
                )
                p80 = cur.fetchone()["p80"]
                if p80 is None:
                    cur.execute("SELECT MIN(avg_lead_time) AS l FROM scm.supplier_materials WHERE material_id = %s "
                                "AND COALESCE(approved, TRUE);", (it["material_id"],))
                    p80 = cur.fetchone()["l"]
                if p80 is not None:
                    short_leads.append(int(math.ceil(float(p80))))
                else:
                    short_leads.append(-1)  # unknown
        buildable = min(per_unit_units) if per_unit_units else Decimal(0)
        unit_cost = cost if cost_known and cost > 0 else None
    purchase_lead = None if (not short_leads or -1 in short_leads) else max(short_leads)
    if not short_leads and remaining > buildable:
        purchase_lead = None
    cur.execute(
        "SELECT unit_price FROM scm.customer_order_items WHERE product_id = %s AND unit_price IS NOT NULL "
        "ORDER BY created_at DESC NULLS LAST LIMIT %s;",
        (product_id, s.quote_price_history_lines),
    )
    hist = [_dec(r["unit_price"]) for r in cur.fetchall()]
    return LineInputs(product_id=product_id, quantity=qty, fg_free=fg_free, buildable_units=buildable,
                      purchase_lead_days_p80=purchase_lead, price_history=hist, unit_cost=unit_cost,
                      target_price=target_price)


def build_quote_for_enquiry(enquiry_id: int, *, actor: str, plant_id: str | None = None,
                            lines_override: list[dict[str, Any]] | None = None, today: date | None = None) -> dict[str, Any]:
    """Create a draft quote. ``lines_override`` lets sales specify product_id/quantity when the enquiry is vague."""
    s = get_settings()
    if is_hybrid():
        from src.data import quotes_hybrid

        enq = quotes_hybrid.get_enquiry(enquiry_id)
    else:
        enq = fetch_one("SELECT * FROM public.enquiries WHERE id = %s;", (enquiry_id,))
    if not enq:
        raise AppError(ErrorCode.NOT_FOUND, f"Enquiry {enquiry_id} not found.")
    plant = (plant_id or s.default_plant_id).upper()
    today = today or datetime.now(UTC).date()
    lp = LeadParams(s.fg_handling_days, s.production_lead_days, s.post_prod_days, s.inbound_qc_days, s.quote_default_transit_days)
    margin = Decimal(str(s.quote_default_margin_pct))
    flags: list[str] = []
    lines: list[dict[str, Any]] = []
    with _read_cursor() as cur:
        if lines_override:
            requests = [(str(x["product_id"]), _dec(x["quantity"])) for x in lines_override]
        else:
            catalog = load_product_catalog(cur)
            pid = resolve_product_id(None, enq.get("product"), catalog)
            if not pid:
                raise AppError(ErrorCode.UNMAPPED_PRODUCT, "Enquiry product could not be matched; specify lines explicitly.",
                               details={"product_text": enq.get("product")})
            if not enq.get("quantity"):
                raise AppError(ErrorCode.VALIDATION_ERROR, "Enquiry has no quantity; specify lines explicitly.")
            requests = [(pid, _dec(enq["quantity"]))]
        target = _dec(enq["target_price"]) if enq.get("target_price") is not None else None
        for pid, qty in requests:
            if qty <= 0:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Quantities must be positive.")
            if is_hybrid():
                from src.data import quotes_hybrid

                inputs = quotes_hybrid.gather_line_inputs(pid, qty, plant, target)
            else:
                inputs = gather_line_inputs(cur, pid, qty, plant, target)
            lines.append(quote_line(inputs, lp, today=today, margin_pct=margin))
    summary = summarise(lines)
    if enq.get("expected_delivery_date") and summary["earliest_complete_delivery"]:
        req = date.fromisoformat(str(enq["expected_delivery_date"])[:10])
        if summary["earliest_complete_delivery"] > req:
            flags.append("misses_requested_date")
    quote_id = f"QT-{uuid.uuid4().hex[:10].upper()}"
    valid_until = today + timedelta(days=s.quote_validity_days)
    assumptions = [
        f"Transit assumed {s.quote_default_transit_days} working day(s) from plant {plant}.",
        "Availability reflects current free stock and is not reserved until an order is placed.",
        f"Supplier lead times use the P80 historical lead time ({s.date_percentile} policy).",
    ]
    if is_hybrid():
        from src.data import quotes_hybrid

        quotes_hybrid.save_quote(to_jsonable({
            "quote_id": quote_id, "enquiry_id": enquiry_id, "customer_id": enq.get("client_name"),
            "contact_email": enq.get("contact_email"), "plant_id": plant, "currency": enq.get("currency") or "INR",
            "lines": lines, "total_amount": summary["total_amount"],
            "earliest_delivery": summary["earliest_complete_delivery"], "confidence": summary["confidence"],
            "assumptions": assumptions, "flags": sorted(set(summary["flags"]) | set(flags)), "valid_until": valid_until,
        }), actor)
        return get_quote(quote_id)
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("UPDATE scm.quotes SET status='superseded', updated_at=now() WHERE enquiry_id=%s AND status='draft';", (enquiry_id,))
        cur.execute(
            """
            INSERT INTO scm.quotes (quote_id, enquiry_id, customer_id, contact_email, plant_id, currency, lines, total_amount,
                                    earliest_delivery, confidence, assumptions, flags, valid_until)
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s::jsonb, %s::jsonb, %s);
            """,
            (quote_id, enquiry_id, enq.get("client_name"), enq.get("contact_email"), plant, enq.get("currency") or "INR",
             json.dumps(to_jsonable(lines)), summary["total_amount"], summary["earliest_complete_delivery"],
             summary["confidence"], json.dumps(assumptions), json.dumps(sorted(set(summary["flags"]) | set(flags))), valid_until),
        )
        emit_event(cur, event_type="quote.created", entity_type="quote", entity_id=quote_id,
                   payload={"enquiry_id": enquiry_id, "total_amount": summary["total_amount"], "confidence": summary["confidence"]},
                   actor=actor)
    return get_quote(quote_id)


def get_quote(quote_id: str) -> dict[str, Any]:
    if is_hybrid():
        from src.data import quotes_hybrid

        q = quotes_hybrid.get_quote(quote_id)
    else:
        q = fetch_one("SELECT * FROM scm.quotes WHERE quote_id = %s;", (quote_id,))
    if not q:
        raise AppError(ErrorCode.NOT_FOUND, f"Quote '{quote_id}' not found.")
    q["ready_to_send"] = "price_requires_review" not in (q.get("flags") or []) and q.get("total_amount") is not None
    return q


def approve_quote(*, quote_id: str, actor: str, line_prices: dict[str, float] | None = None) -> dict[str, Any]:
    """Approve (optionally re-pricing lines) and create the customer email draft for review/send."""
    from src.services.feedback import FeedbackRecord, record_feedback

    if is_hybrid():
        from src.data import quotes_hybrid

        q, lines, total = quotes_hybrid.approve(quote_id, actor, line_prices)
        return _quote_draft(q, quote_id, lines, total, actor)
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM scm.quotes WHERE quote_id=%s FOR UPDATE;", (quote_id,))
        q = cur.fetchone()
        if not q:
            raise AppError(ErrorCode.NOT_FOUND, f"Quote '{quote_id}' not found.")
        if q["status"] != "draft":
            raise AppError(ErrorCode.INVALID_STATE, f"Quote is '{q['status']}'.")
        lines = q["lines"]
        for ln in lines:
            new_price = (line_prices or {}).get(ln["product_id"])
            if new_price is not None:
                if new_price <= 0:
                    raise AppError(ErrorCode.VALIDATION_ERROR, "Prices must be positive.")
                record_feedback(FeedbackRecord(agent="quote", feedback_type="quote_edit", entity_type="quote",
                                               entity_id=quote_id, field_name=f"unit_price.{ln['product_id']}",
                                               agent_value=ln.get("unit_price"), human_value=new_price, actor=actor,
                                               context={"price_basis": ln.get("price_basis")}), cur=cur)
                ln["unit_price"] = round(float(new_price), 2)
                ln["line_total"] = round(float(new_price) * float(ln["quantity"]), 2)
                ln["flags"] = [f for f in ln.get("flags", []) if f != "price_requires_review"]
            if ln.get("unit_price") is None:
                raise AppError(ErrorCode.VALIDATION_ERROR, f"Line {ln['product_id']} has no price; provide line_prices.")
        total = round(sum(float(ln["line_total"]) for ln in lines), 2)
        cur.execute("UPDATE scm.quotes SET status='approved', lines=%s::jsonb, total_amount=%s, decided_by=%s, decided_at=now(), "
                    "updated_at=now() WHERE quote_id=%s;", (json.dumps(to_jsonable(lines)), total, actor, quote_id))
        if q.get("enquiry_id"):
            cur.execute("UPDATE public.enquiries SET status='quoted' WHERE id=%s AND status='new';", (q["enquiry_id"],))
        emit_event(cur, event_type="quote.approved", entity_type="quote", entity_id=quote_id,
                   payload={"total_amount": total}, actor=actor)
    return _quote_draft(q, quote_id, lines, total, actor)


def _quote_draft(q: dict[str, Any], quote_id: str, lines: list[dict[str, Any]], total: float, actor: str) -> dict[str, Any]:
    from src.agents.communications.agent import create_draft

    facts = {
        "quote_id": quote_id, "currency": q["currency"], "lines": lines, "total_amount": total,
        "valid_until": q["valid_until"], "client_name": q.get("customer_id"), "company_name": get_settings().company_name,
        "order_id": quote_id,
    }
    draft = create_draft(kind="quote", facts=facts, to_address=q.get("contact_email"), order_id=None, related_id=quote_id,
                         dedupe_key=f"quote:{quote_id}", use_llm=False, actor=actor)
    return {"quote": get_quote(quote_id), "draft": draft}
