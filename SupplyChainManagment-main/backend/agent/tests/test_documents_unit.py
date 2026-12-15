"""Document Preparation agent: pure logic and rendering (no database, LLM or network)."""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

import pdfplumber
import pytest

from src.agents.documents.common import (
    amount_in_words,
    fmt_inr,
    gstin_format_ok,
    gstin_state_code,
    money,
    supply_type,
)
from src.agents.documents.pdf import render_pdf
from src.agents.documents.purchase_order import build_purchase_order, check_purchase_order
from src.agents.documents.store import facts_hash

TODAY = date(2026, 12, 7)


def _po_facts(**over) -> dict:
    facts = {
        "po": {"po_id": "PO-000001", "rfq_id": "RFQ-000001", "supplier_id": "SUP-0101", "budget_id": "BUD-1",
               "approval_id": "APR-1", "total_cost": 354570.0, "currency_code": "INR", "status": "open",
               "plant_id": "P01", "created_at": "2026-12-01 10:00:00"},
        "lines": [{"po_line_id": "POL-1", "material_id": "MAT-0007", "code": "MAT-BAT", "name": "Li-ion battery 5000mAh",
                   "unit_of_measure": "PC", "hsn_code": "85076000", "quantity": 600, "unit_price": 590.95,
                   "promised_date": "2026-12-20"}],
        "supplier": {"supplier_id": "SUP-0101", "name": "Chennai Cells Pvt Ltd", "email": "sales@cells.example",
                     "gstin": "33AABCC1234D1Z5", "country": "IN"},
        "plant": {"plant_id": "P01", "name": "Chennai Plant", "state": "TN", "gstin": "33TPBWZ0678Z1ZA"},
        "quote": {"quote_id": "Q-1", "payment_terms": "Net 30", "lead_time": 10, "valid_until": "2026-12-31"},
        "company": {"name": "Acme Devices", "address": "1 Industrial Estate, Chennai"},
    }
    for k, v in over.items():
        facts[k] = v
    return facts


def _codes(checks) -> set[str]:
    return {c.code for c in checks}


# --------------------------------------------------------------------------- money and words


@pytest.mark.parametrize("value,expected", [
    (0, "0.00"), (999, "999.00"), (1000, "1,000.00"), (354570, "3,54,570.00"),
    (12345678.5, "1,23,45,678.50"), (-1234.5, "-1,234.50"),
])
def test_indian_grouping(value, expected):
    assert fmt_inr(value) == expected


def test_money_uses_decimal_not_binary_float():
    assert money(590.95) == Decimal("590.95")
    assert money(600 * money(590.95)) == Decimal("354570.00")


@pytest.mark.parametrize("value,expected", [
    (Decimal("0"), "Rupees Zero Only"),
    (Decimal("354570.50"), "Rupees Three Lakh Fifty Four Thousand Five Hundred Seventy and Paise Fifty Only"),
    (Decimal("12345678"), "Rupees One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight Only"),
    (Decimal("1500000000"), "Rupees One Hundred Fifty Crore Only"),
])
def test_amount_in_words(value, expected):
    assert amount_in_words(value) == expected


# --------------------------------------------------------------------------- GST


def test_gstin_rules():
    assert gstin_format_ok("33TPBWZ0678Z1ZA") and gstin_state_code("33TPBWZ0678Z1ZA") == "33"
    assert not gstin_format_ok("33TPBWZ0678") and not gstin_format_ok(None)
    assert supply_type("CN", None, "33TPBWZ0678Z1ZA") == "import"
    assert supply_type("IN", "33AABCC1234D1Z5", "33TPBWZ0678Z1ZA") == "intra_state"
    assert supply_type("IN", "09AABCC1234D1Z5", "33TPBWZ0678Z1ZA") == "inter_state"
    assert supply_type("IN", None, "33TPBWZ0678Z1ZA") == "unknown"


# --------------------------------------------------------------------------- purchase order checks


def test_clean_po_has_no_blocking_issues():
    checks, subtotal = check_purchase_order(_po_facts(), today=TODAY)
    assert subtotal == Decimal("354570.00")
    assert not [c for c in checks if c.severity == "blocking"], checks


def test_header_total_mismatch_blocks():
    f = _po_facts()
    f["po"] = f["po"] | {"total_cost": 400000.0}
    checks, _ = check_purchase_order(f, today=TODAY)
    assert "PO_TOTAL_MISMATCH" in _codes(checks)


def test_rounding_difference_within_tolerance_is_not_a_mismatch():
    f = _po_facts()
    f["po"] = f["po"] | {"total_cost": 354570.01}
    assert "PO_TOTAL_MISMATCH" not in _codes(check_purchase_order(f, today=TODAY)[0])


def test_line_and_master_data_problems():
    f = _po_facts(lines=[
        {"material_id": "MAT-X", "code": None, "name": None, "quantity": 0, "unit_price": None, "promised_date": "2026-11-01"},
    ])
    codes = _codes(check_purchase_order(f, today=TODAY)[0])
    assert {"LINE_QTY_INVALID", "LINE_PRICE_MISSING", "MATERIAL_UNKNOWN", "PROMISED_DATE_PAST"} <= codes


def test_supplier_gstin_rules_respect_imports():
    domestic = _po_facts(supplier={"supplier_id": "S", "name": "N", "email": "e@x", "gstin": None, "country": "IN"})
    imported = _po_facts(supplier={"supplier_id": "S", "name": "N", "email": "e@x", "gstin": None, "country": "CN"})
    assert "SUPPLIER_GSTIN_MISSING" in _codes(check_purchase_order(domestic, today=TODAY)[0])
    assert "SUPPLIER_GSTIN_MISSING" not in _codes(check_purchase_order(imported, today=TODAY)[0])


def test_closed_po_is_flagged_as_reprint_only():
    f = _po_facts()
    f["po"] = f["po"] | {"status": "closed"}
    checks, _ = check_purchase_order(f, today=TODAY)
    assert [c.severity for c in checks if c.code == "PO_NOT_OPEN"] == ["info"]


# --------------------------------------------------------------------------- rendering


def _pdf_text(pdf: bytes) -> str:
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        # collapse line breaks so assertions survive text wrapping inside table cells
        return " ".join(" ".join(page.extract_text() or "" for page in doc.pages).split())


def test_purchase_order_pdf_content_and_determinism():
    spec, checks, summary = build_purchase_order(_po_facts(), today=TODAY)
    pdf = render_pdf(spec)
    assert pdf.startswith(b"%PDF")
    assert render_pdf(spec) == pdf  # same facts -> byte-identical file (hash-stable)
    text = _pdf_text(pdf)
    for expected in ("PURCHASE ORDER", "PO-000001", "Chennai Cells Pvt Ltd", "3,54,570.00", "Net 30",
                     "Intra-state supply (CGST + SGST)", "Three Lakh Fifty Four Thousand"):
        assert expected in text, expected
    assert summary == {"subtotal": "354570.00", "currency": "INR", "supply_type": "intra_state", "lines": 1}


def test_import_po_states_customs_and_uses_international_format():
    f = _po_facts(supplier={"supplier_id": "S", "name": "Shenzhen Co", "email": "e@x", "gstin": None, "country": "CN"})
    f["po"] = f["po"] | {"currency_code": "USD", "total_cost": 1234567.5}
    f["lines"] = [f["lines"][0] | {"quantity": 1, "unit_price": 1234567.5}]
    f["quote"] = {"quote_id": "Q-9", "payment_terms": "50% advance"}
    text = _pdf_text(render_pdf(build_purchase_order(f, today=TODAY)[0]))
    assert "not applicable (import)" in text and "Paid at port of entry" in text
    assert "1,234,567.50" in text and "12,34,567.50" not in text
    assert "USD One Million Two Hundred Thirty Four Thousand Five Hundred Sixty Seven and Cents Fifty Only" in text
    assert "Payment terms: 50% advance (as agreed in quote Q-9)." in text


def test_many_lines_paginate():
    lines = [{"material_id": f"M{i}", "code": f"M{i}", "name": "Part", "unit_of_measure": "PC", "hsn_code": "8504",
              "quantity": 1, "unit_price": 10, "promised_date": "2026-12-20"} for i in range(80)]
    f = _po_facts(lines=lines)
    f["po"] = f["po"] | {"total_cost": 800}
    with pdfplumber.open(io.BytesIO(render_pdf(build_purchase_order(f, today=TODAY)[0]))) as doc:
        assert len(doc.pages) >= 2


def test_facts_hash_ignores_key_order():
    assert facts_hash({"a": 1, "b": [1, 2]}) == facts_hash({"b": [1, 2], "a": 1})
    assert facts_hash({"a": 1}) != facts_hash({"a": 2})


# --------------------------------------------------------------------------- HTTP contract (store stubbed)

SECRET = "k" * 40


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from src.platform import idempotency

    monkeypatch.setenv("AUTH_MODE", "hs256")
    monkeypatch.setenv("AUTH_JWT_SECRET", SECRET)
    monkeypatch.setenv("AUTH_AUDIENCE", "scm-agent-api")
    idempotency.set_store(idempotency.InMemoryIdempotencyStore())
    from src.api import app

    yield TestClient(app, raise_server_exceptions=False)
    idempotency.set_store(None)


def _auth(roles):
    from src.platform.auth import issue_hs256_token

    return {"Authorization": f"Bearer {issue_hs256_token('user-1', roles, name='Test User')}"}


def test_openapi_lists_document_paths(client):
    paths = client.get("/openapi.json").json()["paths"]
    for p in ("/api/v1/documents", "/api/v1/documents/{document_id}", "/api/v1/documents/{document_id}/file",
              "/api/v1/documents/{document_id}/approve", "/api/v1/documents/purchase-orders/{po_id}"):
        assert p in paths, p


def test_file_endpoint_serves_pdf_inline_or_as_download(client, monkeypatch):
    from src.agents.documents import store

    monkeypatch.setattr(store, "get_document_file", lambda doc_id: (b"%PDF-1.4 test", "application/pdf", "PO-1.pdf"))
    r = client.get("/api/v1/documents/DOC-1/file", headers=_auth(["viewer"]))
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == 'inline; filename="PO-1.pdf"'
    r = client.get("/api/v1/documents/DOC-1/file?download=true", headers=_auth(["viewer"]))
    assert r.headers["content-disposition"].startswith("attachment")


def test_viewer_cannot_approve_and_blocking_issues_refuse_approval(client, monkeypatch):
    from src.agents.documents import store
    from src.platform.errors import AppError, ErrorCode

    assert client.post("/api/v1/documents/DOC-1/approve", json={}, headers=_auth(["viewer"])).status_code == 403

    def blocked(doc_id, *, actor, note=None):
        raise AppError(ErrorCode.INVALID_STATE, "Document has blocking issues; fix the data and regenerate it.")

    monkeypatch.setattr(store, "approve_document", blocked)
    r = client.post("/api/v1/documents/DOC-1/approve", json={}, headers=_auth(["buyer"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"


def test_generate_requires_a_buyer_or_planner(client, monkeypatch):
    from src.agents.documents import purchase_order

    monkeypatch.setattr(purchase_order, "generate_purchase_order_document",
                        lambda po_id, actor: {"document_id": "DOC-1", "entity_id": po_id, "reused": False})
    assert client.post("/api/v1/documents/purchase-orders/PO-1", headers=_auth(["sales"])).status_code == 403
    r = client.post("/api/v1/documents/purchase-orders/PO-1", headers=_auth(["buyer"]))
    assert r.status_code == 200 and r.json()["data"]["entity_id"] == "PO-1"


# --------------------------------------------------------------------------- goods receipt + debit note


def _grn_facts(lines=None, **over) -> dict:
    facts = {
        "grn": {"grn_id": "GRN-000028", "po_id": "PO-000123", "asn_id": "ASN-000009", "arrival_date": "2026-12-02",
                "status": "partially_accepted", "plant_id": "P01"},
        "po": {"po_id": "PO-000123", "supplier_id": "SUP-0101", "currency_code": "INR", "status": "open", "plant_id": "P01"},
        "lines": lines if lines is not None else [
            {"grn_line_id": "GL-1", "po_line_id": "POL-289", "lot_id": "LOT-7", "qty_received": 8200, "qty_accepted": 8000,
             "qty_rejected": 200, "line_po_id": "PO-000123", "qty_ordered": 10000, "unit_price": 590.95,
             "material_id": "MAT-0007", "code": "MAT-BAT", "name": "Li-ion battery", "unit_of_measure": "PC",
             "hsn_code": "85076000", "received_to_date": 8200},
        ],
        "asn": {"asn_id": "ASN-000009", "ship_date": "2026-11-30", "eta": "2026-12-02", "eway_bill_no": 835823894347.0},
        "supplier": {"supplier_id": "SUP-0101", "name": "Chennai Cells Pvt Ltd", "email": "sales@cells.example",
                     "gstin": "33AABCC1234D1Z5", "country": "IN"},
        "plant": {"plant_id": "P01", "name": "Chennai Plant", "state": "TN", "gstin": "33TPBWZ0678Z1ZA"},
        "company": {"name": "Acme Devices", "address": ""},
    }
    facts.update(over)
    return facts


def test_grn_checks_reconcile_quantities_and_po():
    from src.agents.documents.goods_receipt import check_goods_receipt

    assert not [c for c in check_goods_receipt(_grn_facts()) if c.severity == "blocking"]
    bad = _grn_facts(lines=[_grn_facts()["lines"][0] | {"qty_accepted": 8100, "line_po_id": "PO-999", "received_to_date": 12000}])
    codes = _codes(check_goods_receipt(bad))
    assert {"QTY_NOT_RECONCILED", "LINE_PO_MISMATCH", "OVER_RECEIPT", "GOODS_REJECTED"} <= codes


def test_grn_pdf_shows_receipt_and_eway_bill_as_integer():
    from src.agents.documents.goods_receipt import build_goods_receipt

    text = _pdf_text(render_pdf(build_goods_receipt(_grn_facts())[0]))
    for expected in ("GOODS RECEIPT NOTE", "GRN-000028", "835823894347", "8,200", "8,000", "DN-GRN-000028"):
        assert expected in text, expected
    assert "835823894347.0" not in text


def test_debit_note_value_is_rejected_qty_at_po_price():
    from src.agents.documents.goods_receipt import build_debit_note

    spec, checks, total = build_debit_note(_grn_facts())
    assert total == Decimal("118190.00")  # 200 x 590.95
    assert not [c for c in checks if c.severity == "blocking"]
    text = _pdf_text(render_pdf(spec))
    for expected in ("DEBIT NOTE", "DN-GRN-000028", "1,18,190.00", "Rupees One Lakh Eighteen Thousand One Hundred Ninety Only",
                     "Reversed as invoiced"):
        assert expected in text, expected


def test_no_debit_note_without_rejections_and_missing_price_blocks():
    from src.agents.documents.goods_receipt import build_debit_note

    clean = _grn_facts(lines=[_grn_facts()["lines"][0] | {"qty_accepted": 8200, "qty_rejected": 0}])
    assert build_debit_note(clean) is None
    unpriced = _grn_facts(lines=[_grn_facts()["lines"][0] | {"unit_price": None}])
    assert "LINE_PRICE_MISSING" in _codes(build_debit_note(unpriced)[1])


def test_import_debit_note_in_supplier_currency():
    from src.agents.documents.goods_receipt import build_debit_note

    f = _grn_facts(supplier={"supplier_id": "S", "name": "Seoul PowerCell", "email": "e@x", "gstin": None, "country": "KR"})
    f["po"] = f["po"] | {"currency_code": "USD"}
    f["lines"] = [f["lines"][0] | {"unit_price": 18.83}]
    spec, checks, total = build_debit_note(f)
    assert total == Decimal("3766.00") and "SUPPLIER_GSTIN_INVALID" not in _codes(checks)
    assert "USD Three Thousand Seven Hundred Sixty Six Only" in _pdf_text(render_pdf(spec))


# --------------------------------------------------------------------------- shared event emitter


@pytest.mark.parametrize("row", [(42,), {"event_id": 42}])
def test_emit_event_reads_tuple_and_dict_rows(row):
    """Regression: dict_row cursors (used by drafts, quotes, documents...) crashed with KeyError: 0."""
    from src.platform.events import emit_event

    class Cur:
        def execute(self, sql, params):
            self.sql = sql

        def fetchone(self):
            return row

    assert emit_event(Cur(), event_type="document.created", entity_type="document", entity_id="DOC-1") == 42


@pytest.mark.parametrize("row", [(7,), {"feedback_id": 7}])
def test_record_feedback_reads_tuple_and_dict_rows(row, monkeypatch):
    """Regression: rejecting or sending a draft passes a dict_row cursor and crashed with KeyError: 0."""
    from src.services import feedback

    monkeypatch.setattr(feedback, "emit_event", lambda *a, **k: 1)

    class Cur:
        def execute(self, sql, params):
            pass

        def fetchone(self):
            return row

    rec = feedback.FeedbackRecord(agent="comms", feedback_type="draft_edit", entity_type="draft", entity_id="DR-1",
                                  agent_value="draft", human_value="rejected", agreed=False, actor="t")
    assert feedback.record_feedback(rec, cur=Cur()) == 7
