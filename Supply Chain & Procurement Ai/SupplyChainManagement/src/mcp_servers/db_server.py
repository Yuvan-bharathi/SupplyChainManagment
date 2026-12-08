"""Database MCP Server exposing least-privilege tools for order and enquiry storage and deduplication."""

import json
from contextlib import contextmanager
from datetime import date
from typing import Any
from mcp.server.fastmcp import FastMCP
from psycopg_pool import ConnectionPool
import psycopg
from psycopg.rows import dict_row
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from src.config import get_settings
from src.logging_setup import setup_logger, redact_pii
from src.agent.schemas import OrderPayload, EnquiryPayload
from src.agent.guardrails import calculate_order_confidence, calculate_enquiry_confidence

logger = setup_logger("db_mcp_server")
settings = get_settings()

mcp = FastMCP("db-mcp")

# Database Connection Pool
_pool: ConnectionPool | None = None


def get_db_pool() -> ConnectionPool:
    """Initialize or return the persistent connection pool."""
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            conninfo=settings.database_url,
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
            timeout=10.0,
            max_idle=30.0,
            open=True
        )
    return _pool


@contextmanager
def get_db_connection():
    """Context manager yielding a pooled connection with auto-retry."""
    pool = get_db_pool()
    with pool.connection() as conn:
        yield conn


@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def is_email_already_processed(message_id: str) -> bool:
    """Check if an email has already been processed using its RFC 5322 Message-ID to ensure idempotency.
    
    Args:
        message_id: The unique Message-ID header value of the email.
    
    Returns:
        True if the email has already been processed or logged; False otherwise.
    """
    if not message_id or not message_id.strip():
        return False

    clean_id = message_id.strip()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM processed_emails WHERE message_id = %s LIMIT 1",
                (clean_id,)
            )
            row = cur.fetchone()
            is_processed = row is not None
            logger.info(
                "Checked email idempotency",
                extra={"message_id": clean_id, "status": "exists" if is_processed else "new"}
            )
            return is_processed


@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def find_existing_order(client_name: str, po_number: str | None = None) -> dict[str, Any] | None:
    """Search for an existing order by client name and purchase order number to prevent duplicate order creation.
    
    Args:
        client_name: Name of the client or customer company.
        po_number: Optional purchase order number to check for duplicates.
        
    Returns:
        Dictionary with existing order details if duplicate exists, or None.
    """
    if not po_number or not po_number.strip():
        return None

    clean_client = client_name.strip()
    clean_po = po_number.strip()

    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, client_name, COALESCE(po_number, customer_po_no) AS po_number, status, confidence, created_at
                FROM customer_orders
                WHERE LOWER(COALESCE(client_name, '')) = LOWER(%s)
                  AND (LOWER(COALESCE(customer_po_no, '')) = LOWER(%s) OR LOWER(COALESCE(po_number, '')) = LOWER(%s))
                LIMIT 1
                """,
                (clean_client, clean_po, clean_po)
            )
            row = cur.fetchone()
            if row:
                row["created_at"] = row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"])
                logger.info(
                    "Found existing order with matching PO number",
                    extra={"order_id": row["id"], "status": row["status"]}
                )
                return row
            return None


@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def save_order(
    order: dict[str, Any],
    *,
    verified_tenant_id: str | None = None,
    mailbox_user: str | None = None,
) -> dict[str, Any]:
    """Validate and save a purchase order header and line items into NeonDB in a single transaction.
    
    Args:
        order: Structured dictionary matching OrderPayload schema:
            - email_message_id (str): Unique RFC 5322 Message-ID header of the email.
            - sender (str): Sender email address.
            - subject (str | None): Email subject line.
            - received_at (str | None): Email received timestamp.
            - client_name (str): Company or customer placing the order.
            - po_number (str | None): Customer PO number.
            - customer_tax_id (str | None): Tax ID or EIN if present.
            - currency (str): 3-letter currency code (e.g. 'USD', 'INR', 'EUR').
            - total_amount (float | None): Total order amount.
            - payment_terms (str | None): Payment terms.
            - ship_to_address (str | None): Delivery shipping address.
            - status (str): 'extracted' or 'needs_review'.
            - confidence (float): Confidence score between 0.0 and 1.0.
            - raw_extraction (dict): Audit trace and notes.
            - items (list[dict]): REQUIRED non-empty line items array. Each item must contain:
                - sku (str | None): Item SKU or part number.
                - product (str): Product description or name.
                - quantity (int): Positive integer quantity.
                - unit_price (float | None): Unit price.
                - line_total (float | None): Line total.
                - expected_delivery_date (str | None): YYYY-MM-DD delivery date.
        
    Returns:
        Dictionary with order_id, final status, and confidence score.
    """
    # Server-side validation via Pydantic (LLM payload cannot supply or spoof tenant_id)
    if isinstance(order, dict) and "tenant_id" in order:
        logger.warning("Ignoring untrusted tenant_id supplied inside extracted order payload")
        order = {k: v for k, v in order.items() if k != "tenant_id"}
    payload = OrderPayload.model_validate(order)

    # Resolve verified tenant_id from authenticated ingestion config only (fail closed)
    resolved_tenant_id = (verified_tenant_id or "").strip() or (settings.resolve_mailbox_tenant(mailbox_user) or "")
    if not resolved_tenant_id:
        active_mailbox = (mailbox_user or settings.imap_user or "").strip() or None
        with get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO public.processed_emails (
                            message_id, sender, subject, received_at, classification,
                            mailbox_user, quarantine_reason
                        )
                        VALUES (%s, %s, %s, %s, 'unassigned_tenant', %s, 'missing_verified_tenant_mapping')
                        ON CONFLICT (message_id) DO UPDATE
                        SET classification = EXCLUDED.classification,
                            mailbox_user = COALESCE(EXCLUDED.mailbox_user, public.processed_emails.mailbox_user),
                            quarantine_reason = EXCLUDED.quarantine_reason
                        """,
                        (
                            payload.email_message_id,
                            payload.sender,
                            payload.subject,
                            payload.received_at,
                            active_mailbox,
                        ),
                    )
        logger.warning(
            "Quarantined email with no verified tenant mapping",
            extra={"message_id": payload.email_message_id, "mailbox_user": active_mailbox},
        )
        return {
            "order_id": None,
            "status": "quarantined",
            "classification": "unassigned_tenant",
            "reason": "missing_verified_tenant_mapping",
            "tenant_id": None,
        }

    # Server-side confidence and status guardrail recalculation
    notes = payload.raw_extraction.get("notes", [])
    if isinstance(notes, str):
        notes = [notes]
    elif not isinstance(notes, list):
        notes = []

    final_confidence, calculated_status = calculate_order_confidence(payload, notes)
    final_status = calculated_status if payload.status == "extracted" else payload.status

    # Enrichment (tenant-scoped): customer master match, account controls, per-field confidence
    from src.services.customer_intake import enrich_order, review_reasons

    enrichment = enrich_order(payload, notes, tenant_id=resolved_tenant_id)
    forced = review_reasons(enrichment)
    if forced:
        notes.extend(forced)
        final_status = "needs_review"
    payload.raw_extraction["enrichment"] = enrichment
    matched_customer_id = (enrichment.get("customer_match") or {}).get("customer_id")
    payload.confidence = final_confidence
    payload.status = final_status
    payload.raw_extraction["notes"] = notes
    payload.raw_extraction["server_evaluated_confidence"] = final_confidence
    payload.raw_extraction["server_evaluated_status"] = final_status

    # Derive header requested_date = LATEST expected_delivery_date across items (item date remains source of truth)
    latest_item_date = None
    parsed_dates: list[date] = []
    for it in payload.items:
        if it.expected_delivery_date:
            try:
                parsed_dates.append(date.fromisoformat(it.expected_delivery_date.strip()))
            except ValueError:
                pass
    if parsed_dates:
        latest_item_date = max(parsed_dates).isoformat()

    with get_db_connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                # Establish transaction-local tenant context on the same connection/transaction
                cur.execute("SELECT set_config('app.tenant_id', %s, true)", (resolved_tenant_id,))

                # 1. Insert processed_emails row for idempotency (with verified tenant_id)
                cur.execute(
                    """
                    INSERT INTO public.processed_emails (
                        message_id, sender, subject, received_at, classification, mailbox_user, tenant_id
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (message_id) DO UPDATE 
                    SET classification = EXCLUDED.classification,
                        mailbox_user = COALESCE(EXCLUDED.mailbox_user, public.processed_emails.mailbox_user),
                        tenant_id = COALESCE(public.processed_emails.tenant_id, EXCLUDED.tenant_id)
                    RETURNING id
                    """,
                    (
                        payload.email_message_id,
                        payload.sender,
                        payload.subject,
                        payload.received_at,
                        "order" if final_status != "needs_review" else "needs_review",
                        (mailbox_user or settings.imap_user or "").strip() or None,
                        resolved_tenant_id,
                    )
                )

                # 2. Insert into customer_orders table (keep plant_id independent of tenant_id)
                cur.execute(
                    """
                    INSERT INTO public.customer_orders (
                        email_message_id, client_name, po_number, customer_po_no, customer_tax_id,
                        currency, currency_code, total_amount, payment_terms, ship_to, ship_to_address,
                        requested_date, status, confidence, raw_extraction, customer_id, tenant_id, created_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()::text)
                    ON CONFLICT (email_message_id) DO UPDATE
                    SET status = EXCLUDED.status,
                        customer_id = COALESCE(customer_orders.customer_id, EXCLUDED.customer_id),
                        tenant_id = COALESCE(customer_orders.tenant_id, EXCLUDED.tenant_id),
                        confidence = EXCLUDED.confidence,
                        requested_date = COALESCE(EXCLUDED.requested_date, customer_orders.requested_date),
                        raw_extraction = EXCLUDED.raw_extraction
                    RETURNING id, order_id
                    """,
                    (
                        payload.email_message_id,
                        payload.client_name,
                        payload.po_number,
                        payload.po_number,
                        payload.customer_tax_id,
                        payload.currency,
                        payload.currency,
                        payload.total_amount,
                        payload.payment_terms,
                        payload.ship_to_address,
                        payload.ship_to_address,
                        latest_item_date,
                        final_status,
                        final_confidence,
                        json.dumps(payload.raw_extraction),
                        matched_customer_id,
                        resolved_tenant_id,
                    )
                )
                order_id_row = cur.fetchone()
                order_id = order_id_row[0]
                stored_order_code = order_id_row[1]
                if not stored_order_code:
                    stored_order_code = f"SO-E{order_id:05d}"
                    cur.execute(
                        "UPDATE public.customer_orders SET order_id = %s WHERE id = %s AND tenant_id = %s",
                        (stored_order_code, order_id, resolved_tenant_id),
                    )

                # 3. Insert line items into customer_order_items (with verified tenant_id)
                for idx, item in enumerate(payload.items, start=1):
                    item_code = f"ITM-E{order_id:04d}-{idx:02d}"
                    cur.execute(
                        """
                        INSERT INTO public.customer_order_items (
                            item_id, order_id, order_fk_id, product_id, sku, product,
                            quantity, unit_price, line_total, expected_delivery_date, tenant_id, created_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()::text)
                        """,
                        (
                            item_code,
                            stored_order_code,
                            order_id,
                            item.sku or "PRD-EMAIL",
                            item.sku,
                            item.product,
                            item.quantity,
                            item.unit_price,
                            item.line_total,
                            item.expected_delivery_date,
                            resolved_tenant_id,
                        )
                    )

                # 4. Optional conversion linking: check for open enquiry from same contact
                try:
                    import re
                    email_match = re.search(r"[\w\.-]+@[\w\.-]+", payload.sender)
                    contact_email = email_match.group(0).lower() if email_match else payload.sender.lower()
                    product_kw = payload.items[0].product if payload.items else None
                    if product_kw:
                        cur.execute(
                            """
                            SELECT id FROM enquiries
                            WHERE LOWER(contact_email) = %s
                              AND status IN ('new', 'quoted')
                              AND (product IS NULL OR product ILIKE %s)
                            ORDER BY id DESC LIMIT 1
                            """,
                            (contact_email, f"%{product_kw[:20]}%")
                        )
                    else:
                        cur.execute(
                            """
                            SELECT id FROM enquiries
                            WHERE LOWER(contact_email) = %s
                              AND status IN ('new', 'quoted')
                            ORDER BY id DESC LIMIT 1
                            """,
                            (contact_email,)
                        )
                    matched_enq = cur.fetchone()
                    if matched_enq:
                        enq_id = matched_enq[0]
                        cur.execute(
                            """
                            UPDATE enquiries 
                            SET status = 'converted_to_order', converted_order_id = %s
                            WHERE id = %s
                            """,
                            (order_id, enq_id)
                        )
                        logger.info("Linked open enquiry to converted order", extra={"enquiry_id": enq_id, "order_id": order_id})
                except Exception as link_err:
                    logger.debug(f"Optional enquiry linking skipped: {link_err}")

            logger.info(
                "Order and items saved successfully in single transaction",
                extra={
                    "order_id": order_id,
                    "message_id": payload.email_message_id,
                    "status": final_status
                }
            )
            return {
                "order_id": order_id,
                "status": final_status,
                "confidence": final_confidence,
                "items_count": len(payload.items)
            }


@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def find_open_enquiry(contact_email: str, product: str | None = None) -> dict[str, Any] | None:
    """Find the latest open enquiry (status 'new' or 'quoted') for a customer contact email to correlate or link subsequent purchase orders.

    Args:
        contact_email: Contact email address of the customer.
        product: Optional product name or keyword to match against open enquiries.

    Returns:
        Dictionary with enquiry details if found, or None.
    """
    if not contact_email or not contact_email.strip():
        return None

    clean_email = contact_email.strip().lower()
    with get_db_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            if product and product.strip():
                clean_prod = f"%{product.strip()[:20]}%"
                cur.execute(
                    """
                    SELECT id, email_message_id, client_name, contact_email, enquiry_type,
                           product, quantity, target_price, status, confidence, created_at
                    FROM enquiries
                    WHERE LOWER(contact_email) = %s
                      AND status IN ('new', 'quoted')
                      AND (product IS NULL OR product ILIKE %s)
                    ORDER BY id DESC LIMIT 1
                    """,
                    (clean_email, clean_prod)
                )
            else:
                cur.execute(
                    """
                    SELECT id, email_message_id, client_name, contact_email, enquiry_type,
                           product, quantity, target_price, status, confidence, created_at
                    FROM enquiries
                    WHERE LOWER(contact_email) = %s
                      AND status IN ('new', 'quoted')
                    ORDER BY id DESC LIMIT 1
                    """,
                    (clean_email,)
                )
            row = cur.fetchone()
            if row:
                row["created_at"] = row["created_at"].isoformat()
                logger.info(
                    "Found open enquiry for contact",
                    extra={"enquiry_id": row["id"], "contact_email": clean_email}
                )
                return row
            return None


@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def save_enquiry(
    enquiry: dict[str, Any],
    email_message_id: str,
    sender: str,
    subject: str | None = None,
    received_at: str | None = None
) -> dict[str, Any]:
    """Validate and save a customer enquiry (quote request, availability, lead time, or informal buying interest without a formal PO) into NeonDB in a single transaction.

    Inserts into processed_emails with classification='enquiry' and enquiries table atomically.
    Idempotent on email_message_id.

    Args:
        enquiry: Structured dictionary matching EnquiryPayload schema (client_name, contact_email, contact_phone, enquiry_type, product, quantity, target_price, currency, expected_delivery_date, message_summary, missing_information, confidence, raw_extraction).
        email_message_id: Unique RFC 5322 Message-ID header of the email.
        sender: Sender email address from header.
        subject: Optional email subject line.
        received_at: Optional ISO received timestamp.

    Returns:
        Dictionary containing enquiry_id, status, and confidence score.
    """
    # Server-side validation via Pydantic
    payload = EnquiryPayload.model_validate(enquiry)

    notes = payload.raw_extraction.get("notes", [])
    if isinstance(notes, str):
        notes = [notes]
    elif not isinstance(notes, list):
        notes = []

    final_confidence = calculate_enquiry_confidence(payload, notes)
    payload.confidence = final_confidence
    payload.raw_extraction["notes"] = notes
    payload.raw_extraction["server_evaluated_confidence"] = final_confidence

    with get_db_connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                # 1. Insert processed_emails row for idempotency
                cur.execute(
                    """
                    INSERT INTO processed_emails (message_id, sender, subject, received_at, classification)
                    VALUES (%s, %s, %s, %s, 'enquiry')
                    ON CONFLICT (message_id) DO UPDATE 
                    SET classification = EXCLUDED.classification
                    RETURNING id
                    """,
                    (email_message_id, sender, subject, received_at)
                )

                # 2. Insert into enquiries table (idempotent on email_message_id)
                cur.execute(
                    """
                    INSERT INTO enquiries (
                        email_message_id, client_name, contact_email, contact_phone,
                        enquiry_type, product, quantity, target_price, currency,
                        expected_delivery_date, message_summary, missing_information,
                        status, converted_order_id, confidence, raw_extraction
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (email_message_id) DO UPDATE
                    SET client_name = EXCLUDED.client_name,
                        contact_email = EXCLUDED.contact_email,
                        contact_phone = EXCLUDED.contact_phone,
                        enquiry_type = EXCLUDED.enquiry_type,
                        product = EXCLUDED.product,
                        quantity = EXCLUDED.quantity,
                        target_price = EXCLUDED.target_price,
                        currency = EXCLUDED.currency,
                        expected_delivery_date = EXCLUDED.expected_delivery_date,
                        message_summary = EXCLUDED.message_summary,
                        missing_information = EXCLUDED.missing_information,
                        confidence = EXCLUDED.confidence,
                        raw_extraction = EXCLUDED.raw_extraction
                    RETURNING id, status
                    """,
                    (
                        email_message_id,
                        payload.client_name,
                        payload.contact_email,
                        payload.contact_phone,
                        payload.enquiry_type,
                        payload.product,
                        payload.quantity,
                        payload.target_price,
                        payload.currency,
                        payload.expected_delivery_date,
                        payload.message_summary,
                        json.dumps(payload.missing_information),
                        payload.status,
                        payload.converted_order_id,
                        payload.confidence,
                        json.dumps(payload.raw_extraction)
                    )
                )
                enq_row = cur.fetchone()
                enquiry_id = enq_row[0]
                status = enq_row[1]

            logger.info(
                "Enquiry saved successfully in single transaction",
                extra={
                    "enquiry_id": enquiry_id,
                    "message_id": email_message_id,
                    "status": status,
                    "confidence": payload.confidence
                }
            )
            return {
                "enquiry_id": enquiry_id,
                "status": status,
                "confidence": payload.confidence
            }


@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def record_non_order_email(
    message_id: str,
    sender: str,
    subject: str | None = None,
    received_at: str | None = None,
    classification: str = "not_order",
    reason: str | None = None
) -> dict[str, Any]:
    """Record a non-order email (e.g. newsletter, inquiry, spam, prompt attack, or error) into processed_emails.
    
    Args:
        message_id: Unique RFC 5322 Message-ID.
        sender: Sender email address.
        subject: Optional email subject.
        received_at: Optional received timestamp.
        classification: One of 'not_order', 'needs_review', or 'error'.
        reason: Explanation of why the email was not processed as a clean purchase order.
        
    Returns:
        Status summary confirming recording.
    """
    valid_classifications = {"not_order", "needs_review", "error"}
    norm_classification = classification.strip().lower()
    if norm_classification not in valid_classifications:
        norm_classification = "not_order"

    with get_db_connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO processed_emails (message_id, sender, subject, received_at, classification)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (message_id) DO UPDATE 
                    SET classification = EXCLUDED.classification
                    RETURNING id
                    """,
                    (message_id, sender, subject, received_at, norm_classification)
                )

            logger.info(
                "Recorded non-order email for idempotency",
                extra={
                    "message_id": message_id,
                    "status": norm_classification,
                    "tool_args_summary": redact_pii(reason)
                }
            )
            return {
                "status": "recorded",
                "message_id": message_id,
                "classification": norm_classification,
                "reason": reason
            }


if __name__ == "__main__":
    mcp.run(transport="stdio")
