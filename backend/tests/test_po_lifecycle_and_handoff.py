from __future__ import annotations

import io
from typing import Any, Dict, Generator

from fastapi.testclient import TestClient
from openpyxl import Workbook
import pytest

from app.data.data_store import RelationalDataStore, TransactionActor
from app.extraction import (
    ExtractionJobMessage,
    InMemoryExtractionStateStore,
    LocalDocumentExtractor,
    PoExtractionWorker,
    TransientExtractionError,
)
from app.main import create_app
from app.messaging.publisher import InMemoryMessagePublisher
from app.services.po_intake_service import PoIntakeService
from app.storage.document_storage import InMemoryDocumentStorage


def _make_xlsx_bytes(rows: list[list[object]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "PO"
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _make_minimal_text_pdf(lines: list[str]) -> bytes:
    escaped = []
    for i, line in enumerate(lines):
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        dy = "0" if i == 0 else "-16"
        escaped.append(f"0 {dy} Td ({safe}) Tj")
    stream = ("BT /F1 12 Tf 50 750 Td " + " ".join(escaped) + " ET").encode("latin-1")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)


def _seed_store(db_path) -> RelationalDataStore:
    store = RelationalDataStore(db_path=db_path)
    store.load_all()
    store.run_transaction(
        TransactionActor(tenant_id="T001", plant_id="P01", user_id="SYSTEM", role="system_seed"),
        "SEED_PO_LIFECYCLE_TESTS",
        lambda tx: (
            tx.upsert(
                "users_and_roles",
                {
                    "user_id": "USR-OM-LC",
                    "name": "Lifecycle Order Manager",
                    "email": "om-lc@gwc.example",
                    "role": "Order Manager",
                    "is_active": "True",
                    "tenant_id": "T001",
                    "plant_id": "",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "user_plants",
                {
                    "user_id": "USR-OM-LC",
                    "tenant_id": "T001",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.on_after_commit(
                lambda: (
                    store.users_by_id.__setitem__(
                        "USR-OM-LC",
                        store.get_live_row("users_and_roles", "USR-OM-LC"),  # type: ignore[arg-type]
                    ),
                    store.user_plants_by_user_tenant.__setitem__("USR-OM-LC:T001", ["P01"]),
                )
            ),
        ),
    )
    return store


@pytest.fixture(scope="module")
def seeded_lifecycle_app(tmp_path_factory: pytest.TempPathFactory) -> Generator[Dict[str, Any], None, None]:
    mp = pytest.MonkeyPatch()
    mp.delenv("DATABASE_URL", raising=False)
    mp.delenv("AUTH0_DOMAIN", raising=False)
    db_file = tmp_path_factory.mktemp("po_lifecycle") / "po_lifecycle.sqlite"
    store = _seed_store(db_file)
    app = create_app(store)
    with TestClient(app) as client:
        yield {"client": client, "app": app, "store": store}
    store.close()
    mp.undo()


@pytest.fixture()
def lifecycle_env(seeded_lifecycle_app: Dict[str, Any]) -> Dict[str, Any]:
    app = seeded_lifecycle_app["app"]
    storage = InMemoryDocumentStorage()
    publisher = InMemoryMessagePublisher()
    extraction_store = InMemoryExtractionStateStore()
    service = PoIntakeService(
        storage=storage,
        publisher=publisher,
        extraction_state_store=extraction_store,
    )
    worker = PoExtractionWorker(
        storage=storage,
        extractor=LocalDocumentExtractor(confidence_threshold=0.8),
        state_store=extraction_store,
        max_concurrency=2,
        max_attempts=3,
    )
    app.state.po_intake_service = service
    return {
        "client": seeded_lifecycle_app["client"],
        "app": app,
        "store": seeded_lifecycle_app["store"],
        "storage": storage,
        "publisher": publisher,
        "extraction_store": extraction_store,
        "service": service,
        "worker": worker,
    }


def _headers() -> Dict[str, str]:
    return {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-OM-LC",
        "X-Dev-Role": "Order Manager",
    }


def test_e2e_xlsx_upload_worker_extraction_and_customer_order_handoff(lifecycle_env: Dict[str, Any]) -> None:
    client: TestClient = lifecycle_env["client"]
    publisher: InMemoryMessagePublisher = lifecycle_env["publisher"]
    worker: PoExtractionWorker = lifecycle_env["worker"]
    service: PoIntakeService = lifecycle_env["service"]
    store: RelationalDataStore = lifecycle_env["store"]

    xlsx_bytes = _make_xlsx_bytes([
        ["po_number", "customer_name", "product", "quantity"],
        ["PO-LC-2026-01", "Apex Manufacturing", "PRD-001", 30],
    ])
    upload = client.post(
        "/api/v1/po-intake/upload",
        headers=_headers(),
        files={
            "file": (
                "po_full.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        data={"plant_id": "P01"},
    )
    assert upload.status_code == 202, upload.text
    doc_id = upload.json()["data"]["documentId"]
    assert len(publisher.messages) == 1

    pub_payload = publisher.messages[0].payload
    outcome = worker.process_message(
        ExtractionJobMessage(
            document_id=pub_payload["document_id"],
            tenant_id=pub_payload["tenant_id"],
            plant_id=pub_payload["plant_id"],
            object_key=pub_payload["object_key"],
            sha256=pub_payload["sha256"],
            attempt=pub_payload["attempt"],
            correlation_id=pub_payload["correlation_id"],
        )
    )
    assert outcome.ack is True
    assert outcome.status == "EXTRACTED"

    # Document status syncs with extraction result
    doc_res = client.get(f"/api/v1/po-intake/documents/{doc_id}", headers=_headers())
    assert doc_res.status_code == 200
    assert doc_res.json()["data"]["status"] == "EXTRACTED"

    # Duplicate Pub/Sub message delivery is skipped safely
    dup_outcome = worker.process_message(
        ExtractionJobMessage(
            document_id=pub_payload["document_id"],
            tenant_id=pub_payload["tenant_id"],
            plant_id=pub_payload["plant_id"],
            object_key=pub_payload["object_key"],
            sha256=pub_payload["sha256"],
            attempt=2,
            correlation_id=pub_payload["correlation_id"],
        )
    )
    assert dup_outcome.ack is True
    assert dup_outcome.duplicate_skipped is True

    # Customer order handoff creates local customer_orders + workflow + handoff event
    handoff = client.post(
        f"/api/v1/po-intake/documents/{doc_id}/handoff",
        headers=_headers(),
        json={"expectedVersion": 1},
    )
    assert handoff.status_code == 201, handoff.text
    h_data = handoff.json()["data"]
    assert h_data["document"]["status"] == "ORDER_CREATED"
    assert h_data["document"]["linkedOrderId"] == h_data["order"]["id"]
    assert h_data["order"]["customerPoNo"] == "PO-LC-2026-01"
    assert h_data["handoffEvent"]["eventType"] == "ORDER_CREATED_FROM_PO"
    assert len(service.handoff_events) == 1

    # Persisted in local SQLite RelationalDataStore
    order_id = h_data["order"]["id"]
    assert order_id in store.orders_by_id
    assert store.orders_by_id[order_id]["customer_po_no"] == "PO-LC-2026-01"

    # Duplicate handoff is blocked
    dup_handoff = client.post(
        f"/api/v1/po-intake/documents/{doc_id}/handoff",
        headers=_headers(),
        json={},
    )
    assert dup_handoff.status_code == 409
    assert dup_handoff.json()["error"]["code"] == "PO_ALREADY_HANDED_OFF"


def test_e2e_partial_pdf_worker_correction_and_handoff(lifecycle_env: Dict[str, Any]) -> None:
    client: TestClient = lifecycle_env["client"]
    publisher: InMemoryMessagePublisher = lifecycle_env["publisher"]
    worker: PoExtractionWorker = lifecycle_env["worker"]

    partial_pdf = _make_minimal_text_pdf([
        "PO Number: PO-PDF-8801",
        "Customer: Global Motors Ltd",
    ])
    upload = client.post(
        "/api/v1/po-intake/upload",
        headers=_headers(),
        files={"file": ("po_partial.pdf", partial_pdf, "application/pdf")},
    )
    assert upload.status_code == 202
    doc_id = upload.json()["data"]["documentId"]

    pub_payload = publisher.messages[0].payload
    outcome = worker.process_message(
        ExtractionJobMessage(
            document_id=pub_payload["document_id"],
            tenant_id=pub_payload["tenant_id"],
            plant_id=pub_payload["plant_id"],
            object_key=pub_payload["object_key"],
            sha256=pub_payload["sha256"],
            attempt=1,
            correlation_id=pub_payload["correlation_id"],
        )
    )
    assert outcome.ack is True
    assert outcome.status == "NEEDS_INFORMATION"

    # Premature handoff while NEEDS_INFORMATION -> 409 PO_NOT_READY_FOR_HANDOFF
    premature = client.post(
        f"/api/v1/po-intake/documents/{doc_id}/handoff",
        headers=_headers(),
        json={},
    )
    assert premature.status_code == 409
    assert premature.json()["error"]["code"] == "PO_NOT_READY_FOR_HANDOFF"

    # Human supplies missing line-item fields -> READY_FOR_VALIDATION (v2)
    corr = client.post(
        f"/api/v1/po-intake/documents/{doc_id}/corrections",
        headers=_headers(),
        json={
            "expectedVersion": 1,
            "corrections": {
                "items[0].product": "PRD-001",
                "items[0].quantity": 15,
            },
        },
    )
    assert corr.status_code == 200
    assert corr.json()["data"]["status"] == "READY_FOR_VALIDATION"
    assert corr.json()["data"]["version"] == 2

    # Re-delivering Pub/Sub message does NOT overwrite human corrections
    redelivery = worker.process_message(
        ExtractionJobMessage(
            document_id=pub_payload["document_id"],
            tenant_id=pub_payload["tenant_id"],
            plant_id=pub_payload["plant_id"],
            object_key=pub_payload["object_key"],
            sha256=pub_payload["sha256"],
            attempt=2,
            correlation_id=pub_payload["correlation_id"],
        )
    )
    assert redelivery.duplicate_skipped is True
    assert redelivery.status == "READY_FOR_VALIDATION"

    # Now handoff succeeds with expectedVersion=2
    handoff = client.post(
        f"/api/v1/po-intake/documents/{doc_id}/handoff",
        headers=_headers(),
        json={"expectedVersion": 2},
    )
    assert handoff.status_code == 201
    assert handoff.json()["data"]["document"]["status"] == "ORDER_CREATED"
    assert handoff.json()["data"]["order"]["customerPoNo"] == "PO-PDF-8801"


def test_transient_worker_retry_and_duplicate_upload_guard(lifecycle_env: Dict[str, Any]) -> None:
    client: TestClient = lifecycle_env["client"]
    storage: InMemoryDocumentStorage = lifecycle_env["storage"]
    publisher: InMemoryMessagePublisher = lifecycle_env["publisher"]
    extraction_store: InMemoryExtractionStateStore = lifecycle_env["extraction_store"]

    class FlakyExtractor:
        def extract(self, data: bytes, *, filename: str, content_type: str, tenant_id: str) -> Any:
            raise TransientExtractionError("Temporary OCR timeout")

    flaky_worker = PoExtractionWorker(
        storage=storage,
        extractor=FlakyExtractor(),
        state_store=extraction_store,
        max_attempts=2,
    )

    pdf_bytes = _make_minimal_text_pdf(["PO Number: PO-RETRY-1", "Customer: Retry Co"])
    upload = client.post(
        "/api/v1/po-intake/upload",
        headers=_headers(),
        files={"file": ("po_retry.pdf", pdf_bytes, "application/pdf")},
    )
    assert upload.status_code == 202

    # Duplicate upload rejected with 409
    dup_upload = client.post(
        "/api/v1/po-intake/upload",
        headers=_headers(),
        files={"file": ("po_retry_copy.pdf", pdf_bytes, "application/pdf")},
    )
    assert dup_upload.status_code == 409
    assert dup_upload.json()["error"]["code"] == "DUPLICATE_PO_DOCUMENT"

    p = publisher.messages[0].payload
    attempt1 = flaky_worker.process_message(
        ExtractionJobMessage(
            document_id=p["document_id"],
            tenant_id=p["tenant_id"],
            plant_id=p["plant_id"],
            object_key=p["object_key"],
            sha256=p["sha256"],
            attempt=1,
            correlation_id=p["correlation_id"],
        )
    )
    assert attempt1.ack is False
    assert attempt1.requeue is True

    attempt2 = flaky_worker.process_message(
        ExtractionJobMessage(
            document_id=p["document_id"],
            tenant_id=p["tenant_id"],
            plant_id=p["plant_id"],
            object_key=p["object_key"],
            sha256=p["sha256"],
            attempt=2,
            correlation_id=p["correlation_id"],
        )
    )
    assert attempt2.ack is True
    assert attempt2.status == "FAILED"
