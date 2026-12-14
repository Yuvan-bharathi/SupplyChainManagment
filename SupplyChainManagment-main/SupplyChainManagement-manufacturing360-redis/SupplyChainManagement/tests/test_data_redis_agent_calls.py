"""Offline tests for the Redis agent-call log, the Redis progress bell and the hybrid branches in the state machine."""

from __future__ import annotations

import threading
import time

import fakeredis
import pytest

from src.data import factory, redis_client
from src.data.redis_agent_calls import RedisAgentCallRepository, _percentile
from src.data.redis_progress import CHANNEL, listen_forever, publish
from src.orchestrator import state_machine


@pytest.fixture
def repo(monkeypatch):
    monkeypatch.setenv("DATA_BACKEND", "hybrid")
    redis_client.set_redis(fakeredis.FakeRedis(decode_responses=True))
    factory.set_agent_call_repo(None)
    yield RedisAgentCallRepository()
    factory.set_agent_call_repo(None)
    redis_client.set_redis(None)


def _rec(repo, **kw):
    base = dict(run_id="run-1", agent="inventory", request={"order_id": "SO-1"}, response={"ok": True},
                status="ok", duration_ms=10)
    base.update(kw)
    return repo.record_call(**base)


def test_calls_are_ordered_per_run_with_increasing_ids(repo):
    a = _rec(repo)
    b = _rec(repo, agent="planning", lot_id="L1")
    _rec(repo, run_id="run-2")
    rows = repo.list_for_run("run-1")
    assert [r["call_id"] for r in rows] == [a, b] and a < b
    assert set(rows[0]) == {"call_id", "lot_id", "agent", "request", "status", "duration_ms", "error", "created_at"}
    assert "response" in repo.list_for_run("run-1", with_response=True)[0]
    assert rows[0]["created_at"].tzinfo is not None


def test_same_request_id_updates_instead_of_duplicating(repo):
    req = {"request_id": "req-1", "order_id": "SO-1"}
    first = _rec(repo, request=req, response={"v": 1}, status="ok", duration_ms=12)
    second = _rec(repo, request=req, response=None, status="ok", duration_ms=15, usage={"llm_calls": 2})
    assert first == second
    rows = repo.list_for_run("run-1", with_response=True)
    assert len(rows) == 1 and rows[0]["duration_ms"] == 15
    assert rows[0]["response"] == {"v": 1}  # a missing new response keeps the old one (COALESCE)


def test_nested_request_id_and_different_lots_are_distinct(repo):
    nested = {"request": {"request_id": "r9"}}
    a = _rec(repo, request=nested, lot_id="L1")
    b = _rec(repo, request=nested, lot_id="L2")
    c = _rec(repo, request=nested, lot_id="L1")
    assert a != b and a == c


def test_calls_without_request_id_always_append(repo):
    _rec(repo)
    _rec(repo)
    assert len(repo.list_for_run("run-1")) == 2


def test_prior_lot_calls_skips_errors_and_run_level_calls(repo):
    _rec(repo)  # no lot
    _rec(repo, agent="transport", lot_id="L1", request={"mode": "plan"}, response={"d": 1})
    _rec(repo, agent="rfq", lot_id="L2", status="error", response=None)
    rows = repo.prior_lot_calls("run-1")
    assert [(r["lot_id"], r["agent"]) for r in rows] == [("L1", "transport")]
    assert set(rows[0]) == {"lot_id", "agent", "request", "response"}


def test_first_inventory_source(repo):
    assert repo.first_inventory_source("run-1") is None
    _rec(repo, request={"source": "intake"})
    _rec(repo, request={"source": "dataset"})
    assert repo.first_inventory_source("run-1") == "intake"


def test_stats_match_the_ops_query_shape(repo):
    for ms in (10, 20, 30, 40):
        _rec(repo, duration_ms=ms, usage={"llm_calls": 1, "input_tokens": 5, "output_tokens": 3, "cost_usd": 0.5})
    _rec(repo, agent="rfq", status="error", duration_ms=100)
    out = repo.stats(24)
    inv = next(a for a in out["agents"] if a["agent"] == "inventory")
    assert inv["calls"] == 4 and inv["errors"] == 0 and inv["avg_ms"] == 25
    assert inv["p95_ms"] == pytest.approx(38.5) and inv["llm_calls"] == 4 and inv["cost_usd"] == pytest.approx(2.0)
    rfq = next(a for a in out["agents"] if a["agent"] == "rfq")
    assert rfq["errors"] == 1
    assert out["total_cost_usd"] == pytest.approx(2.0)


def test_percentile_is_linear_interpolation():
    assert _percentile([10, 20, 30, 40], 0.95) == pytest.approx(38.5)
    assert _percentile([], 0.5) == 0.0 and _percentile([7], 0.95) == 7


def test_state_machine_record_agent_call_uses_redis_in_hybrid(repo, monkeypatch):
    seen = []
    monkeypatch.setattr(state_machine, "notify_pg_progress", lambda cur, payload: seen.append((cur, payload)))
    state_machine._record_agent_call("run-9", "inventory", {"order_id": "SO-9", "source": "intake"}, {"ok": 1}, "ok", 33)
    state_machine._record_agent_call("run-9", "transport", {"mode": "plan"}, None, "error", 5, error="boom", lot_id="L1")
    rows = repo.list_for_run("run-9")
    assert [r["agent"] for r in rows] == ["inventory", "transport"]
    assert seen[0][0] is None and seen[0][1]["event"] == "stage_completed" and seen[0][1]["order_id"] == "SO-9"
    assert seen[1][1]["event"] == "stage_failed" and seen[1][1]["message"] == "boom"


def test_state_machine_readers_use_redis_in_hybrid(repo):
    _rec(repo, run_id="run-7", request={"source": "dataset"}, response={"x": 1})
    _rec(repo, run_id="run-7", agent="transport", lot_id="L1", request={"mode": "estimate"}, response={"days": 3})
    assert state_machine._lookup_run_source("run-7", "SO-7") == "dataset"
    assert state_machine._lookup_run_source("run-none", "SO-7") == "intake"  # known deviation: default to intake
    assert state_machine._load_prior_lot_calls("run-7") == {("L1", "transport", "estimate"): {"days": 3}}


def test_progress_publish_reaches_listener(repo):
    got: list[dict] = []
    stop = threading.Event()
    t = threading.Thread(target=listen_forever, args=(got.append, stop), daemon=True)
    t.start()
    r = redis_client.get_redis()
    deadline = time.time() + 5
    while r.pubsub_numsub(redis_client.key(CHANNEL))[0][1] < 1 and time.time() < deadline:
        time.sleep(0.05)
    publish({"event": "stage_completed", "order_id": "SO-1"})
    deadline = time.time() + 5
    while not got and time.time() < deadline:
        time.sleep(0.05)
    stop.set()
    t.join(timeout=3)
    assert got == [{"event": "stage_completed", "order_id": "SO-1"}]
