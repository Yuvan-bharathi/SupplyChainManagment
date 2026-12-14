"""Domain event feed: emit, read (cursor-based), stream (SSE), and the public event-type catalogue.

Events are append-only rows in ``scm.domain_events``. Legacy workflow tables emit automatically via
DB triggers (migration 050); new services call :func:`emit_event` inside their own transaction so the
event commits atomically with the state change (transactional outbox).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import psycopg

from src.data.backend import is_hybrid
from src.platform.db import fetch_all, fetch_one, to_jsonable

# Public, documented catalogue. UI teams subscribe to these names; treat renames as breaking changes.
EVENT_CATALOGUE: dict[str, str] = {
    "order.received": "Orchestration run created for a new/changed order.",
    "order.inventory_check": "Inventory agent is evaluating the order.",
    "order.awaiting_planner_approval": "A reallocation proposal needs a planner decision.",
    "order.needs_planner_attention": "Order needs manual attention (e.g. unmapped product).",
    "order.inventory_resolved": "Stock position resolved; downstream agents next.",
    "order.pending_other_agents": "RFQ / planning / transport agents running.",
    "order.ready_for_review": "Delivery date proposal ready for planner review.",
    "order.provisional": "Delivery date is provisional (low confidence or assumptions).",
    "order.confirmed": "Delivery date confirmed by a planner.",
    "order.rejected": "Delivery date rejected by a planner.",
    "order.failed": "Orchestration failed; see failed_stage.",
    "order.reprocess_requested": "A user requested the agent pipeline to re-run for an order.",
    "proposal.created": "Allocation proposal created (pending approval).",
    "proposal.approved": "Allocation proposal approved and committed.",
    "proposal.rejected": "Allocation proposal rejected.",
    "proposal.expired": "Allocation proposal expired before a decision.",
    "proposal.stale": "Live data changed; proposal must be re-run.",
    "proposal.superseded": "Proposal superseded by a re-run.",
    "date.proposed": "New delivery date proposal created.",
    "date.confirmed": "Delivery date proposal confirmed.",
    "date.rejected": "Delivery date proposal rejected.",
    "date.superseded": "Delivery date proposal superseded.",
    "date.overridden": "Planner confirmed the order with an overridden delivery date.",
    "draft.created": "Customer/supplier email draft awaiting review.",
    "draft.sent": "Draft approved and sent.",
    "draft.rejected": "Draft rejected by reviewer.",
    "quote.created": "Quote drafted from an enquiry.",
    "quote.approved": "Quote approved.",
    "order_change.detected": "Amendment/cancellation detected from email or API.",
    "order_change.applied": "Amendment/cancellation applied.",
    "order_change.rejected": "Amendment/cancellation rejected.",
    "risk.alert_opened": "Risk monitor opened an alert.",
    "risk.alert_resolved": "Risk alert resolved.",
    "risk.alert_acknowledged": "A planner acknowledged a risk alert.",
    "risk.alert_dismissed": "A planner dismissed a risk alert (note required).",
    "supplier.eta_written_back": "An applied supplier ETA was recorded on the purchase order (system of record).",
    "supplier.update_received": "Supplier quote/ETA update parsed from email.",
    "feedback.recorded": "Human feedback captured for agent learning.",
    "document.created": "Document agent generated a new document version (draft, awaiting review).",
    "document.approved": "A reviewer approved a document.",
    "document.rejected": "A reviewer rejected a document (reason recorded).",
    "document.issued": "An approved document was issued (sent or released).",
    "ops.dead_letter_retry": "An admin re-queued a failed outbox event.",
    "ops.dead_letter_skip": "An admin skipped a failed outbox event.",
}


def emit_event(
    cur: psycopg.Cursor[Any] | None,
    *,
    event_type: str,
    entity_type: str,
    entity_id: str,
    order_id: str | None = None,
    plant_id: str | None = None,
    payload: dict[str, Any] | None = None,
    actor: str = "system",
) -> int:
    """Emit inside the caller's transaction (atomic with the state change). Returns event_id.

    In hybrid mode the event goes to the Redis event log and ``cur`` is not used (it may be None)."""
    if is_hybrid():
        from src.data.factory import get_domain_events

        return get_domain_events().emit(
            event_type=event_type, entity_type=entity_type, entity_id=entity_id, order_id=order_id,
            plant_id=plant_id, payload=payload, actor=actor,
        )
    assert cur is not None, "a cursor is required outside hybrid mode"
    cur.execute(
        "SELECT scm.fn_emit_domain_event(%s, %s, %s, %s, %s, %s::jsonb, %s) AS event_id;",
        (
            event_type,
            entity_type,
            entity_id,
            order_id,
            plant_id,
            json.dumps(to_jsonable(payload or {}), default=str),
            actor,
        ),
    )
    row = cur.fetchone()
    if not row:
        return 0
    # Callers pass both tuple cursors and dict_row cursors; read the value either way.
    return int(row["event_id"] if isinstance(row, dict) else row[0])


def matches(event_type: str, patterns: list[str]) -> bool:
    """Match exact names, ``*``, or prefix wildcards such as ``order.*``."""
    for p in patterns or ["*"]:
        if p == "*" or p == event_type or (p.endswith(".*") and event_type.startswith(p[:-1])):
            return True
    return False


def scan_events(
    *,
    after_id: int = 0,
    order_id: str | None = None,
    types: list[str] | None = None,
    limit: int = 100,
) -> tuple[list[dict[str, Any]], int]:
    """Scan up to ``limit`` events after ``after_id``; return (matching rows, highest event_id scanned).

    The scanned cursor advances past non-matching rows too, so type-filtered consumers never stall.
    """
    if is_hybrid():
        from src.data.factory import get_domain_events

        h_rows = [to_jsonable(r) for r in get_domain_events().scan(after_id=after_id, order_id=order_id, limit=limit)]
        h_scanned = max((int(r["event_id"]) for r in h_rows), default=after_id)
        if types:
            h_rows = [r for r in h_rows if matches(r["event_type"], types)]
        return h_rows, h_scanned
    clauses = ["event_id > %s"]
    params: list[Any] = [after_id]
    if order_id:
        clauses.append("order_id = %s")
        params.append(order_id)
    sql = (
        "SELECT event_id, event_type, schema_version, entity_type, entity_id, order_id, plant_id, payload, actor, created_at "
        f"FROM scm.domain_events WHERE {' AND '.join(clauses)} ORDER BY event_id ASC LIMIT %s"
    )
    rows = fetch_all(sql, [*params, limit])
    scanned_to = max((int(r["event_id"]) for r in rows), default=after_id)
    if types:
        rows = [r for r in rows if matches(r["event_type"], types)]
    return rows, scanned_to


def max_event_id() -> int:
    """Highest domain event id (0 when none): where a new subscriber starts from."""
    if is_hybrid():
        from src.data.factory import get_domain_events

        return get_domain_events().max_id()
    row = fetch_one("SELECT COALESCE(MAX(event_id), 0) AS m FROM scm.domain_events;")
    return int(row["m"]) if row else 0


def list_events(
    *,
    after_id: int = 0,
    order_id: str | None = None,
    types: list[str] | None = None,
    limit: int = 100,
) -> tuple[list[dict[str, Any]], int]:
    """Public paged read: returns (rows, next_after_id). Clients pass next_after_id back as ``after``."""
    return scan_events(after_id=after_id, order_id=order_id, types=types, limit=limit)


def format_sse(event_name: str, data: Any, event_id: int | None = None) -> str:
    out = ""
    if event_id is not None:
        out += f"id: {event_id}\n"
    out += f"event: {event_name}\n"
    out += "data: " + json.dumps(to_jsonable(data), default=str) + "\n\n"
    return out


async def stream_events(
    *,
    last_event_id: int,
    order_id: str | None,
    types: list[str] | None,
    poll_seconds: float = 1.0,
    heartbeat_seconds: float = 15.0,
    max_seconds: float | None = None,
) -> AsyncIterator[str]:
    """SSE generator. Resumable via the standard ``Last-Event-ID`` header; emits heartbeats for proxies."""
    cursor = last_event_id
    loop = asyncio.get_running_loop()
    started = loop.time()
    last_beat = started
    yield "retry: 3000\n\n"
    while True:
        rows, scanned_to = await asyncio.to_thread(
            scan_events, after_id=cursor, order_id=order_id, types=types, limit=200
        )
        for row in rows:
            yield format_sse(row["event_type"], row, event_id=int(row["event_id"]))
        cursor = max(cursor, scanned_to)
        now = loop.time()
        if now - last_beat >= heartbeat_seconds:
            last_beat = now
            yield format_sse("heartbeat", {"cursor": cursor})
        if max_seconds is not None and now - started >= max_seconds:
            return
        await asyncio.sleep(poll_seconds)
