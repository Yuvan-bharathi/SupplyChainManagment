from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
import pytest

from app.storage import (
    ChecksumMismatchError,
    DocumentNotFoundError,
    DocumentStorage,
    DuplicateDocumentError,
    GcsDocumentStorage,
    InMemoryDocumentStorage,
    TenantPathViolationError,
    assert_tenant_object_key,
    build_tenant_object_key,
    compute_sha256,
)


def test_tenant_object_key_and_isolation_guards() -> None:
    key = build_tenant_object_key("T001", "DOC-100", "Customer PO #1.pdf")
    assert key == "T001/DOC-100/Customer_PO__1.pdf"
    assert assert_tenant_object_key("T001", key) == key

    with pytest.raises(TenantPathViolationError):
        assert_tenant_object_key("T002", key)

    with pytest.raises(TenantPathViolationError):
        assert_tenant_object_key("T001", "T001/../T002/secret.pdf")

    with pytest.raises(TenantPathViolationError):
        build_tenant_object_key("", "DOC-1", "po.pdf")


def test_in_memory_storage_put_get_head_delete_checksum_and_duplicates() -> None:
    store: DocumentStorage = InMemoryDocumentStorage()
    payload = b"%PDF-1.4 sample purchase order"
    sha = compute_sha256(payload)

    meta = store.put("T001", "DOC-001", "po.pdf", payload, "application/pdf", expected_sha256=sha)
    assert meta.object_key == "T001/DOC-001/po.pdf"
    assert meta.sha256 == sha
    assert meta.size_bytes == len(payload)
    assert store.exists("T001", meta.object_key) is True

    # Head & Get
    head_meta = store.head("T001", meta.object_key)
    assert head_meta.sha256 == sha
    fetched = store.get("T001", meta.object_key)
    assert fetched.data == payload

    # Cross-tenant access blocked
    with pytest.raises(TenantPathViolationError):
        store.get("T002", meta.object_key)

    # Expected checksum mismatch on upload & download
    with pytest.raises(ChecksumMismatchError):
        store.put("T001", "DOC-002", "bad.pdf", payload, expected_sha256="0" * 64)
    with pytest.raises(ChecksumMismatchError):
        store.get("T001", meta.object_key, verify_sha256="0" * 64)

    # Duplicate detection when allow_duplicate=False
    with pytest.raises(DuplicateDocumentError) as exc_info:
        store.put("T001", "DOC-003", "dup.pdf", payload, allow_duplicate=False)
    assert exc_info.value.existing.object_key == meta.object_key

    # Delete & NotFound
    assert store.delete("T001", meta.object_key) is True
    assert store.delete("T001", meta.object_key) is False
    with pytest.raises(DocumentNotFoundError):
        store.get("T001", meta.object_key)


def test_orphaned_upload_cleanup_respects_grace_period_and_references() -> None:
    store = InMemoryDocumentStorage()
    now = datetime.now(timezone.utc)

    m_keep = store.put("T001", "DOC-KEEP", "keep.pdf", b"keep")
    m_fresh = store.put("T001", "DOC-FRESH", "fresh.pdf", b"fresh")
    m_orphan = store.put("T001", "DOC-ORPHAN", "orphan.pdf", b"orphan")

    # Age only m_orphan past the 1-hour grace period
    old_doc = store._objects[m_orphan.object_key]
    store._objects[m_orphan.object_key] = type(old_doc)(
        metadata=type(old_doc.metadata)(
            **{**old_doc.metadata.__dict__, "created_at": now - timedelta(hours=2)}
        ),
        data=old_doc.data,
    )

    deleted = store.cleanup_orphaned_objects(
        "T001",
        referenced_keys=[m_keep.object_key],
        grace_period_seconds=3600,
        now=now,
    )
    assert deleted == [m_orphan.object_key]
    assert store.exists("T001", m_keep.object_key) is True
    assert store.exists("T001", m_fresh.object_key) is True
    assert store.exists("T001", m_orphan.object_key) is False


class _MockBlob:
    def __init__(self, bucket: "_MockBucket", name: str) -> None:
        self.bucket = bucket
        self.name = name
        self.metadata: Dict[str, str] = {}
        self.content_type = "application/octet-stream"
        self.size = 0
        self.time_created = datetime.now(timezone.utc)

    def upload_from_string(self, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.content_type = content_type
        self.size = len(data)
        self.bucket._data[self.name] = bytes(data)
        self.bucket._blobs[self.name] = self

    def exists(self) -> bool:
        return self.name in self.bucket._data

    def reload(self) -> None:
        stored = self.bucket._blobs.get(self.name)
        if stored is not None:
            self.metadata = dict(stored.metadata)
            self.content_type = stored.content_type
            self.size = stored.size
            self.time_created = stored.time_created

    def download_as_bytes(self) -> bytes:
        return self.bucket._data[self.name]

    def delete(self) -> None:
        self.bucket._data.pop(self.name, None)
        self.bucket._blobs.pop(self.name, None)


class _MockBucket:
    def __init__(self, name: str) -> None:
        self.name = name
        self._data: Dict[str, bytes] = {}
        self._blobs: Dict[str, _MockBlob] = {}

    def blob(self, name: str) -> _MockBlob:
        return self._blobs.get(name) or _MockBlob(self, name)


class _MockGcsClient:
    def __init__(self) -> None:
        self._buckets: Dict[str, _MockBucket] = {}

    def bucket(self, name: str) -> _MockBucket:
        if name not in self._buckets:
            self._buckets[name] = _MockBucket(name)
        return self._buckets[name]

    def list_blobs(self, bucket_name: str, prefix: str = "") -> List[_MockBlob]:
        b = self.bucket(bucket_name)
        return [blob for key, blob in list(b._blobs.items()) if key.startswith(prefix)]


def test_gcs_document_storage_adapter_with_mocked_sdk_client() -> None:
    client = _MockGcsClient()
    gcs = GcsDocumentStorage(
        bucket_name="supplychainmanagment-517007-po-documents",
        project_id="supplychainmanagment-517007",
        client=client,
    )
    payload = b"PO-2026-001|SKU-10|50"
    meta = gcs.put("T001", "DOC-77", "order.csv", payload, "text/csv")
    assert meta.storage_uri == "gs://supplychainmanagment-517007-po-documents/T001/DOC-77/order.csv"
    assert meta.sha256 == compute_sha256(payload)

    fetched = gcs.get("T001", meta.object_key)
    assert fetched.data == payload
    assert gcs.head("T001", meta.object_key).filename == "order.csv"

    with pytest.raises(DuplicateDocumentError):
        gcs.put("T001", "DOC-78", "order.csv", payload, allow_duplicate=False)

    assert gcs.delete("T001", meta.object_key) is True
    with pytest.raises(DocumentNotFoundError):
        gcs.head("T001", meta.object_key)
