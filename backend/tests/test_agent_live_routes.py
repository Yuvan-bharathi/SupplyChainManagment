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
