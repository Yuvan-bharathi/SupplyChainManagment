from __future__ import annotations

import json
from typing import Any, Dict, List
import pytest

from app.extraction import (
    DocumentQualityError,
    ExtractionJobMessage,
    InMemoryExtractionStateStore,
    LocalDocumentExtractor,
    PoExtractionWorker,
    TransientExtractionError,
)
from app.messaging import InMemoryMessagePublisher, PubSubMessagePublisher, PublishError
from app.storage import InMemoryDocumentStorage, compute_sha256


class _FakeFuture:
    def __init__(self, msg_id: str | None = None, exc: Exception | None = None) -> None:
        self._msg_id = msg_id
        self._exc = exc

    def result(self, timeout: float | None = None) -> str:
        if self._exc is not None:
            raise self._exc
        return self._msg_id or "pubsub-1"


class _FakePubSubClient:
    def __init__(self, exc: Exception | None = None) -> None:
        self.calls: List[Dict[str, Any]] = []
        self._exc = exc

    def publish(self, topic: str, data: bytes, **attrs: Any) -> _FakeFuture:
        self.calls.append({"topic": topic, "data": data, "attrs": attrs})
        return _FakeFuture(msg_id=f"ps-{len(self.calls)}", exc=self._exc)


def test_in_memory_and_pubsub_publishers() -> None:
    mem = InMemoryMessagePublisher()
    mid = mem.publish(
        "po-extraction-requested",
        {"document_id": "DOC-1", "tenant_id": "T001"},
        attributes={"tenant_id": "T001"},
        ordering_key="T001:DOC-1",
    )
    assert mid.startswith("mem-")
    assert len(mem.messages) == 1
    assert mem.messages[0].attributes["tenant_id"] == "T001"

    fake_client = _FakePubSubClient()
    ps = PubSubMessagePublisher(project_id="supplychainmanagment-517007", client=fake_client)
    ps_id = ps.publish("po-extraction-requested", {"document_id": "DOC-1"}, attributes={"tenant_id": "T001"})
    assert ps_id == "ps-1"
    assert fake_client.calls[0]["topic"] == "projects/supplychainmanagment-517007/topics/po-extraction-requested"
    assert json.loads(fake_client.calls[0]["data"].decode("utf-8")) == {"document_id": "DOC-1"}

    failing = PubSubMessagePublisher(project_id="supplychainmanagment-517007", client=_FakePubSubClient(RuntimeError("down")))
    with pytest.raises(PublishError):
        failing.publish("po-extraction-requested", {"document_id": "DOC-1"})


def test_local_document_extractor_full_partial_and_corrupt() -> None:
    ext = LocalDocumentExtractor(confidence_threshold=0.8)

    full_json = json.dumps(
        {
            "po_number": "PO-1001",
            "customer_name": "Acme Motors",
            "items": [{"product": "Steel Coil", "quantity": 25}],
        }
    ).encode("utf-8")
    res_full = ext.extract(full_json, filename="po.json", content_type="application/json", tenant_id="T001")
    assert res_full.status == "EXTRACTED"
    assert res_full.missing_fields == []

    # Partial extraction preserves extracted fields and flags missing ones
    partial_json = json.dumps({"po_number": "PO-1002", "items": [{"product": "Steel Coil"}]}).encode("utf-8")
    res_part = ext.extract(partial_json, filename="po2.json", content_type="application/json", tenant_id="T001")
    assert res_part.status == "NEEDS_INFORMATION"
    assert set(res_part.missing_fields) == {"header.customer_name", "items[0].quantity"}
    assert any(f.field_path == "header.po_number" and f.value == "PO-1002" for f in res_part.fields)

    with pytest.raises(DocumentQualityError):
        ext.extract(b"{bad json", filename="bad.json", content_type="application/json", tenant_id="T001")


def test_worker_idempotency_partial_preservation_and_retry_classification() -> None:
    storage = InMemoryDocumentStorage()
    state_store = InMemoryExtractionStateStore()
    worker = PoExtractionWorker(
        storage=storage,
        extractor=LocalDocumentExtractor(),
        state_store=state_store,
        max_concurrency=4,
        max_attempts=3,
    )

    payload = json.dumps(
        {
            "po_number": "PO-2001",
            "customer_name": "Global Motors",
            "items": [{"product": "Gear Box", "quantity": 10}],
        }
    ).encode("utf-8")
    meta = storage.put("T001", "DOC-2001", "po.json", payload, "application/json")
    msg = ExtractionJobMessage(
        document_id="DOC-2001",
        tenant_id="T001",
        plant_id="P01",
        object_key=meta.object_key,
        sha256=meta.sha256,
        attempt=1,
    )

    first = worker.process_message(msg)
    assert first.status == "EXTRACTED"
    assert first.ack is True
    assert first.duplicate_skipped is False

    # Duplicate Pub/Sub delivery must ACK without re-running extraction
    dup = worker.process_message(msg)
    assert dup.ack is True
    assert dup.duplicate_skipped is True
    assert dup.extraction_id == first.extraction_id

    # Partial extraction ACKs immediately as NEEDS_INFORMATION (no OCR retry loop)
    partial_meta = storage.put(
        "T001",
        "DOC-PARTIAL",
        "partial.json",
        json.dumps({"po_number": "PO-2002"}).encode("utf-8"),
        "application/json",
    )
    partial_out = worker.process_message(
        ExtractionJobMessage(
            document_id="DOC-PARTIAL",
            tenant_id="T001",
            plant_id="P01",
            object_key=partial_meta.object_key,
            sha256=partial_meta.sha256,
        )
    )
    assert partial_out.status == "NEEDS_INFORMATION"
    assert partial_out.ack is True
    assert partial_out.requeue is False


def test_worker_transient_retry_exhaustion_and_bounded_batch() -> None:
    class _FlakyExtractor:
        def extract(self, data: bytes, *, filename: str, content_type: str, tenant_id: str):
            raise TransientExtractionError("upstream 503")

    storage = InMemoryDocumentStorage()
    state_store = InMemoryExtractionStateStore()
    worker = PoExtractionWorker(
        storage=storage,
        extractor=_FlakyExtractor(),
        state_store=state_store,
        max_concurrency=3,
        max_attempts=2,
    )
    meta = storage.put("T001", "DOC-FLAKY", "po.txt", b"PO_NUMBER: PO-1", "text/plain")

    attempt1 = worker.process_message(
        ExtractionJobMessage(
            document_id="DOC-FLAKY",
            tenant_id="T001",
            plant_id="P01",
            object_key=meta.object_key,
            sha256=meta.sha256,
            attempt=1,
        )
    )
    assert attempt1.status == "RETRY_PENDING"
    assert attempt1.ack is False
    assert attempt1.requeue is True

    attempt2 = worker.process_message(
        ExtractionJobMessage(
            document_id="DOC-FLAKY",
            tenant_id="T001",
            plant_id="P01",
            object_key=meta.object_key,
            sha256=meta.sha256,
            attempt=2,
        )
    )
    assert attempt2.status == "FAILED"
    assert attempt2.ack is True
    assert attempt2.requeue is False

    # Bounded batch execution over 10 concurrent POs
    ok_worker = PoExtractionWorker(
        storage=storage,
        extractor=LocalDocumentExtractor(),
        state_store=InMemoryExtractionStateStore(),
        max_concurrency=4,
    )
    batch: List[ExtractionJobMessage] = []
    for i in range(10):
        b = json.dumps(
            {
                "po_number": f"PO-B-{i}",
                "customer_name": "Batch Corp",
                "items": [{"product": "Widget", "quantity": i + 1}],
            }
        ).encode("utf-8")
        m = storage.put("T001", f"DOC-B-{i}", f"po_{i}.json", b, "application/json")
        batch.append(
            ExtractionJobMessage(
                document_id=f"DOC-B-{i}",
                tenant_id="T001",
                plant_id="P01",
                object_key=m.object_key,
                sha256=compute_sha256(b),
            )
        )
    outcomes = ok_worker.process_batch(batch)
    assert len(outcomes) == 10
    assert all(o.status == "EXTRACTED" and o.ack for o in outcomes)
