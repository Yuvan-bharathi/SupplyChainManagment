"""Offline tests: Redis run store (+ trigger-equivalent order.* events), and the consumer's hybrid queue handling and loop."""

from __future__ import annotations

import threading
import time

import fakeredis
import pytest

from src.data import factory, redis_client
from src.data.redis_runs import RedisRunStore
from src.orchestrator import consumer, state_machine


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


def _state(run_id="RUN-1", order="SO-1", state="received", **kw):
    return {"run_id": run_id, "order_id": order, "event_id": 5, "plant_id": "P1", "plant_source": "rule", "state": state,
            "pending_agents": [], "pending_proposal_ids": [], "skipped_steps": [], **kw}


def _types(order="SO-1"):
    return [e["event_type"] for e in factory.get_domain_events().scan(order_id=order)]


# ------------------------------------------------------------------ run store
def test_new_run_emits_order_event_and_state_changes_emit_again(rds):
    runs = RedisRunStore()
    runs.upsert(_state())
    runs.upsert(_state(summary="evaluating"))  # same state: no new event
    runs.upsert(_state(state="inventory_check"))
    assert _types() == ["order.received", "order.inventory_check"]
    ev = factory.get_domain_events().scan(order_id="SO-1")[1]
    assert ev["entity_type"] == "order" and ev["plant_id"] == "P1"
    assert ev["payload"]["previous_state"] == "received" and ev["payload"]["run_id"] == "RUN-1"


def test_upsert_keeps_old_values_for_coalesced_fields_like_the_sql(rds):
    runs = RedisRunStore()
    runs.upsert(_state(inventory_result={"overall_route": "fg"}, summary="first", date_proposal_id="DP-1"))
    row = runs.upsert(_state(state="pending_other_agents", plant_id=None, plant_source=None, inventory_result=None,
                             summary=None, pending_agents=["transport"], last_error="x"))
    assert row["plant_id"] == "P1" and row["plant_source"] == "rule" and row["inventory_result"] == {"overall_route": "fg"}
    assert row["summary"] == "first" and row["date_proposal_id"] == "DP-1"
    assert row["pending_agents"] == ["transport"] and row["last_error"] == "x"  # not coalesced
    assert row["created_at"].tzinfo is not None and row["updated_at"] >= row["created_at"]


def test_lots_are_stored_with_the_run_and_update_in_place(rds):
    runs = RedisRunStore()
    lot = {"lot_id": "LOT-1", "order_item_id": "ITM-1", "product_id": "PRD-A01", "qty": 100, "source": "S1_fg_free",
           "status": "planned", "next_agents": ["transport"]}
    runs.upsert(_state(inventory_result={"lots": [lot]}))
    runs.upsert(_state(inventory_result={"lots": [{**lot, "qty": 80, "status": "reserved", "source": "IGNORED", "next_agents": []}]}))
    (stored,) = runs.lots_for_run("RUN-1")
    assert stored["qty"] == 80.0 and stored["status"] == "reserved" and stored["source"] == "S1_fg_free"  # source is insert-only
    assert stored["next_agents"] == [] and stored["order_id"] == "SO-1"


def test_run_lookups(rds):
    runs = RedisRunStore()
    runs.upsert(_state("RUN-1", "SO-1"))
    time.sleep(0.01)
    runs.upsert(_state("RUN-2", "SO-1", event_id=6))
    runs.upsert(_state("RUN-3", "SO-2", state="awaiting_planner_approval", pending_proposal_ids=["P-9"]))
    assert runs.get("RUN-2")["event_id"] == 6 and runs.get("nope") is None
    assert runs.latest_for_order("SO-1")["run_id"] == "RUN-2"
    assert runs.for_order_event("SO-1", 5)["run_id"] == "RUN-1" and runs.for_order_event("SO-1", 99) is None
    assert [r["run_id"] for r in runs.runs_for_order("SO-1")] == ["RUN-2", "RUN-1"]
    assert [r["run_id"] for r in runs.awaiting(proposal_ids=["P-9"])] == ["RUN-3"]
    assert [r["run_id"] for r in runs.awaiting(order_ids=["SO-2"])] == ["RUN-3"] and runs.awaiting(proposal_ids=["X"]) == []
    runs.upsert(_state("RUN-3", "SO-2", state="confirmed"))  # leaves the awaiting index
    assert runs.awaiting(proposal_ids=["P-9"]) == []
    assert runs.counts_since(1) == {"orders": 2, "confirmed": 1, "needs_attention": 0}
    assert len(runs.recent(2)) == 2 and runs.stuck_count(30) == 0


def test_state_machine_run_helpers_use_the_redis_store_in_hybrid(rds):
    state_machine._upsert_orchestration_run(_state(state="inventory_check", summary="s"))
    assert factory.get_run_store().get("RUN-1")["summary"] == "s" and _types() == ["order.inventory_check"]
    found = factory.get_run_store().for_order_event("SO-1", 5)
    assert found["state"] == "inventory_check"


# ------------------------------------------------------------------ consumer queue handling
def _enq(n=1, etype="order_created"):
    return factory.get_outbox().enqueue(event_type=etype, order_id=f"SO-{n}", dedupe_key=f"{etype}:SO-{n}", plant_id="P1")


def test_drain_once_processes_and_marks_done(rds, monkeypatch):
    seen = []
    monkeypatch.setattr(consumer, "process_claimed_event", lambda ev, **kw: seen.append(ev["order_id"]) or {"event_id": ev["event_id"]})
    a, b = _enq(1), _enq(2)
    out = consumer.drain_once(enable_micro_batch=False)
    assert seen == ["SO-1", "SO-2"] and [o["status"] for o in out] == ["done", "done"]
    assert factory.get_outbox().get(a)["status"] == "done" and factory.get_outbox().get(b)["status"] == "done"


def test_drain_once_retries_then_fails_permanently(rds, monkeypatch):
    def boom(ev, **kw):
        raise RuntimeError("downstream down")

    monkeypatch.setattr(consumer, "process_claimed_event", boom)
    a = _enq(1)
    out = consumer.drain_once(enable_micro_batch=False)
    assert out[0]["status"] == "retry_scheduled" and factory.get_outbox().get(a)["status"] == "pending"
    assert factory.get_outbox().get(a)["last_error"] == "downstream down"
    for _ in range(consumer.get_settings().orch_max_attempts):  # exhaust the attempts
        rds.zadd(redis_client.key("outbox", "pending"), {str(a): time.time() - 1})
        consumer.drain_once(enable_micro_batch=False)
    assert factory.get_outbox().get(a)["status"] == "failed"


def test_not_eligible_orders_fail_without_retry(rds, monkeypatch):
    def not_eligible(ev, **kw):
        raise consumer.OrderNotEligibleError("order is closed")

    monkeypatch.setattr(consumer, "process_claimed_event", not_eligible)
    a = _enq(1)
    assert consumer.drain_once(enable_micro_batch=False)[0]["status"] == "failed"
    assert factory.get_outbox().get(a)["status"] == "failed"


def test_micro_batch_claims_order_created_events_together(rds, monkeypatch):
    got = {}

    def fake_batch(evs, *, mark_done_fn, fail_fn, **kw):
        got["ids"] = [e["event_id"] for e in evs]
        for e in evs:
            mark_done_fn(int(e["event_id"]))
        return [{"event_id": e["event_id"], "status": "done"} for e in evs]

    monkeypatch.setattr("src.orchestrator.batching.process_order_created_batch", fake_batch)
    monkeypatch.setattr(consumer, "process_claimed_event", lambda ev, **kw: {"event_id": ev["event_id"]})
    ids = [_enq(1), _enq(2)]
    other = _enq(3, "supplier_delay")
    out = consumer.drain_once()
    assert got["ids"] == ids and len(out) == 3  # batch of two + the delay event processed singly
    assert all(factory.get_outbox().get(i)["status"] == "done" for i in [*ids, other])


def test_expired_claims_are_recovered_and_shutdown_hands_events_back(rds):
    box = factory.get_outbox()
    a = _enq(1)
    box.claim_next(-5)
    assert consumer.reclaim_expired_claims() == {"requeued": 1, "failed": 0}
    assert box.get(a)["status"] == "pending"
    box.claim_next(60)
    assert consumer.return_claimed_unstarted_to_pending([a]) == 1 and consumer.return_claimed_unstarted_to_pending([]) == 0
    # claimed twice (the first lease expired), one claim handed back: 2 - 1
    assert box.get(a)["status"] == "pending" and box.get(a)["attempts"] == 1


def test_consumer_heartbeat_goes_to_redis(rds):
    _enq(1)
    consumer.write_consumer_heartbeat({"mode": "test"})
    hb = factory.get_worker_state_repo().latest_heartbeat(["orchestrator"])
    assert hb["status"] == "running" and hb["details"]["pending_cnt"] == 1 and hb["details"]["mode"] == "test"
    assert factory.get_worker_state_repo().latest_heartbeat(["dispatcher"]) is not None


def test_loop_wakes_on_enqueue_and_stops_cleanly(rds, monkeypatch):
    done = threading.Event()

    def handler(ev, **kw):
        done.set()
        return {"event_id": ev["event_id"]}

    monkeypatch.setattr(consumer, "process_claimed_event", handler)

    def fake_batch(evs, *, mark_done_fn, fail_fn, **kw):  # order_created events take the batch path
        for e in evs:
            handler(e)
            mark_done_fn(int(e["event_id"]))
        return [{"event_id": e["event_id"], "status": "done"} for e in evs]

    monkeypatch.setattr("src.orchestrator.batching.process_order_created_batch", fake_batch)
    stop = threading.Event()
    t = threading.Thread(
        target=consumer.run_orchestrator_loop,
        kwargs={"stop_event": stop, "batch_window_seconds": 0.0}, daemon=True,
    )
    t.start()
    time.sleep(0.5)
    a = _enq(1)
    assert done.wait(timeout=10), "consumer loop did not pick up the enqueued event"
    for _ in range(50):
        if factory.get_outbox().get(a)["status"] == "done":
            break
        time.sleep(0.1)
    stop.set()
    t.join(timeout=10)
    assert factory.get_outbox().get(a)["status"] == "done" and not t.is_alive()
    assert factory.get_worker_state_repo().latest_heartbeat(["orchestrator"])["status"] in ("running", "stopped")
