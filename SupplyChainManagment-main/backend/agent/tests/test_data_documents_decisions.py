"""Offline tests: documents built from manufacturing360 purchase orders and receipts, and planner date overrides, on Redis."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from hybrid_world import build_world, item, save_order, tear_down_world

from src.agents.communications import agent as comms
from src.agents.documents.goods_receipt import generate_goods_receipt_documents, load_goods_receipt_facts
from src.agents.documents.purchase_order import generate_purchase_order_document, load_purchase_order_facts
from src.agents.documents.store import (
    approve_document,
    get_document,
    get_document_file,
    list_documents,
    mark_issued,
    reject_document,
)
from src.data import factory, refstore
from src.orchestrator import consumer
from src.orchestrator.date_proposal import get_latest_order_date_proposal
from src.platform.errors import AppError
from src.services.date_decisions import override_order_date


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield
    tear_down_world()


# ------------------------------------------------------------------ documents
def test_purchase_order_facts_come_from_the_manufacturing360_snapshot(world):
    po_id = refstore.all_rows("purchase_orders")[0]["po_id"]
    facts = load_purchase_order_facts(po_id)
    assert facts["po"]["po_id"] == po_id and facts["lines"][0]["quantity"] and facts["lines"][0]["name"]
    assert facts["supplier"]["supplier_id"] == facts["po"]["supplier_id"]
    assert facts["plant"]["plant_id"] == facts["po"]["plant_id"]  # derived from where the material is stocked
    assert facts["quote"] is None and facts["company"]["name"]
    with pytest.raises(AppError, match="not found"):
        load_purchase_order_facts("PO-NOPE")


def test_goods_receipt_facts_and_documents(world):
    grn = refstore.all_rows("goods_receipt_notes")[0]
    facts = load_goods_receipt_facts(grn["grn_id"])
    ln = facts["lines"][0]
    assert facts["grn"]["po_id"] == grn["po_id"] and ln["qty_received"] and ln["received_to_date"] == ln["qty_received"]
    assert ln["material_id"] and ln["name"] and facts["asn"] is None and facts["supplier"]["name"]
    out = generate_goods_receipt_documents(grn["grn_id"])
    assert out is not None


def test_document_lifecycle_versions_reuse_and_approval(world):
    po_id = refstore.all_rows("purchase_orders")[0]["po_id"]
    d1 = generate_purchase_order_document(po_id)
    assert d1["version"] == 1 and d1["status"] == "draft" and d1["reused"] is False and d1["mime_type"] == "application/pdf"
    content, mime, name = get_document_file(d1["document_id"])
    assert content[:4] == b"%PDF" and mime == "application/pdf" and name == f"{po_id}.pdf"
    again = generate_purchase_order_document(po_id)
    assert again["document_id"] == d1["document_id"] and again["reused"] is True  # same facts: no new version
    assert [d["document_id"] for d in list_documents(entity_id=po_id)] == [d1["document_id"]]
    assert get_document(d1["document_id"], with_facts=True)["facts"]["po"]["po_id"] == po_id
    if d1["blocking_issues"] == 0:
        assert approve_document(d1["document_id"], actor="buyer.a")["status"] == "approved"
        assert mark_issued(d1["document_id"], actor="buyer.a")["status"] == "issued"
        with pytest.raises(AppError, match="cannot become"):
            reject_document(d1["document_id"], actor="buyer.a", reason="late")
    else:
        with pytest.raises(AppError, match="blocking issues"):
            approve_document(d1["document_id"], actor="buyer.a")
    types = [e["event_type"] for e in factory.get_domain_events().scan()]
    assert "document.created" in types


def test_changed_facts_create_a_new_version_and_supersede_the_draft(world):
    po_id = refstore.all_rows("purchase_orders")[0]["po_id"]
    d1 = generate_purchase_order_document(po_id)
    rows = refstore.all_rows("purchase_order_lines")
    for r in rows:
        if r["po_id"] == po_id:
            r["quantity"] = int(r["quantity"]) + 1
    refstore.replace_collection("purchase_order_lines", rows, "po_line_id", source="t")
    d2 = generate_purchase_order_document(po_id)
    assert d2["version"] == 2 and d2["reused"] is False
    assert get_document(d1["document_id"])["status"] == "superseded"
    assert [d["version"] for d in list_documents(entity_id=po_id)] == [2, 1]


def test_rejecting_a_document_needs_a_state_that_allows_it(world):
    po_id = refstore.all_rows("purchase_orders")[0]["po_id"]
    d = generate_purchase_order_document(po_id)
    assert reject_document(d["document_id"], actor="buyer.b", reason="wrong supplier")["status"] == "rejected"
    with pytest.raises(AppError, match="not found"):
        get_document("DOC-NOPE")


# ------------------------------------------------------------------ planner override
def _ready_order(msg="<ov@x>") -> str:
    oid = save_order(msg, [item("SKU-001", 100)])
    consumer.drain_once(no_llm=True)
    return oid


def _next_working_day(days: int = 30) -> date:
    d = date.today() + timedelta(days=days)
    while d.weekday() >= 6:
        d += timedelta(days=1)
    return d


def test_override_confirms_with_the_planners_date_and_keeps_the_agents_date(world, monkeypatch):
    sent: list = []
    monkeypatch.setenv("MAIL_FROM_ADDRESS", "sales@ours.example")
    monkeypatch.setattr(comms, "_smtp_send", lambda m: sent.append(m))
    oid = _ready_order()
    agent_date = get_latest_order_date_proposal(oid)["complete_delivery_date"]
    day = _next_working_day()
    res = override_order_date(order_id=oid, delivery_date=day, reason="customer agreed to this date", actor="planner.a")
    assert res["status"] == "confirmed" and res["agent_complete_delivery_date"] == agent_date
    assert res["override_delivery_date"] == day.isoformat()
    p = get_latest_order_date_proposal(oid)
    assert p["status"] == "confirmed" and p["override_delivery_date"] == day.isoformat() and p["decision_note"].startswith("OVERRIDE")
    assert factory.get_run_store().latest_for_order(oid)["state"] == "confirmed"
    ev = [e["event_type"] for e in factory.get_domain_events().scan(order_id=oid)]
    assert "date.overridden" in ev and "order.confirmed" in ev
    fb = factory.get_doc_store("agent_feedback").all()
    assert fb[-1]["feedback_type"] == "date_override" and fb[-1]["agreed"] is False and fb[-1]["reason"] == "customer agreed to this date"
    comms.run_comms_cycle()  # the promise uses the planner's date
    (promise,) = [d for d in factory.get_doc_store("communication_drafts").by_index("order_id", oid) if d["kind"] == "delivery_promise"]
    assert promise["facts"]["complete_delivery_date"] == day.isoformat()


@pytest.mark.parametrize("kwargs, message", [
    ({"reason": "no"}, "reason"),
    ({"delivery_date": date.today() - timedelta(days=1)}, "in the past"),
    ({"delivery_date": date.today() + timedelta(days=(6 - date.today().weekday()) % 7 or 7)}, "working day"),
])
def test_override_validates_its_input(world, kwargs, message):
    oid = _ready_order("<ovv@x>")
    args = {"order_id": oid, "delivery_date": _next_working_day(), "reason": "customer asked for it", "actor": "p"} | kwargs
    with pytest.raises(AppError, match=message):
        override_order_date(**args)


def test_override_needs_a_reviewable_proposal(world):
    with pytest.raises(AppError, match="No reviewable"):
        override_order_date(order_id="SO-NOPE", delivery_date=_next_working_day(), reason="whatever reason", actor="p")
