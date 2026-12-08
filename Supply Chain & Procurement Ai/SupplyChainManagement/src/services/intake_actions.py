"""Human actions on intake output: approve, correct fields, reclassify, reprocess.

Every action records an ``agent_feedback`` row so the intake agent learns from corrections. State changes
reuse existing DB triggers (migration 030): approving a needs_review order emits ``order_approved`` and
changing requested_date / total_amount emits ``order_amended`` -- the orchestrator re-runs automatically.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from psycopg.rows import dict_row

from src.platform.db import connection, to_jsonable
from src.platform.errors import AppError, ErrorCode
from src.services.feedback import FeedbackRecord, record_feedback

_ORDER_ID_SQL = "COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0'))"

# Whitelisted correctable header fields -> column (never interpolate caller input into SQL).
HEADER_FIELDS: dict[str, str] = {
    "client_name": "client_name",
    "po_number": "customer_po_no",
    "requested_date": "requested_date",
    "total_amount": "total_amount",
    "ship_to_address": "ship_to_address",
    "payment_terms": "payment_terms",
    "currency": "currency_code",
}
ITEM_FIELDS: dict[str, str] = {
    "quantity": "quantity",
    "product": "product",
    "sku": "sku",
    "unit_price": "unit_price",
    "expected_delivery_date": "expected_delivery_date",
}


def _coerce(field: str, value: Any) -> Any:
    if value is None:
        return None
    try:
        if field in ("requested_date", "expected_delivery_date"):
            return date.fromisoformat(str(value)).isoformat()
        if field in ("total_amount", "unit_price"):
            d = Decimal(str(value))
            if d < 0:
                raise ValueError
            return str(d)
        if field == "quantity":
            q = Decimal(str(value))
            if q <= 0:
                raise ValueError
            return str(q)
        if field == "currency":
            v = str(value).strip().upper()
            if len(v) != 3 or not v.isalpha():
                raise ValueError
            return v
    except (ValueError, ArithmeticError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"Invalid value for '{field}'.", details={"field": field}) from exc
    text = str(value).strip()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"'{field}' cannot be blank.", details={"field": field})
    return text[:500]


def _require_tenant_id(tenant_id: str | None) -> str:
    clean = (tenant_id or "").strip()
    if not clean:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Verified tenant_id is required for intake order mutations.",
        )
    return clean


def _load_intake_order(cur: Any, order_id: str, tenant_id: str) -> dict[str, Any]:
    cur.execute(
        f"SELECT co.*, {_ORDER_ID_SQL} AS resolved_order_id FROM public.customer_orders co "
        f"WHERE {_ORDER_ID_SQL} = %s AND co.tenant_id = %s AND co.email_message_id IS NOT NULL FOR UPDATE;",
        (order_id, tenant_id),
    )
    row = cur.fetchone()
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, f"Intake order '{order_id}' not found.")
    if (row.get("tenant_id") or "").strip() != tenant_id:
        raise AppError(ErrorCode.FORBIDDEN if hasattr(ErrorCode, "FORBIDDEN") else ErrorCode.VALIDATION_ERROR, "Cross-tenant order access forbidden.")
    return dict(row)


def correct_order_fields(
    *,
    order_id: str,
    header: dict[str, Any] | None,
    items: list[dict[str, Any]] | None,
    actor: str,
    reason: str | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Apply human corrections to an intake order; returns the list of applied changes."""
    clean_tenant = _require_tenant_id(tenant_id)
    header = header or {}
    items = items or []
    unknown = sorted(set(header) - set(HEADER_FIELDS))
    if unknown:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Unknown header fields.", details={"unknown": unknown, "allowed": sorted(HEADER_FIELDS)})
    changes: list[dict[str, Any]] = []
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT set_config('app.tenant_id', %s, true);", (clean_tenant,))
        order = _load_intake_order(cur, order_id, clean_tenant)
        if order.get("status") in ("rejected", "cancelled"):
            raise AppError(ErrorCode.INVALID_STATE, f"Order '{order_id}' is {order['status']} and cannot be corrected.")
        email_ctx = {"input_text": f"{order.get('client_name')} PO {order.get('customer_po_no') or order.get('po_number')}"}
        for field, raw in header.items():
            col = HEADER_FIELDS[field]
            new_val = _coerce(field, raw)
            old_val = order.get(col)
            if str(old_val) == str(new_val):
                continue
            cur.execute(
                f"UPDATE public.customer_orders SET {col} = %s WHERE id = %s AND tenant_id = %s;",
                (new_val, order["id"], clean_tenant),
            )
            if field == "po_number":
                cur.execute(
                    "UPDATE public.customer_orders SET po_number = %s WHERE id = %s AND tenant_id = %s;",
                    (new_val, order["id"], clean_tenant),
                )
            changes.append({"scope": "header", "field": field, "old": old_val, "new": new_val})
            record_feedback(
                FeedbackRecord(
                    agent="intake", feedback_type="field_correction", entity_type="order", entity_id=order_id,
                    order_id=order_id, field_name=field, agent_value=old_val, human_value=new_val, agreed=False,
                    reason=reason, agent_confidence=float(order["confidence"]) if order.get("confidence") is not None else None,
                    actor=actor, context=email_ctx,
                ),
                cur=cur,
            )
        for patch in items:
            item_id = str(patch.get("item_id") or "").strip()
            fields = {k: v for k, v in patch.items() if k != "item_id"}
            bad = sorted(set(fields) - set(ITEM_FIELDS))
            if not item_id or bad:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Each item patch needs item_id and allowed fields only.",
                               details={"unknown": bad, "allowed": sorted(ITEM_FIELDS)})
            cur.execute(
                "SELECT * FROM public.customer_order_items WHERE item_id = %s AND order_fk_id = %s AND tenant_id = %s FOR UPDATE;",
                (item_id, order["id"], clean_tenant),
            )
            item = cur.fetchone()
            if not item:
                raise AppError(ErrorCode.NOT_FOUND, f"Item '{item_id}' not found on order '{order_id}'.")
            for field, raw in fields.items():
                col = ITEM_FIELDS[field]
                new_val = _coerce(field, raw)
                old_val = item.get(col)
                if str(old_val) == str(new_val):
                    continue
                cur.execute(
                    f"UPDATE public.customer_order_items SET {col} = %s WHERE item_id = %s AND tenant_id = %s;",
                    (new_val, item_id, clean_tenant),
                )
                changes.append({"scope": "item", "item_id": item_id, "field": field, "old": old_val, "new": new_val})
                record_feedback(
                    FeedbackRecord(
                        agent="intake", feedback_type="field_correction", entity_type="order_item", entity_id=item_id,
                        order_id=order_id, field_name=f"item.{field}", agent_value=old_val, human_value=new_val,
                        agreed=False, reason=reason, actor=actor,
                        context={"input_text": f"{item.get('product')} {item.get('sku') or ''}"},
                    ),
                    cur=cur,
                )
        item_changes = [c for c in changes if c["scope"] == "item"]
        header_trigger_fields = {"requested_date", "total_amount"}
        if item_changes and not any(c["field"] in header_trigger_fields for c in changes):
            # Item-level edits do not fire the header trigger; enqueue a re-run explicitly.
            cur.execute(
                "SELECT scm.fn_enqueue_order_event('order_amended', %s, 'intake', NULL, NULL, %s);",
                (order_id, f"order_amended:{order_id}:correction:{uuid.uuid4().hex[:12]}"),
            )
    return to_jsonable({"order_id": order_id, "applied_changes": changes, "rerun_triggered": bool(changes)})


def approve_intake_order(
    *,
    order_id: str,
    actor: str,
    note: str | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Approve a needs_review intake order (fires order_approved -> orchestration)."""
    clean_tenant = _require_tenant_id(tenant_id)
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT set_config('app.tenant_id', %s, true);", (clean_tenant,))
        order = _load_intake_order(cur, order_id, clean_tenant)
        if order.get("status") != "needs_review":
            raise AppError(ErrorCode.INVALID_STATE, f"Order '{order_id}' is '{order.get('status')}', not needs_review.")
        cur.execute(
            "UPDATE public.customer_orders SET status = 'approved' WHERE id = %s AND tenant_id = %s;",
            (order["id"], clean_tenant),
        )
        record_feedback(
            FeedbackRecord(
                agent="intake", feedback_type="reclassification", entity_type="order", entity_id=order_id,
                order_id=order_id, field_name="status", agent_value="needs_review", human_value="approved",
                agreed=False, reason=note, actor=actor,
                agent_confidence=float(order["confidence"]) if order.get("confidence") is not None else None,
            ),
            cur=cur,
        )
    return {"order_id": order_id, "status": "approved", "orchestration": "queued"}


Classification = Literal["order", "enquiry", "not_order", "needs_review"]


def reclassify_email(
    *,
    message_id: str,
    classification: Classification,
    actor: str,
    reason: str,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Record the correct classification for an email; flags downstream follow-up when it changes pipeline."""
    clean_tenant = _require_tenant_id(tenant_id)
    from src.config import get_settings

    settings = get_settings()
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT set_config('app.tenant_id', %s, true);", (clean_tenant,))
        cur.execute("SELECT * FROM public.processed_emails WHERE message_id = %s FOR UPDATE;", (message_id,))
        row = cur.fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, f"Email '{message_id}' not found.")

        # Enforce tenant authorization directly on processed_emails.tenant_id and mailbox_user
        row_tenant = (row.get("tenant_id") or "").strip()
        if row_tenant and row_tenant != clean_tenant:
            raise AppError(ErrorCode.NOT_FOUND, f"Email '{message_id}' not found.")
        mailbox_owner = settings.resolve_mailbox_tenant(row.get("mailbox_user")) if row.get("mailbox_user") else None
        if mailbox_owner and mailbox_owner != clean_tenant:
            raise AppError(ErrorCode.NOT_FOUND, f"Email '{message_id}' not found.")

        if not row_tenant and row.get("classification") != "unassigned_tenant":
            # Legacy non-quarantined row without tenant_id on processed_emails: verify via customer_orders
            cur.execute(
                "SELECT tenant_id FROM public.customer_orders WHERE email_message_id = %s LIMIT 1;",
                (message_id,),
            )
            linked_order = cur.fetchone()
            if not linked_order or (linked_order.get("tenant_id") or "").strip() != clean_tenant:
                raise AppError(ErrorCode.NOT_FOUND, f"Email '{message_id}' not found.")

        old = row["classification"]
        if old == classification:
            return {"message_id": message_id, "classification": old, "changed": False}
        cur.execute("UPDATE public.processed_emails SET classification = %s WHERE message_id = %s;", (classification, message_id))
        record_feedback(
            FeedbackRecord(
                agent="intake", feedback_type="reclassification", entity_type="email", entity_id=message_id,
                field_name="classification", agent_value=old, human_value=classification, agreed=False,
                reason=reason, actor=actor, context={"input_text": str(row.get("subject") or "")},
            ),
            cur=cur,
        )
    follow_up = None
    if classification in ("order", "enquiry") and old not in ("order", "enquiry"):
        follow_up = "Re-run intake extraction for this email (mail reprocess) to create the order/enquiry record."
    return {"message_id": message_id, "classification": classification, "previous": old, "changed": True, "follow_up": follow_up}


def reprocess_order(*, order_id: str, actor: str, reason: str) -> dict[str, Any]:
    """Re-run orchestration for an order (e.g. after master-data fixes)."""
    dedupe = f"order_amended:{order_id}:reprocess:{uuid.uuid4().hex[:12]}"
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT 1 FROM scm.v_orders_unified WHERE order_id = %s;", (order_id,))
        if cur.fetchone() is None:
            raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
        cur.execute(
            "SELECT scm.fn_enqueue_order_event('order_amended', %s, 'api', NULL, NULL, %s);",
            (order_id, dedupe),
        )
        event_id = cur.fetchone()[0]
        from src.platform.events import emit_event

        emit_event(cur, event_type="order.reprocess_requested", entity_type="order", entity_id=order_id,
                   order_id=order_id, payload={"reason": reason, "outbox_event_id": event_id}, actor=actor)
    return {"order_id": order_id, "outbox_event_id": event_id, "status": "queued"}
