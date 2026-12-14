"""Pure quote computation (no I/O): availability tier, lead time, earliest delivery date and pricing."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from statistics import median
from typing import Any

from src.engine.calendar_utils import add_working_days


@dataclass(frozen=True)
class LeadParams:
    fg_handling_days: int
    production_lead_days: int
    post_prod_days: int
    inbound_qc_days: int
    transit_days: int


@dataclass
class LineInputs:
    product_id: str
    quantity: Decimal
    fg_free: Decimal
    buildable_units: Decimal               # units buildable from free raw material
    purchase_lead_days_p80: int | None     # max P80 supplier lead time over short materials
    price_history: list[Decimal] = field(default_factory=list)
    unit_cost: Decimal | None = None       # BOM standard cost per unit
    target_price: Decimal | None = None


def money(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def price_line(inp: LineInputs, margin_pct: Decimal) -> tuple[Decimal | None, str]:
    """Return (unit_price, basis). History median beats cost-plus; None means human pricing needed."""
    hist = [p for p in inp.price_history if p is not None and p > 0]
    if len(hist) >= 3:
        return money(Decimal(str(median(hist)))), f"median of last {len(hist)} sold prices"
    if inp.unit_cost is not None and inp.unit_cost > 0:
        return money(inp.unit_cost * (Decimal(1) + margin_pct / Decimal(100))), f"BOM cost + {margin_pct}% margin"
    if hist:
        return money(Decimal(str(median(hist)))), f"median of {len(hist)} sold price(s) (thin history)"
    return None, "no price basis"


def availability(inp: LineInputs, p: LeadParams) -> tuple[str, int | None, list[str]]:
    """Return (tier, lead working days, flags)."""
    flags: list[str] = []
    q = inp.quantity
    if inp.fg_free >= q:
        return "in_stock", p.fg_handling_days + p.transit_days, flags
    remaining = q - max(inp.fg_free, Decimal(0))
    if inp.buildable_units >= remaining:
        tier = "partial_stock_then_build" if inp.fg_free > 0 else "build_from_stock"
        return tier, p.production_lead_days + p.post_prod_days + p.transit_days, flags
    if inp.purchase_lead_days_p80 is None:
        flags.append("no_supplier_lead_time")
        return "needs_purchase", None, flags
    lead = inp.purchase_lead_days_p80 + p.inbound_qc_days + p.production_lead_days + p.post_prod_days + p.transit_days
    return "needs_purchase", lead, flags


def quote_line(inp: LineInputs, p: LeadParams, *, today: date, margin_pct: Decimal) -> dict[str, Any]:
    unit_price, basis = price_line(inp, margin_pct)
    tier, lead, flags = availability(inp, p)
    if unit_price is None:
        flags.append("price_requires_review")
    if unit_price is not None and inp.target_price is not None and unit_price > inp.target_price:
        flags.append("above_target_price")
    available = add_working_days(today, lead) if lead is not None else None
    line_total = money(unit_price * inp.quantity) if unit_price is not None else None
    return {
        "product_id": inp.product_id,
        "quantity": inp.quantity,
        "unit_price": unit_price,
        "line_total": line_total,
        "price_basis": basis,
        "availability": tier,
        "lead_time_working_days": lead,
        "available_date": available,
        "flags": flags,
        "evidence": {
            "fg_free": inp.fg_free,
            "buildable_units": inp.buildable_units,
            "purchase_lead_days_p80": inp.purchase_lead_days_p80,
            "price_history_n": len(inp.price_history),
        },
    }


def summarise(lines: list[dict[str, Any]]) -> dict[str, Any]:
    priced = [ln for ln in lines if ln["line_total"] is not None]
    dates = [ln["available_date"] for ln in lines if ln["available_date"] is not None]
    all_flags = sorted({f for ln in lines for f in ln["flags"]})
    complete = len(priced) == len(lines) and len(dates) == len(lines)
    if not complete:
        confidence = "low"
    elif any(ln["availability"] == "needs_purchase" for ln in lines):
        confidence = "medium"
    else:
        confidence = "high"
    return {
        "total_amount": money(sum((ln["line_total"] for ln in priced), Decimal(0))) if priced else None,
        "earliest_complete_delivery": max(dates) if len(dates) == len(lines) and dates else None,
        "confidence": confidence,
        "flags": all_flags,
        "ready_to_send": complete and "price_requires_review" not in all_flags,
    }
