"""Human-in-the-loop workflows for the downstream agents: drafts, change requests, quotes, supplier updates."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from src.api_v1.deps import BUY, PLAN, READ, SELL, idempotency_key, idempotent, page_params
from src.data.backend import is_hybrid
from src.platform.auth import Principal
from src.platform.db import Page, fetch_one, paginate
from src.platform.errors import AppError, ErrorCode, envelope

router = APIRouter(tags=["workflows"])


# ----------------------------------------------------------------------------- drafts


@router.get("/drafts", summary="Customer/supplier email drafts awaiting review")
def list_drafts(
    page: Page = Depends(page_params),
    status: Literal["pending_review", "approved", "sent", "rejected", "failed"] = "pending_review",
    audience: Literal["customer", "supplier"] | None = None,
    order_id: str | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    if is_hybrid():
        from src.data import views_hybrid
        from src.data.factory import get_doc_store

        drafts = [{k: d.get(k) for k in ("draft_id", "kind", "audience", "order_id", "related_id", "to_address", "subject",
                                         "generator", "status", "created_at")}
                  for d in get_doc_store("communication_drafts").by_index("status", status)
                  if (audience is None or d.get("audience") == audience) and (order_id is None or d.get("order_id") == order_id)]
        rows, meta = views_hybrid.paginate_rows(drafts, page)
        return envelope(rows, meta=meta)
    clauses, params = ["status = %s"], [status]
    if audience:
        clauses.append("audience = %s")
        params.append(audience)
    if order_id:
        clauses.append("order_id = %s")
        params.append(order_id)
    rows, meta = paginate(
        "SELECT draft_id, kind, audience, order_id, related_id, to_address, subject, generator, status, created_at "
        f"FROM scm.communication_drafts WHERE {' AND '.join(clauses)} ORDER BY created_at ASC",
        params, page,
    )
    return envelope(rows, meta=meta)


@router.get("/drafts/{draft_id}", summary="Draft with body and the grounded facts it was built from")
def get_draft(draft_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    if is_hybrid():
        from src.data.factory import get_doc_store

        d = get_doc_store("communication_drafts").get(draft_id)
    else:
        d = fetch_one("SELECT * FROM scm.communication_drafts WHERE draft_id = %s;", (draft_id,))
    if not d:
        raise AppError(ErrorCode.NOT_FOUND, f"Draft '{draft_id}' not found.")
    return envelope(d)


class SendDraft(BaseModel):
    subject: str | None = Field(default=None, max_length=200, description="Optional edited subject")
    body: str | None = Field(default=None, max_length=10000, description="Optional edited body")


@router.post("/drafts/{draft_id}/send", summary="Approve (optionally edit) and send a draft")
def send(draft_id: str, body: SendDraft, principal: Principal = Depends(SELL), key: str | None = Depends(idempotency_key)) -> dict[str, Any]:
    from src.agents.communications.agent import send_draft

    return envelope(idempotent(key=key, principal=principal, route=f"send_draft:{draft_id}", payload=body.model_dump(),
                               action=lambda: send_draft(draft_id=draft_id, actor=principal.audit_name,
                                                         subject=body.subject, body=body.body)))


class Reason(BaseModel):
    reason: str = Field(..., min_length=3, max_length=2000)


@router.post("/drafts/{draft_id}/reject", summary="Reject a draft (feedback is recorded)")
def reject(draft_id: str, body: Reason, principal: Principal = Depends(SELL)) -> dict[str, Any]:
    from src.agents.communications.agent import reject_draft

    return envelope(reject_draft(draft_id=draft_id, actor=principal.audit_name, reason=body.reason))


class DraftRequest(BaseModel):
    kind: Literal["order_acknowledgement", "delivery_promise"]


@router.post("/orders/{order_id}/drafts", summary="Generate a customer email draft for an order on demand")
def request_draft(order_id: str, body: DraftRequest, _p: Principal = Depends(SELL)) -> dict[str, Any]:
    from src.agents.communications import agent as comms

    fn = comms.draft_order_acknowledgement if body.kind == "order_acknowledgement" else comms.draft_delivery_promise
    return envelope(fn(order_id))


# ----------------------------------------------------------------------------- order changes


@router.get("/order-changes", summary="Amendment / cancellation requests")
def list_changes(
    page: Page = Depends(page_params),
    status: Literal["pending_review", "approved", "applied", "rejected", "unmatched", "failed"] = "pending_review",
    order_id: str | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    if is_hybrid():
        from src.data import order_changes_hybrid, views_hybrid

        rows, meta = views_hybrid.paginate_rows(order_changes_hybrid.list_changes(status, order_id), page)
        return envelope(rows, meta=meta)
    clauses, params = ["status = %s"], [status]
    if order_id:
        clauses.append("order_id = %s")
        params.append(order_id)
    rows, meta = paginate(
        f"SELECT * FROM scm.order_change_requests WHERE {' AND '.join(clauses)} ORDER BY created_at ASC", params, page
    )
    return envelope(rows, meta=meta)


class ChangeCreate(BaseModel):
    change_text: str = Field(..., min_length=5, max_length=5000, description="What the customer asked to change")
    subject: str = Field(default="Order change request", max_length=300)


@router.post("/orders/{order_id}/changes", summary="Log a change request received by phone/portal (agent extracts it)")
def create_change(order_id: str, body: ChangeCreate, principal: Principal = Depends(PLAN)) -> dict[str, Any]:
    from src.agents.order_changes.detector import detect_change_intent
    from src.agents.order_changes.service import create_change_request

    intent = detect_change_intent(body.subject, body.change_text)
    if not intent.is_change:
        intent.is_change, intent.change_type, intent.confidence = True, intent.change_type or "other", 0.5
    req = create_change_request(email_message_id=None, sender=principal.subject, subject=body.subject,
                                body=body.change_text, source="ui", intent=intent, order_id=order_id,
                                actor=principal.audit_name)
    return envelope(req)


class ChangeDecision(BaseModel):
    decision: Literal["apply", "reject"]
    note: str = Field(default="", max_length=2000)


@router.post("/order-changes/{change_id}/decision", summary="Apply or reject a change request")
def decide_change(change_id: str, body: ChangeDecision, principal: Principal = Depends(PLAN),
                  key: str | None = Depends(idempotency_key)) -> dict[str, Any]:
    from src.agents.order_changes.service import decide_change as svc

    return envelope(idempotent(key=key, principal=principal, route=f"change:{change_id}", payload=body.model_dump(),
                               action=lambda: svc(change_id=change_id, approve=body.decision == "apply",
                                                  actor=principal.audit_name, note=body.note)))


class AssignOrder(BaseModel):
    order_id: str = Field(..., min_length=1)


@router.post("/order-changes/{change_id}/assign", summary="Point an unmatched change request at an order")
def assign(change_id: str, body: AssignOrder, principal: Principal = Depends(PLAN)) -> dict[str, Any]:
    from src.agents.order_changes.service import assign_order

    return envelope(assign_order(change_id=change_id, order_id=body.order_id, actor=principal.audit_name))


# ----------------------------------------------------------------------------- quotes


class QuoteLine(BaseModel):
    product_id: str
    quantity: float = Field(..., gt=0)


class QuoteRequest(BaseModel):
    plant_id: str | None = None
    lines: list[QuoteLine] | None = Field(default=None, description="Override when the enquiry is vague")


@router.post("/enquiries/{enquiry_id}/quote", summary="Draft a quote (price, availability, P80 lead time)")
def create_quote(enquiry_id: int, body: QuoteRequest, principal: Principal = Depends(SELL)) -> dict[str, Any]:
    from src.agents.quotes.service import build_quote_for_enquiry

    lines = [ln.model_dump() for ln in body.lines] if body.lines else None
    return envelope(build_quote_for_enquiry(enquiry_id, actor=principal.audit_name, plant_id=body.plant_id, lines_override=lines))


@router.get("/quotes/{quote_id}", summary="Quote detail with per-line evidence")
def get_quote(quote_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    from src.agents.quotes.service import get_quote as svc

    return envelope(svc(quote_id))


class QuoteApproval(BaseModel):
    line_prices: dict[str, float] | None = Field(default=None, description="product_id -> unit price override")


@router.post("/quotes/{quote_id}/approve", summary="Approve a quote and create the customer email draft")
def approve_quote(quote_id: str, body: QuoteApproval, principal: Principal = Depends(SELL),
                  key: str | None = Depends(idempotency_key)) -> dict[str, Any]:
    from src.agents.quotes.service import approve_quote as svc

    return envelope(idempotent(key=key, principal=principal, route=f"quote:{quote_id}", payload=body.model_dump(),
                               action=lambda: svc(quote_id=quote_id, actor=principal.audit_name, line_prices=body.line_prices)))


# ----------------------------------------------------------------------------- supplier updates


@router.get("/supplier-updates", summary="Parsed supplier replies (quotes, ETA changes, delays)")
def list_supplier_updates(
    page: Page = Depends(page_params),
    status: Literal["pending_review", "applied", "rejected"] = "pending_review",
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    if is_hybrid():
        from src.data import views_hybrid
        from src.data.factory import get_doc_store

        rows, meta = views_hybrid.paginate_rows(get_doc_store("supplier_updates").by_index("status", status), page)
        return envelope(rows, meta=meta)
    rows, meta = paginate("SELECT * FROM scm.supplier_updates WHERE status = %s ORDER BY created_at ASC", [status], page)
    return envelope(rows, meta=meta)


class SupplierDecision(BaseModel):
    decision: Literal["apply", "reject"]


@router.post("/supplier-updates/{update_id}/decision", summary="Apply (re-check affected orders) or reject")
def decide_supplier(update_id: str, body: SupplierDecision, principal: Principal = Depends(BUY)) -> dict[str, Any]:
    from src.agents.suppliers.agent import decide_supplier_update

    return envelope(decide_supplier_update(update_id=update_id, apply=body.decision == "apply", actor=principal.audit_name))


class FollowupRequest(BaseModel):
    within_days: int = Field(default=7, ge=1, le=60)


@router.post("/supplier-followups", summary="Draft follow-ups for open PO lines due soon without confirmation")
def followups(body: FollowupRequest, _p: Principal = Depends(BUY)) -> dict[str, Any]:
    from src.agents.suppliers.agent import draft_po_followups

    return envelope(draft_po_followups(within_days=body.within_days))
