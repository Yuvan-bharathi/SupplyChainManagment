"""Real-time orchestration progress broadcaster, DB snapshotter, SSE stream, and UAT monitor HTML."""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from typing import Any

from psycopg.rows import dict_row

from src.data.backend import is_hybrid
from src.data.factory import get_worker_state_repo
from src.db.resilience import run_with_operror_retry
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import get_inv_connection, reset_inv_pool

logger = setup_logger("orchestration_progress")

TERMINAL_ORCH_STATES = {
    "ready_for_review",
    "provisional",
    "needs_planner_attention",
    "awaiting_planner_approval",
    "confirmed",
    "failed",
}

_SUB_LOCK = threading.Lock()
_SUBSCRIBERS: set[queue.Queue[dict[str, Any]]] = set()
_PG_LISTENER_LOCK = threading.Lock()
_PG_LISTENER_STARTED = False


def ensure_pg_progress_listener() -> None:
    """Start a lazy single-instance PostgreSQL LISTEN worker to fan out cross-process notifications."""
    global _PG_LISTENER_STARTED
    with _PG_LISTENER_LOCK:
        if _PG_LISTENER_STARTED:
            return
        _PG_LISTENER_STARTED = True

    def _dispatch(payload: dict[str, Any]) -> None:
        emit_progress(
            event=str(payload.get("event") or "pg_notify"),
            order_id=payload.get("order_id"),
            run_id=payload.get("run_id"),
            lot_id=payload.get("lot_id"),
            stage=payload.get("stage"),
            status=payload.get("status"),
            duration_ms=payload.get("duration_ms"),
            message=payload.get("message"),
            meta=payload.get("meta") if isinstance(payload.get("meta"), dict) else payload,
        )

    def _redis_listen_loop() -> None:
        from src.data.redis_progress import listen_forever

        while True:
            try:
                listen_forever(_dispatch)
            except Exception:  # noqa: BLE001
                time.sleep(2.0)

    if is_hybrid():
        threading.Thread(target=_redis_listen_loop, name="redis-orchestration-progress-listener", daemon=True).start()
        return

    def _listen_loop() -> None:
        while True:
            try:
                from src.config import get_settings
                import psycopg

                db_url = get_settings().effective_inventory_db_url
                with psycopg.connect(db_url, autocommit=True, connect_timeout=10) as conn:
                    with conn.cursor() as cur:
                        cur.execute("LISTEN orchestration_progress;")
                    for notify in conn.notifies(timeout=30.0):
                        try:
                            payload = json.loads(notify.payload) if notify.payload else {}
                        except Exception:  # noqa: BLE001
                            payload = {"raw": notify.payload}
                        if isinstance(payload, dict) and payload:
                            emit_progress(
                                event=str(payload.get("event") or "pg_notify"),
                                order_id=payload.get("order_id"),
                                run_id=payload.get("run_id"),
                                lot_id=payload.get("lot_id"),
                                stage=payload.get("stage"),
                                status=payload.get("status"),
                                duration_ms=payload.get("duration_ms"),
                                message=payload.get("message"),
                                meta=payload.get("meta") if isinstance(payload.get("meta"), dict) else payload,
                            )
            except Exception:  # noqa: BLE001
                time.sleep(2.0)

    t = threading.Thread(target=_listen_loop, name="pg-orchestration-progress-listener", daemon=True)
    t.start()


def write_service_heartbeat(
    service_name: str,
    status: str,
    details: dict[str, Any] | None = None,
    *,
    event_name: str = "service_heartbeat",
    order_id: str | None = None,
    stage: str | None = None,
    message: str | None = None,
) -> None:
    """Upsert a worker heartbeat row into scm.service_heartbeats and broadcast PG NOTIFY."""
    try:
        payload_details = details or {}
        event = {
            "ts": datetime.now(UTC).isoformat(),
            "event": event_name,
            "order_id": order_id,
            "stage": stage or service_name,
            "status": status,
            "message": message,
            "meta": payload_details,
        }
        if is_hybrid():  # no Postgres connection: heartbeat in Redis, bell on Redis pub/sub
            get_worker_state_repo().record_heartbeat(service_name, status, payload_details)
            notify_pg_progress(None, event)
            return
        with get_inv_connection() as conn:
            with conn.transaction(), conn.cursor() as cur:
                get_worker_state_repo().record_heartbeat(service_name, status, payload_details, cur=cur)
                notify_pg_progress(cur, event)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"Failed writing heartbeat for {service_name}: {exc}")


def subscribe_progress() -> queue.Queue[dict[str, Any]]:
    """Register a thread-safe in-process subscriber queue for instant stage events."""
    q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
    with _SUB_LOCK:
        _SUBSCRIBERS.add(q)
    return q


def unsubscribe_progress(q: queue.Queue[dict[str, Any]]) -> None:
    """Remove an in-process subscriber queue."""
    with _SUB_LOCK:
        _SUBSCRIBERS.discard(q)


def emit_progress(
    *,
    event: str,
    order_id: str | None = None,
    run_id: str | None = None,
    lot_id: str | None = None,
    stage: str | None = None,
    status: str | None = None,
    duration_ms: int | None = None,
    message: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Broadcast a structured orchestration progress event to in-process subscribers."""
    payload: dict[str, Any] = {
        "ts": datetime.now(UTC).isoformat(),
        "event": event,
        "order_id": order_id,
        "run_id": run_id,
        "lot_id": lot_id,
        "stage": stage,
        "status": status,
        "duration_ms": duration_ms,
        "message": message,
        "meta": meta or {},
    }
    with _SUB_LOCK:
        targets = list(_SUBSCRIBERS)
    for q in targets:
        try:
            q.put_nowait(payload)
        except queue.Full:
            try:
                _ = q.get_nowait()
                q.put_nowait(payload)
            except queue.Empty:
                pass
    return payload


def notify_pg_progress(cur: Any, payload: dict[str, Any]) -> None:
    """Best-effort cross-process notify: Redis pub/sub in hybrid mode, else PostgreSQL NOTIFY inside the open cursor."""
    if is_hybrid():
        from src.data.redis_progress import publish

        publish(payload)
        return
    try:
        raw = json.dumps(payload, default=str)
        if len(raw) > 7500:
            raw = json.dumps(
                {
                    "ts": payload.get("ts"),
                    "event": payload.get("event"),
                    "order_id": payload.get("order_id"),
                    "run_id": payload.get("run_id"),
                    "stage": payload.get("stage"),
                    "status": payload.get("status"),
                },
                default=str,
            )
        cur.execute("SELECT pg_notify('orchestration_progress', %s);", (raw,))
    except Exception:  # noqa: BLE001
        pass


def build_pipeline_steps(
    run_row: dict[str, Any] | None,
    agent_calls: list[dict[str, Any]],
    order_events: list[dict[str, Any]],
    proposal_row: dict[str, Any] | None,
    intake_worker: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Derive human-readable pipeline state from Email Intake & Orchestration DB records."""
    calls_by_key: dict[str, list[dict[str, Any]]] = {}
    for c in agent_calls:
        ag = str(c.get("agent") or "")
        req = c.get("request") or {}
        if isinstance(req, str):
            try:
                req = json.loads(req)
            except Exception:  # noqa: BLE001
                req = {}
        key = ag
        if ag == "transport":
            key = "transport_estimate" if (isinstance(req, dict) and req.get("mode") == "estimate") else "transport_plan"
        calls_by_key.setdefault(key, []).append(c)

    state = str((run_row or {}).get("state") or "")
    failed_stage = (run_row or {}).get("failed_stage")
    inv_res = (run_row or {}).get("inventory_result") or {}
    lots = inv_res.get("lots") or []
    sources = {str(lt.get("source") or "") for lt in lots}
    has_waiting = any(lt.get("status") == "pending_planner_approval" for lt in lots)
    needs_rfq = "S5_purchase" in sources
    needs_plan = bool(sources & {"S3_free_rm", "S4_rm_reallocation", "S5_purchase"})

    def _agg_call(key: str, needed: bool = True, running_when_states: set[str] | None = None) -> tuple[str, int | None, str | None]:
        rows = calls_by_key.get(key) or []
        if not needed and not rows:
            return "skipped", None, "Not required for lot sources"
        if rows:
            tot_ms = sum(int(r.get("duration_ms") or 0) for r in rows)
            errs = [r for r in rows if r.get("status") in ("error", "failed")]
            if errs and failed_stage == key:
                return "failed", tot_ms, str(errs[-1].get("error") or errs[-1].get("status"))[:180]
            if errs and len(errs) == len(rows):
                return "failed", tot_ms, str(errs[-1].get("error") or errs[-1].get("status"))[:180]
            return "done", tot_ms, f"{len(rows)} call(s)"
        if failed_stage == key:
            return "failed", None, str((run_row or {}).get("last_error") or "failed")[:180]
        if state in (running_when_states or set()):
            return "running", None, "Executing..."
        return "pending", None, None

    # Email Intake step (live Gmail poller + Domo ReAct extraction)
    iw = intake_worker or {}
    iw_phase = str(iw.get("phase") or "")
    if iw_phase in ("polling_mailbox", "discovered", "extracting_email"):
        intake_st = "running"
        if iw_phase == "extracting_email" and iw.get("current_subject"):
            intake_det = f"Extracting UID {iw.get('current_uid')}: {iw.get('current_subject')}"[:160]
        elif iw_phase == "discovered":
            intake_det = f"Found {iw.get('unread_count', 0)} unread email(s)"
        else:
            intake_det = "Checking Gmail INBOX..."
    elif run_row:
        intake_st = "done"
        intake_det = (
            f"{iw.get('last_outcome')}: {iw.get('last_order_id') or iw.get('last_subject')}"[:160]
            if iw.get("last_order_id")
            else "Order extracted to DB"
        )
    elif iw.get("last_outcome"):
        intake_st = "failed" if iw.get("last_outcome") == "error" else "done"
        intake_det = f"{iw.get('last_outcome')}: {iw.get('last_order_id') or iw.get('last_subject') or ''}"[:160]
    else:
        intake_st, intake_det = "pending", "Waiting for PO email"

    # Outbox step (prefer event matching the focused order when multiple are passed)
    if order_events:
        matched_ev = next(
            (e for e in order_events if run_row and e.get("order_id") == run_row.get("order_id")),
            order_events[0],
        )
        ev_st = str(matched_ev.get("status") or "pending")
        outbox_st = "done" if ev_st == "done" else ("failed" if ev_st == "failed" else "running")
        outbox_det = f"{matched_ev.get('event_type')} ({ev_st})"
    elif run_row:
        outbox_st, outbox_det = "done", "Run created"
    else:
        outbox_st, outbox_det = "pending", "Waiting for order event"

    inv_st, inv_ms, inv_det = _agg_call("inventory", needed=True, running_when_states={"received", "inventory_check"})
    if has_waiting or state == "awaiting_planner_approval":
        app_st, app_det = "running", f"Pending proposal(s): {(run_row or {}).get('pending_proposal_ids')}"
    elif sources & {"S2_fg_reallocation", "S4_rm_reallocation"}:
        app_st, app_det = "done", "Reallocation approved"
    elif lots:
        app_st, app_det = "skipped", "No S2/S4 preemption needed"
    elif state == "needs_planner_attention":
        app_st, app_det = "running", "Action needed (unmapped SKU / review)"
    else:
        app_st, app_det = "pending", None

    rfq_st, rfq_ms, rfq_det = _agg_call("rfq", needed=needs_rfq or not lots, running_when_states={"inventory_resolved", "pending_other_agents"})
    te_st, te_ms, te_det = _agg_call("transport_estimate", needed=needs_plan or not lots, running_when_states={"pending_other_agents"})
    pl_st, pl_ms, pl_det = _agg_call("production_planning", needed=needs_plan or not lots, running_when_states={"pending_other_agents"})
    tp_st, tp_ms, tp_det = _agg_call("transport_plan", needed=bool(lots) or not run_row, running_when_states={"pending_other_agents"})

    if proposal_row:
        dp_st = "done"
        dp_det = f"{proposal_row.get('status')} | complete={proposal_row.get('complete_delivery_date')} | conf={proposal_row.get('confidence')}"
    elif state in ("ready_for_review", "provisional", "needs_planner_attention", "confirmed"):
        dp_st, dp_det = "done", state
    elif state == "failed":
        dp_st, dp_det = "failed", str((run_row or {}).get("last_error") or "failed")[:180]
    elif tp_st == "done":
        dp_st, dp_det = "running", "Validating 6 rules & building proposal..."
    else:
        dp_st, dp_det = "pending", None

    return [
        {"step": "email_intake", "label": "Email Intake", "status": intake_st, "duration_ms": None, "detail": intake_det},
        {"step": "email_outbox", "label": "Outbox Event", "status": outbox_st, "duration_ms": None, "detail": outbox_det},
        {"step": "inventory", "label": "Plant & Inventory", "status": inv_st, "duration_ms": inv_ms, "detail": inv_det},
        {"step": "planner_approval", "label": "Planner Approval", "status": app_st, "duration_ms": None, "detail": app_det},
        {"step": "rfq", "label": "RFQ Procurement", "status": rfq_st, "duration_ms": rfq_ms, "detail": rfq_det},
        {"step": "transport_estimate", "label": "Transport Est.", "status": te_st, "duration_ms": te_ms, "detail": te_det},
        {"step": "production_planning", "label": "Prod. Planning", "status": pl_st, "duration_ms": pl_ms, "detail": pl_det},
        {"step": "transport_plan", "label": "Transport Plan", "status": tp_st, "duration_ms": tp_ms, "detail": tp_det},
        {"step": "date_proposal", "label": "Date Proposal", "status": dp_st, "duration_ms": None, "detail": dp_det},
    ]


def fetch_uat_snapshot(order_id: str | None = None, limit: int = 15) -> dict[str, Any]:
    """Fetch a compact read-only snapshot of live workers, queue, runs, calls, and pipeline steps."""
    clean_oid = order_id.strip() if order_id and order_id.strip() else None

    def _op() -> dict[str, Any]:
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            workers = get_worker_state_repo()
            hb = workers.latest_heartbeat(("orchestrator", "dispatcher"), cur=cur)
            intake_hb = workers.latest_heartbeat(("email_intake",), cur=cur)

            cur.execute(
                """
                SELECT id, order_id, client_name, po_number, status, confidence, requested_date, created_at
                FROM public.customer_orders
                ORDER BY created_at DESC NULLS LAST, id DESC
                LIMIT 8;
                """
            )
            intake_orders = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT status, COUNT(*) AS cnt
                FROM scm.order_events
                WHERE status IN ('pending', 'processing')
                GROUP BY status;
                """
            )
            ev_counts = {str(r["status"]): int(r["cnt"]) for r in cur.fetchall()}

            cur.execute(
                """
                SELECT event_id, event_type, order_id, status, attempts, created_at
                FROM scm.order_events
                WHERE (%s::text IS NULL)
                   OR (%s::text IS NOT NULL AND order_id = %s)
                ORDER BY CASE WHEN status IN ('pending', 'processing') THEN 0 ELSE 1 END ASC, event_id DESC
                LIMIT 10;
                """,
                (clean_oid, clean_oid, clean_oid),
            )
            events = [dict(r) for r in cur.fetchall()]

            if clean_oid:
                cur.execute(
                    """
                    SELECT run_id, order_id, event_id, plant_id, plant_source, state,
                           failed_stage, date_proposal_id, pending_agents, pending_proposal_ids,
                           summary, last_error, inventory_result, created_at, updated_at,
                           EXTRACT(EPOCH FROM (updated_at - created_at)) AS elapsed_s
                    FROM scm.order_orchestration_runs
                    WHERE order_id = %s
                    ORDER BY updated_at DESC, created_at DESC
                    LIMIT %s;
                    """,
                    (clean_oid, max(1, int(limit))),
                )
            else:
                cur.execute(
                    """
                    SELECT run_id, order_id, event_id, plant_id, plant_source, state,
                           failed_stage, date_proposal_id, pending_agents, pending_proposal_ids,
                           summary, last_error, inventory_result, created_at, updated_at,
                           EXTRACT(EPOCH FROM (updated_at - created_at)) AS elapsed_s
                    FROM scm.order_orchestration_runs
                    ORDER BY updated_at DESC, created_at DESC
                    LIMIT %s;
                    """,
                    (max(1, int(limit)),),
                )
            runs_raw = [dict(r) for r in cur.fetchall()]

            focus_run = runs_raw[0] if runs_raw else None
            focus_oid = clean_oid or (str(focus_run["order_id"]) if focus_run else None)
            agent_calls: list[dict[str, Any]] = []
            proposal_row: dict[str, Any] | None = None
            unmapped_rows: list[dict[str, Any]] = []
            if focus_run:
                cur.execute(
                    """
                    SELECT call_id, lot_id, agent, request, status, duration_ms, error, created_at
                    FROM scm.agent_calls
                    WHERE run_id = %s
                    ORDER BY call_id ASC;
                    """,
                    (focus_run["run_id"],),
                )
                agent_calls = [dict(r) for r in cur.fetchall()]
            if focus_oid:
                cur.execute(
                    """
                    SELECT proposal_id, order_id, run_id, status, first_delivery_date,
                           complete_delivery_date, meets_request, days_late, confidence,
                           critical_stage, flags, validation_report, explanation, updated_at
                    FROM scm.order_date_proposals
                    WHERE order_id = %s
                    ORDER BY CASE WHEN status = 'superseded' THEN 1 ELSE 0 END ASC, updated_at DESC
                    LIMIT 1;
                    """,
                    (focus_oid,),
                )
                pr = cur.fetchone()
                proposal_row = dict(pr) if pr else None

                cur.execute(
                    """
                    SELECT item_id, sku, product_text, status, created_at
                    FROM scm.unmapped_product_queue
                    WHERE order_id = %s AND status = 'open'
                    ORDER BY created_at DESC;
                    """,
                    (focus_oid,),
                )
                unmapped_rows = [dict(r) for r in cur.fetchall()]

        hb_age = round(float(hb["age_s"]), 1) if hb and hb.get("age_s") is not None else None
        worker_status = str(hb["status"]) if hb else "not_started"
        pending_cnt = ev_counts.get("pending", 0)
        proc_cnt = ev_counts.get("processing", 0)
        worker_alive = (hb_age is not None and hb_age <= 60.0 and worker_status == "running") or proc_cnt > 0

        intake_age = round(float(intake_hb["age_s"]), 1) if intake_hb and intake_hb.get("age_s") is not None else None
        intake_status = str(intake_hb["status"]) if intake_hb else "not_started"
        intake_details = dict(intake_hb.get("details") or {}) if intake_hb and isinstance(intake_hb.get("details"), dict) else {}
        intake_alive = intake_age is not None and intake_age <= 120.0 and intake_status in ("running", "polling", "processing", "idle")
        intake_worker = {
            "alive": intake_alive,
            "status": intake_status,
            "heartbeat_age_s": intake_age,
            "phase": intake_details.get("phase"),
            "unread_count": intake_details.get("unread_count", 0),
            "current_uid": intake_details.get("current_uid"),
            "current_subject": intake_details.get("current_subject"),
            "current_message_id": intake_details.get("current_message_id"),
            "last_outcome": intake_details.get("last_outcome"),
            "last_order_id": intake_details.get("last_order_id"),
            "last_subject": intake_details.get("last_subject"),
            "message": intake_details.get("message"),
            "recent_activity": intake_details.get("recent_activity") or [],
        }

        steps = build_pipeline_steps(focus_run, agent_calls, events, proposal_row, intake_worker=intake_worker)
        runs_compact = []
        for r in runs_raw:
            rc = {k: v for k, v in r.items() if k != "inventory_result"}
            rc["lots_count"] = len(((r.get("inventory_result") or {}).get("lots") or []))
            runs_compact.append(rc)

        out = {
            "ts": datetime.now(UTC).isoformat(),
            "filter_order_id": clean_oid,
            "focus_order_id": focus_oid,
            "worker": {
                "alive": worker_alive,
                "status": worker_status,
                "service_name": hb.get("service_name") if hb else None,
                "heartbeat_age_s": hb_age,
                "pending_events": pending_cnt,
                "processing_events": proc_cnt,
            },
            "intake_worker": intake_worker,
            "pipeline_steps": steps,
            "focus_run": runs_compact[0] if runs_compact else None,
            "runs": runs_compact,
            "agent_calls": [
                {
                    "call_id": c["call_id"],
                    "lot_id": c.get("lot_id"),
                    "agent": c.get("agent"),
                    "mode": (c.get("request") or {}).get("mode") if isinstance(c.get("request"), dict) else None,
                    "status": c.get("status"),
                    "duration_ms": c.get("duration_ms"),
                    "error": c.get("error"),
                    "created_at": c.get("created_at"),
                }
                for c in agent_calls
            ],
            "date_proposal": proposal_row,
            "unmapped_products": unmapped_rows,
            "events": events,
            "recent_intake_orders": intake_orders,
        }
        return json.loads(json.dumps(out, default=str))

    return run_with_operror_retry(_op, op_name="uat_snapshot", reset_fn=reset_inv_pool)


def _snapshot_signature(snap: dict[str, Any]) -> str:
    fr = snap.get("focus_run") or {}
    dp = snap.get("date_proposal") or {}
    w = snap.get("worker") or {}
    iw = snap.get("intake_worker") or {}
    sig_obj = {
        "focus": snap.get("focus_order_id"),
        "pending": w.get("pending_events"),
        "processing": w.get("processing_events"),
        "intake_alive": iw.get("alive"),
        "intake_phase": iw.get("phase"),
        "intake_uid": iw.get("current_uid"),
        "intake_outcome": iw.get("last_outcome"),
        "intake_oid": iw.get("last_order_id"),
        "intake_act": len(iw.get("recent_activity") or []),
        "run_id": fr.get("run_id"),
        "state": fr.get("state"),
        "failed_stage": fr.get("failed_stage"),
        "dp_id": dp.get("proposal_id"),
        "dp_status": dp.get("status"),
        "calls": [(c.get("call_id"), c.get("status")) for c in (snap.get("agent_calls") or [])],
        "steps": [(s.get("step"), s.get("status"), s.get("detail")) for s in (snap.get("pipeline_steps") or [])],
        "top_runs": [(r.get("order_id"), r.get("state"), r.get("updated_at")) for r in (snap.get("runs") or [])[:5]],
        "top_intake": [(o.get("id"), o.get("order_id"), o.get("status")) for o in (snap.get("recent_intake_orders") or [])[:5]],
        "top_events": [(e.get("event_id"), e.get("status")) for e in (snap.get("events") or [])[:5]],
    }
    return json.dumps(sig_obj, sort_keys=True, default=str)


def _is_terminal_snapshot(snap: dict[str, Any], order_id: str | None) -> bool:
    if not order_id:
        return False
    fr = snap.get("focus_run")
    if not fr or str(fr.get("order_id")) != order_id:
        return False
    if str(fr.get("state") or "") not in TERMINAL_ORCH_STATES:
        return False
    active_evs = [
        e for e in (snap.get("events") or [])
        if str(e.get("order_id") or "") == order_id and str(e.get("status") or "") in ("pending", "processing")
    ]
    return len(active_evs) == 0


def format_sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, default=str)}\n\n"


def iter_cli_progress(
    *,
    order_id: str | None = None,
    poll_seconds: float = 1.5,
    stop_on_terminal: bool = False,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield `(event_type, payload)` updates synchronously for CLI UAT streaming."""
    sub_q = subscribe_progress()
    try:
        snap = fetch_uat_snapshot(order_id=order_id)
        prev_sig = _snapshot_signature(snap)
        yield ("snapshot", snap)
        if _is_terminal_snapshot(snap, order_id) and stop_on_terminal:
            yield ("done", snap)
            return

        last_poll = time.monotonic()
        step = max(0.3, float(poll_seconds))
        while True:
            got_live = False
            try:
                ev = sub_q.get(timeout=0.4)
                if not order_id or not ev.get("order_id") or str(ev["order_id"]) == order_id:
                    yield ("live", ev)
                    got_live = True
            except queue.Empty:
                pass

            now_m = time.monotonic()
            if got_live or (now_m - last_poll >= step):
                last_poll = now_m
                snap = fetch_uat_snapshot(order_id=order_id)
                sig = _snapshot_signature(snap)
                if sig != prev_sig:
                    prev_sig = sig
                    yield ("progress", snap)
                else:
                    yield ("heartbeat", {"ts": snap["ts"], "worker": snap["worker"], "focus_order_id": snap.get("focus_order_id")})
                if _is_terminal_snapshot(snap, order_id) and stop_on_terminal:
                    yield ("done", snap)
                    return
                if not stop_on_terminal:
                    ensure_pg_progress_listener()
    finally:
        unsubscribe_progress(sub_q)


async def iter_sse_events(
    *,
    order_id: str | None = None,
    poll_seconds: float = 1.5,
    stop_on_terminal: bool = False,
) -> AsyncIterator[str]:
    """Async SSE frame generator for FastAPI StreamingResponse."""
    sub_q = subscribe_progress()
    try:
        snap = await asyncio.to_thread(fetch_uat_snapshot, order_id)
        prev_sig = _snapshot_signature(snap)
        yield format_sse("snapshot", snap)
        if _is_terminal_snapshot(snap, order_id) and stop_on_terminal:
            yield format_sse("done", snap)
            return

        ensure_pg_progress_listener()
        step = max(0.5, float(poll_seconds))
        last_poll = time.monotonic()
        while True:
            got_live = False
            while True:
                try:
                    ev = sub_q.get_nowait()
                    if not order_id or not ev.get("order_id") or str(ev["order_id"]) == order_id:
                        yield format_sse("live", ev)
                        got_live = True
                except queue.Empty:
                    break

            now_m = time.monotonic()
            if got_live or (now_m - last_poll >= step):
                last_poll = now_m
                snap = await asyncio.to_thread(fetch_uat_snapshot, order_id)
                sig = _snapshot_signature(snap)
                if sig != prev_sig:
                    prev_sig = sig
                    yield format_sse("progress", snap)
                else:
                    yield format_sse(
                        "heartbeat",
                        {
                            "ts": snap["ts"],
                            "worker": snap["worker"],
                            "intake_worker": snap.get("intake_worker"),
                            "focus_order_id": snap.get("focus_order_id"),
                        },
                    )
                if _is_terminal_snapshot(snap, order_id) and stop_on_terminal:
                    yield format_sse("done", snap)
                    return
            await asyncio.sleep(0.35)
    finally:
        unsubscribe_progress(sub_q)


def render_uat_html() -> str:
    """Return a clean self-contained UAT live stream monitor HTML page."""
    return r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Order-to-Delivery UAT Live Stream</title>
<style>
  :root { --bg:#0f172a; --card:#1e293b; --muted:#94a3b8; --text:#f8fafc; --border:#334155; --ok:#22c55e; --run:#38bdf8; --warn:#f59e0b; --err:#ef4444; }
  body { margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); }
  .wrap { max-width:1240px; margin:0 auto; padding:20px; }
  .top { display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 18px; margin-bottom:16px; }
  .badges { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
  .badge { display:inline-flex; align-items:center; gap:8px; padding:4px 10px; border-radius:999px; font-size:12px; font-weight:600; background:#0b1220; border:1px solid var(--border); }
  .dot { width:9px; height:9px; border-radius:50%; background:var(--warn); }
  .dot.ok { background:var(--ok); box-shadow:0 0 8px var(--ok); }
  .dot.run { background:var(--run); box-shadow:0 0 8px var(--run); }
  .dot.err { background:var(--err); }
  .controls { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
  input, button { padding:7px 11px; border-radius:6px; border:1px solid var(--border); background:#0b1220; color:var(--text); font-size:13px; }
  button { cursor:pointer; background:#2563eb; border-color:#2563eb; font-weight:600; }
  button.sec { background:#1e293b; border-color:var(--border); }
  .grid { display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-bottom:16px; }
  @media(max-width:960px){ .grid{ grid-template-columns:1fr; } }
  .card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }
  h2 { margin:0 0 10px; font-size:15px; color:#e2e8f0; }
  .steps { display:grid; grid-template-columns:repeat(auto-fit, minmax(124px, 1fr)); gap:10px; margin-bottom:16px; }
  .step { background:var(--card); border:1px solid var(--border); border-radius:8px; padding:10px 12px; }
  .step.done { border-color:var(--ok); }
  .step.running { border-color:var(--run); box-shadow:0 0 0 1px rgba(56,189,248,.35); }
  .step.failed { border-color:var(--err); }
  .st-lbl { font-size:12px; color:var(--muted); margin-bottom:4px; }
  .st-val { font-size:13px; font-weight:700; text-transform:uppercase; }
  .st-det { font-size:11px; color:#cbd5e1; margin-top:4px; word-break:break-word; }
  table { width:100%; border-collapse:collapse; font-size:12px; }
  th, td { text-align:left; padding:6px 7px; border-bottom:1px solid var(--border); }
  tr.click { cursor:pointer; } tr.click:hover { background:#0b1220; }
  pre { margin:0; background:#0b1220; border:1px solid var(--border); border-radius:8px; padding:10px; font-size:12px; max-height:290px; overflow:auto; white-space:pre-wrap; }
  .banner { background:#0b1220; border:1px solid var(--border); border-left:3px solid var(--run); border-radius:8px; padding:9px 12px; font-size:13px; margin-bottom:16px; color:#e2e8f0; }
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <div style="font-size:17px;font-weight:700;">Order-to-Delivery Agent — Live UAT Stream</div>
      <div id="subInfo" style="font-size:12px;color:var(--muted);margin-top:3px;">Connecting to SSE stream...</div>
    </div>
    <div class="controls">
      <div class="badges">
        <span class="badge"><span id="iDot" class="dot"></span><span id="iTxt">Email Intake: checking...</span></span>
        <span class="badge"><span id="wDot" class="dot"></span><span id="wTxt">Orchestrator: checking...</span></span>
      </div>
      <input id="oidIn" placeholder="Filter Order ID (optional)" />
      <button onclick="connectStream()">Watch</button>
      <button class="sec" onclick="document.getElementById('oidIn').value='';connectStream();">All Orders</button>
    </div>
  </div>

  <div id="liveBanner" class="banner">Waiting for Email Intake or Orchestrator activity...</div>
  <div id="steps" class="steps"></div>

  <div class="grid">
    <div class="card">
      <h2>Live Email Activity (Gmail -> Domo ReAct)</h2>
      <table><thead><tr><th>Time</th><th>Phase / Result</th><th>Subject</th><th>Order / Ref</th></tr></thead><tbody id="activityBody"></tbody></table>
      <h2 style="margin-top:14px;">Recent Orchestration Runs (click row to watch)</h2>
      <table><thead><tr><th>Order</th><th>State</th><th>Plant</th><th>Lots</th><th>Updated</th></tr></thead><tbody id="runsBody"></tbody></table>
      <h2 style="margin-top:14px;">Recent Email Intake Orders (public.customer_orders)</h2>
      <table><thead><tr><th>Order</th><th>Client / PO</th><th>Status</th><th>Conf</th><th>Req Date</th></tr></thead><tbody id="intakeBody"></tbody></table>
    </div>
    <div class="card">
      <h2>Focus Run Summary, Proposal & Stage Calls</h2>
      <pre id="propBox">Waiting for data...</pre>
    </div>
  </div>

  <div class="card">
    <h2>Live Stream Events</h2>
    <pre id="logBox"></pre>
  </div>
</div>
<script>
let es = null;
function appendLog(msg) {
  const el = document.getElementById('logBox');
  const t = new Date().toISOString().slice(11, 19) + 'Z';
  el.textContent = (`[${t}] ${msg}\n` + el.textContent).split('\n').slice(0, 80).join('\n');
}
function renderWorkers(snap) {
  const w = snap.worker || {};
  const iw = snap.intake_worker || {};
  const dot = document.getElementById('wDot');
  dot.className = 'dot ' + (w.alive ? ((w.processing_events || 0) > 0 ? 'run' : 'ok') : (w.status === 'not_started' ? '' : 'err'));
  const hb = w.heartbeat_age_s != null ? (w.heartbeat_age_s + 's') : 'never';
  document.getElementById('wTxt').textContent = (w.alive ? 'ORCHESTRATOR' : ('ORCH ' + (w.status || 'IDLE').toUpperCase())) + ` | hb=${hb} | q=${w.pending_events||0}/${w.processing_events||0}`;

  const iDot = document.getElementById('iDot');
  const iPhase = iw.phase || iw.status || 'idle';
  const iBusy = ['polling_mailbox', 'discovered', 'extracting_email'].includes(iPhase);
  iDot.className = 'dot ' + (iBusy ? 'run' : (iw.alive ? 'ok' : (iw.status === 'not_started' ? '' : 'err')));
  const iHb = iw.heartbeat_age_s != null ? (iw.heartbeat_age_s + 's') : 'never';
  const iDesc = iPhase === 'extracting_email'
    ? `READING UID ${iw.current_uid || ''}: ${(iw.current_subject || '').slice(0, 32)}`
    : (iPhase === 'polling_mailbox' ? 'POLLING GMAIL...' : (iPhase === 'discovered' ? `FOUND ${iw.unread_count || 0} UNREAD` : `IDLE | hb=${iHb}`));
  document.getElementById('iTxt').textContent = `EMAIL INTAKE: ${iDesc}`;

  const banner = document.getElementById('liveBanner');
  if (iBusy && iw.message) {
    banner.textContent = `[EMAIL INTAKE ACTIVE] ${iw.message}`;
  } else if (snap.focus_run && snap.focus_run.summary) {
    banner.textContent = `[${snap.focus_run.order_id} | ${String(snap.focus_run.state || '').toUpperCase()}] ${snap.focus_run.summary}`;
  } else if (iw.message) {
    banner.textContent = `[EMAIL INTAKE] ${iw.message}`;
  } else {
    banner.textContent = 'Ready — send a PO email in Gmail; live progress streams automatically.';
  }
}
function render(snap) {
  renderWorkers(snap);
  document.getElementById('subInfo').textContent = `Focus Order: ${snap.focus_order_id || 'none'} | Stream ts: ${snap.ts}`;

  const stepsEl = document.getElementById('steps');
  stepsEl.innerHTML = (snap.pipeline_steps || []).map(s => `
    <div class="step ${s.status}">
      <div class="st-lbl">${s.label}${s.duration_ms != null ? ' (' + s.duration_ms + ' ms)' : ''}</div>
      <div class="st-val">${s.status}</div>
      <div class="st-det">${s.detail || ''}</div>
    </div>`).join('');

  const iw = snap.intake_worker || {};
  const ab = document.getElementById('activityBody');
  const acts = iw.recent_activity || [];
  ab.innerHTML = acts.length ? acts.slice(0, 6).map(a => `
    <tr>
      <td>${String(a.ts || '').slice(11,19)}</td>
      <td>${a.outcome || a.phase || '-'}</td>
      <td>${(a.subject || '-').slice(0, 42)}</td>
      <td><b>${a.order_id || a.uid || '-'}</b></td>
    </tr>`).join('') : '<tr><td colspan="4" style="color:#94a3b8;">No recent email activity recorded yet.</td></tr>';

  const rb = document.getElementById('runsBody');
  rb.innerHTML = (snap.runs || []).slice(0, 8).map(r => `
    <tr class="click" onclick="document.getElementById('oidIn').value='${r.order_id}';connectStream();">
      <td><b>${r.order_id}</b></td><td>${r.state}</td><td>${r.plant_id || '-'}</td><td>${r.lots_count ?? 0}</td><td>${String(r.updated_at || '').slice(11,19)}</td>
    </tr>`).join('');

  const ib = document.getElementById('intakeBody');
  ib.innerHTML = (snap.recent_intake_orders || []).slice(0, 8).map(o => `
    <tr class="click" onclick="document.getElementById('oidIn').value='${o.order_id}';connectStream();">
      <td><b>${o.order_id}</b></td><td>${o.client_name || o.po_number || '-'}</td><td>${o.status}</td><td>${o.confidence ?? '-'}</td><td>${o.requested_date || '-'}</td>
    </tr>`).join('');

  document.getElementById('propBox').textContent = JSON.stringify({
    intake_status: {
      phase: iw.phase,
      current_uid: iw.current_uid,
      current_subject: iw.current_subject,
      last_outcome: iw.last_outcome,
      last_order_id: iw.last_order_id,
      message: iw.message,
    },
    focus_run_state: snap.focus_run ? snap.focus_run.state : null,
    summary: snap.focus_run ? snap.focus_run.summary : null,
    unmapped_products: snap.unmapped_products || [],
    date_proposal: snap.date_proposal,
    agent_calls: snap.agent_calls
  }, null, 2);
}
function connectStream() {
  if (es) es.close();
  const oid = document.getElementById('oidIn').value.trim();
  const url = '/v1/orchestration/stream' + (oid ? ('?order_id=' + encodeURIComponent(oid)) : '');
  appendLog('CONNECT ' + url);
  es = new EventSource(url);
  es.addEventListener('snapshot', e => { const d = JSON.parse(e.data); render(d); appendLog('SNAPSHOT order=' + (d.focus_order_id || 'all') + ' state=' + (d.focus_run ? d.focus_run.state : 'none')); });
  es.addEventListener('progress', e => { const d = JSON.parse(e.data); render(d); const iw = d.intake_worker || {}; appendLog('PROGRESS order=' + (d.focus_order_id || 'all') + ' state=' + (d.focus_run ? d.focus_run.state : 'none') + ' intake=' + (iw.phase || '-')); });
  es.addEventListener('live', e => { const d = JSON.parse(e.data); appendLog(`LIVE ${d.event} order=${d.order_id || '-'} stage=${d.stage || '-'} status=${d.status || '-'} ${d.duration_ms != null ? d.duration_ms + 'ms' : ''} ${d.message || ''}`); });
  es.addEventListener('heartbeat', e => { const d = JSON.parse(e.data); renderWorkers(d); document.getElementById('subInfo').textContent = `Focus Order: ${d.focus_order_id || 'none'} | Live tick: ${d.ts}`; });
  es.onerror = () => { document.getElementById('subInfo').textContent = 'SSE stream reconnecting...'; };
}
connectStream();
</script>
</body>
</html>"""
