"""Agent-live proxy: auth to the agent, role mapping, guarded planner actions, error mapping, SSE relay.

The router is mounted on a minimal app with a fixed request context and an httpx MockTransport standing in
for the agent API, so no dataset, database or network is involved.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import httpx
import jwt
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.middleware.context import ROLE_PERMISSION_MAP, HttpError, RequestContext
from app.routers import agent_live_routes
from app.services.agent_client import agent_roles_for, can_decide, load_agent_config, mint_agent_token

SECRET = "x" * 40


def _ctx(role: str, user: str = "USR-005") -> RequestContext:
    return RequestContext(
        tenant_id="T001",
        allowed_tenants=["T001"],
        plant_id="P01",
        user_id=user,
        role=role,
        permissions=list(ROLE_PERMISSION_MAP.get(role, [])),
        allowed_plants=["P01"],
    )


class FakeAgent:
    """Records requests and answers like the agent's v1 envelope."""

    def __init__(self) -> None:
        self.requests: List[httpx.Request] = []
        self.fail_with: Dict[str, Any] | None = None
        self.down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        if self.fail_with is not None:
            return httpx.Response(self.fail_with["status"], json={"data": None, "error": self.fail_with["error"], "meta": {"request_id": "rq-1"}})
        path = request.url.path
        if path == "/healthz":
            return httpx.Response(200, json={"status": "ok", "dispatcher_heartbeat_age_s": 3.2, "pending_events_count": 0})
        if path == "/api/v1/events/stream":
            async def body():
                yield b'id: 41\nevent: order.received\n'
                yield b'data: {"order_id":"SO-E00041"}\n\n'

            return httpx.Response(200, content=body(), headers={"content-type": "text/event-stream"})
        if path.endswith("/explanation"):
            return httpx.Response(404, json={"data": None, "error": {"code": "NOT_FOUND", "message": "No proposal"}, "meta": {}})
        return httpx.Response(200, json={"data": {"path": path, "method": request.method}, "error": None, "meta": {"request_id": "rq-1"}})


@pytest.fixture()
def setup(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENT_API_BASE_URL", "http://agent.test")
    monkeypatch.setenv("AGENT_API_JWT_SECRET", SECRET)
    agent = FakeAgent()
    state = {"ctx": _ctx("Supply Chain Manager")}
    monkeypatch.setattr(agent_live_routes, "resolve_request_context", lambda request, store: state["ctx"])

    app = FastAPI()
    app.state.store = object()
    app.state.agent_transport = httpx.MockTransport(agent.handler)

    @app.exception_handler(HttpError)
    async def _err(_r: Request, exc: HttpError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"ok": False, "error": {"code": exc.code, "message": exc.message, "details": exc.details}})

    app.include_router(agent_live_routes.router)
    return TestClient(app), agent, state


def _claims(req: httpx.Request) -> Dict[str, Any]:
    token = req.headers["authorization"].split(" ", 1)[1]
    return jwt.decode(token, SECRET, algorithms=["HS256"], audience="scm-agent-api")


# ---------------------------------------------------------------------------
# Token and role mapping
# ---------------------------------------------------------------------------


def test_token_carries_user_role_audience_and_short_expiry(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENT_API_BASE_URL", "http://agent.test")
    monkeypatch.setenv("AGENT_API_JWT_SECRET", SECRET)
    cfg = load_agent_config()
    assert cfg is not None
    claims = jwt.decode(mint_agent_token(cfg, _ctx("Supply Chain Manager"), now=1_000), SECRET, algorithms=["HS256"], audience="scm-agent-api", options={"verify_exp": False})
    assert claims["sub"] == "USR-005"
    assert claims["roles"] == ["planner"]
    assert claims["tenant_id"] == "T001"
    assert claims["exp"] - claims["iat"] == 300


def test_platform_admin_and_unknown_roles_are_viewers_only():
    assert agent_roles_for(_ctx("Platform Administrator")) == ["viewer"]
    assert not can_decide(_ctx("Platform Administrator"))
    assert agent_roles_for(_ctx("Auditor")) == ["viewer"]
    assert agent_roles_for(_ctx("Buyer / Procurement User")) == ["buyer"]
    assert not can_decide(_ctx("Buyer / Procurement User"))
    assert can_decide(_ctx("Order Commitment Approver"))


def test_short_secret_is_rejected(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENT_API_BASE_URL", "http://agent.test")
    monkeypatch.setenv("AGENT_API_JWT_SECRET", "short")
    with pytest.raises(HttpError) as exc:
        load_agent_config()
    assert exc.value.code == "AGENT_MISCONFIGURED"


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def test_orders_list_proxies_with_signed_token_and_intake_filter(setup):
    client, agent, _ = setup
    res = client.get("/api/v1/agent-live/orders?limit=5")
    assert res.status_code == 200
    assert res.json()["data"]["path"] == "/api/v1/orders"
    sent = agent.requests[-1]
    assert sent.url.params["source"] == "intake"
    assert sent.url.params["limit"] == "5"
    assert _claims(sent)["roles"] == ["planner"]


def test_status_reports_reachability_and_capabilities(setup):
    client, agent, _ = setup
    body = client.get("/api/v1/agent-live/status").json()["data"]
    assert body["configured"] and body["reachable"]
    assert body["health"]["dispatcher_heartbeat_age_s"] == 3.2
    assert body["capabilities"]["canDecide"] is True

    agent.down = True
    body = client.get("/api/v1/agent-live/status").json()["data"]
    assert body["reachable"] is False
    assert body["error"]["code"] == "AGENT_UNAVAILABLE"


def test_not_configured_is_a_clear_503(setup, monkeypatch: pytest.MonkeyPatch):
    client, _, _ = setup
    monkeypatch.delenv("AGENT_API_BASE_URL")
    assert client.get("/api/v1/agent-live/status").json()["data"]["configured"] is False
    res = client.get("/api/v1/agent-live/orders")
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "AGENT_NOT_CONFIGURED"


def test_agent_down_maps_to_agent_unavailable(setup):
    client, agent, _ = setup
    agent.down = True
    res = client.get("/api/v1/agent-live/orders/SO-E00041")
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "AGENT_UNAVAILABLE"


def test_agent_error_code_and_request_id_are_preserved(setup):
    client, agent, _ = setup
    agent.fail_with = {"status": 409, "error": {"code": "PROPOSAL_STALE", "message": "Stock changed"}}
    res = client.get("/api/v1/agent-live/proposals/AP-1")
    assert res.status_code == 409
    err = res.json()["error"]
    assert err["code"] == "PROPOSAL_STALE"
    assert err["details"]["agentRequestId"] == "rq-1"


def test_agent_refusing_our_token_is_reported_as_integration_fault(setup):
    client, agent, _ = setup
    agent.fail_with = {"status": 401, "error": {"code": "UNAUTHENTICATED", "message": "bad token"}}
    res = client.get("/api/v1/agent-live/orders")
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "AGENT_AUTH_REJECTED"


def test_missing_explanation_returns_null_not_error(setup):
    client, _, _ = setup
    res = client.get("/api/v1/agent-live/orders/SO-E00041/explanation")
    assert res.status_code == 200
    assert res.json()["data"] is None


def test_path_ids_are_validated_before_reaching_the_agent(setup):
    client, agent, _ = setup
    res = client.get("/api/v1/agent-live/orders/..%2F..%2Fops%2Fdead-letter")
    assert res.status_code in (400, 404)
    assert all("dead-letter" not in r.url.path for r in agent.requests)


def test_reads_require_dashboard_permission(setup):
    client, agent, state = setup
    state["ctx"] = RequestContext("T001", ["T001"], "P01", "USR-X", "Nobody", [], ["P01"])
    res = client.get("/api/v1/agent-live/orders")
    assert res.status_code == 403
    assert agent.requests == []


def test_event_stream_is_relayed_unchanged(setup):
    client, agent, _ = setup
    with client.stream("GET", "/api/v1/agent-live/events/stream?types=order.*", headers={"Last-Event-ID": "40"}) as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        body = b"".join(res.iter_raw())
    assert b"id: 41" in body and b"event: order.received" in body
    sent = agent.requests[-1]
    assert sent.headers["last-event-id"] == "40"
    assert sent.url.params["types"] == "order.*"


# ---------------------------------------------------------------------------
# Planner decisions
# ---------------------------------------------------------------------------


def test_confirm_date_forwards_note_and_idempotency_key(setup):
    client, agent, _ = setup
    res = client.post(
        "/api/v1/agent-live/orders/SO-E00041/date-proposal/confirm",
        json={"note": "Looks right"},
        headers={"Idempotency-Key": "click-0001-abcd"},
    )
    assert res.status_code == 200
    sent = agent.requests[-1]
    assert sent.url.path == "/api/v1/orders/SO-E00041/date-proposal/confirm"
    assert sent.headers["idempotency-key"] == "click-0001-abcd"
    assert json.loads(sent.content) == {"note": "Looks right"}


def test_intake_approve_releases_order_into_pipeline(setup):
    client, agent, _ = setup
    res = client.post(
        "/api/v1/agent-live/orders/SO-E02333/intake-approve",
        json={"note": "Checked against the PDF"},
        headers={"Idempotency-Key": "click-0004-abcd"},
    )
    assert res.status_code == 200
    sent = agent.requests[-1]
    assert sent.url.path == "/api/v1/intake/orders/SO-E02333/approve"
    assert json.loads(sent.content) == {"note": "Checked against the PDF"}


def test_decisions_need_an_idempotency_key(setup):
    client, agent, _ = setup
    res = client.post("/api/v1/agent-live/orders/SO-E00041/date-proposal/confirm", json={})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert agent.requests == []


def test_viewer_roles_cannot_decide_even_with_system_all(setup):
    client, agent, state = setup
    state["ctx"] = _ctx("Platform Administrator", user="USR-ADMIN-01")
    res = client.post(
        "/api/v1/agent-live/proposals/AP-1/approve",
        json={"optionId": "opt-1"},
        headers={"Idempotency-Key": "click-0002-abcd"},
    )
    assert res.status_code == 403
    assert agent.requests == []


def test_reject_needs_a_note_and_approve_needs_an_option(setup):
    client, agent, _ = setup
    hdr = {"Idempotency-Key": "click-0003-abcd"}
    assert client.post("/api/v1/agent-live/orders/SO-1/date-proposal/reject", json={"note": "no"}, headers=hdr).status_code == 422
    assert client.post("/api/v1/agent-live/proposals/AP-1/approve", json={}, headers=hdr).status_code == 422
    assert client.post("/api/v1/agent-live/proposals/AP-1/delete", json={}, headers=hdr).status_code == 404
    assert agent.requests == []

    res = client.post("/api/v1/agent-live/proposals/AP-1/approve", json={"optionId": "opt-2", "note": "ok"}, headers=hdr)
    assert res.status_code == 200
    assert json.loads(agent.requests[-1].content) == {"option_id": "opt-2", "note": "ok"}


def test_specialist_agent_triggers_rbac_and_paths(setup):
    client, agent, state = setup
    hdr = {"Idempotency-Key": "spec-0001-abcd"}

    # Inventory check proxies to /v1/inventory/check
    r_inv = client.post("/api/v1/agent-live/inventory/check", json={"orderId": "SO-1001"}, headers=hdr)
    assert r_inv.status_code == 200
    assert agent.requests[-1].url.path == "/v1/inventory/check"

    # Allocation scan proxies to /v1/allocation/scan
    r_alloc = client.post("/api/v1/agent-live/allocation/scan", json={"plant_id": "P01"}, headers=hdr)
    assert r_alloc.status_code == 200
    assert agent.requests[-1].url.path == "/v1/allocation/scan"

    # Risk scan & Copilot ask
    r_risk = client.post("/api/v1/agent-live/risk/scan", json={}, headers=hdr)
    assert r_risk.status_code == 200
    assert agent.requests[-1].url.path == "/api/v1/risk/scan"

    r_cop = client.post("/api/v1/agent-live/copilot/ask", json={"question": "Which orders are delayed?"})
    assert r_cop.status_code == 200
    assert agent.requests[-1].url.path == "/api/v1/copilot/ask"
    assert client.post("/api/v1/agent-live/copilot/ask", json={"question": "hi"}).status_code == 422

    # Buyer can trigger RFQ recommend, Auditor cannot
    state["ctx"] = _ctx("Buyer / Procurement User", user="USR-BUYER")
    r_rfq = client.post("/api/v1/agent-live/rfq/recommend", json={"plant_id": "P01"}, headers=hdr)
    assert r_rfq.status_code == 200
    assert agent.requests[-1].url.path == "/v1/rfq/recommend"

    state["ctx"] = _ctx("Auditor", user="USR-AUD")
    assert client.post("/api/v1/agent-live/rfq/recommend", json={"plant_id": "P01"}, headers=hdr).status_code == 403
    assert client.post("/api/v1/agent-live/inventory/check", json={"orderId": "SO-1001"}, headers=hdr).status_code == 403


def test_agent_proxy_blocks_tenant_override_and_cross_tenant_orders(setup):
    client, agent, state = setup
    hdr = {"Idempotency-Key": "tenant-sec-0001"}

    # 1. Query param tenant_id override is rejected before touching agent
    r_q = client.get("/api/v1/agent-live/orders?tenant_id=T002")
    assert r_q.status_code == 403
    assert r_q.json()["error"]["code"] == "TENANT_OVERRIDE_FORBIDDEN"

    # 2. Body tenant_id / nested tenantId override is rejected before touching agent
    r_b1 = client.post("/api/v1/agent-live/allocation/scan", json={"tenant_id": "T002"}, headers=hdr)
    assert r_b1.status_code == 403
    assert r_b1.json()["error"]["code"] == "TENANT_OVERRIDE_FORBIDDEN"

    r_b2 = client.post("/api/v1/agent-live/simulations", json={"nested": {"tenantId": "T002"}})
    assert r_b2.status_code == 403
    assert r_b2.json()["error"]["code"] == "TENANT_OVERRIDE_FORBIDDEN"
    assert agent.requests == []

    # 3. Cross-tenant order lookup/mutation returns 403 TENANT_ACCESS_DENIED before forwarding
    prev_store = getattr(client.app.state, "store", None)
    client.app.state.store = type(
        "FakeStore",
        (),
        {"exists_for_other_tenant": lambda self, table, eid, tid: table == "customer_orders" and eid == "SO-T002-01" and tid != "T002"},
    )()
    try:
        r_ord = client.get("/api/v1/agent-live/orders/SO-T002-01")
        assert r_ord.status_code == 403
        assert r_ord.json()["error"]["code"] == "TENANT_ACCESS_DENIED"

        r_rep = client.post("/api/v1/agent-live/orders/SO-T002-01/reprocess", headers=hdr)
        assert r_rep.status_code == 403
        assert r_rep.json()["error"]["code"] == "TENANT_ACCESS_DENIED"

        r_chk = client.post("/api/v1/agent-live/inventory/check", json={"orderId": "SO-T002-01"}, headers=hdr)
        assert r_chk.status_code == 403
        assert r_chk.json()["error"]["code"] == "TENANT_ACCESS_DENIED"
        assert agent.requests == []
    finally:
        client.app.state.store = prev_store

    # 4. Outbound request carries verified JWT tenant_id and X-Tenant-Id header
    state["ctx"] = _ctx("Supply Chain Manager", user="USR-SCM-1")
    r_ok = client.get("/api/v1/agent-live/orders/SO-T001-01")
    assert r_ok.status_code == 200
    assert agent.requests[-1].headers["x-tenant-id"] == "T001"


def test_agent_proxy_restricts_non_allowlisted_tenants(setup):
    client, agent, state = setup
    hdr = {"Idempotency-Key": "tenant-allow-0001"}
    state["ctx"] = RequestContext(
        user_id="USR-T002-1",
        role="Supply Chain Manager",
        tenant_id="T002",
        plant_id="P03",
        allowed_tenants=("T002",),
        allowed_plants=("P03",),
        permissions=frozenset({"platform.dashboard.view", "order.view", "shipment.view"}),
    )

    for method, path, body in (
        ("GET", "/api/v1/agent-live/orders", None),
        ("GET", "/api/v1/agent-live/allocation-proposals", None),
        ("GET", "/api/v1/agent-live/events", None),
        ("GET", "/api/v1/agent-live/risk/briefing", None),
        ("POST", "/api/v1/agent-live/allocation/scan", {}),
        ("POST", "/api/v1/agent-live/copilot/ask", {"question": "What is delayed?"}),
        ("POST", "/api/v1/agent-live/simulations", {}),
        ("POST", "/api/v1/agent-live/risk/scan", {}),
    ):
        res = client.request(method, path, json=body, headers=hdr)
        assert res.status_code == 403, f"Expected 403 for {method} {path}, got {res.status_code}"
        assert res.json()["error"]["code"] == "AGENT_TENANT_RESTRICTED"
    assert agent.requests == []


def test_intake_hitl_proxy_routes_and_rfq_request_contract(setup):
    client, agent, state = setup
    state["ctx"] = _ctx("Supply Chain Manager", user="USR-SCM-1")
    hdr = {"Idempotency-Key": "hitl-0001-abcd"}

    assert client.get("/api/v1/agent-live/intake/emails?classification=needs_review").status_code == 200
    assert agent.requests[-1].url.path == "/api/v1/intake/emails"

    r_rec = client.post(
        "/api/v1/agent-live/intake/emails/MSG-1/reclassify",
        json={"classification": "order", "reason": "Verified PO attachment"},
        headers=hdr,
    )
    assert r_rec.status_code == 200
    assert agent.requests[-1].url.path == "/api/v1/intake/emails/MSG-1/reclassify"

    r_cor = client.post(
        "/api/v1/agent-live/intake/orders/SO-E0001/corrections",
        json={"header": {"po_number": "PO-999"}, "reason": "Corrected PO number"},
        headers=hdr,
    )
    assert r_cor.status_code == 200
    assert agent.requests[-1].url.path == "/api/v1/intake/orders/SO-E0001/corrections"

    assert client.get("/api/v1/agent-live/intake/unmapped-products?status=open").status_code == 200
    r_map = client.post(
        "/api/v1/agent-live/intake/unmapped-products/map",
        json={"productId": "PRD-001", "sku": "SKU-X1"},
        headers=hdr,
    )
    assert r_map.status_code == 200
    assert agent.requests[-1].url.path == "/api/v1/intake/unmapped-products/map"
    assert client.get("/api/v1/agent-live/review-queue?status=open").status_code == 200

    # Verify RFQ recommend forwards canonical RFQRequest fields (request_id, order_id, lot_id, plant_id)
    state["ctx"] = _ctx("Buyer / Procurement User", user="USR-BUYER")
    r_rfq = client.post(
        "/api/v1/agent-live/rfq/recommend",
        json={"plantId": "P01", "shortfalls": [{"material_id": "MAT-0001", "qty": 50, "need_by_date": "2026-12-30"}]},
        headers=hdr,
    )
    assert r_rfq.status_code == 200
    sent_body = json.loads(agent.requests[-1].content)
    assert sent_body["request_id"] == hdr["Idempotency-Key"]
    assert sent_body["plant_id"] == "P01"
    assert sent_body["lot_id"] == "LOT-A"
