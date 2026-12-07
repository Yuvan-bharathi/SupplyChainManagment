"""Backward-compatible wrapper delegating to the unified Order Orchestrator consumer.

There is ONE outbox consumer (`src/orchestrator/consumer.py`); this module preserves
existing imports (`src.dispatcher.*`) and `dispatch` CLI entry points without spawning a second consumer.
"""

from __future__ import annotations

import threading

from src.orchestrator.consumer import (
    claim_next_event,
    drain_once,
    extract_affected_materials,
    handle_event_failure,
    mark_event_done,
    materials_shared_with_other_orders,
    process_claimed_event,
    request_shutdown,
    resolve_lock_plant,
    return_claimed_unstarted_to_pending,
    run_orchestrator_loop,
    write_consumer_heartbeat,
)

request_dispatcher_shutdown = request_shutdown
_resolve_lock_plant = resolve_lock_plant
_extract_affected_materials = extract_affected_materials
_materials_shared_with_other_orders = materials_shared_with_other_orders
write_dispatcher_heartbeat = write_consumer_heartbeat


def run_dispatcher_loop(
    no_llm: bool = False,
    once: bool = False,
    stop_event: threading.Event | None = None,
    batch_window_seconds: float = 0.0,
) -> None:
    """Delegate directly to the unified Order Orchestrator event loop."""
    run_orchestrator_loop(
        no_llm=no_llm,
        once=once,
        stop_event=stop_event,
        batch_window_seconds=batch_window_seconds,
    )


__all__ = [
    "claim_next_event",
    "drain_once",
    "handle_event_failure",
    "mark_event_done",
    "process_claimed_event",
    "request_dispatcher_shutdown",
    "return_claimed_unstarted_to_pending",
    "run_dispatcher_loop",
    "write_dispatcher_heartbeat",
]
