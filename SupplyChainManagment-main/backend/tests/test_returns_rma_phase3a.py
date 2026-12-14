from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Tuple

from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


def _setup(tmp_path: Path) -> Tuple[RelationalDataStore, PlatformService]:
    store = RelationalDataStore(db_path=tmp_path / "returns_phase3a.sqlite")
    store.load_all()
    return store, PlatformService(store)


def _ctx(
    *,
    tenant_id: str = "T001",
    plant_id: str = "P01",
    user_id: str = "USR-003",
    role: str = "Order Manager",
    permissions: list[str] | None = None,
) -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role=role,
        permissions=permissions or ["order.view", "order.create", "rma.view", "rma.create", "system.all"],
        allowed_plants=["P01", "P02"],
    )


def test_customer_and_supplier_rma_creation_partial_cumulative_and_version_bump(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx_ord = _ctx()
        created_ord = svc.create_order(
            {
                "customerId": "CUS-0001",
                "productId": "PRD-001",
                "quantity": 10,
                "requestedDate": "2026-12-28",
                "plantId": "P01",
            },
            ctx_ord,
        )
        order_id = created_ord["id"]
        item_id = store.order_items_by_order_id[order_id][0]["item_id"]

        # Partial customer return #1 (4 of 10)
        rma1 = svc.create_return(
            {
                "returnType": "customer_return",
                "orderId": order_id,
                "reasonCode": "DAMAGED_IN_TRANSIT",
                "reasonNotes": "Outer carton crushed",
                "items": [{"orderItemId": item_id, "requestedQty": 4}],
            },
            ctx_ord,
            idempotency_key="rma-cust-1",
        )
        assert rma1["status"] == "requested"
        assert rma1["returnType"] == "customer_return"
        assert rma1["totalRequestedQty"] == 4.0
        assert rma1["version"] == 1

        # Idempotent replay returns exact same RMA
        rma1_replay = svc.create_return(
            {
                "returnType": "customer_return",
                "orderId": order_id,
                "reasonCode": "DAMAGED_IN_TRANSIT",
                "reasonNotes": "Outer carton crushed",
                "items": [{"orderItemId": item_id, "requestedQty": 4}],
            },
            ctx_ord,
            idempotency_key="rma-cust-1",
        )
        assert rma1_replay["rmaId"] == rma1["rmaId"]

        # Partial customer return #2 (5 of remaining 6 -> cumulative 9 of 10)
        rma2 = svc.create_return(
            {
                "returnType": "customer_return",
                "orderId": order_id,
                "reasonCode": "WRONG_SPEC",
                "items": [{"orderItemId": item_id, "requestedQty": 5}],
            },
            ctx_ord,
        )
        assert rma2["rmaId"] != rma1["rmaId"]

        # Over-return #3 (2 > remaining 1) rejected with 409 RETURN_QUANTITY_EXCEEDED
        try:
            svc.create_return(
                {
                    "returnType": "customer_return",
                    "orderId": order_id,
                    "reasonCode": "DAMAGED_IN_TRANSIT",
                    "items": [{"orderItemId": item_id, "requestedQty": 2}],
                },
                ctx_ord,
            )
            raise AssertionError("Expected RETURN_QUANTITY_EXCEEDED")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "RETURN_QUANTITY_EXCEEDED"

        # RMA entity-version update via authorize_return (v1 -> v2) and stale version conflict
        auth_res = svc.authorize_return(rma1["rmaId"], ctx_ord, expected_version=1)
        assert auth_res["status"] == "authorized"
        assert auth_res["version"] == 2
        assert store.get_version(f"rma:{rma1['rmaId']}") == 2

        try:
            svc.authorize_return(rma1["rmaId"], ctx_ord, expected_version=1)
            raise AssertionError("Expected VERSION_CONFLICT")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "VERSION_CONFLICT"

        # Supplier RMA creation against existing GRN
        grn_rows = [g for g in store.get_table("goods_receipt_notes") if g.get("tenant_id") == "T001"]
        assert grn_rows
        grn = grn_rows[0]
        grn_lines = store.grn_lines_by_grn_id.get(grn["grn_id"], [])
        assert grn_lines
        gl = grn_lines[0]
        sup_qty = min(2.0, float(gl.get("qty_received") or 1))
        sup_rma = svc.create_return(
            {
                "returnType": "supplier_return",
                "grnId": grn["grn_id"],
                "poId": grn["po_id"],
                "reasonCode": "QUALITY_FAIL",
                "items": [{"grnLineId": gl["grn_line_id"], "requestedQty": sup_qty}],
            },
            ctx_ord,
        )
        assert sup_rma["returnType"] == "supplier_return"
        assert sup_rma["grnId"] == grn["grn_id"]
        assert sup_rma["poId"] == grn["po_id"]
    finally:
        store.close()


def test_rma_api_rbac_invalid_sources_cross_tenant_and_concurrency(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx_ord = _ctx()
        created_ord = svc.create_order(
            {"customerId": "CUS-0001", "productId": "PRD-001", "quantity": 5, "plantId": "P01"},
            ctx_ord,
        )
        order_id = created_ord["id"]
        item_id = store.order_items_by_order_id[order_id][0]["item_id"]

        app = create_app(store)
        with TestClient(app) as client:
            # Unauthorized role (Logistics Manager lacks rma.create) -> 403
            r_unauth = client.post(
                "/api/v1/returns",
                headers={"X-Dev-Role": "Logistics Manager", "X-Dev-User-Id": "USR-010", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"returnType": "customer_return", "orderId": order_id, "reasonCode": "DAMAGED", "items": [{"orderItemId": item_id, "requestedQty": 1}]},
            )
            assert r_unauth.status_code == 403

            # Cross-tenant Order Manager (T002) cannot create RMA against T001 order -> 403/404
            r_xtenant = client.post(
                "/api/v1/returns",
                headers={"X-Dev-Role": "Order Manager", "X-Dev-User-Id": "USR-003", "X-Tenant-Id": "T002", "X-Plant-Id": "P01"},
                json={"returnType": "customer_return", "orderId": order_id, "reasonCode": "DAMAGED", "items": [{"orderItemId": item_id, "requestedQty": 1}]},
            )
            assert r_xtenant.status_code in (403, 404)

            # Invalid source reference -> 404
            r_missing = client.post(
                "/api/v1/returns",
                headers={"X-Dev-Role": "Order Manager", "X-Dev-User-Id": "USR-003", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"returnType": "customer_return", "orderId": "SO-DOES-NOT-EXIST", "reasonCode": "DAMAGED", "items": [{"orderItemId": item_id, "requestedQty": 1}]},
            )
            assert r_missing.status_code == 404

            # Authorized create via HTTP -> 201
            r_ok = client.post(
                "/api/v1/returns",
                headers={"X-Dev-Role": "Order Manager", "X-Dev-User-Id": "USR-003", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"returnType": "customer_return", "orderId": order_id, "reasonCode": "DAMAGED", "items": [{"orderItemId": item_id, "requestedQty": 2}]},
            )
            assert r_ok.status_code == 201
            rma_id = r_ok.json()["data"]["rmaId"]

            # List and Detail via HTTP
            r_list = client.get(
                "/api/v1/returns",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
            )
            assert r_list.status_code == 200
            assert any(x["rmaId"] == rma_id for x in r_list.json()["data"]["items"])

            r_det = client.get(
                f"/api/v1/returns/{rma_id}",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
            )
            assert r_det.status_code == 200
            assert r_det.json()["data"]["items"][0]["requestedQty"] == 2

            # Cross-tenant GET detail -> 403/404
            r_det_xt = client.get(
                f"/api/v1/returns/{rma_id}",
                headers={"X-Dev-Role": "Order Manager", "X-Dev-User-Id": "USR-003", "X-Tenant-Id": "T002", "X-Plant-Id": "P01"},
            )
            assert r_det_xt.status_code in (403, 404)

        # Concurrent over-return race (3 remaining: two concurrent requests for 2 each -> 1 succeeds, 1 gets 409)
        def _race_create() -> str:
            try:
                svc.create_return(
                    {"returnType": "customer_return", "orderId": order_id, "reasonCode": "DAMAGED", "items": [{"orderItemId": item_id, "requestedQty": 2}]},
                    ctx_ord,
                )
                return "CREATED"
            except HttpError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_create)
            f2 = pool.submit(_race_create)
            outcomes = sorted([f1.result(), f2.result()])
        assert outcomes == ["CREATED", "RETURN_QUANTITY_EXCEEDED"]
    finally:
        store.close()
