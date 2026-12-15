"""Deterministic, fact-grounded email templates (the safe baseline every LLM draft is checked against)."""

from __future__ import annotations

from datetime import date
from typing import Any

DraftKind = str


def fmt_date(value: Any) -> str:
    """Render ISO dates as '18 Dec 2026' (unambiguous across locales)."""
    if value is None or value == "":
        return "to be confirmed"
    d = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    return d.strftime("%d %b %Y").lstrip("0")


def _greeting(facts: dict[str, Any]) -> str:
    name = (facts.get("contact_name") or facts.get("client_name") or "").strip()
    return f"Dear {name}," if name else "Hello,"


def _sign_off(facts: dict[str, Any]) -> str:
    return f"\n\nKind regards,\n{facts.get('company_name') or 'Customer Service'}"


def _po_ref(facts: dict[str, Any]) -> str:
    po = facts.get("po_number")
    oid = facts.get("order_id")
    if po and oid:
        return f"PO {po} (our ref {oid})"
    if po:
        return f"PO {po}"
    return f"order {oid}" if oid else "your order"


def render(kind: DraftKind, facts: dict[str, Any]) -> tuple[str, str]:
    """Return (subject, body) for a draft kind from grounded facts only."""
    ref = _po_ref(facts)
    if kind == "order_acknowledgement":
        lines = "\n".join(
            f"  - {it.get('product') or it.get('product_id')}: {it.get('quantity')}" for it in facts.get("items") or []
        )
        body = (
            f"{_greeting(facts)}\n\nThank you for your purchase order. We have received {ref} and it is now being "
            f"processed.\n\nItems received:\n{lines or '  - (see attached PO)'}\n\n"
            "We will confirm the delivery date as soon as our planning team has reviewed availability."
        )
        return f"Order received: {ref}", body + _sign_off(facts)

    if kind == "delivery_promise":
        first, complete = facts.get("first_delivery_date"), facts.get("complete_delivery_date")
        partial = ""
        if first and complete and str(first) != str(complete):
            partial = f" A first partial delivery is planned for {fmt_date(first)}."
        late = ""
        if facts.get("meets_request") is False and facts.get("requested_date"):
            late = (
                f"\n\nPlease note this is later than your requested date of {fmt_date(facts['requested_date'])}. "
                "If the requested date is critical, reply to this email and we will review options with you."
            )
        synthetic = ""
        if facts.get("synthetic_estimate"):
            synthetic = (
                "\n\nNote: the transit part of this date is an estimate based on simulated (demonstration) shipment "
                "history and is indicative only."
            )
        body = (
            f"{_greeting(facts)}\n\nWe are pleased to confirm {ref}. The order will be delivered in full by "
            f"{fmt_date(complete)}.{partial}{late}{synthetic}"
        )
        return f"Delivery date confirmed: {ref}", body + _sign_off(facts)

    if kind == "delay_alert":
        new_date = facts.get("new_delivery_date")
        new_txt = f"Our revised delivery date is {fmt_date(new_date)}." if new_date else "We will send a revised date shortly."
        body = (
            f"{_greeting(facts)}\n\nWe want to let you know early that {ref}, previously confirmed for "
            f"{fmt_date(facts.get('previous_delivery_date'))}, is at risk of delay. {new_txt}\n\n"
            "We are working to minimise the impact and will keep you updated. We apologise for the inconvenience."
        )
        return f"Update on your order: {ref}", body + _sign_off(facts)

    if kind == "change_confirmation":
        changes = "\n".join(f"  - {c}" for c in facts.get("change_lines") or [])
        body = (
            f"{_greeting(facts)}\n\nWe have processed your change request for {ref}:\n{changes}\n\n"
            "Any impact on the delivery date will be confirmed separately."
        )
        return f"Change confirmed: {ref}", body + _sign_off(facts)

    if kind == "needs_information":
        missing = ", ".join(facts.get("missing_fields") or []) or "a few details"
        body = (
            f"{_greeting(facts)}\n\nThank you for your email regarding {ref}. To process it we need: {missing}. "
            "Please reply to this email with the details."
        )
        return f"Information needed: {ref}", body + _sign_off(facts)

    if kind == "quote":
        lines = "\n".join(
            f"  - {ln.get('product_id')}: qty {ln.get('quantity')} @ {facts.get('currency')} {ln.get('unit_price')} "
            f"= {facts.get('currency')} {ln.get('line_total')}; available {fmt_date(ln.get('available_date'))}"
            for ln in facts.get("lines") or []
        )
        body = (
            f"{_greeting(facts)}\n\nThank you for your enquiry. Please find our quotation {facts.get('quote_id')}:\n"
            f"{lines}\n\nTotal: {facts.get('currency')} {facts.get('total_amount')}\n"
            f"This quotation is valid until {fmt_date(facts.get('valid_until'))}."
        )
        return f"Quotation {facts.get('quote_id')}", body + _sign_off(facts)

    if kind in ("supplier_rfq", "supplier_followup"):
        if kind == "supplier_rfq":
            ask = (
                f"Please quote for {facts.get('quantity')} {facts.get('uom') or 'units'} of {facts.get('material_id')} "
                f"required by {fmt_date(facts.get('need_by_date'))}, including unit price, MOQ and lead time."
            )
            subject = f"Request for quotation: {facts.get('material_id')}"
        else:
            ask = (
                f"Please confirm the current delivery date for PO {facts.get('po_number')} "
                f"({facts.get('material_id')}), expected on {fmt_date(facts.get('expected_date'))}."
            )
            subject = f"Delivery confirmation request: PO {facts.get('po_number')}"
        body = f"{_greeting(facts)}\n\n{ask}" + _sign_off(facts)
        return subject, body

    raise ValueError(f"Unknown draft kind '{kind}'.")
