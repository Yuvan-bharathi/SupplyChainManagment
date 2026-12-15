"""Operations: system status, metrics, dead-letter recovery, LLM health, feedback analytics."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from src.api_v1.deps import ADMIN, OPS, READ, idempotency_key, idempotent, page_params
from src.config import get_settings
from src.data.backend import is_hybrid
from src.platform.auth import Principal
from src.platform.db import Page, connection, fetch_all, fetch_one, paginate
from src.platform.errors import AppError, ErrorCode, envelope
from src.platform.events import emit_event
from src.platform.llm import degraded_mode, get_breaker, llm_configured
from src.services import feedback as feedback_svc

router = APIRouter(tags=["ops"])

API_CONTRACT_VERSION = "1.0.0"


@router.get("/system/status", summary="Backend status for UI banners (degraded mode, versions)")
def system_status(_p: Principal = Depends(READ)) -> dict[str, Any]:
    s = get_settings()
    return envelope(
        {
            "api_contract_version": API_CONTRACT_VERSION,
            "environment": s.app_env,
            "policy_version": s.prompt_policy_version,
            "degraded_mode": degraded_mode(),
            "llm": {"configured": llm_configured(), "circuit": get_breaker().snapshot()},
            "planning_provider": s.planning_provider,
            "planning_is_indicative": s.planning_provider == "dummy",
            "comms_auto_send": s.comms_auto_send,
        }
    )


@router.get("/ops/metrics", summary="Operational KPIs: backlog, stuck runs, agent latency, LLM cost")
def metrics(
    hours: int = Query(default=24, ge=1, le=24 * 31),
    _p: Principal = Depends(OPS),
) -> dict[str, Any]:
    if is_hybrid():
        return envelope(_metrics_hybrid(hours))
    outbox = fetch_one(
        """
        SELECT COUNT(*) FILTER (WHERE status = 'pending') AS pending,
               COUNT(*) FILTER (WHERE status = 'processing') AS processing,
               COUNT(*) FILTER (WHERE status = 'failed') AS failed,
               EXTRACT(EPOCH FROM (now() - MIN(created_at) FILTER (WHERE status = 'pending')))::int AS oldest_pending_s
        FROM scm.order_events;
        """
    )
    stuck = fetch_one(
        """
        SELECT COUNT(*) AS stuck_runs FROM scm.order_orchestration_runs
        WHERE state IN ('received', 'inventory_check', 'pending_other_agents') AND updated_at < now() - interval '30 minutes';
        """
    )
    agents = fetch_all(
        """
        SELECT agent,
               COUNT(*) AS calls,
               COUNT(*) FILTER (WHERE status IN ('error', 'failed')) AS errors,
               ROUND(AVG(duration_ms)) AS avg_ms,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms,
               SUM(llm_calls) AS llm_calls,
               SUM(input_tokens) AS input_tokens,
               SUM(output_tokens) AS output_tokens,
               SUM(cost_usd) AS cost_usd
        FROM scm.agent_calls
        WHERE created_at >= now() - make_interval(hours => %s)
        GROUP BY agent ORDER BY agent;
        """,
        (hours,),
    )
    orders = fetch_one(
        """
        SELECT COUNT(DISTINCT order_id) AS orders,
               COUNT(DISTINCT order_id) FILTER (WHERE state = 'confirmed') AS confirmed,
               COUNT(DISTINCT order_id) FILTER (WHERE state IN ('failed', 'needs_planner_attention')) AS needs_attention
        FROM scm.order_orchestration_runs WHERE created_at >= now() - make_interval(hours => %s);
        """,
        (hours,),
    )
    cost = fetch_one(
        "SELECT COALESCE(SUM(cost_usd), 0) AS total_cost_usd FROM scm.agent_calls WHERE created_at >= now() - make_interval(hours => %s);",
        (hours,),
    )
    n_orders = int((orders or {}).get("orders") or 0)
    total_cost = float((cost or {}).get("total_cost_usd") or 0)
    webhooks = fetch_one(
        "SELECT COUNT(*) FILTER (WHERE status IN ('pending','failed')) AS backlog, COUNT(*) FILTER (WHERE status='dead') AS dead "
        "FROM scm.webhook_deliveries;"
    )
    return envelope(
        {
            "window_hours": hours,
            "outbox": outbox,
            "stuck_runs": (stuck or {}).get("stuck_runs", 0),
            "orders": orders,
            "agents": agents,
            "llm_cost_usd": total_cost,
            "llm_cost_per_order_usd": round(total_cost / n_orders, 6) if n_orders else None,
            "webhooks": webhooks,
            "degraded_mode": degraded_mode(),
        }
    )


def _metrics_hybrid(hours: int) -> dict[str, Any]:
    from src.data import factory
    from src.data.webhooks_hybrid import delivery_counts

    ob = factory.get_outbox()
    outbox: dict[str, Any] = dict(ob.counts())
    age = ob.pending_stats()["oldest_age_s"]
    outbox["oldest_pending_s"] = int(age) if age is not None else None
    runs = factory.get_run_store()
    orders = runs.counts_since(hours)
    calls = factory.get_agent_call_repo().stats(hours)
    total_cost = float(calls["total_cost_usd"] or 0)
    n_orders = int(orders["orders"])
    return {
        "window_hours": hours,
        "outbox": outbox,
        "stuck_runs": runs.stuck_count(30),
        "orders": orders,
        "agents": calls["agents"],
        "llm_cost_usd": total_cost,
        "llm_cost_per_order_usd": round(total_cost / n_orders, 6) if n_orders else None,
        "webhooks": delivery_counts(),
        "degraded_mode": degraded_mode(),
    }


_DLQ_FIELDS = ("event_id", "event_type", "order_id", "source", "plant_id", "attempts", "last_error", "created_at", "processed_at")


@router.get("/ops/dead-letter", summary="Failed outbox events and dead webhook deliveries")
def dead_letter(
    kind: Literal["order_events", "webhooks"] = "order_events",
    page: Page = Depends(page_params),
    _p: Principal = Depends(OPS),
) -> dict[str, Any]:
    if is_hybrid():
        from src.data import factory, views_hybrid
        from src.data.webhooks_hybrid import dead_deliveries

        if kind == "order_events":
            failed = [{k: e.get(k) for k in _DLQ_FIELDS} for e in factory.get_outbox().list_failed(limit=10_000)]
        else:
            failed = dead_deliveries()
        rows, meta = views_hybrid.paginate_rows(failed, page)
        return envelope(rows, meta=meta)
    if kind == "order_events":
        rows, meta = paginate(
            "SELECT event_id, event_type, order_id, source, plant_id, attempts, last_error, created_at, processed_at "
            "FROM scm.order_events WHERE status = 'failed' ORDER BY event_id DESC",
            [],
            page,
        )
    else:
        rows, meta = paginate(
            "SELECT d.delivery_id, d.subscription_id, d.event_id, e.event_type, d.attempts, d.last_status_code, "
            "d.last_error, d.created_at FROM scm.webhook_deliveries d JOIN scm.domain_events e ON e.event_id = d.event_id "
            "WHERE d.status = 'dead' ORDER BY d.delivery_id DESC",
            [],
            page,
        )
    return envelope(rows, meta=meta)


class DeadLetterAction(BaseModel):
    action: Literal["retry", "skip"]
    reason: str = Field(..., min_length=3, max_length=1000)


@router.post("/ops/dead-letter/order-events/{event_id}", summary="Retry or skip a failed outbox event")
def act_on_failed_event(
    event_id: int, body: DeadLetterAction, principal: Principal = Depends(ADMIN), key: str | None = Depends(idempotency_key)
) -> dict[str, Any]:
    def _do_hybrid() -> Any:
        from src.data import factory

        ob = factory.get_outbox()
        rec = ob.get(event_id)
        note = f"{(rec or {}).get('last_error') or ''} | {body.action} by {principal.audit_name}: {body.reason}"
        ok = ob.requeue_failed(event_id) if body.action == "retry" else ob.skip_failed(event_id, note)
        if not ok or rec is None:
            raise AppError(ErrorCode.INVALID_STATE, f"Event {event_id} is not in failed state.")
        emit_event(None, event_type=f"ops.dead_letter_{body.action}", entity_type="order_event", entity_id=str(event_id),
                   order_id=rec.get("order_id"), payload={"reason": body.reason}, actor=principal.audit_name)
        return {"event_id": event_id, "action": body.action}

    def _do() -> Any:
        if is_hybrid():
            return _do_hybrid()
        with connection() as conn, conn.transaction(), conn.cursor() as cur:
            if body.action == "retry":
                cur.execute(
                    "UPDATE scm.order_events SET status='pending', attempts=0, next_attempt_at=now(), "
                    "last_error = COALESCE(last_error, '') || %s WHERE event_id=%s AND status='failed' RETURNING order_id;",
                    (f" | retried by {principal.audit_name}: {body.reason}", event_id),
                )
            else:
                cur.execute(
                    "UPDATE scm.order_events SET status='done', processed_at=now(), "
                    "last_error = COALESCE(last_error, '') || %s WHERE event_id=%s AND status='failed' RETURNING order_id;",
                    (f" | skipped by {principal.audit_name}: {body.reason}", event_id),
                )
            row = cur.fetchone()
            if not row:
                raise AppError(ErrorCode.INVALID_STATE, f"Event {event_id} is not in failed state.")
            emit_event(cur, event_type=f"ops.dead_letter_{body.action}", entity_type="order_event", entity_id=str(event_id),
                       order_id=row[0], payload={"reason": body.reason}, actor=principal.audit_name)
        return {"event_id": event_id, "action": body.action}

    return envelope(idempotent(key=key, principal=principal, route=f"dlq:{event_id}", payload=body.model_dump(), action=_do))


@router.post("/ops/dead-letter/webhooks/{delivery_id}/retry", summary="Re-queue a dead webhook delivery")
def retry_webhook(delivery_id: int, _p: Principal = Depends(ADMIN)) -> dict[str, Any]:
    from src.platform.db import execute

    if is_hybrid():
        from src.data.webhooks_hybrid import retry_dead

        if not retry_dead(delivery_id):
            raise AppError(ErrorCode.INVALID_STATE, f"Delivery {delivery_id} is not dead.")
        return envelope({"delivery_id": delivery_id, "status": "pending"})
    n = execute(
        "UPDATE scm.webhook_deliveries SET status='pending', attempts=0, next_attempt_at=now() "
        "WHERE delivery_id=%s AND status='dead';",
        (delivery_id,),
    )
    if n == 0:
        raise AppError(ErrorCode.INVALID_STATE, f"Delivery {delivery_id} is not dead.")
    return envelope({"delivery_id": delivery_id, "status": "pending"})


@router.get("/ops/feedback/disagreements", summary="Where agents and humans disagree (learning priorities)")
def disagreements(days: int = Query(default=30, ge=1, le=365), _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(feedback_svc.disagreement_report(days))


@router.get("/ops/feedback/calibration/{agent}", summary="Acceptance rate by agent confidence decile")
def calibration(agent: str, days: int = Query(default=90, ge=1, le=365), _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(feedback_svc.calibration_report(agent, days))


class Rating(BaseModel):
    agent: str = Field(..., min_length=2, max_length=50)
    entity_type: str = Field(..., min_length=2, max_length=50)
    entity_id: str = Field(..., min_length=1, max_length=200)
    order_id: str | None = None
    helpful: bool
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/feedback", summary="Thumbs up/down on any agent output")
def rate(body: Rating, principal: Principal = Depends(READ)) -> dict[str, Any]:
    fid = feedback_svc.record_feedback(
        feedback_svc.FeedbackRecord(
            agent=body.agent, feedback_type="rating", entity_type=body.entity_type, entity_id=body.entity_id,
            order_id=body.order_id, agreed=body.helpful, reason=body.comment, actor=principal.audit_name,
        )
    )
    return envelope({"feedback_id": fid})
