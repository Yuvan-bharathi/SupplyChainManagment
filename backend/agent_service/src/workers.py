"""Background agent jobs (webhooks, comms drafter, risk monitor, supplier follow-ups).

Each job is isolated: an exception is logged and counted, never propagated into the scheduler,
and every job is idempotent (cursors / dedupe keys), so overlapping or repeated runs are safe.
Jobs are registered on the main service scheduler and can also run standalone:

    python -m src.main workers            # only the agent jobs, long-running
    python -m src.main run-job risk_scan  # one job once (cron / k8s CronJob friendly)
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from src.config import get_settings
from src.logging_setup import setup_logger

logger = setup_logger("workers")


def _webhooks() -> Any:
    from src.platform.webhooks import run_webhook_cycle

    return run_webhook_cycle()


def _comms() -> Any:
    from src.agents.communications.agent import run_comms_cycle

    return run_comms_cycle()


def _risk() -> Any:
    from src.agents.risk.monitor import run_risk_scan

    return run_risk_scan()


def _followups() -> Any:
    from src.agents.suppliers.agent import draft_po_followups

    return draft_po_followups(within_days=7)


# name -> (callable, interval seconds)
def job_table() -> dict[str, tuple[Callable[[], Any], int]]:
    s = get_settings()
    return {
        "webhooks": (_webhooks, 15),
        "comms_drafter": (_comms, 60),
        "risk_scan": (_risk, s.risk_scan_minutes * 60),
        "supplier_followups": (_followups, 24 * 3600),
    }


def run_job(name: str) -> dict[str, Any]:
    table = job_table()
    if name not in table:
        raise ValueError(f"Unknown job '{name}'. Known: {', '.join(sorted(table))}")
    fn, _ = table[name]
    t0 = time.perf_counter()
    try:
        result = fn()
        status = "ok"
    except Exception as exc:  # noqa: BLE001 - jobs must never kill the scheduler
        logger.exception(f"Job {name} failed: {exc}")
        result, status = {"error": type(exc).__name__}, "error"
    out = {"job": name, "status": status, "duration_ms": int((time.perf_counter() - t0) * 1000), "result": result}
    logger.info(f"Job {name} {status} in {out['duration_ms']}ms")
    return out


def register_agent_jobs(scheduler: Any, *, only: list[str] | None = None) -> list[str]:
    """Add the agent jobs to an APScheduler instance (``max_instances=1``, coalesced)."""
    registered = []
    for name, (_, every) in job_table().items():
        if only and name not in only:
            continue
        scheduler.add_job(run_job, "interval", seconds=every, args=[name], id=f"agent_{name}_job",
                          replace_existing=True, max_instances=1, coalesce=True)
        registered.append(name)
    logger.info(f"Registered agent jobs: {registered}")
    return registered
