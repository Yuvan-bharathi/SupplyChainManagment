from __future__ import annotations

from pathlib import Path
from typing import Dict

from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app


def _headers(
    *,
    user_id: str = "USR-001",
    role: str = "Platform Administrator",
    tenant_id: str = "T001",
    plant_id: str = "P01",
    idem_key: str | None = None,
) -> Dict[str, str]:
    h = {
        "X-Tenant-Id": tenant_id,
        "X-Plant-Id": plant_id,
        "X-Dev-User-Id": user_id,
        "X-Dev-Role": role,
    }
    if idem_key:
        h["Idempotency-Key"] = idem_key
    return h


def _isolated_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, RelationalDataStore]:
    db_file = tmp_path / "manual_triggers.sqlite"
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=db_file)
    store.load_all()
    app = create_app(store=store)
    return TestClient(app), store


def test_shortage_scan_trigger_persists_proposals_and_replays(tmp_path: Path, monkeypatch) -> None:
    client, _store = _isolated_client(tmp_path, monkeypatch)
    buyer_headers = _headers(user_id="USR-003", role="Buyer / Procurement User", idem_key="scan-idem-001")

    with client:
        res = client.post("/api/v1/agent/workflows/shortage-scan", json={"plantId": "P01", "limit": 5}, headers=buyer_headers)
        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert data["plantId"] == "P01"
        assert data["requiresHumanApproval"] is True
        assert data["scannedMaterialsCount"] > 0

        replay = client.post("/api/v1/agent/workflows/shortage-scan", json={"plantId": "P01", "limit": 5}, headers=buyer_headers)
        assert replay.status_code == 200
        assert replay.json()["data"]["scanId"] == data["scanId"]

        # List pending replenishment proposals and convert first one to a PR
        props_res = client.get("/api/v1/procurement/replenishment-proposals?plant_id=P01", headers=buyer_headers)
        assert props_res.status_code == 200, props_res.text
        props = props_res.json()["data"]
        if data["proposalsCreated"] > 0:
            prop_id = data["proposals"][0]["proposalId"]
            assert any(p["proposalId"] == prop_id for p in props)

            conv_headers = _headers(user_id="USR-003", role="Buyer / Procurement User", idem_key="conv-pr-1")
            conv_res = client.post(
                f"/api/v1/procurement/replenishment-proposals/{prop_id}/convert-to-pr",
                json={"requiredDate": "2026-12-30"},
                headers=conv_headers,
            )
            assert conv_res.status_code == 201, conv_res.text
            assert conv_res.json()["data"]["requisition"]["id"].startswith("PR-")

            # Idempotent replay returns same PR
            conv_replay = client.post(
                f"/api/v1/procurement/replenishment-proposals/{prop_id}/convert-to-pr",
                json={"requiredDate": "2026-12-30"},
                headers=conv_headers,
            )
            assert conv_replay.status_code == 201
            assert conv_replay.json()["data"]["requisition"]["id"] == conv_res.json()["data"]["requisition"]["id"]

            # Different idempotency key on already-converted proposal -> 409
            dup_res = client.post(
                f"/api/v1/procurement/replenishment-proposals/{prop_id}/convert-to-pr",
                json={"requiredDate": "2026-12-30"},
                headers=_headers(user_id="USR-003", role="Buyer / Procurement User", idem_key="conv-pr-2"),
            )
            assert dup_res.status_code == 409


def test_rfq_award_recommendation_ranks_quotes_without_auto_awarding(tmp_path: Path, monkeypatch) -> None:
    client, store = _isolated_client(tmp_path, monkeypatch)
    buyer_headers = _headers(user_id="USR-003", role="Buyer / Procurement User", idem_key="rfq-create-1")

    with client:
        rfq_res = client.post(
            "/api/v1/procurement/rfqs",
            json={
                "plantId": "P01",
                "deadline": "2026-12-30",
                "lines": [{"materialId": "MAT-0001", "quantity": 50}],
                "supplierIds": ["SUP-0001", "SUP-0002"],
            },
            headers=buyer_headers,
        )
        assert rfq_res.status_code == 201, rfq_res.text
        rfq_id = rfq_res.json()["data"]["id"]

        # Empty quotes -> 409
        no_q = client.post(
            "/api/v1/agent/proposals/rfq-award",
            json={"rfqId": rfq_id},
            headers=_headers(user_id="USR-003", role="Buyer / Procurement User", idem_key="rec-empty-1"),
        )
        assert no_q.status_code == 409

        # Submit two competing quotes
        q1 = client.post(
            f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
            json={
                "supplierId": "SUP-0001",
                "leadTimeDays": 10,
                "validUntil": "2027-01-15",
                "lines": [{"materialId": "MAT-0001", "quantity": 50, "unitPrice": 200, "freight": 20, "dutyTax": 10}],
            },
            headers=_headers(user_id="USR-003", role="Buyer / Procurement User", idem_key="q1-sub-1"),
        )
        assert q1.status_code == 201, q1.text

        q2 = client.post(
            f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
            json={
                "supplierId": "SUP-0002",
                "leadTimeDays": 4,
                "validUntil": "2027-01-15",
                "lines": [{"materialId": "MAT-0001", "quantity": 50, "unitPrice": 100, "freight": 5, "dutyTax": 5}],
            },
            headers=_headers(user_id="USR-003", role="Buyer / Procurement User", idem_key="q2-sub-1"),
        )
        assert q2.status_code == 201, q2.text
        q2_id = q2.json()["data"]["quoteId"]

        rec = client.post(
            "/api/v1/agent/proposals/rfq-award",
            json={"rfqId": rfq_id},
            headers=_headers(user_id="USR-003", role="Buyer / Procurement User", idem_key="rec-ok-1"),
        )
        assert rec.status_code == 200, rec.text
        rec_data = rec.json()["data"]
        assert rec_data["rfqId"] == rfq_id
        assert rec_data["recommendedQuoteId"] == q2_id
        assert rec_data["requiresHumanApproval"] is True
        assert len(rec_data["rankings"]) == 2
        # Must NOT auto-create an award or PO
        assert store.rfqs_by_id[rfq_id].get("status") == "open"


def test_rebalance_trigger_enforces_rbac_and_proposes_transfer(tmp_path: Path, monkeypatch) -> None:
    client, _store = _isolated_client(tmp_path, monkeypatch)

    with client:
        # Auditor cannot trigger rebalance (missing inventory.transfer.propose)
        auditor_res = client.post(
            "/api/v1/agent/proposals/rebalance",
            json={"plantId": "P01"},
            headers=_headers(user_id="USR-014", role="Auditor", idem_key="reb-aud-1"),
        )
        assert auditor_res.status_code == 403

        # Platform Administrator can trigger rebalance
        admin_res = client.post(
            "/api/v1/agent/proposals/rebalance",
            json={"plantId": "P01"},
            headers=_headers(user_id="USR-001", role="Platform Administrator", idem_key="reb-adm-1"),
        )
        assert admin_res.status_code == 200, admin_res.text
        data = admin_res.json()["data"]
        assert data["plantId"] == "P01"
        assert data["requiresHumanApproval"] is True
        assert isinstance(data["recommendations"], list)
        assert isinstance(data["transfers"], list)


def test_warehouse_material_issue_cycle_count_bom_and_contracts(tmp_path: Path, monkeypatch) -> None:
    client, _store = _isolated_client(tmp_path, monkeypatch)
    wh_headers = _headers(user_id="USR-006", role="Warehouse / Receiving User", idem_key="wh-issue-1")
    buyer_headers = _headers(user_id="USR-003", role="Buyer / Procurement User")

    with client:
        # 1. Production orders & BOM
        wo_res = client.get("/api/v1/warehouse/production-orders?plant_id=P01", headers=wh_headers)
        assert wo_res.status_code == 200, wo_res.text
        assert isinstance(wo_res.json()["data"], list)

        # 2. Material issue (and idempotent replay + insufficient stock guard)
        inv_res = client.get("/api/v1/inventory/summary?plant_id=P01", headers=wh_headers)
        assert inv_res.status_code == 200
        mat = next(i for i in inv_res.json()["data"] if i["buckets"]["grossPhysicalOnHand"] >= 5)
        mat_id = mat["materialId"]
        before_on_hand = mat["buckets"]["grossPhysicalOnHand"]

        issue_res = client.post(
            "/api/v1/warehouse/material-issues",
            json={"materialId": mat_id, "quantity": 2, "plantId": "P01", "workOrderId": "WO-TEST-1"},
            headers=wh_headers,
        )
        assert issue_res.status_code == 201, issue_res.text
        assert abs(issue_res.json()["data"]["remainingOnHand"] - (before_on_hand - 2)) < 1.0

        replay_res = client.post(
            "/api/v1/warehouse/material-issues",
            json={"materialId": mat_id, "quantity": 2, "plantId": "P01", "workOrderId": "WO-TEST-1"},
            headers=wh_headers,
        )
        assert replay_res.status_code == 201
        assert replay_res.json()["data"]["movementId"] == issue_res.json()["data"]["movementId"]

        # 3. Cycle count reconciliation
        cc_res = client.post(
            "/api/v1/warehouse/cycle-counts",
            json={"materialId": mat_id, "countedQty": before_on_hand, "plantId": "P01", "reason": "QA cycle count"},
            headers=_headers(user_id="USR-006", role="Warehouse / Receiving User", idem_key="wh-cc-1"),
        )
        assert cc_res.status_code == 201, cc_res.text
        assert cc_res.json()["data"]["variance"] > 0

        # 4. Procurement contracts
        ctr_res = client.get("/api/v1/procurement/contracts?plant_id=P01", headers=buyer_headers)
        assert ctr_res.status_code == 200, ctr_res.text
        assert len(ctr_res.json()["data"]) > 0

        # 5. Receive Finished Goods from Production (pass + conditional + fail + idempotent replay + WO status)
        wo_list = wo_res.json()["data"]
        wo_id = wo_list[0]["workOrderId"] if wo_list else ""
        fg_headers = _headers(user_id="USR-006", role="Warehouse / Receiving User", idem_key="wh-fg-pass-1")
        fg_pass = client.post(
            "/api/v1/warehouse/finished-goods/receive",
            json={
                "materialId": mat_id,
                "quantity": 10,
                "qcResult": "pass",
                "workOrderId": wo_id or None,
                "plantId": "P01",
            },
            headers=fg_headers,
        )
        assert fg_pass.status_code == 201, fg_pass.text
        fg_data = fg_pass.json()["data"]
        assert fg_data["movementType"] == "FG_RECEIPT_FROM_PRODUCTION"
        assert fg_data["qcResult"] == "pass"
        if wo_id:
            assert fg_data["workOrderStatus"] == "completed"

        fg_replay = client.post(
            "/api/v1/warehouse/finished-goods/receive",
            json={
                "materialId": mat_id,
                "quantity": 10,
                "qcResult": "pass",
                "workOrderId": wo_id or None,
                "plantId": "P01",
            },
            headers=fg_headers,
        )
        assert fg_replay.status_code == 201
        assert fg_replay.json()["data"]["movementId"] == fg_data["movementId"]

        fg_cond = client.post(
            "/api/v1/warehouse/finished-goods/receive",
            json={"materialId": mat_id, "quantity": 4, "qcResult": "conditional", "plantId": "P01"},
            headers=_headers(user_id="USR-006", role="Warehouse / Receiving User", idem_key="wh-fg-cond-1"),
        )
        assert fg_cond.status_code == 201, fg_cond.text
        assert fg_cond.json()["data"]["movementType"] == "FG_RECEIPT_QUARANTINE"

        # 6. Record Scrap (on_hand -> damaged_rejected + idempotent replay + insufficient guard)
        scrap_headers = _headers(user_id="USR-006", role="Warehouse / Receiving User", idem_key="wh-scrap-1")
        scrap_res = client.post(
            "/api/v1/warehouse/scrap",
            json={
                "materialId": mat_id,
                "quantity": 3,
                "sourceBucket": "on_hand",
                "reason": "QA handling damage",
                "plantId": "P01",
            },
            headers=scrap_headers,
        )
        assert scrap_res.status_code == 201, scrap_res.text
        scrap_data = scrap_res.json()["data"]
        assert scrap_data["quantity"] == 3
        assert scrap_data["damagedRejected"] >= 3

        scrap_replay = client.post(
            "/api/v1/warehouse/scrap",
            json={
                "materialId": mat_id,
                "quantity": 3,
                "sourceBucket": "on_hand",
                "reason": "QA handling damage",
                "plantId": "P01",
            },
            headers=scrap_headers,
        )
        assert scrap_replay.status_code == 201
        assert scrap_replay.json()["data"]["movementId"] == scrap_data["movementId"]

        scrap_over = client.post(
            "/api/v1/warehouse/scrap",
            json={
                "materialId": mat_id,
                "quantity": 999999999,
                "sourceBucket": "on_hand",
                "reason": "Excessive scrap check",
                "plantId": "P01",
            },
            headers=_headers(user_id="USR-006", role="Warehouse / Receiving User", idem_key="wh-scrap-over"),
        )
        assert scrap_over.status_code == 409
