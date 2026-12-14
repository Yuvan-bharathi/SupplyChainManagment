"""Webhook subscriptions and deliveries on Redis (replaces ``scm.webhook_subscriptions`` / ``scm.webhook_deliveries``).

Layout under REDIS_KEY_PREFIX:
- ``webhook:sub:<id>``           JSON subscription; ``webhook:subs`` sorted set by creation time
- ``webhook:dlv:seq``            delivery id counter
- ``webhook:dlv:<id>``           JSON delivery {delivery_id, subscription_id, event_id, status, attempts, ...}
- ``webhook:dlv:pair``           set of "<subscription_id>|<event_id>" (the old UNIQUE constraint)
- ``webhook:dlv:due``            sorted set of pending/failed deliveries scored by next_attempt_at
- ``webhook:dlv:dead``           sorted set of dead deliveries; ``webhook:dlv:delivered`` delivered ones
Claiming a due delivery is an atomic ZREM followed by a re-add 5 minutes ahead (the lease), as in the outbox.
"""

from __future__ import annotations

import json
import time
from typing import Any

from src.data.redis_client import get_redis, key
from src.data.redis_lock import named_lock

LEASE_S = 300


def _sub_key(sid: str) -> str:
    return key("webhook", "sub", sid)


def _dlv_key(did: Any) -> str:
    return key("webhook", "dlv", did)


def _load_dlv(did: Any) -> dict[str, Any] | None:
    raw = get_redis().get(_dlv_key(did))
    return json.loads(raw) if raw else None


def _save_dlv(rec: dict[str, Any]) -> None:
    get_redis().set(_dlv_key(rec["delivery_id"]), json.dumps(rec, default=str))


# ---------------------------------------------------------------------------------------------------- subscriptions
def list_subscriptions() -> list[dict[str, Any]]:
    r = get_redis()
    ids = r.zrange(key("webhook", "subs"), 0, -1)
    return [json.loads(x) for x in (r.mget([_sub_key(i) for i in ids]) if ids else []) if x]


def create_subscription(sub_id: str, name: str, target_url: str, event_types: list[str], last_event_id: int,
                        created_by: str) -> None:
    now = time.time()
    rec = {"subscription_id": sub_id, "name": name, "target_url": target_url, "event_types": list(event_types),
           "is_active": True, "last_event_id": int(last_event_id), "created_by": created_by, "created_at": now,
           "updated_at": now}
    r = get_redis()
    pipe = r.pipeline()
    pipe.set(_sub_key(sub_id), json.dumps(rec))
    pipe.zadd(key("webhook", "subs"), {sub_id: now})
    pipe.execute()


def deactivate_subscription(sub_id: str) -> bool:
    r = get_redis()
    raw = r.get(_sub_key(sub_id))
    if not raw:
        return False
    rec = json.loads(raw)
    rec.update(is_active=False, updated_at=time.time())
    r.set(_sub_key(sub_id), json.dumps(rec))
    return True


# ---------------------------------------------------------------------------------------------------- deliveries
def enqueue_new_deliveries(batch: int = 500) -> int:
    """Advance each active subscription's cursor over the domain-event log and create pending deliveries."""
    from src.data.factory import get_domain_events
    from src.platform.events import matches

    created = 0
    r = get_redis()
    with named_lock("webhook:enqueue", wait_s=5, ttl_ms=60_000):
        for sub in list_subscriptions():
            if not sub.get("is_active"):
                continue
            events = get_domain_events().scan(after_id=int(sub["last_event_id"]), limit=batch)
            if not events:
                continue
            for ev in events:
                if not matches(ev["event_type"], sub["event_types"]):
                    continue
                if not r.sadd(key("webhook", "dlv", "pair"), f"{sub['subscription_id']}|{ev['event_id']}"):
                    continue
                did = int(r.incr(key("webhook", "dlv", "seq")))
                now = time.time()
                _save_dlv({"delivery_id": did, "subscription_id": sub["subscription_id"], "event_id": ev["event_id"],
                           "status": "pending", "attempts": 0, "last_status_code": None, "last_error": None,
                           "next_attempt_at": now, "created_at": now, "delivered_at": None})
                r.zadd(key("webhook", "dlv", "due"), {str(did): now})
                created += 1
            sub.update(last_event_id=events[-1]["event_id"], updated_at=time.time())
            r.set(_sub_key(sub["subscription_id"]), json.dumps(sub))
    return created


def claim_due(limit: int) -> list[dict[str, Any]]:
    """Due deliveries of active subscriptions joined with their subscription and event, each leased for 5 minutes."""
    from src.data.factory import get_domain_events

    r = get_redis()
    now = time.time()
    out: list[dict[str, Any]] = []
    subs = {s["subscription_id"]: s for s in list_subscriptions() if s.get("is_active")}
    for did in r.zrangebyscore(key("webhook", "dlv", "due"), "-inf", now):
        if len(out) >= limit:
            break
        d = _load_dlv(did)
        if d is None or d["subscription_id"] not in subs:
            continue
        if not r.zrem(key("webhook", "dlv", "due"), did):
            continue  # another worker took it
        r.zadd(key("webhook", "dlv", "due"), {did: now + LEASE_S})
        ev = get_domain_events().scan(after_id=int(d["event_id"]) - 1, limit=1)
        if not ev or ev[0]["event_id"] != d["event_id"]:
            continue
        out.append({**ev[0], "delivery_id": d["delivery_id"], "attempts": d["attempts"],
                    "subscription_id": d["subscription_id"], "target_url": subs[d["subscription_id"]]["target_url"]})
    return out


def record_result(delivery_id: int, attempts: int, ok: bool, status_code: int | None, error: str | None,
                  max_attempts: int, backoff_s: int) -> None:
    r = get_redis()
    d = _load_dlv(delivery_id)
    if d is None:
        return
    now = time.time()
    d.update(attempts=attempts, last_status_code=status_code)
    pipe = r.pipeline()
    pipe.zrem(key("webhook", "dlv", "due"), str(delivery_id))
    if ok:
        d.update(status="delivered", last_error=None, delivered_at=now)
        pipe.zadd(key("webhook", "dlv", "delivered"), {str(delivery_id): now})
    elif attempts >= max_attempts:
        d.update(status="dead", last_error=(error or "")[:1000])
        pipe.zadd(key("webhook", "dlv", "dead"), {str(delivery_id): now})
    else:
        d.update(status="failed", last_error=(error or "")[:1000], next_attempt_at=now + backoff_s)
        pipe.zadd(key("webhook", "dlv", "due"), {str(delivery_id): now + backoff_s})
    pipe.set(_dlv_key(delivery_id), json.dumps(d, default=str))
    pipe.execute()


def delivery_counts() -> dict[str, int]:
    r = get_redis()
    return {"backlog": int(r.zcard(key("webhook", "dlv", "due"))), "dead": int(r.zcard(key("webhook", "dlv", "dead")))}


def dead_deliveries() -> list[dict[str, Any]]:
    from src.data.factory import get_domain_events

    r = get_redis()
    rows = []
    for did in r.zrevrange(key("webhook", "dlv", "dead"), 0, -1):
        d = _load_dlv(did)
        if d is None:
            continue
        ev = get_domain_events().scan(after_id=int(d["event_id"]) - 1, limit=1)
        rows.append({"delivery_id": d["delivery_id"], "subscription_id": d["subscription_id"], "event_id": d["event_id"],
                     "event_type": ev[0]["event_type"] if ev else None, "attempts": d["attempts"],
                     "last_status_code": d.get("last_status_code"), "last_error": d.get("last_error"),
                     "created_at": d["created_at"]})
    return rows


def retry_dead(delivery_id: int) -> bool:
    r = get_redis()
    if not r.zrem(key("webhook", "dlv", "dead"), str(delivery_id)):
        return False
    d = _load_dlv(delivery_id)
    if d is None:
        return False
    now = time.time()
    d.update(status="pending", attempts=0, next_attempt_at=now)
    _save_dlv(d)
    r.zadd(key("webhook", "dlv", "due"), {str(delivery_id): now})
    return True


def get_delivery(delivery_id: int) -> dict[str, Any] | None:
    return _load_dlv(delivery_id)
