"""Self-hosted DocumentStorage interface, in-memory test adapter, and persistent local filesystem adapter.

Zero cloud SDK dependencies. Object keys follow `{tenant_id}/{document_id}/{filename}`
and every access validates tenant prefix ownership and path safety.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import threading
from typing import Any, Dict, Iterable, List, Optional, Protocol, runtime_checkable
import uuid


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
    base = PurePosixPath((filename or "document.bin").replace("\\", "/")).name
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned[:128] or "document.bin"


def build_object_key(tenant_id: str, document_id: str, filename: str) -> str:
    tid = (tenant_id or "").strip()
    did = (document_id or "").strip()
    if not tid or not _SAFE_ID_RE.match(tid):
        raise TenantPathViolationError(f"Invalid tenant_id for object key: {tenant_id!r}")
    if not did or not _SAFE_ID_RE.match(did):
        raise TenantPathViolationError(f"Invalid document_id for object key: {document_id!r}")
    safe_name = sanitize_filename(filename)
    return f"{tid}/{did}/{safe_name}"


def assert_tenant_object_key(tenant_id: str, object_key: str) -> str:
    tid = (tenant_id or "").strip()
    if not tid or not _SAFE_ID_RE.match(tid):
        raise TenantPathViolationError(f"Invalid tenant_id: {tenant_id!r}")
    normalized = (object_key or "").lstrip("/")
    parts = PurePosixPath(normalized).parts
    if len(parts) < 3 or ".." in parts or parts[0] != tid:
        raise TenantPathViolationError(
            f"Object key {object_key!r} is outside tenant {tid!r} namespace."
        )
    return normalized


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
        metadata: Optional[Dict[str, str]] = None,
        allow_duplicate: bool = False,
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

    def list_keys(self, tenant_id: str, prefix: str = "") -> List[DocumentMetadata]: ...


class InMemoryDocumentStorage:
    """Thread-safe in-memory DocumentStorage for isolated unit tests."""

    def __init__(self, *, scheme: str = "mem", bucket_name: str = "local-po-documents") -> None:
        self._lock = threading.RLock()
        self._objects: Dict[str, StoredDocument] = {}
        self._tenant_hashes: Dict[str, Dict[str, str]] = {}
        self._scheme = scheme
        self._bucket_name = bucket_name

    def put(
        self,
        tenant_id: str,
        document_id: str,
        filename: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        *,
        expected_sha256: Optional[str] = None,
        metadata: Optional[Dict[str, str]] = None,
        allow_duplicate: bool = False,
    ) -> DocumentMetadata:
        object_key = build_object_key(tenant_id, document_id, filename)
        actual_sha = compute_sha256(data)
        if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
            raise ChecksumMismatchError(
                f"SHA-256 mismatch on upload: expected {expected_sha256}, got {actual_sha}."
            )
        with self._lock:
            tenant_map = self._tenant_hashes.setdefault(tenant_id, {})
            if not allow_duplicate and actual_sha in tenant_map:
                existing_key = tenant_map[actual_sha]
                existing = self._objects.get(existing_key)
                if existing is not None:
                    raise DuplicateDocumentError(
                        f"Duplicate document checksum {actual_sha} for tenant {tenant_id}.",
                        existing.metadata,
                    )
            meta = DocumentMetadata(
                object_key=object_key,
                storage_uri=f"{self._scheme}://{self._bucket_name}/{object_key}",
                tenant_id=tenant_id,
                document_id=document_id,
                filename=sanitize_filename(filename),
                content_type=content_type,
                size_bytes=len(data),
                sha256=actual_sha,
                created_at=datetime.now(timezone.utc),
                custom_metadata={str(k): str(v) for k, v in (metadata or {}).items()},
            )
            self._objects[object_key] = StoredDocument(metadata=meta, data=bytes(data))
            tenant_map[actual_sha] = object_key
            return meta

    def get(
        self,
        tenant_id: str,
        object_key: str,
        *,
        verify_sha256: Optional[str] = None,
    ) -> StoredDocument:
        key = assert_tenant_object_key(tenant_id, object_key)
        with self._lock:
            item = self._objects.get(key)
            if item is None:
                raise DocumentNotFoundError(f"Document not found: {key}")
            actual_sha = compute_sha256(item.data)
            if actual_sha != item.metadata.sha256:
                raise ChecksumMismatchError(f"Stored document checksum failed for {key}.")
            if verify_sha256 and actual_sha.lower() != verify_sha256.strip().lower():
                raise ChecksumMismatchError(f"SHA-256 mismatch for {key}: expected {verify_sha256}, got {actual_sha}.")
            return item

    def head(self, tenant_id: str, object_key: str) -> DocumentMetadata:
        key = assert_tenant_object_key(tenant_id, object_key)
        with self._lock:
            item = self._objects.get(key)
            if item is None:
                raise DocumentNotFoundError(f"Document not found: {key}")
            return item.metadata

    def delete(self, tenant_id: str, object_key: str) -> bool:
        key = assert_tenant_object_key(tenant_id, object_key)
        with self._lock:
            item = self._objects.pop(key, None)
            if item is None:
                return False
            tenant_map = self._tenant_hashes.get(tenant_id)
            if tenant_map and tenant_map.get(item.metadata.sha256) == key:
                del tenant_map[item.metadata.sha256]
            return True

    def list_keys(self, tenant_id: str, prefix: str = "") -> List[DocumentMetadata]:
        tid = (tenant_id or "").strip()
        if not tid or not _SAFE_ID_RE.match(tid):
            raise TenantPathViolationError(f"Invalid tenant_id: {tenant_id!r}")
        full_prefix = f"{tid}/{prefix.lstrip('/')}" if prefix else f"{tid}/"
        with self._lock:
            return [
                doc.metadata
                for key, doc in sorted(self._objects.items())
                if key.startswith(full_prefix)
            ]


class LocalFilesystemDocumentStorage:
    """Persistent, atomic, tenant-isolated local filesystem DocumentStorage."""

    def __init__(self, root_dir: str | Path) -> None:
        self._root = Path(root_dir).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _safe_disk_paths(self, tenant_id: str, object_key: str) -> tuple[str, Path, Path]:
        normalized = assert_tenant_object_key(tenant_id, object_key)
        tenant_root = (self._root / tenant_id).resolve()
        target = (self._root / normalized).resolve()
        try:
            target.relative_to(tenant_root)
        except ValueError as exc:
            raise TenantPathViolationError(
                f"Resolved path escapes tenant directory for {object_key!r}."
            ) from exc
        meta_path = target.with_name(f"{target.name}.meta.json")
        return normalized, target, meta_path

    @staticmethod
    def _atomic_write_bytes(dest: Path, content: bytes) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(tmp, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, dest)
        except Exception:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            raise

    @staticmethod
    def _serialize_meta(meta: DocumentMetadata) -> bytes:
        payload: Dict[str, Any] = {
            "object_key": meta.object_key,
            "storage_uri": meta.storage_uri,
            "tenant_id": meta.tenant_id,
            "document_id": meta.document_id,
            "filename": meta.filename,
            "content_type": meta.content_type,
            "size_bytes": meta.size_bytes,
            "sha256": meta.sha256,
            "created_at": meta.created_at.isoformat(),
            "custom_metadata": meta.custom_metadata,
        }
        return json.dumps(payload, sort_keys=True).encode("utf-8")

    @staticmethod
    def _deserialize_meta(raw: bytes) -> DocumentMetadata:
        d = json.loads(raw.decode("utf-8"))
        return DocumentMetadata(
            object_key=str(d["object_key"]),
            storage_uri=str(d["storage_uri"]),
            tenant_id=str(d["tenant_id"]),
            document_id=str(d["document_id"]),
            filename=str(d["filename"]),
            content_type=str(d["content_type"]),
            size_bytes=int(d["size_bytes"]),
            sha256=str(d["sha256"]),
            created_at=datetime.fromisoformat(str(d["created_at"])),
            custom_metadata={str(k): str(v) for k, v in (d.get("custom_metadata") or {}).items()},
        )

    def _find_duplicate_by_sha(self, tenant_id: str, sha256_hex: str) -> Optional[DocumentMetadata]:
        for existing in self.list_keys(tenant_id):
            if existing.sha256 == sha256_hex:
                return existing
        return None

    def put(
        self,
        tenant_id: str,
        document_id: str,
        filename: str,
        data: bytes,
        content_type: str = "application/octet-stream",
        *,
        expected_sha256: Optional[str] = None,
        metadata: Optional[Dict[str, str]] = None,
        allow_duplicate: bool = False,
    ) -> DocumentMetadata:
        object_key = build_object_key(tenant_id, document_id, filename)
        actual_sha = compute_sha256(data)
        if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
            raise ChecksumMismatchError(
                f"SHA-256 mismatch on upload: expected {expected_sha256}, got {actual_sha}."
            )
        normalized, data_path, meta_path = self._safe_disk_paths(tenant_id, object_key)
        with self._lock:
            if not allow_duplicate:
                dup = self._find_duplicate_by_sha(tenant_id, actual_sha)
                if dup is not None:
                    raise DuplicateDocumentError(
                        f"Duplicate document checksum {actual_sha} for tenant {tenant_id}.",
                        dup,
                    )
            meta = DocumentMetadata(
                object_key=normalized,
                storage_uri=f"file://{data_path.as_posix()}",
                tenant_id=tenant_id,
                document_id=document_id,
                filename=sanitize_filename(filename),
                content_type=content_type,
                size_bytes=len(data),
                sha256=actual_sha,
                created_at=datetime.now(timezone.utc),
                custom_metadata={str(k): str(v) for k, v in (metadata or {}).items()},
            )
            self._atomic_write_bytes(data_path, bytes(data))
            self._atomic_write_bytes(meta_path, self._serialize_meta(meta))
            return meta

    def head(self, tenant_id: str, object_key: str) -> DocumentMetadata:
        normalized, data_path, meta_path = self._safe_disk_paths(tenant_id, object_key)
        with self._lock:
            if not data_path.exists() or not meta_path.exists():
                raise DocumentNotFoundError(f"Document not found: {normalized}")
            return self._deserialize_meta(meta_path.read_bytes())

    def get(
        self,
        tenant_id: str,
        object_key: str,
        *,
        verify_sha256: Optional[str] = None,
    ) -> StoredDocument:
        normalized, data_path, meta_path = self._safe_disk_paths(tenant_id, object_key)
        with self._lock:
            if not data_path.exists() or not meta_path.exists():
                raise DocumentNotFoundError(f"Document not found: {normalized}")
            meta = self._deserialize_meta(meta_path.read_bytes())
            raw = data_path.read_bytes()
            actual_sha = compute_sha256(raw)
            if actual_sha != meta.sha256:
                raise ChecksumMismatchError(f"Stored document checksum failed for {normalized}.")
            if verify_sha256 and actual_sha.lower() != verify_sha256.strip().lower():
                raise ChecksumMismatchError(f"SHA-256 mismatch for {normalized}: expected {verify_sha256}, got {actual_sha}.")
            return StoredDocument(metadata=meta, data=raw)

    def delete(self, tenant_id: str, object_key: str) -> bool:
        _, data_path, meta_path = self._safe_disk_paths(tenant_id, object_key)
        with self._lock:
            existed = data_path.exists() or meta_path.exists()
            data_path.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            return existed

    def list_keys(self, tenant_id: str, prefix: str = "") -> List[DocumentMetadata]:
        tid = (tenant_id or "").strip()
        if not tid or not _SAFE_ID_RE.match(tid):
            raise TenantPathViolationError(f"Invalid tenant_id: {tenant_id!r}")
        tenant_root = (self._root / tid).resolve()
        if not tenant_root.exists():
            return []
        full_prefix = f"{tid}/{prefix.lstrip('/')}" if prefix else f"{tid}/"
        out: List[DocumentMetadata] = []
        with self._lock:
            for meta_file in sorted(tenant_root.rglob("*.meta.json")):
                try:
                    meta = self._deserialize_meta(meta_file.read_bytes())
                except Exception:
                    continue
                if meta.object_key.startswith(full_prefix):
                    out.append(meta)
        return out


def cleanup_orphaned_uploads(
    storage: DocumentStorage,
    tenant_id: str,
    referenced_keys: Iterable[str],
    *,
    min_age_seconds: int = 3600,
    now: Optional[datetime] = None,
) -> List[str]:
    ref_set = set(referenced_keys)
    cutoff_ref = now or datetime.now(timezone.utc)
    deleted: List[str] = []
    for meta in storage.list_keys(tenant_id):
        if meta.object_key in ref_set:
            continue
        age = (cutoff_ref - meta.created_at).total_seconds()
        if age >= min_age_seconds:
            if storage.delete(tenant_id, meta.object_key):
                deleted.append(meta.object_key)
    return deleted
