"""Orders: list/detail for UI inboxes, structured date explanation, audit trail, and planner decisions."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from src.api_v1.deps import PLAN, READ, idempotency_key, idempotent, page_params
from src.orchestrator.date_proposal import confirm_order_date_proposal, reject_order_date_proposal
from src.platform.auth import Principal, enforce_approval_limit
from src.platform.db import Page
from src.platform.errors import AppError, ErrorCode, classify_legacy_value_error, envelope
from src.services import read_models
from src.services.date_decisions import override_order_date
from src.services.feedback import FeedbackRecord, record_feedback
from src.services.intake_actions import reprocess_order

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("", summary="List orders with workflow, date and risk status (paginated)")
def list_orders(
    page: Page = Depends(page_params),
    workflow_state: str | None = Query(default=None, description="e.g. awaiting_planner_approval, ready_for_review, failed"),
    date_status: str | None = Query(default=None, description="Latest date proposal status"),
    plant_id: str | None = None,
    customer: str | None = Query(default=None, description="Substring of customer id or name"),
    source: Literal["intake", "dataset"] | None = None,
    requested_from: date | None = None,
    requested_to: date | None = None,
    at_risk: bool | None = None,
    q: str | None = Query(default=None, description="Search order id / PO number"),
    sort: str = Query(default="created_desc", description="created_desc|created_asc|requested_asc|days_late_desc|value_desc"),
    stage: int | None = Query(default=None, ge=1, le=6, description="Pipeline stage 1-6 (see GET /dashboard/summary)"),
    open_only: bool = Query(default=False, description="Exclude closed, declined and cancelled orders"),
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = read_models.list_orders(
        page=page, workflow_state=workflow_state, date_status=date_status, plant_id=plant_id, customer=customer,
        source=source, requested_from=requested_from, requested_to=requested_to, at_risk=at_risk, q=q, sort=sort,
        stage=stage, open_only=open_only,
    )
    return envelope(rows, meta=meta)


@router.get("/{order_id}", summary="Order detail with items, pending decisions and available actions")
def get_order(order_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(read_models.get_order(order_id))


@router.get("/{order_id}/explanation", summary="Structured 'why this delivery date?' breakdown")
def get_explanation(order_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(read_models.get_date_explanation(order_id))


@router.get("/{order_id}/audit", summary="Full decision timeline: events, agent calls, human feedback")
def get_audit(order_id: str, page: Page = Depends(page_params), _p: Principal = Depends(READ)) -> dict[str, Any]:
    rows, meta = read_models.order_audit(order_id, page)
    return envelope(rows, meta=meta)


class DateDecision(BaseModel):
    note: str = Field(default="", max_length=2000)


class DateOverride(BaseModel):
    delivery_date: date
    reason: str = Field(..., min_length=5, max_length=2000)


class ReprocessRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)


def _legacy_call(fn, **kwargs) -> Any:
    try:
        return fn(**kwargs)
    except ValueError as ve:
        raise AppError(classify_legacy_value_error(ve), str(ve)) from ve


@router.post("/{order_id}/date-proposal/confirm", summary="Confirm the latest delivery date proposal")
def confirm_date(
    order_id: str,
    body: DateDecision,
    principal: Principal = Depends(PLAN),
    key: str | None = Depends(idempotency_key),
) -> dict[str, Any]:
    enforce_approval_limit(principal, read_models.order_value(order_id))

    def _do() -> Any:
        res = _legacy_call(confirm_order_date_proposal, order_id=order_id, decided_by=principal.audit_name, note=body.note)
        record_feedback(
            FeedbackRecord(agent="date", feedback_type="proposal_decision", entity_type="date_proposal",
                           entity_id=str(res.get("proposal_id")), order_id=order_id, agent_value="proposed",
                           human_value="confirmed", agreed=True, reason=body.note or None, actor=principal.audit_name)
        )
        return res

    return envelope(idempotent(key=key, principal=principal, route=f"confirm_date:{order_id}", payload=body.model_dump(), action=_do))


@router.post("/{order_id}/date-proposal/reject", summary="Reject the latest date proposal and trigger a re-plan")
def reject_date(
    order_id: str,
    body: DateDecision,
    principal: Principal = Depends(PLAN),
    key: str | None = Depends(idempotency_key),
) -> dict[str, Any]:
    if len(body.note.strip()) < 3:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A rejection note (>= 3 characters) is required.")

    def _do() -> Any:
        res = _legacy_call(reject_order_date_proposal, order_id=order_id, decided_by=principal.audit_name, note=body.note)
        record_feedback(
            FeedbackRecord(agent="date", feedback_type="proposal_decision", entity_type="date_proposal",
                           entity_id=str(res.get("proposal_id")), order_id=order_id, agent_value="proposed",
                           human_value="rejected", agreed=False, reason=body.note, actor=principal.audit_name)
        )
        return res

    return envelope(idempotent(key=key, principal=principal, route=f"reject_date:{order_id}", payload=body.model_dump(), action=_do))


@router.post("/{order_id}/date-proposal/override", summary="Confirm with a planner-chosen delivery date")
def override_date(
    order_id: str,
    body: DateOverride,
    principal: Principal = Depends(PLAN),
    key: str | None = Depends(idempotency_key),
) -> dict[str, Any]:
    enforce_approval_limit(principal, read_models.order_value(order_id))
    return envelope(
        idempotent(
            key=key, principal=principal, route=f"override_date:{order_id}", payload=body.model_dump(mode="json"),
            action=lambda: override_order_date(order_id=order_id, delivery_date=body.delivery_date,
                                               reason=body.reason, actor=principal.audit_name),
        )
    )


@router.post("/{order_id}/reprocess", summary="Re-run the agent pipeline for this order")
def reprocess(
    order_id: str,
    body: ReprocessRequest,
    principal: Principal = Depends(PLAN),
    key: str | None = Depends(idempotency_key),
) -> dict[str, Any]:
    return envelope(
        idempotent(key=key, principal=principal, route=f"reprocess:{order_id}", payload=body.model_dump(),
                   action=lambda: reprocess_order(order_id=order_id, actor=principal.audit_name, reason=body.reason))
    )
