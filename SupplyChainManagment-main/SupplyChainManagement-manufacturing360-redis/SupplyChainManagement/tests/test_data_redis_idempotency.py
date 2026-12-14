"""Offline tests for the Redis idempotency store (fakeredis, no network) and backend selection."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import fakeredis
import pytest

from src.data import redis_client
from src.data.redis_idempotency import RedisIdempotencyStore
from src.platform import idempotency
from src.platform.errors import AppError, ErrorCode

TTL = timedelta(hours=24)


@pytest.fixture
def store():
    redis_client.set_redis(fakeredis.FakeRedis(decode_responses=True))
    idempotency.set_store(RedisIdempotencyStore())
    yield idempotency.get_store()
    idempotency.set_store(None)
    redis_client.set_redis(None)


def test_begin_reserves_then_reports_existing(store):
    assert store.begin("u|route|key-0001", "fp1", TTL) is None
    existing = store.begin("u|route|key-0001", "fp1", TTL)
    assert existing["state"] == "in_progress" and existing["fingerprint"] == "fp1"


def test_complete_stores_response_and_keeps_expiry(store):
    store.begin("k", "fp", TTL)
    r = redis_client.get_redis()
    ttl_before = r.ttl(redis_client.key("idem", "k"))
    store.complete("k", 200, {"total": Decimal("12.50"), "when": date(2026, 12, 10)})
    rec = store.begin("k", "fp", TTL)
    assert rec["state"] == "done" and rec["status_code"] == 200
    assert rec["body"] == {"total": 12.5, "when": "2026-12-10"}
    assert 0 < r.ttl(redis_client.key("idem", "k")) <= ttl_before


def test_abort_only_removes_in_progress(store):
    store.begin("a", "fp", TTL)
    store.abort("a")
    assert store.begin("a", "fp", TTL) is None  # key was freed
    store.complete("a", 200, {"ok": True})
    store.abort("a")  # done records are kept
    assert store.begin("a", "fp", TTL)["state"] == "done"


def test_keys_are_namespaced_and_expire(store):
    store.begin("scope", "fp", timedelta(seconds=90))
    r = redis_client.get_redis()
    assert r.keys("*") == ["scm:idem:scope"]
    assert 0 < r.ttl("scm:idem:scope") <= 90


def test_run_idempotent_replays_and_runs_once(store):
    calls = []

    def action():
        calls.append(1)
        return {"n": len(calls)}

    kw = dict(key="idem-key-001", principal_subject="u1", route="POST /x", payload={"a": 1}, action=action)
    assert idempotency.run_idempotent(**kw) == {"n": 1}
    assert idempotency.run_idempotent(**kw) == {"n": 1}
    assert len(calls) == 1


def test_run_idempotent_rejects_reused_key_with_other_payload(store):
    kw = dict(key="idem-key-002", principal_subject="u1", route="POST /x", action=lambda: {"ok": 1})
    idempotency.run_idempotent(payload={"a": 1}, **kw)
    with pytest.raises(AppError) as exc:
        idempotency.run_idempotent(payload={"a": 2}, **kw)
    assert exc.value.code == ErrorCode.IDEMPOTENCY_KEY_REUSED


def test_run_idempotent_conflict_while_in_progress(store):
    store.begin("u1|POST /x|idem-key-003", idempotency.fingerprint({"a": 1}), TTL)
    with pytest.raises(AppError) as exc:
        idempotency.run_idempotent(
            key="idem-key-003", principal_subject="u1", route="POST /x", payload={"a": 1}, action=lambda: 1
        )
    assert exc.value.code == ErrorCode.CONFLICT


def test_failed_action_frees_the_key(store):
    def boom():
        raise RuntimeError("fail")

    kw = dict(key="idem-key-004", principal_subject="u1", route="POST /x", payload={})
    with pytest.raises(RuntimeError):
        idempotency.run_idempotent(action=boom, **kw)
    assert idempotency.run_idempotent(action=lambda: {"retry": True}, **kw) == {"retry": True}


def test_get_store_selects_redis_for_hybrid_and_postgres_by_default(monkeypatch):
    idempotency.set_store(None)
    monkeypatch.setenv("DATA_BACKEND", "hybrid")
    assert isinstance(idempotency.get_store(), RedisIdempotencyStore)
    idempotency.set_store(None)
    monkeypatch.delenv("DATA_BACKEND")
    assert isinstance(idempotency.get_store(), idempotency.PostgresIdempotencyStore)
    idempotency.set_store(None)
