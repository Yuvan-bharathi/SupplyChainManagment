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

from app.middleware.context import (
    HttpError,
    RequestContext,
    assert_permission,
    resolve_query_plant_scope,
    resolve_request_context,
)
from app.services.agent_client import AgentClient, agent_roles_for, can_decide, load_agent_config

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
    if "tenant_id" in request.query_params or "tenantId" in request.query_params:
        raise HttpError(403, "TENANT_OVERRIDE_FORBIDDEN", "Tenant identity cannot be overridden in query parameters.")
    return ctx


def _reject_tenant_override(obj: Any) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("tenant_id", "tenantId"):
                raise HttpError(403, "TENANT_OVERRIDE_FORBIDDEN", "Tenant identity cannot be overridden in request payload.")
            _reject_tenant_override(v)
    elif isinstance(obj, list):
        for item in obj:
            _reject_tenant_override(item)


def _assert_order_tenant(request: Request, ctx: RequestContext, order_id: Optional[str]) -> None:
    if not order_id:
        return
    store = getattr(request.app.state, "store", None)
    exists_fn = getattr(store, "exists_for_other_tenant", None)
    if callable(exists_fn) and exists_fn("customer_orders", order_id, ctx.tenant_id):
        raise HttpError(403, "TENANT_ACCESS_DENIED", f'Access denied: Order "{order_id}" belongs to another tenant.')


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
    _reject_tenant_override(body)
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
    return _ok({"configured": True, "reachable": True, "health": health, "system": system, "capabilities": caps})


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
    _assert_order_tenant(request, ctx, order_id)
    data, meta = await _client(request).call("GET", f"/orders/{_safe_id(order_id, 'Order id')}", ctx)
    return _ok(data, meta)


@router.get("/orders/{order_id}/audit")
async def live_order_audit(order_id: str, request: Request, limit: int = Query(default=200, ge=1, le=200)):
    ctx = _ctx(request)
    _assert_order_tenant(request, ctx, order_id)
    data, meta = await _client(request).call("GET", f"/orders/{_safe_id(order_id, 'Order id')}/audit", ctx, params={"limit": limit})
    return _ok(data, meta)


@router.get("/orders/{order_id}/explanation")
async def live_order_explanation(order_id: str, request: Request):
    """The 'why this date?' breakdown. Returns data=null while no date proposal exists yet."""
    ctx = _ctx(request)
    _assert_order_tenant(request, ctx, order_id)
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
        _assert_order_tenant(request, ctx, order_id)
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
        _assert_order_tenant(request, ctx, order_id)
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
    _assert_order_tenant(request, ctx, order_id)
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


@router.post("/orders/{order_id}/intake-approve")
async def approve_intake_order(order_id: str, request: Request):
    """Releases a needs_review intake order into the agent pipeline (the running orchestrator picks it up)."""
    ctx = _ctx(request)
    _assert_order_tenant(request, ctx, order_id)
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


# ---------------------------------------------------------------------------
# Specialist agent triggers & insights (Inventory, Allocation, RFQ, Transport, Risk, Simulation, Copilot)
# ---------------------------------------------------------------------------


@router.get("/allocation-proposals")
async def list_allocation_proposals(
    request: Request,
    status: Optional[str] = Query(default=None, pattern="^[a-z_]{1,40}$"),
    limit: int = Query(default=25, ge=1, le=100),
):
    ctx = _ctx(request)
    data, meta = await _client(request).call(
        "GET", "/allocation-proposals", ctx, params={"status": status, "limit": limit}
    )
    return _ok(data, meta)


@router.post("/orders/{order_id}/reprocess")
async def reprocess_order(order_id: str, request: Request):
    ctx = _ctx(request)
    _assert_order_tenant(request, ctx, order_id)
    key = _require_decider(ctx, request)
    data, meta = await _client(request).call(
        "POST", f"/orders/{_safe_id(order_id, 'Order id')}/reprocess", ctx, idempotency_key=key
    )
    return _ok(data, meta)


@router.post("/inventory/check")
async def trigger_inventory_check(request: Request):
    ctx = _ctx(request)
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    order_id = str(body.get("orderId") or body.get("order_id") or "").strip()
    if not order_id:
        raise HttpError(422, "VALIDATION_ERROR", "orderId is required.")
    _safe_id(order_id, "Order id")
    _assert_order_tenant(request, ctx, order_id)
    plant_scope = resolve_query_plant_scope(ctx, body.get("plantId") or body.get("plant_id"))
    payload = {
        "request_id": str(body.get("requestId") or body.get("request_id") or key),
        "order_id": order_id,
        "source": str(body.get("source") or "dataset"),
        "plant_id": plant_scope,
        "no_llm": bool(body.get("noLlm", True)),
        "force": bool(body.get("force", False)),
    }
    data, meta = await _client(request).call(
        "POST", "/inventory/check", ctx, json_body=payload, idempotency_key=key, api_prefix="/v1"
    )
    return _ok(data, meta)


@router.post("/allocation/scan")
async def trigger_allocation_scan(request: Request):
    ctx = _ctx(request)
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    plant_scope = resolve_query_plant_scope(ctx, body.get("plantId") or body.get("plant_id"))
    if plant_scope:
        body["plant_id"] = plant_scope
    data, meta = await _client(request).call(
        "POST", "/allocation/scan", ctx, json_body=body, idempotency_key=key, api_prefix="/v1"
    )
    return _ok(data, meta)


@router.post("/rfq/recommend")
async def trigger_rfq_recommend(request: Request):
    ctx = _ctx(request)
    roles = agent_roles_for(ctx)
    if not (can_decide(ctx) or "buyer" in roles):
        raise HttpError(403, "PERMISSION_DENIED", f'Role "{ctx.role}" cannot trigger RFQ recommendations.')
    key = (request.headers.get("idempotency-key") or "").strip()
    if not _KEY_RE.match(key):
        raise HttpError(400, "IDEMPOTENCY_KEY_REQUIRED", "An Idempotency-Key header (8-128 characters) is required.")
    body = await _json_body(request)
    order_id = str(body.get("orderId") or body.get("order_id") or "").strip()
    if order_id:
        _safe_id(order_id, "Order id")
        _assert_order_tenant(request, ctx, order_id)
    plant_scope = resolve_query_plant_scope(ctx, body.get("plantId") or body.get("plant_id")) or ctx.plant_id or "P01"
    shortfalls = body.get("shortfalls") if isinstance(body.get("shortfalls"), list) else []
    payload = {
        "request_id": str(body.get("requestId") or body.get("request_id") or key),
        "order_id": order_id or f"LOW-STOCK-{plant_scope}",
        "lot_id": str(body.get("lotId") or body.get("lot_id") or "LOT-A").strip(),
        "plant_id": plant_scope,
        "shortfalls": shortfalls,
        "mode": str(body.get("mode") or "deterministic"),
    }
    data, meta = await _client(request).call(
        "POST", "/rfq/recommend", ctx, json_body=payload, idempotency_key=key, api_prefix="/v1"
    )
    return _ok(data, meta)


@router.post("/transport/estimate")
async def trigger_transport_estimate(request: Request):
    ctx = _ctx(request)
    assert_permission(ctx, "shipment.view")
    key = (request.headers.get("idempotency-key") or "").strip()
    if not _KEY_RE.match(key):
        raise HttpError(400, "IDEMPOTENCY_KEY_REQUIRED", "An Idempotency-Key header (8-128 characters) is required.")
    body = await _json_body(request)
    order_id = str(body.get("orderId") or body.get("order_id") or "").strip()
    lot_id = str(body.get("lotId") or body.get("lot_id") or "").strip()
    if not order_id or not lot_id:
        raise HttpError(
            422,
            "VALIDATION_ERROR",
            "orderId and lotId are required for transport estimation.",
        )
    _safe_id(order_id, "Order id")
    _assert_order_tenant(request, ctx, order_id)
    payload = {
        **body,
        "request_id": str(body.get("requestId") or body.get("request_id") or key),
        "order_id": order_id,
        "lot_id": lot_id,
    }
    data, meta = await _client(request).call(
        "POST", "/transport/estimate", ctx, json_body=payload, idempotency_key=key, api_prefix="/v1"
    )
    return _ok(data, meta)


@router.get("/risk/briefing")
async def get_risk_briefing(request: Request, plant_id: Optional[str] = Query(default=None)):
    ctx = _ctx(request)
    plant_scope = resolve_query_plant_scope(ctx, plant_id)
    data, meta = await _client(request).call(
        "GET", "/risk/briefing", ctx, params={"plant_id": plant_scope}
    )
    return _ok(data, meta)


@router.get("/risk/alerts")
async def get_risk_alerts(
    request: Request,
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    ctx = _ctx(request)
    data, meta = await _client(request).call(
        "GET", "/risk/alerts", ctx, params={"status": status, "limit": limit}
    )
    return _ok(data, meta)


@router.post("/risk/scan")
async def trigger_risk_scan(request: Request):
    ctx = _ctx(request)
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    plant_scope = resolve_query_plant_scope(ctx, body.get("plantId") or body.get("plant_id"))
    if plant_scope:
        body["plant_id"] = plant_scope
    data, meta = await _client(request).call(
        "POST", "/risk/scan", ctx, json_body=body, idempotency_key=key
    )
    return _ok(data, meta)


@router.post("/risk/alerts/{alert_id}/action")
async def act_on_risk_alert(alert_id: str, request: Request):
    ctx = _ctx(request)
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    data, meta = await _client(request).call(
        "POST",
        f"/risk/alerts/{_safe_id(alert_id, 'Alert id')}/action",
        ctx,
        json_body=body,
        idempotency_key=key,
    )
    return _ok(data, meta)


@router.post("/simulations")
async def run_simulation(request: Request):
    ctx = _ctx(request)
    body = await _json_body(request)
    data, meta = await _client(request).call("POST", "/simulations", ctx, json_body=body)
    return _ok(data, meta)


@router.post("/copilot/ask")
async def ask_copilot(request: Request):
    ctx = _ctx(request)
    body = await _json_body(request)
    question = str(body.get("question") or "").strip()
    if len(question) < 3:
        raise HttpError(422, "VALIDATION_ERROR", "question must be at least 3 characters.")
    data, meta = await _client(request).call(
        "POST", "/copilot/ask", ctx, json_body={"question": question}
    )
    return _ok(data, meta)


# ---------------------------------------------------------------------------
# Sequential Mail PO Intake & Human-in-the-Loop Review Proxy
# ---------------------------------------------------------------------------


@router.get("/intake/emails")
async def list_intake_emails(
    request: Request,
    classification: Optional[str] = Query(default=None, pattern="^(order|enquiry|not_order|needs_review|error)$"),
    limit: int = Query(default=50, ge=1, le=200),
):
    ctx = _ctx(request)
    data, meta = await _client(request).call(
        "GET", "/intake/emails", ctx, params={"classification": classification, "limit": limit}
    )
    return _ok(data, meta)


@router.post("/intake/emails/{message_id}/reclassify")
async def reclassify_intake_email(message_id: str, request: Request):
    ctx = _ctx(request)
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    classification = str(body.get("classification") or "").strip()
    reason = str(body.get("reason") or "").strip()
    if classification not in {"order", "enquiry", "not_order", "needs_review"}:
        raise HttpError(422, "VALIDATION_ERROR", "classification must be order, enquiry, not_order, or needs_review.")
    if len(reason) < 3:
        raise HttpError(422, "VALIDATION_ERROR", "reason must be at least 3 characters.")
    data, meta = await _client(request).call(
        "POST",
        f"/intake/emails/{_safe_id(message_id, 'Message id')}/reclassify",
        ctx,
        json_body={"classification": classification, "reason": reason},
        idempotency_key=key,
    )
    return _ok(data, meta)


@router.post("/intake/orders/{order_id}/corrections")
async def correct_intake_order_fields(order_id: str, request: Request):
    ctx = _ctx(request)
    _assert_order_tenant(request, ctx, order_id)
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    header = body.get("header") if isinstance(body.get("header"), dict) else {}
    items = body.get("items") if isinstance(body.get("items"), list) else []
    if not header and not items:
        raise HttpError(422, "VALIDATION_ERROR", "Provide at least one header or item correction.")
    data, meta = await _client(request).call(
        "POST",
        f"/intake/orders/{_safe_id(order_id, 'Order id')}/corrections",
        ctx,
        json_body={"header": header, "items": items, "reason": body.get("reason")},
        idempotency_key=key,
    )
    return _ok(data, meta)


@router.get("/intake/unmapped-products")
async def list_unmapped_intake_products(
    request: Request,
    status: str = Query(default="open", pattern="^(open|mapped|ignored)$"),
    limit: int = Query(default=50, ge=1, le=200),
):
    ctx = _ctx(request)
    data, meta = await _client(request).call(
        "GET", "/intake/unmapped-products", ctx, params={"status": status, "limit": limit}
    )
    return _ok(data, meta)


@router.post("/intake/unmapped-products/map")
async def map_unmapped_intake_product(request: Request):
    ctx = _ctx(request)
    key = _require_decider(ctx, request)
    body = await _json_body(request)
    product_id = str(body.get("productId") or body.get("product_id") or "").strip()
    sku = body.get("sku")
    name = body.get("name")
    if not product_id or (not sku and not name):
        raise HttpError(422, "VALIDATION_ERROR", "productId and either sku or name are required.")
    data, meta = await _client(request).call(
        "POST",
        "/intake/unmapped-products/map",
        ctx,
        json_body={
            "product_id": product_id,
            "sku": sku,
            "name": name,
            "customer_id": body.get("customerId") or body.get("customer_id"),
        },
        idempotency_key=key,
    )
    return _ok(data, meta)


@router.get("/review-queue")
async def list_agent_review_queue(
    request: Request,
    status: str = Query(default="open", pattern="^(open|in_review|resolved|dismissed)$"),
    limit: int = Query(default=50, ge=1, le=200),
):
    ctx = _ctx(request)
    data, meta = await _client(request).call(
        "GET", "/review-queue", ctx, params={"status": status, "limit": limit}
    )
    return _ok(data, meta)
