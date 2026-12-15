"""Insights: proactive risk alerts, daily briefing, what-if simulations and the read-only copilot."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from src.api_v1.deps import OPS, PLAN, READ, idempotency_key, idempotent, page_params
from src.data.backend import is_hybrid
from src.platform.auth import Principal
from src.platform.db import Page, connection, fetch_one, paginate
from src.platform.errors import AppError, ErrorCode, envelope
from src.platform.events import emit_event

router = APIRouter(tags=["insights"])

ALERT_TYPES = ("order_at_risk", "promise_breach", "stuck_run", "material_shortage", "supplier_degrading")


# ----------------------------------------------------------------------------- risk alerts


@router.get("/risk/alerts", summary="Open/acknowledged risk alerts with causes and suggested actions")
def list_alerts(
    status: Literal["open", "acknowledged", "resolved", "dismissed", "active"] = Query(default="active"),
    severity: Literal["low", "medium", "high", "critical"] | None = None,
    alert_type: str | None = Query(default=None, description=f"One of {', '.join(ALERT_TYPES)}"),
    order_id: str | None = None,
    plant_id: str | None = None,
    page: Page = Depends(page_params),
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    if is_hybrid():
        from src.data import risk_hybrid, views_hybrid

        h_rows, h_meta = views_hybrid.paginate_rows(risk_hybrid.list_alerts(
            status=status, severity=severity, alert_type=alert_type, order_id=order_id, plant_id=plant_id), page)
        return envelope(h_rows, meta=h_meta)
    clauses, params = [], []
    if status == "active":
        clauses.append("status IN ('open', 'acknowledged')")
    else:
        clauses.append("status = %s")
        params.append(status)
    for col, val in (("severity", severity), ("alert_type", alert_type), ("order_id", order_id)):
        if val:
            clauses.append(f"{col} = %s")
            params.append(val)
    if plant_id:
        clauses.append("plant_id = %s")
        params.append(plant_id.upper())
    rows, meta = paginate(
        f"SELECT * FROM scm.risk_alerts WHERE {' AND '.join(clauses)} "
        "ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, "
        "first_seen_at DESC, alert_id",
        params,
        page,
    )
    return envelope(rows, meta=meta)


@router.get("/risk/alerts/{alert_id}", summary="One risk alert")
def get_alert(alert_id: Annotated[str, Path(max_length=64)], _p: Principal = Depends(READ)) -> dict[str, Any]:
    if is_hybrid():
        from src.data.factory import get_doc_store

        row = get_doc_store("risk_alerts").get(alert_id)
    else:
        row = fetch_one("SELECT * FROM scm.risk_alerts WHERE alert_id = %s;", (alert_id,))
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, f"Alert '{alert_id}' not found.")
    return envelope(row)


class AlertAction(BaseModel):
    action: Literal["acknowledge", "resolve", "dismiss"]
    note: str | None = Field(default=None, max_length=2000)


_TRANSITIONS = {
    "acknowledge": ({"open"}, "acknowledged"),
    "resolve": ({"open", "acknowledged"}, "resolved"),
    "dismiss": ({"open", "acknowledged"}, "dismissed"),
}


def _act_on_alert(alert_id: str, body: AlertAction, actor: str) -> dict[str, Any]:
    allowed, target = _TRANSITIONS[body.action]
    if body.action == "dismiss" and not (body.note or "").strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "A note is required to dismiss an alert.")
    if is_hybrid():
        from src.data import risk_hybrid

        return risk_hybrid.act_on_alert(alert_id, body.action, body.note, actor)
    from psycopg.rows import dict_row

    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT alert_id, status, order_id, plant_id FROM scm.risk_alerts WHERE alert_id = %s FOR UPDATE;",
                    (alert_id,))
        row = cur.fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, f"Alert '{alert_id}' not found.")
        if row["status"] not in allowed:
            raise AppError(ErrorCode.INVALID_STATE, f"Alert is '{row['status']}'; cannot {body.action}.",
                           details={"status": row["status"]})
        if target == "acknowledged":
            cur.execute("UPDATE scm.risk_alerts SET status = 'acknowledged', acknowledged_by = %s, acknowledged_at = now(), "
                        "note = COALESCE(%s, note) WHERE alert_id = %s;", (actor, body.note, alert_id))
        else:
            cur.execute("UPDATE scm.risk_alerts SET status = %s, resolved_by = %s, resolved_at = now(), "
                        "note = COALESCE(%s, note) WHERE alert_id = %s;", (target, actor, body.note, alert_id))
        emit_event(cur, event_type=f"risk.alert_{target}", entity_type="alert", entity_id=alert_id,
                   order_id=row["order_id"], plant_id=row["plant_id"], payload={"note": body.note}, actor=actor)
    return {"alert_id": alert_id, "status": target}


@router.post("/risk/alerts/{alert_id}/action", summary="Acknowledge, resolve or dismiss an alert")
def alert_action(
    alert_id: Annotated[str, Path(max_length=64)],
    body: AlertAction,
    key: str | None = Depends(idempotency_key),
    principal: Principal = Depends(PLAN),
) -> dict[str, Any]:
    return envelope(idempotent(key=key, principal=principal, route=f"risk.alert.{alert_id}", payload=body.model_dump(),
                               action=lambda: _act_on_alert(alert_id, body, principal.audit_name)))


@router.get("/risk/briefing", summary="Daily briefing: alert counts, top alerts, promises due in 7 days")
def briefing(plant_id: str | None = None, _p: Principal = Depends(READ)) -> dict[str, Any]:
    from src.agents.risk.monitor import daily_briefing

    return envelope(daily_briefing(plant_id))


@router.post("/risk/scan", summary="Run a risk scan now (normally scheduled)")
def scan_now(_p: Principal = Depends(OPS)) -> dict[str, Any]:
    from src.agents.risk.monitor import run_risk_scan

    return envelope(run_risk_scan())


# ----------------------------------------------------------------------------- simulations


class SupplierDelayScenario(BaseModel):
    type: Literal["supplier_delay"]
    material_id: str = Field(max_length=64)
    delay_working_days: int = Field(ge=1, le=120)
    supplier_id: str | None = Field(default=None, max_length=64)


class RushOrderScenario(BaseModel):
    type: Literal["rush_order"]
    product_id: str = Field(max_length=64)
    quantity: float = Field(gt=0)
    need_by: date
    plant_id: str | None = Field(default=None, max_length=32)


class DemandChangeScenario(BaseModel):
    type: Literal["demand_change"]
    order_id: str = Field(max_length=64)
    item_id: str = Field(max_length=64)
    new_quantity: float = Field(gt=0)


Scenario = Annotated[SupplierDelayScenario | RushOrderScenario | DemandChangeScenario, Field(discriminator="type")]


class SimulationRequest(BaseModel):
    scenario: Scenario


@router.post("/simulations", summary="Run a read-only what-if scenario (nothing is reserved or changed)")
def run_sim(body: SimulationRequest, principal: Principal = Depends(READ)) -> dict[str, Any]:
    from src.agents.simulation.simulator import run_simulation

    return envelope(run_simulation(body.scenario.model_dump(mode="json"), principal.audit_name))


@router.get("/simulations/{simulation_id}", summary="A stored simulation result")
def get_sim(simulation_id: Annotated[str, Path(max_length=64)], _p: Principal = Depends(READ)) -> dict[str, Any]:
    if is_hybrid():
        from src.data import simulation_hybrid

        row = simulation_hybrid.get(simulation_id)
    else:
        row = fetch_one("SELECT * FROM scm.simulation_runs WHERE simulation_id = %s;", (simulation_id,))
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, f"Simulation '{simulation_id}' not found.")
    return envelope(row)


# ----------------------------------------------------------------------------- copilot


class CopilotQuestion(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class CopilotRating(BaseModel):
    helpful: bool


@router.post("/copilot/ask", summary="Ask a read-only question; the answer cites the records it used")
def copilot_ask(body: CopilotQuestion, principal: Principal = Depends(READ)) -> dict[str, Any]:
    from src.agents.copilot.agent import ask

    return envelope(ask(body.question, asked_by=principal.audit_name))


@router.post("/copilot/queries/{query_id}/rating", summary="Rate a copilot answer (feeds quality reports)")
def copilot_rate(
    query_id: Annotated[str, Path(max_length=64)], body: CopilotRating, principal: Principal = Depends(READ)
) -> dict[str, Any]:
    from src.agents.copilot.agent import rate

    return envelope(rate(query_id, body.helpful, principal.audit_name))
