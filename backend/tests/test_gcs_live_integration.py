from __future__ import annotations

import os
import uuid
import pytest

from app.storage import DocumentNotFoundError, GcsDocumentStorage, compute_sha256


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_GCS_TEST") != "1",
    reason="Opt-in live GCS integration test (set RUN_LIVE_GCS_TEST=1 after ADC setup).",
)
def test_live_gcs_controlled_roundtrip_and_cleanup() -> None:
    bucket_name = os.environ.get("GCS_PO_BUCKET", "supplychainmanagment-517007-po-documents")
    project_id = os.environ.get("GCP_PROJECT_ID", "supplychainmanagment-517007")

    storage = GcsDocumentStorage(bucket_name=bucket_name, project_id=project_id)
    tenant_id = "T001"
    document_id = f"STAGE33-TEST-{uuid.uuid4().hex[:10]}"
    filename = "stage33_smoke.txt"
    payload = f"Stage 3.3 live GCS smoke test {document_id}".encode("utf-8")
    expected_sha = compute_sha256(payload)

    meta = storage.put(
        tenant_id,
        document_id,
        filename,
        payload,
        content_type="text/plain",
        expected_sha256=expected_sha,
    )
    try:
        assert meta.object_key == f"{tenant_id}/{document_id}/{filename}"
        assert meta.storage_uri == f"gs://{bucket_name}/{meta.object_key}"
        assert meta.sha256 == expected_sha
        assert meta.size_bytes == len(payload)
        assert meta.custom_metadata.get("tenant_id") == tenant_id
        assert meta.custom_metadata.get("document_id") == document_id

        assert storage.exists(tenant_id, meta.object_key) is True
        head_meta = storage.head(tenant_id, meta.object_key)
        assert head_meta.sha256 == expected_sha

        downloaded = storage.get(tenant_id, meta.object_key, verify_sha256=expected_sha)
        assert downloaded.data == payload
        assert compute_sha256(downloaded.data) == expected_sha
    finally:
        deleted = storage.delete(tenant_id, meta.object_key)
        assert deleted is True

    assert storage.exists(tenant_id, meta.object_key) is False
    with pytest.raises(DocumentNotFoundError):
        storage.head(tenant_id, meta.object_key)
