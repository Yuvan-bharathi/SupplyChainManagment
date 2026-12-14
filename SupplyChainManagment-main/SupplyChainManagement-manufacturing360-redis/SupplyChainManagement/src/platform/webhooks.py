"""Outbound webhook fan-out from ``scm.domain_events`` with HMAC signatures and retry/backoff.

Delivery contract (document for receivers):
- ``POST <target_url>`` with JSON body = the domain event row.
- Headers: ``X-SCM-Event``, ``X-SCM-Event-Id``, ``X-SCM-Delivery-Id``, ``X-SCM-Timestamp``,
  ``X-SCM-Signature: sha256=<hex(HMAC_SHA256(secret, f"{timestamp}.{body}"))>``.
- Receivers must verify the signature, reject timestamps older than 5 minutes, and de-duplicate on
  ``X-SCM-Event-Id`` (delivery is at-least-once).
- Any 2xx = delivered. Other responses/timeouts retry with exponential backoff (30s .. 1h) up to
  ``WEBHOOK_MAX_ATTEMPTS``, then the delivery becomes ``dead`` and is visible in the ops dead-letter API.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta
from typing import Any

import httpx
from psycopg.rows import dict_row

from src.config import get_settings
from src.data.backend import is_hybrid
from src.logging_setup import setup_logger
from src.platform.db import connection, to_jsonable
from src.platform.events import matches

logger = setup_logger("webhooks")


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode("utf-8"), timestamp.encode("utf-8") + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def verify_signature(secret: str, timestamp: str, body: bytes, signature: str, *, tolerance_s: int = 300) -> bool:
    """Reference verifier for receivers (also used in tests)."""
    try:
        if abs(time.time() - int(timestamp)) > tolerance_s:
            return False
    except ValueError:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


def backoff_seconds(attempt: int) -> int:
    """30s, 60s, 2m, 4m, ... capped at 1h."""
    return int(min(3600, 30 * (2 ** max(0, attempt - 1))))


def enqueue_new_deliveries(batch: int = 500) -> int:
    """Advance each active subscription's cursor and create pending delivery rows for matching events."""
    if is_hybrid():
        from src.data import webhooks_hybrid

        return webhooks_hybrid.enqueue_new_deliveries(batch)
    created = 0
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT subscription_id, event_types, last_event_id FROM scm.webhook_subscriptions "
            "WHERE is_active ORDER BY subscription_id FOR UPDATE SKIP LOCKED;"
        )
        subs = cur.fetchall()
        for sub in subs:
            cur.execute(
                "SELECT event_id, event_type FROM scm.domain_events WHERE event_id > %s ORDER BY event_id LIMIT %s;",
                (sub["last_event_id"], batch),
            )
            events = cur.fetchall()
            if not events:
                continue
            patterns = sub["event_types"] if isinstance(sub["event_types"], list) else json.loads(sub["event_types"])
            for ev in events:
                if matches(ev["event_type"], patterns):
                    cur.execute(
                        "INSERT INTO scm.webhook_deliveries (subscription_id, event_id) VALUES (%s, %s) "
                        "ON CONFLICT (subscription_id, event_id) DO NOTHING;",
                        (sub["subscription_id"], ev["event_id"]),
                    )
                    created += cur.rowcount
            cur.execute(
                "UPDATE scm.webhook_subscriptions SET last_event_id=%s, updated_at=now() WHERE subscription_id=%s;",
                (events[-1]["event_id"], sub["subscription_id"]),
            )
    return created


def _claim_due(limit: int) -> list[dict[str, Any]]:
    if is_hybrid():
        from src.data import webhooks_hybrid

        return webhooks_hybrid.claim_due(limit)
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT d.delivery_id, d.attempts, s.subscription_id, s.target_url, e.*
            FROM scm.webhook_deliveries d
            JOIN scm.webhook_subscriptions s ON s.subscription_id = d.subscription_id AND s.is_active
            JOIN scm.domain_events e ON e.event_id = d.event_id
            WHERE d.status IN ('pending', 'failed') AND d.next_attempt_at <= now()
            ORDER BY d.next_attempt_at
            LIMIT %s
            FOR UPDATE OF d SKIP LOCKED;
            """,
            (limit,),
        )
        rows = [dict(r) for r in cur.fetchall()]
        # Lease: push next_attempt_at forward so concurrent workers skip these rows while we deliver.
        for r in rows:
            cur.execute(
                "UPDATE scm.webhook_deliveries SET next_attempt_at = now() + interval '5 minutes' WHERE delivery_id=%s;",
                (r["delivery_id"],),
            )
        return rows


def _record_result(delivery_id: int, attempts: int, ok: bool, status_code: int | None, error: str | None) -> None:
    s = get_settings()
    if is_hybrid():
        from src.data import webhooks_hybrid

        webhooks_hybrid.record_result(delivery_id, attempts, ok, status_code, error, s.webhook_max_attempts,
                                      backoff_seconds(attempts))
        return
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        if ok:
            cur.execute(
                "UPDATE scm.webhook_deliveries SET status='delivered', attempts=%s, last_status_code=%s, "
                "last_error=NULL, delivered_at=now() WHERE delivery_id=%s;",
                (attempts, status_code, delivery_id),
            )
        elif attempts >= s.webhook_max_attempts:
            cur.execute(
                "UPDATE scm.webhook_deliveries SET status='dead', attempts=%s, last_status_code=%s, last_error=%s "
                "WHERE delivery_id=%s;",
                (attempts, status_code, (error or "")[:1000], delivery_id),
            )
        else:
            cur.execute(
                "UPDATE scm.webhook_deliveries SET status='failed', attempts=%s, last_status_code=%s, last_error=%s, "
                "next_attempt_at = now() + %s WHERE delivery_id=%s;",
                (attempts, status_code, (error or "")[:1000], timedelta(seconds=backoff_seconds(attempts)), delivery_id),
            )


def deliver_due(limit: int = 50, client: httpx.Client | None = None) -> dict[str, int]:
    """Deliver due webhooks once. Returns counts by outcome."""
    s = get_settings()
    secret = s.webhook_signing_secret.get_secret_value()
    if not secret:
        logger.warning("WEBHOOK_SIGNING_SECRET is not set; webhook delivery is paused.")
        return {"delivered": 0, "failed": 0, "skipped": 0}
    rows = _claim_due(limit)
    stats = {"delivered": 0, "failed": 0, "skipped": 0}
    own_client = client is None
    http = client or httpx.Client(timeout=s.webhook_timeout_seconds, follow_redirects=False)
    try:
        for r in rows:
            event = {
                k: r[k]
                for k in ("event_id", "event_type", "schema_version", "entity_type", "entity_id", "order_id", "plant_id", "payload", "actor", "created_at")
            }
            body = json.dumps(to_jsonable(event), default=str, separators=(",", ":")).encode("utf-8")
            ts = str(int(time.time()))
            headers = {
                "Content-Type": "application/json",
                "User-Agent": "scm-agent-webhooks/1.0",
                "X-SCM-Event": str(r["event_type"]),
                "X-SCM-Event-Id": str(r["event_id"]),
                "X-SCM-Delivery-Id": str(r["delivery_id"]),
                "X-SCM-Timestamp": ts,
                "X-SCM-Signature": sign(secret, ts, body),
            }
            attempts = int(r["attempts"]) + 1
            try:
                resp = http.post(str(r["target_url"]), content=body, headers=headers)
                ok = 200 <= resp.status_code < 300
                _record_result(int(r["delivery_id"]), attempts, ok, resp.status_code, None if ok else resp.text[:500])
            except httpx.HTTPError as exc:
                ok = False
                _record_result(int(r["delivery_id"]), attempts, False, None, f"{type(exc).__name__}: {exc}")
            stats["delivered" if ok else "failed"] += 1
    finally:
        if own_client:
            http.close()
    return stats


def run_webhook_cycle() -> dict[str, int]:
    created = enqueue_new_deliveries()
    out = deliver_due()
    out["enqueued"] = created
    return out
