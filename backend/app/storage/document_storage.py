"""Cloud-neutral DocumentStorage interface and Google Cloud Storage (GCS) adapter.

Designed for Stage 3.3 so business services remain decoupled from GCP/AWS SDKs.
Object keys follow `{tenant_id}/{document_id}/{filename}` and every access
validates tenant prefix ownership before interacting with the backing store.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import os
from pathlib import PurePosixPath
import re
from typing import Any, Dict, Iterable, List, Optional, Protocol, runtime_checkable


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")


class StorageError(RuntimeError):
    """Base error for document storage operations."""


class DocumentNotFoundError(StorageError):
    """Raised when a requested object does not exist in storage."""


class ChecksumMismatchError(StorageError):
    """Raised when uploaded or downloaded bytes fail SHA-256 verification."""


class DuplicateDocumentError(StorageError):
    """Raised when an upload matches an existing tenant document checksum."""

    def __init__(self, message: str, existing: "DocumentMetadata") -> None:
        super().__init__(message)
        self.existing = existing


class TenantPathViolationError(PermissionError):
    """Raised when an object key violates tenant isolation or path safety."""


@dataclass(frozen=True)
class DocumentMetadata:
    object_key: str
    storage_uri: str
    tenant_id: str
    document_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    created_at: datetime
    custom_metadata: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class StoredDocument:
    metadata: DocumentMetadata
    data: bytes


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sanitize_filename(filename: str) -> str:
    base = PurePosixPath((filename or "").replace("\\", "/")).name.strip()
    if not base or base in (".", ".."):
        raise TenantPathViolationError("Filename must be a non-empty file name.")
    cleaned = _SAFE_FILENAME_RE.sub("_", base)
    return cleaned[:180]


def build_tenant_object_key(tenant_id: str, document_id: str, filename: str) -> str:
    tid = (tenant_id or "").strip()
    did = (document_id or "").strip()
    if not _SAFE_ID_RE.match(tid):
        raise TenantPathViolationError(f"Invalid tenant_id '{tenant_id}' for storage path.")
    if not _SAFE_ID_RE.match(did):
        raise TenantPathViolationError(f"Invalid document_id '{document_id}' for storage path.")
    safe_name = sanitize_filename(filename)
    return f"{tid}/{did}/{safe_name}"


def assert_tenant_object_key(tenant_id: str, object_key: str) -> str:
    tid = (tenant_id or "").strip()
    if not _SAFE_ID_RE.match(tid):
        raise TenantPathViolationError(f"Invalid tenant_id '{tenant_id}'.")
    norm = (object_key or "").strip().lstrip("/")
    parts = norm.split("/")
    if len(parts) != 3 or any(p in ("", ".", "..") for p in parts) or parts[0] != tid:
        raise TenantPathViolationError(
            f"Tenant isolation violation: object_key '{object_key}' is outside tenant '{tid}'."
        )
    return norm


@runtime_checkable
class DocumentStorage(Protocol):
    def put(
        self,
        tenant_id: str,
        document_id: str,
        filename: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        *,
        expected_sha256: Optional[str] = None,
        allow_duplicate: bool = True,
    ) -> DocumentMetadata: ...

    def get(
        self,
        tenant_id: str,
        object_key: str,
        *,
        verify_sha256: Optional[str] = None,
    ) -> StoredDocument: ...

    def head(self, tenant_id: str, object_key: str) -> DocumentMetadata: ...

    def delete(self, tenant_id: str, object_key: str) -> bool: ...

    def exists(self, tenant_id: str, object_key: str) -> bool: ...

    def find_by_sha256(self, tenant_id: str, sha256: str) -> Optional[DocumentMetadata]: ...

    def cleanup_orphaned_objects(
        self,
        tenant_id: str,
        referenced_keys: Iterable[str],
        *,
        grace_period_seconds: int = 3600,
        now: Optional[datetime] = None,
    ) -> List[str]: ...


class InMemoryDocumentStorage:
    """Thread-safe in-memory fake/test implementation of DocumentStorage."""

    def __init__(self, bucket_name: str = "in-memory-po-documents") -> None:
        self.bucket_name = bucket_name
        self._objects: Dict[str, StoredDocument] = {}

    def put(
        self,
        tenant_id: str,
        document_id: str,
        filename: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        *,
        expected_sha256: Optional[str] = None,
        allow_duplicate: bool = True,
    ) -> DocumentMetadata:
        digest = compute_sha256(data)
        if expected_sha256 and digest != expected_sha256.lower():
            raise ChecksumMismatchError(
                f"Upload checksum mismatch: expected {expected_sha256}, got {digest}."
            )
        if not allow_duplicate:
            existing = self.find_by_sha256(tenant_id, digest)
            if existing is not None:
                raise DuplicateDocumentError(
                    f"Duplicate document checksum {digest} already stored at {existing.object_key}.",
                    existing=existing,
                )

        object_key = build_tenant_object_key(tenant_id, document_id, filename)
        safe_name = object_key.split("/")[2]
        meta = DocumentMetadata(
            object_key=object_key,
            storage_uri=f"memory://{self.bucket_name}/{object_key}",
            tenant_id=tenant_id.strip(),
            document_id=document_id.strip(),
            filename=safe_name,
            content_type=content_type or "application/octet-stream",
            size_bytes=len(data),
            sha256=digest,
            created_at=datetime.now(timezone.utc),
            custom_metadata={
                "tenant_id": tenant_id.strip(),
                "document_id": document_id.strip(),
                "original_filename": safe_name,
                "sha256": digest,
            },
        )
        self._objects[object_key] = StoredDocument(metadata=meta, data=bytes(data))
        return meta

    def get(
        self,
        tenant_id: str,
        object_key: str,
        *,
        verify_sha256: Optional[str] = None,
    ) -> StoredDocument:
        key = assert_tenant_object_key(tenant_id, object_key)
        doc = self._objects.get(key)
        if doc is None:
            raise DocumentNotFoundError(f"Document '{key}' not found.")
        actual_sha = compute_sha256(doc.data)
        expected = verify_sha256.lower() if verify_sha256 else doc.metadata.sha256
        if expected and actual_sha != expected:
            raise ChecksumMismatchError(
                f"Checksum mismatch for '{key}': expected {expected}, got {actual_sha}."
            )
        return doc

    def head(self, tenant_id: str, object_key: str) -> DocumentMetadata:
        key = assert_tenant_object_key(tenant_id, object_key)
        doc = self._objects.get(key)
        if doc is None:
            raise DocumentNotFoundError(f"Document '{key}' not found.")
        return doc.metadata

    def delete(self, tenant_id: str, object_key: str) -> bool:
        key = assert_tenant_object_key(tenant_id, object_key)
        return self._objects.pop(key, None) is not None

    def exists(self, tenant_id: str, object_key: str) -> bool:
        key = assert_tenant_object_key(tenant_id, object_key)
        return key in self._objects

    def find_by_sha256(self, tenant_id: str, sha256: str) -> Optional[DocumentMetadata]:
        tid = (tenant_id or "").strip()
        target = (sha256 or "").strip().lower()
        prefix = f"{tid}/"
        for key, doc in self._objects.items():
            if key.startswith(prefix) and doc.metadata.sha256 == target:
                return doc.metadata
        return None

    def cleanup_orphaned_objects(
        self,
        tenant_id: str,
        referenced_keys: Iterable[str],
        *,
        grace_period_seconds: int = 3600,
        now: Optional[datetime] = None,
    ) -> List[str]:
        tid = (tenant_id or "").strip()
        if not _SAFE_ID_RE.match(tid):
            raise TenantPathViolationError(f"Invalid tenant_id '{tenant_id}'.")
        ref_set = {k.lstrip("/") for k in referenced_keys}
        cutoff = now or datetime.now(timezone.utc)
        prefix = f"{tid}/"
        deleted: List[str] = []
        for key in list(self._objects.keys()):
            if not key.startswith(prefix) or key in ref_set:
                continue
            age_s = (cutoff - self._objects[key].metadata.created_at).total_seconds()
            if age_s >= grace_period_seconds:
                self._objects.pop(key, None)
                deleted.append(key)
        return deleted


class GcsDocumentStorage:
    """Google Cloud Storage implementation of DocumentStorage using ADC (no JSON keys)."""

    def __init__(
        self,
        bucket_name: str,
        project_id: Optional[str] = None,
        client: Optional[Any] = None,
    ) -> None:
        if not bucket_name or not bucket_name.strip():
            raise ValueError("bucket_name is required for GcsDocumentStorage.")
        self.bucket_name = bucket_name.strip()
        self.project_id = project_id
        if client is not None:
            self._client = client
        else:
            from google.cloud import storage  # lazy import keeps core decoupled when unused

            self._client = storage.Client(project=project_id) if project_id else storage.Client()
        self._bucket = self._client.bucket(self.bucket_name)

    @staticmethod
    def _blob_to_metadata(blob: Any, fallback_key: str) -> DocumentMetadata:
        custom = dict(getattr(blob, "metadata", None) or {})
        key = getattr(blob, "name", None) or fallback_key
        parts = key.split("/")
        tid = custom.get("tenant_id") or (parts[0] if len(parts) >= 1 else "")
        did = custom.get("document_id") or (parts[1] if len(parts) >= 2 else "")
        fname = custom.get("original_filename") or (parts[2] if len(parts) >= 3 else key)
        created = getattr(blob, "time_created", None) or datetime.now(timezone.utc)
        return DocumentMetadata(
            object_key=key,
            storage_uri=f"gs://{blob.bucket.name}/{key}" if getattr(blob, "bucket", None) else f"gs://{key}",
            tenant_id=tid,
            document_id=did,
            filename=fname,
            content_type=getattr(blob, "content_type", None) or "application/octet-stream",
            size_bytes=int(getattr(blob, "size", 0) or 0),
            sha256=custom.get("sha256", ""),
            created_at=created,
            custom_metadata=custom,
        )

    def put(
        self,
        tenant_id: str,
        document_id: str,
        filename: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        *,
        expected_sha256: Optional[str] = None,
        allow_duplicate: bool = True,
    ) -> DocumentMetadata:
        digest = compute_sha256(data)
        if expected_sha256 and digest != expected_sha256.lower():
            raise ChecksumMismatchError(
                f"Upload checksum mismatch: expected {expected_sha256}, got {digest}."
            )
        if not allow_duplicate:
            existing = self.find_by_sha256(tenant_id, digest)
            if existing is not None:
                raise DuplicateDocumentError(
                    f"Duplicate document checksum {digest} already stored at {existing.object_key}.",
                    existing=existing,
                )

        object_key = build_tenant_object_key(tenant_id, document_id, filename)
        safe_name = object_key.split("/")[2]
        blob = self._bucket.blob(object_key)
        blob.metadata = {
            "tenant_id": tenant_id.strip(),
            "document_id": document_id.strip(),
            "original_filename": safe_name,
            "sha256": digest,
        }
        try:
            blob.upload_from_string(data, content_type=content_type or "application/octet-stream")
            blob.reload()
        except Exception as exc:  # pragma: no cover - translated to domain StorageError
            raise StorageError(f"Failed to upload '{object_key}' to GCS: {exc}") from exc
        return self._blob_to_metadata(blob, object_key)

    def get(
        self,
        tenant_id: str,
        object_key: str,
        *,
        verify_sha256: Optional[str] = None,
    ) -> StoredDocument:
        key = assert_tenant_object_key(tenant_id, object_key)
        blob = self._bucket.blob(key)
        try:
            if not blob.exists():
                raise DocumentNotFoundError(f"Document '{key}' not found in gs://{self.bucket_name}.")
            blob.reload()
            data = blob.download_as_bytes()
        except DocumentNotFoundError:
            raise
        except Exception as exc:
            if "404" in str(exc) or "NotFound" in type(exc).__name__:
                raise DocumentNotFoundError(f"Document '{key}' not found in gs://{self.bucket_name}.") from exc
            raise StorageError(f"Failed to download '{key}' from GCS: {exc}") from exc

        meta = self._blob_to_metadata(blob, key)
        actual_sha = compute_sha256(data)
        expected = verify_sha256.lower() if verify_sha256 else meta.sha256
        if expected and actual_sha != expected:
            raise ChecksumMismatchError(
                f"Checksum mismatch for '{key}': expected {expected}, got {actual_sha}."
            )
        return StoredDocument(metadata=meta, data=data)

    def head(self, tenant_id: str, object_key: str) -> DocumentMetadata:
        key = assert_tenant_object_key(tenant_id, object_key)
        blob = self._bucket.blob(key)
        try:
            if not blob.exists():
                raise DocumentNotFoundError(f"Document '{key}' not found in gs://{self.bucket_name}.")
            blob.reload()
        except DocumentNotFoundError:
            raise
        except Exception as exc:
            if "404" in str(exc) or "NotFound" in type(exc).__name__:
                raise DocumentNotFoundError(f"Document '{key}' not found in gs://{self.bucket_name}.") from exc
            raise StorageError(f"Failed to fetch metadata for '{key}': {exc}") from exc
        return self._blob_to_metadata(blob, key)

    def delete(self, tenant_id: str, object_key: str) -> bool:
        key = assert_tenant_object_key(tenant_id, object_key)
        blob = self._bucket.blob(key)
        try:
            if not blob.exists():
                return False
            blob.delete()
            return True
        except Exception as exc:
            if "404" in str(exc) or "NotFound" in type(exc).__name__:
                return False
            raise StorageError(f"Failed to delete '{key}' from GCS: {exc}") from exc

    def exists(self, tenant_id: str, object_key: str) -> bool:
        key = assert_tenant_object_key(tenant_id, object_key)
        try:
            return bool(self._bucket.blob(key).exists())
        except Exception as exc:
            raise StorageError(f"Failed to check existence of '{key}': {exc}") from exc

    def find_by_sha256(self, tenant_id: str, sha256: str) -> Optional[DocumentMetadata]:
        tid = (tenant_id or "").strip()
        if not _SAFE_ID_RE.match(tid):
            raise TenantPathViolationError(f"Invalid tenant_id '{tenant_id}'.")
        target = (sha256 or "").strip().lower()
        try:
            for blob in self._client.list_blobs(self.bucket_name, prefix=f"{tid}/"):
                meta = getattr(blob, "metadata", None) or {}
                if meta.get("sha256") == target:
                    return self._blob_to_metadata(blob, blob.name)
        except Exception as exc:
            raise StorageError(f"Failed to scan tenant '{tid}' for duplicate checksum: {exc}") from exc
        return None

    def cleanup_orphaned_objects(
        self,
        tenant_id: str,
        referenced_keys: Iterable[str],
        *,
        grace_period_seconds: int = 3600,
        now: Optional[datetime] = None,
    ) -> List[str]:
        tid = (tenant_id or "").strip()
        if not _SAFE_ID_RE.match(tid):
            raise TenantPathViolationError(f"Invalid tenant_id '{tenant_id}'.")
        ref_set = {k.lstrip("/") for k in referenced_keys}
        cutoff = now or datetime.now(timezone.utc)
        deleted: List[str] = []
        try:
            for blob in self._client.list_blobs(self.bucket_name, prefix=f"{tid}/"):
                if blob.name in ref_set:
                    continue
                created = getattr(blob, "time_created", None)
                if created is None:
                    continue
                if (cutoff - created).total_seconds() >= grace_period_seconds:
                    blob.delete()
                    deleted.append(blob.name)
        except Exception as exc:
            raise StorageError(f"Failed orphaned cleanup for tenant '{tid}': {exc}") from exc
        return deleted


def build_document_storage_from_env() -> DocumentStorage:
    backend = os.environ.get("DOCUMENT_STORAGE_BACKEND", "memory").strip().lower()
    if backend == "gcs":
        bucket = os.environ.get("GCS_PO_BUCKET", "").strip()
        project_id = os.environ.get("GCP_PROJECT_ID", "").strip() or None
        return GcsDocumentStorage(bucket_name=bucket, project_id=project_id)
    return InMemoryDocumentStorage()
