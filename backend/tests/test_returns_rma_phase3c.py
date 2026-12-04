from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Tuple

from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore, StoreTransaction
from app.main import create_app
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


def _create_open_po(store: RelationalDataStore, svc: PlatformService, ctx: RequestContext, po_id: str, pol_id: str, mat_id: str) -> None:
    def _tx(tx: StoreTransaction) -> None:
        tx.upsert(
            "purchase_orders",
            {
                "po_id": po_id,
                "supplier_id": "SUP-001",
                "total_cost": "5000",
                "currency_code": "INR",
                "status": "approved",
                "tenant_id": ctx.tenant_id,
                "plant_id": ctx.plant_id or "P01",
                "created_at": "2026-12-01T00:00:00Z",
                "updated_at": "2026-12-01T00:00:00Z",
            },
            None,
        )
        tx.upsert(
            "purchase_order_lines",
            {
                "po_line_id": pol_id,
                "po_id": po_id,
                "material_id": mat_id,
                "quantity": "50",
                "unit_price": "100",
                "tenant_id": ctx.tenant_id,
                "plant_id": ctx.plant_id or "P01",
                "created_at": "2026-12-01T00:00:00Z",
                "updated_at": "2026-12-01T00:00:00Z",
            },
            None,
        )

    store.run_transaction(svc._actor(ctx), "TEST_SEED_PO", _tx)
    store._build_indexes()


def _setup(tmp_path: Path) -> Tuple[RelationalDataStore, PlatformService]:
    store = RelationalDataStore(db_path=tmp_path / "returns_phase3c.sqlite")
    store.load_all()
    return store, PlatformService(store)


def _ctx(
    *,
    tenant_id: str = "T001",
    plant_id: str = "P01",
    user_id: str = "USR-005",
    role: str = "Supply Chain Manager",
) -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role=role,
        permissions=[
            "system.all",
            "order.view",
            "order.create",
            "grn.record",
            "rma.view",
            "rma.create",
            "rma.authorize",
            "rma.receive",
            "rma.dispatch",
        ],
        allowed_plants=["P01", "P02"],
    )


def test_supplier_return_dispatch_partial_buckets_idempotency_and_rollback(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx = _ctx()
        mat_id = "MAT-0001"
        _create_open_po(store, svc, ctx, "PO-RTS-T1", "POL-RTS-T1", mat_id)

        grn_res = svc.record_receipt(
            {
                "poId": "PO-RTS-T1",
                "poLineId": "POL-RTS-T1",
                "receivedQty": 5,
                "qcResult": "fail",
                "plantId": "P01",
            },
            ctx,
        )
        grn_id = grn_res["id"]
        grn_line_id = store.grn_lines_by_grn_id[grn_id][0]["grn_line_id"]
        stk_before = float(svc._find_stock_row("T001", "P01", mat_id, "")["damaged_rejected"])  # type: ignore[index]
        assert stk_before >= 5.0

        # Create supplier RMA for 5 units
        rma = svc.create_return(
            {
                "returnType": "supplier_return",
                "grnId": grn_id,
                "poId": "PO-RTS-T1",
                "reasonCode": "QUALITY_FAIL",
                "items": [{"grnLineId": grn_line_id, "requestedQty": 5}],
            },
            ctx,
        )
        rma_id = rma["rmaId"]
        ri_id = rma["items"][0]["returnItemId"]

        # 1. Unauthorized ('requested') supplier RMA cannot be dispatched
        try:
            svc.dispatch_supplier_return(
                rma_id,
                {"items": [{"returnItemId": ri_id, "dispatchedQty": 2}]},
                ctx,
            )
            raise AssertionError("Expected INVALID_RMA_STATE")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "INVALID_RMA_STATE"

        # Authorize supplier RMA (v1 -> v2)
        auth = svc.authorize_return(rma_id, ctx, expected_version=1)
        assert auth["status"] == "authorized"
        assert auth["version"] == 2

        # 2. Partial dispatch #1 (2 of 5) deducts damaged_rejected and records RMA_SUPPLIER_RETURN
        d1 = svc.dispatch_supplier_return(
            rma_id,
            {"dispatchRef": "LR-RTS-001", "items": [{"returnItemId": ri_id, "dispatchedQty": 2}]},
            ctx,
            idempotency_key="rts-disp-1",
        )
        assert d1["status"] == "partially_dispatched"
        assert d1["version"] == 3
        assert d1["dispatchedLines"][0]["deductedBucket"] == "damaged_rejected"
        stk_after_d1 = float(svc._find_stock_row("T001", "P01", mat_id, "")["damaged_rejected"])  # type: ignore[index]
        assert stk_after_d1 == stk_before - 2.0

        movs = [m for m in store.get_table("inventory_movements") if m.get("reference") == f"{rma_id}:{ri_id}"]
        assert len(movs) == 1 and movs[0]["movement_type"] == "RMA_SUPPLIER_RETURN"

        # 3. Idempotent replay does NOT double-deduct stock or duplicate movements
        d1_replay = svc.dispatch_supplier_return(
            rma_id,
            {"dispatchRef": "LR-RTS-001", "items": [{"returnItemId": ri_id, "dispatchedQty": 2}]},
            ctx,
            idempotency_key="rts-disp-1",
        )
        assert d1_replay["dispatchedLines"][0]["movementId"] == d1["dispatchedLines"][0]["movementId"]
        assert float(svc._find_stock_row("T001", "P01", mat_id, "")["damaged_rejected"]) == stk_after_d1  # type: ignore[index]

        # 4. Over-dispatch (4 > remaining 3) rejected
        try:
            svc.dispatch_supplier_return(
                rma_id,
                {"items": [{"returnItemId": ri_id, "dispatchedQty": 4}]},
                ctx,
            )
            raise AssertionError("Expected DISPATCH_QUANTITY_EXCEEDED")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "DISPATCH_QUANTITY_EXCEEDED"

        # 5. Insufficient stock in qc_hold (0 available) fails closed with 409 INSUFFICIENT_STOCK
        try:
            svc.dispatch_supplier_return(
                rma_id,
                {"items": [{"returnItemId": ri_id, "dispatchedQty": 1, "sourceBucket": "qc_hold"}]},
                ctx,
            )
            raise AssertionError("Expected INSUFFICIENT_STOCK")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "INSUFFICIENT_STOCK"

        # 6. Transaction rollback leaves stock & version untouched
        orig_commit = store.persistence.commit_transaction

        def _failing_commit(batch: Any) -> None:
            raise RuntimeError("Simulated DB commit failure")

        store.persistence.commit_transaction = _failing_commit  # type: ignore[method-assign]
        try:
            try:
                svc.dispatch_supplier_return(
                    rma_id,
                    {"items": [{"returnItemId": ri_id, "dispatchedQty": 1}]},
                    ctx,
                )
                raise AssertionError("Expected RuntimeError")
            except RuntimeError:
                pass
        finally:
            store.persistence.commit_transaction = orig_commit  # type: ignore[method-assign]

        assert float(svc._find_stock_row("T001", "P01", mat_id, "")["damaged_rejected"]) == stk_after_d1  # type: ignore[index]
        assert store.get_version(f"rma:{rma_id}") == 3

        # 7. Final dispatch of remaining 3 -> status becomes 'dispatched'
        d2 = svc.dispatch_supplier_return(
            rma_id,
            {"dispatchRef": "LR-RTS-002", "items": [{"returnItemId": ri_id, "dispatchedQty": 3}]},
            ctx,
        )
        assert d2["status"] == "dispatched"
        assert float(svc._find_stock_row("T001", "P01", mat_id, "")["damaged_rejected"]) == stk_before - 5.0  # type: ignore[index]
    finally:
        store.close()


def test_supplier_dispatch_api_rbac_customer_rejection_qc_mismatch_and_concurrency(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx = _ctx()
        ord_res = svc.create_order(
            {"customerId": "CUS-0001", "productId": "PRD-001", "quantity": 4, "plantId": "P01"},
            ctx,
        )
        order_id = ord_res["id"]
        oi_id = store.order_items_by_order_id[order_id][0]["item_id"]
        cust_rma = svc.create_return(
            {
                "returnType": "customer_return",
                "orderId": order_id,
                "reasonCode": "DAMAGED",
                "items": [{"orderItemId": oi_id, "requestedQty": 2, "materialId": "MAT-QC-CHK"}],
            },
            ctx,
        )
        svc.authorize_return(cust_rma["rmaId"], ctx)

        # QC result vs disposition contradiction check (Phase 3B review point)
        try:
            svc.receive_customer_return(
                cust_rma["rmaId"],
                {"items": [{"returnItemId": cust_rma["items"][0]["returnItemId"], "receivedQty": 1, "disposition": "restock", "qcResult": "fail"}]},
                ctx,
            )
            raise AssertionError("Expected QC_DISPOSITION_MISMATCH")
        except HttpError as exc:
            assert exc.status_code == 400
            assert exc.code == "QC_DISPOSITION_MISMATCH"

        _create_open_po(store, svc, ctx, "PO-RTS-T2", "POL-RTS-T2", "MAT-0001")
        grn_res = svc.record_receipt(
            {"poId": "PO-RTS-T2", "poLineId": "POL-RTS-T2", "receivedQty": 4, "qcResult": "fail", "plantId": "P01"},
            ctx,
        )
        grn_line_id = store.grn_lines_by_grn_id[grn_res["id"]][0]["grn_line_id"]
        sup_rma = svc.create_return(
            {
                "returnType": "supplier_return",
                "grnId": grn_res["id"],
                "poId": "PO-RTS-T2",
                "reasonCode": "QUALITY_FAIL",
                "items": [{"grnLineId": grn_line_id, "requestedQty": 4}],
            },
            ctx,
        )
        svc.authorize_return(sup_rma["rmaId"], ctx)
        ri_id = sup_rma["items"][0]["returnItemId"]

        app = create_app(store)
        with TestClient(app) as client:
            # Unauthorized role (Logistics Manager lacks rma.dispatch) -> 403
            r_unauth = client.post(
                f"/api/v1/returns/{sup_rma['rmaId']}/dispatch",
                headers={"X-Dev-Role": "Logistics Manager", "X-Dev-User-Id": "USR-010", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"items": [{"returnItemId": ri_id, "dispatchedQty": 1}]},
            )
            assert r_unauth.status_code == 403

            # Cross-tenant T002 -> 403/404
            r_xt = client.post(
                f"/api/v1/returns/{sup_rma['rmaId']}/dispatch",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T002", "X-Plant-Id": "P01"},
                json={"items": [{"returnItemId": ri_id, "dispatchedQty": 1}]},
            )
            assert r_xt.status_code in (403, 404)

            # Customer RMA rejected on supplier dispatch endpoint -> 409
            r_cust = client.post(
                f"/api/v1/returns/{cust_rma['rmaId']}/dispatch",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"items": [{"returnItemId": cust_rma["items"][0]["returnItemId"], "dispatchedQty": 1}]},
            )
            assert r_cust.status_code == 409

        # Concurrent dispatch race (4 authorized: two concurrent requests for 3 each -> 1 succeeds, 1 gets 409)
        def _race_dispatch() -> str:
            try:
                svc.dispatch_supplier_return(
                    sup_rma["rmaId"],
                    {"items": [{"returnItemId": ri_id, "dispatchedQty": 3}]},
                    ctx,
                )
                return "DISPATCHED"
            except HttpError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_dispatch)
            f2 = pool.submit(_race_dispatch)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["DISPATCHED", "DISPATCH_QUANTITY_EXCEEDED"]
    finally:
        store.close()
