from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
import threading
import uuid
from typing import Any, Dict, List, Tuple

import psycopg
import pytest

from app.data.data_store import RelationalDataStore
from app.data.postgres_store import PostgresPersistenceStore
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


POSTGRES_TEST_DSN = os.environ.get("POSTGRES_TEST_DSN", "").strip()


class _FakeCursor:
    def __init__(self, log: List[Tuple[str, Any]], conflict_escalations: set[Tuple[str, str]]) -> None:
        self._log = log
        self._conflict_escalations = conflict_escalations
        self.rowcount = 1
        self._rows: List[Any] = []

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        norm = " ".join(sql.split())
        self._log.append((norm, params))
        if "INSERT INTO public.scm_approval_escalations" in norm and params:
            key = (str(params[0]), str(params[1]))
            if key in self._conflict_escalations:
                self.rowcount = 0
            else:
                self._conflict_escalations.add(key)
                self.rowcount = 1
        else:
            self.rowcount = 1

    def executemany(self, sql: str, params_seq: Any) -> None:
        self._log.append((" ".join(sql.split()), list(params_seq)))

    def fetchall(self) -> List[Any]:
        return list(self._rows)


class _FakeConnection:
    def __init__(self) -> None:
        self.closed = False
        self.tx_depth = 0
        self.commits = 0
        self.rollbacks = 0
        self.executed: List[Tuple[str, Any]] = []
        self.conflict_escalations: set[Tuple[str, str]] = set()

    @contextmanager
    def transaction(self):
        self.tx_depth += 1
        try:
            yield
            self.commits += 1
        except Exception:
            self.rollbacks += 1
            raise
        finally:
            self.tx_depth -= 1

    def cursor(self, row_factory: Any = None) -> _FakeCursor:
        return _FakeCursor(self.executed, self.conflict_escalations)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True


def _make_fake_pg_store() -> Tuple[PostgresPersistenceStore, _FakeConnection]:
    fake_conn = _FakeConnection()
    store = PostgresPersistenceStore.__new__(PostgresPersistenceStore)
    store.dsn = "postgresql://fake"
    store.db_path = "postgresql://neon"
    store._conn = fake_conn  # type: ignore[assignment]
    store._table_col_types = {
        "inventory_stock": {"stock_id": "text", "on_hand": "numeric", "reserved": "numeric"},
        "approval_requests": {"approval_id": "text", "status": "text", "escalated_level": "text"},
    }
    store._table_columns = {
        "inventory_stock": ["stock_id", "on_hand", "reserved"],
        "approval_requests": ["approval_id", "status", "escalated_level"],
    }
    store._pk_columns = {
        "inventory_stock": "stock_id",
        "approval_requests": "approval_id",
    }
    store._db_lock = threading.RLock()
    store._in_distributed_tx = False
    store._gov_db = None
    return store, fake_conn


def test_postgres_distributed_transaction_issues_sorted_advisory_and_for_update_locks() -> None:
    pg_store, fake_conn = _make_fake_pg_store()

    with pg_store.distributed_transaction(
        ["stock:T001:P02:MAT-1", "stock:T001:P01:MAT-1", "stock:T001:P01:MAT-1"],
        row_locks=[("inventory_stock", "INV-2"), ("inventory_stock", "INV-1")],
    ):
        assert pg_store._in_distributed_tx is True

    assert pg_store._in_distributed_tx is False
    assert fake_conn.commits == 1
    assert fake_conn.rollbacks == 0

    sqls = [s for s, _ in fake_conn.executed]
    advisory_calls = [p[0] for s, p in fake_conn.executed if "pg_advisory_xact_lock" in s]
    assert len(advisory_calls) == 2
    assert advisory_calls == [
        pg_store._advisory_lock_key("stock:T001:P01:MAT-1"),
        pg_store._advisory_lock_key("stock:T001:P02:MAT-1"),
    ]
    assert any('SELECT 1 FROM "public"."inventory_stock" WHERE "stock_id" = %s FOR UPDATE;' in s for s in sqls)

    # Atomic escalation deduplication in PostgreSQL
    assert pg_store.record_approval_escalation("APR-X", "L1", "T001", "2026-12-03T00:00:00Z") is True
    assert pg_store.record_approval_escalation("APR-X", "L1", "T001", "2026-12-03T00:00:01Z") is False
    assert pg_store.record_approval_escalation("APR-X", "L2", "T001", "2026-12-03T00:00:02Z") is True


def test_postgres_distributed_transaction_rolls_back_on_error() -> None:
    pg_store, fake_conn = _make_fake_pg_store()

    with pytest.raises(RuntimeError, match="boom"):
        with pg_store.distributed_transaction(["order:T001:ORD-1"], row_locks=[("approval_requests", "APR-1")]):
            raise RuntimeError("boom")

    assert pg_store._in_distributed_tx is False
    assert fake_conn.rollbacks == 1


def test_postgres_governance_fails_closed_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    pg_store, fake_conn = _make_fake_pg_store()

    def _raise_priv(*_args: Any, **_kwargs: Any) -> Any:
        raise psycopg.errors.InsufficientPrivilege("permission denied")

    class _PrivCursor(_FakeCursor):
        def execute(self, sql: str, params: Any = None) -> None:
            raise psycopg.errors.InsufficientPrivilege("permission denied")

    fake_conn.cursor = lambda row_factory=None: _PrivCursor(fake_conn.executed, fake_conn.conflict_escalations)  # type: ignore[method-assign]
    monkeypatch.setenv("SCM_ENV", "production")

    with pytest.raises(RuntimeError, match="SQLite governance fallback is disabled in production"):
        pg_store._ensure_governance_tables()


@pytest.mark.skipif(
    not POSTGRES_TEST_DSN,
    reason="POSTGRES_TEST_DSN is not set; skipping live PostgreSQL multi-worker concurrency tests.",
)
def test_live_postgres_multi_worker_escalation_and_approval_concurrency() -> None:
    uid = uuid.uuid4().hex[:8].upper()
    apr_id = f"APR-PG-{uid}"
    ctx_a = RequestContext(
        tenant_id="T001",
        allowed_tenants=["T001"],
        plant_id="P01",
        user_id="U-ADMIN-1",
        role="plant_head",
        permissions=["approval.decide", "approval.escalate", "system.all"],
        allowed_plants=["P01", "P02"],
    )
    ctx_b = RequestContext(
        tenant_id="T001",
        allowed_tenants=["T001"],
        plant_id="P01",
        user_id="U-ADMIN-2",
        role="plant_head",
        permissions=["approval.decide", "approval.escalate", "system.all"],
        allowed_plants=["P01", "P02"],
    )

    with psycopg.connect(POSTGRES_TEST_DSN, autocommit=False, connect_timeout=15) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO public.approval_requests
                    (approval_id, task_id, approver_user_id, subject_type, subject_id, amount, approval_level, status,
                     decision_reason, requested_at, response_at, due_at, escalated_at, tenant_id, plant_id, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
                    """,
                    (
                        apr_id,
                        f"TSK-{uid}",
                        "U-ADMIN-1",
                        "purchase_order",
                        f"PO-PG-{uid}",
                        1000,
                        "L1",
                        "pending",
                        "",
                        "2026-01-01T00:00:00Z",
                        None,
                        "2026-01-02T00:00:00Z",
                        None,
                        "T001",
                        "P01",
                        "2026-01-01T00:00:00Z",
                        "2026-01-01T00:00:00Z",
                    ),
                )

    def _open_worker() -> PlatformService:
        st = RelationalDataStore(database_url=POSTGRES_TEST_DSN)
        st.load_all()
        return PlatformService(st)

    with ThreadPoolExecutor(max_workers=2) as init_pool:
        w1_fut = init_pool.submit(_open_worker)
        w2_fut = init_pool.submit(_open_worker)
        worker_1 = w1_fut.result()
        worker_2 = w2_fut.result()

    try:
        def _run_esc(svc: PlatformService, ctx: RequestContext) -> Dict[str, Any]:
            return svc.escalate_overdue_approval(apr_id, ctx)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_run_esc, worker_1, ctx_a)
            f2 = pool.submit(_run_esc, worker_2, ctx_b)
            res1 = f1.result()
            res2 = f2.result()

        replays = [bool(res1.get("idempotentReplay")), bool(res2.get("idempotentReplay"))]
        assert sorted(replays) == [False, True]
        active_version = int(res1.get("version") or res2.get("version") or 2)

        def _run_decide(svc: PlatformService, ctx: RequestContext) -> str:
            try:
                svc.decide_approval(
                    apr_id,
                    {"decision": "APPROVE", "reason": "Concurrent PG test", "expectedVersion": active_version},
                    ctx,
                )
                return "APPROVED"
            except HttpError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            d1 = pool.submit(_run_decide, worker_1, ctx_a)
            d2 = pool.submit(_run_decide, worker_2, ctx_b)
            outcomes = sorted([d1.result(), d2.result()])

        assert outcomes == ["APPROVED", "VERSION_CONFLICT"]
    finally:
        worker_1.store.close()
        worker_2.store.close()
        with psycopg.connect(POSTGRES_TEST_DSN, autocommit=False, connect_timeout=15) as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM public.scm_approval_escalations WHERE approval_id = %s;", (apr_id,))
                    cur.execute("DELETE FROM public.scm_approval_metadata WHERE approval_id = %s;", (apr_id,))
                    cur.execute("DELETE FROM public.scm_entity_versions WHERE entity_key = %s;", (f"approval:{apr_id}",))
                    cur.execute("DELETE FROM public.approval_requests WHERE approval_id = %s;", (apr_id,))
