from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore, TransactionActor
from app.main import create_app
from app.middleware.context import HttpError, ROLE_PERMISSION_MAP, RequestContext
from app.services.platform_service import PlatformService


def _ctx(
    user_id: str,
    role: str,
    *,
    tenant_id: str = "T001",
    plant_id: str = "P01",
    auth_kind: str = "dev",
    extra_perms: list[str] | None = None,
) -> RequestContext:
    perms = list(ROLE_PERMISSION_MAP.get(role, []))
    if extra_perms:
        for p in extra_perms:
            if p not in perms:
                perms.append(p)
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role=role,
        permissions=perms,
        allowed_plants=["P01", "P02"] if tenant_id == "T001" else [plant_id],
        auth_kind=auth_kind,
    )


def _seed_logistics_fixtures(
    store: RelationalDataStore,
    service: PlatformService,
    *,
    order_id: str = "SO-35-001",
    order_status: str = "confirmed",
    feasibility_status: str = "feasible",
    tenant_id: str = "T001",
    plant_id: str = "P01",
    item_id: str = "ITM-35-001",
    product_id: str = "PRD-007",
    item_qty: str = "100",
    schedule_id: str = "FSC-35-001",
    carrier_id: str = "CAR-35-01",
    carrier_tenant: str = "T001",
    carrier_plant: str = "",
    pod_doc_id: str = "DOC-35-POD-1",
    non_pod_doc_id: str = "DOC-35-PO-1",
) -> None:
    now = service._now_str()
    actor = TransactionActor(tenant_id=tenant_id, plant_id=plant_id, user_id="SEED", role="System")

    def _tx(tx):
        ord_row = {
            "order_id": order_id,
            "customer_id": "CUS-0006",
            "customer_po_no": f"PO-{order_id}",
            "source_document_id": non_pod_doc_id,
            "requested_date": "2026-02-01",
            "promised_date": "2026-02-01",
            "feasibility_status": feasibility_status,
            "total_amount": "500000",
            "currency_code": "INR",
            "status": order_status,
            "ship_to": "Chennai, TN",
            "priority": "normal",
            "payment_terms": "Net 30",
            "tenant_id": tenant_id,
            "plant_id": plant_id,
            "created_at": now,
            "updated_at": now,
        }
        itm_row = {
            "item_id": item_id,
            "order_id": order_id,
            "product_id": product_id,
            "quantity": item_qty,
            "unit_price": "5000",
            "uom": "PC",
            "line_status": order_status,
            "bom_id": "BOM-0009",
            "tenant_id": tenant_id,
            "plant_id": plant_id,
            "created_at": now,
            "updated_at": now,
        }
        sched_row = {
            "schedule_id": schedule_id,
            "order_item_id": item_id,
            "order_id": order_id,
            "shipment_id": "",
            "planned_quantity": item_qty,
            "requested_date": "2026-02-01",
            "approved_date": "2026-02-01",
            "status": "open",
            "tenant_id": tenant_id,
            "plant_id": plant_id,
            "created_at": now,
            "updated_at": now,
        }
        car_row = {
            "carrier_id": carrier_id,
            "name": "Synthetic Freight",
            "mode": "road",
            "rating": "4.6",
            "tenant_id": carrier_tenant,
            "plant_id": carrier_plant,
            "created_at": now,
            "updated_at": now,
        }
        pod_doc_row = {
            "document_id": pod_doc_id,
            "workflow_id": "",
            "doc_type": "pod",
            "file_path": f"s3://synthetic/{pod_doc_id}.pdf",
            "document_embedding": "",
            "metadata": "{}",
            "entity_type": "shipment",
            "entity_id": "",
            "tenant_id": tenant_id,
            "plant_id": plant_id,
            "created_at": now,
            "updated_at": now,
        }
        non_pod_doc_row = {
            "document_id": non_pod_doc_id,
            "workflow_id": "",
            "doc_type": "customer_po",
            "file_path": f"s3://synthetic/{non_pod_doc_id}.pdf",
            "document_embedding": "",
            "metadata": "{}",
            "entity_type": "customer_order",
            "entity_id": order_id,
            "tenant_id": tenant_id,
            "plant_id": plant_id,
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("customer_orders", ord_row, None)
        tx.upsert("customer_order_items", itm_row, None)
        tx.upsert("order_fulfilment_schedules", sched_row, None)
        tx.upsert("carriers", car_row, None)
        tx.upsert("trade_documents", pod_doc_row, None)
        tx.upsert("trade_documents", non_pod_doc_row, None)

        def _after():
            store.orders_by_id[order_id] = ord_row
            store.push_group(store.order_items_by_order_id, order_id, itm_row)
            store.push_group(store.fulfilment_schedules_by_order_id, order_id, sched_row)
            store.carriers_by_id[carrier_id] = car_row

        tx.on_after_commit(_after)

    store.run_transaction(actor, "SEED_PHASE3_5", _tx)


def _setup_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> tuple[RelationalDataStore, PlatformService]:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / f"{name}.sqlite")
    store.load_all()
    return store, PlatformService(store)


def test_shipment_creation_validation_idempotency_and_booking_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service = _setup_service(tmp_path, monkeypatch, "p35_create_book")
    _seed_logistics_fixtures(store, service)
    _seed_logistics_fixtures(
        store,
        service,
        order_id="SO-35-DRAFT",
        order_status="draft",
        item_id="ITM-35-DRAFT",
        schedule_id="FSC-35-DRAFT",
        carrier_id="CAR-35-XTENANT",
        carrier_tenant="T002",
        pod_doc_id="DOC-35-POD-2",
        non_pod_doc_id="DOC-35-PO-2",
    )

    log_mgr = _ctx("USR-008", "Logistics Manager")
    log_lead = _ctx("USR-009", "Logistics Lead")

    # 1. Invalid order readiness rejection
    with pytest.raises(HttpError) as e_not_ready:
        service.create_shipment(
            {
                "orderId": "SO-35-DRAFT",
                "carrierId": "CAR-35-01",
                "packages": [{"orderItemId": "ITM-35-DRAFT", "quantity": 10}],
            },
            log_mgr,
        )
    assert e_not_ready.value.status_code == 409
    assert e_not_ready.value.code == "ORDER_NOT_READY_FOR_SHIPMENT"

    # 2. Cross-tenant carrier rejection
    with pytest.raises(HttpError) as e_car:
        service.create_shipment(
            {
                "orderId": "SO-35-001",
                "carrierId": "CAR-35-XTENANT",
                "packages": [{"orderItemId": "ITM-35-001", "quantity": 10}],
            },
            log_mgr,
        )
    assert e_car.value.status_code == 403
    assert e_car.value.code == "TENANT_SCOPE_FORBIDDEN"

    # 3. Package order-item and quantity validation
    with pytest.raises(HttpError) as e_bad_item:
        service.create_shipment(
            {
                "orderId": "SO-35-001",
                "carrierId": "CAR-35-01",
                "packages": [{"orderItemId": "ITM-UNKNOWN", "quantity": 10}],
            },
            log_mgr,
        )
    assert e_bad_item.value.status_code == 400
    assert e_bad_item.value.code == "INVALID_PACKAGE_ITEM"

    with pytest.raises(HttpError) as e_over_qty:
        service.create_shipment(
            {
                "orderId": "SO-35-001",
                "carrierId": "CAR-35-01",
                "packages": [{"orderItemId": "ITM-35-001", "quantity": 101}],
            },
            log_mgr,
        )
    assert e_over_qty.value.status_code == 409
    assert e_over_qty.value.code == "PACKAGE_QUANTITY_EXCEEDED"

    # 4. Valid creation + idempotency replay & mismatch
    payload: Dict[str, Any] = {
        "orderId": "SO-35-001",
        "carrierId": "CAR-35-01",
        "packages": [{"orderItemId": "ITM-35-001", "scheduleId": "FSC-35-001", "quantity": 60, "weight": 25.5}],
        "eta": "2026-02-05",
    }
    created = service.create_shipment(payload, log_mgr, idempotency_key="idem-shp-create-1")
    assert created["status"] == "pending_booking"
    assert created["truckBookingApproved"] is False
    assert created["eWayBillNumber"] == "Pending"
    shp_id = created["shipmentId"]
    apr_id = created["approvalId"]

    replayed = service.create_shipment(payload, log_mgr, idempotency_key="idem-shp-create-1")
    assert replayed["shipmentId"] == shp_id

    with pytest.raises(HttpError) as e_mismatch:
        service.create_shipment({**payload, "eta": "2026-02-09"}, log_mgr, idempotency_key="idem-shp-create-1")
    assert e_mismatch.value.status_code == 422
    assert e_mismatch.value.code == "IDEMPOTENCY_PAYLOAD_MISMATCH"

    # 5. get_shipments reports truckBookingApproved == False before approval
    listed = service.get_shipments(plant_id="P01", page=1, limit=1000, ctx=log_mgr)
    row = next(r for r in listed["items"] if r["shipmentNumber"] == shp_id)
    assert row["truckBookingApproved"] is False
    assert row["podStatus"] == "PENDING"

    # 6. Dispatch blocked before approval
    with pytest.raises(HttpError) as e_disp_unbooked:
        service.dispatch_shipment(shp_id, {"vehicleNo": "TN01AB1234"}, log_mgr)
    assert e_disp_unbooked.value.status_code == 409
    assert e_disp_unbooked.value.code == "SHIPMENT_NOT_BOOKED"

    # 7. Centralized booking approval by Logistics Lead
    approved = service.approve_shipment_booking(shp_id, log_lead)
    assert approved["status"] == "booked"
    assert approved["truckBookingApproved"] is True
    assert approved["approvalId"] == apr_id

    # Second shipment for remaining 40 units -> reject via centralized decide_approval
    created2 = service.create_shipment(
        {
            "orderId": "SO-35-001",
            "carrierId": "CAR-35-01",
            "packages": [{"orderItemId": "ITM-35-001", "quantity": 40}],
        },
        log_mgr,
    )
    shp2_id = created2["shipmentId"]
    apr2_id = created2["approvalId"]
    rej = service.decide_approval(
        apr2_id,
        {"decision": "REJECT", "reason": "Carrier unavailable", "expectedVersion": store.get_version(f"approval:{apr2_id}")},
        log_lead,
    )
    assert rej["status"] == "REJECTED"
    assert store.shipments_by_id[shp2_id]["status"] == "rejected"
    with pytest.raises(HttpError) as e_reapprove:
        service.approve_shipment_booking(shp2_id, log_lead)
    assert e_reapprove.value.status_code == 409


def test_dispatch_tracking_gps_boundary_failed_delivery_and_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service = _setup_service(tmp_path, monkeypatch, "p35_dispatch_track")
    _seed_logistics_fixtures(store, service)
    log_mgr = _ctx("USR-008", "Logistics Manager")
    log_lead = _ctx("USR-009", "Logistics Lead")

    created = service.create_shipment(
        {
            "orderId": "SO-35-001",
            "carrierId": "CAR-35-01",
            "packages": [{"orderItemId": "ITM-35-001", "quantity": 50}],
        },
        log_mgr,
    )
    shp_id = created["shipmentId"]
    service.approve_shipment_booking(shp_id, log_lead)

    # 1. Valid dispatch + initial tracking event + idempotency
    dispatched = service.dispatch_shipment(
        shp_id,
        {"dispatchDate": "2026-02-02", "vehicleNo": "TN09XY4321", "lrNumber": "LR-3501"},
        log_mgr,
        idempotency_key="idem-disp-1",
    )
    assert dispatched["status"] == "in_transit"
    assert dispatched["initialTrackingEvent"]["status"] == "picked_up"
    assert len(store.tracking_by_shipment_id[shp_id]) == 1

    # Replay with same key
    assert service.dispatch_shipment(
        shp_id,
        {"dispatchDate": "2026-02-02", "vehicleNo": "TN09XY4321", "lrNumber": "LR-3501"},
        log_mgr,
        idempotency_key="idem-disp-1",
    ) == dispatched

    # Repeated dispatch without same idempotency key fails
    with pytest.raises(HttpError) as e_redisp:
        service.dispatch_shipment(shp_id, {"vehicleNo": "TN09XY4321"}, log_mgr)
    assert e_redisp.value.status_code == 409

    # 2. Cannot cancel once in_transit
    with pytest.raises(HttpError) as e_cancel_intransit:
        service.cancel_shipment(shp_id, {"reason": "Too late"}, log_mgr)
    assert e_cancel_intransit.value.status_code == 409

    # 3. Tracking event deduplication by dedupe_key
    trk1 = service.record_tracking_event(
        shp_id,
        {
            "location": "Nellore Hub",
            "status": "in_transit",
            "source": "carrier_api",
            "provider": "Synthetic Freight",
            "eventTime": "2026-02-03 10:00:00",
            "dedupeKey": "trk-dedupe-1",
        },
        log_mgr,
    )
    assert trk1["deduplicated"] is False
    trk1_dup = service.record_tracking_event(
        shp_id,
        {
            "location": "Nellore Hub",
            "status": "in_transit",
            "source": "carrier_api",
            "provider": "Synthetic Freight",
            "eventTime": "2026-02-03 10:00:00",
            "dedupeKey": "trk-dedupe-1",
        },
        log_mgr,
    )
    assert trk1_dup["deduplicated"] is True
    assert trk1_dup["eventId"] == trk1["eventId"]

    # 4. CRITICAL: GPS arrival updates tracking only; never creates POD or marks delivered
    gps_arr = service.record_tracking_event(
        shp_id,
        {
            "location": "Customer Gate GPS",
            "status": "arrived",
            "source": "gps",
            "provider": "FleetGPS",
            "eventTime": "2026-02-04 09:30:00",
            "dedupeKey": "gps-arr-1",
        },
        log_mgr,
    )
    assert gps_arr["podCreated"] is False
    assert gps_arr["shipmentStatus"] == "in_transit"
    assert store.shipments_by_id[shp_id]["status"] == "in_transit"
    assert store.pod_by_shipment_id.get(shp_id) is None

    # 5. Failed delivery handling
    failed = service.mark_delivery_failed(
        shp_id,
        {"reason": "Receiver warehouse closed", "location": "Customer Gate"},
        log_mgr,
        idempotency_key="idem-fail-1",
    )
    assert failed["status"] == "failed_delivery"
    assert store.shipments_by_id[shp_id]["status"] == "failed_delivery"
    assert service.mark_delivery_failed(
        shp_id,
        {"reason": "Receiver warehouse closed", "location": "Customer Gate"},
        log_mgr,
        idempotency_key="idem-fail-1",
    ) == failed

    # 6. Valid pre-dispatch cancellation on a second shipment
    created2 = service.create_shipment(
        {
            "orderId": "SO-35-001",
            "carrierId": "CAR-35-01",
            "packages": [{"orderItemId": "ITM-35-001", "quantity": 50}],
        },
        log_mgr,
    )
    shp2_id = created2["shipmentId"]
    apr2_id = created2["approvalId"]
    cancelled = service.cancel_shipment(shp2_id, {"reason": "Order rescheduled"}, log_mgr)
    assert cancelled["status"] == "cancelled"
    assert store.shipments_by_id[shp2_id]["status"] == "cancelled"
    assert store.approvals_by_id[apr2_id]["status"] == "cancelled"
    assert store.orders_by_id["SO-35-001"]["status"] == "confirmed"


def test_pod_verification_dispute_resolution_rbac_and_service_restrictions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service = _setup_service(tmp_path, monkeypatch, "p35_pod")
    _seed_logistics_fixtures(store, service)
    log_mgr = _ctx("USR-008", "Logistics Manager")
    log_lead = _ctx("USR-009", "Logistics Lead")
    scm_mgr = _ctx("USR-001", "Supply Chain Manager")
    auditor = _ctx("USR-010", "Auditor")
    svc_ctx = _ctx("SVC-LOG-1", "Service Worker", auth_kind="service_jwt", extra_perms=["pod.review", "exception.resolve"])

    # Create, approve, dispatch 2 shipments
    s1 = service.create_shipment(
        {"orderId": "SO-35-001", "carrierId": "CAR-35-01", "packages": [{"orderItemId": "ITM-35-001", "quantity": 50}]},
        log_mgr,
    )["shipmentId"]
    service.approve_shipment_booking(s1, log_lead)
    service.dispatch_shipment(s1, {"vehicleNo": "TN01AA1111"}, log_mgr)

    s2 = service.create_shipment(
        {"orderId": "SO-35-001", "carrierId": "CAR-35-01", "packages": [{"orderItemId": "ITM-35-001", "quantity": 50}]},
        log_mgr,
    )["shipmentId"]
    service.approve_shipment_booking(s2, log_lead)
    service.dispatch_shipment(s2, {"vehicleNo": "TN01AA2222"}, log_mgr)

    # 1. Invalid / missing evidence rejection
    with pytest.raises(HttpError) as e_no_doc:
        service.submit_pod(
            s1,
            {
                "signedBy": "Receiver A",
                "receiverDesignation": "Dock Lead",
                "receiverOrganisation": "Customer Org",
                "deliveredAt": "2026-02-05 11:00:00",
            },
            log_mgr,
        )
    assert e_no_doc.value.status_code == 400
    assert e_no_doc.value.code == "MISSING_POD_EVIDENCE"

    with pytest.raises(HttpError) as e_wrong_doctype:
        service.submit_pod(
            s1,
            {
                "documentId": "DOC-35-PO-1",
                "signedBy": "Receiver A",
                "receiverDesignation": "Dock Lead",
                "receiverOrganisation": "Customer Org",
                "deliveredAt": "2026-02-05 11:00:00",
            },
            log_mgr,
        )
    assert e_wrong_doctype.value.status_code == 400
    assert e_wrong_doctype.value.code == "INVALID_POD_DOCUMENT"

    # 2. Valid undisputed POD -> delivered
    pod1 = service.submit_pod(
        s1,
        {
            "documentId": "DOC-35-POD-1",
            "signedBy": "Receiver A",
            "receiverDesignation": "Dock Lead",
            "receiverOrganisation": "Customer Org",
            "deliveredAt": "2026-02-05 11:00:00",
            "discrepancyStatus": "none",
        },
        log_mgr,
        idempotency_key="idem-pod-1",
    )
    assert pod1["podStatus"] == "VERIFIED"
    assert pod1["shipmentStatus"] == "delivered"
    assert store.shipments_by_id[s1]["status"] == "delivered"
    assert service.submit_pod(
        s1,
        {
            "documentId": "DOC-35-POD-1",
            "signedBy": "Receiver A",
            "receiverDesignation": "Dock Lead",
            "receiverOrganisation": "Customer Org",
            "deliveredAt": "2026-02-05 11:00:00",
            "discrepancyStatus": "none",
        },
        log_mgr,
        idempotency_key="idem-pod-1",
    ) == pod1

    # 3. Disputed POD -> pod_disputed (NOT delivered)
    pod2 = service.submit_pod(
        s2,
        {
            "documentId": "DOC-35-POD-1",
            "signedBy": "Receiver B",
            "receiverDesignation": "Storekeeper",
            "receiverOrganisation": "Customer Org",
            "deliveredAt": "2026-02-05 12:00:00",
            "discrepancyStatus": "damaged",
        },
        log_mgr,
    )
    assert pod2["podStatus"] == "DISPUTED"
    assert pod2["shipmentStatus"] == "pod_disputed"
    assert store.shipments_by_id[s2]["status"] == "pod_disputed"

    # 4. Service identity, Logistics Lead, and Auditor blocked from resolving POD disputes
    with pytest.raises(HttpError) as e_svc:
        service.resolve_pod_dispute(pod2["podId"], {"outcome": "CLEARED", "reason": "Auto"}, svc_ctx)
    assert e_svc.value.status_code == 403
    assert e_svc.value.code == "SERVICE_POD_RESOLUTION_FORBIDDEN"

    with pytest.raises(HttpError) as e_lead:
        service.resolve_pod_dispute(pod2["podId"], {"outcome": "CLEARED", "reason": "Lead"}, log_lead)
    assert e_lead.value.status_code == 403
    assert e_lead.value.code == "PERMISSION_DENIED"

    with pytest.raises(HttpError) as e_aud:
        service.resolve_pod_dispute(pod2["podId"], {"outcome": "CLEARED", "reason": "Auditor"}, auditor)
    assert e_aud.value.status_code == 403

    # 5. Human Supply Chain Manager resolves dispute -> delivered, original evidence preserved
    resolved = service.resolve_pod_dispute(
        pod2["podId"],
        {"outcome": "CLEARED", "reason": "Confirmed minor outer carton scuff only"},
        scm_mgr,
        idempotency_key="idem-resolve-1",
    )
    assert resolved["shipmentStatus"] == "delivered"
    assert resolved["discrepancyStatus"] == "none"
    assert resolved["resolvedBy"] == "USR-001"
    assert resolved["documentId"] == "DOC-35-POD-1"
    assert resolved["signedBy"] == "Receiver B"
    assert store.shipments_by_id[s2]["status"] == "delivered"


def test_tenant_plant_isolation_and_api_routes_compatibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service = _setup_service(tmp_path, monkeypatch, "p35_api")
    _seed_logistics_fixtures(store, service, plant_id="P01")
    app = create_app(store)
    with TestClient(app) as client:
        headers_log_mgr = {"X-Dev-Role": "Logistics Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"}
        headers_log_lead = {"X-Dev-Role": "Logistics Lead", "X-Dev-User-Id": "USR-017", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"}
        headers_other_tenant = {"X-Dev-Role": "Logistics Manager", "X-Tenant-Id": "T002", "X-Plant-Id": "P01"}

        # Create via API
        r_create = client.post(
            "/api/v1/logistics/shipments",
            headers={**headers_log_mgr, "idempotency-key": "api-shp-1"},
            json={
                "orderId": "SO-35-001",
                "carrierId": "CAR-35-01",
                "packages": [{"orderItemId": "ITM-35-001", "quantity": 20}],
            },
        )
        assert r_create.status_code == 201
        shp_id = r_create.json()["data"]["shipmentId"]

        # Cross-tenant dispatch blocked
        r_xtenant = client.post(
            f"/api/v1/logistics/shipments/{shp_id}/dispatch",
            headers=headers_other_tenant,
            json={"vehicleNo": "TN01XX0001"},
        )
        assert r_xtenant.status_code == 403

        # Approve booking via API
        r_apr = client.post(f"/api/v1/logistics/shipments/{shp_id}/approve-booking", headers=headers_log_lead)
        assert r_apr.status_code == 200
        assert r_apr.json()["data"]["status"] == "booked"

        # Dispatch via API
        r_disp = client.post(
            f"/api/v1/logistics/shipments/{shp_id}/dispatch",
            headers=headers_log_mgr,
            json={"vehicleNo": "TN01XX0001", "dispatchDate": "2026-02-06"},
        )
        assert r_disp.status_code == 200
        assert r_disp.json()["data"]["status"] == "in_transit"

        # Tracking arrival via API -> 201 then 200 deduplicated
        r_trk1 = client.post(
            f"/api/v1/logistics/shipments/{shp_id}/tracking-events",
            headers=headers_log_mgr,
            json={
                "location": "Gate GPS",
                "status": "arrived",
                "source": "gps",
                "provider": "FleetGPS",
                "eventTime": "2026-02-07 08:00:00",
                "dedupeKey": "api-gps-1",
            },
        )
        assert r_trk1.status_code == 201
        assert r_trk1.json()["data"]["shipmentStatus"] == "in_transit"

        r_trk2 = client.post(
            f"/api/v1/logistics/shipments/{shp_id}/tracking-events",
            headers=headers_log_mgr,
            json={
                "location": "Gate GPS",
                "status": "arrived",
                "source": "gps",
                "provider": "FleetGPS",
                "eventTime": "2026-02-07 08:00:00",
                "dedupeKey": "api-gps-1",
            },
        )
        assert r_trk2.status_code == 200
        assert r_trk2.json()["data"]["deduplicated"] is True

        # Logistics Lead still denied pod.review on submit_pod
        r_lead_pod = client.post(
            f"/api/v1/logistics/shipments/{shp_id}/pod",
            headers=headers_log_lead,
            json={
                "documentId": "DOC-35-POD-1",
                "signedBy": "Receiver",
                "receiverDesignation": "Lead",
                "receiverOrganisation": "Org",
                "deliveredAt": "2026-02-07 09:00:00",
            },
        )
        assert r_lead_pod.status_code == 403
        assert r_lead_pod.json()["error"]["code"] == "PERMISSION_DENIED"
