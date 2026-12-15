"""Manual AI Trigger routes for Procurement & Warehouse human-in-the-loop workflows."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, Request

from app.middleware.context import HttpError, assert_permission
from app.routers.read_routes import ScopedDeps, get_scoped_deps

router = APIRouter(prefix="/api/v1/agent", tags=["agent-triggers"])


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


@router.post("/workflows/shortage-scan")
async def trigger_shortage_scan(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    perms = set(deps.ctx.permissions or ())
    if "system.all" not in perms and not ({"inventory.view", "rfq.create"} & perms):
        assert_permission(deps.ctx, "inventory.view")
    body = await _json_body(request)
    if deps.plant_id and "plantId" not in body:
        body["plantId"] = deps.plant_id
    idem_key = request.headers.get("idempotency-key")
    result = deps.service.trigger_shortage_scan(body, deps.ctx, idempotency_key=idem_key)
    return {"ok": True, "data": result}


@router.post("/proposals/rfq-award")
async def trigger_rfq_award_recommendation(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    perms = set(deps.ctx.permissions or ())
    if "system.all" not in perms and not ({"rfq.view", "rfq.create", "rfq.award.decide"} & perms):
        assert_permission(deps.ctx, "rfq.view")
    body = await _json_body(request)
    idem_key = request.headers.get("idempotency-key")
    result = deps.service.recommend_rfq_award(body, deps.ctx, idempotency_key=idem_key)
    return {"ok": True, "data": result}


@router.post("/proposals/rebalance")
async def trigger_inventory_rebalance(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "inventory.transfer.propose")
    body = await _json_body(request)
    if deps.plant_id and "plantId" not in body:
        body["plantId"] = deps.plant_id
    idem_key = request.headers.get("idempotency-key")
    result = deps.service.propose_inventory_rebalance(body, deps.ctx, idempotency_key=idem_key)
    return {"ok": True, "data": result}
