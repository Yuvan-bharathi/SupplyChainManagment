"""Local/in-memory PO Intake API routes (Stage 3.5B)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.extraction import ExtractionJobMessage, LocalDocumentExtractor, PoExtractionWorker
from app.middleware.context import assert_permission, resolve_request_context
from app.services.po_intake_service import PoIntakeService


router = APIRouter(prefix="/api/v1/po-intake", tags=["po-intake"])


class PoCorrectionRequest(BaseModel):
    corrections: Dict[str, Any] = Field(default_factory=dict)
    expectedVersion: Optional[int] = None


class PoHandoffRequest(BaseModel):
    expectedVersion: Optional[int] = None
    overrides: Dict[str, Any] = Field(default_factory=dict)


def _ok(data: Any) -> Dict[str, Any]:
    return {"ok": True, "data": data}


def _get_service(request: Request) -> PoIntakeService:
    svc = getattr(request.app.state, "po_intake_service", None)
    if svc is None:
        svc = PoIntakeService()
        request.app.state.po_intake_service = svc
    return svc


@router.post("/upload", status_code=202)
async def upload_po_document(
    request: Request,
    file: UploadFile = File(...),
    plant_id: Optional[str] = Form(default=None),
    source_ref: Optional[str] = Form(default=None),
) -> JSONResponse:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, "order.create")
    data = await file.read()
    idem_key = request.headers.get("Idempotency-Key")
    svc = _get_service(request)
    created = svc.upload_po_document(
        filename=file.filename or "",
        content_type=file.content_type or "application/octet-stream",
        data=data,
        ctx=ctx,
        plant_id=plant_id,
        intake_channel="upload",
        source_ref=source_ref,
        idempotency_key=idem_key,
    )
    return JSONResponse(status_code=202, content=_ok(created))


@router.get("/documents")
def list_po_documents(
    request: Request,
    plant_id: Optional[str] = None,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, "order.view")
    svc = _get_service(request)
    items = svc.list_documents(ctx=ctx, plant_id=plant_id, status=status)
    return _ok({"items": items})


@router.get("/documents/{document_id}")
def get_po_document(document_id: str, request: Request) -> Dict[str, Any]:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, "order.view")
    svc = _get_service(request)
    return _ok(svc.get_document(document_id, ctx))


@router.get("/documents/{document_id}/extraction")
def get_po_extraction_detail(document_id: str, request: Request) -> Dict[str, Any]:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, "order.view")
    svc = _get_service(request)
    return _ok(svc.get_extraction_detail(document_id, ctx))


@router.post("/documents/{document_id}/corrections")
def apply_po_corrections(
    document_id: str,
    body: PoCorrectionRequest,
    request: Request,
) -> Dict[str, Any]:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, "order.create")
    svc = _get_service(request)
    updated = svc.apply_corrections(
        document_id,
        body.corrections,
        ctx,
        expected_version=body.expectedVersion,
    )
    return _ok(updated)


@router.post("/documents/{document_id}/handoff", status_code=201)
def handoff_po_document(
    document_id: str,
    body: PoHandoffRequest,
    request: Request,
) -> JSONResponse:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, "order.create")
    svc = _get_service(request)
    result = svc.handoff_to_customer_order(
        document_id,
        request.app.state.service,
        ctx,
        expected_version=body.expectedVersion,
        overrides=body.overrides,
    )
    return JSONResponse(status_code=201, content=_ok(result))


@router.post("/documents/{document_id}/extract")
def run_po_extraction_worker(document_id: str, request: Request) -> Dict[str, Any]:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, "order.create")
    svc = _get_service(request)
    doc = svc.get_document(document_id, ctx)
    worker = PoExtractionWorker(
        storage=svc.storage,
        state_store=svc.extraction_state_store,
        extractor=LocalDocumentExtractor(),
    )
    msg = ExtractionJobMessage(
        document_id=doc["documentId"],
        tenant_id=doc["tenantId"],
        plant_id=doc["plantId"],
        object_key=doc["objectKey"],
        sha256=doc["fileSha256"],
        correlation_id=doc.get("correlationId") or f"corr-{doc['documentId']}",
    )
    outcome = worker.process_message(msg)
    if outcome.ack:
        svc.mark_outbox_completed(ctx.tenant_id, document_id)
    return _ok(svc.get_extraction_detail(document_id, ctx))


@router.post("/outbox/process")
def process_po_outbox(request: Request) -> Dict[str, Any]:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, "order.create")
    svc = _get_service(request)
    processed = svc.process_pending_outbox()
    return _ok({"processed": [p for p in processed if p.get("tenantId") == ctx.tenant_id]})
