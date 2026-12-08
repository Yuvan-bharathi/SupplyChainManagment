"""Stage 3.5D.13: Real PostgreSQL 16 integration tests for Phase 1 tenant isolation."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sys
import types
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest

try:
    import mcp.server.fastmcp  # type: ignore[import-untyped]
except Exception:  # pragma: no cover
    _fastmcp_mod = types.ModuleType("mcp.server.fastmcp")

    class _DummyFastMCP:
        def __init__(self, *_a, **_kw) -> None:
            pass

        def tool(self, *_a, **_kw):
            return lambda fn: fn

    _fastmcp_mod.FastMCP = _DummyFastMCP  # type: ignore[attr-defined]
    sys.modules.setdefault("mcp", types.ModuleType("mcp"))
    sys.modules.setdefault("mcp.server", types.ModuleType("mcp.server"))
    sys.modules["mcp.server.fastmcp"] = _fastmcp_mod

from src.agents.order_changes import service as oc_service
from src.agents.order_changes.detector import ChangeIntent
from src.mcp_servers import db_server
from src.platform.errors import AppError
from src.platform.test_db_guard import require_isolated_test_db
from src.services import customer_intake, intake_actions


MIGRATION_052 = Path(__file__).resolve().parents[1] / "migrations" / "052_processed_emails_quarantine_DRAFT.sql"


@pytest.fixture(scope="module")
def pg_phase1_env():
    admin_dsn, _ = require_isolated_test_db()
    db_name = f"scm_p1_{uuid.uuid4().hex[:8]}"

    with psycopg.connect(admin_dsn, autocommit=True) as root_conn:
        root_conn.execute(f'CREATE DATABASE "{db_name}";')

    base, _, qs = admin_dsn.partition("?")
    db_dsn = base.rsplit("/", 1)[0] + f"/{db_name}" + (f"?{qs}" if qs else "")

    try:
        with psycopg.connect(db_dsn, autocommit=True) as conn:
            for role in ("supply_chain_admin", "supply_chain_user"):
                conn.execute(
                    f"""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                            CREATE ROLE {role} LOGIN PASSWORD 'pw_{role}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
                        END IF;
                    END $$;
                    """
                )
            conn.execute("CREATE SCHEMA IF NOT EXISTS scm AUTHORIZATION supply_chain_admin;")
            conn.execute("ALTER SCHEMA public OWNER TO supply_chain_admin;")
            conn.execute("SET ROLE supply_chain_admin;")
            conn.execute(
                """
                CREATE TABLE public.processed_emails (
                    id BIGSERIAL PRIMARY KEY,
                    message_id TEXT UNIQUE NOT NULL,
                    sender TEXT NOT NULL,
                    subject TEXT,
                    received_at TIMESTAMPTZ,
                    classification TEXT NOT NULL CHECK (classification IN (
                        'order','enquiry','not_order','needs_review','error','order_change','supplier_update'
                    )),
                    processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );

                CREATE TABLE public.customer_orders (
                    id BIGSERIAL PRIMARY KEY,
                    order_id TEXT UNIQUE,
                    email_message_id TEXT UNIQUE REFERENCES public.processed_emails(message_id) ON DELETE SET NULL,
                    client_name TEXT,
                    po_number TEXT,
                    customer_po_no TEXT,
                    customer_tax_id TEXT,
                    currency TEXT,
                    currency_code TEXT,
                    total_amount DOUBLE PRECISION,
                    payment_terms TEXT,
                    ship_to TEXT,
                    ship_to_address TEXT,
                    requested_date TEXT,
                    status TEXT,
                    confidence NUMERIC,
                    raw_extraction JSONB,
                    customer_id TEXT,
                    tenant_id TEXT NOT NULL,
                    plant_id TEXT,
                    created_at TEXT
                );

                CREATE TABLE public.customer_order_items (
                    id BIGSERIAL PRIMARY KEY,
                    item_id TEXT NOT NULL,
                    order_id TEXT,
                    order_fk_id BIGINT REFERENCES public.customer_orders(id) ON DELETE CASCADE,
                    product_id TEXT,
                    sku TEXT,
                    product TEXT,
                    quantity BIGINT,
                    unit_price DOUBLE PRECISION,
                    line_total NUMERIC,
                    expected_delivery_date DATE,
                    tenant_id TEXT NOT NULL,
                    created_at TEXT
                );

                CREATE TABLE public.enquiries (
                    id BIGSERIAL PRIMARY KEY,
                    contact_email TEXT,
                    product TEXT,
                    status TEXT,
                    converted_order_id BIGINT
                );

                CREATE TABLE scm.customers (
                    customer_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    tenant_id TEXT NOT NULL
                );
                INSERT INTO scm.customers (customer_id, name, tenant_id) VALUES
                    ('CUS-T1', 'Acme Co', 'T001'),
                    ('CUS-T2', 'Acme Co', 'T002');

                CREATE TABLE scm.customer_account_controls (
                    customer_id TEXT PRIMARY KEY,
                    credit_hold BOOLEAN DEFAULT FALSE,
                    blocked BOOLEAN DEFAULT FALSE,
                    credit_limit NUMERIC DEFAULT 100000,
                    reason TEXT,
                    tenant_id TEXT NOT NULL
                );

                CREATE TABLE scm.agent_feedback (
                    feedback_id BIGSERIAL PRIMARY KEY,
                    agent TEXT,
                    feedback_type TEXT,
                    entity_type TEXT,
                    entity_id TEXT,
                    order_id TEXT,
                    field_name TEXT,
                    agent_value TEXT,
                    human_value TEXT,
                    agreed BOOLEAN,
                    reason TEXT,
                    agent_confidence NUMERIC,
                    actor TEXT,
                    context JSONB
                );

                CREATE TABLE scm.order_change_requests (
                    change_id TEXT PRIMARY KEY,
                    order_id TEXT,
                    status TEXT,
                    requested_changes JSONB DEFAULT '[]'::jsonb,
                    change_type TEXT DEFAULT 'date_change',
                    match_confidence NUMERIC,
                    impact JSONB DEFAULT '{}'::jsonb,
                    decided_by TEXT,
                    decided_at TIMESTAMPTZ,
                    applied_at TIMESTAMPTZ,
                    decision_note TEXT
                );

                CREATE VIEW scm.v_orders_unified AS
                SELECT COALESCE(NULLIF(order_id, ''), 'SO-E' || LPAD(id::text, 5, '0')) AS order_id,
                       tenant_id,
                       'intake'::text AS source
                FROM public.customer_orders;

                -- Enable FORCE RLS on tenant-scoped tables
                ALTER TABLE public.customer_orders ENABLE ROW LEVEL SECURITY;
                ALTER TABLE public.customer_orders FORCE ROW LEVEL SECURITY;
                CREATE POLICY tenant_isolation_policy ON public.customer_orders FOR ALL
                    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
                    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

                ALTER TABLE public.customer_order_items ENABLE ROW LEVEL SECURITY;
                ALTER TABLE public.customer_order_items FORCE ROW LEVEL SECURITY;
                CREATE POLICY tenant_isolation_policy ON public.customer_order_items FOR ALL
                    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
                    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

                ALTER TABLE scm.customers ENABLE ROW LEVEL SECURITY;
                ALTER TABLE scm.customers FORCE ROW LEVEL SECURITY;
                CREATE POLICY tenant_isolation_policy ON scm.customers FOR ALL
                    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
                    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

                ALTER TABLE scm.customer_account_controls ENABLE ROW LEVEL SECURITY;
                ALTER TABLE scm.customer_account_controls FORCE ROW LEVEL SECURITY;
                CREATE POLICY tenant_isolation_policy ON scm.customer_account_controls FOR ALL
                    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
                    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

                GRANT USAGE ON SCHEMA scm TO supply_chain_user;
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.customer_orders, public.customer_order_items, public.enquiries TO supply_chain_user;
                GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO supply_chain_user;
                GRANT SELECT ON scm.customers, scm.customer_account_controls, scm.v_orders_unified TO supply_chain_user;
                GRANT SELECT, INSERT, UPDATE ON scm.agent_feedback, scm.order_change_requests TO supply_chain_user;
                GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO supply_chain_user;
                """
            )
            conn.execute(MIGRATION_052.read_text(encoding="utf-8"))
            conn.execute("RESET ROLE;")

        yield {"db_dsn": db_dsn}
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as root_conn:
            root_conn.execute(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{db_name}' AND pid <> pg_backend_pid();"
            )
            root_conn.execute(f'DROP DATABASE IF EXISTS "{db_name}";')


def _runtime_conn(db_dsn: str):
    @contextmanager
    def _ctx():
        with psycopg.connect(db_dsn, autocommit=True) as conn:
            conn.execute("SET ROLE supply_chain_user;")
            yield conn

    return _ctx


def _order_payload(msg_id: str, po_no: str = "PO-PG-1") -> dict:
    return {
        "email_message_id": msg_id,
        "sender": "buyer@acme.example",
        "subject": po_no,
        "received_at": "2026-12-08T05:00:00Z",
        "client_name": "Acme Co",
        "po_number": po_no,
        "currency": "INR",
        "status": "extracted",
        "confidence": 0.95,
        "raw_extraction": {"notes": []},
        "items": [
            {"sku": "SKU-1", "product": "Valve", "quantity": 5, "unit_price": 100.0, "line_total": 500.0}
        ],
    }


def test_pg_quarantine_idempotency_and_zero_order_writes(pg_phase1_env, monkeypatch: pytest.MonkeyPatch) -> None:
    db_dsn = pg_phase1_env["db_dsn"]
    monkeypatch.setattr(db_server, "get_db_connection", _runtime_conn(db_dsn))
    monkeypatch.setattr(db_server.settings, "intake_tenant_id", "")
    monkeypatch.setattr(db_server.settings, "intake_mailbox_tenants_json", "")
    monkeypatch.setattr(db_server.settings, "imap_user", "unmapped@gwc.example")

    msg_id = "<pg-quarantine-1@acme.example>"
    res1 = db_server.save_order(_order_payload(msg_id))
    res2 = db_server.save_order(_order_payload(msg_id))
    assert res1["status"] == "quarantined"
    assert res2["status"] == "quarantined"

    with psycopg.connect(db_dsn) as conn:
        pe_rows = conn.execute(
            "SELECT classification, mailbox_user, quarantine_reason FROM public.processed_emails WHERE message_id = %s;",
            (msg_id,),
        ).fetchall()
        assert pe_rows == [("unassigned_tenant", "unmapped@gwc.example", "missing_verified_tenant_mapping")]
        assert conn.execute("SELECT count(*) FROM public.customer_orders;").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM public.customer_order_items;").fetchone()[0] == 0


def test_pg_mapped_save_order_enrichment_rollback_and_cross_tenant(pg_phase1_env, monkeypatch: pytest.MonkeyPatch) -> None:
    db_dsn = pg_phase1_env["db_dsn"]
    monkeypatch.setattr(db_server, "get_db_connection", _runtime_conn(db_dsn))
    monkeypatch.setattr("src.platform.db.connection", _runtime_conn(db_dsn))
    monkeypatch.setattr(intake_actions, "connection", _runtime_conn(db_dsn))
    monkeypatch.setattr(oc_service, "connection", _runtime_conn(db_dsn))
    monkeypatch.setattr(
        "src.services.feedback.record_feedback",
        lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(intake_actions, "record_feedback", lambda *_a, **_kw: None)

    def _fetch_one(sql: str, params=None):
        with _runtime_conn(db_dsn)() as c, c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            r = cur.fetchone()
            return dict(r) if r else None

    def _fetch_all(sql: str, params=None):
        with _runtime_conn(db_dsn)() as c, c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]

    monkeypatch.setattr(oc_service, "fetch_one", _fetch_one)
    monkeypatch.setattr(oc_service, "fetch_all", _fetch_all)

    # 1. Mapped T001 save_order -> tenant_id populated on order + item, enrichment matched CUS-T1
    msg_t1 = "<pg-t1-order@acme.example>"
    saved = db_server.save_order(_order_payload(msg_t1, "PO-PG-T1"), verified_tenant_id="T001", mailbox_user="t1@gwc.example")
    assert saved["order_id"] >= 1

    with psycopg.connect(db_dsn, autocommit=True) as conn:
        conn.execute("SET ROLE supply_chain_user;")
        with conn.transaction():
            # Without app.tenant_id, supply_chain_user sees 0 orders
            assert conn.execute("SELECT count(*) FROM public.customer_orders;").fetchone()[0] == 0
        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', 'T002', true);")
            assert conn.execute("SELECT count(*) FROM public.customer_orders;").fetchone()[0] == 0
        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', 'T001', true);")
            o = conn.execute(
                "SELECT order_id, tenant_id, customer_id, plant_id FROM public.customer_orders WHERE email_message_id = %s;",
                (msg_t1,),
            ).fetchone()
            assert o == ("SO-E00001", "T001", "CUS-T1", None)
            it = conn.execute(
                "SELECT tenant_id FROM public.customer_order_items WHERE order_id = 'SO-E00001';"
            ).fetchone()
            assert it == ("T001",)

    # 2. Item insertion failure rolls back entire transaction (order + processed_emails)
    bad_payload = _order_payload("<pg-rollback-1@acme.example>", "PO-ROLLBACK")
    bad_payload["items"][0]["product"] = "x"
    # Trigger DB constraint/type failure on item insert via invalid date
    bad_payload["items"][0]["expected_delivery_date"] = "2026-12-31"
    # Use a connection wrapper that raises on customer_order_items insert to verify real PG rollback
    orig_conn = _runtime_conn(db_dsn)

    @contextmanager
    def _failing_item_conn():
        with orig_conn() as c:
            orig_cursor = c.cursor

            class _WrapCur:
                def __init__(self, inner):
                    self._inner = inner

                def __enter__(self):
                    self._inner.__enter__()
                    return self

                def __exit__(self, *a):
                    return self._inner.__exit__(*a)

                def execute(self, sql, params=None):
                    if "INSERT INTO public.customer_order_items" in sql:
                        raise psycopg.errors.RaiseException("Simulated PG item insert error")
                    return self._inner.execute(sql, params)

                def fetchone(self):
                    return self._inner.fetchone()

            c.cursor = lambda *a, **kw: _WrapCur(orig_cursor(*a, **kw))
            yield c

    monkeypatch.setattr(db_server, "get_db_connection", _failing_item_conn)
    with pytest.raises(psycopg.errors.RaiseException):
        db_server.save_order(bad_payload, verified_tenant_id="T001")

    with psycopg.connect(db_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM public.processed_emails WHERE message_id = '<pg-rollback-1@acme.example>';").fetchone()[0] == 0

    # 3. Cross-tenant rejection in intake_actions (T002 cannot mutate or reclassify T001)
    with pytest.raises(AppError):
        intake_actions.correct_order_fields(
            order_id="SO-E00001",
            header={"po_number": "PO-HIJACK"},
            items=[],
            actor="USR-T2",
            tenant_id="T002",
        )
    with pytest.raises(AppError):
        intake_actions.reclassify_email(
            message_id=msg_t1,
            classification="not_order",
            actor="USR-T2",
            reason="cross-tenant attempt",
            tenant_id="T002",
        )

    # 4. Cross-tenant rejection in order_changes (match_order + assign_order)
    with psycopg.connect(db_dsn, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO scm.order_change_requests (change_id, status) VALUES ('CHG-PG-1', 'unmatched');"
        )
    intent = ChangeIntent(is_change=True, order_refs=["SO-E00001"], po_numbers=[], confidence=0.95, signals=[])
    assert oc_service.match_order(intent, "buyer@acme.example", tenant_id="T002")[0] is None
    with pytest.raises(AppError):
        oc_service.assign_order(change_id="CHG-PG-1", order_id="SO-E00001", actor="USR-T2", tenant_id="T002")


def test_scripts_refuse_neon_before_database_access(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://u:p@ep-abc.neon.tech/db?sslmode=require")
    monkeypatch.setenv("TEST_TENANT_ID", "T001")

    # Stub langchain_core only if absent in the Python 3.12 test runner so script imports succeed
    if "langchain_core" not in sys.modules:
        lc = types.ModuleType("langchain_core")
        lc_msg = types.ModuleType("langchain_core.messages")
        lc_msg.AIMessage = object  # type: ignore[attr-defined]
        lc_msg.HumanMessage = object  # type: ignore[attr-defined]
        lc_msg.ToolMessage = object  # type: ignore[attr-defined]
        lc_msg.SystemMessage = object  # type: ignore[attr-defined]
        lc_tools = types.ModuleType("langchain_core.tools")
        lc_tools.tool = lambda *a, **kw: (lambda fn: fn)  # type: ignore[attr-defined]
        sys.modules["langchain_core"] = lc
        sys.modules["langchain_core.messages"] = lc_msg
        sys.modules["langchain_core.tools"] = lc_tools

    from scripts import seed_scenario_fixtures

    with pytest.raises(RuntimeError, match="Neon"):
        seed_scenario_fixtures.seed_fixtures()

    for script_path in (
        "scripts/e2e_dry_flow.py",
        "scripts/demo_s1_s3_s5_timeline.py",
        "scripts/benchmark_latency.py",
        "scripts/demo_web_ui.py",
        "tests/test_event_driven.py",
        "tests/test_downstream_e2e_15.py",
        "tests/test_hardening.py",
        "tests/test_inventory_scenarios.py",
    ):
        src = (Path(__file__).resolve().parents[1] / script_path).read_text(encoding="utf-8")
        assert "require_isolated_test_db" in src, script_path
