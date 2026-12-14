"""Offline tests for the Redis worker-state repository (fakeredis, no network)."""

from __future__ import annotations

import time

import fakeredis
import pytest

from src.data import redis_client
from src.data.redis_worker_state import RedisWorkerStateRepository


@pytest.fixture
def repo():
    redis_client.set_redis(fakeredis.FakeRedis(decode_responses=True))
    yield RedisWorkerStateRepository()
    redis_client.set_redis(None)


def test_heartbeat_roundtrip_matches_postgres_shape(repo):
    repo.record_heartbeat("orchestrator", "running", {"pid": 7, "pending_cnt": 2})
    hb = repo.latest_heartbeat(["orchestrator", "dispatcher"])
    assert set(hb) == {"service_name", "status", "last_heartbeat_at", "age_s", "details"}
    assert hb["service_name"] == "orchestrator" and hb["status"] == "running"
    assert hb["details"] == {"pid": 7, "pending_cnt": 2}
    assert 0 <= hb["age_s"] < 5 and hb["last_heartbeat_at"].tzinfo is not None


def test_latest_picks_most_recent_among_names(repo):
    repo.record_heartbeat("orchestrator", "running")
    time.sleep(0.02)
    repo.record_heartbeat("dispatcher", "idle")
    assert repo.latest_heartbeat(["orchestrator", "dispatcher"])["service_name"] == "dispatcher"
    assert repo.latest_heartbeat(["orchestrator"])["service_name"] == "orchestrator"


def test_heartbeat_upsert_replaces_details(repo):
    repo.record_heartbeat("email_intake", "polling", {"phase": "a"})
    repo.record_heartbeat("email_intake", "idle", {"phase": "b"})
    hb = repo.latest_heartbeat(["email_intake"])
    assert hb["status"] == "idle" and hb["details"] == {"phase": "b"}


def test_missing_heartbeat_is_none(repo):
    assert repo.latest_heartbeat(["nobody"]) is None


def test_cursor_defaults_to_zero_and_persists(repo):
    assert repo.get_cursor("comms_drafter") == 0
    repo.set_cursor("comms_drafter", 41)
    repo.set_cursor("comms_drafter", 42)
    assert repo.get_cursor("comms_drafter") == 42
    assert redis_client.get_redis().keys("*cursor*") == ["scm:worker:cursor:comms_drafter"]
