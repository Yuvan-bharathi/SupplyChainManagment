"""Redis order-event outbox (replaces ``scm.order_events``, its triggers and LISTEN/NOTIFY wake-ups).

Same contract as the Postgres outbox:
- ``enqueue`` is idempotent per ``dedupe_key`` (the unique key) and publishes a wake-up message;
- ``claim_next`` / ``claim_batch`` move due ``pending`` events to ``processing`` with a lease, attempts + 1;
- ``mark_done`` / ``fail`` (exponential backoff 2**min(attempts, 6) s, permanent failure after ``max_attempts``);
- ``reclaim_expired`` recovers events whose worker died mid-processing; ``return_unstarted`` hands back claimed events on shutdown.
Only one worker can win a claim: ``ZREM`` on the pending set is atomic, so no Lua script or lock is needed.
Layout under REDIS_KEY_PREFIX ``outbox:``: ``seq``, ``ev:<id>`` (JSON), ``pending`` and ``processing`` (zset, score =
due time / lease deadline), ``failed`` and ``all`` (zset, score = id), ``order:<order_id>`` (zset), ``dedupe:<key>``.
Known deviation (to optimise later): claim order is by due time, not strictly by event id, so a retried event goes behind newer ones.
"""

from __future__ import annotations

import json
import time
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable

WAKE_CHANNEL = "wake"


def _ev(event_id: int | str) -> str:
    return key("outbox", "ev", event_id)


class RedisOutbox:
    # ---- internal ----
    def _load(self, event_id: int | str) -> dict[str, Any] | None:
        raw = get_redis().get(_ev(event_id))
        return json.loads(raw) if raw else None

    def _save(self, rec: dict[str, Any]) -> None:
        get_redis().set(_ev(rec["event_id"]), json.dumps(rec, default=str))

    def _claim(self, event_id: str, lease_s: int, now: float) -> dict[str, Any] | None:
        rec = self._load(event_id)
        if rec is None:
            return None
        rec.update(status="processing", attempts=int(rec.get("attempts") or 0) + 1, next_attempt_at=now + lease_s)
        r = get_redis()
        pipe = r.pipeline()
        pipe.set(_ev(event_id), json.dumps(rec, default=str))
        pipe.zadd(key("outbox", "processing"), {str(event_id): now + lease_s})
        pipe.execute()
        return rec

    # ---- producers ----
    def enqueue(
        self,
        *,
        event_type: str,
        order_id: str | None,
        dedupe_key: str,
        source: str | None = "intake",
        material_id: str | None = None,
        plant_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> int | None:
        """Add an event; returns its id, or None when ``dedupe_key`` already exists."""
        r = get_redis()
        dkey = key("outbox", "dedupe", dedupe_key)
        if not r.set(dkey, 0, nx=True):
            return None
        eid = int(r.incr(key("outbox", "seq")))
        now = time.time()
        rec = {
            "event_id": eid, "event_type": event_type, "order_id": order_id, "source": source or "intake",
            "material_id": material_id, "plant_id": plant_id, "dedupe_key": dedupe_key, "status": "pending",
            "attempts": 0, "next_attempt_at": now, "last_error": None, "created_at": now, "processed_at": None,
            "payload": to_jsonable(payload) if payload else None,
        }
        pipe = r.pipeline()
        pipe.set(dkey, eid)
        pipe.set(_ev(eid), json.dumps(rec, default=str))
        pipe.zadd(key("outbox", "all"), {str(eid): eid})
        pipe.zadd(key("outbox", "pending"), {str(eid): now})
        if order_id:
            pipe.zadd(key("outbox", "order", order_id), {str(eid): eid})
        pipe.publish(key("outbox", WAKE_CHANNEL), str(eid))
        pipe.execute()
        return eid

    # ---- consumers ----
    def claim_next(self, lease_s: int) -> dict[str, Any] | None:
        r = get_redis()
        now = time.time()
        for _ in range(5):
            cands = r.zrangebyscore(key("outbox", "pending"), "-inf", now, start=0, num=10)
            if not cands:
                return None
            for cid in cands:
                if r.zrem(key("outbox", "pending"), cid):  # atomic: only one worker wins
                    rec = self._claim(cid, lease_s, now)
                    if rec:
                        return rec
        return None

    def claim_batch(self, event_type: str, limit: int, lease_s: int) -> list[dict[str, Any]]:
        r = get_redis()
        now = time.time()
        cands = r.zrangebyscore(key("outbox", "pending"), "-inf", now, start=0, num=200)
        recs = r.mget([_ev(c) for c in cands]) if cands else []
        claimed: list[dict[str, Any]] = []
        for cid, raw in zip(cands, recs, strict=True):
            if len(claimed) >= limit:
                break
            if raw and json.loads(raw).get("event_type") == event_type and r.zrem(key("outbox", "pending"), cid):
                rec = self._claim(cid, lease_s, now)
                if rec:
                    claimed.append(rec)
        return sorted(claimed, key=lambda e: int(e["event_id"]))

    def mark_done(self, event_id: int) -> None:
        rec = self._load(event_id)
        if rec is None:
            return
        rec.update(status="done", processed_at=time.time(), last_error=None)
        pipe = get_redis().pipeline()
        pipe.set(_ev(event_id), json.dumps(rec, default=str))
        pipe.zrem(key("outbox", "processing"), str(event_id))
        pipe.execute()

    def fail(self, event: dict[str, Any], error: str, max_attempts: int, *, non_retryable: bool = False) -> str:
        """Schedule a retry with exponential backoff, or fail permanently. Returns 'failed' or 'retry_scheduled'."""
        rec = self._load(event["event_id"]) or dict(event)
        attempts = int(rec.get("attempts") or event.get("attempts") or 1)
        r = get_redis()
        pipe = r.pipeline()
        pipe.zrem(key("outbox", "processing"), str(rec["event_id"]))
        if non_retryable or attempts >= max_attempts:
            rec.update(status="failed", last_error=error[:1000], processed_at=time.time())
            pipe.zadd(key("outbox", "failed"), {str(rec["event_id"]): int(rec["event_id"])})
            outcome = "failed"
        else:
            due = time.time() + 2 ** min(attempts, 6)
            rec.update(status="pending", next_attempt_at=due, last_error=error[:1000])
            pipe.zadd(key("outbox", "pending"), {str(rec["event_id"]): due})
            outcome = "retry_scheduled"
        pipe.set(_ev(rec["event_id"]), json.dumps(rec, default=str))
        pipe.execute()
        return outcome

    def reclaim_expired(self, max_attempts: int) -> dict[str, int]:
        r = get_redis()
        out = {"requeued": 0, "failed": 0}
        now = time.time()
        for eid in r.zrangebyscore(key("outbox", "processing"), "-inf", now):
            if not r.zrem(key("outbox", "processing"), eid):
                continue
            rec = self._load(eid)
            if rec is None:
                continue
            rec["last_error"] = "claim lease expired: worker stopped while processing"
            if int(rec.get("attempts") or 0) >= max_attempts:
                rec.update(status="failed", processed_at=now)
                r.zadd(key("outbox", "failed"), {str(eid): int(eid)})
                out["failed"] += 1
            else:
                rec.update(status="pending", next_attempt_at=now)
                r.zadd(key("outbox", "pending"), {str(eid): now})
                out["requeued"] += 1
            self._save(rec)
        return out

    def return_unstarted(self, event_ids: list[int]) -> int:
        r = get_redis()
        n = 0
        now = time.time()
        for eid in event_ids:
            rec = self._load(eid)
            if rec is None or rec.get("status") != "processing" or not r.zrem(key("outbox", "processing"), str(eid)):
                continue
            rec.update(status="pending", attempts=max(0, int(rec.get("attempts") or 0) - 1), next_attempt_at=now)
            r.zadd(key("outbox", "pending"), {str(eid): now})
            self._save(rec)
            n += 1
        return n

    # ---- reads (health, ops, progress) ----
    def get(self, event_id: int) -> dict[str, Any] | None:
        return self._load(event_id)

    def pending_stats(self) -> dict[str, Any]:
        """{pending_cnt, oldest_age_s}: all pending events (due or backing off) and the age of the oldest."""
        r = get_redis()
        ids = r.zrange(key("outbox", "pending"), 0, -1)
        recs = [json.loads(x) for x in (r.mget([_ev(i) for i in ids]) if ids else []) if x]
        oldest = min((float(x["created_at"]) for x in recs), default=None)
        return {"pending_cnt": len(ids), "oldest_age_s": (time.time() - oldest) if oldest is not None else None}

    def due_count(self, event_type: str | None = None) -> int:
        r = get_redis()
        ids = r.zrangebyscore(key("outbox", "pending"), "-inf", time.time())
        if event_type is None or not ids:
            return len(ids)
        return sum(1 for x in r.mget([_ev(i) for i in ids]) if x and json.loads(x).get("event_type") == event_type)

    def counts(self) -> dict[str, int]:
        r = get_redis()
        return {
            "pending": int(r.zcard(key("outbox", "pending"))),
            "processing": int(r.zcard(key("outbox", "processing"))),
            "failed": int(r.zcard(key("outbox", "failed"))),
        }

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        r = get_redis()
        ids = r.zrevrange(key("outbox", "all"), 0, limit - 1)
        return [json.loads(x) for x in (r.mget([_ev(i) for i in ids]) if ids else []) if x]

    def for_order(self, order_id: str) -> list[dict[str, Any]]:
        r = get_redis()
        ids = r.zrange(key("outbox", "order", order_id), 0, -1)
        return [json.loads(x) for x in (r.mget([_ev(i) for i in ids]) if ids else []) if x]

    def list_failed(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        r = get_redis()
        ids = r.zrevrange(key("outbox", "failed"), offset, offset + limit - 1)
        return [json.loads(x) for x in (r.mget([_ev(i) for i in ids]) if ids else []) if x]

    def requeue_failed(self, event_id: int) -> bool:
        r = get_redis()
        rec = self._load(event_id)
        if rec is None or rec.get("status") != "failed" or not r.zrem(key("outbox", "failed"), str(event_id)):
            return False
        now = time.time()
        rec.update(status="pending", attempts=0, next_attempt_at=now)
        r.zadd(key("outbox", "pending"), {str(event_id): now})
        self._save(rec)
        return True

    def skip_failed(self, event_id: int, note: str) -> bool:
        r = get_redis()
        rec = self._load(event_id)
        if rec is None or rec.get("status") != "failed" or not r.zrem(key("outbox", "failed"), str(event_id)):
            return False
        rec.update(status="done", processed_at=time.time(), last_error=note)
        self._save(rec)
        return True
