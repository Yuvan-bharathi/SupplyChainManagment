from __future__ import annotations

from typing import Any, Dict, List

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import plant_head_routes, sales_routes


def _make_fake_redis_client(monkeypatch):
    tables: Dict[str, List[Dict[str, Any]]] = {
        "customers": [
            {"customer_id": "CUST-1001", "tenant_id": "T001", "name": "Apex Precision Motors Ltd"},
        ],
        "customer_orders": [
            {
                "order_id": "REQ-FLOW1",
                "tenant_id": "T001",
                "plant_id": "P01",
                "customer_id": "CUST-1001",
                "customerName": "Apex Precision Motors Ltd",
                "poNumber": "PO-FLOW1-100",
                "material": "Backplate Assembly",
                "totalQty": 150,
                "uom": "PCS",
                "requestedDate": "2026-12-25",
                "shipTo": "Chennai Plant Dock 2",
                "status": "FEASIBILITY_PENDING",
            },
            {
                "order_id": "REQ-FLOW2",
                "tenant_id": "T001",
                "plant_id": "P01",
                "customer_id": "CUST-1001",
                "customerName": "Apex Precision Motors Ltd",
                "poNumber": "PO-FLOW2-600",
                "material": "Hydraulic Manifold",
                "totalQty": 600,
                "uom": "PCS",
                "requestedDate": "2026-12-25",
                "shipTo": "Pune Assembly Plant",
                "status": "FEASIBILITY_PENDING",
            },
        ],
        "customer_order_items": [],
        "feasibility_plans": [],
        "department_alerts": [],
        "approval_requests": [],
        "sales_po_inbox": [],
    }

    def fake_read(name: str) -> List[Dict[str, Any]]:
        return list(tables.setdefault(name, []))

    def fake_upsert(name: str, pk_field: str, row: Dict[str, Any]) -> Dict[str, Any]:
        rows = tables.setdefault(name, [])
        pk_val = row.get(pk_field)
        idx = next((i for i, item in enumerate(rows) if item.get(pk_field) == pk_val), None)
        if idx is not None:
            rows[idx] = {**rows[idx], **row}
            return rows[idx]
        rows.append(row)
        return row

    def fake_delete(name: str, predicate) -> int:
        rows = tables.setdefault(name, [])
        kept = [r for r in rows if not predicate(r)]
        removed = len(rows) - len(kept)
        tables[name] = kept
        return removed

    for mod in (sales_routes, plant_head_routes):
        monkeypatch.setattr(mod, "read_redis_table", fake_read, raising=False)
        monkeypatch.setattr(mod, "upsert_redis_row", fake_upsert, raising=False)
    monkeypatch.setattr(sales_routes, "delete_redis_rows", fake_delete, raising=False)
    monkeypatch.setattr(sales_routes, "_query_pg_inventory_snapshot", lambda: {"connected": False, "materials": []})
    monkeypatch.setattr(plant_head_routes, "_try_pg_update_order_and_approval", lambda **kwargs: False)

    app = FastAPI()
    app.include_router(sales_routes.router)
    app.include_router(plant_head_routes.router)
    return TestClient(app)


def test_feasibility_flow_1_fg_available_direct_to_transportation(monkeypatch):
    client = _make_fake_redis_client(monkeypatch)

    # 1. Run feasibility for REQ-FLOW1 (qty 150 <= 300 -> FG available)
    res = client.post("/api/v1/sales/orders/REQ-FLOW1/feasibility")
    assert res.status_code == 200, res.text
    body = res.json()
    plan = body["plan"]
    assert plan["flowType"] == "FG_DIRECT"
    assert [a["name"] for a in plan["agents"]] == ["Inventory Agent", "Transportation Agent"]

    # 2. Only Inventory & Logistics alerts created
    alerts = body["departmentAlerts"]
    assert [a["department"] for a in alerts] == ["Inventory & Warehouse", "Logistics"]

    # 3. Approve Inventory and Logistics alerts -> forwards to Plant Head
    r1 = client.post(
        f"/api/v1/sales/department-alerts/{alerts[0]['alertId']}/decision",
        json={"decision": "approved", "decidedBy": "Inventory Manager"},
    )
    assert r1.status_code == 200
    assert r1.json()["forwardedToPlantHead"] is False

    r2 = client.post(
        f"/api/v1/sales/department-alerts/{alerts[1]['alertId']}/decision",
        json={"decision": "approved", "decidedBy": "Logistics Manager"},
    )
    assert r2.status_code == 200
    assert r2.json()["allDepartmentsApproved"] is True
    assert r2.json()["forwardedToPlantHead"] is True

    # 4. Plant Head approves -> Salesperson notified for PO number
    ph = client.post(
        "/api/v1/plant-head/approvals/APR-REQ-FLOW1/decision",
        json={"decision": "approved", "comments": "Approved for direct FG dispatch"},
    )
    assert ph.status_code == 200, ph.text
    assert ph.json()["orderStatus"] == "PLANT_HEAD_APPROVED"

    sales_notifs = client.get("/api/v1/sales/department-alerts?userId=USR-02&role=Order%20Manager")
    assert sales_notifs.status_code == 200
    notif_items = sales_notifs.json()["items"]
    assert any(n.get("poNumber") == "PO-FLOW1-100" and n.get("notificationType") == "PLANT_HEAD_APPROVED" for n in notif_items)

    # 5. Customer / Sales creates Sales Order
    so = client.post("/api/v1/sales/orders/REQ-FLOW1/generate-sales-order")
    assert so.status_code == 200, so.text
    assert so.json()["salesOrderNumber"].startswith("SO-")


def test_feasibility_flow_2_fg_shortfall_creates_plan_and_routes_departments(monkeypatch):
    client = _make_fake_redis_client(monkeypatch)

    # 1. Run feasibility for REQ-FLOW2 (qty 600 > 300 -> FG shortfall)
    res = client.post("/api/v1/sales/orders/REQ-FLOW2/feasibility")
    assert res.status_code == 200, res.text
    body = res.json()
    plan = body["plan"]
    assert plan["flowType"] == "REPLENISHMENT_PLAN"
    assert len(plan["agents"]) == 6

    # 2. All 4 appropriate department alerts created
    alerts = body["departmentAlerts"]
    assert [a["department"] for a in alerts] == [
        "Inventory & Warehouse",
        "Procurement",
        "Production",
        "Logistics",
    ]

    # 3. Approve all 4 departments -> forwards to Plant Head on the 4th
    for idx, alert in enumerate(alerts):
        dec = client.post(
            f"/api/v1/sales/department-alerts/{alert['alertId']}/decision",
            json={"decision": "approved", "decidedBy": alert["department"]},
        )
        assert dec.status_code == 200
        assert dec.json()["forwardedToPlantHead"] is (idx == len(alerts) - 1)

    # 4. Plant Head approves -> Sales notified -> Generate SO
    ph = client.post(
        "/api/v1/plant-head/approvals/APR-REQ-FLOW2/decision",
        json={"decision": "approved", "comments": "Plan approved"},
    )
    assert ph.status_code == 200, ph.text

    so = client.post("/api/v1/sales/orders/REQ-FLOW2/generate-sales-order")
    assert so.status_code == 200, so.text
    assert so.json()["salesOrderNumber"].startswith("SO-")
