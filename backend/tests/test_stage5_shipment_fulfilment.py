from __future__ import annotations

from pathlib import Path
from typing import Tuple
import pytest

from app.data.data_store import RelationalDataStore
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


def _make_service(tmp_path: Path) -> Tuple[RelationalDataStore, PlatformService]:
    store = RelationalDataStore(db_path=tmp_path / "stage5.sqlite")
    store.load_all()
    return store, PlatformService(store)


def _ctx(tenant_id: str = "T001", plant_id: str = "P01", user_id: str = "USR-005", role: str = "Supply Chain Manager") -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role=role,
        permissions=[
            "order.create",
            "order.validate",
            "order.view",
            "shipment.create",
            "shipment.dispatch",
            "shipment.cancel",
            "shipment.pod.submit",
            "approval.decide",
            "analytics.view",
            "system.all",
        ],
        allowed_plants=["P01", "P02"],
    )


def _seed_confirmed_order_with_hard_reservation(
    store: RelationalDataStore,
    svc: PlatformService,
    ctx: RequestContext,
    *,
    qty: int = 10,
) -> Tuple[str, str, str, float, float]:
    created = svc.create_order(
        {
            "customerId": "CUS-0001",
            "productId": "PRD-001",
            "quantity": qty,
            "requestedDate": "2026-12-28",
            "plantId": "P01",
        },
        ctx,
    )
    order_id = created["id"]
    item_id = store.order_items_by_order_id[order_id][0]["item_id"]

    stock_row = next(
        s for s in store.get_table("inventory_stock")
        if s.get("tenant_id") == "T001" and s.get("plant_id") == "P01"
    )
    stock_id = stock_row["stock_id"]
    initial_on_hand = float(stock_row["on_hand"])
    initial_reserved = float(stock_row["reserved"])

    def _tx(tx):
        ord_row = store.orders_by_id[order_id]
        tx.upsert("customer_orders", {**ord_row, "status": "confirmed", "feasibility_status": "feasible"}, ord_row)
        tx.upsert(
            "inventory_stock",
            {**stock_row, "reserved": str(initial_reserved + qty)},
            stock_row,
        )
        tx.upsert(
            "stock_reservations",
            {
                "reservation_id": f"RSV-S5-{order_id}",
                "order_id": order_id,
                "stock_id": stock_id,
                "quantity": str(qty),
                "expires_at": "2026-12-28 23:59:00",
                "order_item_id": item_id,
                "bom_id": "",
                "reservation_type": "hard",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": svc._now_str(),
                "updated_at": svc._now_str(),
            },
            None,
        )
        tx.upsert(
            "trade_documents",
            {
                "document_id": "DOC-POD-1",
                "order_id": order_id,
                "doc_type": "pod",
                "file_url": "https://example.invalid/doc-pod-1.pdf",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": svc._now_str(),
                "updated_at": svc._now_str(),
            },
            None,
        )
        tx.on_after_commit(
            lambda: store.orders_by_id.__setitem__(
                order_id, store.get_live_row("customer_orders", order_id) or ord_row
            )
        )

    store.run_transaction(svc._actor(ctx), "SEED_ORDER_RSV", _tx)
    return order_id, item_id, stock_id, initial_on_hand, initial_reserved


def test_cancel_before_dispatch_and_after_booking_with_eligible_reservation_release(tmp_path: Path) -> None:
    store, svc = _make_service(tmp_path)
    try:
        ctx = _ctx()
        order_id, item_id, stock_id, init_on_hand, init_reserved = _seed_confirmed_order_with_hard_reservation(
            store, svc, ctx, qty=10
        )

        # 1. Cancel before dispatch (pending_booking) WITHOUT releaseReservations -> reservation stays active
        shp1 = svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 10}],
            },
            ctx,
        )
        res1 = svc.cancel_shipment(shp1["shipmentId"], {"reason": "Carrier rescheduled"}, ctx)
        assert res1["status"] == "cancelled"
        assert res1["orderFulfilment"]["remainingToShipQty"] == 10.0
        assert res1["orderFulfilment"]["releasedReservationsCount"] == 0

        st_after_1 = store.get_live_row("inventory_stock", stock_id)
        assert float(st_after_1["on_hand"]) == init_on_hand
        assert float(st_after_1["reserved"]) == init_reserved + 10.0

        # 2. Book replacement shipment, then cancel AFTER booking WITH releaseReservations=True
        shp2 = svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 10}],
            },
            ctx,
        )
        svc.approve_shipment_booking(shp2["shipmentId"], _ctx(user_id="USR-017", role="Logistics Lead"))
        res2 = svc.cancel_shipment(
            shp2["shipmentId"],
            {"reason": "Customer deferred dispatch", "releaseReservations": True},
            ctx,
        )
        assert res2["status"] == "cancelled"
        assert res2["orderFulfilment"]["releasedReservationsCount"] == 1
        assert res2["orderFulfilment"]["releasedHardQty"] == 10.0

        st_after_2 = store.get_live_row("inventory_stock", stock_id)
        assert float(st_after_2["on_hand"]) == init_on_hand  # Never restored/mutated
        assert float(st_after_2["reserved"]) == init_reserved

        # 3. Verify no duplicate release on subsequent shipment cancellation
        shp3 = svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 10}],
            },
            ctx,
        )
        res3 = svc.cancel_shipment(
            shp3["shipmentId"],
            {"reason": "Cancel again", "releaseReservations": True},
            ctx,
        )
        assert res3["orderFulfilment"]["releasedReservationsCount"] == 0
        assert res3["orderFulfilment"]["releasedHardQty"] == 0.0
        assert float(store.get_live_row("inventory_stock", stock_id)["reserved"]) == init_reserved
    finally:
        store.close()


def test_partial_delivery_and_partial_cancellation_preserves_fulfilled_qty_and_blocks_over_release(tmp_path: Path) -> None:
    store, svc = _make_service(tmp_path)
    try:
        ctx = _ctx()
        order_id, item_id, stock_id, init_on_hand, init_reserved = _seed_confirmed_order_with_hard_reservation(
            store, svc, ctx, qty=10
        )

        # Partial shipment 1 (6 units) -> booked -> dispatched -> delivered with verified POD
        shp1 = svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 6}],
            },
            ctx,
        )
        svc.approve_shipment_booking(shp1["shipmentId"], _ctx(user_id="USR-017", role="Logistics Lead"))
        svc.dispatch_shipment(shp1["shipmentId"], {"dispatchDate": "2026-12-03", "vehicleNo": "TN01XX0001"}, ctx)
        svc.submit_pod(
            shp1["shipmentId"],
            {
                "documentId": "DOC-POD-1",
                "signedBy": "Receiver A",
                "receiverDesignation": "Warehouse Manager",
                "receiverOrganisation": "Acme Corp",
                "deliveredAt": "2026-12-03T12:00:00Z",
                "discrepancyStatus": "none",
            },
            ctx,
        )

        # Partial shipment 2 (4 units) -> cancelled with releaseReservations=True -> NOT eligible because 6 units delivered
        shp2 = svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 4}],
            },
            ctx,
        )
        cancel_res = svc.cancel_shipment(
            shp2["shipmentId"],
            {"reason": "Truck unavailable", "releaseReservations": True},
            ctx,
        )
        assert cancel_res["orderFulfilment"]["deliveredQty"] == 6.0
        assert cancel_res["orderFulfilment"]["remainingUnfulfilledQty"] == 4.0
        assert cancel_res["orderFulfilment"]["remainingToShipQty"] == 4.0
        assert cancel_res["orderFulfilment"]["releasedReservationsCount"] == 0
        assert store.orders_by_id[order_id]["status"] == "partially_delivered"
        assert float(store.get_live_row("inventory_stock", stock_id)["on_hand"]) == init_on_hand

        # Cannot ship 5 units when only 4 remain unfulfilled
        with pytest.raises(HttpError) as exc_info:
            svc.create_shipment(
                {
                    "orderId": order_id,
                    "carrierId": "CAR-001",
                    "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 5}],
                },
                ctx,
            )
        assert exc_info.value.code == "PACKAGE_QUANTITY_EXCEEDED"

        # Replacement shipment for remaining 4 units succeeds
        shp3 = svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 4}],
            },
            ctx,
        )
        assert shp3["status"] == "pending_booking"
    finally:
        store.close()


def test_failed_delivery_allows_replacement_shipment_without_restoring_inventory_or_over_shipping(tmp_path: Path) -> None:
    store, svc = _make_service(tmp_path)
    try:
        ctx = _ctx()
        order_id, item_id, stock_id, init_on_hand, init_reserved = _seed_confirmed_order_with_hard_reservation(
            store, svc, ctx, qty=8
        )

        shp1 = svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 8}],
            },
            ctx,
        )
        svc.approve_shipment_booking(shp1["shipmentId"], _ctx(user_id="USR-017", role="Logistics Lead"))
        svc.dispatch_shipment(shp1["shipmentId"], {"dispatchDate": "2026-12-03", "vehicleNo": "TN01XX0001"}, ctx)

        fail_res = svc.mark_delivery_failed(
            shp1["shipmentId"],
            {"reason": "Customer gate closed", "location": "Mumbai Hub"},
            ctx,
        )
        assert fail_res["status"] == "failed_delivery"
        assert fail_res["orderFulfilment"]["remainingToShipQty"] == 8.0
        assert fail_res["orderFulfilment"]["retryEligible"] is True

        # Inventory & reservations untouched on failed delivery
        st = store.get_live_row("inventory_stock", stock_id)
        assert float(st["on_hand"]) == init_on_hand
        assert float(st["reserved"]) == init_reserved + 8.0

        # Replacement shipment succeeds
        shp2 = svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 8}],
            },
            ctx,
        )
        assert shp2["status"] == "pending_booking"

        # Reconciliation does NOT report over_shipped for this order
        recon = svc.get_reconciliation_report(plant_id="P01", ctx=ctx)
        over_shipped_orders = {x["orderId"] for x in recon["outboundOrderShipment"]["overShipped"]}
        assert order_id not in over_shipped_orders

        # Tenant isolation check
        other_ctx = _ctx(tenant_id="T002")
        with pytest.raises(HttpError) as exc_tenant:
            svc.cancel_shipment(shp2["shipmentId"], {"reason": "Unauthorized"}, other_ctx)
        assert exc_tenant.value.status_code in (403, 404)
    finally:
        store.close()
