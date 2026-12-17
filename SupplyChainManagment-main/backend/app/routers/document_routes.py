from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.middleware.context import assert_permission
from app.routers.read_routes import ScopedDeps, get_scoped_deps
from app.services import document_agent_service as doc_svc

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


class GenerateDocumentRequest(BaseModel):
    docType: str = Field(..., min_length=2)
    entityId: str = Field(..., min_length=1)
    orderId: Optional[str] = None
    extraFacts: Optional[Dict[str, Any]] = None


class ReviewNoteRequest(BaseModel):
    note: Optional[str] = Field(default=None, max_length=2000)


class RejectDocumentRequest(BaseModel):
    reason: str = Field(..., min_length=2, max_length=2000)


@router.post("/generate", status_code=201)
async def generate_document(payload: GenerateDocumentRequest, request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    actor = f"{deps.ctx.user_id} ({deps.ctx.role})"
    created = doc_svc.generate_document(
        store=deps.service.store,
        doc_type=payload.docType,
        entity_id=payload.entityId,
        tenant_id=deps.ctx.tenant_id,
        actor=actor,
        order_id=payload.orderId,
        extra_facts=payload.extraFacts,
    )
    if payload.docType == "goods_receipt_note" and float((created.get("facts") or {}).get("rejectedQty") or 0) > 0:
        debit_doc = doc_svc.generate_document(
            store=deps.service.store,
            doc_type="debit_note",
            entity_id=payload.entityId,
            tenant_id=deps.ctx.tenant_id,
            actor=actor,
            order_id=payload.orderId,
            extra_facts=payload.extraFacts,
        )
        return JSONResponse(status_code=201, content={"ok": True, "data": created, "companionDocument": debit_doc})
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.get("")
async def list_documents(
    doc_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    entity_id: Optional[str] = Query(default=None),
    order_id: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "platform.dashboard.view")
    items = doc_svc.list_documents(
        tenant_id=deps.ctx.tenant_id,
        doc_type=doc_type,
        status=status,
        entity_id=entity_id,
        order_id=order_id,
    )
    return {"ok": True, "data": items}


@router.get("/{document_id}")
async def get_document(
    document_id: str,
    include_facts: bool = Query(default=False),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "platform.dashboard.view")
    doc = doc_svc.get_document(deps.ctx.tenant_id, document_id, include_facts=include_facts)
    return {"ok": True, "data": doc}


@router.get("/{document_id}/file")
async def get_document_file(
    document_id: str,
    download: bool = Query(default=False),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "platform.dashboard.view")
    content, mime, filename = doc_svc.get_document_file(deps.ctx.tenant_id, document_id)
    disposition = "attachment" if download else "inline"
    return Response(
        content=content,
        media_type=mime,
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )


@router.post("/{document_id}/approve")
async def approve_document(
    document_id: str,
    payload: ReviewNoteRequest,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "platform.dashboard.view")
    actor = f"{deps.ctx.user_id} ({deps.ctx.role})"
    updated = doc_svc._transition_document(deps.ctx.tenant_id, document_id, "approved", actor, payload.note)
    return {"ok": True, "data": updated}


@router.post("/{document_id}/reject")
async def reject_document(
    document_id: str,
    payload: RejectDocumentRequest,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "platform.dashboard.view")
    actor = f"{deps.ctx.user_id} ({deps.ctx.role})"
    updated = doc_svc._transition_document(deps.ctx.tenant_id, document_id, "rejected", actor, payload.reason)
    return {"ok": True, "data": updated}


@router.post("/{document_id}/issue")
async def issue_document(
    document_id: str,
    payload: ReviewNoteRequest,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "platform.dashboard.view")
    actor = f"{deps.ctx.user_id} ({deps.ctx.role})"
    updated = doc_svc._transition_document(deps.ctx.tenant_id, document_id, "issued", actor, payload.note)
    return {"ok": True, "data": updated}
