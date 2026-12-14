"""Unified Event-Driven Outbox Consumer for the Order Orchestrator.

Consolidates the single event consumer on scm.order_events:
- Listens on both 'order_events' and 'inventory_events' PostgreSQL NOTIFY channels.
- Polls scm.order_events every ORCH_POLL_SECONDS so zero events are lost.
- Micro-batches concurrent order_created events within BATCH_WINDOW_SECONDS for the same plant
  so simultaneous competing orders enter v3 conflict detection as one conflict.
- Pauses & resumes LangGraph orchestration runs across planner approval/rejection.
"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from collections.abc import Sequence
from typing import Any

import psycopg
from psycopg.rows import dict_row

from src.agent.allocation_agent import run_allocation_for_conflict
from src.config import get_settings
from src.data.backend import is_hybrid
from src.data.factory import get_outbox, get_worker_state_repo
from src.db.resilience import KEEPALIVE_KWARGS, run_with_operror_retry
from src.engine.conflict_detector import STARTED_OR_CLOSED_STATUSES, detect_conflicts
from src.engine.inventory_engine import (
    INTAKE_ELIGIBLE_STATUSES,
    NoOrderItemsYetError,
    OrderNotEligibleError,
    current_plant_date,
)
from src.engine.plant_resolver import resolve_plant
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import get_inv_connection
from src.orchestrator.date_proposal import supersede_date_proposals_for_order
from src.orchestrator.progress import emit_progress, notify_pg_progress
from src.orchestrator.state_machine import (
    resume_orchestration_for_decision,
    run_orchestration_for_event,
    sync_paused_runs_after_expiry,
)

logger = setup_logger("order_orchestrator_consumer")

_consumer_shutdown = False


def request_shutdown(signum: int | None = None, _frame: Any = None) -> None:
    """Signal handler requesting clean loop exit after current event/batch."""
    global _consumer_shutdown
    _consumer_shutdown = True
    logger.info(f"Orchestrator consumer shutdown requested (signal={signum}).")


def _db_url() -> str:
    from src.data.m360_guard import assert_not_protected

    s = get_settings()
    return assert_not_protected(s.effective_inventory_db_url, "the consumer's LISTEN connection", s.manufacturing_database_url)


def _is_non_retryable_domo_auth_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("http 401", "http 403", "token invalid", "401 unauthorized", "403 forbidden"))


def resolve_lock_plant(cur: Any, event: dict[str, Any]) -> str:  # cur is None in hybrid mode
    """Resolve plant_id via centralized resolver before acquiring per-plant advisory lock."""
    oid = str(event.get("order_id") or "")
    src = (event.get("source") or "intake").strip().lower()
    plant_id, _ = resolve_plant(
        cur,
        order_id=oid,
        source=src,
        request_plant_id=event.get("plant_id"),
    )
    return plant_id


def extract_affected_materials(cur: Any, result_dict: dict[str, Any]) -> list[str]:  # cur is None in hybrid mode
    """Return sorted distinct material_ids reserved or shorted by this inventory check."""
    mats: set[str] = set()
    prod_ids: set[str] = set()
    for it in result_dict.get("items", []):
        if it.get("product_id") and it["product_id"] != "UNMAPPED":
            prod_ids.add(str(it["product_id"]))
        for entry in (it.get("lot_a") or {}).get("reserved", []):
            if entry.get("material_id"):
                mats.add(str(entry["material_id"]))
        for sf in (it.get("lot_b") or {}).get("shortfalls", []):
            if sf.get("material_id"):
                mats.add(str(sf["material_id"]))
    if prod_ids and not mats and result_dict.get("overall_route") != "stock_available" and is_hybrid():
        from src.data import allocation_hybrid

        mats.update(b["material_id"] for b in allocation_hybrid.active_bom_rows(None, product_ids=sorted(prod_ids)))
    elif prod_ids and not mats and result_dict.get("overall_route") != "stock_available":
        cur.execute(
            """
            SELECT DISTINCT bi.material_id
            FROM scm.bill_of_materials b
            JOIN scm.bom_items bi ON bi.bom_id = b.bom_id
            WHERE b.product_id = ANY(%s) AND b.is_active = TRUE;
            """,
            (list(prod_ids),),
        )
        for r in cur.fetchall():
            mats.add(r["material_id"] if isinstance(r, dict) else r[0])
    return sorted(mats)


def materials_shared_with_other_orders(
    cur: Any,  # None in hybrid mode
    order_id: str,
    materials: Sequence[str],
    plant_id: str,
) -> bool:
    """Return True if any other active order holds or requires any of these materials at this plant."""
    if not materials:
        return False
    if is_hybrid():
        from src.data import allocation_hybrid

        return allocation_hybrid.materials_used_by_other_orders(order_id, list(materials), plant_id, INTAKE_ELIGIBLE_STATUSES)
    cur.execute(
        """
        SELECT 1
        FROM scm.stock_reservations r
        JOIN scm.inventory_stock s ON s.stock_id = r.stock_id
        WHERE s.material_id = ANY(%s)
          AND s.plant_id = %s
          AND r.released_at IS NULL
          AND r.order_id <> %s
        LIMIT 1;
        """,
        (list(materials), plant_id, order_id),
    )
    if cur.fetchone():
        return True

    cur.execute(
        """
        SELECT 1
        FROM scm.customer_orders co
        JOIN scm.customer_order_items coi ON coi.order_id = co.order_id
        JOIN scm.bill_of_materials b ON b.product_id = coi.product_id AND b.is_active = TRUE
        JOIN scm.bom_items bi ON bi.bom_id = b.bom_id
        WHERE bi.material_id = ANY(%s)
          AND COALESCE(co.plant_id, %s) = %s
          AND co.order_id <> %s
          AND (co.is_synthetic = TRUE OR co.order_id SIMILAR TO 'SO-[0-9]{6}')
          AND COALESCE(co.status, 'confirmed') <> ALL(%s)
        LIMIT 1;
        """,
        (list(materials), plant_id, plant_id, order_id, list(STARTED_OR_CLOSED_STATUSES)),
    )
    if cur.fetchone():
        return True

    cur.execute(
        """
        SELECT 1
        FROM public.customer_orders co
        JOIN public.customer_order_items coi ON coi.order_fk_id = co.id
        JOIN scm.products p ON (UPPER(COALESCE(p.sku, '')) = UPPER(COALESCE(coi.sku, ''))
                             OR LOWER(COALESCE(p.name, '')) = LOWER(COALESCE(coi.product, ''))
                             OR p.product_id = coi.product_id)
        JOIN scm.bill_of_materials b ON b.product_id = p.product_id AND b.is_active = TRUE
        JOIN scm.bom_items bi ON bi.bom_id = b.bom_id
        WHERE bi.material_id = ANY(%s)
          AND COALESCE(NULLIF(TRIM(co.plant_id), ''), %s) = %s
          AND co.email_message_id IS NOT NULL
          AND co.status = ANY(%s)
          AND COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) <> %s
        LIMIT 1;
        """,
        (list(materials), plant_id, plant_id, list(INTAKE_ELIGIBLE_STATUSES), order_id),
    )
    return cur.fetchone() is not None


def _has_active_proposal(conflict_id: str) -> bool:
    if is_hybrid():
        from src.data import allocation_hybrid

        return bool(allocation_hybrid.proposals_for_conflict(conflict_id, ("pending_approval", "needs_information")))
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT proposal_id FROM scm.allocation_proposals
            WHERE conflict_id = %s AND status IN ('pending_approval', 'needs_information')
            LIMIT 1;
            """,
            (conflict_id,),
        )
        return cur.fetchone() is not None


def _run_immediate_conflict_check(
    plant_id: str,
    materials: Sequence[str],
    trigger: str,
    as_of_date: Any,
    no_llm: bool,
) -> list[str]:
    """Detect conflicts for affected materials & run allocation agent for any active/new conflicts."""
    if not materials:
        return []
    eval_date = as_of_date or current_plant_date(plant_id)
    processed_cids: list[str] = []
    seen_cids: set[str] = set()
    # Run conflict detection once when checking a multi-material BOM if small, or per material filter
    confs: list[dict[str, Any]] = []
    target_set = set(materials)
    all_plant_confs = detect_conflicts(
        plant_id=plant_id,
        as_of=eval_date,
        trigger=trigger,
        material_filter=None if len(target_set) > 1 else next(iter(target_set)),
        persist=True,
    )
    for c in all_plant_confs:
        cmats = set(c.get("material_ids") or [])
        if cmats & target_set:
            confs.append(c)

    for c in confs:
        cid = c["conflict_id"]
        if cid in seen_cids:
            continue
        seen_cids.add(cid)
        has_active_prop = _has_active_proposal(cid)
        if c.get("is_new") or not has_active_prop:
            run_allocation_for_conflict(cid, as_of_date=eval_date, no_llm=no_llm)
            processed_cids.append(cid)
    return processed_cids


def _supersede_for_delay_legacy(plant_id: str, mat_id: str | None, etype: str) -> dict[str, list[str]]:
    """Supersede stale pending proposals and open date proposals touching the material (Postgres)."""
    superseded_by_cid: dict[str, list[str]] = {}
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            UPDATE scm.allocation_proposals p
            SET status = 'superseded'
            FROM scm.allocation_conflicts c
            WHERE p.conflict_id = c.conflict_id
              AND c.plant_id = %s
              AND p.status IN ('pending_approval', 'needs_information')
              AND (%s::text IS NULL OR %s = ANY(c.material_ids))
            RETURNING p.proposal_id, c.conflict_id;
            """,
            (plant_id, mat_id, mat_id),
        )
        for r in cur.fetchall():
            superseded_by_cid.setdefault(str(r["conflict_id"]), []).append(str(r["proposal_id"]))
        if superseded_by_cid:
            cur.execute(
                """
                UPDATE scm.allocation_conflicts
                SET status = 'open', updated_at = now()
                WHERE conflict_id = ANY(%s) AND status = 'proposal_ready';
                """,
                (list(superseded_by_cid.keys()),),
            )
        cur.execute(
            """
            SELECT DISTINCT order_id FROM scm.order_date_proposals
            WHERE status IN ('ready_for_review', 'provisional', 'needs_planner_attention')
              AND (
                  %s::text IS NULL
                  OR lots::text LIKE ('%%' || %s || '%%')
              );
            """,
            (mat_id, mat_id),
        )
        for dr in cur.fetchall():
            supersede_date_proposals_for_order(cur, str(dr["order_id"]), reason=f"superseded_by_{etype}")
    return superseded_by_cid


def _expiry_rows_legacy(cid: str) -> tuple[Any, Any, list[str]]:
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT status FROM scm.allocation_conflicts WHERE conflict_id = %s;", (cid,))
        crow = cur.fetchone()
        cur.execute(
            """
            SELECT proposal_id FROM scm.allocation_proposals
            WHERE conflict_id = %s AND status IN ('pending_approval', 'needs_information')
            LIMIT 1;
            """,
            (cid,),
        )
        active_p = cur.fetchone()
        cur.execute(
            """
            SELECT proposal_id FROM scm.allocation_proposals
            WHERE conflict_id = %s AND status IN ('expired', 'superseded');
            """,
            (cid,),
        )
        expired_pids = [str(r["proposal_id"]) for r in cur.fetchall()]
    return crow, active_p, expired_pids


def process_claimed_event(
    event: dict[str, Any],
    no_llm: bool = False,
    as_of_date: Any = None,
) -> dict[str, Any]:
    """Execute one claimed scm.order_events row through the Order Orchestrator."""
    etype = str(event["event_type"])
    order_id = event.get("order_id")
    settings = get_settings()

    if etype in ("order_created", "order_approved", "order_amended", "donor_reallocated", "date_proposal_rejected"):
        if not order_id:
            raise ValueError(f"Event {event['event_id']} ({etype}) missing order_id.")

        if etype in ("order_amended", "donor_reallocated", "date_proposal_rejected"):
            def _supersede() -> None:
                with get_inv_connection() as sconn, sconn.transaction(), sconn.cursor() as scur:
                    supersede_date_proposals_for_order(scur, str(order_id), reason=f"superseded_by_{etype}")

            if is_hybrid():
                supersede_date_proposals_for_order(None, str(order_id), reason=f"superseded_by_{etype}")
            else:
                run_with_operror_retry(_supersede, op_name=f"supersede:{order_id}")

        # Resolve lock_plant in a short read-only block (do NOT hold an open tx/lock across stages or LLM calls)
        def _resolve() -> str:
            with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as lcur:
                return resolve_lock_plant(lcur, event)

        lock_plant = resolve_lock_plant(None, event) if is_hybrid() else run_with_operror_retry(
            _resolve, op_name=f"resolve_plant:{order_id}")
        orch_state = run_orchestration_for_event(
            event=event,
            no_llm=no_llm,
            as_of=as_of_date.isoformat() if as_of_date else None,
        )

        res_dict = orch_state.get("inventory_result") or {}
        plant_resolved = res_dict.get("plant_id") or lock_plant
        overall_route = res_dict.get("overall_route")
        pending_props = list(orch_state.get("pending_proposal_ids") or [])

        # If not already paused on a ladder preemption proposal, check if shortfall/shared triggers v3 multi-order conflict
        conflict_ids: list[str] = []
        if not pending_props and overall_route in ("partial_material", "no_material", "mixed"):
            if is_hybrid():
                affected_mats = extract_affected_materials(None, res_dict)
                shared = materials_shared_with_other_orders(None, str(order_id), affected_mats, plant_resolved)
            else:
                with get_inv_connection() as cur_conn, cur_conn.cursor(row_factory=dict_row) as ccur:
                    affected_mats = extract_affected_materials(ccur, res_dict)
                    shared = materials_shared_with_other_orders(ccur, str(order_id), affected_mats, plant_resolved)
            if affected_mats and shared:
                conflict_ids = _run_immediate_conflict_check(
                    plant_id=plant_resolved,
                    materials=affected_mats,
                    trigger=etype,
                    as_of_date=as_of_date,
                    no_llm=no_llm,
                )

        return {
            "event_id": event["event_id"],
            "event_type": etype,
            "order_id": order_id,
            "run_id": orch_state.get("run_id"),
            "orchestration_state": orch_state.get("state"),
            "plant_id": plant_resolved,
            "overall_route": overall_route,
            "conflicts_triggered": conflict_ids,
        }

    if etype in ("allocation_approved", "allocation_rejected"):
        payload = event.get("payload") or {}
        if isinstance(payload, str):
            payload = json.loads(payload)
        proposal_id = str(payload.get("proposal_id") or "").strip()
        if not proposal_id and str(event.get("dedupe_key") or "").startswith(f"{etype}:"):
            proposal_id = str(event["dedupe_key"]).split(":", 1)[1]
        resumed = resume_orchestration_for_decision(
            decision_event_type=etype,
            proposal_id=proposal_id,
            payload=payload,
            fallback_order_id=str(order_id) if order_id else None,
            no_llm=no_llm,
            as_of=as_of_date.isoformat() if as_of_date else None,
        )
        return {
            "event_id": event["event_id"],
            "event_type": etype,
            "proposal_id": proposal_id,
            "resumed_runs": [r.get("run_id") for r in resumed],
            "resumed_states": [r.get("state") for r in resumed],
        }

    if etype in ("supplier_delay", "stock_status_changed"):
        plant_id = (event.get("plant_id") or settings.default_plant_id).strip().upper()
        mat_id = event.get("material_id")
        eval_date = as_of_date or current_plant_date(plant_id)

        # Supersede stale pending_approval proposals overlapping impacted (plant, material) AND open date proposals
        superseded_by_cid: dict[str, list[str]] = {}
        if is_hybrid():
            from src.data import allocation_hybrid

            superseded_by_cid = allocation_hybrid.supersede_for_plant_material(plant_id, mat_id)
            for dp_order in allocation_hybrid.date_proposal_orders_with_material(mat_id):
                supersede_date_proposals_for_order(None, dp_order, reason=f"superseded_by_{etype}")
        else:
            superseded_by_cid = _supersede_for_delay_legacy(plant_id, mat_id, etype)

        confs = detect_conflicts(
            plant_id=plant_id,
            as_of=eval_date,
            trigger=etype,
            material_filter=mat_id,
            persist=True,
        )
        cids: list[str] = []
        new_prop_by_cid: dict[str, str | None] = {}
        for c in confs:
            cid = str(c["conflict_id"])
            alloc_res = run_allocation_for_conflict(cid, as_of_date=eval_date, no_llm=no_llm)
            cids.append(cid)
            new_pid = alloc_res.get("proposal_id") if isinstance(alloc_res, dict) else None
            new_prop_by_cid[cid] = str(new_pid) if new_pid else None

        superseded_all: list[str] = []
        for cid, old_pids in superseded_by_cid.items():
            superseded_all.extend(old_pids)
            sync_paused_runs_after_expiry(
                old_pids,
                replacement_proposal_id=new_prop_by_cid.get(cid),
                no_llm=no_llm,
                as_of=eval_date.isoformat(),
            )

        return {
            "event_id": event["event_id"],
            "event_type": etype,
            "plant_id": plant_id,
            "material_id": mat_id,
            "superseded_proposals": superseded_all,
            "conflicts_triggered": cids,
        }

    if etype == "proposal_expired":
        plant_id = (event.get("plant_id") or settings.default_plant_id).strip().upper()
        eval_date = as_of_date or current_plant_date(plant_id)
        cid = str(order_id or "").strip()
        payload = event.get("payload") or {}
        if isinstance(payload, str):
            payload = json.loads(payload)
        hint_pid = str(payload.get("proposal_id") or "").strip()

        if is_hybrid():
            from src.data import allocation_hybrid

            h_conf = allocation_hybrid.conflicts().get(cid)
            crow = {"status": h_conf["status"]} if h_conf else None
            h_act = allocation_hybrid.proposals_for_conflict(cid, ("pending_approval", "needs_information"))
            active_p = {"proposal_id": h_act[0]["proposal_id"]} if h_act else None
            expired_pids = [p["proposal_id"] for p in allocation_hybrid.proposals_for_conflict(cid, ("expired", "superseded"))]
        else:
            crow, active_p, expired_pids = _expiry_rows_legacy(cid)
        if hint_pid and hint_pid not in expired_pids:
            expired_pids.append(hint_pid)

        replacement_pid: str | None = str(active_p["proposal_id"]) if active_p else None
        regenerated = False
        if crow and crow["status"] == "open" and not active_p:
            regen = run_allocation_for_conflict(cid, as_of_date=eval_date, no_llm=no_llm)
            regenerated = True
            cand = regen.get("proposal_id") if isinstance(regen, dict) else None
            if cand and regen.get("status") in (None, "pending_approval", "needs_information"):
                replacement_pid = str(cand)

        synced = sync_paused_runs_after_expiry(
            expired_pids,
            replacement_proposal_id=replacement_pid,
            no_llm=no_llm,
            as_of=eval_date.isoformat(),
        )
        return {
            "event_id": event["event_id"],
            "event_type": etype,
            "conflict_id": cid,
            "regenerated": regenerated,
            "replacement_proposal_id": replacement_pid,
            "synced_runs": [s.get("run_id") for s in synced],
        }

    raise ValueError(f"Unsupported event_type '{etype}'.")


def _claim_lease_seconds() -> int:
    return int(get_settings().orch_claim_lease_seconds)


def reclaim_expired_claims() -> dict[str, int]:
    """Recover events whose worker died mid-processing (crash, OOM, pod restart, kill).

    While an event is ``processing``, ``next_attempt_at`` holds its claim deadline (set at claim time).
    Past the deadline the event goes back to ``pending`` - or to ``failed`` once it has used all its
    attempts - so no order is silently stranded. Handlers are idempotent per event, so a rare
    re-run of a very slow event is safe.
    """
    max_attempts = int(get_settings().orch_max_attempts)
    if is_hybrid():
        out = get_outbox().reclaim_expired(max_attempts)
        if out["requeued"] or out["failed"]:
            logger.warning(f"Reclaimed outbox event(s) with an expired claim: {out}")
        return out
    with get_inv_connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            UPDATE scm.order_events
            SET status = CASE WHEN attempts >= %s THEN 'failed' ELSE 'pending' END,
                next_attempt_at = now(),
                processed_at = CASE WHEN attempts >= %s THEN now() ELSE processed_at END,
                last_error = 'claim lease expired: worker stopped while processing'
            WHERE status = 'processing' AND next_attempt_at <= now()
            RETURNING status;
            """,
            (max_attempts, max_attempts),
        )
        rows = [r[0] for r in cur.fetchall()]
    out = {"requeued": rows.count("pending"), "failed": rows.count("failed")}
    if rows:
        logger.warning(f"Reclaimed {len(rows)} outbox event(s) with an expired claim: {out}")
    return out


def claim_next_event(cur: psycopg.Cursor[Any]) -> dict[str, Any] | None:
    """Atomically claim one due pending event with FOR UPDATE SKIP LOCKED."""
    cur.execute(
        """
        WITH next_ev AS (
            SELECT event_id
            FROM scm.order_events
            WHERE status = 'pending'
              AND next_attempt_at <= now()
            ORDER BY event_id ASC
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        UPDATE scm.order_events oe
        SET status = 'processing',
            attempts = oe.attempts + 1,
            next_attempt_at = now() + make_interval(secs => %s)
        FROM next_ev
        WHERE oe.event_id = next_ev.event_id
        RETURNING oe.*;
        """,
        (_claim_lease_seconds(),),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def claim_due_order_created_batch(cur: psycopg.Cursor[Any], limit: int = 20) -> list[dict[str, Any]]:
    """Atomically claim multiple due order_created events to inspect for same-plant batch contention."""
    cur.execute(
        """
        WITH next_evs AS (
            SELECT event_id
            FROM scm.order_events
            WHERE status = 'pending'
              AND event_type = 'order_created'
              AND next_attempt_at <= now()
            ORDER BY event_id ASC
            LIMIT %s
            FOR UPDATE SKIP LOCKED
        )
        UPDATE scm.order_events oe
        SET status = 'processing',
            attempts = oe.attempts + 1,
            next_attempt_at = now() + make_interval(secs => %s)
        FROM next_evs
        WHERE oe.event_id = next_evs.event_id
        RETURNING oe.*;
        """,
        (limit, _claim_lease_seconds()),
    )
    rows = [dict(r) for r in cur.fetchall()]
    rows.sort(key=lambda r: int(r["event_id"]))
    return rows


def mark_event_done(event_id: int) -> None:
    """Mark claimed event completed."""
    if is_hybrid():
        get_outbox().mark_done(event_id)
        return
    with get_inv_connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            UPDATE scm.order_events
            SET status = 'done', processed_at = now(), last_error = NULL
            WHERE event_id = %s;
            """,
            (event_id,),
        )


def handle_event_failure(event: dict[str, Any], exc: BaseException, max_attempts: int) -> str:
    """Schedule exponential-backoff retry or permanently fail an event."""
    attempts = int(event.get("attempts") or 1)
    event_id = int(event["event_id"])
    err_txt = str(exc)[:1000]

    non_retryable = isinstance(exc, OrderNotEligibleError) or _is_non_retryable_domo_auth_error(exc)
    if is_hybrid():
        outcome = get_outbox().fail(event, err_txt, max_attempts, non_retryable=bool(non_retryable))
        if outcome == "failed":
            logger.error(
                f"Event {event_id} ({event.get('event_type')}) permanently failed after {attempts} attempt(s): {err_txt}"
            )
        else:
            logger.warning(f"Event {event_id} errored ({err_txt}); retry scheduled (attempt {attempts}/{max_attempts}).")
        return outcome
    if non_retryable or attempts >= max_attempts:
        with get_inv_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                UPDATE scm.order_events
                SET status = 'failed', last_error = %s, processed_at = now()
                WHERE event_id = %s;
                """,
                (err_txt, event_id),
            )
        logger.error(
            f"Event {event_id} ({event.get('event_type')}) permanently failed after {attempts} attempt(s): {err_txt}"
        )
        return "failed"

    backoff_sec = 2 ** min(attempts, 6)
    with get_inv_connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            UPDATE scm.order_events
            SET status = 'pending',
                next_attempt_at = now() + (%s || ' seconds')::interval,
                last_error = %s
            WHERE event_id = %s;
            """,
            (str(backoff_sec), err_txt, event_id),
        )
    if isinstance(exc, NoOrderItemsYetError):
        logger.info(f"Event {event_id} waiting for order items; retrying in {backoff_sec}s (attempt {attempts}/{max_attempts}).")
    else:
        logger.warning(f"Event {event_id} errored ({err_txt}); retrying in {backoff_sec}s (attempt {attempts}/{max_attempts}).")
    return "retry_scheduled"


def return_claimed_unstarted_to_pending(event_ids: Sequence[int]) -> int:
    """On graceful shutdown, revert any claimed-but-unstarted processing events back to pending."""
    if not event_ids:
        return 0
    if is_hybrid():
        return get_outbox().return_unstarted([int(e) for e in event_ids])
    with get_inv_connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            UPDATE scm.order_events
            SET status = 'pending',
                attempts = GREATEST(0, attempts - 1),
                next_attempt_at = now()
            WHERE event_id = ANY(%s)
              AND status = 'processing';
            """,
            (list(event_ids),),
        )
        return cur.rowcount or 0


def write_consumer_heartbeat(extra_details: dict[str, Any] | None = None) -> None:
    """Upsert orchestrator + dispatcher heartbeats and warn if oldest pending event > 5m."""
    if is_hybrid():
        stats_h = get_outbox().pending_stats()
        oldest_h = float(stats_h["oldest_age_s"] or 0.0)
        if stats_h["pending_cnt"] > 0 and oldest_h > 300.0:
            logger.warning(f"Oldest pending outbox event age {oldest_h:.1f}s exceeds 5 minutes (pending={stats_h['pending_cnt']}).")
        details_h = {"pid": os.getpid(), "pending_cnt": int(stats_h["pending_cnt"]), **(extra_details or {})}
        st_h = str(details_h.get("status") or "running")
        for svc_name in ("orchestrator", "dispatcher"):
            get_worker_state_repo().record_heartbeat(svc_name, st_h, details_h)
        notify_pg_progress(None, emit_progress(event="worker_heartbeat", stage="consumer", status=st_h,
                                               meta={"pending_cnt": int(stats_h["pending_cnt"]), **details_h}))
        return
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT COUNT(*) AS pending_cnt,
                   EXTRACT(EPOCH FROM (now() - MIN(created_at))) AS oldest_age_s
            FROM scm.order_events
            WHERE status = 'pending';
            """
        )
        stats = cur.fetchone() or {"pending_cnt": 0, "oldest_age_s": None}
        oldest_s = float(stats["oldest_age_s"]) if stats["oldest_age_s"] is not None else 0.0
        if int(stats["pending_cnt"] or 0) > 0 and oldest_s > 300.0:
            logger.warning(
                f"Oldest pending outbox event age {oldest_s:.1f}s exceeds 5 minutes (pending={stats['pending_cnt']})."
            )
        details = {"pid": os.getpid(), "pending_cnt": int(stats["pending_cnt"] or 0), **(extra_details or {})}
        st_val = str(details.get("status") or "running")
        for svc_name in ("orchestrator", "dispatcher"):
            get_worker_state_repo().record_heartbeat(svc_name, st_val, details, cur=cur)
        hb_ev = emit_progress(
            event="worker_heartbeat",
            stage="consumer",
            status=st_val,
            meta={"pending_cnt": int(stats["pending_cnt"] or 0), **details},
        )
        notify_pg_progress(cur, hb_ev)


def drain_once(
    no_llm: bool = False,
    max_events: int | None = None,
    as_of_date: Any = None,
    stop_event: threading.Event | None = None,
    enable_micro_batch: bool = True,
) -> list[dict[str, Any]]:
    """Drain all currently due pending events (micro-batching same-plant contending order_created events)."""
    settings = get_settings()
    outcomes: list[dict[str, Any]] = []
    try:
        reclaim_expired_claims()
    except Exception as exc:  # noqa: BLE001 - recovery must never stop the consumer
        logger.warning(f"Expired-claim recovery skipped: {exc}")

    # Micro-batch pass for multiple simultaneously pending order_created events when unrestricted
    if enable_micro_batch and (max_events is None or max_events > 1):
        batch_limit = min(20, max_events) if max_events else 20
        if is_hybrid():
            batch_evs = get_outbox().claim_batch("order_created", batch_limit, _claim_lease_seconds())
        else:
            with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                batch_evs = claim_due_order_created_batch(cur, limit=batch_limit)
        if batch_evs:
            from src.orchestrator.batching import process_order_created_batch

            try:
                batch_outcomes = process_order_created_batch(
                    batch_evs,
                    no_llm=no_llm,
                    as_of_date=as_of_date,
                    mark_done_fn=mark_event_done,
                    fail_fn=lambda e, ex: handle_event_failure(e, ex, settings.orch_max_attempts),
                )
                outcomes.extend(batch_outcomes)
            except Exception as exc:  # noqa: BLE001
                for ev in batch_evs:
                    st = handle_event_failure(ev, exc, settings.orch_max_attempts)
                    outcomes.append({"event_id": ev["event_id"], "status": st, "error": str(exc)})

    while not (stop_event and stop_event.is_set()):
        if max_events is not None and len(outcomes) >= max_events:
            break
        next_ev: dict[str, Any] | None = None
        if is_hybrid():
            next_ev = get_outbox().claim_next(_claim_lease_seconds())
        else:
            with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                next_ev = claim_next_event(cur)
        if not next_ev:
            break
        try:
            res = process_claimed_event(next_ev, no_llm=no_llm, as_of_date=as_of_date)
            mark_event_done(int(next_ev["event_id"]))
            outcomes.append({"status": "done", **res})
        except Exception as exc:  # noqa: BLE001
            st = handle_event_failure(next_ev, exc, settings.orch_max_attempts)
            outcomes.append({"event_id": next_ev["event_id"], "status": st, "error": str(exc)})
    return outcomes


def _maybe_collect_batch_window(
    listen_conn: psycopg.Connection[Any],
    stop_check: Any,
    batch_window_s: float,
) -> None:
    """Wait briefly within BATCH_WINDOW_SECONDS only when pending order_created events are fresh."""
    if batch_window_s <= 0:
        return
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT COUNT(*) AS cnt,
                   EXTRACT(EPOCH FROM (now() - MIN(created_at))) AS first_age_s
            FROM scm.order_events
            WHERE status = 'pending' AND event_type = 'order_created' AND next_attempt_at <= now();
            """
        )
        row = cur.fetchone()
    if not row or int(row["cnt"] or 0) == 0:
        return
    # If >=2 order_created events are already queued, no need to wait full window
    if int(row["cnt"]) >= 2:
        return
    age_s = float(row["first_age_s"] or 0.0)
    remaining = max(0.0, batch_window_s - age_s)
    if remaining <= 0:
        return
    deadline = time.monotonic() + min(remaining, batch_window_s)
    while time.monotonic() < deadline and not stop_check():
        # Break early as soon as a 2nd order_created notification arrives
        got = False
        for _n in listen_conn.notifies(timeout=min(0.5, max(0.05, deadline - time.monotonic())), stop_after=1):
            got = True
            break
        if got:
            with get_inv_connection() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM scm.order_events WHERE status='pending' AND event_type='order_created';"
                )
                cnt = int((cur.fetchone() or (0,))[0])
            if cnt >= 2:
                break


def _maybe_collect_batch_window_hybrid(stop_check: Any, batch_window_s: float) -> None:
    """Wait briefly while exactly one fresh order_created event is queued, so same-plant orders can batch together."""
    if batch_window_s <= 0:
        return
    box = get_outbox()
    due = box.due_count("order_created")
    if due == 0 or due >= 2:
        return
    remaining = max(0.0, batch_window_s - float(box.pending_stats()["oldest_age_s"] or 0.0))
    deadline = time.monotonic() + min(remaining, batch_window_s)
    while time.monotonic() < deadline and not stop_check():
        time.sleep(0.2)
        if box.due_count("order_created") >= 2:
            break


def _run_loop_hybrid(
    no_llm: bool, stop_event: threading.Event | None, should_stop: Any, poll_s: float, batch_win: float
) -> None:
    """Redis flavour of the consumer loop: wake on outbox pub/sub messages, poll as a fallback."""
    from src.data.redis_client import get_redis, key
    from src.data.redis_outbox import WAKE_CHANNEL

    processed_total = 0
    last_hb = 0.0
    last_poll = 0.0
    while not should_stop():
        try:
            pubsub = get_redis().pubsub(ignore_subscribe_messages=True)
            pubsub.subscribe(key("outbox", WAKE_CHANNEL))
            try:
                while not should_stop():
                    now_m = time.monotonic()
                    if now_m - last_hb >= 10.0:
                        write_consumer_heartbeat({"processed_total": processed_total})
                        last_hb = now_m
                    woke = pubsub.get_message(timeout=1.0) is not None
                    if woke or now_m - last_poll >= poll_s or last_poll == 0.0:
                        _maybe_collect_batch_window_hybrid(should_stop, batch_win)
                        if not should_stop():
                            outcomes = drain_once(no_llm=no_llm, stop_event=stop_event)
                            processed_total += sum(1 for o in outcomes if o.get("status") == "done")
                        last_poll = time.monotonic()
            finally:
                pubsub.close()
        except Exception as exc:  # noqa: BLE001  # a Redis hiccup must not kill the consumer
            if should_stop():
                break
            logger.warning(f"Redis connection interrupted ({exc}); reconnecting in 2s...")
            time.sleep(2.0)
    write_consumer_heartbeat({"status": "stopped", "processed_total": processed_total})
    logger.info("Order Orchestrator Consumer stopped cleanly.")


def run_orchestrator_loop(
    no_llm: bool = False,
    once: bool = False,
    stop_event: threading.Event | None = None,
    batch_window_seconds: float | None = None,
) -> None:
    """Run unified LISTEN/NOTIFY + fallback polling Order Orchestrator consumer."""
    global _consumer_shutdown
    _consumer_shutdown = False
    settings = get_settings()
    poll_s = float(settings.orch_poll_seconds or settings.dispatch_poll_seconds)
    batch_win = float(settings.batch_window_seconds if batch_window_seconds is None else batch_window_seconds)

    def _should_stop() -> bool:
        return _consumer_shutdown or (stop_event is not None and stop_event.is_set())

    if not once and threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, request_shutdown)
        signal.signal(signal.SIGTERM, request_shutdown)

    logger.info(
        f"Starting Order Orchestrator Consumer (poll={poll_s}s, batch_window={batch_win}s, max_attempts={settings.orch_max_attempts}, no_llm={no_llm})."
    )
    last_hb = 0.0
    processed_total = 0

    if once:
        write_consumer_heartbeat({"mode": "once"})
        drain_once(no_llm=no_llm, stop_event=stop_event)
        return

    if is_hybrid():
        _run_loop_hybrid(no_llm, stop_event, _should_stop, poll_s, batch_win)
        return

    while not _should_stop():
        try:
            with psycopg.connect(_db_url(), autocommit=True, **KEEPALIVE_KWARGS) as listen_conn:
                listen_conn.execute("LISTEN order_events;")
                listen_conn.execute("LISTEN inventory_events;")
                last_poll = 0.0
                while not _should_stop():
                    now_m = time.monotonic()
                    if now_m - last_hb >= 10.0:
                        write_consumer_heartbeat({"processed_total": processed_total})
                        last_hb = now_m

                    if now_m - last_poll >= poll_s or last_poll == 0.0:
                        _maybe_collect_batch_window(listen_conn, _should_stop, batch_win)
                        if not _should_stop():
                            outcomes = drain_once(no_llm=no_llm, stop_event=stop_event)
                            processed_total += sum(1 for o in outcomes if o.get("status") == "done")
                        last_poll = time.monotonic()

                    if _should_stop():
                        break
                    got_notify = False
                    for _n in listen_conn.notifies(timeout=1.0, stop_after=1):
                        got_notify = True
                        break
                    if got_notify and not _should_stop():
                        _maybe_collect_batch_window(listen_conn, _should_stop, batch_win)
                        if not _should_stop():
                            outcomes = drain_once(no_llm=no_llm, stop_event=stop_event)
                            processed_total += sum(1 for o in outcomes if o.get("status") == "done")
                        last_poll = time.monotonic()
        except psycopg.OperationalError as exc:
            if _should_stop():
                break
            logger.warning(f"LISTEN connection interrupted ({exc}); reconnecting in 2s...")
            time.sleep(2.0)

    write_consumer_heartbeat({"status": "stopped", "processed_total": processed_total})
    logger.info("Order Orchestrator Consumer stopped cleanly.")
