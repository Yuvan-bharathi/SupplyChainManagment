"""Purchase order document: PO + lines + supplier + plant (+ winning quote terms) -> checked, rendered PDF.

``build_purchase_order`` is pure (facts in, spec + checks out) so it is unit-tested without a database;
``generate_purchase_order_document`` loads the facts, builds, renders and stores a reviewable version.
Line amounts are recomputed from quantity x unit price; the PO header total must agree with them.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from src.agents.documents.common import (
    SUPPLY_LABEL,
    Check,
    amount_in_words,
    fmt_amount,
    fmt_qty,
    gstin_format_ok,
    money,
    qty,
    supply_type,
)
from src.agents.documents.pdf import DocSpec, render_pdf
from src.agents.documents.store import save_document
from src.config import get_settings
from src.data.backend import is_hybrid
from src.platform.db import fetch_one
from src.platform.errors import AppError, ErrorCode

TEMPLATE_VERSION = "purchase_order/1.0"
TOTAL_TOLERANCE = Decimal("0.005")  # header vs line total may differ by at most 0.5% (rounding in the source system)
OPEN_STATUSES = {"open", "issued", "in_transit", "partially_received"}


# One statement, one round trip: the PO, its lines, supplier, plant and the winning quote's terms.
_PO_FACTS_SQL = """
WITH po AS (SELECT po_id, rfq_id, supplier_id, budget_id, approval_id, total_cost, currency_code, status, plant_id,
                   created_at FROM scm.purchase_orders WHERE po_id = %(id)s)
SELECT json_build_object(
  'po', (SELECT to_json(po) FROM po),
  'lines', COALESCE((SELECT json_agg(l ORDER BY l.po_line_id) FROM (
      SELECT l.po_line_id, l.material_id, m.code, m.name, m.unit_of_measure, m.hsn_code,
             l.quantity, l.unit_price, l.promised_date
      FROM scm.purchase_order_lines l LEFT JOIN scm.materials m ON m.material_id = l.material_id
      WHERE l.po_id = %(id)s) l), '[]'::json),
  'supplier', (SELECT to_json(s) FROM (SELECT s.supplier_id, s.name, s.email, s.gstin, s.country
                                        FROM scm.suppliers s JOIN po ON po.supplier_id = s.supplier_id) s),
  'plant', (SELECT to_json(pt) FROM (SELECT pt.plant_id, pt.name, pt.state, pt.gstin
                                      FROM scm.plants pt JOIN po ON po.plant_id = pt.plant_id) pt),
  'quote', (SELECT to_json(q) FROM (SELECT q.quote_id, q.payment_terms, q.lead_time, q.valid_until
                                     FROM scm.supplier_quotes q JOIN po ON po.rfq_id = q.rfq_id AND po.supplier_id = q.supplier_id
                                     ORDER BY q.is_selected DESC NULLS LAST, q.created_at DESC LIMIT 1) q)
) AS facts;
"""


def _po_facts_redis(po_id: str) -> dict[str, Any]:
    """The same fact object the SQL builds, from the manufacturing360 snapshot (and seeded quotes) in Redis."""
    from src.data import refstore

    po = refstore.get_row("purchase_orders", po_id)
    if not po:
        return {}
    mats = {m["material_id"]: m for m in refstore.all_rows("materials")}
    lines = []
    for ln in sorted((x for x in refstore.all_rows("purchase_order_lines") if x["po_id"] == po_id), key=lambda x: x["po_line_id"]):
        m = mats.get(ln["material_id"]) or {}
        lines.append({"po_line_id": ln["po_line_id"], "material_id": ln["material_id"], "code": m.get("code"),
                      "name": m.get("name"), "unit_of_measure": m.get("unit_of_measure"), "hsn_code": m.get("hsn_code"),
                      "quantity": ln.get("quantity"), "unit_price": ln.get("unit_price"),
                      "promised_date": ln.get("promised_date")})
    sup = refstore.get_row("suppliers", po["supplier_id"]) if po.get("supplier_id") else None
    plant = refstore.get_row("plants", po["plant_id"]) if po.get("plant_id") else None
    quotes = sorted((q for q in refstore.all_rows("supplier_quotes")
                     if po.get("rfq_id") and q["rfq_id"] == po["rfq_id"] and q["supplier_id"] == po["supplier_id"]),
                    key=lambda q: (not q.get("is_selected"), str(q.get("created_at"))))
    return {
        "po": {k: po.get(k) for k in ("po_id", "rfq_id", "supplier_id", "budget_id", "approval_id", "total_cost",
                                      "currency_code", "status", "plant_id", "created_at")},
        "lines": lines,
        "supplier": {k: sup.get(k) for k in ("supplier_id", "name", "email", "gstin", "country")} if sup else None,
        "plant": {k: plant.get(k) for k in ("plant_id", "name", "state", "gstin")} if plant else None,
        "quote": {k: quotes[0].get(k) for k in ("quote_id", "payment_terms", "lead_time", "valid_until")} if quotes else None,
    }


def load_purchase_order_facts(po_id: str) -> dict[str, Any]:
    if is_hybrid():
        facts = _po_facts_redis(po_id)
    else:
        row = fetch_one(_PO_FACTS_SQL, {"id": po_id})
        facts = dict((row or {}).get("facts") or {})
    if not facts.get("po"):
        raise AppError(ErrorCode.NOT_FOUND, f"Purchase order '{po_id}' not found.")
    s = get_settings()
    facts["company"] = {"name": s.company_name, "address": s.company_address}
    return facts


def check_purchase_order(facts: dict[str, Any], *, today: date | None = None) -> tuple[list[Check], Decimal]:
    """Return (checks, line subtotal)."""
    today = today or datetime.now(UTC).date()
    po, lines, supplier, plant = facts["po"], facts["lines"], facts.get("supplier"), facts.get("plant")
    checks: list[Check] = []
    if not supplier:
        checks.append(Check("SUPPLIER_MISSING", "blocking", f"Supplier {po.get('supplier_id')} is not in the supplier master."))
    if not plant:
        checks.append(Check("PLANT_MISSING", "blocking", f"Plant {po.get('plant_id')} is not in the plant master."))
    if not lines:
        checks.append(Check("PO_NO_LINES", "blocking", "The purchase order has no lines."))
    subtotal = Decimal("0.00")
    for ln in lines:
        ref = ln.get("code") or ln.get("material_id")
        q, p = qty(ln.get("quantity")), ln.get("unit_price")
        if q <= 0:
            checks.append(Check("LINE_QTY_INVALID", "blocking", f"{ref}: quantity must be greater than zero."))
        if p is None or money(p) <= 0:
            checks.append(Check("LINE_PRICE_MISSING", "blocking", f"{ref}: unit price is missing or zero."))
        if not ln.get("name"):
            checks.append(Check("MATERIAL_UNKNOWN", "blocking", f"{ln.get('material_id')}: material is not in the material master."))
        elif not ln.get("hsn_code"):
            checks.append(Check("HSN_MISSING", "warning", f"{ref}: HSN code is missing in the material master."))
        promised = (ln.get("promised_date") or "")[:10]
        if promised and po.get("status") in OPEN_STATUSES and promised < today.isoformat():
            checks.append(Check("PROMISED_DATE_PAST", "warning", f"{ref}: promised date {promised} is already past."))
        subtotal += money(q * money(p))
    header = money(po.get("total_cost"))
    cur = (po.get("currency_code") or "INR").upper()
    if lines and header > 0 and abs(header - subtotal) > TOTAL_TOLERANCE * max(subtotal, Decimal("1")):
        checks.append(Check("PO_TOTAL_MISMATCH", "blocking",
                            f"PO header total {fmt_amount(header, cur)} does not match the sum of its lines {fmt_amount(subtotal, cur)}."))
    if supplier:
        domestic = (supplier.get("country") or "IN").upper() == "IN"
        if domestic and not supplier.get("gstin"):
            checks.append(Check("SUPPLIER_GSTIN_MISSING", "warning", "Domestic supplier has no GSTIN in the supplier master."))
        elif domestic and not gstin_format_ok(supplier.get("gstin")):
            checks.append(Check("SUPPLIER_GSTIN_INVALID", "warning", f"Supplier GSTIN '{supplier.get('gstin')}' is not in a valid format."))
        if not supplier.get("email"):
            checks.append(Check("SUPPLIER_EMAIL_MISSING", "warning", "Supplier has no email address; the PO cannot be emailed."))
    if plant and not gstin_format_ok(plant.get("gstin")):
        checks.append(Check("PLANT_GSTIN_INVALID", "warning", f"Plant GSTIN '{plant.get('gstin')}' is missing or invalid."))
    if po.get("status") not in OPEN_STATUSES:
        checks.append(Check("PO_NOT_OPEN", "info", f"PO status is '{po.get('status')}'; this is a reprint."))
    return checks, subtotal


def build_purchase_order(facts: dict[str, Any], *, today: date | None = None) -> tuple[DocSpec, list[Check], dict[str, Any]]:
    po, lines = facts["po"], facts["lines"]
    supplier = facts.get("supplier") or {}
    plant = facts.get("plant") or {}
    quote = facts.get("quote") or {}
    company = facts.get("company") or {}
    checks, subtotal = check_purchase_order(facts, today=today)
    currency = (po.get("currency_code") or "INR").upper()
    stype = supply_type(supplier.get("country"), supplier.get("gstin"), plant.get("gstin"))

    rows = []
    for i, ln in enumerate(lines, 1):
        q, p = qty(ln.get("quantity")), money(ln.get("unit_price"))
        rows.append([
            str(i),
            f"{ln.get('code') or ln.get('material_id')}\n{ln.get('name') or ''}".strip(),
            ln.get("hsn_code") or "-",
            ln.get("unit_of_measure") or "-",
            fmt_qty(q),
            fmt_amount(p, currency),
            (ln.get("promised_date") or "-")[:10],
            fmt_amount(money(q * p), currency),
        ])

    notes = []
    if stype == "import":
        notes.append("Import purchase: IGST and customs duty are paid at the port of entry and are not included above.")
    else:
        notes.append("Prices are exclusive of GST; GST is charged as applicable on the supplier's tax invoice.")
    if quote.get("payment_terms"):
        notes.append(f"Payment terms: {quote['payment_terms']} (as agreed in quote {quote.get('quote_id') or po.get('rfq_id')}).")
    notes += [
        f"Quote PO number {po['po_id']} on every advance shipment notice, e-way bill, delivery challan and invoice.",
        "Deliver each line by the date shown. Notify us immediately of any expected delay.",
        "Goods are inspected on receipt. Rejected quantities are returned at the supplier's cost and debited.",
    ]

    company_lines = [x for x in (company.get("address"),) if x]
    if plant:
        company_lines.append(f"{plant.get('name')} ({plant.get('state')}) · GSTIN {plant.get('gstin') or 'not set'}")

    spec = DocSpec(
        title="PURCHASE ORDER",
        number=po["po_id"],
        company_name=company.get("name") or "Our Company",
        company_lines=company_lines,
        meta=[
            ("PO date", (po.get("created_at") or "")[:10] or "-"),
            ("Currency", currency),
            ("RFQ reference", po.get("rfq_id") or "-"),
            ("Approval reference", po.get("approval_id") or "-"),
            ("Supply type", SUPPLY_LABEL[stype]),
        ],
        parties=[
            ("Supplier", [supplier.get("name") or po.get("supplier_id") or "-",
                          f"Supplier ID: {po.get('supplier_id')}",
                          f"GSTIN: {supplier.get('gstin') or ('not applicable (import)' if stype == 'import' else 'not available')}",
                          f"Email: {supplier.get('email') or '-'}",
                          f"Country: {supplier.get('country') or '-'}"]),
            ("Bill to and ship to", [f"{company.get('name') or 'Our Company'}, {plant.get('name') or po.get('plant_id')}",
                                     f"State: {plant.get('state') or '-'}",
                                     f"GSTIN: {plant.get('gstin') or '-'}"]),
        ],
        columns=["#", "Material", "HSN", "UoM", "Quantity", f"Unit price ({currency})", "Deliver by", f"Amount ({currency})"],
        col_widths=[0.05, 0.29, 0.1, 0.08, 0.1, 0.13, 0.11, 0.14],
        align=["C", "L", "C", "C", "R", "R", "C", "R"],
        rows=rows,
        totals=[("Subtotal", fmt_amount(subtotal, currency)),
                ("Customs duty and IGST", "Paid at port of entry") if stype == "import" else ("GST", "As applicable"),
                (f"Total ({currency}, excl. {'duties' if stype == 'import' else 'GST'})", fmt_amount(subtotal, currency))],
        amount_words=amount_in_words(subtotal, currency),
        notes=notes,
        signatory=f"For {company.get('name') or 'Our Company'}",
        footer=f"{po['po_id']} · generated by the Document agent from system records · template {TEMPLATE_VERSION}",
        accent=get_settings().document_accent_color,
    )
    summary = {"subtotal": str(subtotal), "currency": currency, "supply_type": stype, "lines": len(lines)}
    return spec, checks, summary


def generate_purchase_order_document(po_id: str, *, actor: str = "agent:documents") -> dict[str, Any]:
    facts = load_purchase_order_facts(po_id)
    spec, checks, summary = build_purchase_order(facts)
    pdf = render_pdf(spec)
    doc = save_document(
        doc_type="purchase_order", entity_type="purchase_order", entity_id=po_id, order_id=None,
        title=f"Purchase order {po_id}", file_name=f"{po_id}.pdf", mime_type="application/pdf", content=pdf,
        facts=facts, checks=checks, template_version=TEMPLATE_VERSION, actor=actor,
    )
    return doc | {"summary": summary}
