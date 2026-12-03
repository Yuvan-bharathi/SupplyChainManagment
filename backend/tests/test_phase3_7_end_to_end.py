from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore, TransactionActor
from app.main import create_app
from app.services.platform_service import PlatformService


def test_phase3_7_full_supply_chain_end_to_end_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    End-to-end validation across Phases 3.1 -> 3.6 over real FastAPI HTTP routes:
      3.1: PO -> GRN receipt (usable/quarantine/rejected) -> QMS quarantine release
      3.2: Inter-plant transfer proposal -> DoA approval -> dispatch -> partial/full receipt
      3.3: Customer order creation -> BOM/inventory/capacity feasibility validation + reservation
      3.4: Multi-level DoA PO approval progression + SoD + service-identity guard
      3.5: Shipment creation -> booking approval -> dispatch -> GPS arrival (no POD) -> disputed POD -> human resolution
      3.6: Analytics overview & cross-domain reconciliation report verify healthy end-state
    """
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_7_e2e.sqlite")
    store.load_all()
    service = PlatformService(store)
    now = service._now_str()
    actor = TransactionActor(tenant_id="T37", plant_id="P37A", user_id="SEED", role="System")

    def _seed(tx):
        # Tenant, plants & users for T37
        tx.upsert(
            "tenants",
            {
                "tenant_id": "T37",
                "name": "E2E Tenant 37",
                "status": "active",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        for pid, pname in (("P37A", "E2E Plant A"), ("P37B", "E2E Plant B")):
            tx.upsert(
                "plants",
                {
                    "plant_id": pid,
                    "name": pname,
                    "state": "TN",
                    "tenant_id": "T37",
                    "created_at": now,
                    "updated_at": now,
                },
                None,
            )

        users = [
            ("USR-37-BUY", "Buyer 37", "buyer", "P37A"),
            ("USR-37-PM", "Proc Mgr 37", "procurement_manager", "P37A"),
            ("USR-37-PH", "Plant Head 37", "plant_head", "P37A"),
            ("USR-37-FIN", "Fin Ctrl 37", "finance_controller", "P37A"),
            ("USR-37-WH", "Warehouse 37", "Warehouse / Receiving User", "P37A"),
            ("USR-37-QA", "Quality 37", "quality_engineer", "P37A"),
            ("USR-37-INV", "Planner 37", "planner", "P37A"),
            ("USR-37-INV2", "Planner2 37", "planner", "P37A"),
            ("USR-37-ORD", "Order Desk 37", "order_desk_executive", "P37A"),
            ("USR-37-LM", "Log Mgr 37", "logistics_coordinator", "P37A"),
            ("USR-37-LL", "Log Lead 37", "logistics_lead", "P37A"),
            ("USR-37-SCM", "SCM 37", "Supply Chain Manager", "P37A"),
            ("USR-37-ADM", "Admin 37", "platform_admin", "P37A"),
        ]
        for uid, uname, urole, upid in users:
            tx.upsert(
                "users_and_roles",
                {
                    "user_id": uid,
                    "name": uname,
                    "email": f"{uid.lower()}@t37.local",
                    "role": urole,
                    "tenant_id": "T37",
                    "plant_id": upid,
                    "created_at": now,
                    "updated_at": now,
                },
                None,
            )
            for pid in ("P37A", "P37B"):
                tx.upsert(
                    "user_plants",
                    {
                        "user_id": uid,
                        "plant_id": pid,
                        "tenant_id": "T37",
                        "created_at": now,
                        "updated_at": now,
                    },
                    None,
                )

        # DoA policy rules for T37/P37A purchase_order
        for idx, (lim, role_name) in enumerate(
            ((20_000_000, "procurement_manager"), (50_000_000, "plant_head"), (100_000_000, "finance_controller")),
            start=1,
        ):
            tx.upsert(
                "policy_rules",
                {
                    "rule_id": f"POL-37-{idx}",
                    "action": "po_approval",
                    "limit_amount": str(lim),
                    "approver_role": role_name,
                    "active": "True",
                    "tenant_id": "T37",
                    "plant_id": "P37A",
                    "created_at": now,
                    "updated_at": now,
                },
                None,
            )
        tx.upsert(
            "policy_rules",
            {
                "rule_id": "POL-37-TR",
                "action": "transfer_proposal",
                "limit_amount": "1000000",
                "approver_role": "plant_head",
                "is_active": "True",
                "tenant_id": "T37",
                "plant_id": "P37A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )

        # Material, Product, BOM, WorkCenter, Capacity
        mat_row = {
            "material_id": "MAT-37-01",
            "name": "E2E Display Panel",
            "uom": "PC",
            "standard_cost": "1000",
            "tenant_id": "T37",
            "plant_id": "",
            "created_at": now,
            "updated_at": now,
        }
        prd_row = {
            "product_id": "PRD-37-01",
            "name": "E2E Smartphone",
            "sku": "E2E-SM-01",
            "tenant_id": "T37",
            "plant_id": "",
            "created_at": now,
            "updated_at": now,
        }
        bom_row = {
            "bom_id": "BOM-37-01",
            "product_id": "PRD-37-01",
            "version": "1",
            "is_active": "True",
            "effective_from": "2025-01-01",
            "effective_to": "2027-12-31",
            "tenant_id": "T37",
            "plant_id": "",
            "created_at": now,
            "updated_at": now,
        }
        bom_item_row = {
            "bom_item_id": "BMI-37-01",
            "bom_id": "BOM-37-01",
            "material_id": "MAT-37-01",
            "qty_per_unit": "2",
            "scrap_factor": "0.0",
            "tenant_id": "T37",
            "plant_id": "",
            "created_at": now,
            "updated_at": now,
        }
        wc_row = {
            "work_center_id": "WC-37-01",
            "name": "E2E Assembly Line",
            "plant_id": "P37A",
            "tenant_id": "T37",
            "created_at": now,
            "updated_at": now,
        }
        cal_row = {
            "calendar_id": "CAL-37-01",
            "work_center_id": "WC-37-01",
            "date": "2026-04-10",
            "available_units": "500",
            "planned_units": "100",
            "tenant_id": "T37",
            "plant_id": "P37A",
            "created_at": now,
            "updated_at": now,
        }
        cust_row = {
            "customer_id": "CUS-37-01",
            "name": "E2E Retail Corp",
            "tenant_id": "T37",
            "plant_id": "",
            "created_at": now,
            "updated_at": now,
        }
        car_row = {
            "carrier_id": "CAR-37-01",
            "name": "E2E Express",
            "mode": "road",
            "rating": "4.8",
            "tenant_id": "T37",
            "plant_id": "",
            "created_at": now,
            "updated_at": now,
        }
        pod_doc = {
            "document_id": "DOC-37-POD",
            "workflow_id": "",
            "doc_type": "pod",
            "file_path": "s3://e2e/DOC-37-POD.pdf",
            "document_embedding": "",
            "metadata": "{}",
            "entity_type": "shipment",
            "entity_id": "",
            "tenant_id": "T37",
            "plant_id": "P37A",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("materials", mat_row, None)
        tx.upsert("products", prd_row, None)
        tx.upsert("bill_of_materials", bom_row, None)
        tx.upsert("bom_items", bom_item_row, None)
        tx.upsert("work_centers", wc_row, None)
        tx.upsert("capacity_calendar", cal_row, None)
        tx.upsert("customers", cust_row, None)
        tx.upsert("carriers", car_row, None)
        tx.upsert("trade_documents", pod_doc, None)

        # Approved PO for Phase 3.1 GRN (ordered 100) + High-value PO for Phase 3.4 DoA (60M)
        po_inb = {
            "po_id": "PO-37-INB",
            "rfq_id": "",
            "supplier_id": "SUP-0001",
            "budget_id": "",
            "approval_id": "",
            "total_cost": "100000",
            "currency_code": "INR",
            "status": "approved",
            "tenant_id": "T37",
            "plant_id": "P37A",
            "created_at": now,
            "updated_at": now,
        }
        pol_inb = {
            "po_line_id": "POL-37-INB",
            "po_id": "PO-37-INB",
            "material_id": "MAT-37-01",
            "quantity": "100",
            "unit_price": "1000",
            "promised_date": "2026-04-05",
            "tenant_id": "T37",
            "plant_id": "P37A",
            "created_at": now,
            "updated_at": now,
        }
        po_doa = {
            "po_id": "PO-37-DOA",
            "rfq_id": "",
            "supplier_id": "SUP-0001",
            "budget_id": "",
            "approval_id": "",
            "total_cost": "60000000",
            "currency_code": "INR",
            "status": "pending_approval",
            "tenant_id": "T37",
            "plant_id": "P37A",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("purchase_orders", po_inb, None)
        tx.upsert("purchase_order_lines", pol_inb, None)
        tx.upsert("purchase_orders", po_doa, None)

        # Opening stock at P37A (50 units) + P37B (0 units)
        stk_a = {
            "stock_id": "STK-37-A",
            "location_id": "LOC-P37A-RECV",
            "material_id": "MAT-37-01",
            "lot_id": "",
            "on_hand": "50",
            "allocated": "0",
            "reserved": "0",
            "damaged_rejected": "0",
            "blocked": "0",
            "qc_hold": "0",
            "in_transit": "0",
            "tenant_id": "T37",
            "plant_id": "P37A",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("inventory_stock", stk_a, None)
        tx.upsert(
            "inventory_movements",
            {
                "movement_id": "MOV-37-OPEN",
                "material_id": "MAT-37-01",
                "location_id": "LOC-P37A-RECV",
                "lot_id": "",
                "movement_type": "opening",
                "quantity": "50",
                "reference": "OPEN-37",
                "tenant_id": "T37",
                "plant_id": "P37A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )

        def _after():
            store._build_indexes()

        tx.on_after_commit(_after)

    store.run_transaction(actor, "SEED_PHASE3_7_E2E", _seed)

    app = create_app(store)
    with TestClient(app) as client:
        h_wh = {"X-Dev-User-Id": "USR-37-WH", "X-Dev-Role": "Warehouse / Receiving User", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_qa = {"X-Dev-User-Id": "USR-37-QA", "X-Dev-Role": "Quality User", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_inv = {"X-Dev-User-Id": "USR-37-INV", "X-Dev-Role": "Inventory Manager", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_inv2 = {"X-Dev-User-Id": "USR-37-INV2", "X-Dev-Role": "Inventory Manager", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_ord = {"X-Dev-User-Id": "USR-37-ORD", "X-Dev-Role": "Order Manager", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_scm = {"X-Dev-User-Id": "USR-37-SCM", "X-Dev-Role": "Supply Chain Manager", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_adm = {"X-Dev-User-Id": "USR-37-ADM", "X-Dev-Role": "Platform Administrator", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_pm = {"X-Dev-User-Id": "USR-37-PM", "X-Dev-Role": "Buyer / Procurement User", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_ph = {"X-Dev-User-Id": "USR-37-PH", "X-Dev-Role": "Supply Chain Manager", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_fin = {"X-Dev-User-Id": "USR-37-FIN", "X-Dev-Role": "Finance Approver / User", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_lm = {"X-Dev-User-Id": "USR-37-LM", "X-Dev-Role": "Logistics Manager", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}
        h_ll = {"X-Dev-User-Id": "USR-37-LL", "X-Dev-Role": "Logistics Lead", "X-Tenant-Id": "T37", "X-Plant-Id": "P37A"}

        # --- Phase 3.1: GRN Receipt + QMS Release ---
        r_grn = client.post(
            "/api/v1/inbound/receipts",
            headers={**h_wh, "idempotency-key": "e2e-grn-1"},
            json={
                "poId": "PO-37-INB",
                "poLineId": "POL-37-INB",
                "receivedQty": 100,
                "passedQty": 60,
                "conditionalQty": 30,
                "failedQty": 10,
                "lotNumber": "",
            },
        )
        assert r_grn.status_code == 201
        grn_id = r_grn.json()["data"]["id"]

        r_rel = client.post(
            f"/api/v1/inbound/receipts/{grn_id}/qms-release",
            headers={**h_qa, "idempotency-key": "e2e-qms-1"},
            json={"releasedQty": 30},
        )
        assert r_rel.status_code == 200
        assert r_rel.json()["data"]["remainingHeldQty"] == 0
        # P37A now has on_hand = 50 + 60 + 30 = 140, damaged_rejected = 10, qc_hold = 0

        # --- Phase 3.2: Inter-plant Transfer P37A -> P37B (30 units) ---
        r_tr = client.post(
            "/api/v1/inventory/transfers",
            headers={**h_inv, "idempotency-key": "e2e-tr-1"},
            json={"fromPlant": "P37A", "toPlant": "P37B", "materialId": "MAT-37-01", "quantity": 30},
        )
        assert r_tr.status_code == 201
        tr_id = r_tr.json()["data"]["transfer_id"]
        tr_apr_id = r_tr.json()["data"]["approvalId"]

        r_tr_apr = client.post(
            f"/api/v1/approvals/{tr_apr_id}/decisions",
            headers=h_adm,
            json={"decision": "APPROVE", "reason": "E2E transfer approved", "expectedVersion": 1},
        )
        assert r_tr_apr.status_code == 200, r_tr_apr.text

        r_tr_disp = client.post(
            f"/api/v1/inventory/transfers/{tr_id}/dispatch",
            headers={**h_inv, "idempotency-key": "e2e-tr-disp-1"},
        )
        assert r_tr_disp.status_code == 200
        assert r_tr_disp.json()["data"]["status"] == "in_transit"

        r_tr_recv = client.post(
            f"/api/v1/inventory/transfers/{tr_id}/receive",
            headers={**h_wh, "X-Plant-Id": "P37B", "idempotency-key": "e2e-tr-recv-1"},
            json={"acceptedQty": 25, "damagedQty": 5},
        )
        assert r_tr_recv.status_code == 200
        assert r_tr_recv.json()["data"]["status"] == "executed"
        # P37A now has on_hand = 110, damaged_rejected = 10; P37B has on_hand = 25, damaged_rejected = 5, in_transit = 0

        # --- Phase 3.3: Order Creation + Feasibility Validation (30 units -> needs 60 MAT-37-01 <= 110 on_hand) ---
        r_ord = client.post(
            "/api/v1/orders",
            headers=h_ord,
            json={
                "customerId": "CUS-37-01",
                "plantId": "P37A",
                "productId": "PRD-37-01",
                "quantity": 30,
                "requestedDate": "2026-04-10",
            },
        )
        assert r_ord.status_code == 201
        order_id = r_ord.json()["data"]["id"]

        r_val = client.post(f"/api/v1/orders/{order_id}/validate", headers=h_ord)
        assert r_val.status_code == 200
        assert r_val.json()["data"]["feasibilityStatus"] == "feasible"
        assert r_val.json()["data"]["status"] == "confirmed"

        # --- Phase 3.4: Multi-level DoA on PO-37-DOA (60M -> L1 procurement_manager -> L2 plant_head -> L3 finance_controller) ---
        r_l1 = client.post("/api/v1/procurement/purchase-orders/PO-37-DOA/approve", headers=h_pm)
        assert r_l1.status_code == 200
        assert r_l1.json()["data"]["approvalStatus"] == "PENDING"
        assert r_l1.json()["data"]["approvalLevel"] == "L2"
        po_apr_id = r_l1.json()["data"]["approvalId"]

        r_l2 = client.post(
            f"/api/v1/approvals/{po_apr_id}/decisions",
            headers=h_ph,
            json={"decision": "APPROVE", "reason": "L2 plant head approved", "expectedVersion": store.get_version(f"approval:{po_apr_id}")},
        )
        assert r_l2.status_code == 200, r_l2.text
        assert r_l2.json()["data"]["status"] == "PENDING"
        assert r_l2.json()["data"]["approvalLevel"] == "L3"

        r_l3 = client.post("/api/v1/procurement/purchase-orders/PO-37-DOA/approve", headers=h_fin)
        assert r_l3.status_code == 200
        assert r_l3.json()["data"]["approvalStatus"] == "APPROVED"
        assert r_l3.json()["data"]["status"] == "approved"

        # --- Phase 3.5: Shipment -> Booking -> Dispatch -> GPS Arrival (no POD) -> Disputed POD -> Human Resolution ---
        order_items = store.order_items_by_order_id[order_id]
        item_id = order_items[0]["item_id"]
        r_shp = client.post(
            "/api/v1/logistics/shipments",
            headers={**h_lm, "idempotency-key": "e2e-shp-1"},
            json={
                "orderId": order_id,
                "carrierId": "CAR-37-01",
                "packages": [{"orderItemId": item_id, "quantity": 30}],
            },
        )
        assert r_shp.status_code == 201
        shp_id = r_shp.json()["data"]["shipmentId"]

        r_book = client.post(f"/api/v1/logistics/shipments/{shp_id}/approve-booking", headers=h_ll)
        assert r_book.status_code == 200
        assert r_book.json()["data"]["status"] == "booked"

        r_disp = client.post(
            f"/api/v1/logistics/shipments/{shp_id}/dispatch",
            headers={**h_lm, "idempotency-key": "e2e-disp-1"},
            json={"vehicleNo": "TN01E2E01", "dispatchDate": "2026-04-08"},
        )
        assert r_disp.status_code == 200
        assert r_disp.json()["data"]["status"] == "in_transit"

        r_gps = client.post(
            f"/api/v1/logistics/shipments/{shp_id}/tracking-events",
            headers=h_lm,
            json={
                "location": "Customer Gate",
                "status": "arrived",
                "source": "gps",
                "provider": "FleetGPS",
                "eventTime": "2026-04-09 10:00:00",
                "dedupeKey": "e2e-gps-1",
            },
        )
        assert r_gps.status_code == 201
        assert r_gps.json()["data"]["podCreated"] is False
        assert r_gps.json()["data"]["shipmentStatus"] == "in_transit"

        r_pod = client.post(
            f"/api/v1/logistics/shipments/{shp_id}/pod",
            headers={**h_lm, "idempotency-key": "e2e-pod-1"},
            json={
                "documentId": "DOC-37-POD",
                "signedBy": "Receiver 37",
                "receiverDesignation": "Dock Lead",
                "receiverOrganisation": "E2E Retail Corp",
                "deliveredAt": "2026-04-09 11:00:00",
                "discrepancyStatus": "damaged",
            },
        )
        assert r_pod.status_code == 201
        pod_id = r_pod.json()["data"]["podId"]
        assert r_pod.json()["data"]["shipmentStatus"] == "pod_disputed"

        r_res = client.post(
            f"/api/v1/logistics/pod/{pod_id}/resolve-dispute",
            headers={**h_scm, "idempotency-key": "e2e-res-1"},
            json={"outcome": "CLEARED", "reason": "Outer wrap scuff only; units intact"},
        )
        assert r_res.status_code == 200
        assert r_res.json()["data"]["shipmentStatus"] == "delivered"

        # --- Phase 3.6: Analytics & Reconciliation Verification ---
        r_ov = client.get("/api/v1/analytics/overview?plant_id=P37A", headers=h_scm)
        assert r_ov.status_code == 200
        ov = r_ov.json()["data"]
        assert ov["logistics"]["delivered"] == 1
        assert ov["logistics"]["podsVerified"] == 1
        assert ov["logistics"]["podsDisputed"] == 0
        assert ov["logistics"]["podsPending"] == 0

        r_rec_a = client.get("/api/v1/analytics/reconciliation?plant_id=P37A", headers=h_scm)
        assert r_rec_a.status_code == 200
        rec_a = r_rec_a.json()["data"]
        assert rec_a["inventoryLedger"]["varianceCount"] == 0, rec_a["inventoryLedger"]
        assert rec_a["inventoryLedger"]["unverifiableCount"] == 0, rec_a["inventoryLedger"]
        assert rec_a["inTransit"]["varianceCount"] == 0, rec_a["inTransit"]
        assert rec_a["inTransit"]["unverifiableCount"] == 0, rec_a["inTransit"]
        # Phase 3.3 soft reservation (60.0) is reported separately and does not cause a hard-reservation mismatch
        assert rec_a["reservations"]["mismatchCount"] == 0, rec_a["reservations"]
        assert rec_a["reservations"]["totalHardReservedQty"] == 0.0
        assert rec_a["reservations"]["totalSoftReservedQty"] == 60.0
        assert rec_a["reservations"]["softReservationCount"] == 1
        assert rec_a["inboundPoGrn"]["overReceivedCount"] == 0, rec_a["inboundPoGrn"]
        assert rec_a["outboundOrderShipment"]["overShippedCount"] == 0, rec_a["outboundOrderShipment"]
        assert rec_a["outboundOrderShipment"]["underShippedCount"] == 0, rec_a["outboundOrderShipment"]
        assert rec_a["outboundOrderShipment"]["deliveredWithoutVerifiedPod"] == [], rec_a["outboundOrderShipment"]
        assert rec_a["healthy"] is True, rec_a["summary"]

        r_rec_b = client.get("/api/v1/analytics/reconciliation?plant_id=P37B", headers={**h_scm, "X-Plant-Id": "P37B"})
        assert r_rec_b.status_code == 200
        assert r_rec_b.json()["data"]["healthy"] is True
