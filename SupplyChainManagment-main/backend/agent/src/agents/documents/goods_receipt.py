"""Goods receipt note (GRN) and, when goods were rejected, the supplier debit note.

Both are built from the same facts: GRN + lines, the PO lines they receive against (ordered quantity, unit price),
the ASN (e-way bill), supplier, plant. The debit note value is rejected quantity x PO unit price, so the money
recovered matches what the PO committed to pay. ``build_*`` functions are pure and unit-tested offline.
"""

from __future__ import annotations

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

GRN_TEMPLATE = "goods_receipt_note/1.0"
DEBIT_TEMPLATE = "debit_note/1.0"


# One statement, one round trip: every fact the GRN and debit note need, as a single JSON object.
_GRN_FACTS_SQL = """
WITH g AS (SELECT grn_id, po_id, asn_id, arrival_date, status, plant_id
           FROM scm.goods_receipt_notes WHERE grn_id = %(id)s)
SELECT json_build_object(
  'grn', (SELECT to_json(g) FROM g),
  'po', (SELECT to_json(p) FROM (SELECT po.po_id, po.supplier_id, po.currency_code, po.status, po.plant_id
                                  FROM scm.purchase_orders po JOIN g ON g.po_id = po.po_id) p),
  'lines', COALESCE((SELECT json_agg(l ORDER BY l.grn_line_id) FROM (
      SELECT gl.grn_line_id, gl.po_line_id, gl.lot_id, gl.qty_received, gl.qty_accepted, gl.qty_rejected,
             pl.po_id AS line_po_id, pl.quantity AS qty_ordered, pl.unit_price, pl.material_id,
             m.code, m.name, m.unit_of_measure, m.hsn_code,
             (SELECT COALESCE(SUM(x.qty_received), 0) FROM scm.grn_lines x WHERE x.po_line_id = gl.po_line_id)
                 AS received_to_date
      FROM scm.grn_lines gl
      LEFT JOIN scm.purchase_order_lines pl ON pl.po_line_id = gl.po_line_id
      LEFT JOIN scm.materials m ON m.material_id = pl.material_id
      WHERE gl.grn_id = %(id)s) l), '[]'::json),
  'asn', (SELECT to_json(a) FROM (SELECT a.asn_id, a.ship_date, a.eta, a.eway_bill_no
                                   FROM scm.asns a JOIN g ON g.asn_id = a.asn_id) a),
  'supplier', (SELECT to_json(s) FROM (SELECT s.supplier_id, s.name, s.email, s.gstin, s.country
                                        FROM scm.suppliers s JOIN scm.purchase_orders po ON po.supplier_id = s.supplier_id
                                        JOIN g ON g.po_id = po.po_id) s),
  'plant', (SELECT to_json(pt) FROM (SELECT pt.plant_id, pt.name, pt.state, pt.gstin
                                      FROM scm.plants pt JOIN g ON g.plant_id = pt.plant_id) pt)
) AS facts;
"""


def _grn_facts_redis(grn_id: str) -> dict[str, Any]:
    """The same fact object the SQL builds, from the manufacturing360 snapshot in Redis."""
    from src.data import refstore

    g = refstore.get_row("goods_receipt_notes", grn_id)
    if not g:
        return {}
    po = refstore.get_row("purchase_orders", g["po_id"]) or {}
    pol = {x["po_line_id"]: x for x in refstore.all_rows("purchase_order_lines")}
    mats = {m["material_id"]: m for m in refstore.all_rows("materials")}
    all_lines = refstore.all_rows("grn_lines")
    received: dict[str, float] = {}
    for x in all_lines:
        received[x["po_line_id"]] = received.get(x["po_line_id"], 0.0) + float(x.get("qty_received") or 0)
    lines = []
    for gl in sorted((x for x in all_lines if x["grn_id"] == grn_id), key=lambda x: x["grn_line_id"]):
        pl = pol.get(gl["po_line_id"]) or {}
        m = mats.get(pl.get("material_id")) or {}
        lines.append({
            "grn_line_id": gl["grn_line_id"], "po_line_id": gl["po_line_id"], "lot_id": gl.get("lot_id"),
            "qty_received": gl.get("qty_received"), "qty_accepted": gl.get("qty_accepted"),
            "qty_rejected": gl.get("qty_rejected"), "line_po_id": pl.get("po_id"), "qty_ordered": pl.get("quantity"),
            "unit_price": pl.get("unit_price"), "material_id": pl.get("material_id"), "code": m.get("code"),
            "name": m.get("name"), "unit_of_measure": m.get("unit_of_measure"), "hsn_code": m.get("hsn_code"),
            "received_to_date": received.get(gl["po_line_id"], 0.0)})
    sup = refstore.get_row("suppliers", po.get("supplier_id")) if po.get("supplier_id") else None
    plant = refstore.get_row("plants", g["plant_id"]) if g.get("plant_id") else None
    asn = refstore.get_row("asns", g["asn_id"]) if g.get("asn_id") else None
    return {
        "grn": {k: g.get(k) for k in ("grn_id", "po_id", "asn_id", "arrival_date", "status", "plant_id")},
        "po": {k: po.get(k) for k in ("po_id", "supplier_id", "currency_code", "status", "plant_id")} if po else None,
        "lines": lines,
        "asn": {k: asn.get(k) for k in ("asn_id", "ship_date", "eta", "eway_bill_no")} if asn else None,
        "supplier": {k: sup.get(k) for k in ("supplier_id", "name", "email", "gstin", "country")} if sup else None,
        "plant": {k: plant.get(k) for k in ("plant_id", "name", "state", "gstin")} if plant else None,
    }


def load_goods_receipt_facts(grn_id: str) -> dict[str, Any]:
    if is_hybrid():
        facts = _grn_facts_redis(grn_id)
    else:
        row = fetch_one(_GRN_FACTS_SQL, {"id": grn_id})
        facts = dict((row or {}).get("facts") or {})
    if not facts.get("grn"):
        raise AppError(ErrorCode.NOT_FOUND, f"Goods receipt '{grn_id}' not found.")
    s = get_settings()
    facts["company"] = {"name": s.company_name, "address": s.company_address}
    return facts


def _eway(asn: dict[str, Any] | None) -> str:
    raw = (asn or {}).get("eway_bill_no")
    if raw in (None, ""):
        return "-"
    try:  # stored as a float column in the source system
        return str(int(Decimal(str(raw))))
    except (ArithmeticError, ValueError):
        return str(raw)


def _company_lines(facts: dict[str, Any]) -> list[str]:
    company, plant = facts.get("company") or {}, facts.get("plant") or {}
    out = [x for x in (company.get("address"),) if x]
    if plant:
        out.append(f"{plant.get('name')} ({plant.get('state')}) · GSTIN {plant.get('gstin') or 'not set'}")
    return out


def check_goods_receipt(facts: dict[str, Any]) -> list[Check]:
    grn, po, lines = facts["grn"], facts.get("po"), facts["lines"]
    checks: list[Check] = []
    if not po:
        checks.append(Check("PO_MISSING", "blocking", f"Purchase order {grn.get('po_id')} is not in the system."))
    if not facts.get("supplier"):
        checks.append(Check("SUPPLIER_MISSING", "blocking", "The supplier of this receipt is not in the supplier master."))
    if not lines:
        checks.append(Check("GRN_NO_LINES", "blocking", "The goods receipt has no lines."))
    for ln in lines:
        ref = ln.get("code") or ln.get("po_line_id")
        rec, acc, rej = qty(ln.get("qty_received")), qty(ln.get("qty_accepted")), qty(ln.get("qty_rejected"))
        if not ln.get("line_po_id"):
            checks.append(Check("PO_LINE_MISSING", "blocking", f"{ln.get('po_line_id')}: PO line not found."))
        elif ln["line_po_id"] != grn.get("po_id"):
            checks.append(Check("LINE_PO_MISMATCH", "blocking",
                                f"{ref}: line belongs to {ln['line_po_id']}, not to the receipt's PO {grn.get('po_id')}."))
        if min(rec, acc, rej) < 0 or rec != acc + rej:
            checks.append(Check("QTY_NOT_RECONCILED", "blocking",
                                f"{ref}: received {fmt_qty(rec)} must equal accepted {fmt_qty(acc)} + rejected {fmt_qty(rej)}."))
        ordered, to_date = qty(ln.get("qty_ordered")), qty(ln.get("received_to_date"))
        if ordered > 0 and to_date > ordered:
            checks.append(Check("OVER_RECEIPT", "warning",
                                f"{ref}: {fmt_qty(to_date)} received to date against {fmt_qty(ordered)} ordered."))
        if rej > 0:
            checks.append(Check("GOODS_REJECTED", "info", f"{ref}: {fmt_qty(rej)} rejected; a debit note is prepared."))
    if not facts.get("asn"):
        checks.append(Check("ASN_MISSING", "warning", "No advance shipment notice is linked to this receipt."))
    return checks


def build_goods_receipt(facts: dict[str, Any]) -> tuple[DocSpec, list[Check]]:
    grn, asn = facts["grn"], facts.get("asn") or {}
    supplier, plant, company = facts.get("supplier") or {}, facts.get("plant") or {}, facts.get("company") or {}
    checks = check_goods_receipt(facts)
    rows, tot = [], {"rec": Decimal(0), "acc": Decimal(0), "rej": Decimal(0)}
    for i, ln in enumerate(facts["lines"], 1):
        rec, acc, rej = qty(ln.get("qty_received")), qty(ln.get("qty_accepted")), qty(ln.get("qty_rejected"))
        tot["rec"], tot["acc"], tot["rej"] = tot["rec"] + rec, tot["acc"] + acc, tot["rej"] + rej
        rows.append([str(i), f"{ln.get('code') or ln.get('material_id') or '-'}\n{ln.get('name') or ''}".strip(),
                     ln.get("po_line_id") or "-", ln.get("lot_id") or "-", ln.get("unit_of_measure") or "-",
                     fmt_qty(qty(ln.get("qty_ordered"))), fmt_qty(rec), fmt_qty(acc), fmt_qty(rej)])
    notes = [f"Received against purchase order {grn.get('po_id')}" + (f" and shipment notice {grn['asn_id']}." if grn.get("asn_id") else ".")]
    if tot["rej"] > 0:
        notes.append(f"{fmt_qty(tot['rej'])} units were rejected at inspection; debit note DN-{grn['grn_id']} is raised for their value.")
    notes.append("Accepted quantities are added to stock and are eligible for payment against the supplier's tax invoice.")
    spec = DocSpec(
        title="GOODS RECEIPT NOTE",
        number=grn["grn_id"],
        company_name=company.get("name") or "Our Company",
        company_lines=_company_lines(facts),
        meta=[("Arrival date", (grn.get("arrival_date") or "-")[:10]), ("PO reference", grn.get("po_id") or "-"),
              ("ASN reference", grn.get("asn_id") or "-"), ("E-way bill no.", _eway(asn)),
              ("Receipt status", (grn.get("status") or "-").replace("_", " ").capitalize())],
        parties=[("Supplier", [supplier.get("name") or "-", f"Supplier ID: {supplier.get('supplier_id') or '-'}",
                               f"GSTIN: {supplier.get('gstin') or '-'}", f"Country: {supplier.get('country') or '-'}"]),
                 ("Received at", [f"{company.get('name') or 'Our Company'}, {plant.get('name') or grn.get('plant_id')}",
                                  f"State: {plant.get('state') or '-'}", f"GSTIN: {plant.get('gstin') or '-'}"])],
        columns=["#", "Material", "PO line", "Lot", "UoM", "Ordered", "Received", "Accepted", "Rejected"],
        col_widths=[0.05, 0.19, 0.14, 0.13, 0.06, 0.1, 0.11, 0.11, 0.11],
        align=["C", "L", "C", "C", "C", "R", "R", "R", "R"],
        rows=rows,
        totals=[("Total received", fmt_qty(tot["rec"])), ("Total rejected", fmt_qty(tot["rej"])),
                ("Total accepted", fmt_qty(tot["acc"]))],
        notes=notes,
        signatory="Received and inspected by",
        footer=f"{grn['grn_id']} · generated by the Document agent from system records · template {GRN_TEMPLATE}",
        accent=get_settings().document_accent_color,
    )
    return spec, checks


def check_debit_note(facts: dict[str, Any]) -> list[Check]:
    checks: list[Check] = []
    supplier = facts.get("supplier") or {}
    for ln in facts["lines"]:
        if qty(ln.get("qty_rejected")) > 0 and (ln.get("unit_price") is None or money(ln.get("unit_price")) <= 0):
            checks.append(Check("LINE_PRICE_MISSING", "blocking",
                                f"{ln.get('code') or ln.get('po_line_id')}: PO unit price is missing, so the debit value is unknown."))
    if not facts.get("po"):
        checks.append(Check("PO_MISSING", "blocking", "The purchase order is not in the system."))
    if not supplier:
        checks.append(Check("SUPPLIER_MISSING", "blocking", "The supplier is not in the supplier master."))
    elif (supplier.get("country") or "IN").upper() == "IN" and not gstin_format_ok(supplier.get("gstin")):
        checks.append(Check("SUPPLIER_GSTIN_INVALID", "warning", "Domestic supplier GSTIN is missing or invalid; GST reversal needs it."))
    if not supplier.get("email"):
        checks.append(Check("SUPPLIER_EMAIL_MISSING", "warning", "Supplier has no email address; the debit note cannot be emailed."))
    return checks


def build_debit_note(facts: dict[str, Any]) -> tuple[DocSpec, list[Check], Decimal] | None:
    """Return None when nothing was rejected (no debit note is needed)."""
    rejected = [ln for ln in facts["lines"] if qty(ln.get("qty_rejected")) > 0]
    if not rejected:
        return None
    grn, po = facts["grn"], facts.get("po") or {}
    supplier, plant, company = facts.get("supplier") or {}, facts.get("plant") or {}, facts.get("company") or {}
    currency = (po.get("currency_code") or "INR").upper()
    stype = supply_type(supplier.get("country"), supplier.get("gstin"), plant.get("gstin"))
    checks = check_debit_note(facts)
    rows, total = [], Decimal("0.00")
    for i, ln in enumerate(rejected, 1):
        q, p = qty(ln.get("qty_rejected")), money(ln.get("unit_price"))
        amount = money(q * p)
        total += amount
        rows.append([str(i), f"{ln.get('code') or ln.get('material_id') or '-'}\n{ln.get('name') or ''}".strip(),
                     ln.get("hsn_code") or "-", ln.get("po_line_id") or "-", fmt_qty(q), fmt_amount(p, currency),
                     fmt_amount(amount, currency)])
    tax_row = ("Customs duty and IGST", "Not applicable") if stype == "import" else \
        ("GST", "Reversed as invoiced")
    notes = [
        f"Goods rejected at inbound inspection on goods receipt {grn['grn_id']} dated {(grn.get('arrival_date') or '-')[:10]}, "
        f"against purchase order {grn.get('po_id')}.",
        "Value is the rejected quantity at the purchase order unit price.",
        "Please issue a credit note for this amount, or it will be adjusted against your next payment.",
        "Rejected goods are held for return at the supplier's cost.",
    ]
    spec = DocSpec(
        title="DEBIT NOTE",
        number=f"DN-{grn['grn_id']}",
        company_name=company.get("name") or "Our Company",
        company_lines=_company_lines(facts),
        meta=[("Date", (grn.get("arrival_date") or "-")[:10]), ("GRN reference", grn["grn_id"]),
              ("PO reference", grn.get("po_id") or "-"), ("Currency", currency), ("Supply type", SUPPLY_LABEL[stype])],
        parties=[("Debit to (supplier)", [supplier.get("name") or "-", f"Supplier ID: {supplier.get('supplier_id') or '-'}",
                                          f"GSTIN: {supplier.get('gstin') or ('not applicable (import)' if stype == 'import' else 'not available')}",
                                          f"Email: {supplier.get('email') or '-'}"]),
                 ("Issued by", [f"{company.get('name') or 'Our Company'}, {plant.get('name') or grn.get('plant_id')}",
                                f"State: {plant.get('state') or '-'}", f"GSTIN: {plant.get('gstin') or '-'}"])],
        columns=["#", "Material", "HSN", "PO line", "Rejected qty", f"Unit price ({currency})", f"Amount ({currency})"],
        col_widths=[0.05, 0.31, 0.11, 0.12, 0.12, 0.14, 0.15],
        align=["C", "L", "C", "C", "R", "R", "R"],
        rows=rows,
        totals=[("Value of rejected goods", fmt_amount(total, currency)), tax_row,
                (f"Total debit ({currency})", fmt_amount(total, currency))],
        amount_words=amount_in_words(total, currency),
        notes=notes,
        signatory=f"For {company.get('name') or 'Our Company'}",
        footer=f"DN-{grn['grn_id']} · generated by the Document agent from system records · template {DEBIT_TEMPLATE}",
        accent=get_settings().document_accent_color,
    )
    return spec, checks, total


def generate_goods_receipt_documents(grn_id: str, *, actor: str = "agent:documents") -> dict[str, Any]:
    """Generate the GRN and, when anything was rejected, the debit note. Returns both (debit_note may be None)."""
    facts = load_goods_receipt_facts(grn_id)
    spec, checks = build_goods_receipt(facts)
    grn_doc = save_document(
        doc_type="goods_receipt_note", entity_type="grn", entity_id=grn_id, order_id=None,
        title=f"Goods receipt note {grn_id}", file_name=f"{grn_id}.pdf", mime_type="application/pdf",
        content=render_pdf(spec), facts=facts, checks=checks, template_version=GRN_TEMPLATE, actor=actor,
    )
    debit_doc = None
    built = build_debit_note(facts)
    if built:
        d_spec, d_checks, total = built
        debit_doc = save_document(
            doc_type="debit_note", entity_type="grn", entity_id=grn_id, order_id=None,
            title=f"Debit note DN-{grn_id}", file_name=f"DN-{grn_id}.pdf", mime_type="application/pdf",
            content=render_pdf(d_spec), facts=facts, checks=d_checks, template_version=DEBIT_TEMPLATE, actor=actor,
        ) | {"summary": {"total": str(total), "currency": ((facts.get("po") or {}).get("currency_code") or "INR").upper()}}
    return {"goods_receipt_note": grn_doc, "debit_note": debit_doc}
