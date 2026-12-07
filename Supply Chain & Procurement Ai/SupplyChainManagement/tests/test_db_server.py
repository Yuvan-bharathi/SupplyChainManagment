"""Integration tests for the db-mcp server tools against live NeonDB."""

import uuid
import pytest
from src.mcp_servers.db_server import (
    is_email_already_processed,
    find_existing_order,
    save_order,
    record_non_order_email,
)


def test_db_idempotency_and_non_order_recording():
    msg_id = f"<test-{uuid.uuid4()}@customer.com>"
    
    # 1. Initially should not be processed
    assert is_email_already_processed(msg_id) is False

    # 2. Record as non-order (e.g. newsletter)
    res = record_non_order_email(
        message_id=msg_id,
        sender="marketing@vendor.com",
        subject="Monthly Newsletter",
        classification="not_order",
        reason="General newsletter, no commercial intent"
    )
    assert res["status"] == "recorded"
    assert res["classification"] == "not_order"

    # 3. Now should report as processed
    assert is_email_already_processed(msg_id) is True


def test_db_save_order_and_find_duplicate():
    msg_id = f"<order-{uuid.uuid4()}@acme.com>"
    po_num = f"PO-{uuid.uuid4().hex[:8].upper()}"
    client = "Acme Precision Tools Ltd"

    # Verify no duplicate before creation
    assert find_existing_order(client, po_num) is None

    order_data = {
        "email_message_id": msg_id,
        "sender": "procurement@acme.com",
        "subject": f"Purchase Order {po_num}",
        "received_at": "2026-11-28T10:00:00Z",
        "client_name": client,
        "po_number": po_num,
        "customer_tax_id": "GSTIN29ABCDE1234F1Z5",
        "currency": "INR",
        "total_amount": 105000.0,
        "payment_terms": "Net 30",
        "ship_to_address": "Plot 42, Electronic City, Bengaluru",
        "status": "extracted",
        "confidence": 0.95,
        "raw_extraction": {"notes": ["Parsed cleanly"]},
        "items": [
            {
                "sku": "SKU-CNC-001",
                "product": "Industrial Carbide End Mills 10mm",
                "quantity": 100,
                "unit_price": 500.0,
                "line_total": 50000.0,
                "expected_delivery_date": "2026-12-15"
            },
            {
                "sku": "SKU-CNC-002",
                "product": "Collet Chuck Set ER32",
                "quantity": 10,
                "unit_price": 5500.0,
                "line_total": 55000.0,
                "expected_delivery_date": "2026-12-20"
            }
        ]
    }

    # Save order in one transaction
    save_res = save_order(order_data)
    assert "order_id" in save_res
    assert save_res["order_id"] > 0
    assert save_res["status"] == "extracted"
    assert save_res["confidence"] >= 0.90
    assert save_res["items_count"] == 2

    # Verify idempotency table updated
    assert is_email_already_processed(msg_id) is True

    # Verify duplicate order detection works
    dup = find_existing_order(client, po_num)
    assert dup is not None
    assert dup["id"] == save_res["order_id"]
    assert dup["po_number"] == po_num


def test_db_save_order_needs_review_on_missing_fields():
    msg_id = f"<order-missing-{uuid.uuid4()}@client.com>"
    
    # Missing delivery date and unit price
    order_data = {
        "email_message_id": msg_id,
        "sender": "buyer@client.com",
        "subject": "Quick Order Request",
        "received_at": "2026-11-28T10:00:00Z",
        "client_name": "Incomplete Works",
        "po_number": None,
        "currency": "INR",
        "status": "extracted",
        "confidence": 0.90,  # Model claims 0.9, server guardrail should lower it
        "raw_extraction": {"notes": []},
        "items": [
            {
                "product": "Hydraulic Seals",
                "quantity": 50,
                "unit_price": None,
                "line_total": None,
                "expected_delivery_date": None
            }
        ]
    }

    save_res = save_order(order_data)
    assert save_res["order_id"] > 0
    # Guardrail must force status to needs_review because confidence drops below 0.75
    assert save_res["status"] == "needs_review"
    assert save_res["confidence"] < 0.75
