"""Offline tests: Redis order store (orders, items, processed emails, enquiries), trigger-equivalent outbox events,
and the hybrid branches of the intake MCP tools (no database)."""

from __future__ import annotations

import fakeredis
import pytest

from src.data import factory, redis_client, refstore
from src.data.redis_orders import RedisOrderStore, order_code, sender_email
from src.mcp_servers import db_server
from src.services import customer_intake


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("DATA_BACKEND", "hybrid")
    redis_client.set_redis(fakeredis.FakeRedis(decode_responses=True))
    factory.reset_data_singletons()
    yield RedisOrderStore()
    factory.reset_data_singletons()
    redis_client.set_redis(None)


def _header(msg="<m1@x>", status="extracted", **kw):
    return {"email_message_id": msg, "client_name": "Acme Pvt Ltd", "po_number": "PO-77", "customer_po_no": "PO-77",
            "currency": "INR", "currency_code": "INR", "total_amount": 1000.0, "status": status, "confidence": 0.9,
            "requested_date": "2026-12-30", "raw_extraction": {"notes": []}, "customer_id": None, **kw}


ITEMS = [{"sku": "SKU-001", "product": "Widget", "quantity": 100, "unit_price": 10.0, "line_total": 1000.0,
          "expected_delivery_date": "2026-12-30"},
         {"sku": None, "product": "Gadget", "quantity": 5, "unit_price": None, "line_total": None,
          "expected_delivery_date": None}]


def _events(order="SO-E00001"):
    return factory.get_outbox().for_order(order)


# ------------------------------------------------------------------ order store
def test_new_email_order_gets_code_items_and_order_created_event(store):
    res = store.save_order(_header(), ITEMS)
    assert res == {"id": 1, "order_id": "SO-E00001", "created": True}
    order = store.get("SO-E00001")
    assert store.get(1)["order_id"] == "SO-E00001" and order_code(order) == "SO-E00001"
    assert [i["item_id"] for i in order["items"]] == ["ITM-E0001-01", "ITM-E0001-02"]
    assert order["items"][0]["product_id"] == "SKU-001" and order["items"][1]["product_id"] == "PRD-EMAIL"
    assert store.items("SO-E00001")[0]["order_fk_id"] == 1
    ev = _events()
    assert len(ev) == 1 and ev[0]["event_type"] == "order_created" and ev[0]["dedupe_key"] == "order_created:SO-E00001"
    assert ev[0]["source"] == "intake" and ev[0]["status"] == "pending"


def test_needs_review_order_does_not_enqueue(store):
    store.save_order(_header(status="needs_review"), ITEMS)
    assert _events() == []


def test_second_order_gets_next_id_and_saving_same_email_updates_header(store):
    store.save_order(_header("<a@x>"), ITEMS)
    second = store.save_order(_header("<b@x>"), ITEMS)
    assert second["id"] == 2 and second["order_id"] == "SO-E00002"
    again = store.save_order(_header("<a@x>", confidence=0.4, requested_date=None), ITEMS)
    assert again == {"id": 1, "order_id": "SO-E00001", "created": False}
    o = store.get(1)
    assert o["confidence"] == 0.4 and o["requested_date"] == "2026-12-30"  # COALESCE keeps the old date
    assert len(o["items"]) == 2  # items are not duplicated
    assert len(_events()) == 1  # still a single order_created (dedupe)


def test_needs_review_to_extracted_emits_order_approved(store):
    store.save_order(_header(status="needs_review"), ITEMS)
    store.update("SO-E00001", {"status": "approved"})
    ev = _events()
    assert [e["event_type"] for e in ev] == ["order_approved"] and ev[0]["dedupe_key"].startswith("order_approved:SO-E00001:")


def test_active_order_date_or_amount_change_emits_order_amended(store):
    store.save_order(_header(), ITEMS)
    store.update("SO-E00001", {"customer_id": "CUS-1"})  # unrelated field: nothing
    store.update("SO-E00001", {"requested_date": "2027-01-15"})
    store.update("SO-E00001", {"total_amount": 2000.0})
    types = [e["event_type"] for e in _events()]
    assert types == ["order_created", "order_amended", "order_amended"]


def test_non_email_orders_never_emit(store):
    store.save_order(_header(), ITEMS)
    rec = store.get(1)
    rec["email_message_id"] = None
    store._save(rec)
    store.update(1, {"requested_date": "2027-02-01"})
    assert [e["event_type"] for e in _events()] == ["order_created"]


def test_item_change_emits_order_amended_only_when_a_watched_field_changes(store):
    store.save_order(_header(), ITEMS)
    assert store.update_item(1, "ITM-E0001-01", {"unit_price": 11.0}) and len(_events()) == 1
    assert store.update_item(1, "ITM-E0001-01", {"quantity": 150}) and len(_events()) == 2
    assert not store.update_item(1, "NOPE", {"quantity": 1})
    assert _events()[-1]["event_type"] == "order_amended" and store.items(1)[0]["quantity"] == 150


def test_late_item_amends_only_after_the_initial_check_finished(store):
    store.save_order(_header(), ITEMS)
    store.add_item(1, {"product": "Extra", "quantity": 1})
    assert len(_events()) == 1  # initial check not done yet: no amendment
    ev = factory.get_outbox().claim_next(60)
    factory.get_outbox().mark_done(ev["event_id"])
    store.add_item(1, {"product": "Extra 2", "quantity": 2})
    assert [e["event_type"] for e in _events()] == ["order_created", "order_amended"]
    assert [i["item_id"] for i in store.items(1)][-1] == "ITM-E0001-04"


def test_find_existing_order_matches_client_and_po_case_insensitively(store):
    store.save_order(_header(), ITEMS)
    hit = store.find_existing_order("  acme pvt ltd", "po-77")
    assert hit["id"] == 1 and hit["po_number"] == "PO-77" and hit["status"] == "extracted"
    assert store.find_existing_order("Other", "PO-77") is None and store.find_existing_order("Acme Pvt Ltd", "PO-1") is None


def test_processed_emails_are_idempotent_and_reclassifiable(store):
    assert not store.email_processed("<z@x>") and not store.email_processed("")
    store.record_email("<z@x>", "a@b.example", "hello", None, "not_order")
    store.record_email("<z@x>", "ignored", "ignored", None, "needs_review")
    assert store.email_processed(" <z@x> ")
    assert redis_client.get_redis().exists(redis_client.key("emails", "<z@x>")) == 1


def test_enquiry_lifecycle(store):
    out = store.save_enquiry("<e1@x>", {"client_name": "Acme", "contact_email": "Buyer@Acme.example", "product": "Widget Pro 5000",
                                        "status": "new", "confidence": 0.8, "missing_information": ["po_number"]})
    assert out == {"enquiry_id": 1, "status": "new", "confidence": 0.8}
    again = store.save_enquiry("<e1@x>", {"contact_email": "buyer@acme.example", "product": "Widget Pro 6000", "confidence": 0.9})
    assert again["enquiry_id"] == 1 and store.get_enquiry(1)["product"] == "Widget Pro 6000"
    # the searched keyword (first 20 chars, case-insensitive) must appear inside the stored product text, like ILIKE '%kw%'
    assert store.find_open_enquiry("BUYER@acme.example", "widget pro 6000")["id"] == 1
    assert store.find_open_enquiry("buyer@acme.example", "Totally different") is None
    assert store.find_open_enquiry("buyer@acme.example")["id"] == 1  # no keyword: any open enquiry of the contact
    assert store.find_open_enquiry("nobody@x.example") is None
    store.link_enquiry(1, 42)
    e = store.get_enquiry(1)
    assert e["status"] == "converted_to_order" and e["converted_order_id"] == 42
    assert store.find_open_enquiry("buyer@acme.example") is None  # converted ones are no longer open


def test_sender_email_extraction():
    assert sender_email("Jane Doe <Jane.Doe@Acme.example>") == "jane.doe@acme.example" and sender_email("plain") == "plain"


# ------------------------------------------------------------------ hybrid intake tools (db_server)
def _payload(msg="<t1@x>", sender="Buyer <buyer@acme.example>"):
    return {"email_message_id": msg, "sender": sender, "subject": "PO", "client_name": "Acme Pvt Ltd", "po_number": "PO-9",
            "currency": "INR", "total_amount": 500.0, "status": "extracted", "confidence": 0.95,
            "raw_extraction": {"notes": []},
            "items": [{"sku": "SKU-001", "product": "Widget Pro 5000", "quantity": 10, "unit_price": 50.0,
                       "line_total": 500.0, "expected_delivery_date": "2026-12-30"}]}


def test_db_server_tools_run_on_redis_in_hybrid(store):
    store.save_enquiry("<enq@x>", {"contact_email": "buyer@acme.example", "product": "Widget Pro 5000 Deluxe", "status": "new"})
    assert db_server.is_email_already_processed("<t1@x>") is False
    res = db_server.save_order(_payload())
    assert res["order_id"] == 1 and res["items_count"] == 1 and res["status"] in ("extracted", "needs_review")
    assert db_server.is_email_already_processed("<t1@x>") is True
    assert db_server.find_existing_order("Acme Pvt Ltd", "PO-9")["id"] == 1
    assert store.get_enquiry(1)["status"] == "converted_to_order"  # open enquiry from the same contact is linked
    if res["status"] == "extracted":
        assert _events()[0]["event_type"] == "order_created"


def test_db_server_enquiry_and_non_order_tools(store):
    out = db_server.save_enquiry({"contact_email": "x@y.example", "message_summary": "need a quote", "product": "Gizmo"},
                                 "<q1@x>", "x@y.example", "quote?", None)
    assert out["enquiry_id"] == 1 and db_server.is_email_already_processed("<q1@x>")
    found = db_server.find_open_enquiry("X@Y.example", "gizmo")
    assert found["id"] == 1 and set(found) >= {"id", "contact_email", "product", "status", "created_at"}
    rec = db_server.record_non_order_email("<n1@x>", "s@x", "spam", None, "Newsletter", "bulk mail")
    assert rec["classification"] == "not_order" and db_server.is_email_already_processed("<n1@x>")


def test_customer_enrichment_uses_seeded_redis_customers_in_hybrid(store):
    refstore.replace_collection("customers", [{"customer_id": "CUS-0001", "name": "Acme Pvt Ltd"},
                                              {"customer_id": "CUS-0002", "name": "Zenith Traders Pvt Ltd"}],
                                "customer_id", source="t")
    refstore.replace_collection("customer_account_controls",
                                [{"customer_id": "CUS-0001", "credit_hold": True, "blocked": False, "reason": "overdue"}],
                                "customer_id", source="t")

    class _Order:
        client_name, po_number, total_amount, items = "Acme Pvt Ltd", "PO-1", 10.0, []
        ship_to_address = payment_terms = customer_tax_id = None
        currency = "INR"

    out = customer_intake.enrich_order(_Order(), [])
    assert out["customer_match"]["customer_id"] == "CUS-0001" and "enrichment_error" not in out
    assert out["account_flags"] == ["credit_hold"] and out["account_reason"] == "overdue"
    assert any("credit_hold" in r for r in customer_intake.review_reasons(out))
