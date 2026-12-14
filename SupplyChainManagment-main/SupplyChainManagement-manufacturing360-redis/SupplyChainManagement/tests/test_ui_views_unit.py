"""UI screen endpoints: pure rules and the HTTP contract, with the database stubbed (offline)."""

from __future__ import annotations

import pytest

from src.platform.auth import Principal, Role
from src.services import ui_views


def _who(*roles: Role) -> Principal:
    return Principal(subject="u1", name="User", roles=frozenset(roles))


# --------------------------------------------------------------------------- credit and GSTIN checks


@pytest.mark.parametrize("controls,value,expected", [
    (None, 1000, "not_set"),
    ({"credit_limit": 5000, "credit_hold": False, "blocked": False}, 1000, "ok"),
    ({"credit_limit": 500, "credit_hold": False, "blocked": False}, 1000, "over_limit"),
    ({"credit_limit": 5000, "credit_hold": True, "blocked": False}, 1000, "on_hold"),
    ({"credit_limit": 5000, "credit_hold": True, "blocked": True}, 1000, "blocked"),
    ({"credit_limit": None, "credit_hold": False, "blocked": False}, 1000, "ok"),
])
def test_credit_status(controls, value, expected):
    checks = ui_views.build_order_checks({"order_id": "SO-1", "total_amount": value}, controls, None)
    assert checks["credit"]["status"] == expected
    assert checks["credit"]["overdue_invoices"] is None  # no receivables data yet: never claim "pass"


def test_gstin_check_is_structural_only():
    ok = ui_views.build_order_checks({"order_id": "SO-1"}, None, "33TPBWZ0678Z1ZA")["gstin"]
    assert ok == {"value": "33TPBWZ0678Z1ZA", "format_valid": True, "state_code": "33", "verified_with_gst_portal": False}
    bad = ui_views.build_order_checks({"order_id": "SO-1"}, None, "33TPB")["gstin"]
    assert bad["format_valid"] is False and bad["state_code"] is None
    assert ui_views.build_order_checks({"order_id": "SO-1"}, None, None)["gstin"]["format_valid"] is None


# --------------------------------------------------------------------------- approvals by role


@pytest.fixture
def documents_table(monkeypatch):
    monkeypatch.setattr(ui_views, "_table_exists", lambda name: True)


def _types(principal, **kw):
    return {s.item_type for s in ui_views.approval_sources_for(principal, **kw)}


def test_each_role_sees_the_decisions_it_may_take(documents_table):
    assert _types(_who(Role.BUYER)) == {"supplier_update", "document"}
    assert _types(_who(Role.SALES)) == {"draft", "document"}
    assert _types(_who(Role.PLANNER)) == set(ui_views.APPROVAL_TYPES)
    assert _types(_who(Role.ADMIN)) == set(ui_views.APPROVAL_TYPES)
    assert _types(_who(Role.VIEWER)) == set()
    assert _types(_who(Role.VIEWER), scope="all") == set(ui_views.APPROVAL_TYPES)
    assert _types(_who(Role.PLANNER), item_type="draft") == {"draft"}


def test_documents_are_skipped_until_migration_052(monkeypatch):
    monkeypatch.setattr(ui_views, "_table_exists", lambda name: False)
    assert "document" not in _types(_who(Role.ADMIN))


def test_list_approvals_marks_what_the_caller_can_decide(monkeypatch, documents_table):
    captured = {}

    def fake_paginate(sql, params, page):
        captured["sql"] = sql
        return [{"item_type": "draft", "item_id": "DR-1"}, {"item_type": "supplier_update", "item_id": "SU-1"}], {}

    monkeypatch.setattr(ui_views, "paginate", fake_paginate)
    rows, _ = ui_views.list_approvals(_who(Role.SALES), page=ui_views.Page(limit=10, offset=0), scope="all")
    assert [r["can_decide"] for r in rows] == [True, False]
    assert "UNION ALL" in captured["sql"]


def test_viewer_inbox_is_empty_without_touching_the_database(monkeypatch):
    monkeypatch.setattr(ui_views, "paginate", lambda *a, **k: pytest.fail("no query expected"))
    rows, _ = ui_views.list_approvals(_who(Role.VIEWER), page=ui_views.Page(limit=10, offset=0))
    assert rows == []


def test_stage_catalogue_matches_the_six_screens():
    assert [ui_views.stage_name(i) for i in range(1, 7)] == [
        "Order Intake", "Stock Check", "Sourcing & PO", "Inward Goods", "Production & Dispatch", "Settlement"]
    assert ui_views.stage_name(None) is None


# --------------------------------------------------------------------------- HTTP contract

SECRET = "k" * 40


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from src.platform import idempotency

    monkeypatch.setenv("AUTH_MODE", "hs256")
    monkeypatch.setenv("AUTH_JWT_SECRET", SECRET)
    monkeypatch.setenv("AUTH_AUDIENCE", "scm-agent-api")
    idempotency.set_store(idempotency.InMemoryIdempotencyStore())
    from src.api import app

    yield TestClient(app, raise_server_exceptions=False)
    idempotency.set_store(None)


def _auth(roles):
    from src.platform.auth import issue_hs256_token

    return {"Authorization": f"Bearer {issue_hs256_token('user-1', roles, name='Test User')}"}


SCREEN_PATHS = (
    "/api/v1/dashboard/summary", "/api/v1/approvals", "/api/v1/orders/{order_id}/stock-check",
    "/api/v1/orders/{order_id}/fulfilment", "/api/v1/purchase-orders", "/api/v1/purchase-orders/{po_id}",
    "/api/v1/rfqs", "/api/v1/rfqs/{rfq_id}", "/api/v1/asns", "/api/v1/goods-receipts", "/api/v1/goods-receipts/{grn_id}",
)


def test_openapi_lists_screen_paths_and_order_stage_filter(client):
    spec = client.get("/openapi.json").json()
    for p in SCREEN_PATHS:
        assert p in spec["paths"], p
    params = {p["name"] for p in spec["paths"]["/api/v1/orders"]["get"]["parameters"]}
    assert {"stage", "open_only"} <= params


def test_screen_endpoints_require_a_token(client):
    assert client.get("/api/v1/dashboard/summary").status_code == 401
    assert client.get("/api/v1/approvals").status_code == 401


def test_dashboard_and_screen_endpoints_return_the_envelope(client, monkeypatch):
    monkeypatch.setattr(ui_views, "dashboard_summary", lambda p: {"open_orders": 3, "awaiting_my_approval": 1})
    monkeypatch.setattr(ui_views, "stock_check", lambda oid: {"order_id": oid, "bom_explosion": []})
    monkeypatch.setattr(ui_views, "list_asns", lambda **kw: ([{"asn_id": "ASN-1", "status": kw["status"]}], {"page": {}}))
    h = _auth(["viewer"])
    assert client.get("/api/v1/dashboard/summary", headers=h).json()["data"]["open_orders"] == 3
    assert client.get("/api/v1/orders/SO-9/stock-check", headers=h).json()["data"]["order_id"] == "SO-9"
    r = client.get("/api/v1/asns?status=overdue", headers=h)
    assert r.status_code == 200 and r.json()["data"][0]["status"] == "overdue"
    assert client.get("/api/v1/asns?status=lost", headers=h).status_code == 422
    assert client.get("/api/v1/orders?stage=7", headers=h).status_code == 422
