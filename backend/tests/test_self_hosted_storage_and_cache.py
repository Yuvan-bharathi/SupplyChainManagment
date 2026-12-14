"""Self-hosted LocalFilesystemDocumentStorage and TenantTTLCache tests (zero cloud dependencies)."""

from __future__ import annotations

from pathlib import Path
import time

import pytest
from fastapi.testclient import TestClient

from app.cache import TenantTTLCache
from app.data.data_store import RelationalDataStore
from app.main import create_app
from app.storage import (
    ChecksumMismatchError,
    DuplicateDocumentError,
    LocalFilesystemDocumentStorage,
    TenantPathViolationError,
)


def test_local_filesystem_storage_persists_isolates_and_deduplicates(tmp_path: Path) -> None:
    root = tmp_path / "po_docs"
    s1 = LocalFilesystemDocumentStorage(root)
    payload = b'{"poNumber": "PO-LOCAL-01", "items": [{"sku": "MAT-0001", "qty": 10}]}'
    meta = s1.put("T001", "DOC-001", "order.json", payload, content_type="application/json")
    assert meta.object_key == "T001/DOC-001/order.json"
    assert meta.storage_uri.startswith("file://")

    # Duplicate SHA-256 within same tenant raises DuplicateDocumentError
    with pytest.raises(DuplicateDocumentError):
        s1.put("T001", "DOC-002", "dup.json", payload)

    # Same payload in different tenant is allowed & isolated
    meta_t2 = s1.put("T002", "DOC-001", "order.json", payload)
    assert meta_t2.tenant_id == "T002"

    # Cross-tenant read & path traversal rejected
    with pytest.raises(TenantPathViolationError):
        s1.get("T001", "T002/DOC-001/order.json")
    with pytest.raises(TenantPathViolationError):
        s1.get("T001", "T001/../../etc/passwd")

    # Persistence across fresh instance (simulates process restart)
    s2 = LocalFilesystemDocumentStorage(root)
    loaded = s2.get("T001", meta.object_key)
    assert loaded.data == payload
    assert loaded.metadata.sha256 == meta.sha256

    # Expected SHA mismatch fails closed
    with pytest.raises(ChecksumMismatchError):
        s2.put("T001", "DOC-003", "bad.json", b"abc", expected_sha256="0" * 64)


def test_tenant_ttl_cache_bounds_eviction_expiry_and_isolation() -> None:
    cache = TenantTTLCache(max_entries=2, default_ttl_seconds=0.2)

    with pytest.raises(PermissionError):
        cache.set("", "analytics", "k1", 1)
    with pytest.raises(PermissionError):
        cache.get("GLOBAL", "analytics", "k1")

    cache.set("T001", "analytics", "k1", {"v": 1})
    cache.set("T002", "analytics", "k1", {"v": 2})
    assert cache.get("T001", "analytics", "k1") == {"v": 1}
    assert cache.get("T002", "analytics", "k1") == {"v": 2}

    # LRU eviction: T001 was accessed before T002, so T001 is LRU after T002 get; inserting 3rd evicts T001
    cache.set("T001", "analytics", "k2", {"v": 3})
    stats = cache.stats()
    assert stats["size"] == 2
    assert stats["evictions"] == 1
    assert cache.get("T001", "analytics", "k1") is None

    # TTL expiration
    time.sleep(0.25)
    assert cache.get("T001", "analytics", "k2") is None

    # Explicit tenant invalidation
    cache.set("T001", "analytics", "a", 10, ttl_seconds=60)
    cache.set("T002", "analytics", "a", 20, ttl_seconds=60)
    assert cache.invalidate_tenant("T001") == 1
    assert cache.get("T001", "analytics", "a") is None
    assert cache.get("T002", "analytics", "a") == 20


def test_self_hosted_po_upload_extract_and_handoff_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ALLOW_DEV_IMPERSONATION", "true")
    monkeypatch.setenv("LOCAL_DOCUMENT_STORAGE_DIR", str(tmp_path / "disk_docs"))
    store = RelationalDataStore(db_path=tmp_path / "po_selfhosted.sqlite")
    store.load_all()
    app = create_app(store=store)
    headers = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-02",
        "X-Dev-Role": "Order Manager",
    }

    with TestClient(app) as client:
        po_json = b'{"customerPoNo": "PO-SELF-9001", "customerId": "CUST-0001", "requestedDate": "2026-12-30", "items": [{"productId": "PROD-0001", "quantity": 5}]}'
        up = client.post(
            "/api/v1/po-intake/upload",
            headers={**headers, "Idempotency-Key": "self-up-1"},
            files={"file": ("po.json", po_json, "application/json")},
            data={"plant_id": "P01"},
        )
        assert up.status_code == 202
        doc_id = up.json()["data"]["documentId"]
        assert up.json()["data"]["storageUri"].startswith("file://")

        ext = client.post(f"/api/v1/po-intake/documents/{doc_id}/extract", headers=headers)
        assert ext.status_code == 200
        assert ext.json()["data"]["status"].upper() in ("EXTRACTED", "NEEDS_INFORMATION", "PENDING_REVIEW", "READY_FOR_VALIDATION")

        # Verify file actually exists on disk under T001/doc_id/
        saved_files = list((tmp_path / "disk_docs" / "T001" / doc_id).glob("*"))
        assert len(saved_files) >= 2  # payload + .meta.json


def test_po_intake_outbox_durable_across_service_restart(tmp_path):
    from app.messaging.publisher import PublishError
    from app.middleware.context import RequestContext
    from app.services.po_intake_service import PoIntakeService
    from app.storage.document_storage import LocalFilesystemDocumentStorage

    class FailingPublisher:
        def publish(self, topic, payload, attributes=None):
            raise PublishError("simulated broker outage")

    storage_dir = tmp_path / "po_docs"
    db_path = tmp_path / "po_state.sqlite"
    ctx = RequestContext(
        user_id="USR-OP-1",
        role="Order Manager",
        tenant_id="T001",
        plant_id="P01",
        allowed_tenants=("T001",),
        allowed_plants=("P01",),
        permissions=frozenset({"order.create", "order.view"}),
    )

    # Boot 1: upload succeeds to disk + SQLite outbox even if publisher fails
    svc1 = PoIntakeService(
        storage=LocalFilesystemDocumentStorage(storage_dir),
        publisher=FailingPublisher(),
        db_path=db_path,
    )
    po_json = b'{"customerPoNo": "PO-RESTART-1", "customerId": "CUST-0001", "requestedDate": "2026-12-30", "items": [{"productId": "PROD-0001", "quantity": 4}]}'
    uploaded = svc1.upload_po_document(
        filename="po_restart.json",
        content_type="application/json",
        data=po_json,
        ctx=ctx,
        plant_id="P01",
        idempotency_key="restart-idem-01",
    )
    doc_id = uploaded["documentId"]
    assert uploaded["status"] == "STORED"
    assert uploaded["outboxStatus"] == "pending"

    # Boot 2 (simulated restart): fresh PoIntakeService recovers document, idempotency, and outbox
    svc2 = PoIntakeService(
        storage=LocalFilesystemDocumentStorage(storage_dir),
        db_path=db_path,
    )
    recovered = svc2.get_document(doc_id, ctx)
    assert recovered["documentId"] == doc_id
    assert recovered["status"] == "STORED"

    # Idempotency replay survives restart
    replay = svc2.upload_po_document(
        filename="po_restart.json",
        content_type="application/json",
        data=po_json,
        ctx=ctx,
        plant_id="P01",
        idempotency_key="restart-idem-01",
    )
    assert replay["idempotentReplay"] is True
    assert replay["documentId"] == doc_id

    # Worker drains pending outbox durably
    processed = svc2.process_pending_outbox(worker_id="restart-worker-1")
    assert len(processed) == 1
    assert processed[0]["documentId"] == doc_id
    assert processed[0]["ack"] is True

    # Boot 3: extraction detail and completed outbox state survive another restart
    svc3 = PoIntakeService(
        storage=LocalFilesystemDocumentStorage(storage_dir),
        db_path=db_path,
    )
    detail = svc3.get_extraction_detail(doc_id, ctx)
    assert detail["status"] in ("EXTRACTED", "NEEDS_INFORMATION", "READY_FOR_VALIDATION")
    assert svc3.process_pending_outbox(worker_id="restart-worker-2") == []


def test_po_outbox_concurrent_claim_retry_terminal_and_auto_recovery(tmp_path, monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.messaging.publisher import PublishError
    from app.middleware.context import RequestContext
    from app.services.po_intake_service import PoIntakeService
    from app.services.po_intake_store import SqlitePoIntakeStore
    from app.storage.document_storage import LocalFilesystemDocumentStorage

    class FailingPublisher:
        def publish(self, topic, payload, attributes=None):
            raise PublishError("broker down")

    storage_dir = tmp_path / "persistent_po_docs"
    db_path = storage_dir / "po_intake_state.sqlite"
    ctx = RequestContext(
        user_id="USR-OP-1",
        role="Order Manager",
        tenant_id="T001",
        plant_id="P01",
        allowed_tenants=("T001",),
        allowed_plants=("P01",),
        permissions=frozenset({"order.create", "order.view"}),
    )

    # 1. Enqueue 2 jobs: one to test concurrent claim + retry/terminal, one for app startup auto-recovery
    svc = PoIntakeService(
        storage=LocalFilesystemDocumentStorage(storage_dir),
        publisher=FailingPublisher(),
        db_path=db_path,
    )
    up1 = svc.upload_po_document(
        filename="job1.json",
        content_type="application/json",
        data=b'{"customerPoNo": "PO-CONC-1", "customerId": "CUST-0001", "requestedDate": "2026-12-30", "items": [{"productId": "PROD-0001", "quantity": 2}]}',
        ctx=ctx,
        plant_id="P01",
    )

    store = SqlitePoIntakeStore(db_path)
    c1 = store.claim_pending_outbox_jobs("worker-A", limit=1)
    c2 = store.claim_pending_outbox_jobs("worker-B", limit=1)
    assert len(c1) == 1
    assert len(c2) == 0  # concurrent worker cannot claim the same job

    # Simulate max_attempts reached -> terminal 'failed' state
    event_id = int(c1[0]["event_id"])
    with store._connect() as conn:
        conn.execute("UPDATE po_extraction_outbox SET attempts = max_attempts WHERE event_id = ?", (event_id,))
    assert store.fail_outbox_job(event_id, "permanent parse failure") == "failed"
    assert store.claim_pending_outbox_jobs("worker-C", limit=4) == []

    # 2. Enqueue job2 and verify FastAPI lifespan auto-recovery drains it on startup without manual endpoint call
    up2 = svc.upload_po_document(
        filename="job2.json",
        content_type="application/json",
        data=b'{"customerPoNo": "PO-AUTO-2", "customerId": "CUST-0001", "requestedDate": "2026-12-30", "items": [{"productId": "PROD-0001", "quantity": 3}]}',
        ctx=ctx,
        plant_id="P01",
    )
    doc2_id = up2["documentId"]

    monkeypatch.setenv("LOCAL_DOCUMENT_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("PO_INTAKE_DB_PATH", str(db_path))
    monkeypatch.setenv("PO_OUTBOX_POLL_SECONDS", "0.2")

    class _NoopStore:
        table_meta = {"dummy": True}
        def load_all(self): pass
        def close(self): pass

    app = create_app(store=_NoopStore())
    with TestClient(app):
        deadline = time.time() + 5.0
        status_seen = None
        while time.time() < deadline:
            events = app.state.po_intake_service._sqlite.list_outbox_events()
            match = next((e for e in events if e["document_id"] == doc2_id), None)
            if match and match["status"] == "completed":
                status_seen = match["status"]
                break
            time.sleep(0.1)
        assert status_seen == "completed"
        assert up1["documentId"] != doc2_id


def test_po_outbox_processes_sequentially_one_at_a_time(tmp_path):
    from app.messaging.publisher import PublishError
    from app.middleware.context import RequestContext
    from app.services.po_intake_service import PoIntakeService
    from app.storage.document_storage import LocalFilesystemDocumentStorage

    class FailingPublisher:
        def publish(self, topic, payload, attributes=None):
            raise PublishError("offline")

    storage_dir = tmp_path / "seq_po_docs"
    db_path = storage_dir / "po_intake_state.sqlite"
    ctx = RequestContext(
        user_id="USR-OP-1",
        role="Order Manager",
        tenant_id="T001",
        plant_id="P01",
        allowed_tenants=("T001",),
        allowed_plants=("P01",),
        permissions=frozenset({"order.create", "order.view"}),
    )
    svc = PoIntakeService(storage=LocalFilesystemDocumentStorage(storage_dir), publisher=FailingPublisher(), db_path=db_path)

    up1 = svc.upload_po_document(
        filename="seq1.json",
        content_type="application/json",
        data=b'{"po_number":"PO-SEQ-1","customer_name":"Cust A","items":[{"product":"PRD-001","quantity":2}]}',
        ctx=ctx,
        plant_id="P01",
    )
    up2 = svc.upload_po_document(
        filename="seq2.json",
        content_type="application/json",
        data=b'{"po_number":"PO-SEQ-2","customer_name":"Cust B","items":[{"product":"PRD-001","quantity":4}]}',
        ctx=ctx,
        plant_id="P01",
    )

    # First sequential pass processes ONLY job 1
    batch1 = svc.process_pending_outbox(worker_id="seq-w1")
    assert len(batch1) == 1
    assert batch1[0]["documentId"] == up1["documentId"]

    # Second sequential pass processes job 2
    batch2 = svc.process_pending_outbox(worker_id="seq-w1")
    assert len(batch2) == 1
    assert batch2[0]["documentId"] == up2["documentId"]

    assert svc.process_pending_outbox(worker_id="seq-w1") == []
