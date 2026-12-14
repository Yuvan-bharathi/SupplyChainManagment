"""FastAPI server exposing the Inventory Agent API for the Order Orchestrator."""

import sys
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from src.agent.allocation_agent import run_allocation_scan_and_propose
from src.agent.inventory_agent import run_inventory_check
from src.agent.schemas import InventoryCheckRequest, InventoryResult
from src.agents.rfq.agent import run_rfq_agent
from src.agents.rfq.schemas import RFQRequest
from src.agents.transport.agent import TransportRequest, plan_transport
from src.config import get_settings
from src.engine.inventory_engine import parse_date
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import get_inv_connection
from src.orchestrator.date_proposal import (
    confirm_order_date_proposal,
    get_latest_order_date_proposal,
    reject_order_date_proposal,
)
from src.orchestrator.progress import fetch_uat_snapshot, iter_sse_events, render_uat_html
from src.orchestrator.state_machine import get_orchestration_run_detail
from src.services.allocation_approval import (
    approve_proposal,
    get_proposal_detail,
    list_proposals,
    reject_proposal,
    rerun_proposal,
)
from src.api_v1.router import api_v1_router
from src.platform.auth import Principal, Role, assert_auth_config_safe, require_roles
from src.platform.errors import install_exception_handlers
from src.platform.observability import RequestContextMiddleware, init_tracing

logger = setup_logger("inventory_api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        _ = get_settings().effective_inventory_db_url
    except ValueError as exc:
        msg = f"[STARTUP ERROR] {exc} See .env.example for the required INVENTORY_DATABASE_URL configuration."
        logger.error(msg)
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()
        raise RuntimeError(msg) from exc
    assert_auth_config_safe()
    init_tracing()
    settings = get_settings()
    if settings.is_production_like:
        # Refuse to serve against a schema that is behind the code (e.g. migration 050 not applied).
        from src.platform.schema_check import assert_schema_current

        assert_schema_current()
    yield


app = FastAPI(
    title="Supply Chain Agent Backend API",
    version="1.0.0",
    description=(
        "Agent backend for order intake, inventory allocation, RFQ, planning, transport and delivery promises. "
        "UI/integration clients use the versioned contract under /api/v1 (standard envelope, stable error codes, "
        "bearer-token auth). Routes under /v1 are legacy and kept for existing scripts."
    ),
    lifespan=lifespan,
)
install_exception_handlers(app)
app.add_middleware(RequestContextMiddleware)
_cors = get_settings().cors_origins
if _cors:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID", "Last-Event-ID"],
        expose_headers=["X-Request-ID"],
    )
app.include_router(api_v1_router, prefix="/api/v1")

# Legacy /v1 routes: authenticated (any app role reads; planner+ decides). decided_by is taken from the token.
_LEGACY_READ = require_roles(Role.VIEWER)
_LEGACY_PLAN = require_roles(Role.PLANNER, Role.SENIOR_PLANNER, Role.SERVICE)


@app.get("/health")
def health_check():
    """Health check probe."""
    return {"status": "ok", "service": "inventory-agent"}


@app.get("/healthz")
def healthz_check():
    """Deep health check returning dispatcher heartbeat age, pending count, and oldest pending event age."""
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT service_name,
                   status,
                   last_heartbeat_at,
                   EXTRACT(EPOCH FROM (now() - last_heartbeat_at)) AS heartbeat_age_s
            FROM scm.service_heartbeats
            WHERE service_name IN ('orchestrator', 'dispatcher')
            ORDER BY last_heartbeat_at DESC
            LIMIT 1;
            """
        )
        hb = cur.fetchone()
        cur.execute(
            """
            SELECT COUNT(*) AS pending_count,
                   EXTRACT(EPOCH FROM (now() - MIN(created_at))) AS oldest_pending_age_s
            FROM scm.order_events
            WHERE status = 'pending';
            """
        )
        ev = cur.fetchone() or {"pending_count": 0, "oldest_pending_age_s": None}

    pending_cnt = int(ev.get("pending_count") or 0)
    oldest_age_s = round(float(ev["oldest_pending_age_s"]), 2) if ev.get("oldest_pending_age_s") is not None else None
    hb_age_s = round(float(hb["heartbeat_age_s"]), 2) if hb and hb.get("heartbeat_age_s") is not None else None

    if pending_cnt > 0 and oldest_age_s is not None and oldest_age_s > 300.0:
        logger.warning(
            f"/healthz alert: oldest pending outbox event age {oldest_age_s}s > 300s (pending={pending_cnt})."
        )

    return {
        "status": "ok" if (hb_age_s is None or hb_age_s <= 120.0) else "degraded",
        "dispatcher_status": hb["status"] if hb else "not_seen",
        "dispatcher_heartbeat_age_s": hb_age_s,
        "pending_events_count": pending_cnt,
        "oldest_pending_age_s": oldest_age_s,
    }


@app.post(
    "/v1/inventory/check",
    response_model=InventoryResult,
    status_code=status.HTTP_200_OK,
    summary="Evaluate inventory availability for a customer purchase order",
    dependencies=[Depends(_LEGACY_PLAN)],
)
async def check_inventory(request: InventoryCheckRequest):
    """Orchestrator endpoint to run inventory evaluation and soft reservations."""
    logger.info(
        f"Received inventory check request for order {request.order_id}",
        extra={"order_id": request.order_id, "source": request.source, "plant_id": request.plant_id}
    )
    try:
        result = run_inventory_check(request)
        return result
    except ValueError as ve:
        logger.warning(f"Business logic / validation exception during inventory check: {ve}")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"error": "validation_error", "message": str(ve), "order_id": request.order_id}
        )
    except Exception as e:
        logger.error(f"Internal error processing inventory check for {request.order_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "internal_server_error", "message": str(e), "order_id": request.order_id}
        ) from e


# ============================================================================
# Inventory Agent v3: Scarce Material Allocation Planner Endpoints
# ============================================================================

class ApproveProposalRequest(BaseModel):
    option_id: str = Field(..., description="Selected option_id e.g. O1")
    decided_by: str = Field(default="", description="DEPRECATED/ignored: identity is taken from the bearer token")
    note: str = Field(default="", description="Optional approval decision note")
    confirmations: list[str] = Field(default_factory=list, description="Customer approval confirmations")
    as_of: str | None = Field(default=None, description="Optional evaluation date override (YYYY-MM-DD)")


class RejectProposalRequest(BaseModel):
    decided_by: str = Field(default="", description="DEPRECATED/ignored: identity is taken from the bearer token")
    note: str = Field(default="", description="Rejection reason")


class RerunProposalRequest(BaseModel):
    as_of: str | None = Field(default=None, description="Optional evaluation date override (YYYY-MM-DD)")
    no_llm: bool = Field(default=False, description="Bypass Domo LLM and use deterministic solver")


class AllocationScanRequest(BaseModel):
    plant_id: str = Field(default="P01")
    as_of: str | None = Field(default=None)
    trigger: str = Field(default="scheduled_scan")
    material_id: str | None = Field(default=None)
    order_id: str | None = Field(default=None)
    no_llm: bool = Field(default=False)


@app.post("/v1/allocation/scan", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_PLAN)])
async def scan_allocation_conflicts(req: AllocationScanRequest):
    """Detect scarce material conflicts and generate pending-approval proposals."""
    try:
        as_of_d = parse_date(req.as_of) if req.as_of else None
        results = run_allocation_scan_and_propose(
            plant_id=req.plant_id,
            as_of_date=as_of_d,
            trigger=req.trigger,
            material_filter=req.material_id,
            order_filter=req.order_id,
            no_llm=req.no_llm,
        )
        return {"conflicts_processed": len(results), "results": results}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e


@app.get("/v1/allocation/proposals", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_READ)])
async def api_list_proposals(status_filter: str | None = Query(default="pending_approval", alias="status")):
    """List allocation proposals filtered by status (default: pending_approval)."""
    return {"proposals": list_proposals(status_filter=status_filter)}


@app.get("/v1/allocation/proposals/{proposal_id}", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_READ)])
async def api_get_proposal(proposal_id: str):
    """Get full proposal options, costs, baselines, risk signals, verifier report, and synthetic warnings."""
    try:
        return get_proposal_detail(proposal_id)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))


@app.post("/v1/allocation/proposals/{proposal_id}/approve", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_PLAN)])
async def api_approve_proposal(proposal_id: str, body: ApproveProposalRequest, principal: Principal = Depends(_LEGACY_PLAN)):
    """Approve an allocation option, verify live constraints in one tx, commit soft reservations & events."""
    try:
        as_of_d = parse_date(body.as_of) if body.as_of else None
        res = approve_proposal(
            proposal_id=proposal_id,
            option_id=body.option_id,
            decided_by=principal.audit_name,
            note=body.note,
            confirmations=body.confirmations,
            as_of_date=as_of_d,
        )
        if res.get("status") == "stale":
            return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=res)
        return res
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e


@app.post("/v1/allocation/proposals/{proposal_id}/reject", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_PLAN)])
async def api_reject_proposal(proposal_id: str, body: RejectProposalRequest, principal: Principal = Depends(_LEGACY_PLAN)):
    """Reject a pending allocation proposal with no reservation mutations."""
    try:
        return reject_proposal(proposal_id=proposal_id, decided_by=principal.audit_name, note=body.note)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(ve))


@app.post("/v1/allocation/proposals/{proposal_id}/rerun", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_PLAN)])
async def api_rerun_proposal(proposal_id: str, body: RerunProposalRequest):
    """Supersede proposal and rerun scarce material allocation evaluation."""
    try:
        as_of_d = parse_date(body.as_of) if body.as_of else None
        return rerun_proposal(proposal_id=proposal_id, as_of_date=as_of_d, no_llm=body.no_llm)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))


@app.get("/v1/orchestration/runs", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_READ)])
async def api_list_orchestration_runs(
    order_id: str | None = Query(default=None, description="Optional order_id filter"),
    limit: int = Query(default=15, ge=1, le=100),
):
    """List live worker status, pending outbox counts, recent runs, and 8-step pipeline progress."""
    return fetch_uat_snapshot(order_id=order_id, limit=limit)


@app.get("/v1/orchestration/stream", dependencies=[Depends(_LEGACY_READ)])
async def api_stream_orchestration(
    order_id: str | None = Query(default=None, description="Watch a single order_id or leave blank for all live runs"),
    poll_seconds: float = Query(default=1.5, ge=0.5, le=15.0),
    stop_on_terminal: bool = Query(default=False),
):
    """Stream real-time Server-Sent Events (SSE) for agent/orchestrator UAT monitoring."""
    return StreamingResponse(
        iter_sse_events(order_id=order_id, poll_seconds=poll_seconds, stop_on_terminal=stop_on_terminal),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/uat", response_class=HTMLResponse)
async def api_uat_dashboard():
    """Serve live browser-based UAT stream dashboard backed by /v1/orchestration/stream (non-production only)."""
    if get_settings().is_production_like:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not available in this environment.")
    return HTMLResponse(content=render_uat_html())


@app.get("/v1/orchestration/runs/{order_id}", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_READ)])
async def api_get_orchestration_run(order_id: str):
    """Get current Order Orchestrator workflow state, inventory result, pending agents, agent calls, and stage outputs."""
    try:
        return get_orchestration_run_detail(order_id)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve)) from ve


class DateProposalDecisionRequest(BaseModel):
    decided_by: str = Field(default="", description="DEPRECATED/ignored: identity is taken from the bearer token")
    note: str = Field(default="")


@app.post("/v1/rfq/recommend", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_PLAN)])
async def api_rfq_recommend(request: RFQRequest):
    """Run RFQ supplier selection agent for S5 lot shortfalls."""
    try:
        return run_rfq_agent(request).model_dump()
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(ve)) from ve
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e


@app.post("/v1/transport/estimate", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_PLAN)])
async def api_transport_estimate(request: TransportRequest):
    """Compute transport estimate or plan from historical POD durations."""
    try:
        return plan_transport(request).model_dump()
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(ve)) from ve
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e


@app.get("/v1/orders/{order_id}/date-proposal", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_READ)])
async def api_get_order_date_proposal(order_id: str):
    """Get latest validated delivery date proposal for an order."""
    try:
        return get_latest_order_date_proposal(order_id)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve)) from ve


@app.post("/v1/orders/{order_id}/date-proposal/confirm", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_PLAN)])
async def api_confirm_order_date_proposal(order_id: str, body: DateProposalDecisionRequest, principal: Principal = Depends(_LEGACY_PLAN)):
    """Confirm latest delivery date proposal (never mutates customer_orders.promised_date)."""
    try:
        return confirm_order_date_proposal(order_id=order_id, decided_by=principal.audit_name, note=body.note)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve)) from ve


@app.post("/v1/orders/{order_id}/date-proposal/reject", status_code=status.HTTP_200_OK, dependencies=[Depends(_LEGACY_PLAN)])
async def api_reject_order_date_proposal(order_id: str, body: DateProposalDecisionRequest, principal: Principal = Depends(_LEGACY_PLAN)):
    """Reject latest delivery date proposal, release tentative planning load, and trigger re-run."""
    try:
        return reject_order_date_proposal(order_id=order_id, decided_by=principal.audit_name, note=body.note)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve)) from ve
