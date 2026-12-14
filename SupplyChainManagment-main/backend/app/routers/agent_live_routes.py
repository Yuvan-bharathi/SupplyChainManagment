"""Live agent integration: a guarded proxy from this app to the supply-chain agent backend.

Only the endpoints the Agent Flow page needs are exposed. Reads need ``platform.dashboard.view``; planner
decisions additionally need a planner role (see ``app.services.agent_client``) and an ``Idempotency-Key``.
The agent itself re-checks every call with the role in the token this app mints.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from app.middleware.context import HttpError, RequestContext, assert_permission, resolve_request_context
from app.services.agent_client import AgentClient, can_decide, load_agent_config

router = APIRouter(prefix="/api/v1/agent-live", tags=["agent-live"])

READ_PERMISSION = "platform.dashboard.view"
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\-]{0,79}$")
_KEY_RE = re.compile(r"^[A-Za-z0-9_.:\-]{8,128}$")
_EVENT_TYPES_RE = re.compile(r"^[a-z_.*,]{1,200}$")
_DATE_ACTIONS = {"confirm", "reject", "override"}
_PROPOSAL_ACTIONS = {"approve", "reject"}


def _ctx(request: Request) -> RequestContext:
    ctx = resolve_request_context(request, request.app.state.store)
    assert_permission(ctx, READ_PERMISSION)
    return ctx


def _client(request: Request) -> AgentClient:
    cfg = load_agent_config()
    if cfg is None:
        raise HttpError(
            503,
            "AGENT_NOT_CONFIGURED",
            "The live agent integration is not configured (AGENT_API_BASE_URL / AGENT_API_JWT_SECRET).",
        )
    return AgentClient(cfg, transport=getattr(request.app.state, "agent_transport", None))


def _safe_id(value: str, label: str) -> str:
    if not _ID_RE.match(value or ""):
        raise HttpError(400, "INVALID_ID", f"{label} has an invalid format.")
    return quote(value, safe="")


def _ok(data: Any, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"ok": True, "data": data}
    if meta:
        out["meta"] = meta
    return out


async def _json_body(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    if not raw.strip():
        return {}
    try:
        body = await request.json()
    except ValueError as exc:
        raise HttpError(400, "INVALID_JSON", "Request body must be valid JSON.") from exc
    if not isinstance(body, dict):
        raise HttpError(400, "INVALID_JSON", "Request body must be a JSON object.")
    return body


def _require_decider(ctx: RequestContext, request: Request) -> str:
    if not can_decide(ctx):
        raise HttpError(403, "PERMISSION_DENIED", f'Role "{ctx.role}" cannot make planner decisions on agent proposals.')
    key = (request.headers.get("idempotency-key") or "").strip()
    if not _KEY_RE.match(key):
        raise HttpError(400, "IDEMPOTENCY_KEY_REQUIRED", "An Idempotency-Key header (8-128 characters) is required.")
    return key


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


@router.get("/status")
async def agent_status(request: Request):
    """Whether the agent is configured and reachable, its pipeline heartbeat, and the user's capabilities."""
    ctx = _ctx(request)
    caps = {"canDecide": can_decide(ctx), "role": ctx.role}
    cfg = load_agent_config()
    if cfg is None:
        return _ok({"configured": False, "reachable": False, "capabilities": caps})
    client = AgentClient(cfg, transport=getattr(request.app.state, "agent_transport", None))
    try:
        health = await client.health()
        system, _ = await client.call("GET", "/system/status", ctx)
    except HttpError as exc:
        return _ok({"configured": True, "reachable": False, "error": {"code": exc.code, "message": exc.message}, "capabilities": caps})
    return _ok({
        "configured": True,
        "reachable": True,
        "health": health,
        "system": system,
        "workers": health.get("heartbeats") or health.get("workers") or {},
        "backlog": health.get("pending_events"),
        "degraded": bool(system.get("degraded") or health.get("status") == "degraded"),
        "versions": system.get("versions") or {"agent": health.get("version")},
        "capabilities": caps,
    })


@router.get("/inbox")
async def intake_inbox(request: Request, limit: int = Query(default=20, ge=1, le=100)):
    """Emails the agent has processed, newest first, with classification and the order they created."""
    ctx = _ctx(request)
    data, meta = await _client(request).call("GET", "/intake/emails", ctx, params={"limit": limit})
    return _ok(data, meta)


@router.get("/orders")
async def live_orders(
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
    cursor: Optional[str] = Query(default=None, max_length=200),
    source: Optional[str] = Query(default="intake", pattern="^(intake|dataset)$"),
    workflow_state: Optional[str] = Query(default=None, pattern="^[a-z_]{1,40}$"),
):
    ctx = _ctx(request)
    data, meta = await _client(request).call(
        "GET",
        "/orders",
        ctx,
        params={"limit": limit, "cursor": cursor, "source": source, "workflow_state": workflow_state, "sort": "created_desc"},
    )
    return _ok(data, meta)


@router.get("/orders/{order_id}")
async def live_order(order_id: str, request: Request):
    ctx = _ctx(request)
    data, meta = await _client(request).call("GET", f"/orders/{_safe_id(order_id, 'Order id')}", ctx)
    return _ok(data, meta)


@router.get("/orders/{order_id}/audit")
async def live_order_audit(order_id: str, request: Request, limit: int = Query(default=200, ge=1, le=200)):
    ctx = _ctx(request)
    data, meta = await _client(request).call("GET", f"/orders/{_safe_id(order_id, 'Order id')}/audit", ctx, params={"limit": limit})
    return _ok(data, meta)


@router.get("/orders/{order_id}/explanation")
async def live_order_explanation(order_id: str, request: Request):
    """The 'why this date?' breakdown. Returns data=null while no date proposal exists yet."""
    ctx = _ctx(request)
    try:
        data, meta = await _client(request).call("GET", f"/orders/{_safe_id(order_id, 'Order id')}/explanation", ctx)
    except HttpError as exc:
        if exc.status_code == 404:
            return _ok(None)
        raise
    return _ok(data, meta)


@router.get("/proposals/{proposal_id}")
async def live_proposal(proposal_id: str, request: Request):
    ctx = _ctx(request)
    data, meta = await _client(request).call("GET", f"/allocation-proposals/{_safe_id(proposal_id, 'Proposal id')}", ctx)
    return _ok(data, meta)


@router.get("/events")
async def live_events(
    request: Request,
    after: int = Query(default=0, ge=0),
    order_id: Optional[str] = Query(default=None),
    types: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    """Polling fallback for the event stream (use meta.next_after as the next cursor)."""
    ctx = _ctx(request)
    if order_id:
        _safe_id(order_id, "Order id")
    if types and not _EVENT_TYPES_RE.match(types):
        raise HttpError(400, "INVALID_EVENT_TYPES", "types must be a comma list such as order.*,date.*")
    data, meta = await _client(request).call(
        "GET", "/events", ctx, params={"after": after, "order_id": order_id, "types": types, "limit": limit}
    )
    return _ok(data, meta)


@router.get("/events/stream")
async def live_event_stream(request: Request, order_id: Optional[str] = Query(default=None), types: Optional[str] = Query(default=None)):
    """Server-Sent Events relayed from the agent. Resumable: the browser's Last-Event-ID is passed through."""
    ctx = _ctx(request)
    if order_id:
        _safe_id(order_id, "Order id")
    if types and not _EVENT_TYPES_RE.match(types):
        raise HttpError(400, "INVALID_EVENT_TYPES", "types must be a comma list such as order.*,date.*")
    chunks, close = await _client(request).open_event_stream(
        ctx,
        params={"order_id": order_id, "types": types},
        last_event_id=request.headers.get("last-event-id"),
    )
    return StreamingResponse(
        chunks,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        background=BackgroundTask(close),
    )


# ---------------------------------------------------------------------------
# Planner decisions (change real orders through the agent)
# ---------------------------------------------------------------------------


@router.post("/orders/{order_id}/date-proposal/{action}")
async def decide_date_proposal(order_id: str, action: str, request: Request):
    ctx = _ctx(request)
    if action not in _DATE_ACTIONS:
        raise HttpError(404, "NOT_FOUND", "Unknown date proposal action.")
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    payload: Dict[str, Any]
    if action == "override":
        payload = {"delivery_date": body.get("deliveryDate") or body.get("delivery_date"), "reason": str(body.get("reason") or "")}
    else:
        payload = {"note": str(body.get("note") or "")}
    if action == "reject" and len(payload["note"].strip()) < 3:
        raise HttpError(422, "VALIDATION_ERROR", "A rejection note of at least 3 characters is required.")
    data, meta = await _client(request).call(
        "POST", f"/orders/{_safe_id(order_id, 'Order id')}/date-proposal/{action}", ctx, json_body=payload, idempotency_key=key
    )
    return _ok(data, meta)


@router.post("/orders/{order_id}/reprocess")
async def reprocess_order(request: Request, order_id: str):
    """Trigger or re-run the agent pipeline for an incoming order."""
    ctx = _ctx(request)
    _require_planner(ctx)
    key = _require_idempotency(request)
    data, meta = await _client(request).call(
        "POST",
        f"/orders/{_check_id(order_id, 'order_id')}/reprocess",
        ctx,
        idempotency_key=key,
    )
    return _ok(data, meta)


@router.post("/orders/{order_id}/intake-approve")
async def approve_intake_order(order_id: str, request: Request):
    """Releases a needs_review intake order into the agent pipeline (the running orchestrator picks it up)."""
    ctx = _ctx(request)
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    note = str(body.get("note") or "").strip() or None
    data, meta = await _client(request).call(
        "POST", f"/intake/orders/{_safe_id(order_id, 'Order id')}/approve", ctx, json_body={"note": note}, idempotency_key=key
    )
    return _ok(data, meta)


@router.post("/proposals/{proposal_id}/{action}")
async def decide_allocation_proposal(proposal_id: str, action: str, request: Request):
    ctx = _ctx(request)
    if action not in _PROPOSAL_ACTIONS:
        raise HttpError(404, "NOT_FOUND", "Unknown proposal action.")
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    note = str(body.get("note") or "")
    if action == "approve":
        option_id = str(body.get("optionId") or body.get("option_id") or "").strip()
        if not option_id:
            raise HttpError(422, "VALIDATION_ERROR", "optionId is required to approve a proposal.")
        payload: Dict[str, Any] = {"option_id": option_id, "note": note}
    else:
        if len(note.strip()) < 3:
            raise HttpError(422, "VALIDATION_ERROR", "A rejection note of at least 3 characters is required.")
        payload = {"note": note}
    data, meta = await _client(request).call(
        "POST",
        f"/allocation-proposals/{_safe_id(proposal_id, 'Proposal id')}/{action}",
        ctx,
        json_body=payload,
        idempotency_key=key,
    )
    return _ok(data, meta)


@router.post("/copilot/ask")
async def ask_copilot(request: Request):
    """Proxies natural-language operational questions to the database-backed SCM Copilot."""
    ctx = _ctx(request)
    body = await _json_body(request)
    question = str(body.get("question") or "").strip()
    if not question:
        raise HttpError(422, "VALIDATION_ERROR", "question is required.")
    data, meta = await _client(request).call(
        "POST",
        "/copilot/ask",
        ctx,
        json_body={"question": question, "context": body.get("context") or {}},
    )
    return _ok(data, meta)


@router.get("/risk/briefing")
async def get_risk_briefing(request: Request):
    """Retrieves the daily risk briefing from the SCM Risk Agent."""
    ctx = _ctx(request)
    data, meta = await _client(request).call("GET", "/risk/briefing", ctx)
    return _ok(data, meta)


@router.post("/risk/scan")
async def run_risk_scan(request: Request):
    """Triggers an on-demand risk scan in the SCM Risk Agent."""
    ctx = _ctx(request)
    data, meta = await _client(request).call("POST", "/risk/scan", ctx)
    return _ok(data, meta)


@router.post("/simulations")
async def run_simulation(request: Request):
    """Runs a read-only what-if simulation in the SCM Simulation Agent."""
    ctx = _ctx(request)
    body = await _json_body(request)
    data, meta = await _client(request).call("POST", "/simulations", ctx, json_body=body)
    return _ok(data, meta)
