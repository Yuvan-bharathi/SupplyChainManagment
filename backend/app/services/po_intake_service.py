"""Local/in-memory PO Intake Service for Stage 3.5B.

Connects HTTP upload validation, SHA-256 deduplication, Idempotency-Key guards,
DocumentStorage, MessagePublisher, and PO document lifecycle transitions without
touching Neon or modifying the existing business orchestrator.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional
import uuid

from app.extraction.extractor import ExtractedField, ExtractionResult, LocalDocumentExtractor
from app.extraction.worker import (
    ExtractionJobMessage,
    ExtractionRecord,
    ExtractionStateStore,
    InMemoryExtractionStateStore,
    PoExtractionWorker,
)
from app.messaging.publisher import InMemoryMessagePublisher, MessagePublisher, PublishError
from app.middleware.context import HttpError, RequestContext, assert_plant_access
from app.services.po_intake_store import SqlitePoIntakeStore
from app.storage.document_storage import (
    DocumentStorage,
    InMemoryDocumentStorage,
    compute_sha256,
)


ALLOWED_EXTENSIONS = frozenset({"pdf", "xlsx", "xlsm", "csv", "json", "txt"})
ALLOWED_MIME_TYPES = frozenset(
    {
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel.sheet.macroenabled.12",
        "text/csv",
        "application/json",
        "text/plain",
        "application/octet-stream",
    }
)
DEFAULT_MAX_FILE_BYTES = 15 * 1024 * 1024


@dataclass
class PoDocumentRecord:
    document_id: str
    tenant_id: str
    plant_id: str
    intake_channel: str
    filename: str
    content_type: str
    size_bytes: int
    file_sha256: str
    object_key: str
    storage_uri: str
    status: str  # RECEIVED | STORED | QUEUED | EXTRACTING | EXTRACTED | NEEDS_INFORMATION | PENDING_REVIEW | READY_FOR_VALIDATION | FAILED
    created_by: str
    source_ref: Optional[str] = None
    correlation_id: Optional[str] = None
    outbox_status: str = "pending"
    pubsub_message_id: Optional[str] = None
    version: int = 1
    linked_order_id: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    corrections: List[Dict[str, Any]] = field(default_factory=list)


class PoIntakeService:
    """In-memory Stage 3.5B PO Intake service using cloud-neutral storage/messaging ports."""

    def __init__(
        self,
        *,
        storage: Optional[DocumentStorage] = None,
        publisher: Optional[MessagePublisher] = None,
        extraction_state_store: Optional[ExtractionStateStore] = None,
        db_path: Optional[str | Path] = None,
        topic: str = "po-extraction-requested",
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    ) -> None:
        self.storage: DocumentStorage = storage or InMemoryDocumentStorage()
        self.publisher: MessagePublisher = publisher or InMemoryMessagePublisher()
        self._sqlite: Optional[SqlitePoIntakeStore] = SqlitePoIntakeStore(db_path) if db_path else None
        self.extraction_state_store: ExtractionStateStore = (
            extraction_state_store
            if extraction_state_store is not None
            else (self._sqlite if self._sqlite is not None else InMemoryExtractionStateStore())
        )
        self.topic = topic
        self.max_file_bytes = max_file_bytes
        self._lock = threading.RLock()
        self._docs: Dict[tuple[str, str], PoDocumentRecord] = {}
        self._sha_index: Dict[tuple[str, str], str] = {}
        self._idempotency: Dict[tuple[str, str, str], tuple[str, Dict[str, Any]]] = {}
        self.outbox_events: List[Dict[str, Any]] = []
        self.handoff_events: List[Dict[str, Any]] = []
        if self._sqlite is not None:
            for row in self._sqlite.load_all_documents():
                doc = PoDocumentRecord(**row)
                self._docs[(doc.tenant_id, doc.document_id)] = doc
                self._sha_index[(doc.tenant_id, doc.file_sha256)] = doc.document_id
            self.outbox_events = self._sqlite.list_outbox_events()
            self.handoff_events = self._sqlite.load_handoff_events()

    @staticmethod
    def _to_dict(doc: PoDocumentRecord) -> Dict[str, Any]:
        return {
            "documentId": doc.document_id,
            "tenantId": doc.tenant_id,
            "plantId": doc.plant_id,
            "intakeChannel": doc.intake_channel,
            "filename": doc.filename,
            "contentType": doc.content_type,
            "sizeBytes": doc.size_bytes,
            "fileSha256": doc.file_sha256,
            "objectKey": doc.object_key,
            "storageUri": doc.storage_uri,
            "status": doc.status,
            "outboxStatus": doc.outbox_status,
            "pubsubMessageId": doc.pubsub_message_id,
            "sourceRef": doc.source_ref,
            "correlationId": doc.correlation_id,
            "version": doc.version,
            "linkedOrderId": doc.linked_order_id,
            "createdBy": doc.created_by,
            "createdAt": doc.created_at.isoformat(),
            "updatedAt": doc.updated_at.isoformat(),
        }

    def upload_po_document(
        self,
        *,
        filename: str,
        content_type: str,
        data: bytes,
        ctx: RequestContext,
        plant_id: Optional[str] = None,
        intake_channel: str = "upload",
        source_ref: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        target_plant = (plant_id or ctx.plant_id or "").strip()
        if not target_plant:
            raise HttpError(400, "PLANT_REQUIRED", "plant_id is required for PO intake.")
        assert_plant_access(ctx, target_plant, f"Plant {target_plant}")

        clean_name = (filename or "").strip()
        if not clean_name:
            raise HttpError(400, "INVALID_FILENAME", "Uploaded filename is required.")
        ext = clean_name.rsplit(".", 1)[-1].lower() if "." in clean_name else ""
        if ext not in ALLOWED_EXTENSIONS:
            raise HttpError(
                415,
                "UNSUPPORTED_FILE_TYPE",
                f"File extension '.{ext}' is not supported. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}.",
            )
        norm_mime = (content_type or "application/octet-stream").split(";")[0].strip().lower()
        if norm_mime not in ALLOWED_MIME_TYPES:
            raise HttpError(415, "UNSUPPORTED_MEDIA_TYPE", f"Content type '{norm_mime}' is not supported.")

        if not data:
            raise HttpError(400, "EMPTY_FILE", "Uploaded PO file cannot be empty.")
        if len(data) > self.max_file_bytes:
            raise HttpError(
                413,
                "FILE_TOO_LARGE",
                f"Uploaded PO file ({len(data)} bytes) exceeds max limit ({self.max_file_bytes} bytes).",
            )

        digest = compute_sha256(data)
        idem_key = (idempotency_key or "").strip()

        with self._lock:
            if idem_key:
                idem_lookup = self._idempotency.get((ctx.tenant_id, ctx.user_id, idem_key))
                if idem_lookup is None and self._sqlite is not None:
                    idem_lookup = self._sqlite.get_idempotency(ctx.tenant_id, ctx.user_id, idem_key)
                if idem_lookup is not None:
                    prev_hash, prev_resp = idem_lookup
                    if prev_hash != digest:
                        raise HttpError(
                            409,
                            "IDEMPOTENCY_KEY_CONFLICT",
                            f"Idempotency-Key '{idem_key}' was already used with a different file payload.",
                        )
                    return {**prev_resp, "idempotentReplay": True}

            existing_doc_id = self._sha_index.get((ctx.tenant_id, digest))
            if existing_doc_id is None and self._sqlite is not None:
                existing_doc_id = self._sqlite.find_document_by_sha(ctx.tenant_id, digest)
            if existing_doc_id is not None:
                raise HttpError(
                    409,
                    "DUPLICATE_PO_DOCUMENT",
                    f"Duplicate PO file detected for tenant '{ctx.tenant_id}' (existing documentId={existing_doc_id}).",
                    details={"existingDocumentId": existing_doc_id, "fileSha256": digest},
                )

            document_id = f"PODOC-{uuid.uuid4().hex[:12].upper()}"
            correlation_id = f"corr-{uuid.uuid4().hex[:10]}"

            meta = self.storage.put(
                ctx.tenant_id,
                document_id,
                clean_name,
                data,
                norm_mime,
                expected_sha256=digest,
            )

            doc = PoDocumentRecord(
                document_id=document_id,
                tenant_id=ctx.tenant_id,
                plant_id=target_plant,
                intake_channel=intake_channel,
                filename=meta.filename,
                content_type=meta.content_type,
                size_bytes=meta.size_bytes,
                file_sha256=meta.sha256,
                object_key=meta.object_key,
                storage_uri=meta.storage_uri,
                status="STORED",
                created_by=ctx.user_id,
                source_ref=source_ref,
                correlation_id=correlation_id,
            )

            outbox_event = {
                "event_id": len(self.outbox_events) + 1,
                "tenant_id": ctx.tenant_id,
                "plant_id": target_plant,
                "document_id": document_id,
                "object_key": meta.object_key,
                "sha256": meta.sha256,
                "correlation_id": correlation_id,
                "dedupe_key": f"po_extract:{ctx.tenant_id}:{document_id}",
                "status": "pending",
            }
            if self._sqlite is not None:
                self._sqlite.save_document(doc)
                outbox_event["event_id"] = self._sqlite.enqueue_outbox(outbox_event)
            self.outbox_events.append(outbox_event)

            try:
                pub_id = self.publisher.publish(
                    self.topic,
                    {
                        "document_id": document_id,
                        "tenant_id": ctx.tenant_id,
                        "plant_id": target_plant,
                        "object_key": meta.object_key,
                        "sha256": meta.sha256,
                        "attempt": 1,
                        "correlation_id": correlation_id,
                    },
                    attributes={
                        "tenant_id": ctx.tenant_id,
                        "document_id": document_id,
                        "correlation_id": correlation_id,
                    },
                )
                doc.status = "QUEUED"
                doc.outbox_status = "published"
                doc.pubsub_message_id = pub_id
                outbox_event["status"] = "published"
                outbox_event["pubsub_message_id"] = pub_id
                if self._sqlite is not None:
                    self._sqlite.update_outbox_publish_status(
                        outbox_event["dedupe_key"], status="published", pubsub_message_id=pub_id
                    )
            except PublishError as exc:
                # Outbox preserves the event for async retry; intake remains durable.
                doc.status = "STORED"
                doc.outbox_status = "pending"
                outbox_event["last_error"] = str(exc)
                if self._sqlite is not None:
                    self._sqlite.update_outbox_publish_status(
                        outbox_event["dedupe_key"], status="pending", last_error=str(exc)
                    )

            self._docs[(ctx.tenant_id, document_id)] = doc
            self._sha_index[(ctx.tenant_id, digest)] = document_id
            if self._sqlite is not None:
                self._sqlite.save_document(doc)

            resp = self._to_dict(doc)
            if idem_key:
                self._idempotency[(ctx.tenant_id, ctx.user_id, idem_key)] = (digest, dict(resp))
                if self._sqlite is not None:
                    self._sqlite.save_idempotency(ctx.tenant_id, ctx.user_id, idem_key, digest, dict(resp))
            return resp

    def list_documents(
        self,
        *,
        ctx: RequestContext,
        plant_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [d for (tid, _), d in self._docs.items() if tid == ctx.tenant_id]
            if plant_id and plant_id != "ALL":
                assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
                rows = [d for d in rows if d.plant_id == plant_id]
            elif ctx.allowed_plants:
                rows = [d for d in rows if d.plant_id in ctx.allowed_plants]
            if status and status != "ALL":
                st = status.strip().upper()
                rows = [d for d in rows if d.status.upper() == st]
            rows.sort(key=lambda d: d.created_at, reverse=True)
            return [self._to_dict(d) for d in rows]

    def _sync_doc_with_extraction(self, doc: PoDocumentRecord) -> Optional[ExtractionRecord]:
        ext_rec = self.extraction_state_store.get_by_document(doc.tenant_id, doc.document_id)
        if ext_rec is not None and doc.status in {"RECEIVED", "STORED", "QUEUED", "EXTRACTING"}:
            if ext_rec.status in {"EXTRACTED", "NEEDS_INFORMATION", "PENDING_REVIEW", "READY_FOR_VALIDATION", "FAILED"}:
                doc.status = ext_rec.status
                doc.updated_at = datetime.now(timezone.utc)
                if self._sqlite is not None:
                    self._sqlite.save_document(doc)
        return ext_rec

    def get_document(self, document_id: str, ctx: RequestContext) -> Dict[str, Any]:
        with self._lock:
            doc = self._docs.get((ctx.tenant_id, document_id))
            if doc is None:
                raise HttpError(404, "PO_DOCUMENT_NOT_FOUND", f"PO document '{document_id}' not found.")
            assert_plant_access(ctx, doc.plant_id, f"Plant {doc.plant_id}")
            ext_rec = self._sync_doc_with_extraction(doc)
            out = self._to_dict(doc)
            if ext_rec is not None:
                out["extractionStatus"] = ext_rec.status
                out["extractionId"] = ext_rec.extraction_id
                out["attemptNo"] = ext_rec.attempt_no
                if ext_rec.result is not None:
                    out["missingFields"] = list(ext_rec.result.missing_fields)
                    out["lowConfidenceFields"] = list(ext_rec.result.low_confidence_fields)
                    out["overallConfidence"] = ext_rec.result.overall_confidence
            return out

    def get_extraction_detail(self, document_id: str, ctx: RequestContext) -> Dict[str, Any]:
        with self._lock:
            doc = self._docs.get((ctx.tenant_id, document_id))
            if doc is None:
                raise HttpError(404, "PO_DOCUMENT_NOT_FOUND", f"PO document '{document_id}' not found.")
            assert_plant_access(ctx, doc.plant_id, f"Plant {doc.plant_id}")
            rec = self.extraction_state_store.get_by_document(ctx.tenant_id, document_id)
            if rec is None:
                return {
                    "documentId": document_id,
                    "status": doc.status,
                    "fields": [],
                    "missingFields": [],
                    "lowConfidenceFields": [],
                }
            res = rec.result
            return {
                "documentId": document_id,
                "extractionId": rec.extraction_id,
                "status": rec.status,
                "attemptNo": rec.attempt_no,
                "overallConfidence": res.overall_confidence if res else None,
                "missingFields": list(res.missing_fields) if res else [],
                "lowConfidenceFields": list(res.low_confidence_fields) if res else [],
                "fields": [
                    {
                        "fieldPath": f.field_path,
                        "value": f.value,
                        "confidence": f.confidence,
                        "pageNumber": f.page_number,
                        "sourceSnippet": f.source_snippet,
                    }
                    for f in (res.fields if res else [])
                ],
                "errorCode": rec.error_code,
                "errorMessage": rec.error_message,
            }

    def apply_corrections(
        self,
        document_id: str,
        corrections: Dict[str, Any],
        ctx: RequestContext,
        expected_version: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not corrections:
            raise HttpError(400, "INVALID_CORRECTIONS", "At least one corrected field is required.")
        with self._lock:
            doc = self._docs.get((ctx.tenant_id, document_id))
            if doc is None:
                raise HttpError(404, "PO_DOCUMENT_NOT_FOUND", f"PO document '{document_id}' not found.")
            assert_plant_access(ctx, doc.plant_id, f"Plant {doc.plant_id}")
            if expected_version is not None and doc.version != expected_version:
                raise HttpError(
                    409,
                    "VERSION_CONFLICT",
                    f"Expected version v{expected_version}, active version is v{doc.version}.",
                )

            rec = self.extraction_state_store.get_by_document(ctx.tenant_id, document_id)
            existing_fields: Dict[str, ExtractedField] = {}
            if rec and rec.result:
                for f in rec.result.fields:
                    existing_fields[f.field_path] = f

            now = datetime.now(timezone.utc)
            for path, val in corrections.items():
                existing_fields[path] = ExtractedField(
                    field_path=path,
                    value=val,
                    confidence=1.0,
                    page_number=1,
                    source_snippet="human_correction",
                )
                doc.corrections.append(
                    {
                        "fieldPath": path,
                        "correctedValue": val,
                        "correctedBy": ctx.user_id,
                        "correctedAt": now.isoformat(),
                    }
                )

            required = ("header.po_number", "header.customer_name", "items[0].product", "items[0].quantity")
            missing = [r for r in required if r not in existing_fields or existing_fields[r].value in (None, "", 0)]
            next_status = "NEEDS_INFORMATION" if missing else "READY_FOR_VALIDATION"

            new_result = ExtractionResult(
                provider=rec.result.provider if rec and rec.result else "human_review",
                provider_version=rec.result.provider_version if rec and rec.result else "1.0",
                status=next_status,
                overall_confidence=1.0 if not missing else 0.85,
                fields=list(existing_fields.values()),
                missing_fields=missing,
                low_confidence_fields=[],
                raw_text=rec.result.raw_text if rec and rec.result else "",
                page_count=rec.result.page_count if rec and rec.result else 1,
            )
            self.extraction_state_store.save_record(
                ExtractionRecord(
                    extraction_id=rec.extraction_id if rec else f"EXT-{uuid.uuid4().hex[:10]}",
                    tenant_id=ctx.tenant_id,
                    document_id=document_id,
                    status=next_status,
                    attempt_no=rec.attempt_no if rec else 1,
                    result=new_result,
                )
            )
            doc.status = next_status
            doc.version += 1
            doc.updated_at = now
            if self._sqlite is not None:
                self._sqlite.save_document(doc)
            return self.get_document(document_id, ctx)

    def handoff_to_customer_order(
        self,
        document_id: str,
        platform_service: Any,
        ctx: RequestContext,
        *,
        expected_version: Optional[int] = None,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            doc = self._docs.get((ctx.tenant_id, document_id))
            if doc is None:
                raise HttpError(404, "PO_DOCUMENT_NOT_FOUND", f"PO document '{document_id}' not found.")
            assert_plant_access(ctx, doc.plant_id, f"Plant {doc.plant_id}")
            ext_rec = self._sync_doc_with_extraction(doc)

            if doc.linked_order_id or doc.status == "ORDER_CREATED":
                raise HttpError(
                    409,
                    "PO_ALREADY_HANDED_OFF",
                    f"PO document '{document_id}' is already linked to order '{doc.linked_order_id}'.",
                )
            if expected_version is not None and doc.version != expected_version:
                raise HttpError(
                    409,
                    "VERSION_CONFLICT",
                    f"Expected version v{expected_version}, active version is v{doc.version}.",
                )
            if doc.status not in {"EXTRACTED", "READY_FOR_VALIDATION"}:
                raise HttpError(
                    409,
                    "PO_NOT_READY_FOR_HANDOFF",
                    f"Document status '{doc.status}' is not ready for customer order handoff.",
                )

            field_map: Dict[str, Any] = {}
            if ext_rec and ext_rec.result:
                for f in ext_rec.result.fields:
                    field_map[f.field_path] = f.value
            ov = dict(overrides or {})

            raw_product = str(ov.get("productId") or field_map.get("items[0].product") or "PRD-001").strip()
            product_id = raw_product if raw_product.startswith("PRD-") else "PRD-001"
            order_payload: Dict[str, Any] = {
                "plantId": ov.get("plantId") or doc.plant_id,
                "customerId": ov.get("customerId") or "CUS-0001",
                "customerPoNo": str(ov.get("customerPoNo") or field_map.get("header.po_number") or doc.document_id),
                "productId": product_id,
                "quantity": ov.get("quantity") if ov.get("quantity") is not None else field_map.get("items[0].quantity", 1),
                "requestedDate": ov.get("requestedDate") or field_map.get("header.requested_date") or "2026-12-28",
                "shipTo": ov.get("shipTo") or field_map.get("header.ship_to") or "",
                "idempotencyKey": f"po-handoff:{ctx.tenant_id}:{document_id}",
            }

            order_summary = platform_service.create_order(order_payload, ctx)
            now = datetime.now(timezone.utc)
            doc.status = "ORDER_CREATED"
            doc.linked_order_id = order_summary["id"]
            doc.version += 1
            doc.updated_at = now

            handoff_event = {
                "eventId": f"POHO-{uuid.uuid4().hex[:10].upper()}",
                "eventType": "ORDER_CREATED_FROM_PO",
                "tenantId": ctx.tenant_id,
                "plantId": doc.plant_id,
                "documentId": document_id,
                "orderId": order_summary["id"],
                "customerPoNo": order_payload["customerPoNo"],
                "correlationId": doc.correlation_id,
                "createdBy": ctx.user_id,
                "createdAt": now.isoformat(),
            }
            self.handoff_events.append(handoff_event)
            if self._sqlite is not None:
                self._sqlite.save_document(doc)
                self._sqlite.save_handoff_event(handoff_event)
            return {
                "document": self.get_document(document_id, ctx),
                "order": order_summary,
                "handoffEvent": handoff_event,
            }

    def mark_outbox_completed(self, tenant_id: str, document_id: str) -> None:
        with self._lock:
            if self._sqlite is not None:
                self._sqlite.complete_outbox_by_document(tenant_id, document_id)
                self.outbox_events = self._sqlite.list_outbox_events()
            else:
                for ev in self.outbox_events:
                    if ev.get("tenant_id") == tenant_id and ev.get("document_id") == document_id:
                        ev["status"] = "completed"

    def process_pending_outbox(
        self,
        *,
        worker_id: str = "po-outbox-worker",
        max_jobs: int = 1,
        max_concurrency: int = 1,
    ) -> List[Dict[str, Any]]:
        """Atomically claims pending/published outbox jobs sequentially (1 at a time by default)."""
        if self._sqlite is None:
            return []
        jobs = self._sqlite.claim_pending_outbox_jobs(worker_id, limit=max(1, min(max_jobs, max_concurrency)))
        if not jobs:
            return []
        worker = PoExtractionWorker(
            storage=self.storage,
            state_store=self.extraction_state_store,
            extractor=LocalDocumentExtractor(),
            max_concurrency=max_concurrency,
        )
        messages = [
            ExtractionJobMessage(
                document_id=j["document_id"],
                tenant_id=j["tenant_id"],
                plant_id=j["plant_id"],
                object_key=j["object_key"],
                sha256=j["sha256"],
                attempt=int(j["attempts"]),
                correlation_id=j.get("correlation_id") or f"corr-{j['document_id']}",
            )
            for j in jobs
        ]
        outcomes = worker.process_batch(messages)
        results: List[Dict[str, Any]] = []
        with self._lock:
            for job, outcome in zip(jobs, outcomes):
                if outcome.ack:
                    self._sqlite.complete_outbox_job(int(job["event_id"]))
                else:
                    self._sqlite.fail_outbox_job(
                        int(job["event_id"]),
                        outcome.error_message or outcome.error_code or "Extraction failed",
                    )
                doc = self._docs.get((job["tenant_id"], job["document_id"]))
                if doc is not None:
                    self._sync_doc_with_extraction(doc)
                results.append(
                    {
                        "eventId": job["event_id"],
                        "documentId": outcome.document_id,
                        "tenantId": outcome.tenant_id,
                        "status": outcome.status,
                        "ack": outcome.ack,
                        "attempts": job["attempts"],
                    }
                )
            self.outbox_events = self._sqlite.list_outbox_events()
        return results
