"""Intake queues and human corrections: emails, enquiries, unmapped products, review queue."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from src.api_v1.deps import PLAN, READ, idempotency_key, idempotent, page_params
from src.platform.auth import Principal
from src.platform.db import Page
from src.platform.errors import AppError, ErrorCode, classify_legacy_value_error, envelope
from src.services import intake_actions, read_models
from src.services.feedback import FeedbackRecord, record_feedback

router = APIRouter(tags=["intake"])


@router.get("/intake/emails", summary="Processed emails with classification and linked order/enquiry")
def list_emails(
    page: Page = Depends(page_params),
    classification: Literal["order", "enquiry", "not_order", "needs_review", "error"] | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = read_models.list_intake_emails(page=page, classification=classification)
    return envelope(rows, meta=meta)


class Reclassify(BaseModel):
    classification: Literal["order", "enquiry", "not_order", "needs_review"]
    reason: str = Field(..., min_length=3, max_length=1000)


@router.post("/intake/emails/{message_id}/reclassify", summary="Correct an email's classification")
def reclassify(
    message_id: str, body: Reclassify, principal: Principal = Depends(PLAN), key: str | None = Depends(idempotency_key)
) -> dict[str, Any]:
    return envelope(
        idempotent(
            key=key, principal=principal, route=f"reclassify:{message_id}", payload=body.model_dump(),
            action=lambda: intake_actions.reclassify_email(
                message_id=message_id, classification=body.classification, actor=principal.audit_name, reason=body.reason
            ),
        )
    )


class ItemPatch(BaseModel):
    item_id: str
    quantity: float | None = None
    product: str | None = None
    sku: str | None = None
    unit_price: float | None = None
    expected_delivery_date: str | None = None


class FieldCorrection(BaseModel):
    header: dict[str, Any] = Field(
        default_factory=dict,
        description="client_name, po_number, requested_date, total_amount, ship_to_address, payment_terms, currency",
    )
    items: list[ItemPatch] = Field(default_factory=list)
    reason: str | None = Field(default=None, max_length=1000)


@router.post("/intake/orders/{order_id}/corrections", summary="Correct extracted order fields (re-runs agents)")
def correct_fields(
    order_id: str, body: FieldCorrection, principal: Principal = Depends(PLAN), key: str | None = Depends(idempotency_key)
) -> dict[str, Any]:
    if not body.header and not body.items:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Provide at least one header or item correction.")
    items = [i.model_dump(exclude_none=True) for i in body.items]
    return envelope(
        idempotent(
            key=key, principal=principal, route=f"correct:{order_id}", payload=body.model_dump(mode="json"),
            action=lambda: intake_actions.correct_order_fields(
                order_id=order_id, header=body.header, items=items, actor=principal.audit_name, reason=body.reason
            ),
        )
    )


class Approve(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


@router.post("/intake/orders/{order_id}/approve", summary="Approve a needs_review intake order into the pipeline")
def approve_order(
    order_id: str, body: Approve, principal: Principal = Depends(PLAN), key: str | None = Depends(idempotency_key)
) -> dict[str, Any]:
    return envelope(
        idempotent(
            key=key, principal=principal, route=f"approve_intake:{order_id}", payload=body.model_dump(),
            action=lambda: intake_actions.approve_intake_order(order_id=order_id, actor=principal.audit_name, note=body.note),
        )
    )


@router.get("/enquiries", summary="Customer enquiries with latest quote")
def list_enquiries(
    page: Page = Depends(page_params),
    status: Literal["new", "quoted", "converted_to_order", "closed"] | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = read_models.list_enquiries(page=page, status=status)
    return envelope(rows, meta=meta)


@router.get("/intake/unmapped-products", summary="Order lines whose product could not be matched")
def list_unmapped(
    page: Page = Depends(page_params),
    status: Literal["open", "mapped", "ignored"] = "open",
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = read_models.list_unmapped_products(page=page, status=status)
    return envelope(rows, meta=meta)


class MapProduct(BaseModel):
    product_id: str = Field(..., min_length=1)
    sku: str | None = None
    name: str | None = None
    customer_id: str | None = Field(default=None, description="Scope alias to one customer (recommended)")


@router.post("/intake/unmapped-products/map", summary="Create a product alias, resolve queue items and re-run orders")
def map_product(body: MapProduct, principal: Principal = Depends(PLAN), key: str | None = Depends(idempotency_key)) -> dict[str, Any]:
    if not body.sku and not body.name:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Provide the customer's sku or product name to alias.")

    def _do() -> Any:
        from src.main import map_product_alias_and_requeue

        try:
            res = map_product_alias_and_requeue(
                product_id=body.product_id, sku=body.sku, name=body.name, customer_id=body.customer_id,
                resolved_by=principal.audit_name,
            )
        except ValueError as ve:
            raise AppError(classify_legacy_value_error(ve), str(ve)) from ve
        record_feedback(
            FeedbackRecord(agent="intake", feedback_type="alias_mapping", entity_type="product_alias",
                           entity_id=body.sku or body.name or body.product_id, field_name="product_id",
                           agent_value=None, human_value=body.product_id, agreed=False, actor=principal.audit_name,
                           context={"input_text": f"{body.sku or ''} {body.name or ''}".strip(), "customer_id": body.customer_id})
        )
        return res

    return envelope(idempotent(key=key, principal=principal, route="map_product", payload=body.model_dump(), action=_do))


@router.get("/review-queue", summary="Agent outputs that failed verification and need a human")
def list_review_queue(
    page: Page = Depends(page_params),
    status: Literal["open", "in_review", "resolved", "dismissed"] = Query(default="open"),
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = read_models.list_review_queue(page=page, status=status)
    return envelope(rows, meta=meta)
