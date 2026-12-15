"""Order changes, quotes and supplier updates on the hybrid backend (Redis + manufacturing360 snapshot). No DB, no LLM."""

from __future__ import annotations

from datetime import date

import pytest
from hybrid_world import build_world, item, save_order, tear_down_world

from src.agents.order_changes.detector import ChangeIntent
from src.agents.order_changes.service import assign_order, create_change_request, decide_change
from src.agents.quotes.service import approve_quote, build_quote_for_enquiry, get_quote
from src.agents.suppliers.agent import (
    decide_supplier_update,
    draft_po_followups,
    find_supplier_by_sender,
    ingest_supplier_email,
)
from src.data import factory, refstore
from src.orchestrator import consumer
from src.platform.errors import AppError


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield
    tear_down_world()


def _processed(msg: str, qty: int = 100) -> str:
    oid = save_order(msg, [item("SKU-001", qty)])
    assert [o["status"] for o in consumer.drain_once(no_llm=True)] == ["done"]
    return oid


def _events(order: str) -> list[str]:
    return [e["event_type"] for e in factory.get_domain_events().scan(order_id=order, limit=500)]


# ------------------------------------------------------------------------------------------------ order changes
def test_date_change_by_order_reference_is_applied_and_reruns(world):
    oid = _processed("<chg-d@x>")
    req = create_change_request(email_message_id="<c1@x>", sender="buyer@acme.example", subject=f"Change {oid}",
                                body="Please move delivery to 2027-03-20.",
                                intent=ChangeIntent(is_change=True, change_type="date_change", confidence=0.9,
                                                    order_refs=[oid]))
    assert req["status"] == "pending_review" and req["order_id"] == oid and req["impact"]["match_basis"] == "order_reference"
    assert req["impact"]["fg_soft"] >= 1 and req["impact"]["in_production"] is False
    # the same email again does not create a second request
    again = create_change_request(email_message_id="<c1@x>", sender="buyer@acme.example", subject="x", body="y",
                                  intent=ChangeIntent(is_change=True, change_type="date_change", order_refs=[oid]))
    assert again["change_id"] == req["change_id"]
    out = decide_change(change_id=req["change_id"], approve=True, actor="planner")
    assert out["status"] == "applied" and out["result"]["requested_date"] == "2027-03-20"
    assert factory.get_order_store().get(oid)["requested_date"] == "2027-03-20"
    assert [o["status"] for o in consumer.drain_once(no_llm=True)] == ["done"]  # order_amended re-run
    assert "order_change.applied" in _events(oid)
    with pytest.raises(AppError):
        decide_change(change_id=req["change_id"], approve=True, actor="planner")


def test_quantity_change_releases_holds_and_rebooks(world):
    oid = _processed("<chg-q@x>")
    req = create_change_request(email_message_id="<c2@x>", sender="buyer@acme.example", subject="qty",
                                body="Please change quantity to 40.", order_id=oid,
                                intent=ChangeIntent(is_change=True, change_type="quantity_change", confidence=0.9))
    if req["change_type"] != "quantity_change" or not any(c.get("field") == "quantity" for c in req["requested_changes"]):
        factory.get_doc_store("order_change_requests").update(
            req["change_id"], change_type="quantity_change", requested_changes=[{"field": "quantity", "new": 40}])
    out = decide_change(change_id=req["change_id"], approve=True, actor="planner")
    assert out["result"]["released"]["fg_released"] >= 1 and out["result"]["applied"][0]["new"] == 40
    assert factory.get_inventory_store().reservations_for_order(oid) == []
    assert [o["status"] for o in consumer.drain_once(no_llm=True)] == ["done"]
    assert sum(r["quantity"] for r in factory.get_inventory_store().reservations_for_order(oid)) == 40


def test_cancel_releases_everything_and_supersedes_the_proposal(world):
    oid = _processed("<chg-c@x>")
    req = create_change_request(email_message_id="<c3@x>", sender="buyer@acme.example", subject="cancel",
                                body="Please cancel this order.", order_id=oid,
                                intent=ChangeIntent(is_change=True, change_type="cancel", confidence=0.9))
    factory.get_doc_store("order_change_requests").update(req["change_id"], change_type="cancel")
    decide_change(change_id=req["change_id"], approve=True, actor="planner")
    assert factory.get_order_store().get(oid)["status"] == "cancelled"
    assert factory.get_inventory_store().reservations_for_order(oid) == []
    assert all(p["status"] == "superseded" for p in factory.get_date_proposal_store().for_order(oid))


def test_unmatched_change_is_assigned_then_rejected(world):
    oid = _processed("<chg-u@x>")
    req = create_change_request(email_message_id="<c4@x>", sender="someone@else.example", subject="change PO 9999",
                                body="move it", intent=ChangeIntent(is_change=True, change_type="date_change",
                                                                    po_numbers=["NOPE-PO"]))
    assert req["status"] == "unmatched" and req["order_id"] is None
    assert assign_order(change_id=req["change_id"], order_id=oid, actor="planner")["status"] == "pending_review"
    assert decide_change(change_id=req["change_id"], approve=False, actor="planner", note="no")["status"] == "rejected"
    assert factory.get_doc_store("order_change_requests").get(req["change_id"])["status"] == "rejected"


def test_po_number_match_uses_the_customer_po(world):
    oid = _processed("<chg-po@x>")
    from src.data import order_changes_hybrid

    found, conf, basis = order_changes_hybrid.match_order(
        ChangeIntent(is_change=True, po_numbers=["<CHG-PO@X>"]), "buyer@acme.example")
    assert (found, basis) == (oid, "po_number") and conf == 0.95


# ------------------------------------------------------------------------------------------------ quotes
def test_quote_from_enquiry_is_grounded_and_approval_creates_a_draft(world):
    store = factory.get_order_store()
    eid = store.save_enquiry("<enq@x>", {"client_name": "Acme Pvt Ltd", "contact_email": "buyer@acme.example",
                                         "product": "Product 1", "quantity": 50, "status": "new", "currency": "INR"})["enquiry_id"]
    q = build_quote_for_enquiry(eid, actor="sales", today=date(2026, 12, 10))
    line = q["lines"][0]
    assert q["status"] == "draft" and line["product_id"] == "PRD-A01" and line["availability"] == "in_stock"
    assert float(line["evidence"]["fg_free"]) >= 50
    # a second quote supersedes the first draft
    q2 = build_quote_for_enquiry(eid, actor="sales", lines_override=[{"product_id": "PRD-A01", "quantity": 100000}],
                                 today=date(2026, 12, 10))
    assert get_quote(q["quote_id"])["status"] == "superseded" and q2["lines"][0]["availability"] == "needs_purchase"
    out = approve_quote(quote_id=q2["quote_id"], actor="sales", line_prices={"PRD-A01": 12.5})
    assert out["quote"]["status"] == "approved" and out["quote"]["total_amount"] == 1250000.0
    drafts = [d for d in factory.get_doc_store("communication_drafts").all() if d.get("related_id") == q2["quote_id"]]
    assert [(d["kind"], d["to_address"]) for d in drafts] == [("quote", "buyer@acme.example")]
    assert store.get_enquiry(eid)["status"] == "quoted"
    with pytest.raises(AppError):
        approve_quote(quote_id=q2["quote_id"], actor="sales")


# ------------------------------------------------------------------------------------------------ suppliers
def _give_supplier_an_email() -> None:
    rows = refstore.all_rows("suppliers")
    rows[0]["email"] = "sales@supplier-one.example"
    refstore.replace_collection("suppliers", rows, "supplier_id", source="test")


def test_supplier_eta_update_is_recorded_in_redis_and_queues_rechecks(world):
    assert find_supplier_by_sender("sales@supplier-one.example") is None  # manufacturing360 has no supplier emails
    _give_supplier_an_email()
    sup = find_supplier_by_sender("Supplier One <sales@supplier-one.example>")
    assert sup["supplier_id"] == "SUP-001"
    upd = ingest_supplier_email(supplier=sup, email_message_id="<sup1@x>", subject="Delay on PO PUR-001",
                                body="Due to a strike the ETA for PO PUR-001 is now 2027-01-20, delayed.")
    assert upd["update_type"] == "delay" and upd["po_number"] == "PUR-001" and upd["material_id"] == "MAT-X-001"
    assert ingest_supplier_email(supplier=sup, email_message_id="<sup1@x>", subject="x", body="y")["update_id"] == upd["update_id"]
    # PUR-001 is 'Received' in the snapshot: a closed PO cannot change ETA
    with pytest.raises(AppError):
        decide_supplier_update(update_id=upd["update_id"], apply=True, actor="buyer")
    pos = refstore.all_rows("purchase_orders")
    pos[0]["status"] = "Open"
    refstore.replace_collection("purchase_orders", pos, "po_id", source="test")
    out = decide_supplier_update(update_id=upd["update_id"], apply=True, actor="buyer")
    assert out["status"] == "applied" and out["erp_writeback_note"] == "recorded" and out["recheck"] == "trigger"
    assert factory.get_doc_store("supplier_eta_updates").get(out["erp_writeback_ref"])["new_eta"] == "2027-01-20"
    assert any(e["event_type"] == "supplier_delay" and e.get("material_id") == "MAT-X-001"
               for e in factory.get_outbox().recent(20))


def test_po_followups_only_for_suppliers_with_an_email(world):
    lines = refstore.all_rows("purchase_order_lines")
    for ln in lines[:2]:
        ln["promised_date"] = "2026-12-12"
    refstore.replace_collection("purchase_order_lines", lines, "po_line_id", source="test")
    refstore.replace_collection("grn_lines", [g for g in refstore.all_rows("grn_lines")
                                              if g["po_line_id"] not in (lines[0]["po_line_id"], lines[1]["po_line_id"])],
                                "grn_line_id", source="test")
    _give_supplier_an_email()
    assert draft_po_followups(within_days=7, today=date(2026, 12, 10)) == {"drafted": 1, "skipped": 1}
