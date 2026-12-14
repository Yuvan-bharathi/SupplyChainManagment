from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


def _admin_ctx(tenant_id: str = "T001", plant_id: str = "P01", user_id: str = "USR-ADMIN-01") -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role="Platform Administrator",
        permissions=["system.all"],
        allowed_plants=["P01", "P02"],
        auth_kind="dev",
    )


def _stock_item(service: PlatformService, plant_id: str, material_id: str, ctx: RequestContext) -> dict:
    items = service.get_inventory_summary(plant_id, True, ctx)
    found = next((i for i in items if i["materialId"] == material_id), None)
    assert found is not None, f"Missing {material_id} at {plant_id}"
    return found


def _seed_donor_stock(
    store: RelationalDataStore,
    *,
    plant_id: str,
    material_id: str,
    on_hand: float,
    tenant_id: str = "T001",
) -> None:
    svc = PlatformService(store)
    ctx = _admin_ctx(tenant_id, plant_id)
    summary = next(
        (i for i in svc.get_inventory_summary(plant_id, True, ctx) if i["materialId"] == material_id),
        None,
    )
    current_net = float(summary["currentNetAvailable"]) if summary else 0.0
    needed_extra = max(0.0, (on_hand + 200.0) - current_net)

    def _tx(tx):
        existing = next(
            (
                r for r in store.get_table("inventory_stock")
                if r.get("tenant_id") == tenant_id
                and r.get("plant_id") == plant_id
                and r.get("material_id") == material_id
            ),
            None,
        )
        if existing:
            new_on_hand = float(existing.get("on_hand") or 0) + needed_extra
            tx.upsert("inventory_stock", {**existing, "on_hand": str(new_on_hand)}, existing)
        else:
            stk_id = f"STK-TEST-{plant_id}-{material_id}"
            tx.upsert(
                "inventory_stock",
                {
                    "stock_id": stk_id,
                    "location_id": f"LOC-{plant_id}-MAIN",
                    "material_id": material_id,
                    "lot_id": "",
                    "on_hand": str(on_hand + 200.0),
                    "allocated": "0",
                    "reserved": "0",
                    "damaged_rejected": "0",
                    "blocked": "0",
                    "qc_hold": "0",
                    "in_transit": "0",
                    "tenant_id": tenant_id,
                    "plant_id": plant_id,
                    "created_at": "2026-12-02 00:00:00",
                    "updated_at": "2026-12-02 00:00:00",
                },
                None,
            )

    from app.data.data_store import TransactionActor

    store.run_transaction(
        TransactionActor(
            tenant_id=tenant_id,
            plant_id=plant_id,
            user_id="USR-ADMIN-01",
            role="Platform Administrator",
        ),
        "SEED_STOCK",
        _tx,
    )


def test_proposal_validation_approval_gate_and_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_2_val.sqlite")
    store.load_all()
    service = PlatformService(store)
    ctx = _admin_ctx("T001", "P01")

    # Invalid quantity / same plant / bad material / bad plant
    with pytest.raises(HttpError) as e_qty:
        service.create_transfer_proposal(
            {"materialId": "MAT-0001", "fromPlant": "P01", "toPlant": "P02", "quantity": -5}, ctx
        )
    assert e_qty.value.status_code == 400

    with pytest.raises(HttpError) as e_same:
        service.create_transfer_proposal(
            {"materialId": "MAT-0001", "fromPlant": "P01", "toPlant": "P01", "quantity": 10}, ctx
        )
    assert e_same.value.status_code == 400

    with pytest.raises(HttpError) as e_mat:
        service.create_transfer_proposal(
            {"materialId": "MAT-MISSING", "fromPlant": "P01", "toPlant": "P02", "quantity": 10}, ctx
        )
    assert e_mat.value.status_code == 400

    with pytest.raises(HttpError) as e_plant:
        service.create_transfer_proposal(
            {"materialId": "MAT-0001", "fromPlant": "P01", "toPlant": "P99", "quantity": 10}, ctx
        )
    assert e_plant.value.status_code == 400

    # Create proposal + centralized approval record
    tr = service.create_transfer_proposal(
        {"materialId": "MAT-0001", "fromPlant": "P01", "toPlant": "P02", "quantity": 25}, ctx
    )
    tr_id = tr["transfer_id"]
    assert tr["status"] == "proposed"
    assert tr["approvalId"] in store.approvals_by_id

    # request_transfer_execution compatibility: does NOT bypass approval
    exec_req = service.request_transfer_execution(tr_id, ctx)
    assert exec_req["status"] == "execution_requested"
    with pytest.raises(HttpError) as e_unapp:
        service.dispatch_transfer(tr_id, ctx)
    assert e_unapp.value.status_code == 409
    assert e_unapp.value.code == "TRANSFER_NOT_APPROVED"

    # Reject via centralized approval -> status rejected, cannot dispatch
    approver_ctx = _admin_ctx("T001", "P01", user_id="USR-ADMIN-02")
    rej = service.reject_transfer(tr_id, "Not prioritized", approver_ctx)
    assert rej["status"] == "rejected"
    assert rej["approvalStatus"] == "REJECTED"
    with pytest.raises(HttpError) as e_rej_disp:
        service.dispatch_transfer(tr_id, ctx)
    assert e_rej_disp.value.code == "TRANSFER_NOT_APPROVED"


def test_dispatch_full_partial_damaged_and_over_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_2_flow.sqlite")
    store.load_all()
    _seed_donor_stock(store, plant_id="P01", material_id="MAT-0002", on_hand=500.0)
    _seed_donor_stock(store, plant_id="P02", material_id="MAT-0002", on_hand=100.0)
    service = PlatformService(store)
    ctx_p01 = _admin_ctx("T001", "P01")
    ctx_p02 = _admin_ctx("T001", "P02")

    donor_before = _stock_item(service, "P01", "MAT-0002", ctx_p01)
    recip_before = _stock_item(service, "P02", "MAT-0002", ctx_p02)

    # Insufficient donor stock check (> netAvailable)
    too_big = service.create_transfer_proposal(
        {"materialId": "MAT-0002", "fromPlant": "P01", "toPlant": "P02", "quantity": 99999}, ctx_p01
    )
    approver_p01 = _admin_ctx("T001", "P01", user_id="USR-ADMIN-02")
    l1_big = service.approve_transfer(too_big["transfer_id"], "Approve L1 large", approver_p01)
    if l1_big.get("approvalStatus") == "PENDING":
        service.approve_transfer(too_big["transfer_id"], "Approve L2 large", _admin_ctx("T001", "P01", user_id="USR-ADMIN-03"))
    with pytest.raises(HttpError) as e_insuff:
        service.dispatch_transfer(too_big["transfer_id"], ctx_p01)
    assert e_insuff.value.status_code == 409
    assert e_insuff.value.code == "INSUFFICIENT_DONOR_STOCK"

    # Valid transfer: approve -> dispatch 100
    tr = service.create_transfer_proposal(
        {"materialId": "MAT-0002", "fromPlant": "P01", "toPlant": "P02", "quantity": 100}, ctx_p01
    )
    tr_id = tr["transfer_id"]
    app_res = service.approve_transfer(tr_id, "Approved for P02", approver_p01)
    assert app_res["status"] == "approved"

    disp = service.dispatch_transfer(tr_id, ctx_p01, idempotency_key="disp-1")
    assert disp["status"] == "in_transit"
    assert disp["dispatchedQty"] == 100

    donor_after_disp = _stock_item(service, "P01", "MAT-0002", ctx_p01)
    recip_after_disp = _stock_item(service, "P02", "MAT-0002", ctx_p02)
    assert donor_after_disp["buckets"]["grossPhysicalOnHand"] == donor_before["buckets"]["grossPhysicalOnHand"] - 100
    assert recip_after_disp["inTransitExcluded"] == recip_before["inTransitExcluded"] + 100
    # in_transit must NOT increase recipient currentNetAvailable
    assert recip_after_disp["currentNetAvailable"] == recip_before["currentNetAvailable"]

    # Partial receipt with damaged qty: 50 accepted + 10 damaged = 60 accounted (40 remaining)
    rec_1 = service.receive_transfer(tr_id, {"acceptedQty": 50, "damagedQty": 10}, ctx_p02)
    assert rec_1["status"] == "partially_received"
    assert rec_1["outstandingQty"] == 40

    recip_after_r1 = _stock_item(service, "P02", "MAT-0002", ctx_p02)
    assert recip_after_r1["inTransitExcluded"] == recip_before["inTransitExcluded"] + 40
    assert recip_after_r1["buckets"]["grossPhysicalOnHand"] == recip_before["buckets"]["grossPhysicalOnHand"] + 50
    assert recip_after_r1["buckets"]["damagedOrRejected"] == recip_before["buckets"]["damagedOrRejected"] + 10

    # Over-receipt (> 40 remaining) rejected
    with pytest.raises(HttpError) as e_over:
        service.receive_transfer(tr_id, {"acceptedQty": 45}, ctx_p02)
    assert e_over.value.status_code == 409
    assert e_over.value.code == "TRANSFER_OVER_RECEIPT"

    # Second receipt completes remaining 40 -> executed
    rec_2 = service.receive_transfer(tr_id, {}, ctx_p02)
    assert rec_2["status"] == "executed"
    assert rec_2["acceptedQty"] == 40
    assert rec_2["outstandingQty"] == 0

    recip_after_r2 = _stock_item(service, "P02", "MAT-0002", ctx_p02)
    assert recip_after_r2["inTransitExcluded"] == recip_before["inTransitExcluded"]
    assert recip_after_r2["buckets"]["grossPhysicalOnHand"] == recip_before["buckets"]["grossPhysicalOnHand"] + 90
    assert recip_after_r2["buckets"]["damagedOrRejected"] == recip_before["buckets"]["damagedOrRejected"] + 10


def test_cancellation_before_and_after_partial_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_2_cancel.sqlite")
    store.load_all()
    _seed_donor_stock(store, plant_id="P01", material_id="MAT-0003", on_hand=400.0)
    _seed_donor_stock(store, plant_id="P02", material_id="MAT-0003", on_hand=50.0)
    service = PlatformService(store)
    ctx_p01 = _admin_ctx("T001", "P01")
    ctx_p02 = _admin_ctx("T001", "P02")

    # Cancel before dispatch -> no stock movement
    tr_pre = service.create_transfer_proposal(
        {"materialId": "MAT-0003", "fromPlant": "P01", "toPlant": "P02", "quantity": 30}, ctx_p01
    )
    can_pre = service.cancel_transfer(tr_pre["transfer_id"], "No longer needed", ctx_p01)
    assert can_pre["status"] == "cancelled"
    assert can_pre["restoredQty"] == 0

    # Dispatch 100 -> receive 35 -> cancel remaining 65
    donor_before = _stock_item(service, "P01", "MAT-0003", ctx_p01)
    recip_before = _stock_item(service, "P02", "MAT-0003", ctx_p02)
    tr = service.create_transfer_proposal(
        {"materialId": "MAT-0003", "fromPlant": "P01", "toPlant": "P02", "quantity": 100}, ctx_p01
    )
    tr_id = tr["transfer_id"]
    service.approve_transfer(tr_id, "Go", _admin_ctx("T001", "P01", user_id="USR-ADMIN-02"))
    service.dispatch_transfer(tr_id, ctx_p01)
    service.receive_transfer(tr_id, {"acceptedQty": 30, "damagedQty": 5}, ctx_p02)

    can_post = service.cancel_transfer(tr_id, "Carrier aborted remainder", ctx_p01)
    assert can_post["status"] == "cancelled"
    assert can_post["restoredQty"] == 65

    donor_after = _stock_item(service, "P01", "MAT-0003", ctx_p01)
    recip_after = _stock_item(service, "P02", "MAT-0003", ctx_p02)
    # Only unreceived 65 restored to donor; 30 accepted + 5 damaged remain at recipient
    assert donor_after["buckets"]["grossPhysicalOnHand"] == donor_before["buckets"]["grossPhysicalOnHand"] - 35
    assert recip_after["inTransitExcluded"] == recip_before["inTransitExcluded"]
    assert recip_after["buckets"]["grossPhysicalOnHand"] == recip_before["buckets"]["grossPhysicalOnHand"] + 30
    assert recip_after["buckets"]["damagedOrRejected"] == recip_before["buckets"]["damagedOrRejected"] + 5


def test_concurrent_dispatch_rollback_and_tenant_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_2_conc.sqlite")
    store.load_all()
    _seed_donor_stock(store, plant_id="P01", material_id="MAT-0004", on_hand=300.0)
    _seed_donor_stock(store, plant_id="P02", material_id="MAT-0004", on_hand=20.0)
    service = PlatformService(store)
    ctx_p01 = _admin_ctx("T001", "P01")
    donor_before = _stock_item(service, "P01", "MAT-0004", ctx_p01)

    tr = service.create_transfer_proposal(
        {"materialId": "MAT-0004", "fromPlant": "P01", "toPlant": "P02", "quantity": 80}, ctx_p01
    )
    tr_id = tr["transfer_id"]
    service.approve_transfer(tr_id, "Approved", _admin_ctx("T001", "P01", user_id="USR-ADMIN-02"))

    # Cross-tenant dispatch rejected with 403
    with pytest.raises(HttpError) as e_tenant:
        service.dispatch_transfer(tr_id, _admin_ctx("T999", "P01"))
    assert e_tenant.value.status_code == 403

    # Simulated DB failure during dispatch rolls back stock & status
    orig_run_tx = store.run_transaction

    def _failing_tx(actor, action, fn):
        def _wrapped(tx):
            fn(tx)
            raise RuntimeError("Simulated dispatch DB failure")

        return orig_run_tx(actor, action, _wrapped)

    monkeypatch.setattr(store, "run_transaction", _failing_tx)
    with pytest.raises(RuntimeError, match="Simulated dispatch DB failure"):
        service.dispatch_transfer(tr_id, ctx_p01)
    monkeypatch.undo()

    assert store.transfers_by_id[tr_id]["status"] == "approved"
    assert _stock_item(service, "P01", "MAT-0004", ctx_p01)["buckets"]["grossPhysicalOnHand"] == donor_before["buckets"]["grossPhysicalOnHand"]

    # Concurrent HTTP dispatch without idempotency key -> exactly 1 succeeds, others 409
    app = create_app(store=store)
    with TestClient(app) as client:
        headers = {"X-Tenant-Id": "T001", "X-Plant-Id": "P01", "X-Dev-Role": "Platform Administrator"}

        def _post_dispatch(_i: int):
            return client.post(f"/api/v1/inventory/transfers/{tr_id}/dispatch", headers=headers)

        with ThreadPoolExecutor(max_workers=4) as pool:
            resps = list(pool.map(_post_dispatch, range(4)))

    assert sum(1 for r in resps if r.status_code == 200) == 1
    assert sum(1 for r in resps if r.status_code == 409) == 3
    assert _stock_item(service, "P01", "MAT-0004", ctx_p01)["buckets"]["grossPhysicalOnHand"] == donor_before["buckets"]["grossPhysicalOnHand"] - 80

    # Concurrent HTTP full receipt -> exactly 1 succeeds, others 409
    with TestClient(app) as client:
        headers_p02 = {"X-Tenant-Id": "T001", "X-Plant-Id": "P02", "X-Dev-Role": "Platform Administrator"}

        def _post_receive(_i: int):
            return client.post(f"/api/v1/inventory/transfers/{tr_id}/receive", headers=headers_p02)

        with ThreadPoolExecutor(max_workers=4) as pool:
            rec_resps = list(pool.map(_post_receive, range(4)))

    assert sum(1 for r in rec_resps if r.status_code == 200) == 1
    assert sum(1 for r in rec_resps if r.status_code == 409) == 3
