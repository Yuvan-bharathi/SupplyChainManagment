from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.services import document_agent_service as doc_svc


def _headers(tenant_id: str = "T001", user_id: str = "USR-02", role: str = "Order Manager") -> dict[str, str]:
    return {
        "X-Tenant-Id": tenant_id,
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": user_id,
        "X-Dev-Role": role,
    }


def test_document_agent_generate_review_issue_and_pdf_stream(tmp_path, monkeypatch):
    monkeypatch.setattr(doc_svc, "DOCS_ROOT", tmp_path)
    monkeypatch.setattr(doc_svc, "INDEX_FILE", tmp_path / "index.json")

    app = create_app()
    with TestClient(app) as client:
        # 1. Generate Sales Order Confirmation PDF
        gen = client.post(
            "/api/v1/documents/generate",
            json={"docType": "order_confirmation", "entityId": "SO-000001", "orderId": "SO-000001"},
            headers=_headers(),
        )
        assert gen.status_code == 201, gen.text
        doc = gen.json()["data"]
        doc_id = doc["documentId"]
        assert doc["status"] == "draft"
        assert len(doc["sha256"]) == 64

        # 2. Stream PDF bytes
        pdf_res = client.get(f"/api/v1/documents/{doc_id}/file", headers=_headers())
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"] == "application/pdf"
        assert pdf_res.content.startswith(b"%PDF-1.4")

        # 3. Cross-tenant access blocked (403)
        cross = client.get(f"/api/v1/documents/{doc_id}", headers=_headers(tenant_id="T002"))
        assert cross.status_code == 403

        # 4. Approve -> Issue lifecycle
        app_res = client.post(f"/api/v1/documents/{doc_id}/approve", json={"note": "Verified"}, headers=_headers())
        assert app_res.status_code == 200
        assert app_res.json()["data"]["status"] == "approved"

        iss_res = client.post(f"/api/v1/documents/{doc_id}/issue", json={"note": "Sent to customer"}, headers=_headers())
        assert iss_res.status_code == 200
        assert iss_res.json()["data"]["status"] == "issued"

        # 5. GRN with rejectedQty auto-generates companion Debit Note
        grn_gen = client.post(
            "/api/v1/documents/generate",
            json={
                "docType": "goods_receipt_note",
                "entityId": "GRN-TEST-99",
                "extraFacts": {"receivedQty": 100, "acceptedQty": 90, "rejectedQty": 10},
            },
            headers=_headers(user_id="USR-06", role="Warehouse / Receiving User"),
        )
        assert grn_gen.status_code == 201, grn_gen.text
        assert grn_gen.json()["companionDocument"]["docType"] == "debit_note"
