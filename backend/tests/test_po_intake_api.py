from __future__ import annotations

import io
from typing import Any, Dict, Generator, Mapping, Optional

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore, TransactionActor
from app.extraction.extractor import ExtractedField, ExtractionResult
from app.extraction.worker import ExtractionRecord, InMemoryExtractionStateStore
from app.main import create_app
from app.messaging.publisher import InMemoryMessagePublisher, MessagePublisher, PublishError
from app.services.po_intake_service import PoIntakeService
from app.storage.document_storage import InMemoryDocumentStorage


def _make_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "PO"
    ws.append(["PO Number", "PO-API-1001"])
    ws.append(["Customer", "Acme Manufacturing"])
    ws.append(["Product", "Quantity", "Unit Price"])
    ws.append(["Industrial Valve", 25, 420.0])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class FailingPublisher(MessagePublisher):
    def publish(
        self,
        topic: str,
        payload: Mapping[str, Any],
        attributes: Optional[Mapping[str, str]] = None,
    ) -> str:
        raise PublishError("Simulated Pub/Sub outage")


def _seed_store(db_path) -> RelationalDataStore:
    store = RelationalDataStore(db_path=db_path)
    store.load_all()
    store.run_transaction(
        TransactionActor(tenant_id="T001", plant_id="P01", user_id="SYSTEM", role="system_seed"),
        "SEED_PO_INTAKE_TESTS",
        lambda tx: (
            tx.upsert(
                "tenants",
                {
                    "tenant_code": "TENANT-TWO",
                    "name": "Tenant Two",
                    "status": "active",
                    "isolation_mode": "shared_rls",
                    "configuration_ref": "",
                    "tenant_id": "T002",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "users_and_roles",
                {
                    "user_id": "USR-OM-1",
                    "name": "Order Manager One",
                    "email": "om1@gwc.example",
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
                    "user_id": "USR-OM-1",
                    "tenant_id": "T001",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "users_and_roles",
                {
                    "user_id": "USR-WH-1",
                    "name": "Warehouse User",
                    "email": "wh1@gwc.example",
                    "role": "Warehouse / Receiving User",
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
                    "user_id": "USR-WH-1",
                    "tenant_id": "T001",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "users_and_roles",
                {
                    "user_id": "USR-OM-T2",
                    "name": "Order Manager Tenant Two",
                    "email": "om2@gwc.example",
                    "role": "Order Manager",
                    "is_active": "True",
                    "tenant_id": "T002",
                    "plant_id": "",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "user_plants",
                {
                    "user_id": "USR-OM-T2",
                    "tenant_id": "T002",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.on_after_commit(
                lambda: (
                    store.users_by_id.__setitem__("USR-OM-1", store.get_live_row("users_and_roles", "USR-OM-1")),  # type: ignore[arg-type]
                    store.users_by_id.__setitem__("USR-WH-1", store.get_live_row("users_and_roles", "USR-WH-1")),  # type: ignore[arg-type]
                    store.users_by_id.__setitem__("USR-OM-T2", store.get_live_row("users_and_roles", "USR-OM-T2")),  # type: ignore[arg-type]
                    store.user_plants_by_user_tenant.__setitem__("USR-OM-1:T001", ["P01"]),
                    store.user_plants_by_user_tenant.__setitem__("USR-WH-1:T001", ["P01"]),
                    store.user_plants_by_user_tenant.__setitem__("USR-OM-T2:T002", ["P01"]),
                )
            ),
        ),
    )
    return store


@pytest.fixture(scope="module")
def seeded_app(tmp_path_factory: pytest.TempPathFactory) -> Generator[Dict[str, Any], None, None]:
    mp = pytest.MonkeyPatch()
    mp.delenv("DATABASE_URL", raising=False)
    mp.delenv("AUTH0_DOMAIN", raising=False)
    db_file = tmp_path_factory.mktemp("po_intake") / "po_intake.sqlite"
    store = _seed_store(db_file)
    app = create_app(store)
    with TestClient(app) as client:
        yield {"client": client, "app": app, "store": store}
    store.close()
    mp.undo()


@pytest.fixture()
def po_api_env(seeded_app: Dict[str, Any]) -> Dict[str, Any]:
    app = seeded_app["app"]
    storage = InMemoryDocumentStorage()
    publisher = InMemoryMessagePublisher()
    extraction_store = InMemoryExtractionStateStore()
    service = PoIntakeService(
        storage=storage,
        publisher=publisher,
        extraction_state_store=extraction_store,
        max_file_bytes=2048,
    )
    app.state.po_intake_service = service
    return {
        "client": seeded_app["client"],
        "app": app,
        "store": seeded_app["store"],
        "storage": storage,
        "publisher": publisher,
        "extraction_store": extraction_store,
        "service": service,
    }


def _om_t1_headers(**extra: str) -> Dict[str, str]:
    headers = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-OM-1",
        "X-Dev-Role": "Order Manager",
    }
    headers.update(extra)
    return headers


def _wh_t1_headers() -> Dict[str, str]:
    return {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-WH-1",
        "X-Dev-Role": "Warehouse / Receiving User",
    }


def _om_t2_headers() -> Dict[str, str]:
    return {
        "X-Tenant-Id": "T002",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-OM-T2",
        "X-Dev-Role": "Order Manager",
    }


def test_upload_valid_pdf_and_xlsx_stores_and_publishes(po_api_env: Dict[str, Any]) -> None:
    client: TestClient = po_api_env["client"]
    storage: InMemoryDocumentStorage = po_api_env["storage"]
    publisher: InMemoryMessagePublisher = po_api_env["publisher"]

    # Small valid PDF-like payload (max_file_bytes=2048 for test)
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
    res_pdf = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(),
        files={"file": ("po_1001.pdf", pdf_bytes, "application/pdf")},
        data={"plant_id": "P01", "source_ref": "email-msg-1"},
    )
    assert res_pdf.status_code == 202, res_pdf.text
    body_pdf = res_pdf.json()
    assert body_pdf["ok"] is True
    doc_pdf = body_pdf["data"]
    assert doc_pdf["status"] == "QUEUED"
    assert doc_pdf["outboxStatus"] == "published"
    assert doc_pdf["tenantId"] == "T001"
    assert doc_pdf["plantId"] == "P01"
    assert doc_pdf["pubsubMessageId"]

    # Verify XLSX upload works too (increase limit for real xlsx)
    po_api_env["service"].max_file_bytes = 1024 * 1024
    xlsx_bytes = _make_xlsx_bytes()
    res_xlsx = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(),
        files={
            "file": (
                "po_1002.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert res_xlsx.status_code == 202, res_xlsx.text
    doc_xlsx = res_xlsx.json()["data"]
    assert doc_xlsx["status"] == "QUEUED"

    # Both objects exist in InMemoryDocumentStorage and both messages in InMemoryMessagePublisher
    assert storage.get("T001", doc_pdf["objectKey"]).data == pdf_bytes
    assert storage.get("T001", doc_xlsx["objectKey"]).data == xlsx_bytes
    assert len(publisher.messages) == 2
    assert publisher.messages[0].payload["document_id"] == doc_pdf["documentId"]
    assert publisher.messages[1].payload["document_id"] == doc_xlsx["documentId"]

    # List & Get endpoints
    list_res = client.get("/api/v1/po-intake/documents", headers=_om_t1_headers())
    assert list_res.status_code == 200
    assert len(list_res.json()["data"]["items"]) == 2

    get_res = client.get(f"/api/v1/po-intake/documents/{doc_pdf['documentId']}", headers=_om_t1_headers())
    assert get_res.status_code == 200
    assert get_res.json()["data"]["fileSha256"] == doc_pdf["fileSha256"]


def test_upload_validation_rejects_bad_type_empty_and_oversized(po_api_env: Dict[str, Any]) -> None:
    client: TestClient = po_api_env["client"]

    # Unsupported extension -> 415
    bad_ext = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(),
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad_ext.status_code == 415
    assert bad_ext.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    # Empty file -> 400
    empty_res = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(),
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert empty_res.status_code == 400
    assert empty_res.json()["error"]["code"] == "EMPTY_FILE"

    # Oversized file (service configured with max_file_bytes=2048) -> 413
    big_res = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(),
        files={"file": ("huge.pdf", b"A" * 2049, "application/pdf")},
    )
    assert big_res.status_code == 413
    assert big_res.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_duplicate_sha256_and_idempotency_key_replay_and_conflict(po_api_env: Dict[str, Any]) -> None:
    client: TestClient = po_api_env["client"]
    payload_a = b"%PDF-1.4\nPO-DUP-TEST-A\n%%EOF\n"
    payload_b = b"%PDF-1.4\nPO-DUP-TEST-B\n%%EOF\n"

    # First upload with Idempotency-Key
    first = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(**{"Idempotency-Key": "idem-upload-1"}),
        files={"file": ("po_a.pdf", payload_a, "application/pdf")},
    )
    assert first.status_code == 202
    first_doc_id = first.json()["data"]["documentId"]

    # Exact replay with same Idempotency-Key and same bytes -> 202 with idempotentReplay=True
    replay = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(**{"Idempotency-Key": "idem-upload-1"}),
        files={"file": ("po_a.pdf", payload_a, "application/pdf")},
    )
    assert replay.status_code == 202
    assert replay.json()["data"]["documentId"] == first_doc_id
    assert replay.json()["data"]["idempotentReplay"] is True

    # Same Idempotency-Key with different bytes -> 409 IDEMPOTENCY_KEY_CONFLICT
    conflict = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(**{"Idempotency-Key": "idem-upload-1"}),
        files={"file": ("po_b.pdf", payload_b, "application/pdf")},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # Different Idempotency-Key (or none) with identical bytes -> 409 DUPLICATE_PO_DOCUMENT
    dup = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(**{"Idempotency-Key": "idem-upload-2"}),
        files={"file": ("po_a_copy.pdf", payload_a, "application/pdf")},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_PO_DOCUMENT"


def test_rbac_and_cross_tenant_isolation(po_api_env: Dict[str, Any]) -> None:
    client: TestClient = po_api_env["client"]
    pdf_bytes = b"%PDF-1.4\nPO-TENANT-1\n%%EOF\n"

    # Warehouse user lacks order.create -> 403 on upload
    wh_upload = client.post(
        "/api/v1/po-intake/upload",
        headers=_wh_t1_headers(),
        files={"file": ("po_wh.pdf", pdf_bytes, "application/pdf")},
    )
    assert wh_upload.status_code == 403

    # Warehouse user lacks order.view -> 403 on list
    wh_list = client.get("/api/v1/po-intake/documents", headers=_wh_t1_headers())
    assert wh_list.status_code == 403

    # Order Manager in T001 uploads document
    created = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(),
        files={"file": ("po_t1.pdf", pdf_bytes, "application/pdf")},
    )
    assert created.status_code == 202
    doc_id = created.json()["data"]["documentId"]

    # Order Manager in T002 cannot see T001's document -> 404
    t2_get = client.get(f"/api/v1/po-intake/documents/{doc_id}", headers=_om_t2_headers())
    assert t2_get.status_code == 404
    assert t2_get.json()["error"]["code"] == "PO_DOCUMENT_NOT_FOUND"

    t2_list = client.get("/api/v1/po-intake/documents", headers=_om_t2_headers())
    assert t2_list.status_code == 200
    assert t2_list.json()["data"]["items"] == []


def test_outbox_durability_when_publisher_fails(po_api_env: Dict[str, Any]) -> None:
    client: TestClient = po_api_env["client"]
    app = po_api_env["app"]
    storage = InMemoryDocumentStorage()
    service = PoIntakeService(
        storage=storage,
        publisher=FailingPublisher(),
        extraction_state_store=InMemoryExtractionStateStore(),
    )
    app.state.po_intake_service = service

    res = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(),
        files={"file": ("po_outbox.pdf", b"%PDF-1.4\nOUTBOX\n%%EOF\n", "application/pdf")},
    )
    assert res.status_code == 202
    doc = res.json()["data"]
    assert doc["status"] == "STORED"
    assert doc["outboxStatus"] == "pending"
    assert doc["pubsubMessageId"] is None
    assert len(service.outbox_events) == 1
    assert service.outbox_events[0]["status"] == "pending"
    assert "Simulated Pub/Sub outage" in service.outbox_events[0]["last_error"]


def test_human_correction_flow_and_version_conflict(po_api_env: Dict[str, Any]) -> None:
    client: TestClient = po_api_env["client"]
    service: PoIntakeService = po_api_env["service"]
    extraction_store: InMemoryExtractionStateStore = po_api_env["extraction_store"]

    upload = client.post(
        "/api/v1/po-intake/upload",
        headers=_om_t1_headers(),
        files={"file": ("po_partial.pdf", b"%PDF-1.4\nPARTIAL\n%%EOF\n", "application/pdf")},
    )
    assert upload.status_code == 202
    doc_id = upload.json()["data"]["documentId"]

    # Simulate worker saving partial extraction (NEEDS_INFORMATION)
    extraction_store.save_record(
        ExtractionRecord(
            extraction_id="EXT-PARTIAL-1",
            tenant_id="T001",
            document_id=doc_id,
            status="NEEDS_INFORMATION",
            attempt_no=1,
            result=ExtractionResult(
                provider="local_pdf_xlsx",
                provider_version="1.0",
                status="NEEDS_INFORMATION",
                overall_confidence=0.6,
                fields=[
                    ExtractedField("header.po_number", "PO-9001", 0.95, 1, "PO-9001"),
                    ExtractedField("header.customer_name", "Acme Co", 0.9, 1, "Acme Co"),
                ],
                missing_fields=["items[0].product", "items[0].quantity"],
                low_confidence_fields=[],
                raw_text="PO-9001 Acme Co",
                page_count=1,
            ),
        )
    )
    service._docs[("T001", doc_id)].status = "NEEDS_INFORMATION"

    detail_before = client.get(
        f"/api/v1/po-intake/documents/{doc_id}/extraction",
        headers=_om_t1_headers(),
    )
    assert detail_before.status_code == 200
    assert detail_before.json()["data"]["status"] == "NEEDS_INFORMATION"
    assert detail_before.json()["data"]["missingFields"] == [
        "items[0].product",
        "items[0].quantity",
    ]

    # Apply human corrections with expectedVersion=1 -> READY_FOR_VALIDATION + version=2
    corr = client.post(
        f"/api/v1/po-intake/documents/{doc_id}/corrections",
        headers=_om_t1_headers(),
        json={
            "expectedVersion": 1,
            "corrections": {
                "items[0].product": "Industrial Valve",
                "items[0].quantity": 10,
            },
        },
    )
    assert corr.status_code == 200, corr.text
    updated = corr.json()["data"]
    assert updated["status"] == "READY_FOR_VALIDATION"
    assert updated["version"] == 2
    assert len(service._docs[("T001", doc_id)].corrections) == 2

    # Stale expectedVersion=1 -> 409 VERSION_CONFLICT
    stale = client.post(
        f"/api/v1/po-intake/documents/{doc_id}/corrections",
        headers=_om_t1_headers(),
        json={
            "expectedVersion": 1,
            "corrections": {"items[0].quantity": 12},
        },
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
