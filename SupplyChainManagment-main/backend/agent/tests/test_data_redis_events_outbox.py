"""Offline tests: Redis domain-event log and order-event outbox (fakeredis), plus their hybrid call sites."""

from __future__ import annotations

import time

import fakeredis
import pytest

from src.agents.communications import agent as comms
from src.data import factory, redis_client
from src.data.redis_events import RedisDomainEvents
from src.data.redis_outbox import RedisOutbox
from src.platform import events as platform_events


@pytest.fixture
def rds(monkeypatch):
    monkeypatch.setenv("DATA_BACKEND", "hybrid")
    redis_client.set_redis(fakeredis.FakeRedis(decode_responses=True))
    factory.reset_data_singletons()
    factory.set_worker_state_repo(None)
    yield redis_client.get_redis()
    factory.reset_data_singletons()
    factory.set_worker_state_repo(None)
    redis_client.set_redis(None)


# ------------------------------------------------------------------ domain events
def test_domain_events_are_ordered_cursor_readable_and_per_order(rds):
    ev = RedisDomainEvents()
    a = ev.emit(event_type="order.received", entity_type="order", entity_id="SO-1", order_id="SO-1", payload={"x": 1})
    b = ev.emit(event_type="proposal.created", entity_type="proposal", entity_id="P1")
    c = ev.emit(event_type="date.proposed", entity_type="date_proposal", entity_id="D1", order_id="SO-1", actor="u1")
    assert a < b < c and ev.max_id() == c
    assert [e["event_id"] for e in ev.scan(after_id=0)] == [a, b, c]
    assert [e["event_id"] for e in ev.scan(after_id=a)] == [b, c]  # exclusive cursor
    assert [e["event_id"] for e in ev.scan(order_id="SO-1")] == [a, c]
    assert [e["event_id"] for e in ev.scan(after_id=0, limit=2)] == [a, b]
    row = ev.scan(after_id=0)[0]
    assert set(row) == {"event_id", "event_type", "schema_version", "entity_type", "entity_id", "order_id", "plant_id",
                        "payload", "actor", "created_at"}
    assert row["payload"] == {"x": 1} and row["actor"] == "system" and row["created_at"].tzinfo is not None


def test_emit_event_and_scan_events_use_redis_in_hybrid(rds):
    e1 = platform_events.emit_event(None, event_type="order.received", entity_type="order", entity_id="SO-9", order_id="SO-9")
    platform_events.emit_event(None, event_type="draft.created", entity_type="draft", entity_id="DR-1", order_id="SO-9")
    platform_events.emit_event(None, event_type="order.confirmed", entity_type="order", entity_id="SO-9", order_id="SO-9")
    rows, scanned = platform_events.scan_events(after_id=0, types=["order.*"])
    assert [r["event_type"] for r in rows] == ["order.received", "order.confirmed"]
    assert scanned == platform_events.max_event_id() == e1 + 2  # cursor advances past the filtered-out draft event
    assert isinstance(rows[0]["created_at"], str)  # JSON-safe like the SQL path


def test_comms_drafter_reads_redis_and_advances_cursor_past_other_events(rds, monkeypatch):
    seen = []
    monkeypatch.setattr(comms, "load_order_facts", lambda oid: {"contact_email": "a@b.example"})
    monkeypatch.setattr(comms, "draft_order_acknowledgement", lambda oid: seen.append(("ack", oid)))
    monkeypatch.setattr(comms, "draft_delivery_promise", lambda oid: seen.append(("promise", oid)))
    ev = RedisDomainEvents()
    ev.emit(event_type="order.received", entity_type="order", entity_id="SO-1", order_id="SO-1")
    ev.emit(event_type="proposal.created", entity_type="proposal", entity_id="P1")
    last = ev.emit(event_type="date.confirmed", entity_type="date_proposal", entity_id="D1", order_id="SO-1")
    stats = comms.run_comms_cycle()
    assert seen == [("ack", "SO-1"), ("promise", "SO-1")] and stats["drafted"] == 2 and stats["cursor"] == last
    ev.emit(event_type="proposal.expired", entity_type="proposal", entity_id="P2")  # nothing to draft, cursor still moves
    later = comms.run_comms_cycle()
    assert later["drafted"] == 0 and later["cursor"] == ev.max_id()
    assert comms.run_comms_cycle()["scanned"] == 0  # not re-read


# ------------------------------------------------------------------ outbox
def _enq(box, n=1, **kw):
    return box.enqueue(event_type=kw.pop("event_type", "order_created"), order_id=f"SO-{n}",
                       dedupe_key=kw.pop("dedupe_key", f"order_created:SO-{n}"), **kw)


def test_enqueue_is_idempotent_per_dedupe_key(rds):
    box = RedisOutbox()
    first = _enq(box)
    assert first is not None and _enq(box) is None
    assert box.get(first)["status"] == "pending" and box.get(first)["source"] == "intake"
    assert box.counts() == {"pending": 1, "processing": 0, "failed": 0}


def test_enqueue_publishes_a_wake_up(rds):
    ps = rds.pubsub(ignore_subscribe_messages=True)
    ps.subscribe(redis_client.key("outbox", "wake"))
    ps.get_message(timeout=1)
    eid = _enq(RedisOutbox())
    msg = None
    for _ in range(20):
        msg = ps.get_message(timeout=0.2)
        if msg:
            break
    assert msg and msg["data"] == str(eid)


def test_claim_moves_to_processing_with_lease_and_is_exclusive(rds):
    box = RedisOutbox()
    a, b = _enq(box, 1), _enq(box, 2)
    c1 = box.claim_next(60)
    assert c1["event_id"] == a and c1["status"] == "processing" and c1["attempts"] == 1
    assert c1["next_attempt_at"] > time.time() + 50  # lease deadline
    assert box.claim_next(60)["event_id"] == b
    assert box.claim_next(60) is None  # nothing left, and a claimed event is never handed out twice
    assert box.counts() == {"pending": 0, "processing": 2, "failed": 0}


def test_done_removes_from_processing(rds):
    box = RedisOutbox()
    a = _enq(box)
    box.claim_next(60)
    box.mark_done(a)
    rec = box.get(a)
    assert rec["status"] == "done" and rec["processed_at"] and rec["last_error"] is None
    assert box.counts() == {"pending": 0, "processing": 0, "failed": 0}


def test_failure_schedules_exponential_backoff_then_fails_permanently(rds):
    box = RedisOutbox()
    a = _enq(box)
    ev = box.claim_next(60)
    assert box.fail(ev, "boom", max_attempts=3) == "retry_scheduled"
    rec = box.get(a)
    assert rec["status"] == "pending" and rec["last_error"] == "boom" and 1.5 < rec["next_attempt_at"] - time.time() <= 2.1
    assert box.claim_next(60) is None  # still backing off
    rds.zadd(redis_client.key("outbox", "pending"), {str(a): time.time() - 1})  # fast-forward the backoff
    ev = box.claim_next(60)
    assert ev["attempts"] == 2
    assert box.fail(ev, "again", max_attempts=2) == "failed"
    assert box.get(a)["status"] == "failed" and box.counts()["failed"] == 1


def test_non_retryable_failure_fails_immediately(rds):
    box = RedisOutbox()
    a = _enq(box)
    ev = box.claim_next(60)
    assert box.fail(ev, "order not eligible", max_attempts=5, non_retryable=True) == "failed"
    assert box.get(a)["status"] == "failed"


def test_reclaim_expired_requeues_or_fails(rds):
    box = RedisOutbox()
    a, b = _enq(box, 1), _enq(box, 2)
    box.claim_next(-5)  # lease already expired (worker "died")
    ev_b = box.claim_next(-5)
    rec_b = box.get(b)
    rec_b["attempts"] = 5
    box._save(rec_b)
    out = box.reclaim_expired(max_attempts=5)
    assert out == {"requeued": 1, "failed": 1}
    assert box.get(a)["status"] == "pending" and "claim lease expired" in box.get(a)["last_error"]
    assert box.get(ev_b["event_id"])["status"] == "failed"
    assert box.claim_next(60)["event_id"] == a  # recovered event is claimable again


def test_return_unstarted_gives_back_attempt(rds):
    box = RedisOutbox()
    a = _enq(box)
    box.claim_next(60)
    assert box.return_unstarted([a, 999]) == 1
    rec = box.get(a)
    assert rec["status"] == "pending" and rec["attempts"] == 0 and box.claim_next(60)["event_id"] == a


def test_claim_batch_filters_type_and_limit(rds):
    box = RedisOutbox()
    ids = [_enq(box, n) for n in (1, 2, 3)]
    _enq(box, 4, event_type="supplier_delay", dedupe_key="delay:4")
    batch = box.claim_batch("order_created", limit=2, lease_s=60)
    assert [e["event_id"] for e in batch] == ids[:2] and all(e["status"] == "processing" for e in batch)
    assert box.due_count("order_created") == 1 and box.due_count() == 2


def test_pending_stats_and_ops_helpers(rds):
    box = RedisOutbox()
    assert box.pending_stats() == {"pending_cnt": 0, "oldest_age_s": None}
    a, b = _enq(box, 1), _enq(box, 2)
    time.sleep(0.02)
    stats = box.pending_stats()
    assert stats["pending_cnt"] == 2 and stats["oldest_age_s"] > 0
    assert [e["event_id"] for e in box.recent(10)] == [b, a] and [e["event_id"] for e in box.for_order("SO-2")] == [b]
    ev = box.claim_next(60)
    box.fail(ev, "x", max_attempts=1)
    assert [e["event_id"] for e in box.list_failed()] == [a]
    assert box.requeue_failed(a) and box.get(a)["status"] == "pending" and box.get(a)["attempts"] == 0
    assert not box.requeue_failed(a)  # not failed any more
    # known deviation: claim order is by due time, so the requeued event (due now) goes behind the older pending one
    assert box.claim_next(60)["event_id"] == b
    ev = box.claim_next(60)
    assert ev["event_id"] == a
    box.fail(ev, "x", max_attempts=1)
    assert box.skip_failed(a, "skipped by admin") and box.get(a)["status"] == "done"
