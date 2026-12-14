"""Planner decisions on delivery-date proposals that go beyond confirm/reject: date overrides."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from psycopg.rows import dict_row

from src.data.backend import is_hybrid
from src.engine.calendar_utils import is_working_day
from src.platform.db import connection, to_jsonable
from src.platform.errors import AppError, ErrorCode
from src.platform.events import emit_event
from src.services.feedback import FeedbackRecord, record_feedback

REVIEWABLE = ("ready_for_review", "provisional", "needs_planner_attention")


def _override_redis(*, order_id: str, delivery_date: date, reason: str, actor: str, now: datetime) -> dict[str, Any]:
    from src.data.factory import get_date_proposal_store, get_run_store

    store = get_date_proposal_store()
    row = store.confirmable_for_order(order_id)
    if not row:
        raise AppError(ErrorCode.INVALID_STATE, f"No reviewable date proposal for order '{order_id}'.")
    store.set_status(row["proposal_id"], "confirmed", decided_by=actor, note=f"OVERRIDE: {reason}",
                     override_delivery_date=delivery_date.isoformat(), override_reason=reason)
    if row.get("run_id"):
        get_run_store().set_state(row["run_id"], "confirmed")
    agent_date = row.get("complete_delivery_date")
    record_feedback(FeedbackRecord(
        agent="date", feedback_type="date_override", entity_type="date_proposal", entity_id=str(row["proposal_id"]),
        order_id=order_id, field_name="complete_delivery_date", agent_value=agent_date, human_value=delivery_date,
        agreed=False, reason=reason, actor=actor,
        context={"agent_confidence": row.get("confidence"), "previous_status": row.get("status")}))
    emit_event(None, event_type="date.overridden", entity_type="date_proposal", entity_id=str(row["proposal_id"]),
               order_id=order_id, payload={"agent_date": agent_date, "override_date": delivery_date, "reason": reason},
               actor=actor)
    return to_jsonable({"proposal_id": row["proposal_id"], "order_id": order_id, "status": "confirmed",
                        "agent_complete_delivery_date": agent_date, "override_delivery_date": delivery_date,
                        "decided_by": actor, "decided_at": now})


def override_order_date(
    *,
    order_id: str,
    delivery_date: date,
    reason: str,
    actor: str,
    today: date | None = None,
) -> dict[str, Any]:
    """Confirm the latest reviewable proposal with a planner-chosen delivery date.

    The agent's proposed dates are preserved; the override is recorded in dedicated columns, as human
    feedback (date_override) and as a ``date.overridden`` domain event.
    """
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise AppError(ErrorCode.VALIDATION_ERROR, "An override reason (>= 5 characters) is required.")
    today = today or datetime.now(UTC).date()
    if delivery_date < today:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Override delivery date cannot be in the past.")
    if not is_working_day(delivery_date):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Override delivery date must be a working day (Mon-Sat calendar).",
            details={"delivery_date": delivery_date.isoformat()},
        )

    now = datetime.now(UTC)
    if is_hybrid():
        return _override_redis(order_id=order_id, delivery_date=delivery_date, reason=reason, actor=actor, now=now)
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT proposal_id, run_id, complete_delivery_date, confidence, status
            FROM scm.order_date_proposals
            WHERE order_id = %s AND status = ANY(%s)
            ORDER BY created_at DESC LIMIT 1 FOR UPDATE;
            """,
            (order_id, list(REVIEWABLE)),
        )
        row = cur.fetchone()
        if not row:
            raise AppError(ErrorCode.INVALID_STATE, f"No reviewable date proposal for order '{order_id}'.")
        cur.execute(
            """
            UPDATE scm.order_date_proposals
            SET status = 'confirmed', decided_by = %s, decided_at = %s, decision_note = %s,
                override_delivery_date = %s, override_reason = %s, updated_at = %s
            WHERE proposal_id = %s;
            """,
            (actor, now, f"OVERRIDE: {reason}", delivery_date, reason, now, row["proposal_id"]),
        )
        if row.get("run_id"):
            cur.execute(
                "UPDATE scm.order_orchestration_runs SET state = 'confirmed', updated_at = %s WHERE run_id = %s;",
                (now, row["run_id"]),
            )
        agent_date = row.get("complete_delivery_date")
        record_feedback(
            FeedbackRecord(
                agent="date",
                feedback_type="date_override",
                entity_type="date_proposal",
                entity_id=str(row["proposal_id"]),
                order_id=order_id,
                field_name="complete_delivery_date",
                agent_value=agent_date,
                human_value=delivery_date,
                agreed=False,
                reason=reason,
                actor=actor,
                context={"agent_confidence": row.get("confidence"), "previous_status": row.get("status")},
            ),
            cur=cur,
        )
        emit_event(
            cur,
            event_type="date.overridden",
            entity_type="date_proposal",
            entity_id=str(row["proposal_id"]),
            order_id=order_id,
            payload={"agent_date": agent_date, "override_date": delivery_date, "reason": reason},
            actor=actor,
        )
    return to_jsonable(
        {
            "proposal_id": row["proposal_id"],
            "order_id": order_id,
            "status": "confirmed",
            "agent_complete_delivery_date": agent_date,
            "override_delivery_date": delivery_date,
            "decided_by": actor,
            "decided_at": now,
        }
    )
