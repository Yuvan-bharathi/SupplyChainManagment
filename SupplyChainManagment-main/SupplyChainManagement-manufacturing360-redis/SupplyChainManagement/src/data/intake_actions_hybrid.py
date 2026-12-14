"""Human actions on intake output (approve, correct, reclassify, reprocess) on the hybrid backend.

Orders and processed emails live in the Redis order store; its write methods reproduce the migration-030 triggers, so an
approval enqueues ``order_approved`` and a requested_date / total_amount change enqueues ``order_amended``. As in the
Postgres version, item-only corrections also enqueue an explicit ``order_amended`` re-run.
"""

from __future__ import annotations

import uuid
from typing import Any

from src.data.factory import get_order_store, get_outbox
from src.data.redis_lock import named_lock
from src.data.redis_orders import order_code
from src.platform.errors import AppError, ErrorCode
from src.platform.events import emit_event
from src.services.feedback import FeedbackRecord, record_feedback

# Redis header keys per correctable field (intake writes both currency keys and both PO keys).
HEADER_KEYS: dict[str, tuple[str, ...]] = {
    "client_name": ("client_name",),
    "po_number": ("customer_po_no", "po_number"),
    "requested_date": ("requested_date",),
    "total_amount": ("total_amount",),
    "ship_to_address": ("ship_to_address",),
    "payment_terms": ("payment_terms",),
    "currency": ("currency_code", "currency"),
}


def _intake_order(order_id: str) -> dict[str, Any]:
    o = get_order_store().get(order_id)
    if not o or not o.get("email_message_id"):
        raise AppError(ErrorCode.NOT_FOUND, f"Intake order '{order_id}' not found.")
    return o


def _conf(o: dict[str, Any]) -> float | None:
    return float(o["confidence"]) if o.get("confidence") is not None else None


def correct_order_fields(*, order_id: str, header: dict[str, Any], items: list[dict[str, Any]], actor: str,
                         reason: str | None, coerce: Any, item_fields: dict[str, str]) -> dict[str, Any]:
    store = get_order_store()
    changes: list[dict[str, Any]] = []
    with named_lock(f"order:{order_id}", wait_s=10):
        order = _intake_order(order_id)
        if order.get("status") in ("rejected", "cancelled"):
            raise AppError(ErrorCode.INVALID_STATE, f"Order '{order_id}' is {order['status']} and cannot be corrected.")
        email_ctx = {"input_text": f"{order.get('client_name')} PO {order.get('customer_po_no') or order.get('po_number')}"}
        # validate every patch before writing anything (the Postgres version ran in one transaction)
        header_updates: dict[str, Any] = {}
        for field, raw in header.items():
            cols = HEADER_KEYS[field]
            new_val = coerce(field, raw)
            old_val = order.get(cols[0])
            if str(old_val) == str(new_val):
                continue
            for col in cols:
                header_updates[col] = new_val
            changes.append({"scope": "header", "field": field, "old": old_val, "new": new_val})
        by_id = {i["item_id"]: i for i in order.get("items") or []}
        item_updates: list[tuple[str, dict[str, Any]]] = []
        for patch in items:
            item_id = str(patch.get("item_id") or "").strip()
            fields = {k: v for k, v in patch.items() if k != "item_id"}
            bad = sorted(set(fields) - set(item_fields))
            if not item_id or bad:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Each item patch needs item_id and allowed fields only.",
                               details={"unknown": bad, "allowed": sorted(item_fields)})
            item = by_id.get(item_id)
            if not item:
                raise AppError(ErrorCode.NOT_FOUND, f"Item '{item_id}' not found on order '{order_id}'.")
            upd: dict[str, Any] = {}
            for field, raw in fields.items():
                new_val = coerce(field, raw)
                old_val = item.get(item_fields[field])
                if str(old_val) == str(new_val):
                    continue
                upd[item_fields[field]] = float(new_val) if field in ("quantity", "unit_price") else new_val
                changes.append({"scope": "item", "item_id": item_id, "field": field, "old": old_val, "new": new_val,
                                "_ctx": f"{item.get('product')} {item.get('sku') or ''}"})
            if upd:
                item_updates.append((item_id, upd))
        if header_updates:
            if "total_amount" in header_updates:
                header_updates["total_amount"] = float(header_updates["total_amount"])
            store.update(order_id, header_updates)
        for item_id, upd in item_updates:
            store.update_item(order_id, item_id, upd)
        if any(c["scope"] == "item" for c in changes) and not any(c["field"] in ("requested_date", "total_amount") for c in changes):
            code = order_code(order)
            get_outbox().enqueue(event_type="order_amended", order_id=code, source="intake", plant_id=order.get("plant_id"),
                                 dedupe_key=f"order_amended:{code}:correction:{uuid.uuid4().hex[:12]}")
    for c in changes:
        if c["scope"] == "header":
            record_feedback(FeedbackRecord(
                agent="intake", feedback_type="field_correction", entity_type="order", entity_id=order_id, order_id=order_id,
                field_name=c["field"], agent_value=c["old"], human_value=c["new"], agreed=False, reason=reason,
                agent_confidence=_conf(order), actor=actor, context=email_ctx))
        else:
            record_feedback(FeedbackRecord(
                agent="intake", feedback_type="field_correction", entity_type="order_item", entity_id=c["item_id"],
                order_id=order_id, field_name=f"item.{c['field']}", agent_value=c["old"], human_value=c["new"],
                agreed=False, reason=reason, actor=actor, context={"input_text": c.pop("_ctx")}))
    return {"order_id": order_id, "applied_changes": changes, "rerun_triggered": bool(changes)}


def approve_intake_order(*, order_id: str, actor: str, note: str | None) -> dict[str, Any]:
    with named_lock(f"order:{order_id}", wait_s=10):
        order = _intake_order(order_id)
        if order.get("status") != "needs_review":
            raise AppError(ErrorCode.INVALID_STATE, f"Order '{order_id}' is '{order.get('status')}', not needs_review.")
        get_order_store().update(order_id, {"status": "approved"})  # enqueues order_approved
    record_feedback(FeedbackRecord(
        agent="intake", feedback_type="reclassification", entity_type="order", entity_id=order_id, order_id=order_id,
        field_name="status", agent_value="needs_review", human_value="approved", agreed=False, reason=note, actor=actor,
        agent_confidence=_conf(order)))
    return {"order_id": order_id, "status": "approved", "orchestration": "queued"}


def reclassify_email(*, message_id: str, classification: str, actor: str, reason: str) -> dict[str, Any]:
    store = get_order_store()
    row = store.get_email(message_id)
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, f"Email '{message_id}' not found.")
    old = row.get("classification")
    if old == classification:
        return {"message_id": message_id, "classification": old, "changed": False}
    store.record_email(message_id, row.get("sender"), row.get("subject"), row.get("received_at"), classification)
    record_feedback(FeedbackRecord(
        agent="intake", feedback_type="reclassification", entity_type="email", entity_id=message_id,
        field_name="classification", agent_value=old, human_value=classification, agreed=False, reason=reason, actor=actor,
        context={"input_text": str(row.get("subject") or "")}))
    follow_up = None
    if classification in ("order", "enquiry") and old not in ("order", "enquiry"):
        follow_up = "Re-run intake extraction for this email (mail reprocess) to create the order/enquiry record."
    return {"message_id": message_id, "classification": classification, "previous": old, "changed": True,
            "follow_up": follow_up}


def reprocess_order(*, order_id: str, actor: str, reason: str) -> dict[str, Any]:
    o = get_order_store().get(order_id)
    if not o:
        raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
    code = order_code(o)
    event_id = get_outbox().enqueue(event_type="order_amended", order_id=code, source="intake", plant_id=o.get("plant_id"),
                                    dedupe_key=f"order_amended:{code}:reprocess:{uuid.uuid4().hex[:12]}")
    emit_event(None, event_type="order.reprocess_requested", entity_type="order", entity_id=code, order_id=code,
               payload={"reason": reason, "outbox_event_id": event_id}, actor=actor)
    return {"order_id": code, "outbox_event_id": event_id, "status": "queued"}
