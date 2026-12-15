"""Cross-process progress bell on Redis pub/sub (replaces Postgres NOTIFY/LISTEN ``orchestration_progress``).

``publish`` is fire-and-forget and never raises (progress is best-effort, exactly like the Postgres version).
``listen_forever`` blocks, calling ``handle(payload)`` for every message; the caller wraps it in a retry loop.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any

from src.data.redis_client import get_redis, key
from src.logging_setup import setup_logger

logger = setup_logger("redis_progress")

CHANNEL = "progress"


def publish(payload: dict[str, Any]) -> None:
    try:
        get_redis().publish(key(CHANNEL), json.dumps(payload, default=str))
    except Exception as exc:  # noqa: BLE001  # best-effort, never break the caller
        logger.debug(f"progress publish failed: {exc}")


def listen_forever(handle: Callable[[dict[str, Any]], None], stop: threading.Event | None = None) -> None:
    pubsub = get_redis().pubsub(ignore_subscribe_messages=True)
    pubsub.subscribe(key(CHANNEL))
    try:
        while stop is None or not stop.is_set():
            msg = pubsub.get_message(timeout=1.0)
            if not msg or msg.get("type") != "message":
                continue
            try:
                payload = json.loads(msg["data"])
            except (TypeError, ValueError):
                payload = {"raw": msg.get("data")}
            if isinstance(payload, dict) and payload:
                handle(payload)
    finally:
        pubsub.close()
