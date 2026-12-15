"""Document Preparation agent API: generate, list, preview/download, approve, reject, issue."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from src.api_v1.deps import BUY, READ, idempotency_key, idempotent, page_params
from src.platform.auth import Principal, Role, require_roles
from src.platform.db import Page
from src.platform.errors import envelope

router = APIRouter(tags=["documents"])

# Reviewers: buyers sign off purchasing documents, sales sign off customer documents, planners both.
REVIEW = require_roles(Role.BUYER, Role.SALES, Role.PLANNER, Role.SENIOR_PLANNER)

DocType = Literal[
    "purchase_order", "goods_receipt_note", "debit_note", "rfq", "quote_comparison", "order_confirmation",
    "proforma_invoice", "tax_invoice", "packing_list", "order_pack",
]
DocStatus = Literal["draft", "approved", "issued", "rejected", "superseded"]


@router.post("/documents/purchase-orders/{po_id}", summary="Generate (or reuse) the purchase order PDF for review")
def generate_purchase_order(po_id: str, principal: Principal = Depends(BUY)) -> dict[str, Any]:
    from src.agents.documents.purchase_order import generate_purchase_order_document

    return envelope(generate_purchase_order_document(po_id, actor=principal.audit_name))


@router.post("/documents/goods-receipts/{grn_id}",
             summary="Generate (or reuse) the goods receipt note, plus the debit note when goods were rejected")
def generate_goods_receipt(grn_id: str, principal: Principal = Depends(BUY)) -> dict[str, Any]:
    from src.agents.documents.goods_receipt import generate_goods_receipt_documents

    return envelope(generate_goods_receipt_documents(grn_id, actor=principal.audit_name))


@router.get("/documents", summary="Generated documents, newest first")
def list_documents(
    page: Page = Depends(page_params),
    doc_type: DocType | None = None,
    status: DocStatus | None = None,
    entity_id: str | None = Query(default=None, description="e.g. a PO, GRN or RFQ id"),
    order_id: str | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    from src.agents.documents.store import list_documents as svc

    rows = svc(doc_type=doc_type, status=status, entity_id=entity_id, order_id=order_id,
               limit=page.limit, offset=page.offset)
    return envelope(rows, meta=page.meta(len(rows)))


@router.get("/documents/{document_id}", summary="Document metadata, consistency checks and (optionally) source facts")
def get_document(document_id: str, include_facts: bool = False, _p: Principal = Depends(READ)) -> dict[str, Any]:
    from src.agents.documents.store import get_document as svc

    return envelope(svc(document_id, with_facts=include_facts))


@router.get("/documents/{document_id}/file", summary="The document file (PDF), for preview or download",
            response_class=Response)
def get_document_file(document_id: str, download: bool = False, _p: Principal = Depends(READ)) -> Response:
    from src.agents.documents.store import get_document_file as svc

    content, mime, name = svc(document_id)
    disposition = "attachment" if download else "inline"
    return Response(content=content, media_type=mime, headers={"Content-Disposition": f'{disposition}; filename="{name}"'})


class ReviewNote(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class RejectReason(BaseModel):
    reason: str = Field(..., min_length=3, max_length=2000)


@router.post("/documents/{document_id}/approve", summary="Approve a draft (refused while blocking issues remain)")
def approve(document_id: str, body: ReviewNote, principal: Principal = Depends(REVIEW),
            key: str | None = Depends(idempotency_key)) -> dict[str, Any]:
    from src.agents.documents.store import approve_document

    return envelope(idempotent(key=key, principal=principal, route=f"doc_approve:{document_id}", payload=body.model_dump(),
                               action=lambda: approve_document(document_id, actor=principal.audit_name, note=body.note)))


@router.post("/documents/{document_id}/reject", summary="Reject a document with a reason")
def reject(document_id: str, body: RejectReason, principal: Principal = Depends(REVIEW)) -> dict[str, Any]:
    from src.agents.documents.store import reject_document

    return envelope(reject_document(document_id, actor=principal.audit_name, reason=body.reason))


@router.post("/documents/{document_id}/issue", summary="Mark an approved document as issued (sent or released)")
def issue(document_id: str, principal: Principal = Depends(REVIEW)) -> dict[str, Any]:
    from src.agents.documents.store import mark_issued

    return envelope(mark_issued(document_id, actor=principal.audit_name))
