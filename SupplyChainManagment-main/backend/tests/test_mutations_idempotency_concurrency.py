from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore, TransactionActor
from app.main import create_app


def _seed_pending_approval(store: RelationalDataStore, approval_id: str, plant_id: str = "P01", tenant_id: str = "T001") -> None:
    store.run_transaction(
        TransactionActor(tenant_id=tenant_id, plant_id=plant_id, user_id="SYSTEM", role="system_seed"),
        "SEED_TEST_APPROVAL",
        lambda tx: (
            tx.upsert(
                "approval_requests",
                {
                    "approval_id": approval_id,
                    "task_id": "TSK-TEST-1",
                    "approver_user_id": "USR-003",
                    "subject_type": "order_promise",
                    "subject_id": "SO-000002",
                    "amount": "50000",
                    "approval_level": "L1",
                    "status": "pending",
                    "decision_reason": "",
                    "requested_at": "2026-12-01 00:00:00",
                    "response_at": "",
                    "due_at": "2026-12-02 00:00:00",
                    "tenant_id": tenant_id,
                    "plant_id": plant_id,
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.set_version(f"approval:{approval_id}", 1),
            tx.on_after_commit(
                lambda: store.approvals_by_id.__setitem__(
                    approval_id,
                    store.get_live_row("approval_requests", approval_id),  # type: ignore[arg-type]
                )
            ),
        ),
    )


def test_all_mutation_endpoints_and_business_rules(tmp_path: Path) -> None:
    db_file = tmp_path / "mut_all.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()
    _seed_pending_approval(store, "APR-PY-REJ", plant_id="P01")
    _seed_pending_approval(store, "APR-PY-INFO", plant_id="P01")

    app = create_app(store)
    with TestClient(app) as client:
        p01_ord = {"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-001", "X-Dev-Role": "Order Manager"}
        p01_inv = {"X-Plant-Id": "P01", "X-Dev-Role": "Inventory Manager"}
        p01_buy = {"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-003", "X-Dev-Role": "Buyer / Procurement User"}
        p01_wh = {"X-Plant-Id": "P01", "X-Dev-Role": "Warehouse / Receiving User"}
        p01_mgr = {"X-Plant-Id": "P01", "X-Dev-Role": "Supply Chain Manager"}
        p01_adm = {"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-001", "X-Dev-Role": "Platform Administrator"}

        # 1. Create order -> immediate lineCount/totalUnits -> validate order
        ord_res = client.post(
            "/api/v1/orders",
            headers=p01_ord,
            json={"customerPoNo": "PY/PO/250", "quantity": 250, "plantId": "P01"},
        )
        assert ord_res.status_code == 201
        ord_data = ord_res.json()["data"]
        assert ord_data["lineCount"] == 1
        assert ord_data["totalUnits"] == 250
        order_id = ord_data["id"]

        val_res = client.post(f"/api/v1/orders/{order_id}/validate", headers=p01_ord)
        assert val_res.status_code == 200
        assert val_res.json()["data"]["feasibilityStatus"] == "shortage"
        assert val_res.json()["data"]["status"] == "received"
        assert val_res.json()["data"]["financeGate"]["status"] == "PASS"
        assert val_res.json()["data"]["version"] == 2

        # 2. Transfer proposal -> request execution (idempotent on retry)
        tr_res = client.post(
            "/api/v1/inventory/transfers",
            headers=p01_inv,
            json={"materialId": "MAT-0001", "fromPlant": "P01", "toPlant": "P02", "quantity": 500},
        )
        assert tr_res.status_code == 201
        tr_id = tr_res.json()["data"]["transfer_id"]
        exec_1 = client.post(f"/api/v1/inventory/transfers/{tr_id}/request-execution", headers=p01_inv)
        assert exec_1.status_code == 200
        assert exec_1.json()["data"]["status"] == "execution_requested"
        assert exec_1.json()["data"]["version"] == 2
        exec_2 = client.post(f"/api/v1/inventory/transfers/{tr_id}/request-execution", headers=p01_inv)
        assert exec_2.status_code == 200
        assert exec_2.json()["data"]["version"] == 2

        # 3. RFQ -> Award (409 on retry without key) -> Approve PO
        rfq_res = client.post(
            "/api/v1/procurement/rfqs",
            headers=p01_buy,
            json={
                "materialId": "MAT-0001",
                "quantity": 300,
                "deadline": "2026-12-30",
                "quotes": [{"supplierId": "SUP-0001", "unitPrice": 585, "leadTimeDays": 5, "freight": 3.5}],
            },
        )
        assert rfq_res.status_code == 201
        rfq_id = rfq_res.json()["data"]["id"]
        rfq_list = client.get("/api/v1/procurement/rfqs?plant_id=P01&limit=5", headers=p01_buy).json()["data"]["items"]
        quote_id = next(r for r in rfq_list if r["id"] == rfq_id)["quotes"][0]["quoteId"]

        awd_res = client.post(
            "/api/v1/procurement/awards",
            headers=p01_buy,
            json={"rfqId": rfq_id, "quoteId": quote_id, "reason": "Lowest landed cost"},
        )
        assert awd_res.status_code == 201
        po_id = awd_res.json()["data"]["poId"]

        dup_awd = client.post(
            "/api/v1/procurement/awards",
            headers=p01_buy,
            json={"rfqId": rfq_id, "quoteId": quote_id, "reason": "Retry"},
        )
        assert dup_awd.status_code == 409
        assert dup_awd.json()["error"]["code"] == "RFQ_ALREADY_AWARDED"

        po_app = client.post(f"/api/v1/procurement/purchase-orders/{po_id}/approve", headers=p01_adm)
        assert po_app.status_code == 200
        assert po_app.json()["data"]["status"] == "approved"

        # 4. Inbound GRN (quarantined) -> QMS release (idempotent on retry without duplicate movement)
        grn_res = client.post(
            "/api/v1/inbound/receipts",
            headers=p01_wh,
            json={"poId": po_id, "receivedQty": 300, "rejectedQty": 5, "qcResult": "conditional"},
        )
        assert grn_res.status_code == 201
        assert grn_res.json()["data"]["qmsDisposition"] == "QUARANTINE"
        grn_id = grn_res.json()["data"]["id"]

        mov_before = len(store.get_table("inventory_movements"))
        qms_1 = client.post(f"/api/v1/inbound/receipts/{grn_id}/qms-release", headers=p01_mgr)
        assert qms_1.status_code == 200
        assert qms_1.json()["data"]["quarantineReleased"] is True
        assert len(store.get_table("inventory_movements")) == mov_before + 1

        qms_2 = client.post(f"/api/v1/inbound/receipts/{grn_id}/qms-release", headers=p01_mgr)
        assert qms_2.status_code == 200
        assert qms_2.json()["data"]["alreadyReleased"] is True
        assert len(store.get_table("inventory_movements")) == mov_before + 1

        # 5. Logistics booking approval
        shp_res = client.post(
            "/api/v1/logistics/shipments/SHP-000001/approve-booking",
            headers={"X-Plant-Id": "P02", "X-Dev-Role": "Logistics Lead"},
        )
        assert shp_res.status_code == 200
        assert shp_res.json()["data"]["truckBookingApproved"] is True

        # 6. Delegations create + revoke
        dlg_res = client.post(
            "/api/v1/approvals/delegations",
            headers={"X-Plant-Id": "P01", "X-Dev-Role": "Level Approver (DoA)"},
            json={"delegateUserId": "USR-003", "validFrom": "2026-12-01", "validTo": "2026-12-10", "reason": "PTO"},
        )
        assert dlg_res.status_code == 201
        dlg_id = dlg_res.json()["data"]["delegationId"]
        rev_res = client.delete(
            f"/api/v1/approvals/delegations/{dlg_id}",
            headers={"X-Plant-Id": "P01", "X-Dev-Role": "Level Approver (DoA)"},
        )
        assert rev_res.status_code == 200
        assert rev_res.json()["data"]["status"] == "revoked"

        # 7. Exception resolve (idempotent recommendation text) + agent retry
        ex_list = client.get("/api/v1/exceptions?plant_id=P01&limit=1", headers=p01_mgr).json()["data"]["items"]
        ex_id = ex_list[0]["exceptionId"]
        ex_1 = client.post(f"/api/v1/exceptions/{ex_id}/resolve", headers=p01_mgr, json={"reason": "Checked"})
        ex_2 = client.post(f"/api/v1/exceptions/{ex_id}/resolve", headers=p01_mgr, json={"reason": "Checked"})
        assert ex_1.status_code == 200
        assert ex_2.status_code == 200
        assert ex_2.json()["data"]["recommendation"] == ex_1.json()["data"]["recommendation"]

        retry_res = client.post(
            "/api/v1/agent-operations/runs/TSK-000001/retry",
            headers={"X-Plant-Id": "P02", "X-Dev-Role": "Platform Support / Operations"},
        )
        assert retry_res.status_code == 200
        assert retry_res.json()["data"]["status"] == "completed"

        # 8. Admin invite -> assign role -> policy patch
        inv_res = client.post(
            "/api/v1/admin/users",
            headers=p01_adm,
            json={"name": "Py Planner", "email": "py@gwc.internal", "role": "Order Manager", "plantId": "P01"},
        )
        assert inv_res.status_code == 201
        new_uid = inv_res.json()["data"]["user_id"]
        role_res = client.post(
            "/api/v1/admin/roles/assign",
            headers=p01_adm,
            json={"userId": new_uid, "role": "Supply Chain Manager"},
        )
        assert role_res.status_code == 200
        assert role_res.json()["data"]["role"] == "Supply Chain Manager"
        pol_res = client.patch(
            "/api/v1/admin/policies/POL-0001",
            headers=p01_adm,
            json={"limitAmount": "28000000", "active": True},
        )
        assert pol_res.status_code == 200
        assert pol_res.json()["data"]["limit_amount"] == "28000000"

        # 9. Approval decision branches: 422 REASON_REQUIRED, REJECT, 409 APPROVAL_ALREADY_DECIDED, REQUEST_INFO
        p01_apr = {"X-Plant-Id": "P01", "X-Dev-Role": "Order Commitment Approver"}
        assert (
            client.post(
                "/api/v1/approvals/APR-PY-REJ/decisions",
                headers=p01_apr,
                json={"decision": "REJECT", "reason": "   ", "expectedVersion": 1},
            ).status_code
            == 422
        )
        rej = client.post(
            "/api/v1/approvals/APR-PY-REJ/decisions",
            headers=p01_apr,
            json={"decision": "REJECT", "reason": "Margin below floor", "expectedVersion": 1},
        )
        assert rej.status_code == 200
        assert rej.json()["data"]["status"] == "REJECTED"
        assert (
            client.post(
                "/api/v1/approvals/APR-PY-REJ/decisions",
                headers=p01_apr,
                json={"decision": "APPROVE", "reason": "Late", "expectedVersion": 2},
            ).status_code
            == 409
        )
        req_info = client.post(
            "/api/v1/approvals/APR-PY-INFO/decisions",
            headers=p01_apr,
            json={"decision": "REQUEST_INFO", "reason": "Need GST annex", "expectedVersion": 1},
        )
        assert req_info.status_code == 200
        assert req_info.json()["data"]["status"] == "INFO_REQUESTED"

    store.close()


def test_mutation_security_rbac_plant_and_tenant_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "mut_sec.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()
    store.run_transaction(
        TransactionActor(tenant_id="T002", plant_id="P01", user_id="SYSTEM", role="system_seed"),
        "SEED_FOREIGN_MUT_ENTITIES",
        lambda tx: (
            tx.upsert(
                "customer_orders",
                {
                    "order_id": "SO-T002-MUT",
                    "customer_id": "CUS-0001",
                    "customer_po_no": "T2-MUT",
                    "source_document_id": "DOC-T2",
                    "requested_date": "2026-12-28",
                    "promised_date": "",
                    "feasibility_status": "pending",
                    "total_amount": "5000",
                    "currency_code": "INR",
                    "status": "received",
                    "ship_to": "Mumbai",
                    "priority": "normal",
                    "payment_terms": "Net 30",
                    "tenant_id": "T002",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "approval_requests",
                {
                    "approval_id": "APR-T002-MUT",
                    "task_id": "TSK-T2",
                    "approver_user_id": "USR-T2",
                    "subject_type": "order_promise",
                    "subject_id": "SO-T002-MUT",
                    "amount": "5000",
                    "approval_level": "L1",
                    "status": "pending",
                    "decision_reason": "",
                    "requested_at": "2026-12-01 00:00:00",
                    "response_at": "",
                    "due_at": "2026-12-02 00:00:00",
                    "tenant_id": "T002",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.on_after_commit(
                lambda: (
                    store.orders_by_id.__setitem__(
                        "SO-T002-MUT", store.get_live_row("customer_orders", "SO-T002-MUT")  # type: ignore[arg-type]
                    ),
                    store.approvals_by_id.__setitem__(
                        "APR-T002-MUT", store.get_live_row("approval_requests", "APR-T002-MUT")  # type: ignore[arg-type]
                    ),
                )
            ),
        ),
    )

    app = create_app(store)
    with TestClient(app) as client:
        # RBAC denials
        assert (
            client.post(
                "/api/v1/approvals/APR-000181/decisions",
                headers={"X-Plant-Id": "P02", "X-Dev-Role": "Auditor"},
                json={"decision": "APPROVE", "reason": "Test", "expectedVersion": 1},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/admin/users",
                headers={"X-Plant-Id": "P01", "X-Dev-Role": "Order Manager"},
                json={"name": "X", "email": "x@gwc.internal", "role": "Order Manager"},
            ).status_code
            == 403
        )

        # Cross-plant denial: USR-001 (P01-only) cannot mutate P02 entities
        usr1_p01 = {"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-001", "X-Dev-Role": "Order Commitment Approver"}
        assert (
            client.post(
                "/api/v1/approvals/APR-000181/decisions",
                headers=usr1_p01,
                json={"decision": "APPROVE", "reason": "Bypass", "expectedVersion": 1},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/orders/SO-000001/validate",
                headers={"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-001", "X-Dev-Role": "Order Manager"},
            ).status_code
            == 403
        )

        # Cross-tenant denial even for T001 Platform Administrator
        p01_admin = {
            "X-Tenant-Id": "T001",
            "X-Plant-Id": "P01",
            "X-Dev-User-Id": "USR-001",
            "X-Dev-Role": "Platform Administrator",
        }
        assert client.post("/api/v1/orders/SO-T002-MUT/validate", headers=p01_admin).status_code == 403
        assert (
            client.post(
                "/api/v1/approvals/APR-T002-MUT/decisions",
                headers=p01_admin,
                json={"decision": "APPROVE", "reason": "Cross-tenant", "expectedVersion": 1},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/orders",
                headers={**p01_admin, "X-Tenant-Id": "T999"},
                json={"customerPoNo": "BAD-TENANT", "quantity": 10},
            ).status_code
            == 403
        )

        # Production boundary: unauthenticated mutation returns 401 UNAUTHENTICATED even with dev headers
        monkeypatch.setenv("NODE_ENV", "production")
        unauth = client.post(
            "/api/v1/orders",
            headers={"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-001", "X-Dev-Role": "Platform Administrator"},
            json={"customerPoNo": "UNAUTH-PO", "quantity": 10},
        )
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "UNAUTHENTICATED"

    store.close()


def test_scoped_idempotency_and_concurrent_duplicate_requests(tmp_path: Path) -> None:
    # 1. Scoped idempotency + pre-replay authz + hash mismatch
    db_idem = tmp_path / "mut_idem.sqlite"
    store_idem = RelationalDataStore(db_path=db_idem)
    store_idem.load_all()
    _seed_pending_approval(store_idem, "APR-PY-DIFF", plant_id="P01")

    with TestClient(create_app(store_idem)) as client:
        shared_key = "py-shared-key-1"
        usr6_p02 = {
            "X-Tenant-Id": "T001",
            "X-Plant-Id": "P02",
            "X-Dev-User-Id": "USR-006",
            "X-Dev-Role": "Order Commitment Approver",
            "Idempotency-Key": shared_key,
        }
        first = client.post(
            "/api/v1/approvals/APR-000181/decisions",
            headers=usr6_p02,
            json={"decision": "APPROVE", "reason": "USR-006 approved", "expectedVersion": 1},
        )
        assert first.status_code == 200
        assert first.json()["data"]["version"] == 2

        # Cross-user replay must NOT return USR-006's cached response -> hits 409 conflict
        cross_user = client.post(
            "/api/v1/approvals/APR-000181/decisions",
            headers={
                "X-Tenant-Id": "T001",
                "X-Plant-Id": "P02",
                "X-Dev-User-Id": "USR-004",
                "X-Dev-Role": "Order Commitment Approver",
                "Idempotency-Key": shared_key,
            },
            json={"decision": "APPROVE", "reason": "USR-006 approved", "expectedVersion": 1},
        )
        assert cross_user.status_code == 409

        # Authz before cache replay: USR-001 (P01-only) and invalid tenant fail 403
        assert (
            client.post(
                "/api/v1/approvals/APR-000181/decisions",
                headers={
                    "X-Tenant-Id": "T001",
                    "X-Plant-Id": "P01",
                    "X-Dev-User-Id": "USR-001",
                    "X-Dev-Role": "Order Commitment Approver",
                    "Idempotency-Key": shared_key,
                },
                json={"decision": "APPROVE", "reason": "Bypass", "expectedVersion": 1},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/approvals/APR-000181/decisions",
                headers={**usr6_p02, "X-Tenant-Id": "T999"},
                json={"decision": "APPROVE", "reason": "USR-006 approved", "expectedVersion": 1},
            ).status_code
            == 403
        )

        # Cross-target isolation: same key on APR-PY-DIFF executes against APR-PY-DIFF
        diff_target = client.post(
            "/api/v1/approvals/APR-PY-DIFF/decisions",
            headers={**usr6_p02, "X-Plant-Id": "P01"},
            json={"decision": "APPROVE", "reason": "Different target", "expectedVersion": 1},
        )
        assert diff_target.status_code == 200
        assert diff_target.json()["data"]["id"] == "APR-PY-DIFF"

        # Payload mismatch -> 422 IDEMPOTENCY_PAYLOAD_MISMATCH
        mismatch = client.post(
            "/api/v1/approvals/APR-000181/decisions",
            headers=usr6_p02,
            json={"decision": "REJECT", "reason": "Changed", "expectedVersion": 1},
        )
        assert mismatch.status_code == 422
        assert mismatch.json()["error"]["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"
    store_idem.close()

    # 2. Concurrent duplicate requests with same Idempotency-Key -> execute strictly once
    db_conc = tmp_path / "mut_conc.sqlite"
    store_conc = RelationalDataStore(db_path=db_conc)
    store_conc.load_all()
    _seed_pending_approval(store_conc, "APR-CONC-2", plant_id="P01")

    with TestClient(create_app(store_conc)) as conc_client:
        hdrs = {
            "X-Tenant-Id": "T001",
            "X-Plant-Id": "P02",
            "X-Dev-User-Id": "USR-006",
            "X-Dev-Role": "Order Commitment Approver",
            "Idempotency-Key": "conc-key-py-1",
        }
        payload = {"decision": "APPROVE", "reason": "Concurrent fire", "expectedVersion": 1}

        def _fire_same(_: int):
            return conc_client.post("/api/v1/approvals/APR-000181/decisions", headers=hdrs, json=payload)

        with ThreadPoolExecutor(max_workers=5) as pool:
            responses = list(pool.map(_fire_same, range(5)))

        for resp in responses:
            assert resp.status_code == 200
            assert resp.json()["data"]["version"] == 2

        audits = [
            a
            for a in store_conc.persistence.get_audit_entries(50)
            if a["action"] == "DECIDE_APPROVAL" and a["pk_id"] == "APR-000181"
        ]
        assert len(audits) == 1

        # 3. Concurrent conflicting requests WITHOUT Idempotency-Key -> strictly 1 wins (200), 1 gets 409
        def _fire_race(idx: int):
            return conc_client.post(
                "/api/v1/approvals/APR-CONC-2/decisions",
                headers={"X-Tenant-Id": "T001", "X-Plant-Id": "P01", "X-Dev-Role": "Order Commitment Approver"},
                json={"decision": "APPROVE" if idx == 0 else "REJECT", "reason": f"Race {idx}", "expectedVersion": 1},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            race_results = list(pool.map(_fire_race, [0, 1]))
        statuses = sorted(r.status_code for r in race_results)
        assert statuses == [200, 409]
    store_conc.close()


def test_mutation_restart_persistence_and_ts_contract_parity(tmp_path: Path) -> None:
    db_file = tmp_path / "mut_restart.sqlite"
    store_a = RelationalDataStore(db_path=db_file)
    store_a.load_all()

    p01_admin = {
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-001",
        "X-Dev-Role": "Platform Administrator",
    }

    with TestClient(create_app(store_a)) as client_a:
        ord_res = client_a.post(
            "/api/v1/orders",
            headers=p01_admin,
            json={"customerPoNo": "PY-PERSIST-777", "quantity": 320, "plantId": "P01"},
        )
        assert ord_res.status_code == 201
        order_id = ord_res.json()["data"]["id"]
        assert client_a.post(f"/api/v1/orders/{order_id}/validate", headers=p01_admin).status_code == 200

        rfq_id = client_a.post(
            "/api/v1/procurement/rfqs",
            headers=p01_admin,
            json={
                "materialId": "MAT-0001",
                "quantity": 400,
                "deadline": "2026-12-31",
                "quotes": [{"supplierId": "SUP-0001", "unitPrice": 585, "leadTimeDays": 5, "freight": 3.5}],
            },
        ).json()["data"]["id"]
        quote_id = next(
            r
            for r in client_a.get("/api/v1/procurement/rfqs?plant_id=P01&limit=5", headers=p01_admin).json()["data"]["items"]
            if r["id"] == rfq_id
        )["quotes"][0]["quoteId"]
        po_id = client_a.post(
            "/api/v1/procurement/awards",
            headers=p01_admin,
            json={"rfqId": rfq_id, "quoteId": quote_id, "reason": "Persist award"},
        ).json()["data"]["poId"]
        p01_po_approver = {**p01_admin, "X-Dev-User-Id": "USR-003"}
        assert client_a.post(f"/api/v1/procurement/purchase-orders/{po_id}/approve", headers=p01_po_approver).status_code == 200

        grn_id = client_a.post(
            "/api/v1/inbound/receipts",
            headers=p01_admin,
            json={"poId": po_id, "receivedQty": 400, "qcResult": "conditional"},
        ).json()["data"]["id"]
        assert client_a.post(f"/api/v1/inbound/receipts/{grn_id}/qms-release", headers=p01_admin).status_code == 200

        tr_id = client_a.post(
            "/api/v1/inventory/transfers",
            headers=p01_admin,
            json={"materialId": "MAT-0001", "fromPlant": "P01", "toPlant": "P02", "quantity": 111},
        ).json()["data"]["transfer_id"]
        assert client_a.post(f"/api/v1/inventory/transfers/{tr_id}/request-execution", headers=p01_admin).status_code == 200

        dlg_id = client_a.post(
            "/api/v1/approvals/delegations",
            headers=p01_admin,
            json={"delegateUserId": "USR-003", "validFrom": "2026-12-01", "validTo": "2026-12-15", "reason": "Persist"},
        ).json()["data"]["delegationId"]
        assert client_a.delete(f"/api/v1/approvals/delegations/{dlg_id}", headers=p01_admin).status_code == 200

        inv_uid = client_a.post(
            "/api/v1/admin/users",
            headers=p01_admin,
            json={"name": "Persist Py", "email": "persist_py@gwc.internal", "role": "Order Manager", "plantId": "P01"},
        ).json()["data"]["user_id"]
        assert client_a.post("/api/v1/admin/roles/assign", headers=p01_admin, json={"userId": inv_uid, "role": "Supply Chain Manager"}).status_code == 200
        assert client_a.patch("/api/v1/admin/policies/POL-0001", headers=p01_admin, json={"limitAmount": "33000000"}).status_code == 200

        dec_hdrs = {
            "X-Plant-Id": "P02",
            "X-Dev-User-Id": "USR-006",
            "X-Dev-Role": "Order Commitment Approver",
            "Idempotency-Key": "persist-apr-py",
        }
        dec = client_a.post(
            "/api/v1/approvals/APR-000181/decisions",
            headers=dec_hdrs,
            json={"decision": "APPROVE", "reason": "Persisted", "expectedVersion": 1},
        )
        assert dec.status_code == 200
        assert dec.json()["data"]["version"] == 2
    store_a.close()

    # Boot fresh Python store B on the exact same SQLite file
    store_b = RelationalDataStore(db_path=db_file)
    store_b.load_all()
    with TestClient(create_app(store_b)) as client_b:
        reloaded_ord = client_b.get(f"/api/v1/orders/{order_id}", headers=p01_admin)
        assert reloaded_ord.status_code == 200
        assert reloaded_ord.json()["data"]["customerPoNo"] == "PY-PERSIST-777"
        assert reloaded_ord.json()["data"]["feasibilityStatus"] == "shortage"
        assert reloaded_ord.json()["data"]["status"] == "received"
        assert len(reloaded_ord.json()["data"]["feasibilityPlans"]) >= 1
        assert reloaded_ord.json()["data"]["version"] == 2

        rfq_b = next(
            r
            for r in client_b.get("/api/v1/procurement/rfqs?plant_id=P01&limit=10", headers=p01_admin).json()["data"]["items"]
            if r["id"] == rfq_id
        )
        assert rfq_b["status"] == "AWARDED"
        assert rfq_b["linkedPoId"] == po_id

        po_b = next(
            p
            for p in client_b.get("/api/v1/procurement/purchase-orders?plant_id=P01&limit=500", headers=p01_admin).json()["data"]["items"]
            if p["po_id"] == po_id
        )
        assert po_b["status"] == "approved"

        grn_b = next(
            g
            for g in client_b.get("/api/v1/inbound/receipts?plant_id=P01&limit=500", headers=p01_admin).json()["data"]["items"]
            if g["id"] == grn_id
        )
        assert grn_b["status"] == "accepted"

        tr_b = next(
            t
            for t in client_b.get("/api/v1/inventory/transfers?plant_id=P01", headers=p01_admin).json()["data"]
            if t["transfer_id"] == tr_id
        )
        assert tr_b["status"] == "execution_requested"
        assert tr_b["version"] == 2

        dlg_b = next(
            d
            for d in client_b.get("/api/v1/approvals/delegations?plant_id=P01", headers=p01_admin).json()["data"]
            if d["delegationId"] == dlg_id
        )
        assert dlg_b["status"] == "revoked"

        admin_b = client_b.get("/api/v1/admin/overview", headers=p01_admin).json()["data"]
        assert next(u for u in admin_b["users"] if u["user_id"] == inv_uid)["role"] == "Supply Chain Manager"
        assert next(p for p in admin_b["policies"] if p["rule_id"] == "POL-0001")["limit_amount"] == "33000000"

        # Idempotency replay survives restart
        replay = client_b.post(
            "/api/v1/approvals/APR-000181/decisions",
            headers={
                "X-Plant-Id": "P02",
                "X-Dev-User-Id": "USR-006",
                "X-Dev-Role": "Order Commitment Approver",
                "Idempotency-Key": "persist-apr-py",
            },
            json={"decision": "APPROVE", "reason": "Persisted", "expectedVersion": 1},
        )
        assert replay.status_code == 200
        assert replay.json()["data"]["version"] == 2
    store_b.close()


def test_mutation_negative_paths_and_order_quantity_validation(tmp_path: Path) -> None:
    db_file = tmp_path / "neg_paths.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()

    admin_hdrs = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-001",
        "X-Dev-Role": "Platform Administrator",
    }

    with TestClient(create_app(store)) as client:
        # 1. Malformed JSON and non-object JSON body
        bad_json = client.post(
            "/api/v1/orders",
            headers={**admin_hdrs, "Content-Type": "application/json"},
            content="{not-valid-json",
        )
        assert bad_json.status_code == 400
        assert bad_json.json()["error"]["code"] == "INVALID_JSON"

        non_dict_json = client.post(
            "/api/v1/orders",
            headers={**admin_hdrs, "Content-Type": "application/json"},
            content="[1, 2, 3]",
        )
        assert non_dict_json.status_code == 400
        assert non_dict_json.json()["error"]["code"] == "INVALID_JSON"

        # 2. Missing required fields on creation mutations
        assert client.post("/api/v1/inventory/transfers", headers=admin_hdrs, json={"quantity": 10}).json()["error"]["code"] == "INVALID_TRANSFER"
        assert client.post("/api/v1/procurement/rfqs", headers=admin_hdrs, json={"quantity": 100}).json()["error"]["code"] == "INVALID_RFQ"
        assert client.post("/api/v1/inbound/receipts", headers=admin_hdrs, json={"poId": "PO-1"}).json()["error"]["code"] == "INVALID_GRN"
        assert client.post("/api/v1/approvals/delegations", headers=admin_hdrs, json={"delegateTo": "USR-002"}).json()["error"]["code"] == "INVALID_DELEGATION"
        assert client.post("/api/v1/admin/users", headers=admin_hdrs, json={"name": "NoEmail"}).json()["error"]["code"] == "INVALID_USER"

        # 3. 404 on secondary single-entity mutations
        not_found_calls = [
            client.post("/api/v1/orders/SO-MISSING/validate", headers=admin_hdrs),
            client.post("/api/v1/inventory/transfers/TR-MISSING/request-execution", headers=admin_hdrs),
            client.post("/api/v1/procurement/purchase-orders/PO-MISSING/approve", headers=admin_hdrs),
            client.post("/api/v1/inbound/receipts/GRN-MISSING/qms-release", headers=admin_hdrs),
            client.post("/api/v1/logistics/shipments/SHP-MISSING/approve-booking", headers=admin_hdrs),
            client.post("/api/v1/exceptions/EXC-MISSING/resolve", headers=admin_hdrs, json={"resolutionNote": "none"}),
            client.post("/api/v1/agent-tasks/TASK-MISSING/retry", headers=admin_hdrs),
            client.delete("/api/v1/approvals/delegations/DLG-MISSING", headers=admin_hdrs),
            client.patch("/api/v1/admin/users/USR-MISSING/role", headers=admin_hdrs, json={"role": "Supply Chain Manager"}),
            client.patch("/api/v1/admin/policies/POL-MISSING", headers=admin_hdrs, json={"limitAmount": "1000"}),
        ]
        for res in not_found_calls:
            assert res.status_code == 404, f"Expected 404, got {res.status_code}: {res.text}"

        # 4. POST /orders quantity coercion & validation
        r_int = client.post("/api/v1/orders", headers=admin_hdrs, json={"customerPoNo": "QTY-INT", "quantity": 250})
        assert r_int.status_code == 201
        assert r_int.json()["data"]["totalAmount"] == 250 * 14999

        r_float = client.post("/api/v1/orders", headers=admin_hdrs, json={"customerPoNo": "QTY-FLT", "quantity": 12.5})
        assert r_float.status_code == 201
        assert r_float.json()["data"]["totalAmount"] == 187487.5

        r_str = client.post("/api/v1/orders", headers=admin_hdrs, json={"customerPoNo": "QTY-STR", "quantity": "250"})
        assert r_str.status_code == 201
        assert r_str.json()["data"]["totalAmount"] == 250 * 14999

        r_empty = client.post("/api/v1/orders", headers=admin_hdrs, json={"customerPoNo": "QTY-EMPTY", "quantity": "  "})
        assert r_empty.status_code == 201
        assert r_empty.json()["data"]["totalAmount"] == 1000 * 14999

        for bad_qty in ["abc", "NaN", "inf", 0, -5, True]:
            bad_res = client.post(
                "/api/v1/orders",
                headers=admin_hdrs,
                json={"customerPoNo": "QTY-BAD", "quantity": bad_qty},
            )
            assert bad_res.status_code == 400
            assert bad_res.json()["error"]["code"] == "INVALID_ORDER_QUANTITY"

        # 5. POST /orders Idempotency-Key replay (201 same ID) & payload mismatch (422)
        idem_hdrs = {**admin_hdrs, "Idempotency-Key": "ord-idem-neg-1"}
        idem_payload = {"customerPoNo": "ORD-IDEM-1", "quantity": 150, "plantId": "P01"}
        first_ord = client.post("/api/v1/orders", headers=idem_hdrs, json=idem_payload)
        assert first_ord.status_code == 201
        replay_ord = client.post("/api/v1/orders", headers=idem_hdrs, json=idem_payload)
        assert replay_ord.status_code == 201
        assert replay_ord.json()["data"]["id"] == first_ord.json()["data"]["id"]

        mismatch_ord = client.post(
            "/api/v1/orders",
            headers=idem_hdrs,
            json={"customerPoNo": "ORD-IDEM-1", "quantity": 151, "plantId": "P01"},
        )
        assert mismatch_ord.status_code == 422
    store.close()


def test_concurrent_order_idempotency_distinct_creations_and_lock_cleanup(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    import threading
    import time
    from app.routers import mutation_routes

    db_file = tmp_path / "conc_orders.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()

    admin_hdrs = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-001",
        "X-Dev-Role": "Platform Administrator",
    }

    with TestClient(create_app(store)) as client:
        # 1. Concurrent POST /orders with SAME Idempotency-Key -> single order created
        initial_order_count = len(store.orders_by_id)
        same_key_hdrs = {**admin_hdrs, "Idempotency-Key": "conc-ord-key-1"}
        same_payload = {"customerPoNo": "CONC-IDEM-PO", "quantity": 120, "plantId": "P01"}

        def _fire_same_order(_: int):
            return client.post("/api/v1/orders", headers=same_key_hdrs, json=same_payload)

        with ThreadPoolExecutor(max_workers=5) as pool:
            same_responses = list(pool.map(_fire_same_order, range(5)))

        assert all(r.status_code == 201 for r in same_responses)
        returned_ids = {r.json()["data"]["id"] for r in same_responses}
        assert len(returned_ids) == 1
        assert len(store.orders_by_id) == initial_order_count + 1

        # 2. Concurrent creation of 6 distinct orders + 4 distinct RFQs -> unique sequential IDs
        initial_rfq_count = len(store.get_table("rfqs"))

        def _fire_distinct_order(idx: int):
            return client.post(
                "/api/v1/orders",
                headers=admin_hdrs,
                json={"customerPoNo": f"CONC-ORD-{idx}", "quantity": 100 + idx, "plantId": "P01"},
            )

        def _fire_distinct_rfq(idx: int):
            return client.post(
                "/api/v1/procurement/rfqs",
                headers=admin_hdrs,
                json={"materialId": "MAT-0001", "quantity": 200 + idx, "deadline": "2026-12-31"},
            )

        with ThreadPoolExecutor(max_workers=10) as pool:
            ord_futures = [pool.submit(_fire_distinct_order, i) for i in range(6)]
            rfq_futures = [pool.submit(_fire_distinct_rfq, i) for i in range(4)]
            ord_results = [f.result() for f in ord_futures]
            rfq_results = [f.result() for f in rfq_futures]

        assert all(r.status_code == 201 for r in ord_results)
        assert all(r.status_code == 201 for r in rfq_results)
        ord_ids = [r.json()["data"]["id"] for r in ord_results]
        rfq_ids = [r.json()["data"]["id"] for r in rfq_results]
        assert len(set(ord_ids)) == 6
        assert len(set(rfq_ids)) == 4
        assert len(store.orders_by_id) == initial_order_count + 1 + 6
        assert len(store.get_table("rfqs")) == initial_rfq_count + 4

    # 3. Lock registry cleanup & same active lock object reuse
    assert len(mutation_routes._entity_locks) == 0

    observed_lock_ids = []
    entered_first = threading.Event()

    def _hold_lock(is_first: bool):
        with mutation_routes._acquire_entity_lock("test:shared-key"):
            entry = mutation_routes._entity_locks.get("test:shared-key")
            observed_lock_ids.append(id(entry.lock) if entry is not None else None)
            if is_first:
                entered_first.set()
                time.sleep(0.05)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_hold_lock, True)
        entered_first.wait(timeout=2)
        f2 = pool.submit(_hold_lock, False)
        f1.result()
        f2.result()

    assert len(observed_lock_ids) == 2
    assert observed_lock_ids[0] is not None
    assert observed_lock_ids[0] == observed_lock_ids[1]
    assert len(mutation_routes._entity_locks) == 0
    store.close()


def test_mutation_rollback_on_commit_failure_and_nested_rlock(tmp_path: Path) -> None:
    db_file = tmp_path / "rollback_rlock.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()

    admin_hdrs = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-001",
        "X-Dev-Role": "Platform Administrator",
    }
    approver_hdrs = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P02",
        "X-Dev-User-Id": "USR-006",
        "X-Dev-Role": "Order Commitment Approver",
    }

    # 1. Nested run_transaction verifies threading.RLock does not deadlock
    def _outer(tx):
        inner_res = store.run_transaction(
            {"userId": "USR-001", "role": "Platform Administrator"},
            "INNER_TX",
            lambda _inner_tx: "nested-ok",
        )
        return inner_res

    assert store.run_transaction({"userId": "USR-001", "role": "Platform Administrator"}, "OUTER_TX", _outer) == "nested-ok"

    # 2. Injected SQLite commit_transaction failure rolls back memory & SQLite cleanly
    initial_orders_len = len(store.orders_by_id)
    initial_apr_ver = store.versions.get("approval_decisions:APR-000181", 1)
    initial_apr_status = store.approvals_by_id["APR-000181"]["status"]
    orig_commit = store.persistence.commit_transaction

    def _boom_commit(*args, **kwargs):
        raise RuntimeError("Simulated SQLite commit failure")

    store.persistence.commit_transaction = _boom_commit  # type: ignore[method-assign]
    try:
        with TestClient(create_app(store), raise_server_exceptions=False) as client:
            ord_fail = client.post(
                "/api/v1/orders",
                headers=admin_hdrs,
                json={"customerPoNo": "ROLLBACK-PO", "quantity": 50, "plantId": "P01"},
            )
            assert ord_fail.status_code == 500

            apr_fail = client.post(
                "/api/v1/approvals/APR-000181/decisions",
                headers=approver_hdrs,
                json={"decision": "APPROVE", "reason": "Should rollback", "expectedVersion": 1},
            )
            assert apr_fail.status_code == 500
    finally:
        store.persistence.commit_transaction = orig_commit  # type: ignore[method-assign]

    assert len(store.orders_by_id) == initial_orders_len
    assert store.versions.get("approval_decisions:APR-000181", 1) == initial_apr_ver
    assert store.approvals_by_id["APR-000181"]["status"] == initial_apr_status
    store.close()

    # Reopen SQLite to confirm zero persisted partial writes
    reopened = RelationalDataStore(db_path=db_file)
    reopened.load_all()
    assert len(reopened.orders_by_id) == initial_orders_len
    assert reopened.versions.get("approval_decisions:APR-000181", 1) == initial_apr_ver
    assert reopened.approvals_by_id["APR-000181"]["status"] == initial_apr_status
    reopened.close()
