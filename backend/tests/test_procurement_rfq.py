from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.data.data_store import RelationalDataStore
from app.main import create_app
from tests.rfq_helpers import receive_quotes

ADMIN = {"X-Dev-User-Id": "USR-001", "X-Dev-Role": "Platform Administrator", "X-Tenant-Id": "T001"}
BASE = "/api/v1/procurement"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db_file = tmp_path / "procurement.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()
    with TestClient(create_app(store=store)) as client:
        yield client, store, db_file


def _xlsx() -> bytes:
    book = Workbook()
    book.active.title = "Quotation"
    book.active.append(["Item", "Unit price"])
    book.active.append(["MAT-0007", 590.95])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _attach(store, attachment_id, quote_id, file_name, content, tenant="T001", plant="P02"):
    store.persistence.db.execute(
        "INSERT INTO supplier_quote_attachments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (attachment_id, tenant, plant, "RFQ-000001", quote_id, "SUP-0008", file_name,
         "application/octet-stream", len(content), content, "MSG-1", "2025-12-05 10:00:00", "2025-12-05 10:00:00"),
    )


def _create_rfq(client, material="MAT-0007", quantity=25):
    res = client.post(
        f"{BASE}/rfqs",
        headers=ADMIN,
        json={"materialId": material, "quantity": quantity, "deadline": "2026-12-31", "plantId": "P01"},
    )
    assert res.status_code == 201, res.text
    return res.json()["data"]


def test_rfq_without_po_shows_material_from_its_proposal(env):
    client, _, _ = env
    rfq = client.get(f"{BASE}/rfqs/RFQ-000020", headers=ADMIN).json()["data"]
    assert (rfq["materialId"], rfq["targetQuantity"], rfq["linkedPoId"]) == ("MAT-0007", 240, None)


def test_new_rfq_invites_approved_suppliers_and_invents_no_quotes(env):
    client, store, _ = env
    created = _create_rfq(client)
    rfq = client.get(f"{BASE}/rfqs/{created['id']}", headers=ADMIN).json()["data"]
    assert rfq["quotes"] == []
    assert (rfq["materialId"], rfq["targetQuantity"]) == ("MAT-0007", 25)
    approved = {
        r["supplier_id"]
        for r in store.get_table("supplier_materials")
        if r["material_id"] == "MAT-0007" and r["approved"].lower() == "true"
    }
    invited = {s["supplierId"] for s in rfq["invitedSuppliers"]}
    assert invited and invited <= approved
    assert all(s["sentAt"] is None and s["responseStatus"] == "pending" for s in rfq["invitedSuppliers"])


def test_award_after_restart_keeps_material_and_quantity(env):
    client, store, db_file = env
    created = _create_rfq(client)
    quote = receive_quotes(store, created["id"])[0]

    restarted = RelationalDataStore(db_path=db_file)
    restarted.load_all()
    with TestClient(create_app(store=restarted)) as client_b:
        res = client_b.post(
            f"{BASE}/awards", headers=ADMIN, json={"rfqId": created["id"], "quoteId": quote["quote_id"], "reason": "x"}
        )
        assert res.status_code == 201, res.text
        po = client_b.get(f"{BASE}/purchase-orders/{res.json()['data']['poId']}", headers=ADMIN).json()["data"]
    assert po["lines"][0]["materialId"] == "MAT-0007"
    assert po["lines"][0]["quantity"] == 25
    assert po["totalCost"] == 25 * 500
    assert po["approval"]["amountInr"] == 25 * 502


def test_closed_rfq_cannot_be_awarded(env):
    client, store, _ = env
    quote = store.quotes_by_rfq_id["RFQ-000020"][0]
    res = client.post(f"{BASE}/awards", headers=ADMIN, json={"rfqId": "RFQ-000020", "quoteId": quote["quote_id"]})
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "RFQ_NOT_OPEN"


def test_attachments_are_listed_downloaded_and_previewed(env):
    client, store, _ = env
    pdf = b"%PDF-1.4\n%test\n"
    _attach(store, "ATT-1", "QT-000001", "quote.pdf", pdf)
    _attach(store, "ATT-2", "QT-000001", "quote.xlsx", _xlsx())

    listing = client.get(f"{BASE}/quotes/QT-000001/attachments", headers=ADMIN).json()["data"]
    assert listing["storageAvailable"] is True
    assert [a["kind"] for a in listing["items"]] == ["pdf", "excel"]

    rfq = client.get(f"{BASE}/rfqs/RFQ-000001", headers=ADMIN).json()["data"]
    assert {q["quoteId"]: q["attachmentCount"] for q in rfq["quotes"]}["QT-000001"] == 2

    got = client.get(f"{BASE}/attachments/ATT-1/content", headers=ADMIN)
    assert got.content == pdf
    assert got.headers["content-type"] == "application/pdf"
    assert got.headers["x-content-type-options"] == "nosniff"

    preview = client.get(f"{BASE}/attachments/ATT-2/preview", headers=ADMIN).json()["data"]
    assert preview["sheets"][0]["rows"][1] == ["MAT-0007", "590.95"]


def test_attachment_with_wrong_content_is_refused(env):
    client, store, _ = env
    _attach(store, "ATT-3", "QT-000001", "quote.pdf", b"<html><script>alert(1)</script></html>")
    res = client.get(f"{BASE}/attachments/ATT-3/content", headers=ADMIN)
    assert res.status_code == 415


def test_attachment_of_another_tenant_is_not_visible(env):
    client, store, _ = env
    _attach(store, "ATT-4", "QT-000001", "other.pdf", b"%PDF-1.4", tenant="T002")
    assert client.get(f"{BASE}/quotes/QT-000001/attachments", headers=ADMIN).json()["data"]["items"] == []
    assert client.get(f"{BASE}/attachments/ATT-4/content", headers=ADMIN).status_code == 404


def test_attachment_needs_rfq_permission(env):
    client, store, _ = env
    _attach(store, "ATT-5", "QT-000001", "quote.pdf", b"%PDF-1.4")
    headers = {"X-Dev-User-Id": "USR-017", "X-Dev-Role": "Logistics Lead", "X-Tenant-Id": "T001"}
    assert client.get(f"{BASE}/attachments/ATT-5/content", headers=headers).status_code == 403


def test_recommendation_evidence_comes_from_award_rows(env):
    client, _, _ = env
    rfq = client.get(f"{BASE}/rfqs/RFQ-000001", headers=ADMIN).json()["data"]
    approval_id = rfq["recommendationApprovalId"]
    assert approval_id == "APR-000287"

    data = client.get(f"/api/v1/approvals/{approval_id}/evidence", headers=ADMIN).json()["data"]
    rec = data["recommendation"]
    assert rec["recommendedQuoteId"] == "QT-000001"
    assert rec["reason"] == "Lowest landed cost within lead-time need"
    assert rec["requirement"]["materialId"] == "MAT-0007"
    assert next(q for q in rec["quotes"] if q["quoteId"] == "QT-000001")["isLowestCost"] is True
    assert data["approval"]["steps"][0]["approverRole"] == "buyer"


def test_rfq_without_recommendation_has_no_evidence_link(env):
    client, store, _ = env
    created = _create_rfq(client)
    receive_quotes(store, created["id"])
    rfq = client.get(f"{BASE}/rfqs/{created['id']}", headers=ADMIN).json()["data"]
    assert rfq["recommendationApprovalId"] is None
    assert not any(q["isRecommended"] for q in rfq["quotes"])


def test_history_totals_match_the_rows_and_filters_apply(env):
    client, store, _ = env
    data = client.get(f"{BASE}/history", headers=ADMIN).json()["data"]
    summary = data["summary"]
    rfqs = store.get_table("rfqs")
    assert summary["totalRfqs"] == len(rfqs) == len(data["rows"])
    assert summary["byStatus"]["CLOSED_NO_AWARD"] == sum(r["status"] == "closed_no_award" for r in rfqs)
    assert summary["awardApprovals"]["approved"] == sum(
        a["subject_type"] == "award_decision" and a["status"] == "approved" for a in store.get_table("approval_requests")
    )
    invites = store.get_table("rfq_suppliers")
    assert summary["invitations"] == len(invites)
    assert summary["responseRatePct"] == round(100 * sum(i["response_status"] == "quoted" for i in invites) / len(invites), 1)

    one = client.get(f"{BASE}/history?material_id=MAT-0007&supplier_id=SUP-0008", headers=ADMIN).json()["data"]
    assert 0 < one["summary"]["totalRfqs"] < summary["totalRfqs"]
    assert {r["materialId"] for r in one["rows"]} == {"MAT-0007"}
    assert one["summary"]["invitations"] <= one["summary"]["totalRfqs"]

    none = client.get(f"{BASE}/history?date_from=2099-01-01", headers=ADMIN).json()["data"]
    assert none["rows"] == [] and none["summary"]["avgDaysToAward"] is None
    assert client.get(f"{BASE}/history?date_from=yesterday", headers=ADMIN).status_code == 422
