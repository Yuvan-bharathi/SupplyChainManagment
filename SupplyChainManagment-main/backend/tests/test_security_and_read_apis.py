from __future__ import annotations

from pathlib import Path
from typing import Generator

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore, TransactionActor
from app.main import create_app
from app.middleware.context import RequestContext, VerifiedIdentity


@pytest.fixture(scope="module")
def api_client(tmp_path_factory: pytest.TempPathFactory) -> Generator[tuple[TestClient, RelationalDataStore], None, None]:
    db_file = tmp_path_factory.mktemp("api_step2") / "step2_read.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()

    # Seed foreign-tenant (T002), empty-tenant (''), multi-tenant USR-MULTI, and GLOBAL currency entry
    store.run_transaction(
        TransactionActor(tenant_id="T002", plant_id="P01", user_id="SYSTEM", role="system_seed"),
        "SEED_STEP2_ISOLATION",
        lambda tx: (
            tx.upsert(
                "tenants",
                {
                    "tenant_code": "TENANT-TWO",
                    "name": "Tenant Two",
                    "status": "active",
                    "isolation_mode": "shared_rls",
                    "configuration_ref": "",
                    "tenant_id": "T002",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "users_and_roles",
                {
                    "user_id": "USR-MULTI",
                    "name": "Multi Tenant User",
                    "email": "multi@gwc.example",
                    "role": "Order Manager",
                    "is_active": "True",
                    "tenant_id": "T001",
                    "plant_id": "",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "user_plants",
                {
                    "user_id": "USR-MULTI",
                    "tenant_id": "T001",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "user_plants",
                {
                    "user_id": "USR-MULTI",
                    "tenant_id": "T002",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "customer_orders",
                {
                    "order_id": "SO-T002-01",
                    "customer_id": "CUS-0001",
                    "customer_po_no": "T2/PO/001",
                    "source_document_id": "DOC-T2-1",
                    "requested_date": "2026-12-28",
                    "promised_date": "",
                    "feasibility_status": "pending",
                    "total_amount": "50000",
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
                "customer_orders",
                {
                    "order_id": "SO-EMPTY-T",
                    "customer_id": "CUS-0001",
                    "customer_po_no": "EMPTY-TENANT-PO",
                    "source_document_id": "DOC-EMPTY-1",
                    "requested_date": "2026-12-28",
                    "promised_date": "",
                    "feasibility_status": "pending",
                    "total_amount": "10000",
                    "currency_code": "INR",
                    "status": "received",
                    "ship_to": "Chennai",
                    "priority": "normal",
                    "payment_terms": "Net 30",
                    "tenant_id": "",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "suppliers",
                {
                    "supplier_id": "SUP-EMPTY-T",
                    "name": "Blank Tenant Supplier",
                    "country": "IN",
                    "risk_tier": "A",
                    "tenant_id": "",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "currencies",
                {
                    "currency_code": "GLB_USD",
                    "name": "Global Reference USD",
                    "rate_to_inr": "84",
                    "tenant_id": "GLOBAL",
                    "plant_id": "",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "currencies",
                {
                    "currency_code": "ORPHAN_CUR",
                    "name": "Broken Blank Currency",
                    "rate_to_inr": "1",
                    "tenant_id": "",
                    "plant_id": "",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.on_after_commit(
                lambda: (
                    store.users_by_id.__setitem__(
                        "USR-MULTI", store.get_live_row("users_and_roles", "USR-MULTI")  # type: ignore[arg-type]
                    ),
                    store.user_plants_by_user_tenant.__setitem__("USR-MULTI:T001", ["P01"]),
                    store.user_plants_by_user_tenant.__setitem__("USR-MULTI:T002", ["P01"]),
                    store.orders_by_id.__setitem__(
                        "SO-T002-01", store.get_live_row("customer_orders", "SO-T002-01")  # type: ignore[arg-type]
                    ),
                    store.orders_by_id.__setitem__(
                        "SO-EMPTY-T", store.get_live_row("customer_orders", "SO-EMPTY-T")  # type: ignore[arg-type]
                    ),
                    store.suppliers_by_id.__setitem__(
                        "SUP-EMPTY-T", store.get_live_row("suppliers", "SUP-EMPTY-T")  # type: ignore[arg-type]
                    ),
                )
            ),
        ),
    )

    app = create_app(store)
    with TestClient(app) as client:
        yield client, store
    store.close()


def test_public_health_and_all_get_endpoints(api_client: tuple[TestClient, RelationalDataStore]) -> None:
    client, _store = api_client

    for path in ("/api/v1/health", "/api/v1/system/dataset-health"):
        res = client.get(path)
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["data"]["status"] == "HEALTHY"
        assert body["data"]["tablesLoaded"] == 94

    admin_p01 = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-001",
        "X-Dev-Role": "Platform Administrator",
    }
    admin_p02 = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P02",
        "X-Dev-User-Id": "USR-001",
        "X-Dev-Role": "Platform Administrator",
    }

    get_cases = [
        ("/api/v1/me", admin_p01),
        ("/api/v1/workspaces", admin_p01),
        ("/api/v1/me/notifications", {"X-Plant-Id": "P02", "X-Dev-User-Id": "USR-004", "X-Dev-Role": "Buyer / Procurement User"}),
        ("/api/v1/dashboard?plant_id=P01", admin_p01),
        ("/api/v1/orders?plant_id=P01&limit=5", admin_p01),
        ("/api/v1/orders/SO-000001", admin_p02),
        ("/api/v1/orders/SO-000001/workflow", admin_p02),
        ("/api/v1/orders/SO-000001/feasibility", admin_p02),
        ("/api/v1/orders/SO-000001/fulfilment", admin_p02),
        ("/api/v1/orders/SO-000001/commitment", admin_p02),
        ("/api/v1/inventory/summary?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Inventory Manager"}),
        ("/api/v1/inventory/materials/MAT-0001?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Inventory Manager"}),
        ("/api/v1/inventory/shortages?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Inventory Manager"}),
        ("/api/v1/inventory/ledger?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Inventory Manager"}),
        ("/api/v1/inventory/transfers?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Inventory Manager"}),
        ("/api/v1/procurement/rfqs?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Buyer / Procurement User"}),
        ("/api/v1/procurement/purchase-orders?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Buyer / Procurement User"}),
        ("/api/v1/approvals/assigned?plant_id=P01", admin_p01),
        ("/api/v1/approvals/department?plant_id=P01", admin_p01),
        ("/api/v1/approvals/delegations?plant_id=P01", admin_p01),
        ("/api/v1/inbound/receipts?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Warehouse / Receiving User"}),
        ("/api/v1/inbound/asns?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Warehouse / Receiving User"}),
        ("/api/v1/logistics/shipments?plant_id=P02", {"X-Plant-Id": "P02", "X-Dev-Role": "Logistics Manager"}),
        ("/api/v1/logistics/shipments/SHP-000001", {"X-Plant-Id": "P02", "X-Dev-Role": "Logistics Manager"}),
        ("/api/v1/logistics/pod/POD-000001", {"X-Plant-Id": "P02", "X-Dev-Role": "Logistics Manager"}),
        ("/api/v1/exceptions?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Supply Chain Manager"}),
        ("/api/v1/analytics/overview?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Supply Chain Manager"}),
        ("/api/v1/suppliers", {"X-Plant-Id": "P01", "X-Dev-Role": "Supply Chain Manager"}),
        ("/api/v1/production/readiness?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Supply Chain Manager"}),
        ("/api/v1/agent-operations/pipeline?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Supply Chain Manager"}),
        ("/api/v1/agent-operations/runs?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Platform Support / Operations"}),
        ("/api/v1/agent-operations/integrations?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Platform Support / Operations"}),
        ("/api/v1/audit/events?plant_id=P01", {"X-Plant-Id": "P01", "X-Dev-Role": "Auditor"}),
        ("/api/v1/admin/overview", admin_p01),
    ]

    for url, headers in get_cases:
        resp = client.get(url, headers=headers)
        assert resp.status_code == 200, f"GET {url} failed with {resp.status_code}: {resp.text}"
        assert resp.json()["ok"] is True

    # Order 360 & pipeline specific assertions
    order_detail = client.get("/api/v1/orders/SO-000001", headers=admin_p02).json()["data"]
    assert len(order_detail["items"]) > 0
    assert isinstance(order_detail["inboundMessages"], list)
    assert isinstance(order_detail["stockReservations"], list)

    pipeline = client.get("/api/v1/agent-operations/pipeline?plant_id=P01", headers=admin_p01).json()["data"]
    assert pipeline["plantId"] == "P01"
    assert len(pipeline["sources"]) == 4
    assert len(pipeline["specialists"]) == 5

    # Unknown route preserves ENDPOINT_NOT_FOUND envelope
    not_found = client.get("/api/v1/does-not-exist", headers=admin_p01)
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "ENDPOINT_NOT_FOUND"


def test_rbac_plant_isolation_and_notifications_scoping(api_client: tuple[TestClient, RelationalDataStore]) -> None:
    client, _store = api_client

    # RBAC: Logistics Lead lacks pod.review -> 403
    pod_forbidden = client.get(
        "/api/v1/logistics/pod/POD-000001",
        headers={"X-Plant-Id": "P02", "X-Dev-Role": "Logistics Lead"},
    )
    assert pod_forbidden.status_code == 403
    assert pod_forbidden.json()["error"]["code"] == "PERMISSION_DENIED"

    # Plant isolation: USR-001 is P01-only in user_plants
    p01_user = {"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-001", "X-Dev-Role": "Order Manager"}
    assert client.get("/api/v1/orders?plant_id=P02", headers=p01_user).status_code == 403
    assert client.get("/api/v1/orders?plant_id=ALL", headers=p01_user).status_code == 403
    assert client.get("/api/v1/orders/SO-000001", headers=p01_user).status_code == 403  # SO-000001 is P02
    assert client.get("/api/v1/orders/SO-000001/workflow", headers=p01_user).status_code == 403

    # Controlled dev persona USR-06 (P01-only)
    assert (
        client.get(
            "/api/v1/inventory/summary",
            headers={"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-06", "X-Dev-Role": "Warehouse / Receiving User"},
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/inventory/summary",
            headers={"X-Plant-Id": "P02", "X-Dev-User-Id": "USR-06", "X-Dev-Role": "Warehouse / Receiving User"},
        ).status_code
        == 403
    )

    # /me/notifications strictly filters to authenticated user, tenant, and plant
    notifs = client.get(
        "/api/v1/me/notifications",
        headers={"X-Plant-Id": "P02", "X-Dev-User-Id": "USR-004", "X-Dev-Role": "Buyer / Procurement User"},
    )
    assert notifs.status_code == 200
    items = notifs.json()["data"]
    assert len(items) > 0
    for n in items:
        assert n["recipient_user_id"] == "USR-004"
        assert n["plant_id"] == "P02"
        assert n["tenant_id"] == "T001"


def test_tenant_isolation_unknown_user_and_global_reference_rules(
    api_client: tuple[TestClient, RelationalDataStore],
) -> None:
    client, store = api_client
    from app.services.platform_service import PlatformService

    service = PlatformService(store)

    # 1. Unknown user rejected even with Platform Administrator role
    unknown = client.get(
        "/api/v1/orders",
        headers={
            "X-Tenant-Id": "T001",
            "X-Plant-Id": "P01",
            "X-Dev-User-Id": "USR-UNKNOWN-999",
            "X-Dev-Role": "Platform Administrator",
        },
    )
    assert unknown.status_code == 403
    assert unknown.json()["error"]["code"] == "USER_TENANT_FORBIDDEN"

    # 2. Platform Administrator cannot switch to unauthorized tenant (T002 or T999)
    p01_admin = {
        "X-Tenant-Id": "T001",
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": "USR-001",
        "X-Dev-Role": "Platform Administrator",
    }
    assert (
        client.get(
            "/api/v1/orders",
            headers={**p01_admin, "X-Tenant-Id": "T002"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/orders",
            headers={**p01_admin, "X-Tenant-Id": "T999"},
        ).status_code
        == 403
    )

    # 3. Cross-tenant & empty-tenant records blocked on single-entity reads and excluded from lists
    assert client.get("/api/v1/orders/SO-T002-01", headers=p01_admin).status_code == 403
    assert client.get("/api/v1/orders/SO-EMPTY-T", headers=p01_admin).status_code == 403

    t1_orders = client.get("/api/v1/orders?search=EMPTY-TENANT-PO&limit=50", headers=p01_admin).json()["data"]["items"]
    assert not any(o["id"] == "SO-EMPTY-T" for o in t1_orders)

    t1_suppliers = client.get("/api/v1/suppliers", headers=p01_admin).json()["data"]
    assert not any(s["supplier_id"] == "SUP-EMPTY-T" for s in t1_suppliers)

    # 4. Multi-tenant user USR-MULTI accesses P01 on both T001 and T002 cleanly
    me_t2 = client.get(
        "/api/v1/me",
        headers={
            "X-Tenant-Id": "T002",
            "X-Plant-Id": "P01",
            "X-Dev-User-Id": "USR-MULTI",
            "X-Dev-Role": "Order Manager",
        },
    )
    assert me_t2.status_code == 200
    assert me_t2.json()["data"]["tenantId"] == "T002"
    assert sorted(me_t2.json()["data"]["allowedTenants"]) == ["T001", "T002"]

    t2_order = client.get(
        "/api/v1/orders/SO-T002-01",
        headers={
            "X-Tenant-Id": "T002",
            "X-Plant-Id": "P01",
            "X-Dev-User-Id": "USR-MULTI",
            "X-Dev-Role": "Order Manager",
        },
    )
    assert t2_order.status_code == 200
    assert t2_order.json()["data"]["id"] == "SO-T002-01"

    # 5. GLOBAL_REFERENCE_TABLES allows tenant_id='GLOBAL' across tenants, excludes blank tenant_id
    cur_t1 = service.get_reference_catalog(
        "currencies",
        RequestContext("T001", ["T001"], None, "USR-001", "Platform Administrator", ["system.all"], ["P01"]),
    )
    cur_t2 = service.get_reference_catalog(
        "currencies",
        RequestContext("T002", ["T002"], None, "USR-MULTI", "Order Manager", ["order.view"], ["P01"]),
    )
    assert any(c["currency_code"] == "GLB_USD" for c in cur_t1)
    assert any(c["currency_code"] == "GLB_USD" for c in cur_t2)
    assert not any(c["currency_code"] == "ORPHAN_CUR" for c in cur_t1)
    assert not any(c["currency_code"] == "ORPHAN_CUR" for c in cur_t2)


def test_production_auth_boundary_validation_envelope_error_parity_and_rfq_isolation(
    api_client: tuple[TestClient, RelationalDataStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, store = api_client

    # Seed inactive user, colliding RFQ/PO IDs across T001 and T002
    store.run_transaction(
        TransactionActor(tenant_id="T001", plant_id="P01", user_id="SYSTEM", role="system_seed"),
        "SEED_STEP2_EDGE_CASES",
        lambda tx: (
            tx.upsert(
                "users_and_roles",
                {
                    "user_id": "USR-INACTIVE",
                    "name": "Inactive User",
                    "email": "inactive@gwc.example",
                    "role": "order_desk_executive",
                    "is_active": "False",
                    "tenant_id": "T001",
                    "plant_id": "",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "rfqs",
                {
                    "rfq_id": "RFQ-COLLIDE",
                    "proposal_id": "PRP-C1",
                    "deadline": "2026-12-30",
                    "status": "awarded",
                    "tenant_id": "T001",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "purchase_orders",
                {
                    "po_id": "PO-T2-COLLIDE",
                    "rfq_id": "RFQ-COLLIDE",
                    "supplier_id": "SUP-0001",
                    "budget_id": "BUD-0001",
                    "approval_id": "APR-C2",
                    "total_cost": "999999",
                    "currency_code": "INR",
                    "status": "approved",
                    "tenant_id": "T002",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.upsert(
                "purchase_orders",
                {
                    "po_id": "PO-T1-COLLIDE",
                    "rfq_id": "RFQ-COLLIDE",
                    "supplier_id": "SUP-0001",
                    "budget_id": "BUD-0001",
                    "approval_id": "APR-C1",
                    "total_cost": "500000",
                    "currency_code": "INR",
                    "status": "pending_approval",
                    "tenant_id": "T001",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            ),
            tx.on_after_commit(
                lambda: (
                    store.users_by_id.__setitem__(
                        "USR-INACTIVE", store.get_live_row("users_and_roles", "USR-INACTIVE")  # type: ignore[arg-type]
                    ),
                    store.rfqs_by_id.__setitem__(
                        "RFQ-COLLIDE", store.get_live_row("rfqs", "RFQ-COLLIDE")  # type: ignore[arg-type]
                    ),
                    store.po_by_id.__setitem__(
                        "PO-T1-COLLIDE", store.get_live_row("purchase_orders", "PO-T1-COLLIDE")  # type: ignore[arg-type]
                    ),
                    store.po_by_id.__setitem__(
                        "PO-T2-COLLIDE", store.get_live_row("purchase_orders", "PO-T2-COLLIDE")  # type: ignore[arg-type]
                    ),
                )
            ),
        ),
    )

    # 1. Inactive user is rejected with 403 USER_INACTIVE
    inactive_res = client.get(
        "/api/v1/orders",
        headers={"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-INACTIVE", "X-Dev-Role": "Order Manager"},
    )
    assert inactive_res.status_code == 403
    assert inactive_res.json()["error"]["code"] == "USER_INACTIVE"
    assert "details" not in inactive_res.json()["error"]

    # 2. X-Plant-Id P01 + ?plant_id=P02 returns 403 PLANT_SCOPE_MISMATCH
    mismatch_res = client.get(
        "/api/v1/orders?plant_id=P02",
        headers={"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-005", "X-Dev-Role": "Order Manager"},
    )
    assert mismatch_res.status_code == 403
    assert mismatch_res.json()["error"]["code"] == "PLANT_SCOPE_MISMATCH"
    assert "details" not in mismatch_res.json()["error"]

    # 3. Cross-tenant RFQ/PO ID collision cannot expose T002's PO to T001
    rfq_res = client.get(
        "/api/v1/procurement/rfqs?plant_id=P01&limit=20",
        headers={"X-Tenant-Id": "T001", "X-Plant-Id": "P01", "X-Dev-User-Id": "USR-003", "X-Dev-Role": "Buyer / Procurement User"},
    )
    assert rfq_res.status_code == 200
    collided_rfq = next(r for r in rfq_res.json()["data"]["items"] if r["id"] == "RFQ-COLLIDE")
    assert collided_rfq["linkedPoId"] == "PO-T1-COLLIDE"

    # 4. Invalid page and limit return 422 VALIDATION_ERROR with details included
    bad_page = client.get("/api/v1/orders?page=abc", headers={"X-Plant-Id": "P01", "X-Dev-Role": "Order Manager"})
    assert bad_page.status_code == 422
    assert bad_page.json()["ok"] is False
    assert bad_page.json()["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(bad_page.json()["error"]["details"], list)

    bad_limit = client.get("/api/v1/orders?limit=xyz", headers={"X-Plant-Id": "P01", "X-Dev-Role": "Order Manager"})
    assert bad_limit.status_code == 422
    assert bad_limit.json()["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(bad_limit.json()["error"]["details"], list)

    # 5. Production mode: ignores dev headers & returns 401 UNAUTHENTICATED without verified identity
    monkeypatch.setenv("NODE_ENV", "production")
    unauth_res = client.get(
        "/api/v1/orders",
        headers={"X-Plant-Id": "P01", "X-Dev-User-Id": "USR-001", "X-Dev-Role": "Platform Administrator"},
    )
    assert unauth_res.status_code == 401
    assert unauth_res.json()["ok"] is False
    assert unauth_res.json()["error"]["code"] == "UNAUTHENTICATED"
    assert "details" not in unauth_res.json()["error"]

    # Public health remains available in production
    assert client.get("/api/v1/health").status_code == 200

    # 6. Production mode with plugged-in provider-neutral verifier:
    #    - rejects missing/invalid token (401)
    #    - accepts verified identity while ignoring dev headers & enforcing plant/RBAC authz
    def _mock_verifier(req) -> VerifiedIdentity | None:
        if req.headers.get("authorization") == "Bearer valid-usr-001":
            return VerifiedIdentity(user_id="USR-001")
        return None

    prod_app = create_app(store, identity_verifier=_mock_verifier)
    with TestClient(prod_app) as prod_client:
        assert (
            prod_client.get(
                "/api/v1/orders",
                headers={"X-Dev-User-Id": "USR-005", "X-Dev-Role": "Platform Administrator"},
            ).status_code
            == 401
        )
        # USR-001 (plant_head -> Supply Chain Manager) succeeds on P01 even if attacker sends Platform Administrator dev header
        ok_prod = prod_client.get(
            "/api/v1/orders?plant_id=P01",
            headers={
                "Authorization": "Bearer valid-usr-001",
                "X-Plant-Id": "P01",
                "X-Dev-User-Id": "USR-005",
                "X-Dev-Role": "Platform Administrator",
            },
        )
        assert ok_prod.status_code == 200
        # Dev Role header was ignored, so USR-001 lacks Platform Administrator system.all and cannot access /admin/overview or P02
        assert (
            prod_client.get(
                "/api/v1/admin/overview",
                headers={
                    "Authorization": "Bearer valid-usr-001",
                    "X-Dev-Role": "Platform Administrator",
                },
            ).status_code
            == 403
        )
        assert (
            prod_client.get(
                "/api/v1/orders?plant_id=P02",
                headers={"Authorization": "Bearer valid-usr-001", "X-Plant-Id": "P02"},
            ).status_code
            == 403
        )

