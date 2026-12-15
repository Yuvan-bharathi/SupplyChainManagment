"""HTTP-level read side on the hybrid backend: orders processed from the Redis queue are visible through /api/v1.
No database, no LLM: reference data is a manufacturing360-shaped snapshot in fakeredis."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from hybrid_world import build_world, item, save_order, tear_down_world

from src.orchestrator import consumer


@pytest.fixture(scope="module")
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module")
def world(mp):
    build_world(mp)
    # processed one after the other (arriving together they would be one allocation conflict, see test_data_allocation)
    ids = {}
    for name, msg, items in (("fg", "<api-fg@x>", [item("SKU-001", 100)]), ("short", "<api-short@x>", [item("SKU-001", 6000)]),
                             ("unmapped", "<api-unk@x>", [item("NOPE-9", 5, "Mystery gadget")])):
        ids[name] = save_order(msg, items, ship_to_address="Mill Road, Chennai") if name == "fg" else save_order(msg, items)
        out = consumer.drain_once(no_llm=True)
        assert all(o["status"] == "done" for o in out), out
    from src.api import app

    yield TestClient(app, raise_server_exceptions=True), ids
    tear_down_world()


def _get(client: TestClient, path: str, **params):
    r = client.get(f"/api/v1{path}", params=params)
    assert r.status_code == 200, (path, r.status_code, r.text[:500])
    return r.json()


def _rows(body):
    return body["data"] if isinstance(body, dict) and "data" in body else body


def test_order_list_shows_every_processed_order(world):
    client, ids = world
    rows = _rows(_get(client, "/orders"))
    assert {str(r["order_id"]) for r in rows} >= set(ids.values())


def test_order_detail_explanation_and_audit(world):
    client, ids = world
    detail = _get(client, f"/orders/{ids['fg']}")
    assert detail
    _get(client, f"/orders/{ids['fg']}/explanation")
    audit = _rows(_get(client, f"/orders/{ids['fg']}/audit"))
    assert audit


def test_unknown_order_is_404(world):
    client, _ = world
    assert client.get("/api/v1/orders/999999").status_code == 404


def test_dashboard_and_approvals(world):
    client, _ = world
    assert _get(client, "/dashboard/summary")
    _get(client, "/approvals")


def test_stock_check_and_fulfilment(world):
    client, ids = world
    assert _get(client, f"/orders/{ids['short']}/stock-check")
    assert _get(client, f"/orders/{ids['fg']}/fulfilment")


def test_procurement_lists(world):
    client, _ = world
    for path in ("/purchase-orders", "/rfqs", "/asns", "/goods-receipts"):
        assert _rows(_get(client, path)), path
    rfqs = _rows(_get(client, "/rfqs"))
    assert _get(client, f"/rfqs/{rfqs[0]['rfq_id']}")
    pos = _rows(_get(client, "/purchase-orders"))
    assert _get(client, f"/purchase-orders/{pos[0]['po_id']}")
    grns = _rows(_get(client, "/goods-receipts"))
    assert _get(client, f"/goods-receipts/{grns[0]['grn_id']}")


def test_intake_views(world):
    client, _ = world
    emails = _rows(_get(client, "/intake/emails"))
    assert len(emails) >= 3
    _get(client, "/enquiries")
    unmapped = _rows(_get(client, "/intake/unmapped-products"))
    assert any(u.get("sku") == "NOPE-9" or u.get("raw_sku") == "NOPE-9" for u in unmapped), unmapped
    _get(client, "/review-queue")
    _get(client, "/documents")
