from __future__ import annotations

import os
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.middleware.context import HttpError, assert_permission
from app.routers.read_routes import ScopedDeps, get_scoped_deps
from app.services import manufacturing_plugin_service as mfg_svc


def _require_mfg_plugin_endpoints_enabled() -> None:
    if os.environ.get("SCM_ENABLE_MFG_PLUGIN_ENDPOINTS", "").strip().lower() not in ("1", "true", "yes"):
        raise HttpError(
            404,
            "MFG_PLUGIN_ENDPOINTS_DISABLED",
            "Standalone /api/v1/manufacturing/* endpoints are disabled (reference implementations for Agents 03, 04, 05, 16/18).",
        )


router = APIRouter(
    prefix="/api/v1/manufacturing",
    tags=["manufacturing-plugin"],
    dependencies=[Depends(_require_mfg_plugin_endpoints_enabled)],
)


class PulseRequest(BaseModel):
    plantId: Optional[str] = None


class QuoteBuildupRequest(BaseModel):
    orderId: Optional[str] = None
    quantity: float = 100.0


@router.get("/skills")
async def list_manufacturing_skills(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    return {"ok": True, "data": mfg_svc.get_plugin_catalog()}


@router.post("/morning-pulse")
async def run_morning_pulse(payload: PulseRequest, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    return {"ok": True, "data": mfg_svc.compute_morning_plant_pulse(deps.service.store, deps.ctx, payload.plantId)}


@router.post("/ncr-capa")
async def run_ncr_capa(payload: PulseRequest, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    return {"ok": True, "data": mfg_svc.generate_ncr_and_capa(deps.service.store, deps.ctx, payload.plantId)}


@router.post("/breakdown-diagnosis")
async def run_breakdown_diagnosis(payload: PulseRequest, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    return {"ok": True, "data": mfg_svc.diagnose_breakdowns(deps.service.store, deps.ctx, payload.plantId)}


@router.post("/quote-buildup")
async def run_quote_buildup(payload: QuoteBuildupRequest, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    return {
        "ok": True,
        "data": mfg_svc.build_quote_estimate(deps.service.store, deps.ctx, payload.orderId, payload.quantity),
    }
