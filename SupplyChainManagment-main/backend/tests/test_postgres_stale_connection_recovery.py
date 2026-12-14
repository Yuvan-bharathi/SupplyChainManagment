from __future__ import annotations

import threading
import time
from typing import Any, List
from unittest.mock import patch

import psycopg
import pytest

from app.data.postgres_store import PostgresPersistenceStore


class _FakeInfo:
    def __init__(self, status: psycopg.pq.TransactionStatus = psycopg.pq.TransactionStatus.IDLE) -> None:
        self.transaction_status = status


class _FakeCursor:
    def __init__(self, conn: "_FakeConn") -> None:
        self.conn = conn
        self._rows: List[dict[str, Any]] = []

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self.conn.executed.append((sql, params))
        if self.conn.fail_on_sql and self.conn.fail_on_sql in sql:
            self.conn.info.transaction_status = psycopg.pq.TransactionStatus.INERROR
            err_cls = self.conn.fail_exc_cls or psycopg.OperationalError
            if issubclass(err_cls, (psycopg.OperationalError, psycopg.InterfaceError)):
                self.conn.closed = True
            raise err_cls("simulated failure")

    def fetchall(self) -> List[dict[str, Any]]:
        return list(self._rows)


class _FakeConn:
    def __init__(
        self,
        *,
        closed: bool = False,
        tx_status: psycopg.pq.TransactionStatus = psycopg.pq.TransactionStatus.IDLE,
        fail_on_sql: str | None = None,
        fail_exc_cls: type[Exception] | None = None,
        fail_rollback: bool = False,
    ) -> None:
        self.closed = closed
        self.info = _FakeInfo(tx_status)
        self.fail_on_sql = fail_on_sql
        self.fail_exc_cls = fail_exc_cls
        self.fail_rollback = fail_rollback
        self.executed: List[tuple[str, Any]] = []
        self.commits = 0
        self.rollbacks = 0
        self.close_calls = 0

    def cursor(self, row_factory: Any = None) -> _FakeCursor:
        return _FakeCursor(self)

    def commit(self) -> None:
        self.commits += 1
        self.info.transaction_status = psycopg.pq.TransactionStatus.IDLE

    def rollback(self) -> None:
        if self.fail_rollback:
            self.closed = True
            raise psycopg.OperationalError("rollback failed on dead socket")
        self.rollbacks += 1
        self.info.transaction_status = psycopg.pq.TransactionStatus.IDLE

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True


def _make_store(initial_conn: _FakeConn, reconnect_conns: List[_FakeConn] | None = None) -> PostgresPersistenceStore:
    store = PostgresPersistenceStore.__new__(PostgresPersistenceStore)
    store.dsn = "postgresql://fake/test"
    store.db_path = "postgresql://neon"
    store._db_lock = threading.RLock()
    store._in_distributed_tx = False
    store._health_check_interval_s = 30.0
    store._last_activity_at = time.monotonic()
    store._conn = initial_conn
    store._table_col_types = {"users_and_roles": {"user_id": "text", "tenant_id": "text"}}
    store._table_columns = {"users_and_roles": ["user_id", "tenant_id"]}
    store._pk_columns = {"users_and_roles": "user_id"}
    store._gov_db = None

    queue = list(reconnect_conns or [])

    def _fake_connect() -> _FakeConn:
        if not queue:
            raise AssertionError("Unexpected _connect() call")
        c = queue.pop(0)
        store._last_activity_at = time.monotonic()
        return c

    store._connect = _fake_connect  # type: ignore[method-assign]
    return store


def test_normal_connection_reuse_throttles_health_check() -> None:
    conn = _FakeConn()
    store = _make_store(conn)
    assert store._get_conn() is conn
    assert conn.executed == []


def test_closed_connection_triggers_reconnect() -> None:
    dead = _FakeConn(closed=True)
    fresh = _FakeConn()
    store = _make_store(dead, [fresh])
    assert store._get_conn() is fresh


def test_stale_idle_connection_fails_probe_and_recovers_before_read() -> None:
    stale = _FakeConn(closed=False, fail_on_sql="SELECT 1", fail_exc_cls=psycopg.OperationalError)
    fresh = _FakeConn()
    store = _make_store(stale, [fresh])
    store._last_activity_at = time.monotonic() - 60.0

    scoped = store.load_user_scope("USR-01")
    assert scoped == {"users_and_roles": []}
    assert stale.closed is True
    assert fresh.commits == 1
    assert any("users_and_roles" in sql for sql, _ in fresh.executed)


def test_inerror_connection_rolls_back_or_reconnects() -> None:
    err_conn = _FakeConn(tx_status=psycopg.pq.TransactionStatus.INERROR)
    store = _make_store(err_conn)
    assert store._get_conn() is err_conn
    assert err_conn.rollbacks == 1

    dead_err_conn = _FakeConn(tx_status=psycopg.pq.TransactionStatus.INERROR, fail_rollback=True)
    fresh = _FakeConn()
    store2 = _make_store(dead_err_conn, [fresh])
    assert store2._get_conn() is fresh


def test_active_distributed_tx_never_probes_or_reconnects_and_does_not_retry() -> None:
    conn = _FakeConn(closed=False, fail_on_sql="users_and_roles", fail_exc_cls=psycopg.OperationalError)
    fresh = _FakeConn()
    store = _make_store(conn, [fresh])
    store._in_distributed_tx = True
    store._last_activity_at = time.monotonic() - 120.0

    # _get_conn() must return the active tx connection without probing SELECT 1 or reconnecting
    assert store._get_conn() is conn
    assert not any("SELECT 1" in sql for sql, _ in conn.executed)

    # Failure inside active tx propagates without retrying or re-executing writes
    with pytest.raises(psycopg.OperationalError):
        store.load_user_scope("USR-01")
    assert fresh.executed == []


def test_nonfatal_read_error_rolls_back_instead_of_leaving_inerror() -> None:
    conn = _FakeConn(fail_on_sql="users_and_roles", fail_exc_cls=RuntimeError)
    store = _make_store(conn)
    with pytest.raises(RuntimeError):
        store.load_user_scope("USR-01")
    assert conn.rollbacks == 1
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_connect_enables_tcp_keepalives() -> None:
    store = PostgresPersistenceStore.__new__(PostgresPersistenceStore)
    store.dsn = "postgresql://example/db"
    with patch("app.data.postgres_store.psycopg.connect", return_value=_FakeConn()) as mock_conn:
        store._connect()
    mock_conn.assert_called_once_with(
        "postgresql://example/db",
        autocommit=False,
        connect_timeout=15,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=3,
    )
