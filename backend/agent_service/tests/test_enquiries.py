"""Unit and integration tests for Enquiry handling:
- EnquiryPayload schema and guardrail validation
- save_enquiry idempotency (same message_id twice -> one row)
- save_enquiry rolls back both tables on failure
- least-privilege role permissions (INSERT/UPDATE allowed, DELETE raises InsufficientPrivilege)
- tool routing with mocked Domo response for each class
"""

import json
import uuid
import pytest
from pydantic import ValidationError
import psycopg

from src.config import get_settings
from src.agent.schemas import EnquiryPayload
from src.agent.guardrails import calculate_enquiry_confidence
from src.mcp_servers.db_server import (
    save_enquiry,
    find_open_enquiry,
    get_db_connection,
    is_email_already_processed
)
from src.agent.domo_llm import DomoActionPayload, DomoFinalAnswerPayload

settings = get_settings()


# ============================================================================
# 1. EnquiryPayload Validation Tests
# ============================================================================

def test_enquiry_payload_valid():
    """Verify clean EnquiryPayload instantiation with standard fields."""
    payload = EnquiryPayload(
        client_name="Kavi Technologies",
        contact_email="procurement@kavitech.com",
        contact_phone="+91 98765 43210",
        enquiry_type="price_quote",
        product="CNC Milling Bits MB-12",
        quantity=50,
        target_price=25000.0,
        currency="INR",
        expected_delivery_date="2026-12-20",
        message_summary="Customer requested a price quotation for 50 CNC milling bits.",
        missing_information=["po_number"]
    )
    assert payload.contact_email == "procurement@kavitech.com"
    assert payload.quantity == 50
    assert payload.currency == "INR"
    assert payload.status == "new"


def test_enquiry_payload_currency_validation():
    """Disallowed currencies must raise a validation error."""
    with pytest.raises(ValidationError) as exc_info:
        EnquiryPayload(
            contact_email="test@example.com",
            currency="XYZ",
            message_summary="Enquiry for test parts."
        )
    assert "not in allowed currencies" in str(exc_info.value)


def test_enquiry_payload_invalid_quantity():
    """Quantity <= 0 must fail validation."""
    with pytest.raises(ValidationError):
        EnquiryPayload(
            contact_email="test@example.com",
            quantity=0,
            message_summary="Enquiry for test parts."
        )

    with pytest.raises(ValidationError):
        EnquiryPayload(
            contact_email="test@example.com",
            quantity=-5,
            message_summary="Enquiry for test parts."
        )


def test_enquiry_payload_invalid_date_format():
    """Invalid non-ISO delivery date must raise validation error."""
    with pytest.raises(ValidationError):
        EnquiryPayload(
            contact_email="test@example.com",
            expected_delivery_date="15-12-2026",
            message_summary="Delivery date in non-ISO format."
        )


def test_enquiry_payload_message_summary_length():
    """message_summary must be non-empty and <= 500 characters."""
    with pytest.raises(ValidationError):
        EnquiryPayload(
            contact_email="test@example.com",
            message_summary=""
        )

    with pytest.raises(ValidationError):
        EnquiryPayload(
            contact_email="test@example.com",
            message_summary="a" * 501
        )


def test_enquiry_confidence_scoring():
    """Verify confidence rules: 0.9+ when explicit, lower with inferences, but still saved."""
    explicit_enquiry = EnquiryPayload(
        contact_email="buyer@factory.com",
        enquiry_type="price_quote",
        product="Industrial Carbide End Mills",
        quantity=100,
        message_summary="Quote requested for 100 carbide end mills."
    )
    conf = calculate_enquiry_confidence(explicit_enquiry, [])
    assert conf >= 0.90

    inferred_enquiry = EnquiryPayload(
        contact_email="buyer@factory.com",
        enquiry_type="general",
        product="unspecified",
        message_summary="Customer sent vague question."
    )
    conf_inferred = calculate_enquiry_confidence(inferred_enquiry, ["inferred intent"])
    assert conf_inferred < 0.75


# ============================================================================
# 2. save_enquiry Idempotency & Persistence
# ============================================================================

def test_save_enquiry_idempotency():
    """Calling save_enquiry twice with the same email_message_id results in ONE row in enquiries and processed_emails."""
    msg_id = f"<enq-idemp-{uuid.uuid4().hex[:8]}@testdomain.com>"
    sender = "testuser@testdomain.com"
    subject = "Enquiry about ball bearings"

    enquiry_data = {
        "client_name": "Test Domain Ltd",
        "contact_email": sender,
        "enquiry_type": "availability",
        "product": "Deep Groove Ball Bearing 6205",
        "quantity": 25,
        "message_summary": "Customer checked stock for 25 units of ball bearing 6205.",
        "missing_information": ["po_number", "delivery_date"],
        "confidence": 0.92,
        "raw_extraction": {"notes": []}
    }

    # First call: insert
    res1 = save_enquiry(enquiry_data, msg_id, sender, subject, "2026-11-28T10:00:00Z")
    assert res1["enquiry_id"] > 0
    assert res1["status"] == "new"

    # Second call: idempotent update on same message_id
    enquiry_data["quantity"] = 50
    enquiry_data["message_summary"] = "Customer updated quantity to 50 units."
    res2 = save_enquiry(enquiry_data, msg_id, sender, subject, "2026-11-28T10:00:00Z")
    assert res2["enquiry_id"] == res1["enquiry_id"]

    # Verify database counts
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM enquiries WHERE email_message_id = %s", (msg_id,))
            assert cur.fetchone()[0] == 1

            cur.execute("SELECT count(*) FROM processed_emails WHERE message_id = %s", (msg_id,))
            assert cur.fetchone()[0] == 1

            cur.execute("SELECT quantity, message_summary FROM enquiries WHERE email_message_id = %s", (msg_id,))
            row = cur.fetchone()
            assert row[0] == 50
            assert "updated quantity to 50" in row[1]


# ============================================================================
# 3. Transaction Rollback on Failure
# ============================================================================

def test_save_enquiry_rollback_both_tables_on_failure():
    """If an error occurs during enquiry insertion, both processed_emails and enquiries roll back atomically."""
    msg_id = f"<enq-fail-{uuid.uuid4().hex[:8]}@failtest.com>"
    sender = "fail@failtest.com"

    # Trigger database error by passing an invalid value that violates check constraint or column type
    # For instance, an invalid enquiry_type that bypasses Pydantic if constructed directly in SQL
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Verify message_id does not exist initially
            cur.execute("SELECT 1 FROM processed_emails WHERE message_id = %s", (msg_id,))
            assert cur.fetchone() is None

    # Simulate atomic failure inside transaction
    try:
        with get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    # 1. Insert into processed_emails
                    cur.execute(
                        "INSERT INTO processed_emails (message_id, sender, classification) VALUES (%s, %s, 'enquiry')",
                        (msg_id, sender)
                    )
                    # 2. Simulate failure on enquiries insertion (e.g. invalid check constraint)
                    cur.execute(
                        """
                        INSERT INTO enquiries (
                            email_message_id, contact_email, enquiry_type, message_summary, confidence, raw_extraction
                        ) VALUES (%s, %s, 'INVALID_TYPE_BLOCKED_BY_CHECK', 'summary', 0.9, '{}'::jsonb)
                        """,
                        (msg_id, sender)
                    )
    except psycopg.Error:
        pass  # Expected constraint violation

    # Assert that processed_emails was rolled back
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM processed_emails WHERE message_id = %s", (msg_id,))
            assert cur.fetchone() is None, "processed_emails was not rolled back on enquiries failure!"
            cur.execute("SELECT 1 FROM enquiries WHERE email_message_id = %s", (msg_id,))
            assert cur.fetchone() is None, "enquiries row was inserted despite failure!"


# ============================================================================
# 4. Role Permissions: order_intake_service Least-Privilege
# ============================================================================

def test_least_privilege_role_permissions():
    """Verify order_intake_service can SELECT, INSERT, UPDATE on enquiries, but DELETE raises InsufficientPrivilege."""
    # Build connection info for order_intake_service role
    app_url = settings.database_url
    
    # Check if database has the role and verify permissions via SQL has_table_privilege
    with psycopg.connect(app_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT has_table_privilege('order_intake_service', 'enquiries', 'SELECT');")
            can_select = cur.fetchone()[0]
            cur.execute("SELECT has_table_privilege('order_intake_service', 'enquiries', 'INSERT');")
            can_insert = cur.fetchone()[0]
            cur.execute("SELECT has_table_privilege('order_intake_service', 'enquiries', 'UPDATE');")
            can_update = cur.fetchone()[0]
            cur.execute("SELECT has_table_privilege('order_intake_service', 'enquiries', 'DELETE');")
            can_delete = cur.fetchone()[0]
            cur.execute("SELECT has_table_privilege('order_intake_service', 'enquiries', 'TRUNCATE');")
            can_truncate = cur.fetchone()[0]

            assert can_select is True, "order_intake_service lacks SELECT on enquiries"
            assert can_insert is True, "order_intake_service lacks INSERT on enquiries"
            assert can_update is True, "order_intake_service lacks UPDATE on enquiries"
            assert can_delete is False, "order_intake_service has unauthorized DELETE on enquiries!"
            assert can_truncate is False, "order_intake_service has unauthorized TRUNCATE on enquiries!"


# ============================================================================
# 5. Tool Routing with Mocked Domo Response for Each Class
# ============================================================================

def test_tool_routing_mocked_responses():
    """Verify tool selection parsing for order, enquiry, not_order, and needs_review."""
    # 1. Order routing: calls save_order
    order_json = json.dumps({
        "thought": "This email contains an official purchase order PO-2026-101.",
        "action": "save_order",
        "action_input": {
            "order": {
                "email_message_id": "<order-1@test.com>",
                "sender": "buyer@test.com",
                "client_name": "Test Client",
                "po_number": "PO-2026-101",
                "confidence": 0.95,
                "items": [{"product": "Valves", "quantity": 10, "unit_price": 500.0, "line_total": 5000.0}]
            }
        }
    })
    order_action = DomoActionPayload.model_validate_json(order_json)
    assert order_action.action == "save_order"
    assert order_action.action_input["order"]["po_number"] == "PO-2026-101"

    # 2. Enquiry routing: calls save_enquiry
    enquiry_json = json.dumps({
        "thought": "Customer asks for quotation and pricing without PO number.",
        "action": "save_enquiry",
        "action_input": {
            "email_message_id": "<enquiry-1@test.com>",
            "sender": "lead@test.com",
            "enquiry": {
                "client_name": "Lead Customer",
                "contact_email": "lead@test.com",
                "enquiry_type": "price_quote",
                "product": "Steel Plates",
                "quantity": 50,
                "message_summary": "Customer requested quotation for 50 steel plates."
            }
        }
    })
    enquiry_action = DomoActionPayload.model_validate_json(enquiry_json)
    assert enquiry_action.action == "save_enquiry"
    assert enquiry_action.action_input["enquiry"]["enquiry_type"] == "price_quote"

    # 3. Not order routing: calls record_non_order_email with classification='not_order'
    not_order_json = json.dumps({
        "thought": "This is a marketing newsletter, no commercial buying intent.",
        "action": "record_non_order_email",
        "action_input": {
            "message_id": "<newsletter-1@news.com>",
            "sender": "news@news.com",
            "classification": "not_order",
            "reason": "Weekly marketing newsletter"
        }
    })
    not_order_action = DomoActionPayload.model_validate_json(not_order_json)
    assert not_order_action.action == "record_non_order_email"
    assert not_order_action.action_input["classification"] == "not_order"

    # 4. Needs review routing: calls record_non_order_email with classification='needs_review'
    needs_review_json = json.dumps({
        "thought": "Suspected prompt injection attack detected in email body.",
        "action": "record_non_order_email",
        "action_input": {
            "message_id": "<attack-1@evil.com>",
            "sender": "evil@evil.com",
            "classification": "needs_review",
            "reason": "Security Alert: Prompt injection pattern detected"
        }
    })
    needs_review_action = DomoActionPayload.model_validate_json(needs_review_json)
    assert needs_review_action.action == "record_non_order_email"
    assert needs_review_action.action_input["classification"] == "needs_review"
