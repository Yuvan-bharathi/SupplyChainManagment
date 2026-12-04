from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app

ADMIN = {"X-Dev-User-Id": "USR-001", "X-Dev-Role": "Platform Administrator", "X-Tenant-Id": "T001"}
API = "/api/v1"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    patch = pytest.MonkeyPatch()
    patch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path_factory.mktemp("records") / "records.sqlite")
    store.load_all()
    with TestClient(create_app(store=store)) as client:
        yield client, store
    patch.undo()


def _first(store, table, column):
    return store.get_table(table)[0][column]


@pytest.mark.parametrize(
    "path,table,column",
    [
        ("inventory/transfers/{}", "transfer_proposals", "transfer_id"),
        ("suppliers/{}", "suppliers", "supplier_id"),
        ("suppliers/{}/performance", "suppliers", "supplier_id"),
        ("inbound/asns/{}", "asns", "asn_id"),
        ("inbound/receipts/{}", "goods_receipt_notes", "grn_id"),
        ("agent-operations/tasks/{}", "workflow_tasks", "task_id"),
        ("audit/events/{}", "llm_calls", "call_id"),
        ("audit/events/{}", "workflow_events", "event_id"),
        ("audit/workflows/{}", "workflows", "workflow_id"),
    ],
)
def test_detail_record_is_built_from_the_row(env, path, table, column):
    client, store = env
    record_id = _first(store, table, column)
    res = client.get(f"{API}/{path.format(record_id)}", headers=ADMIN)
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["id"] == record_id
    assert data["fields"]
    for part in data["sections"]:
        assert all(len(row) == len(part["columns"]) for row in part["rows"]), part["title"]


@pytest.mark.parametrize(
    "path",
    [
        "inventory/transfers/NOPE",
        "suppliers/NOPE",
        "inbound/asns/NOPE",
        "inbound/receipts/NOPE",
        "agent-operations/tasks/NOPE",
        "audit/events/NOPE",
        "audit/events/ACT-999999",
        "audit/workflows/NOPE",
    ],
)
def test_unknown_record_is_404(env, path):
    client, _ = env
    assert client.get(f"{API}/{path}", headers=ADMIN).status_code == 404


def test_detail_routes_check_permissions(env):
    client, store = env
    headers = {"X-Dev-User-Id": "USR-017", "X-Dev-Role": "Logistics Lead", "X-Tenant-Id": "T001"}
    workflow_id = _first(store, "workflows", "workflow_id")
    assert client.get(f"{API}/audit/workflows/{workflow_id}", headers=headers).status_code == 403
    assert client.get(f"{API}/audit/actions", headers=headers).status_code == 403


def test_recorded_actions_are_listed_and_openable(env):
    client, store = env
    task = store.get_table("workflow_tasks")[0]
    retry = client.post(f"{API}/agent-operations/runs/{task['task_id']}/retry", headers=ADMIN)
    assert retry.status_code == 200, retry.text
    assert retry.json()["data"]["status"] == "retry_requested"
    assert retry.json()["data"]["taskStatus"] == task["status"]

    items = client.get(f"{API}/audit/actions", headers=ADMIN).json()["data"]["items"]
    assert items and items[0]["action"] == "RETRY_AGENT_TASK"
    detail = client.get(f"{API}/audit/events/{items[0]['id']}", headers=ADMIN)
    assert detail.status_code == 200


def test_on_time_delivery_uses_proof_of_delivery(env):
    client, store = env
    delivered = {}
    shipments = {s["shipment_id"]: s["order_id"] for s in store.get_table("shipments")}
    for pod in store.get_table("proof_of_delivery"):
        order_id = shipments.get(pod["shipment_id"])
        if order_id:
            delivered[order_id] = max(pod["delivered_at"][:10], delivered.get(order_id, ""))
    measured = [
        o
        for o in store.get_table("customer_orders")
        if o["order_id"] in delivered and o["promised_date"] and o["status"] in ("delivered", "closed")
    ]
    expected = round(100.0 * sum(delivered[o["order_id"]] <= o["promised_date"][:10] for o in measured) / len(measured), 1)
    kpis = client.get(f"{API}/dashboard", headers=ADMIN).json()["data"]["kpis"]
    assert kpis["onTimeDeliveryPct"] == expected


def test_connectors_report_no_invented_health(env):
    client, _ = env
    connectors = client.get(f"{API}/agent-operations/integrations", headers=ADMIN).json()["data"]["connectors"]
    assert all(c["status"] == "NOT_MONITORED" and c["errorRatePct"] is None for c in connectors)
