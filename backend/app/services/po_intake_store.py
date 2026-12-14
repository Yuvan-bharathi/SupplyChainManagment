"""Durable SQLite persistence for Stage 3.5B PO intake, extraction state, and outbox."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any, Dict, List, Optional

from app.extraction.extractor import ExtractedField, ExtractionResult
from app.extraction.worker import ExtractionRecord, ExtractionStateStore


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt is not None else None


def _parse_dt(raw: Optional[str]) -> datetime:
    if not raw:
        return _utc_now()
    dt = datetime.fromisoformat(raw)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _serialize_result(res: Optional[ExtractionResult]) -> Optional[str]:
    if res is None:
        return None
    return json.dumps(
        {
            "provider": res.provider,
            "provider_version": res.provider_version,
            "status": res.status,
            "overall_confidence": res.overall_confidence,
            "missing_fields": list(res.missing_fields),
            "low_confidence_fields": list(res.low_confidence_fields),
            "raw_text": res.raw_text,
            "page_count": res.page_count,
            "fields": [
                {
                    "field_path": f.field_path,
                    "value": f.value,
                    "confidence": f.confidence,
                    "page_number": f.page_number,
                    "source_snippet": f.source_snippet,
                }
                for f in res.fields
            ],
        }
    )


def _deserialize_result(raw: Optional[str]) -> Optional[ExtractionResult]:
    if not raw:
        return None
    data = json.loads(raw)
    return ExtractionResult(
        provider=data["provider"],
        provider_version=data["provider_version"],
        status=data["status"],
        overall_confidence=float(data["overall_confidence"]),
        fields=[
            ExtractedField(
                field_path=f["field_path"],
                value=f["value"],
                confidence=float(f["confidence"]),
                page_number=int(f.get("page_number", 1)),
                source_snippet=str(f.get("source_snippet", "")),
            )
            for f in data.get("fields", [])
        ],
        missing_fields=list(data.get("missing_fields", [])),
        low_confidence_fields=list(data.get("low_confidence_fields", [])),
        raw_text=str(data.get("raw_text", "")),
        page_count=int(data.get("page_count", 1)),
    )


class SqlitePoIntakeStore(ExtractionStateStore):
    """Thread-safe SQLite store for PO documents, extractions, outbox jobs, and idempotency."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS po_documents (
                    tenant_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    plant_id TEXT NOT NULL,
                    intake_channel TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    object_key TEXT NOT NULL,
                    storage_uri TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    source_ref TEXT,
                    correlation_id TEXT,
                    outbox_status TEXT NOT NULL,
                    pubsub_message_id TEXT,
                    version INTEGER NOT NULL,
                    linked_order_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    corrections_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (tenant_id, document_id),
                    UNIQUE (tenant_id, file_sha256)
                );

                CREATE TABLE IF NOT EXISTS po_intake_idempotency (
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    idem_key TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, user_id, idem_key)
                );

                CREATE TABLE IF NOT EXISTS po_extractions (
                    tenant_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    extraction_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempt_no INTEGER NOT NULL,
                    result_json TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, document_id)
                );

                CREATE TABLE IF NOT EXISTS po_extraction_outbox (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    plant_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    object_key TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    correlation_id TEXT,
                    dedupe_key TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 5,
                    claimed_by TEXT,
                    claimed_at TEXT,
                    next_retry_at TEXT,
                    pubsub_message_id TEXT,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS po_handoff_events (
                    event_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    plant_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def get_by_document(self, tenant_id: str, document_id: str) -> Optional[ExtractionRecord]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM po_extractions WHERE tenant_id = ? AND document_id = ?",
                (tenant_id, document_id),
            ).fetchone()
            if row is None:
                return None
            return ExtractionRecord(
                extraction_id=row["extraction_id"],
                tenant_id=row["tenant_id"],
                document_id=row["document_id"],
                status=row["status"],
                attempt_no=int(row["attempt_no"]),
                result=_deserialize_result(row["result_json"]),
                error_code=row["error_code"],
                error_message=row["error_message"],
            )

    def save_record(self, record: ExtractionRecord) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO po_extractions (
                    tenant_id, document_id, extraction_id, status, attempt_no,
                    result_json, error_code, error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, document_id) DO UPDATE SET
                    extraction_id = excluded.extraction_id,
                    status = excluded.status,
                    attempt_no = excluded.attempt_no,
                    result_json = excluded.result_json,
                    error_code = excluded.error_code,
                    error_message = excluded.error_message,
                    updated_at = excluded.updated_at
                """,
                (
                    record.tenant_id,
                    record.document_id,
                    record.extraction_id,
                    record.status,
                    record.attempt_no,
                    _serialize_result(record.result),
                    record.error_code,
                    record.error_message,
                    _iso(_utc_now()),
                ),
            )

    def get_idempotency(self, tenant_id: str, user_id: str, idem_key: str) -> Optional[tuple[str, Dict[str, Any]]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT file_sha256, response_json FROM po_intake_idempotency WHERE tenant_id = ? AND user_id = ? AND idem_key = ?",
                (tenant_id, user_id, idem_key),
            ).fetchone()
            if row is None:
                return None
            return row["file_sha256"], json.loads(row["response_json"])

    def save_idempotency(self, tenant_id: str, user_id: str, idem_key: str, file_sha256: str, response: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO po_intake_idempotency (tenant_id, user_id, idem_key, file_sha256, response_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, user_id, idem_key) DO UPDATE SET
                    file_sha256 = excluded.file_sha256,
                    response_json = excluded.response_json
                """,
                (tenant_id, user_id, idem_key, file_sha256, json.dumps(response), _iso(_utc_now())),
            )

    def find_document_by_sha(self, tenant_id: str, file_sha256: str) -> Optional[str]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT document_id FROM po_documents WHERE tenant_id = ? AND file_sha256 = ?",
                (tenant_id, file_sha256),
            ).fetchone()
            return row["document_id"] if row is not None else None

    def save_document(self, doc: Any) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO po_documents (
                    tenant_id, document_id, plant_id, intake_channel, filename, content_type,
                    size_bytes, file_sha256, object_key, storage_uri, status, created_by,
                    source_ref, correlation_id, outbox_status, pubsub_message_id, version,
                    linked_order_id, created_at, updated_at, corrections_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, document_id) DO UPDATE SET
                    status = excluded.status,
                    outbox_status = excluded.outbox_status,
                    pubsub_message_id = excluded.pubsub_message_id,
                    version = excluded.version,
                    linked_order_id = excluded.linked_order_id,
                    updated_at = excluded.updated_at,
                    corrections_json = excluded.corrections_json
                """,
                (
                    doc.tenant_id,
                    doc.document_id,
                    doc.plant_id,
                    doc.intake_channel,
                    doc.filename,
                    doc.content_type,
                    doc.size_bytes,
                    doc.file_sha256,
                    doc.object_key,
                    doc.storage_uri,
                    doc.status,
                    doc.created_by,
                    doc.source_ref,
                    doc.correlation_id,
                    doc.outbox_status,
                    doc.pubsub_message_id,
                    doc.version,
                    doc.linked_order_id,
                    _iso(doc.created_at),
                    _iso(doc.updated_at),
                    json.dumps(doc.corrections),
                ),
            )

    def load_all_documents(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM po_documents").fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["created_at"] = _parse_dt(d["created_at"])
                d["updated_at"] = _parse_dt(d["updated_at"])
                d["corrections"] = json.loads(d.pop("corrections_json") or "[]")
                out.append(d)
            return out

    def enqueue_outbox(self, event: Dict[str, Any]) -> int:
        now = _iso(_utc_now())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO po_extraction_outbox (
                    tenant_id, plant_id, document_id, object_key, sha256,
                    correlation_id, dedupe_key, status, attempts, max_attempts,
                    next_retry_at, pubsub_message_id, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dedupe_key) DO UPDATE SET
                    status = excluded.status,
                    pubsub_message_id = COALESCE(excluded.pubsub_message_id, po_extraction_outbox.pubsub_message_id),
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    event["tenant_id"],
                    event["plant_id"],
                    event["document_id"],
                    event["object_key"],
                    event["sha256"],
                    event.get("correlation_id"),
                    event["dedupe_key"],
                    event.get("status", "pending"),
                    int(event.get("attempts", 0)),
                    int(event.get("max_attempts", 5)),
                    now,
                    event.get("pubsub_message_id"),
                    event.get("last_error"),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT event_id FROM po_extraction_outbox WHERE dedupe_key = ?",
                (event["dedupe_key"],),
            ).fetchone()
            return int(row["event_id"]) if row else int(cur.lastrowid or 0)

    def update_outbox_publish_status(
        self,
        dedupe_key: str,
        *,
        status: str,
        pubsub_message_id: Optional[str] = None,
        last_error: Optional[str] = None,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE po_extraction_outbox
                SET status = ?, pubsub_message_id = COALESCE(?, pubsub_message_id), last_error = ?, updated_at = ?
                WHERE dedupe_key = ?
                """,
                (status, pubsub_message_id, last_error, _iso(_utc_now()), dedupe_key),
            )

    def list_outbox_events(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM po_extraction_outbox ORDER BY event_id ASC").fetchall()
            return [dict(r) for r in rows]

    def claim_pending_outbox_jobs(self, worker_id: str, limit: int = 4, stale_seconds: float = 120.0) -> List[Dict[str, Any]]:
        now_dt = _utc_now()
        now = _iso(now_dt)
        stale_cutoff = _iso(now_dt - timedelta(seconds=stale_seconds))
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM po_extraction_outbox
                    WHERE attempts < max_attempts
                      AND (
                        (status IN ('pending', 'published') AND (next_retry_at IS NULL OR next_retry_at <= ?))
                        OR (status = 'claimed' AND claimed_at IS NOT NULL AND claimed_at <= ?)
                      )
                    ORDER BY event_id ASC
                    LIMIT ?
                    """,
                    (now, stale_cutoff, limit),
                ).fetchall()
                claimed: List[Dict[str, Any]] = []
                for row in rows:
                    next_attempt = int(row["attempts"]) + 1
                    conn.execute(
                        """
                        UPDATE po_extraction_outbox
                        SET status = 'claimed', claimed_by = ?, claimed_at = ?, attempts = ?, updated_at = ?
                        WHERE event_id = ?
                        """,
                        (worker_id, now, next_attempt, now, row["event_id"]),
                    )
                    item = dict(row)
                    item["status"] = "claimed"
                    item["claimed_by"] = worker_id
                    item["attempts"] = next_attempt
                    claimed.append(item)
                conn.execute("COMMIT;")
                return claimed
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def complete_outbox_job(self, event_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE po_extraction_outbox SET status = 'completed', last_error = NULL, updated_at = ? WHERE event_id = ?",
                (_iso(_utc_now()), event_id),
            )

    def complete_outbox_by_document(self, tenant_id: str, document_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE po_extraction_outbox SET status = 'completed', last_error = NULL, updated_at = ? WHERE tenant_id = ? AND document_id = ?",
                (_iso(_utc_now()), tenant_id, document_id),
            )

    def fail_outbox_job(self, event_id: int, error: str, retry_delay_seconds: float = 5.0) -> str:
        now_dt = _utc_now()
        next_retry = _iso(now_dt + timedelta(seconds=retry_delay_seconds))
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT attempts, max_attempts FROM po_extraction_outbox WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if row is None:
                return "failed"
            terminal = int(row["attempts"]) >= int(row["max_attempts"])
            next_status = "failed" if terminal else "pending"
            conn.execute(
                """
                UPDATE po_extraction_outbox
                SET status = ?, next_retry_at = ?, last_error = ?, updated_at = ?
                WHERE event_id = ?
                """,
                (next_status, None if terminal else next_retry, error[:1000], _iso(now_dt), event_id),
            )
            return next_status

    def save_handoff_event(self, event: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO po_handoff_events (
                    event_id, tenant_id, plant_id, document_id, order_id, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["eventId"],
                    event["tenantId"],
                    event["plantId"],
                    event["documentId"],
                    event["orderId"],
                    json.dumps(event),
                    event["createdAt"],
                ),
            )

    def load_handoff_events(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT payload_json FROM po_handoff_events ORDER BY created_at ASC").fetchall()
            return [json.loads(r["payload_json"]) for r in rows]
