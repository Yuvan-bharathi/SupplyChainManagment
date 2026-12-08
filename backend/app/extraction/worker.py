"""Bounded, idempotent PO extraction worker for Stage 3.4B."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading
from typing import Dict, Iterable, List, Optional, Protocol
import uuid

from app.extraction.extractor import (
    DocumentExtractor,
    DocumentQualityError,
    ExtractionResult,
    TransientExtractionError,
)
from app.storage.document_storage import (
    ChecksumMismatchError,
    DocumentNotFoundError,
    DocumentStorage,
    TenantPathViolationError,
)


TERMINAL_OR_PRESERVED_STATUSES = frozenset(
    {
        "EXTRACTED",
        "NEEDS_INFORMATION",
        "PENDING_REVIEW",
        "READY_FOR_VALIDATION",
        "COMPLETED",
        "FAILED",
    }
)


@dataclass(frozen=True)
class ExtractionJobMessage:
    document_id: str
    tenant_id: str
    plant_id: str
    object_key: str
    sha256: str
    attempt: int = 1
    correlation_id: Optional[str] = None


@dataclass(frozen=True)
class ExtractionRecord:
    extraction_id: str
    tenant_id: str
    document_id: str
    status: str
    attempt_no: int
    result: Optional[ExtractionResult] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class WorkerOutcome:
    document_id: str
    tenant_id: str
    status: str
    ack: bool
    requeue: bool
    duplicate_skipped: bool = False
    extraction_id: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None


class ExtractionStateStore(Protocol):
    def get_by_document(self, tenant_id: str, document_id: str) -> Optional[ExtractionRecord]: ...

    def save_record(self, record: ExtractionRecord) -> None: ...


class InMemoryExtractionStateStore:
    """Thread-safe in-memory state store for Stage 3.4B worker tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: Dict[tuple[str, str], ExtractionRecord] = {}

    def get_by_document(self, tenant_id: str, document_id: str) -> Optional[ExtractionRecord]:
        with self._lock:
            return self._records.get((tenant_id, document_id))

    def save_record(self, record: ExtractionRecord) -> None:
        with self._lock:
            self._records[(record.tenant_id, record.document_id)] = record


class PoExtractionWorker:
    """Processes PO extraction messages with bounded concurrency and idempotency."""

    def __init__(
        self,
        *,
        storage: DocumentStorage,
        extractor: DocumentExtractor,
        state_store: ExtractionStateStore,
        max_concurrency: int = 4,
        max_attempts: int = 5,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1.")
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1.")
        self.storage = storage
        self.extractor = extractor
        self.state_store = state_store
        self.max_concurrency = max_concurrency
        self.max_attempts = max_attempts
        self._claim_lock = threading.Lock()
        self._in_flight: set[tuple[str, str]] = set()

    def process_message(self, msg: ExtractionJobMessage) -> WorkerOutcome:
        key = (msg.tenant_id, msg.document_id)
        with self._claim_lock:
            existing = self.state_store.get_by_document(msg.tenant_id, msg.document_id)
            if existing is not None and existing.status in TERMINAL_OR_PRESERVED_STATUSES:
                return WorkerOutcome(
                    document_id=msg.document_id,
                    tenant_id=msg.tenant_id,
                    status=existing.status,
                    ack=True,
                    requeue=False,
                    duplicate_skipped=True,
                    extraction_id=existing.extraction_id,
                )
            if key in self._in_flight:
                return WorkerOutcome(
                    document_id=msg.document_id,
                    tenant_id=msg.tenant_id,
                    status="EXTRACTING",
                    ack=False,
                    requeue=True,
                    duplicate_skipped=True,
                )
            self._in_flight.add(key)

        extraction_id = f"EXT-{uuid.uuid4().hex[:10]}"
        try:
            self.state_store.save_record(
                ExtractionRecord(
                    extraction_id=extraction_id,
                    tenant_id=msg.tenant_id,
                    document_id=msg.document_id,
                    status="EXTRACTING",
                    attempt_no=msg.attempt,
                )
            )
            doc = self.storage.get(msg.tenant_id, msg.object_key, verify_sha256=msg.sha256)
            result = self.extractor.extract(
                doc.data,
                filename=doc.metadata.filename,
                content_type=doc.metadata.content_type,
                tenant_id=msg.tenant_id,
            )
            self.state_store.save_record(
                ExtractionRecord(
                    extraction_id=extraction_id,
                    tenant_id=msg.tenant_id,
                    document_id=msg.document_id,
                    status=result.status,
                    attempt_no=msg.attempt,
                    result=result,
                )
            )
            return WorkerOutcome(
                document_id=msg.document_id,
                tenant_id=msg.tenant_id,
                status=result.status,
                ack=True,
                requeue=False,
                extraction_id=extraction_id,
            )
        except TransientExtractionError as exc:
            retryable = msg.attempt < self.max_attempts
            next_status = "RETRY_PENDING" if retryable else "FAILED"
            self.state_store.save_record(
                ExtractionRecord(
                    extraction_id=extraction_id,
                    tenant_id=msg.tenant_id,
                    document_id=msg.document_id,
                    status=next_status,
                    attempt_no=msg.attempt,
                    error_code="TRANSIENT_EXTRACTION_ERROR",
                    error_message=str(exc),
                )
            )
            return WorkerOutcome(
                document_id=msg.document_id,
                tenant_id=msg.tenant_id,
                status=next_status,
                ack=not retryable,
                requeue=retryable,
                extraction_id=extraction_id,
                error_code="TRANSIENT_EXTRACTION_ERROR",
                error_message=str(exc),
            )
        except (
            DocumentQualityError,
            ChecksumMismatchError,
            DocumentNotFoundError,
            TenantPathViolationError,
        ) as exc:
            code = type(exc).__name__.upper()
            self.state_store.save_record(
                ExtractionRecord(
                    extraction_id=extraction_id,
                    tenant_id=msg.tenant_id,
                    document_id=msg.document_id,
                    status="FAILED",
                    attempt_no=msg.attempt,
                    error_code=code,
                    error_message=str(exc),
                )
            )
            return WorkerOutcome(
                document_id=msg.document_id,
                tenant_id=msg.tenant_id,
                status="FAILED",
                ack=True,
                requeue=False,
                extraction_id=extraction_id,
                error_code=code,
                error_message=str(exc),
            )
        finally:
            with self._claim_lock:
                self._in_flight.discard(key)

    def process_batch(self, messages: Iterable[ExtractionJobMessage]) -> List[WorkerOutcome]:
        msg_list = list(messages)
        if not msg_list:
            return []
        with ThreadPoolExecutor(max_workers=self.max_concurrency) as pool:
            return list(pool.map(self.process_message, msg_list))
