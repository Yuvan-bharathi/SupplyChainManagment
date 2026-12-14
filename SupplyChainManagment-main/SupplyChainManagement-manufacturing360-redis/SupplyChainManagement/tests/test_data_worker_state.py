"""Offline tests for the worker-state repository (no database): SQL/params, transaction joining, factory selection."""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any

import pytest

from src.data import factory
from src.data.postgres_worker_state import PostgresWorkerStateRepository


class FakeCursor:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.executed: list[tuple[str, Any]] = []
        self._rows = rows or []

    def execute(self, sql: str, params: Any = None) -> None:
        self.executed.append((sql, params))

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


class FakeConn:
    def __init__(self, cur: FakeCursor) -> None:
        self._cur = cur
        self.transactions = 0

    @contextmanager
    def transaction(self):
        self.transactions += 1
        yield

    def cursor(self, **_: Any) -> FakeCursor:
        return self._cur


@pytest.fixture
def borrowed(monkeypatch):
    """Replace the pooled connection with a fake so the 'no cur passed' path can run offline."""
    cur = FakeCursor()
    conn = FakeConn(cur)

    @contextmanager
    def fake_conn():
        yield conn

    monkeypatch.setattr("src.mcp_servers.inventory_server.get_inv_connection", fake_conn)
    return cur, conn


def test_record_heartbeat_joins_callers_cursor():
    cur = FakeCursor()
    PostgresWorkerStateRepository().record_heartbeat("orchestrator", "running", {"pid": 7}, cur=cur)
    assert len(cur.executed) == 1
    sql, params = cur.executed[0]
    assert "INSERT INTO scm.service_heartbeats" in sql and "ON CONFLICT (service_name)" in sql
    assert params[0] == "orchestrator" and params[1] == "running"
    assert json.loads(params[2]) == {"pid": 7}


def test_record_heartbeat_borrows_connection_in_a_transaction(borrowed):
    cur, conn = borrowed
    PostgresWorkerStateRepository().record_heartbeat("dispatcher", "idle")
    assert conn.transactions == 1
    assert json.loads(cur.executed[0][1][2]) == {}


def test_latest_heartbeat_returns_row_and_uses_any():
    row = {"service_name": "orchestrator", "status": "running", "last_heartbeat_at": None, "age_s": 3.5, "details": {}}
    cur = FakeCursor([row])
    out = PostgresWorkerStateRepository().latest_heartbeat(["orchestrator", "dispatcher"], cur=cur)
    assert out == row
    sql, params = cur.executed[0]
    assert "service_name = ANY(%s)" in sql and "ORDER BY last_heartbeat_at DESC" in sql
    assert params == (["orchestrator", "dispatcher"],)


def test_latest_heartbeat_none_when_missing():
    assert PostgresWorkerStateRepository().latest_heartbeat(["x"], cur=FakeCursor()) is None


def test_cursor_roundtrip_defaults_to_zero(borrowed):
    cur, _ = borrowed
    repo = PostgresWorkerStateRepository()
    assert repo.get_cursor("comms_drafter") == 0
    cur._rows = [{"last_event_id": 41}]
    assert repo.get_cursor("comms_drafter") == 41
    repo.set_cursor("comms_drafter", 42)
    sql, params = cur.executed[-1]
    assert "INSERT INTO scm.worker_cursors" in sql and "ON CONFLICT (worker)" in sql
    assert params == ("comms_drafter", 42)


def test_factory_default_backend_is_postgres(monkeypatch):
    monkeypatch.delenv("DATA_BACKEND", raising=False)
    factory.set_worker_state_repo(None)
    assert isinstance(factory.get_worker_state_repo(), PostgresWorkerStateRepository)
    factory.set_worker_state_repo(None)


def test_factory_hybrid_selects_redis(monkeypatch):
    from src.data.redis_worker_state import RedisWorkerStateRepository

    monkeypatch.setenv("DATA_BACKEND", "hybrid")
    factory.set_worker_state_repo(None)
    assert isinstance(factory.get_worker_state_repo(), RedisWorkerStateRepository)
    factory.set_worker_state_repo(None)
