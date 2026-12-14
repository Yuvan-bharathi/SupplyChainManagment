from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Tuple

from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


def _setup(tmp_path: Path) -> Tuple[RelationalDataStore, PlatformService]:
    store = RelationalDataStore(db_path=tmp_path / "returns_phase3b.sqlite")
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
            "rma.view",
            "rma.create",
            "rma.authorize",
            "rma.receive",
            "rma.disposition",
        ],
        allowed_plants=["P01", "P02"],
    )


def test_customer_return_receipt_dispositions_qc_idempotency_and_rollback(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx = _ctx()
        ord_res = svc.create_order(
            {"customerId": "CUS-0001", "productId": "PRD-001", "quantity": 10, "plantId": "P01"},
            ctx,
        )
        order_id = ord_res["id"]
        order_item_id = store.order_items_by_order_id[order_id][0]["item_id"]

        rma = svc.create_return(
            {
                "returnType": "customer_return",
                "orderId": order_id,
                "reasonCode": "DAMAGED_OR_MIXED",
                "items": [{"orderItemId": order_item_id, "requestedQty": 10, "materialId": "MAT-RET-TEST"}],
            },
            ctx,
        )
        rma_id = rma["rmaId"]
        ri_id = rma["items"][0]["returnItemId"]

        # 1. Unauthorized ('requested') RMA cannot be received
        try:
            svc.receive_customer_return(
                rma_id,
                {"items": [{"returnItemId": ri_id, "receivedQty": 2, "disposition": "restock"}]},
                ctx,
            )
            raise AssertionError("Expected INVALID_RMA_STATE")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "INVALID_RMA_STATE"

        # Authorize RMA (v1 -> v2)
        auth = svc.authorize_return(rma_id, ctx, expected_version=1)
        assert auth["status"] == "authorized"
        assert auth["version"] == 2

        # 2. Partial receipt #1: restock 3 -> on_hand +3, qc=pass, status=partially_received
        r1 = svc.receive_customer_return(
            rma_id,
            {"items": [{"returnItemId": ri_id, "receivedQty": 3, "disposition": "restock"}]},
            ctx,
            idempotency_key="ret-rec-1",
        )
        assert r1["status"] == "partially_received"
        assert r1["version"] == 3
        stk = svc._find_stock_row("T001", "P01", "MAT-RET-TEST", "")
        assert stk is not None and float(stk["on_hand"]) == 3.0
        qc1 = store.qc_by_grn_line_id.get(ri_id)
        assert qc1 is not None and qc1["result"] == "pass"

        # 3. Idempotent replay does NOT duplicate stock or movements
        mov_count_before = len(store.get_table("inventory_movements"))
        r1_replay = svc.receive_customer_return(
            rma_id,
            {"items": [{"returnItemId": ri_id, "receivedQty": 3, "disposition": "restock"}]},
            ctx,
            idempotency_key="ret-rec-1",
        )
        assert r1_replay["receivedLines"][0]["movementId"] == r1["receivedLines"][0]["movementId"]
        assert float(svc._find_stock_row("T001", "P01", "MAT-RET-TEST", "")["on_hand"]) == 3.0  # type: ignore[index]
        assert len(store.get_table("inventory_movements")) == mov_count_before

        # 4. Partial receipt #2: quarantine 2 + scrap 2 -> qc_hold +2, damaged_rejected +2
        r2 = svc.receive_customer_return(
            rma_id,
            {
                "items": [
                    {"returnItemId": ri_id, "receivedQty": 2, "disposition": "quarantine"},
                    {"returnItemId": ri_id, "receivedQty": 2, "disposition": "scrap"},
                ]
            },
            ctx,
        )
        assert r2["status"] == "partially_received"
        stk = svc._find_stock_row("T001", "P01", "MAT-RET-TEST", "")
        assert float(stk["on_hand"]) == 3.0  # type: ignore[index]
        assert float(stk["qc_hold"]) == 2.0  # type: ignore[index]
        assert float(stk["damaged_rejected"]) == 2.0  # type: ignore[index]

        mov_types = {m["movement_type"] for m in store.get_table("inventory_movements") if m.get("reference") == f"{rma_id}:{ri_id}"}
        assert mov_types == {"RMA_CUSTOMER_RESTOCK", "RMA_CUSTOMER_QUARANTINE", "RMA_CUSTOMER_SCRAP"}

        # 5. Cumulative over-receipt (4 > remaining 3) rejected
        try:
            svc.receive_customer_return(
                rma_id,
                {"items": [{"returnItemId": ri_id, "receivedQty": 4, "disposition": "restock"}]},
                ctx,
            )
            raise AssertionError("Expected RECEIVE_QUANTITY_EXCEEDED")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "RECEIVE_QUANTITY_EXCEEDED"

        # 6. Transaction rollback leaves stock & movements untouched on commit failure
        orig_commit = store.persistence.commit_transaction

        def _failing_commit(batch: Any) -> None:
            raise RuntimeError("Simulated DB commit failure")

        store.persistence.commit_transaction = _failing_commit  # type: ignore[method-assign]
        try:
            try:
                svc.receive_customer_return(
                    rma_id,
                    {"items": [{"returnItemId": ri_id, "receivedQty": 1, "disposition": "restock"}]},
                    ctx,
                )
                raise AssertionError("Expected RuntimeError")
            except RuntimeError:
                pass
        finally:
            store.persistence.commit_transaction = orig_commit  # type: ignore[method-assign]

        assert float(svc._find_stock_row("T001", "P01", "MAT-RET-TEST", "")["on_hand"]) == 3.0  # type: ignore[index]
        assert store.get_version(f"rma:{rma_id}") == 4

        # 7. Final receipt of remaining 3 -> status becomes 'disposed'
        r3 = svc.receive_customer_return(
            rma_id,
            {"items": [{"returnItemId": ri_id, "receivedQty": 3, "disposition": "restock"}]},
            ctx,
        )
        assert r3["status"] == "disposed"
        assert float(svc._find_stock_row("T001", "P01", "MAT-RET-TEST", "")["on_hand"]) == 6.0  # type: ignore[index]
    finally:
        store.close()


def test_customer_return_receipt_api_rbac_supplier_rejection_and_concurrency(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx = _ctx()
        ord_res = svc.create_order(
            {"customerId": "CUS-0001", "productId": "PRD-001", "quantity": 4, "plantId": "P01"},
            ctx,
        )
        order_id = ord_res["id"]
        order_item_id = store.order_items_by_order_id[order_id][0]["item_id"]

        # Supplier RMA cannot use customer-return receipt endpoint
        grn = next(g for g in store.get_table("goods_receipt_notes") if g.get("tenant_id") == "T001" and g.get("plant_id") == "P01")
        gl = store.grn_lines_by_grn_id[grn["grn_id"]][0]
        sup_rma = svc.create_return(
            {
                "returnType": "supplier_return",
                "grnId": grn["grn_id"],
                "reasonCode": "QUALITY_FAIL",
                "items": [{"grnLineId": gl["grn_line_id"], "requestedQty": 1}],
            },
            ctx,
        )
        svc.authorize_return(sup_rma["rmaId"], ctx)

        cust_rma = svc.create_return(
            {
                "returnType": "customer_return",
                "orderId": order_id,
                "reasonCode": "DAMAGED",
                "items": [{"orderItemId": order_item_id, "requestedQty": 4, "materialId": "MAT-CONC-RET"}],
            },
            ctx,
        )
        rma_id = cust_rma["rmaId"]
        ri_id = cust_rma["items"][0]["returnItemId"]

        app = create_app(store)
        with TestClient(app) as client:
            # Authorize via HTTP
            r_auth = client.post(
                f"/api/v1/returns/{rma_id}/authorize",
                headers={"X-Dev-Role": "Order Manager", "X-Dev-User-Id": "USR-003", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"expectedVersion": 1},
            )
            assert r_auth.status_code == 200
            assert r_auth.json()["data"]["status"] == "authorized"

            # Logistics Manager lacks rma.receive -> 403
            r_unauth = client.post(
                f"/api/v1/returns/{rma_id}/receive",
                headers={"X-Dev-Role": "Logistics Manager", "X-Dev-User-Id": "USR-010", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"items": [{"returnItemId": ri_id, "receivedQty": 1, "disposition": "restock"}]},
            )
            assert r_unauth.status_code == 403

            # Cross-tenant T002 -> 403/404
            r_xt = client.post(
                f"/api/v1/returns/{rma_id}/receive",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T002", "X-Plant-Id": "P01"},
                json={"items": [{"returnItemId": ri_id, "receivedQty": 1, "disposition": "restock"}]},
            )
            assert r_xt.status_code in (403, 404)

            # Supplier RMA on customer receipt endpoint -> 409
            r_sup = client.post(
                f"/api/v1/returns/{sup_rma['rmaId']}/receive",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"items": [{"returnItemId": sup_rma["items"][0]["returnItemId"], "receivedQty": 1, "disposition": "restock"}]},
            )
            assert r_sup.status_code == 409

        # Concurrent receipt race (4 authorized: two concurrent requests for 3 each -> 1 succeeds, 1 gets 409)
        def _race_receive() -> str:
            try:
                svc.receive_customer_return(
                    rma_id,
                    {"items": [{"returnItemId": ri_id, "receivedQty": 3, "disposition": "restock"}]},
                    ctx,
                )
                return "RECEIVED"
            except HttpError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_receive)
            f2 = pool.submit(_race_receive)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["RECEIVED", "RECEIVE_QUANTITY_EXCEEDED"]
        assert float(svc._find_stock_row("T001", "P01", "MAT-CONC-RET", "")["on_hand"]) == 3.0  # type: ignore[index]
    finally:
        store.close()
