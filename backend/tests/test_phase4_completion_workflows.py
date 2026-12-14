"""Phase 4 completion workflows: Cycle Counts, Hybrid Demand Forecasts, RFQ Quote Submission, and Production Shortage Impacts."""

from __future__ import annotations

from pathlib import Path
from typing import Tuple

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app
from app.middleware.context import ROLE_PERMISSION_MAP, HttpError, RequestContext, assert_permission
from app.services.platform_service import PlatformService


def _ctx(
    role: str = "Inventory Manager",
    tenant_id: str = "T001",
    plant_id: str = "P01",
    user_id: str = "USR-TEST-01",
) -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role=role,
        permissions=list(ROLE_PERMISSION_MAP.get(role, [])),
        allowed_plants=["P01", "P02"],
        auth_kind="dev",
    )


def _init_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[RelationalDataStore, PlatformService]:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase4_completion.sqlite")
    store.load_all()
    return store, PlatformService(store)


def test_cycle_counts_create_list_idempotency_rbac_and_erp_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service = _init_service(tmp_path, monkeypatch)
    inv_ctx = _ctx("Inventory Manager")
    auditor_ctx = _ctx("Auditor")
    other_tenant_ctx = _ctx("Inventory Manager", tenant_id="T999")

    assert_permission(inv_ctx, "inventory.cycle_count.view")
    assert_permission(inv_ctx, "inventory.cycle_count.request")
    assert_permission(auditor_ctx, "inventory.cycle_count.view")
    with pytest.raises(HttpError) as exc_rbac:
        assert_permission(auditor_ctx, "inventory.cycle_count.request")
    assert exc_rbac.value.status_code == 403

    before_stock = sum(
        float(s.get("on_hand_qty") or 0)
        for s in store.get_table("inventory_stock")
        if s.get("tenant_id") == "T001" and s.get("plant_id") == "P01" and s.get("material_id") == "MAT-0001"
    )

    created = service.create_cycle_count(
        {
            "materialId": "MAT-0001",
            "locationId": "LOC-W01-ESD",
            "countedQty": 120.5,
            "plantId": "P01",
        },
        inv_ctx,
        idempotency_key="cc-idem-001",
    )
    assert created["countId"].startswith("CNT-")
    assert created["countedQty"] == 120.5
    assert created["reconciliationStatus"] in ("MATCHED", "PENDING_ERP_RECONCILIATION")

    # Idempotent replay returns same countId
    replayed = service.create_cycle_count(
        {
            "materialId": "MAT-0001",
            "locationId": "LOC-W01-ESD",
            "countedQty": 120.5,
            "plantId": "P01",
        },
        inv_ctx,
        idempotency_key="cc-idem-001",
    )
    assert replayed["countId"] == created["countId"]

    # ERP retains financial stock write-off authority: on_hand_qty unchanged
    after_stock = sum(
        float(s.get("on_hand_qty") or 0)
        for s in store.get_table("inventory_stock")
        if s.get("tenant_id") == "T001" and s.get("plant_id") == "P01" and s.get("material_id") == "MAT-0001"
    )
    assert after_stock == before_stock

    listed = service.get_cycle_counts("P01", inv_ctx)
    assert any(item["countId"] == created["countId"] for item in listed["items"])
    assert listed["summary"]["totalCounts"] >= 1

    # Cross-tenant material lookup fails closed
    with pytest.raises(HttpError) as exc_tenant:
        service.create_cycle_count(
            {"materialId": "MAT-0001", "locationId": "LOC-W01-ESD", "countedQty": 10},
            other_tenant_ctx,
        )
    assert exc_tenant.value.status_code == 404


def test_demand_forecasts_hybrid_calculation_and_rbac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, service = _init_service(tmp_path, monkeypatch)
    inv_ctx = _ctx("Inventory Manager")
    buyer_ctx = _ctx("Buyer / Procurement User")

    assert_permission(inv_ctx, "inventory.forecast.view")
    with pytest.raises(HttpError) as exc_rbac:
        assert_permission(buyer_ctx, "inventory.forecast.view")
    assert exc_rbac.value.status_code == 403

    res = service.get_demand_forecasts("P01", inv_ctx)
    assert res["methodology"] == "DETERMINISTIC_HYBRID_BOM_ORDER_HISTORICAL"
    assert res["summary"]["materialsEvaluated"] > 0
    first = res["items"][0]
    assert "hybridForecastQty" in first
    assert "projectedNetPosition" in first
    assert "recommendedReorderQty" in first
    assert first["riskLevel"] in ("HIGH", "MEDIUM", "LOW")


def test_rfq_quote_submission_award_and_production_readiness_impacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service = _init_service(tmp_path, monkeypatch)
    buyer_ctx = _ctx("Buyer / Procurement User")
    other_tenant_buyer = _ctx("Buyer / Procurement User", tenant_id="T999")

    assert_permission(buyer_ctx, "quotation.submit")

    rfq = service.create_rfq(
        {"materialId": "MAT-0001", "quantity": 250, "deadline": "2026-12-30", "plantId": "P01"},
        buyer_ctx,
    )
    rfq_id = rfq["id"]
    suppliers = [s for s in store.get_table("suppliers") if s.get("tenant_id") == "T001"]
    assert len(suppliers) >= 1
    sup_id = suppliers[0]["supplier_id"]

    quote = service.submit_rfq_quote(
        rfq_id,
        {
            "supplierId": sup_id,
            "unitPrice": 495.0,
            "leadTimeDays": 3,
            "freight": 5.0,
            "dutyTax": 10.0,
        },
        buyer_ctx,
        idempotency_key="qt-idem-001",
    )
    assert quote["quoteId"].startswith("QT-")
    assert quote["landedCost"] == 510.0

    # Idempotent replay
    quote_replay = service.submit_rfq_quote(
        rfq_id,
        {
            "supplierId": sup_id,
            "unitPrice": 495.0,
            "leadTimeDays": 3,
            "freight": 5.0,
            "dutyTax": 10.0,
        },
        buyer_ctx,
        idempotency_key="qt-idem-001",
    )
    assert quote_replay["quoteId"] == quote["quoteId"]

    # Cross-tenant quote submission blocked
    with pytest.raises(HttpError) as exc_cross:
        service.submit_rfq_quote(
            rfq_id,
            {"supplierId": sup_id, "unitPrice": 400.0, "leadTimeDays": 2},
            other_tenant_buyer,
        )
    assert exc_cross.value.status_code == 403

    # Awarding the newly submitted quote creates draft PO and closes RFQ to further quotes
    award = service.create_award_decision(
        {"rfqId": rfq_id, "quoteId": quote["quoteId"], "reason": "Best landed cost"},
        buyer_ctx,
    )
    assert award["poId"].startswith("PO-")

    with pytest.raises(HttpError) as exc_closed:
        service.submit_rfq_quote(
            rfq_id,
            {"supplierId": sup_id, "unitPrice": 450.0, "leadTimeDays": 2},
            buyer_ctx,
        )
    assert exc_closed.value.status_code == 409

    # Production readiness surfaces shortageImpacts & workCenterSummary read-only
    prod = service.get_production_readiness("P01", _ctx("Supply Chain Manager"))
    assert "workCenters" in prod
    assert "workOrders" in prod
    assert "shortageImpacts" in prod
    assert "workCenterSummary" in prod
    assert prod["workCenterSummary"]["workCenterCount"] == len(prod["workCenters"])


def test_phase4_http_api_routes_and_rbac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ALLOW_DEV_IMPERSONATION", "true")
    store = RelationalDataStore(db_path=tmp_path / "phase4_http.sqlite")
    store.load_all()
    app = create_app(store=store)
    with TestClient(app) as client:
        inv_headers = {
            "X-Tenant-Id": "T001",
            "X-Plant-Id": "P01",
            "X-Dev-User-Id": "USR-05",
            "X-Dev-Role": "Inventory Manager",
        }
        auditor_headers = {
            "X-Tenant-Id": "T001",
            "X-Plant-Id": "P01",
            "X-Dev-User-Id": "USR-14",
            "X-Dev-Role": "Auditor",
        }
        buyer_headers = {
            "X-Tenant-Id": "T001",
            "X-Plant-Id": "P01",
            "X-Dev-User-Id": "USR-03",
            "X-Dev-Role": "Buyer / Procurement User",
        }

        # Cycle counts GET + POST + RBAC
        r_cc_get = client.get("/api/v1/inventory/cycle-counts", headers=inv_headers)
        assert r_cc_get.status_code == 200
        assert r_cc_get.json()["ok"] is True

        r_cc_post = client.post(
            "/api/v1/inventory/cycle-counts",
            headers={**inv_headers, "Idempotency-Key": "http-cc-01"},
            json={"materialId": "MAT-0001", "locationId": "LOC-W01-ESD", "countedQty": 99},
        )
        assert r_cc_post.status_code == 201
        assert r_cc_post.json()["data"]["countId"].startswith("CNT-")

        r_cc_auditor = client.post(
            "/api/v1/inventory/cycle-counts",
            headers=auditor_headers,
            json={"materialId": "MAT-0001", "locationId": "LOC-W01-ESD", "countedQty": 10},
        )
        assert r_cc_auditor.status_code == 403

        # Forecasts GET + RBAC
        r_fc = client.get("/api/v1/inventory/forecasts", headers=inv_headers)
        assert r_fc.status_code == 200
        assert r_fc.json()["data"]["methodology"] == "DETERMINISTIC_HYBRID_BOM_ORDER_HISTORICAL"

        r_fc_buyer = client.get("/api/v1/inventory/forecasts", headers=buyer_headers)
        assert r_fc_buyer.status_code == 403

        # Production readiness GET
        r_prod = client.get("/api/v1/production/readiness", headers=inv_headers)
        assert r_prod.status_code == 200
        assert "shortageImpacts" in r_prod.json()["data"]
        assert "workCenterSummary" in r_prod.json()["data"]

        # RFQ quote submission HTTP route
        r_rfq = client.post(
            "/api/v1/procurement/rfqs",
            headers=buyer_headers,
            json={"materialId": "MAT-0001", "quantity": 100, "deadline": "2026-12-30", "plantId": "P01"},
        )
        assert r_rfq.status_code == 201
        rfq_id = r_rfq.json()["data"]["id"]
        sup_id = next(s["supplier_id"] for s in store.get_table("suppliers") if s.get("tenant_id") == "T001")

        r_qt = client.post(
            f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
            headers={**buyer_headers, "Idempotency-Key": "http-qt-01"},
            json={"supplierId": sup_id, "unitPrice": 510, "leadTimeDays": 3, "freight": 5},
        )
        assert r_qt.status_code == 201
        assert r_qt.json()["data"]["landedCost"] == 515.0

        # Agent-generated RFQ draft -> PENDING_HUMAN_APPROVAL -> human approval -> OPEN
        r_draft = client.post(
            "/api/v1/procurement/rfqs/agent-draft",
            headers={**inv_headers, "Idempotency-Key": "http-rfq-draft-01"},
            json={
                "materialId": "MAT-0001",
                "quantity": 75,
                "deadline": "2026-12-30",
                "plantId": "P01",
                "agentRationale": "Low safety stock detected for MAT-0001",
                "recommendedSupplierId": sup_id,
            },
        )
        assert r_draft.status_code == 201
        draft_data = r_draft.json()["data"]
        assert draft_data["status"] == "PENDING_HUMAN_APPROVAL"
        assert draft_data["agentGenerated"] is True
        draft_id = draft_data["id"]

        # Auditor cannot approve agent-generated RFQ
        assert (
            client.post(
                f"/api/v1/procurement/rfqs/{draft_id}/approve-draft",
                headers=auditor_headers,
                json={"decision": "approve"},
            ).status_code
            == 403
        )

        # Buyer approves -> transitions to OPEN
        r_app = client.post(
            f"/api/v1/procurement/rfqs/{draft_id}/approve-draft",
            headers={**buyer_headers, "Idempotency-Key": "http-rfq-app-01"},
            json={"decision": "approve", "reason": "Approved supplier and qty"},
        )
        assert r_app.status_code == 200
        assert r_app.json()["data"]["status"] == "OPEN"

        # Re-deciding an already OPEN draft fails with 409
        assert (
            client.post(
                f"/api/v1/procurement/rfqs/{draft_id}/approve-draft",
                headers={**buyer_headers, "Idempotency-Key": "http-rfq-app-02"},
                json={"decision": "reject", "reason": "Too late"},
            ).status_code
            == 409
        )
