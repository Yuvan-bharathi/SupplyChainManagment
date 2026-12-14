"""Shared PostgreSQL connection keepalive and OperationalError retry utilities."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, TypeVar

import psycopg

from src.logging_setup import setup_logger

logger = setup_logger("db_resilience")

T = TypeVar("T")

# TCP keepalive kwargs so pooled/direct Neon connections fail fast & stay alive across NATs.
KEEPALIVE_KWARGS: dict[str, Any] = {
    "keepalives": 1,
    "keepalives_idle": 15,
    "keepalives_interval": 5,
    "keepalives_count": 5,
    "connect_timeout": 20,
}


def _is_retryable_conn_error(exc: BaseException) -> bool:
    if isinstance(exc, psycopg.OperationalError):
        return True
    if isinstance(exc, psycopg.InternalError):
        msg = str(exc).lower()
        return any(tok in msg for tok in ("savepoint", "received 2 results", "closed", "terminat", "connection"))
    return False


def run_with_operror_retry(
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.5,
    op_name: str = "db_unit_of_work",
    reset_fn: Callable[[], None] | None = None,
) -> T:
    """Execute `fn` up to `max_attempts` times, retrying ONLY on transient connection errors."""
    attempts = max(1, int(max_attempts))
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:
            if not _is_retryable_conn_error(exc):
                raise
            if attempt >= attempts:
                logger.error(
                    f"{op_name} failed after {attempt} attempts due to transient DB error: {str(exc)[:300]}"
                )
                raise
            sleep_s = max(0.0, float(base_delay)) * (2 ** (attempt - 1))
            logger.warning(
                f"{op_name} transient DB error on attempt {attempt}/{attempts}; "
                f"resetting pool and retrying in {sleep_s:.2f}s ({str(exc)[:180]})"
            )
            if reset_fn is not None:
                try:
                    reset_fn()
                except Exception as r_exc:  # noqa: BLE001
                    logger.debug(f"Pool reset error ignored during retry: {r_exc}")
            if sleep_s > 0:
                time.sleep(sleep_s)
    raise RuntimeError(f"Unreachable retry loop exit for {op_name}")
