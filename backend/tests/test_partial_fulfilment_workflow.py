from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Tuple

from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


def _setup(tmp_path: Path) -> Tuple[RelationalDataStore, PlatformService]:
    store = RelationalDataStore(db_path=tmp_path / "pf.sqlite")
    store.load_all()
    return store, PlatformService(store)


def _ctx(
    *,
    tenant_id: str = "T001",
    user_id: str = "USR-003",
    role: str = "Order Manager",
    permissions: list[str] | None = None,
) -> RequestContext:
    perms = permissions or [
        "order.view",
        "order.create",
        "order.validate",
        "order.fulfilment.propose",
        "order.fulfilment.acceptance.record",
    ]
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id="P01",
        user_id=user_id,
        role=role,
        permissions=perms,
        allowed_plants=["P01", "P02"],
    )


def test_partial_fulfilment_proposal_acceptance_approval_and_validation(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx_ord = _ctx()
        created = svc.create_order(
            {
                "customerId": "CUS-0001",
                "productId": "PRD-001",
                "quantity": 10,
                "requestedDate": "2026-12-28",
                "plantId": "P01",
            },
            ctx_ord,
        )
        order_id = created["id"]
        item_id = store.order_items_by_order_id[order_id][0]["item_id"]

        # Confirm order for shipment test
        def _confirm(tx):
            ord_row = store.orders_by_id[order_id]
            tx.upsert("customer_orders", {**ord_row, "status": "confirmed", "feasibility_status": "feasible"}, ord_row)
            tx.on_after_commit(
                lambda: store.orders_by_id.__setitem__(
                    order_id, store.get_live_row("customer_orders", order_id) or ord_row
                )
            )

        store.run_transaction(svc._actor(ctx_ord), "CONFIRM_FOR_TEST", _confirm)

        # Ship 4 units first -> only 6 units remain eligible
        ctx_log = _ctx(
            user_id="USR-005",
            role="Supply Chain Manager",
            permissions=["order.view", "shipment.create", "system.all"],
        )
        svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 4}],
            },
            ctx_log,
        )

        # Excessive quantity (> 6) rejected
        try:
            svc.create_fulfilment_proposal(
                order_id,
                {"splits": [{"orderItemId": item_id, "quantity": 7}], "rationale": "Too much"},
                ctx_ord,
            )
            raise AssertionError("Expected FULFILMENT_QUANTITY_EXCEEDED")
        except HttpError as exc:
            assert exc.code == "FULFILMENT_QUANTITY_EXCEEDED"
            assert exc.status_code == 409

        # Invalid quantity rejected
        try:
            svc.create_fulfilment_proposal(
                order_id,
                {"splits": [{"orderItemId": item_id, "quantity": 0}]},
                ctx_ord,
            )
            raise AssertionError("Expected INVALID_INPUT")
        except HttpError as exc:
            assert exc.status_code == 400

        # Valid split proposal (4 + 2 = 6)
        prop = svc.create_fulfilment_proposal(
            order_id,
            {
                "splits": [
                    {"orderItemId": item_id, "quantity": 4, "requestedDate": "2026-12-28"},
                    {"orderItemId": item_id, "quantity": 2, "requestedDate": "2026-12-30"},
                ],
                "rationale": "Split around partial stock",
            },
            ctx_ord,
            idempotency_key="pf-prop-1",
        )
        assert prop["status"] == "PENDING_CUSTOMER_ACCEPTANCE"
        assert prop["totalProposedQty"] == 6.0
        proposal_id = prop["proposalId"]

        # Record customer acceptance (idempotent replay check + approval staging)
        acc = svc.record_fulfilment_customer_acceptance(
            order_id,
            proposal_id,
            {"acceptedBy": "Alice (Acme Buyer)", "decision": "ACCEPTED", "evidenceRefs": ["EMAIL-123"]},
            ctx_ord,
            idempotency_key="pf-acc-1",
        )
        assert acc["status"] == "PENDING_APPROVAL"
        assert acc["approvalId"]

        acc_replay = svc.record_fulfilment_customer_acceptance(
            order_id,
            proposal_id,
            {"acceptedBy": "Alice (Acme Buyer)", "decision": "ACCEPTED", "evidenceRefs": ["EMAIL-123"]},
            ctx_ord,
            idempotency_key="pf-acc-1",
        )
        assert acc_replay["approvalId"] == acc["approvalId"]

        # Duplicate/conflicting acceptance without idempotency key fails with 409
        try:
            svc.record_fulfilment_customer_acceptance(
                order_id,
                proposal_id,
                {"acceptedBy": "Bob", "decision": "REJECTED"},
                ctx_ord,
            )
            raise AssertionError("Expected PROPOSAL_ALREADY_DECIDED")
        except HttpError as exc:
            assert exc.code == "PROPOSAL_ALREADY_DECIDED"
            assert exc.status_code == 409

        # Approve via centralized DoA (distinct approver user) -> promotes schedules to planned
        ctx_approver = _ctx(
            user_id="USR-017",
            role="Order Commitment Approver",
            permissions=["order.view", "order.commitment.approve", "approval.assigned.view", "approval.decide"],
        )
        svc.decide_approval(
            acc["approvalId"],
            {"decision": "APPROVE", "reason": "Customer accepted split", "expectedVersion": 1},
            ctx_approver,
        )
        detail = svc.get_order_detail(order_id, None, ctx_ord)
        assert len(detail["fulfilmentSchedules"]) == 2
        assert any(p["proposalId"] == proposal_id and p["status"] == "APPROVED" for p in detail["fulfilmentProposals"])
    finally:
        store.close()


def test_partial_fulfilment_api_rbac_tenant_isolation_and_concurrency(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx_ord = _ctx()
        created = svc.create_order(
            {"customerId": "CUS-0001", "productId": "PRD-001", "quantity": 5, "plantId": "P01"},
            ctx_ord,
        )
        order_id = created["id"]
        item_id = store.order_items_by_order_id[order_id][0]["item_id"]

        app = create_app(store)
        with TestClient(app) as client:
            # Unauthorized role (Logistics Manager) -> 403
            r_unauth = client.post(
                f"/api/v1/orders/{order_id}/fulfilment-proposals",
                headers={"X-Dev-Role": "Logistics Manager", "X-Dev-User-Id": "USR-010", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"splits": [{"orderItemId": item_id, "quantity": 3}]},
            )
            assert r_unauth.status_code == 403

            # Cross-tenant Order Manager -> 403
            r_xtenant = client.post(
                f"/api/v1/orders/{order_id}/fulfilment-proposals",
                headers={"X-Dev-Role": "Order Manager", "X-Dev-User-Id": "USR-003", "X-Tenant-Id": "T002", "X-Plant-Id": "P01"},
                json={"splits": [{"orderItemId": item_id, "quantity": 3}]},
            )
            assert r_xtenant.status_code == 403

            # Authorized Order Manager creates proposal via HTTP
            r_ok = client.post(
                f"/api/v1/orders/{order_id}/fulfilment-proposals",
                headers={"X-Dev-Role": "Order Manager", "X-Dev-User-Id": "USR-003", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"splits": [{"orderItemId": item_id, "quantity": 3}], "rationale": "Initial split"},
            )
            assert r_ok.status_code == 201
            prop_id = r_ok.json()["data"]["proposalId"]

            # GET /orders/{order_id}/fulfilment includes proposals
            r_get = client.get(
                f"/api/v1/orders/{order_id}/fulfilment",
                headers={"X-Dev-Role": "Order Manager", "X-Dev-User-Id": "USR-003", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
            )
            assert r_get.status_code == 200
            assert len(r_get.json()["data"]["proposals"]) == 1

        # Concurrent customer acceptance: exactly one succeeds, one gets PROPOSAL_ALREADY_DECIDED
        def _accept_once(actor_name: str) -> str:
            try:
                svc.record_fulfilment_customer_acceptance(
                    order_id,
                    prop_id,
                    {"acceptedBy": actor_name, "decision": "ACCEPTED"},
                    ctx_ord,
                )
                return "OK"
            except HttpError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_accept_once, "Contact A")
            f2 = pool.submit(_accept_once, "Contact B")
            outcomes = sorted([f1.result(), f2.result()])

        assert outcomes == ["OK", "PROPOSAL_ALREADY_DECIDED"]
    finally:
        store.close()


def test_partial_fulfilment_cumulative_limits_duplicate_approval_rejection_and_revalidation(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx_ord = _ctx()
        ctx_approver = _ctx(
            user_id="USR-017",
            role="Order Commitment Approver",
            permissions=["order.view", "order.commitment.approve", "approval.assigned.view", "approval.decide"],
        )
        ctx_log = _ctx(
            user_id="USR-005",
            role="Supply Chain Manager",
            permissions=["order.view", "shipment.create", "system.all"],
        )
        created = svc.create_order(
            {"customerId": "CUS-0001", "productId": "PRD-001", "quantity": 10, "plantId": "P01"},
            ctx_ord,
        )
        order_id = created["id"]
        item_id = store.order_items_by_order_id[order_id][0]["item_id"]

        def _confirm(tx):
            ord_row = store.orders_by_id[order_id]
            tx.upsert("customer_orders", {**ord_row, "status": "confirmed", "feasibility_status": "feasible"}, ord_row)
            tx.on_after_commit(
                lambda: store.orders_by_id.__setitem__(
                    order_id, store.get_live_row("customer_orders", order_id) or ord_row
                )
            )

        store.run_transaction(svc._actor(ctx_ord), "CONFIRM_FOR_EDGE", _confirm)

        # 1. Cumulative validation across multiple pending proposals (6 + 5 > 10 rejected; 6 + 4 == 10 allowed)
        p1 = svc.create_fulfilment_proposal(order_id, {"splits": [{"orderItemId": item_id, "quantity": 6}]}, ctx_ord)
        try:
            svc.create_fulfilment_proposal(order_id, {"splits": [{"orderItemId": item_id, "quantity": 5}]}, ctx_ord)
            raise AssertionError("Expected cumulative FULFILMENT_QUANTITY_EXCEEDED")
        except HttpError as exc:
            assert exc.code == "FULFILMENT_QUANTITY_EXCEEDED"

        p2 = svc.create_fulfilment_proposal(order_id, {"splits": [{"orderItemId": item_id, "quantity": 4}]}, ctx_ord)

        # 2. Rejecting p2's approval marks p2 REJECTED without creating schedules or changing order/inventory, freeing 4 units
        a2 = svc.record_fulfilment_customer_acceptance(
            order_id, p2["proposalId"], {"acceptedBy": "Cust A", "decision": "ACCEPTED"}, ctx_ord
        )
        svc.decide_approval(
            a2["approvalId"],
            {"decision": "REJECT", "reason": "Schedule not feasible", "expectedVersion": 1},
            ctx_approver,
        )
        detail_after_rej = svc.get_order_detail(order_id, None, ctx_ord)
        p2_row = next(p for p in detail_after_rej["fulfilmentProposals"] if p["proposalId"] == p2["proposalId"])
        assert p2_row["status"] == "REJECTED"
        assert len(detail_after_rej["fulfilmentSchedules"]) == 0
        assert store.orders_by_id[order_id]["status"] == "confirmed"

        # 3. Accept p1 (6 units), then ship 5 units BEFORE approval -> approval must fail revalidation (only 5 remain)
        a1 = svc.record_fulfilment_customer_acceptance(
            order_id, p1["proposalId"], {"acceptedBy": "Cust A", "decision": "ACCEPTED"}, ctx_ord
        )
        svc.create_shipment(
            {
                "orderId": order_id,
                "carrierId": "CAR-001",
                "packages": [{"orderItemId": item_id, "productId": "PRD-001", "quantity": 5}],
            },
            ctx_log,
        )
        try:
            svc.decide_approval(
                a1["approvalId"],
                {"decision": "APPROVE", "reason": "Should fail revalidation", "expectedVersion": 1},
                ctx_approver,
            )
            raise AssertionError("Expected approval-time FULFILMENT_QUANTITY_EXCEEDED")
        except HttpError as exc:
            assert exc.code == "FULFILMENT_QUANTITY_EXCEEDED"

        # 4. Reject p1 (freeing 5 remaining units), then create & approve valid 4-unit proposal, and verify duplicate approval raises 409
        svc.decide_approval(
            a1["approvalId"],
            {"decision": "REJECT", "reason": "Superseded by shipment", "expectedVersion": 1},
            ctx_approver,
        )
        p3 = svc.create_fulfilment_proposal(order_id, {"splits": [{"orderItemId": item_id, "quantity": 4}]}, ctx_ord)
        a3 = svc.record_fulfilment_customer_acceptance(
            order_id, p3["proposalId"], {"acceptedBy": "Cust A", "decision": "ACCEPTED"}, ctx_ord
        )
        svc.decide_approval(
            a3["approvalId"],
            {"decision": "APPROVE", "reason": "Approved split", "expectedVersion": 1},
            ctx_approver,
        )
        assert len(svc.get_order_detail(order_id, None, ctx_ord)["fulfilmentSchedules"]) == 1

        try:
            svc.decide_approval(
                a3["approvalId"],
                {"decision": "APPROVE", "reason": "Duplicate", "expectedVersion": 2},
                ctx_approver,
            )
            raise AssertionError("Expected APPROVAL_ALREADY_DECIDED")
        except HttpError as exc:
            assert exc.code == "APPROVAL_ALREADY_DECIDED"
        assert len(svc.get_order_detail(order_id, None, ctx_ord)["fulfilmentSchedules"]) == 1
    finally:
        store.close()
