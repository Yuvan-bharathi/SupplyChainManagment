"""Main entry point: APScheduler polling loop, inventory checking CLI, and graceful shutdown."""

import argparse
import asyncio
import json
import os
import signal
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

import psycopg
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from psycopg.rows import dict_row

from src.agent.allocation_agent import run_allocation_scan_and_propose
from src.agent.graph import get_extraction_stats, process_email_message
from src.agent.inventory_agent import run_inventory_check
from src.agent.schemas import InventoryCheckRequest
from src.agents.rfq.agent import run_rfq_agent
from src.agents.rfq.lead_time_model import refresh_supplier_lead_time_stats
from src.agents.rfq.schemas import RFQRequest, ShortfallInput
from src.agents.transport.agent import TransportRequest, plan_transport
from src.agents.transport.stats_model import refresh_transport_stats
from src.config import get_settings
from src.db.resilience import KEEPALIVE_KWARGS
from src.dispatcher import run_dispatcher_loop
from src.engine.inventory_engine import INTAKE_ELIGIBLE_STATUSES, normalize_product_name, parse_date
from src.logging_setup import correlation_id_ctx, setup_logger
from src.mcp_servers.mail_server import list_unread_emails
from src.orchestrator.consumer import run_orchestrator_loop
from src.orchestrator.progress import iter_cli_progress, write_service_heartbeat
from src.services.allocation_approval import (
    approve_proposal,
    expire_stale_proposals,
    get_proposal_detail,
    list_proposals,
    reject_proposal,
    rerun_proposal,
)
from src.services.reservation_cleaner import release_expired_reservations

logger = setup_logger("main_service")
settings = get_settings()

_scheduler: AsyncIOScheduler | None = None
_is_shutting_down = False
_RECENT_INTAKE_ACTIVITY: list[dict[str, Any]] = []
_INTAKE_STATE: dict[str, Any] = {
    "phase": "idle",
    "unread_count": 0,
    "current_uid": None,
    "current_subject": None,
    "current_message_id": None,
    "last_outcome": None,
    "last_order_id": None,
    "last_subject": None,
    "message": "Service starting...",
}


def _publish_intake_state(
    *,
    phase: str,
    status: str = "running",
    message: str | None = None,
    unread_count: int | None = None,
    current_uid: str | None = None,
    current_subject: str | None = None,
    current_message_id: str | None = None,
    last_outcome: str | None = None,
    last_order_id: str | None = None,
    last_subject: str | None = None,
    record_activity: bool = False,
    activity_outcome: str | None = None,
) -> None:
    _INTAKE_STATE["phase"] = phase
    if unread_count is not None:
        _INTAKE_STATE["unread_count"] = unread_count
    _INTAKE_STATE["current_uid"] = current_uid
    _INTAKE_STATE["current_subject"] = current_subject
    _INTAKE_STATE["current_message_id"] = current_message_id
    if last_outcome is not None:
        _INTAKE_STATE["last_outcome"] = last_outcome
    if last_order_id is not None:
        _INTAKE_STATE["last_order_id"] = last_order_id
    if last_subject is not None:
        _INTAKE_STATE["last_subject"] = last_subject
    if message is not None:
        _INTAKE_STATE["message"] = message

    if record_activity:
        _RECENT_INTAKE_ACTIVITY.insert(
            0,
            {
                "ts": datetime.now(UTC).isoformat(),
                "phase": phase,
                "outcome": activity_outcome or last_outcome or phase,
                "uid": current_uid,
                "subject": current_subject or last_subject,
                "order_id": last_order_id,
                "message": message,
            },
        )
        del _RECENT_INTAKE_ACTIVITY[10:]

    details = dict(_INTAKE_STATE)
    details["recent_activity"] = list(_RECENT_INTAKE_ACTIVITY)
    write_service_heartbeat(
        "email_intake",
        status,
        details,
        event_name="intake_stage",
        order_id=last_order_id,
        stage="email_intake",
        message=message,
    )


async def poll_and_process_mailbox() -> int:
    """Check for unread emails and process each through the ReAct agent."""
    if _is_shutting_down:
        return 0

    correlation_id_ctx.set("poller_tick")
    logger.info("Starting mailbox poll iteration", extra={"folder": settings.mail_poll_folder})
    _publish_intake_state(
        phase="polling_mailbox",
        status="running",
        unread_count=0,
        message=f"Polling {settings.mail_poll_folder} for unread PO emails...",
    )

    try:
        # 1. Fetch unread emails
        unreads = list_unread_emails(limit=25)
        if not unreads:
            logger.info("No unread emails found in mailbox")
            _publish_intake_state(
                phase="idle",
                status="running",
                unread_count=0,
                message="Idle — Gmail INBOX checked (0 unread). Next poll in progress.",
            )
            return 0

        logger.info(f"Discovered {len(unreads)} unread emails to process", extra={"count": len(unreads)})
        _publish_intake_state(
            phase="discovered",
            status="running",
            unread_count=len(unreads),
            message=f"Discovered {len(unreads)} unread email(s) in Gmail INBOX.",
            record_activity=True,
            activity_outcome="discovered",
        )
        processed_count = 0

        # 2. Process each email sequentially with isolated error boundaries
        for email_meta in unreads:
            if _is_shutting_down:
                break

            uid = str(email_meta["uid"])
            msg_id = email_meta.get("message_id", f"<uid-{uid}>")
            subject = email_meta.get("subject", "")

            logger.info(
                f"Dispatching email UID {uid} to ReAct agent",
                extra={"message_id": msg_id, "tool_args_summary": subject}
            )
            _publish_intake_state(
                phase="extracting_email",
                status="running",
                unread_count=len(unreads),
                current_uid=uid,
                current_subject=subject,
                current_message_id=msg_id,
                message=f"Reading & extracting email UID {uid}: {subject}",
                record_activity=True,
                activity_outcome="extracting",
            )

            try:
                result = await process_email_message(uid)
                outcome = str(result.get("outcome") or result.get("status") or "completed")
                oid = result.get("order_id")
                logger.info(
                    f"Email UID {uid} processed successfully",
                    extra={
                        "message_id": msg_id,
                        "status": result.get("status"),
                        "outcome": outcome,
                        "order_id": oid,
                    }
                )
                _publish_intake_state(
                    phase="email_processed",
                    status="running",
                    unread_count=max(0, len(unreads) - processed_count - 1),
                    current_uid=uid,
                    current_subject=subject,
                    current_message_id=msg_id,
                    last_outcome=outcome,
                    last_order_id=str(oid) if oid else None,
                    last_subject=subject,
                    message=f"Processed UID {uid} ({outcome}): {oid or subject}",
                    record_activity=True,
                    activity_outcome=outcome,
                )
                processed_count += 1
            except Exception as e:
                logger.exception(
                    f"Uncaught exception while processing email UID {uid}",
                    extra={"message_id": msg_id, "error": str(e)},
                )
                _publish_intake_state(
                    phase="email_error",
                    status="running",
                    current_uid=uid,
                    current_subject=subject,
                    current_message_id=msg_id,
                    last_outcome="error",
                    last_subject=subject,
                    message=f"Error processing UID {uid}: {str(e)[:120]}",
                    record_activity=True,
                    activity_outcome="error",
                )

        _publish_intake_state(
            phase="idle",
            status="running",
            unread_count=0,
            message=f"Idle — finished {processed_count} email(s). Waiting for next Gmail poll.",
        )
        return processed_count

    except Exception as e:
        logger.exception(
            "Failed during mailbox polling iteration",
            extra={"error": str(e)},
        )
        _publish_intake_state(
            phase="poll_error",
            status="running",
            message=f"Mailbox poll error: {str(e)[:120]}",
        )
        return 0


def handle_shutdown(signum, frame):
    """Handle termination signals gracefully."""
    global _is_shutting_down
    logger.info(f"Shutdown signal received ({signum}). Gracefully stopping service...")
    _is_shutting_down = True
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)


def backfill_intake_events(dry_run: bool = False) -> list[dict[str, object]]:
    """Backfill order_created events for eligible non-legacy intake orders with no check run."""
    from src.data.backend import is_hybrid

    if is_hybrid():
        from src.data import intake_admin_hybrid

        return intake_admin_hybrid.backfill_intake_events(INTAKE_ELIGIBLE_STATUSES, dry_run)
    db_url = (
        os.getenv("ADMIN_DATABASE_URL")
        or os.getenv("OWNER_DATABASE_URL")
        or settings.effective_inventory_db_url
    )
    from src.data.m360_guard import assert_not_protected

    assert_not_protected(db_url, "the intake backfill", settings.manufacturing_database_url)
    with psycopg.connect(db_url, **KEEPALIVE_KWARGS) as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT co.id,
                   COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) AS order_id,
                   co.customer_po_no,
                   co.client_name,
                   co.status,
                   co.plant_id,
                   co.created_at
            FROM public.customer_orders co
            WHERE co.email_message_id IS NOT NULL
              AND co.status = ANY(%s)
              AND NOT EXISTS (
                  SELECT 1 FROM scm.legacy_test_orders l
                  WHERE l.intake_id = co.id
                     OR l.order_id = COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0'))
              )
              AND NOT EXISTS (
                  SELECT 1 FROM scm.inventory_check_runs ir
                  WHERE ir.order_id = COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0'))
                     OR (co.customer_po_no IS NOT NULL AND ir.order_id = co.customer_po_no)
              )
            ORDER BY co.id ASC;
            """,
            (list(INTAKE_ELIGIBLE_STATUSES),),
        )
        candidates = [dict(r) for r in cur.fetchall()]

        if not dry_run and candidates:
            with conn.transaction():
                for c in candidates:
                    dedupe = f"order_created:{c['order_id']}"
                    cur.execute(
                        "SELECT scm.fn_enqueue_order_event('order_created', %s, 'intake', NULL, %s, %s);",
                        (c["order_id"], c["plant_id"], dedupe),
                    )
        return candidates


def map_product_alias_and_requeue(
    *,
    product_id: str,
    sku: str | None = None,
    name: str | None = None,
    customer_id: str | None = None,
    resolved_by: str = "planner",
) -> dict[str, Any]:
    """Create an exact product alias in scm.product_aliases, resolve queue items, and enqueue order_amended events."""
    clean_pid = product_id.strip()
    clean_sku = sku.strip().upper() if sku and sku.strip() else None
    clean_name_norm = normalize_product_name(name) if name and name.strip() else None
    clean_cust = customer_id.strip() if customer_id and customer_id.strip() else None
    if not clean_sku and not clean_name_norm:
        raise ValueError("Provide at least one of --sku or --name to create a product alias.")

    alias_id = f"ALIAS-{uuid.uuid4().hex[:10].upper()}"
    requeued_orders: list[str] = []
    from src.data.backend import is_hybrid

    if is_hybrid():
        from src.data import intake_admin_hybrid

        return intake_admin_hybrid.map_product_alias(
            alias_id=alias_id, product_id=clean_pid, sku=clean_sku, name_norm=clean_name_norm, customer_id=clean_cust,
            resolved_by=resolved_by, normalize=normalize_product_name)

    with psycopg.connect(settings.effective_inventory_db_url, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT product_id FROM scm.products WHERE product_id = %s;", (clean_pid,))
        if not cur.fetchone():
            raise ValueError(f"Unknown catalogue product_id '{clean_pid}' in scm.products.")

        cur.execute(
            """
            INSERT INTO scm.product_aliases (
                alias_id, customer_id, alias_sku, alias_name_norm, product_id, created_by, is_synthetic
            )
            VALUES (%s, %s, %s, %s, %s, %s, FALSE)
            RETURNING alias_id;
            """,
            (alias_id, clean_cust, clean_sku, clean_name_norm, clean_pid, resolved_by),
        )

        # Build customer_id <-> normalized customer name equivalents from scm.customers if scoped
        cust_equivalents: set[str] = set()
        if clean_cust:
            cust_equivalents.add(clean_cust.upper())
            cust_equivalents.add(normalize_product_name(clean_cust))
            cur.execute("SELECT customer_id, name FROM scm.customers;")
            for cr in cur.fetchall():
                cid_u = str(cr["customer_id"]).strip().upper()
                cname_n = normalize_product_name(cr["name"])
                if clean_cust.upper() == cid_u or normalize_product_name(clean_cust) == cname_n:
                    cust_equivalents.add(cid_u)
                    if cname_n:
                        cust_equivalents.add(cname_n)

        # Resolve matching open rows in scm.unmapped_product_queue
        cur.execute(
            """
            SELECT q.order_id, q.item_id, q.sku, q.product_text,
                   co.customer_id AS ord_cust_id, co.client_name AS ord_client_name
            FROM scm.unmapped_product_queue q
            LEFT JOIN public.customer_orders co
              ON COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) = q.order_id
            WHERE q.status = 'open'
            ORDER BY q.created_at ASC
            FOR UPDATE OF q;
            """
        )
        matched_rows: list[tuple[str, str]] = []
        for qr in cur.fetchall():
            if clean_cust:
                ocid = (qr.get("ord_cust_id") or "").strip().upper()
                oname = normalize_product_name(qr.get("ord_client_name"))
                if ocid not in cust_equivalents and oname not in cust_equivalents:
                    continue
            sku_hit = clean_sku is not None and (qr.get("sku") or "").strip().upper() == clean_sku
            name_hit = clean_name_norm is not None and normalize_product_name(qr.get("product_text")) == clean_name_norm
            if sku_hit or name_hit:
                matched_rows.append((qr["order_id"], qr["item_id"]))

        affected_oids = sorted({oid for oid, _ in matched_rows})
        for oid, iid in matched_rows:
            cur.execute(
                """
                UPDATE scm.unmapped_product_queue
                SET status = 'mapped', resolved_by = %s, resolved_at = now()
                WHERE order_id = %s AND item_id = %s;
                """,
                (resolved_by, oid, iid),
            )

        for oid in affected_oids:
            dedupe = f"order_amended:{oid}:map:{alias_id}"
            cur.execute(
                "SELECT scm.fn_enqueue_order_event('order_amended', %s, 'intake', NULL, NULL, %s);",
                (oid, dedupe),
            )
            requeued_orders.append(oid)

    return {
        "alias_id": alias_id,
        "product_id": clean_pid,
        "customer_id": clean_cust,
        "alias_sku": clean_sku,
        "alias_name_norm": clean_name_norm,
        "resolved_items_count": len(matched_rows),
        "requeued_orders": requeued_orders,
    }


def run_cli_check(args: argparse.Namespace) -> None:
    """Execute Inventory Agent check CLI command and output structured JSON to stdout."""
    clean_order = args.order_id.strip()
    source = args.source.strip().lower()
    plant = args.plant.strip().upper() if args.plant else None
    req_id = f"REQ-CLI-{uuid.uuid4().hex[:12].upper()}"

    request = InventoryCheckRequest(
        request_id=req_id,
        order_id=clean_order,
        source=source,
        plant_id=plant,
        dry_run=args.dry_run,
        no_llm=args.no_llm,
    )

    try:
        result = run_inventory_check(request, no_llm=args.no_llm, force=bool(getattr(args, "force", False)))
        # Output clean JSON to stdout as required by the orchestrator contract
        sys.stdout.write(json.dumps(result.model_dump(), indent=2) + "\n")
        sys.stdout.flush()
    except Exception as e:
        logger.exception("Inventory check CLI failed")
        err_out = {
            "request_id": req_id,
            "order_id": clean_order,
            "status": "error",
            "error": str(e),
        }
        sys.stdout.write(json.dumps(err_out, indent=2) + "\n")
        sys.stdout.flush()
        sys.exit(1)


def require_inventory_db_configured() -> str:
    """Validate INVENTORY_DATABASE_URL at startup and exit cleanly with an actionable message if missing."""
    try:
        return get_settings().effective_inventory_db_url
    except ValueError as exc:
        msg = (
            f"[STARTUP ERROR] {exc}\n"
            "Configure INVENTORY_DATABASE_URL in .env or the environment using .env.example before starting services."
        )
        logger.error(msg)
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()
        raise SystemExit(2) from exc


async def main():
    global _scheduler
    parser = argparse.ArgumentParser(description="Manufacturing Multi-Agent System Service")
    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")

    # Inventory check command: python -m src.main check ...
    check_parser = subparsers.add_parser("check", help="Run Inventory Agent evaluation on an order")
    check_parser.add_argument("--order-id", required=True, help="Order identifier (e.g. SO-000883)")
    check_parser.add_argument(
        "--source",
        choices=["dataset", "intake"],
        default="dataset",
        help="Order source table: dataset (scm.customer_orders) or intake (email orders)"
    )
    check_parser.add_argument(
        "--plant",
        choices=["P01", "P02"],
        default=None,
        help="Target plant override (Chennai P01, Noida P02). Defaults to order.plant_id or DEFAULT_PLANT_ID."
    )
    check_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute availability without committing reservations to DB"
    )
    check_parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Bypass LLM and execute deterministic tools"
    )
    check_parser.add_argument(
        "--force",
        action="store_true",
        help="CLI-only explicit override to bypass status eligibility gate (logged)"
    )

    # Order Orchestrator & Outbox Dispatcher subcommands
    orch_p = subparsers.add_parser("orchestrate", help="Run unified Order Orchestrator outbox consumer (LISTEN + poll)")
    orch_p.add_argument("--no-llm", action="store_true", help="Run orchestration & allocation in deterministic mode")
    orch_p.add_argument("--once", action="store_true", help="Drain due pending events once and exit")
    orch_p.add_argument("--batch-window", type=float, default=None, help="Override BATCH_WINDOW_SECONDS")

    disp_p = subparsers.add_parser("dispatch", help="Run event-driven outbox dispatcher (alias for unified consumer)")
    disp_p.add_argument("--no-llm", action="store_true", help="Run allocation in deterministic mode")
    disp_p.add_argument("--once", action="store_true", help="Drain pending events once and exit")

    bf_p = subparsers.add_parser("backfill-events", help="Enqueue order_created events for unchecked extracted/approved intake orders")
    bf_p.add_argument("--dry-run", action="store_true", help="List eligible orders without inserting events")

    # Allocation v3 CLI subcommands
    scan_p = subparsers.add_parser("alloc-scan", help="Detect scarce material conflicts and propose allocations")
    scan_p.add_argument("--plant", choices=["P01", "P02"], default="P01")
    scan_p.add_argument("--material-id", default=None)
    scan_p.add_argument("--order-id", default=None)
    scan_p.add_argument("--as-of", default=None)
    scan_p.add_argument("--trigger", default="manual_scan")
    scan_p.add_argument("--no-llm", action="store_true")

    props_p = subparsers.add_parser("alloc-proposals", help="List allocation proposals")
    props_p.add_argument("--status", default="pending_approval")

    show_p = subparsers.add_parser("alloc-show", help="Show detailed allocation proposal")
    show_p.add_argument("--proposal-id", required=True)

    appr_p = subparsers.add_parser("alloc-approve", help="Approve an allocation proposal option")
    appr_p.add_argument("--proposal-id", required=True)
    appr_p.add_argument("--option", required=True)
    appr_p.add_argument("--decided-by", required=True)
    appr_p.add_argument("--note", default="")
    appr_p.add_argument("--confirm", action="append", default=[])
    appr_p.add_argument("--as-of", default=None)

    rej_p = subparsers.add_parser("alloc-reject", help="Reject an allocation proposal")
    rej_p.add_argument("--proposal-id", required=True)
    rej_p.add_argument("--decided-by", required=True)
    rej_p.add_argument("--note", default="")

    rerun_p = subparsers.add_parser("alloc-rerun", help="Supersede and rerun allocation proposal")
    rerun_p.add_argument("--proposal-id", required=True)
    rerun_p.add_argument("--as-of", default=None)
    rerun_p.add_argument("--no-llm", action="store_true")

    map_p = subparsers.add_parser("map-product", help="Add exact product alias, resolve queue items, and enqueue order_amended")
    map_p.add_argument("--sku", default=None, help="Alias SKU string")
    map_p.add_argument("--name", default=None, help="Alias product text (normalized case/spacing/punctuation)")
    map_p.add_argument("--product", required=True, help="Target scm.products.product_id (e.g. PRD-001)")
    map_p.add_argument("--customer", default=None, help="Optional customer_id or client_name scope")
    map_p.add_argument("--by", default="planner", help="Reviewer name/id for audit")

    rfq_p = subparsers.add_parser("rfq-recommend", help="Run RFQ supplier selection for a material shortfall")
    rfq_p.add_argument("--order-id", required=True)
    rfq_p.add_argument("--lot-id", required=True)
    rfq_p.add_argument("--plant", choices=["P01", "P02"], default="P01")
    rfq_p.add_argument("--material-id", required=True)
    rfq_p.add_argument("--qty", type=float, required=True)
    rfq_p.add_argument("--need-by", required=True)
    rfq_p.add_argument("--mode", choices=["agentic", "deterministic"], default=None)

    tr_p = subparsers.add_parser("transport-estimate", help="Compute transport transit estimate or dispatch/delivery plan")
    tr_p.add_argument("--order-id", required=True)
    tr_p.add_argument("--lot-id", required=True)
    tr_p.add_argument("--origin", default="P01")
    tr_p.add_argument("--destination", default=None)
    tr_p.add_argument("--ready-to-ship", default=None)
    tr_p.add_argument("--qty", type=float, default=1.0)
    tr_p.add_argument("--mode", choices=["estimate", "plan"], default="plan")

    subparsers.add_parser("refresh-stats", help="Refresh supplier lead-time and transport historical stats tables")

    stream_p = subparsers.add_parser("stream-order", help="Stream live agent/orchestrator progress & worker status for UAT")
    stream_p.add_argument("--order-id", default=None, help="Optional order_id to watch (omit to stream all active runs)")
    stream_p.add_argument("--poll-seconds", type=float, default=1.5, help="Refresh/heartbeat interval in seconds")
    stream_p.add_argument("--until-done", action="store_true", help="Exit automatically once target order reaches a terminal state")

    wk_p = subparsers.add_parser("workers", help="Run only the background agent jobs (webhooks, comms, risk, follow-ups)")
    wk_p.add_argument("--only", action="append", default=None, help="Restrict to job name(s); repeatable")
    job_p = subparsers.add_parser("run-job", help="Run one background agent job once and print the result")
    job_p.add_argument("name", help="webhooks | comms_drafter | risk_scan | supplier_followups")

    # General poller arguments (backward compatibility for `python -m src.main [--once]`)
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single email poll iteration and exit immediately"
    )

    args = parser.parse_args()

    require_inventory_db_configured()

    if args.subcommand == "check":
        run_cli_check(args)
        return
    if args.subcommand == "orchestrate":
        run_orchestrator_loop(
            no_llm=args.no_llm,
            once=args.once,
            batch_window_seconds=args.batch_window,
        )
        return
    if args.subcommand == "dispatch":
        run_dispatcher_loop(no_llm=args.no_llm, once=args.once)
        return
    if args.subcommand == "backfill-events":
        rows = backfill_intake_events(dry_run=args.dry_run)
        out_obj = {"dry_run": bool(args.dry_run), "eligible_count": len(rows), "orders": rows}
        sys.stdout.write(json.dumps(out_obj, indent=2, default=str) + "\n")
        return
    if args.subcommand == "alloc-scan":
        res = run_allocation_scan_and_propose(
            plant_id=args.plant,
            as_of_date=parse_date(args.as_of) if args.as_of else None,
            trigger=args.trigger,
            material_filter=args.material_id,
            order_filter=args.order_id,
            no_llm=args.no_llm,
        )
        sys.stdout.write(json.dumps(res, indent=2, default=str) + "\n")
        return
    if args.subcommand == "alloc-proposals":
        status_arg = None if args.status.lower() == "all" else args.status
        sys.stdout.write(json.dumps(list_proposals(status_filter=status_arg), indent=2, default=str) + "\n")
        return
    if args.subcommand == "alloc-show":
        sys.stdout.write(json.dumps(get_proposal_detail(args.proposal_id), indent=2, default=str) + "\n")
        return
    if args.subcommand == "alloc-approve":
        res = approve_proposal(
            proposal_id=args.proposal_id,
            option_id=args.option,
            decided_by=args.decided_by,
            note=args.note,
            confirmations=args.confirm,
            as_of_date=parse_date(args.as_of) if args.as_of else None,
        )
        sys.stdout.write(json.dumps(res, indent=2, default=str) + "\n")
        return
    if args.subcommand == "alloc-reject":
        res = reject_proposal(proposal_id=args.proposal_id, decided_by=args.decided_by, note=args.note)
        sys.stdout.write(json.dumps(res, indent=2, default=str) + "\n")
        return
    if args.subcommand == "alloc-rerun":
        res = rerun_proposal(
            proposal_id=args.proposal_id,
            as_of_date=parse_date(args.as_of) if args.as_of else None,
            no_llm=args.no_llm,
        )
        sys.stdout.write(json.dumps(res, indent=2, default=str) + "\n")
        return
    if args.subcommand == "map-product":
        res = map_product_alias_and_requeue(
            product_id=args.product,
            sku=args.sku,
            name=args.name,
            customer_id=args.customer,
            resolved_by=args.by,
        )
        sys.stdout.write(json.dumps(res, indent=2, default=str) + "\n")
        return
    if args.subcommand == "rfq-recommend":
        req = RFQRequest(
            request_id=f"REQ-CLI-RFQ-{uuid.uuid4().hex[:10].upper()}",
            order_id=args.order_id,
            lot_id=args.lot_id,
            plant_id=args.plant,
            shortfalls=[ShortfallInput(material_id=args.material_id, short_qty=args.qty, uom="PC", need_by_date=args.need_by)],
            mode=args.mode,
        )
        sys.stdout.write(json.dumps(run_rfq_agent(req).model_dump(), indent=2, default=str) + "\n")
        return
    if args.subcommand == "transport-estimate":
        treq = TransportRequest(
            request_id=f"REQ-CLI-TR-{uuid.uuid4().hex[:10].upper()}",
            order_id=args.order_id,
            lot_id=args.lot_id,
            origin=args.origin,
            destination=args.destination,
            ready_to_ship_date=args.ready_to_ship,
            qty=args.qty,
            mode=args.mode,
        )
        sys.stdout.write(json.dumps(plan_transport(treq).model_dump(), indent=2, default=str) + "\n")
        return
    if args.subcommand == "refresh-stats":
        lt_c = refresh_supplier_lead_time_stats()
        tr_c = refresh_transport_stats()
        sys.stdout.write(json.dumps({"supplier_lead_time_stats": lt_c, "transport_stats": tr_c}, indent=2) + "\n")
        return
    if args.subcommand == "run-job":
        from src.workers import run_job

        out = run_job(args.name)
        sys.stdout.write(json.dumps(out, indent=2, default=str) + "\n")
        if out["status"] != "ok":
            sys.exit(1)
        return
    if args.subcommand == "workers":
        from src.workers import register_agent_jobs

        signal.signal(signal.SIGINT, handle_shutdown)
        signal.signal(signal.SIGTERM, handle_shutdown)
        _scheduler = AsyncIOScheduler()
        register_agent_jobs(_scheduler, only=args.only)
        _scheduler.start()
        while not _is_shutting_down:
            await asyncio.sleep(1)
        return
    if args.subcommand == "stream-order":
        for ev_name, payload in iter_cli_progress(
            order_id=args.order_id,
            poll_seconds=args.poll_seconds,
            stop_on_terminal=bool(args.until_done and args.order_id),
        ):
            ts = str(payload.get("ts") or "")[11:19]
            if ev_name == "live":
                sys.stdout.write(
                    f"[{ts}] LIVE {payload.get('event')} order={payload.get('order_id')} "
                    f"stage={payload.get('stage')} status={payload.get('status')} "
                    f"dur={payload.get('duration_ms')}ms {payload.get('message') or ''}\n"
                )
            elif ev_name == "heartbeat":
                w = payload.get("worker") or {}
                sys.stdout.write(
                    f"[{ts}] HEARTBEAT alive={w.get('alive')} status={w.get('status')} "
                    f"hb_age={w.get('heartbeat_age_s')}s pending={w.get('pending_events')} proc={w.get('processing_events')} "
                    f"focus={payload.get('focus_order_id')}\n"
                )
            else:
                w = payload.get("worker") or {}
                fr = payload.get("focus_run") or {}
                steps_txt = " | ".join(f"{s['step']}={s['status']}" for s in (payload.get("pipeline_steps") or []))
                sys.stdout.write(
                    f"[{ts}] {ev_name.upper()} alive={w.get('alive')} order={payload.get('focus_order_id')} "
                    f"state={fr.get('state')} | {steps_txt}\n"
                )
                if ev_name == "done":
                    dp = payload.get("date_proposal")
                    if dp:
                        sys.stdout.write(json.dumps(dp, indent=2, default=str) + "\n")
            sys.stdout.flush()
        return

    # Default mode: Email Order Intake Poller Service
    signal.signal(signal.SIGINT, handle_shutdown)
    signal.signal(signal.SIGTERM, handle_shutdown)

    logger.info(
        "Starting Email Order Intake Poller & Reservation Service",
        extra={
            "poll_interval": settings.poll_interval_seconds,
            "mail_server": settings.mail_server_type,
            "model": settings.domo_model_id or "domo-default"
        }
    )

    if args.once:
        logger.info("Executing single poll pass (--once specified)")
        count = await poll_and_process_mailbox()
        stats = get_extraction_stats()
        print(f"\n[EXTRACTION SUMMARY] Processed {count} emails | LLM: {stats['llm']} | Fallback: {stats['fallback']}")
        return

    # APScheduler loop: Email poller + Hourly reservation cleanup
    _scheduler = AsyncIOScheduler()
    _scheduler.add_job(
        poll_and_process_mailbox,
        "interval",
        seconds=settings.poll_interval_seconds,
        id="mailbox_poller_job",
        replace_existing=True,
        max_instances=1,
        next_run_time=datetime.now(UTC),
    )
    _scheduler.add_job(
        release_expired_reservations,
        "interval",
        hours=1,
        id="reservation_cleaner_job",
        replace_existing=True,
        max_instances=1
    )
    _scheduler.add_job(
        expire_stale_proposals,
        "interval",
        minutes=15,
        id="proposal_ttl_cleaner_job",
        replace_existing=True,
        max_instances=1
    )
    _scheduler.add_job(
        refresh_supplier_lead_time_stats,
        "interval",
        hours=24,
        id="rfq_lead_time_stats_daily_job",
        replace_existing=True,
        max_instances=1
    )
    _scheduler.add_job(
        refresh_transport_stats,
        "interval",
        hours=24,
        id="transport_stats_daily_job",
        replace_existing=True,
        max_instances=1
    )
    if settings.conflict_scan_enabled:
        _scheduler.add_job(
            run_allocation_scan_and_propose,
            "interval",
            minutes=settings.conflict_scan_minutes,
            kwargs={"trigger": "scheduled_scan"},
            id="allocation_conflict_scan_job",
            replace_existing=True,
            max_instances=1
        )
    else:
        logger.info("Periodic allocation_conflict_scan_job is disabled (CONFLICT_SCAN_ENABLED=false).")

    if settings.agent_jobs_in_poller:
        from src.workers import register_agent_jobs

        register_agent_jobs(_scheduler)

    _scheduler.start()
    logger.info("Scheduler started with mail polling and hourly reservation cleanup.")

    # Keep alive until shutdown
    while not _is_shutting_down:
        await asyncio.sleep(1)

    logger.info("Service stopped cleanly.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except SystemExit:
        raise
    except KeyboardInterrupt:
        pass
