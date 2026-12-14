"""HTTP-level tests for the /api/v1 contract with the DB/service layer stubbed (offline)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from src.platform import idempotency
from src.platform.auth import issue_hs256_token

SECRET = "k" * 40


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "hs256")
    monkeypatch.setenv("AUTH_JWT_SECRET", SECRET)
    monkeypatch.setenv("AUTH_AUDIENCE", "scm-agent-api")
    monkeypatch.setenv("APPROVAL_LIMIT_PLANNER", "1000")
    idempotency.set_store(idempotency.InMemoryIdempotencyStore())
    from src.api import app

    yield TestClient(app, raise_server_exceptions=False)
    idempotency.set_store(None)


def _auth(roles, sub="user-1", name="Test User"):
    return {"Authorization": f"Bearer {issue_hs256_token(sub, roles, name=name)}"}


def test_v1_requires_auth(client):
    r = client.get("/api/v1/orders")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHENTICATED"
    assert r.headers.get("X-Request-ID")


def test_legacy_routes_require_auth_but_health_is_open(client):
    assert client.get("/health").status_code == 200
    assert client.get("/v1/allocation/proposals").status_code == 401


def test_list_orders_envelope_and_pagination(client, monkeypatch):
    from src.services import read_models

    captured = {}

    def fake_list_orders(**kw):
        captured.update(kw)
        return [{"order_id": "SO-1", "at_risk": False}], {"page": {"limit": kw["page"].limit, "next_cursor": None}}

    monkeypatch.setattr(read_models, "list_orders", fake_list_orders)
    r = client.get("/api/v1/orders?limit=5&at_risk=true&plant_id=p01", headers=_auth(["viewer"]))
    assert r.status_code == 200
    body = r.json()
    assert body["error"] is None and body["data"][0]["order_id"] == "SO-1"
    assert body["meta"]["page"]["limit"] == 5 and body["meta"]["request_id"]
    assert captured["at_risk"] is True and captured["plant_id"] == "p01"


def test_validation_errors_use_envelope(client):
    r = client.get("/api/v1/orders?limit=0", headers=_auth(["viewer"]))
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert r.json()["error"]["details"]["errors"]


def test_viewer_cannot_confirm(client):
    r = client.post("/api/v1/orders/SO-1/date-proposal/confirm", json={"note": ""}, headers=_auth(["viewer"]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"


def test_confirm_enforces_limit_identity_and_idempotency(client, monkeypatch):
    from src.api_v1 import orders as orders_mod
    from src.services import read_models

    calls = []

    def fake_confirm(order_id, decided_by, note):
        calls.append(decided_by)
        return {"proposal_id": "DP-1", "order_id": order_id, "status": "confirmed", "decided_by": decided_by}

    monkeypatch.setattr(orders_mod, "confirm_order_date_proposal", fake_confirm)
    monkeypatch.setattr(orders_mod, "record_feedback", lambda rec, cur=None: 1)
    monkeypatch.setattr(read_models, "order_value", lambda oid: Decimal("5000"))

    # Over the planner limit (1000) -> blocked before any state change.
    r = client.post("/api/v1/orders/SO-1/date-proposal/confirm", json={"note": "ok"}, headers=_auth(["planner"]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "APPROVAL_LIMIT_EXCEEDED"
    assert calls == []

    monkeypatch.setattr(read_models, "order_value", lambda oid: Decimal("500"))
    hdrs = {**_auth(["planner"], sub="p-9", name="Priya"), "Idempotency-Key": "confirm-SO-1-abc"}
    r1 = client.post("/api/v1/orders/SO-1/date-proposal/confirm", json={"note": "ok"}, headers=hdrs)
    r2 = client.post("/api/v1/orders/SO-1/date-proposal/confirm", json={"note": "ok"}, headers=hdrs)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["data"] == r2.json()["data"]
    assert calls == ["Priya <p-9>"], "identity comes from the token and the action ran exactly once"


def test_legacy_value_error_maps_to_stable_code(client, monkeypatch):
    from src.api_v1 import orders as orders_mod
    from src.services import read_models

    def boom(**_kw):
        raise ValueError("No active confirmable date proposal found for order 'SO-404'.")

    monkeypatch.setattr(orders_mod, "confirm_order_date_proposal", boom)
    monkeypatch.setattr(read_models, "order_value", lambda oid: None)
    r = client.post("/api/v1/orders/SO-404/date-proposal/confirm", json={}, headers=_auth(["planner"]))
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_openapi_contract_lists_v1_paths(client):
    spec = client.get("/openapi.json").json()
    for path in ("/api/v1/orders", "/api/v1/events/stream", "/api/v1/allocation-proposals/{proposal_id}/approve"):
        assert path in spec["paths"]
