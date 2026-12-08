"""Stage 3.5D.6: Local PostgreSQL RLS, SECURITY DEFINER, and outbox crash-recovery tests.

Requires a disposable local PostgreSQL instance via LOCAL_TEST_POSTGRES_DSN
(e.g. postgresql://postgres:postgres@127.0.0.1:55432/postgres).
Explicitly refuses any Neon / remote production DSN.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import time
import uuid

import psycopg
import pytest


MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
MIGRATION_006 = MIGRATIONS_DIR / "006_po_documents_extraction_DRAFT.sql"


def _get_local_pg_dsn() -> str:
    dsn = os.environ.get("LOCAL_TEST_POSTGRES_DSN", "").strip()
    if not dsn:
        pytest.skip("LOCAL_TEST_POSTGRES_DSN not set (local PostgreSQL/Docker not running).")
    lowered = dsn.lower()
    if "neon.tech" in lowered or ("sslmode=require" in lowered and "localhost" not in lowered and "127.0.0.1" not in lowered):
        raise RuntimeError("Refusing to run disposable PostgreSQL tests against a non-local/Neon DSN.")
    return dsn


@pytest.fixture(scope="module")
def pg_schema_env():
    admin_dsn = _get_local_pg_dsn()
    schema_suffix = uuid.uuid4().hex[:8]
    db_name = f"scm_35d6_{schema_suffix}"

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
                            CREATE ROLE {role} LOGIN PASSWORD 'test_pw_{role}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
                        END IF;
                    END $$;
                    """
                )
            conn.execute("CREATE SCHEMA IF NOT EXISTS scm AUTHORIZATION supply_chain_admin;")
            conn.execute("ALTER SCHEMA public OWNER TO supply_chain_admin;")
            conn.execute(
                """
                CREATE TABLE public.customer_orders (
                    order_id TEXT PRIMARY KEY,
                    tenant_id TEXT
                );
                ALTER TABLE public.customer_orders OWNER TO supply_chain_admin;
                INSERT INTO public.customer_orders (order_id, tenant_id) VALUES
                    ('SO-T1', 'T001'),
                    ('SO-NULL', NULL);

                CREATE TABLE scm.order_events (
                    event_id BIGSERIAL PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    order_id TEXT,
                    dedupe_key TEXT UNIQUE NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INT NOT NULL DEFAULT 0,
                    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    payload JSONB NOT NULL DEFAULT '{}'::jsonb
                );
                ALTER TABLE scm.order_events OWNER TO supply_chain_admin;
                INSERT INTO scm.order_events (event_type, order_id, dedupe_key, status) VALUES
                    ('order_created', 'SO-T1', 'k-t1', 'done'),
                    ('order_created', 'SO-NULL', 'k-null', 'done'),
                    ('order_created', 'SO-EVTEST-1', 'k-evtest', 'done');
                """
            )

            # Simulate 003 running before 006, then apply 006 as supply_chain_admin
            conn.execute("SET ROLE supply_chain_admin;")
            conn.execute(
                """
                ALTER TABLE public.customer_orders ENABLE ROW LEVEL SECURITY;
                ALTER TABLE public.customer_orders FORCE ROW LEVEL SECURITY;
                CREATE POLICY tenant_isolation_policy ON public.customer_orders FOR ALL
                    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
                    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
                """
            )
            conn.execute(MIGRATION_006.read_text(encoding="utf-8"))
            conn.execute("RESET ROLE;")

        yield {"root_dsn": db_dsn}
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as root_conn:
            root_conn.execute(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{db_name}' AND pid <> pg_backend_pid();"
            )
            root_conn.execute(f'DROP DATABASE IF EXISTS "{db_name}";')


def _connect_as(db_dsn: str, role: str) -> psycopg.Connection:
    # autocommit=True keeps SET ROLE session-scoped without opening an implicit outer transaction,
    # so every `with conn.transaction():` block is a true independent PostgreSQL transaction.
    conn = psycopg.connect(db_dsn, autocommit=True)
    conn.execute(f"SET ROLE {role};")
    return conn


def test_pg_security_definer_ownership_rls_grants_and_safe_backfill(pg_schema_env) -> None:
    db_dsn = pg_schema_env["root_dsn"]
    with _connect_as(db_dsn, "supply_chain_admin") as conn:
        # 1. Runtime role is NOSUPERUSER + NOBYPASSRLS
        r_user = conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'supply_chain_user';"
        ).fetchone()
        assert r_user == (False, False)

        # 2. RLS flags: FORCE on 3 PO tables, NO FORCE on po_extraction_outbox after 003 -> 006
        rls = conn.execute(
            """
            SELECT c.relname, pg_get_userbyid(c.relowner), c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname IN ('po_documents', 'po_extractions', 'po_extraction_fields', 'po_extraction_outbox')
            ORDER BY c.relname;
            """
        ).fetchall()
        assert rls == [
            ("po_documents", "supply_chain_admin", True, True),
            ("po_extraction_fields", "supply_chain_admin", True, True),
            ("po_extraction_outbox", "supply_chain_admin", True, False),
            ("po_extractions", "supply_chain_admin", True, True),
        ]

        # 3. SECURITY DEFINER functions: owner, prosecdef, search_path, PUBLIC revoked, runtime EXECUTE granted
        fns = conn.execute(
            """
            SELECT p.proname, pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig,
                   has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec,
                   has_function_privilege('supply_chain_user', p.oid, 'EXECUTE') AS user_exec
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
              AND p.proname IN (
                  'claim_po_extraction_outbox_batch',
                  'mark_po_extraction_outbox_published',
                  'mark_po_extraction_outbox_retry_or_failed'
              )
            ORDER BY p.proname;
            """
        ).fetchall()
        assert len(fns) == 3
        for name, owner, secdef, proconfig, pub_exec, user_exec in fns:
            assert owner == "supply_chain_admin", name
            assert secdef is True, name
            assert "search_path=public, pg_temp" in (proconfig or []), name
            assert pub_exec is False, f"PUBLIC should not execute {name}"
            assert user_exec is True, f"supply_chain_user should execute {name}"

        # 4. scm.order_events has no RLS and migration 006 preserves NULL on historical rows
        ev_rls = conn.execute(
            """
            SELECT c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'scm' AND c.relname = 'order_events';
            """
        ).fetchone()
        assert ev_rls == (False, False)
        ev_rows = conn.execute("SELECT dedupe_key, tenant_id FROM scm.order_events ORDER BY dedupe_key;").fetchall()
        assert ev_rows == [("k-evtest", None), ("k-null", None), ("k-t1", None)]

        # 5. Separately controlled per-tenant backfill with explicit app.tenant_id maps only verified T001 rows
        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', 'T001', true);")
            conn.execute(
                """
                UPDATE scm.order_events e
                SET tenant_id = o.tenant_id
                FROM public.customer_orders o
                WHERE e.tenant_id IS NULL
                  AND e.order_id = o.order_id
                  AND o.tenant_id IS NOT NULL;
                """
            )
        ev_after = conn.execute("SELECT dedupe_key, tenant_id FROM scm.order_events ORDER BY dedupe_key;").fetchall()
        assert ev_after == [("k-evtest", None), ("k-null", None), ("k-t1", "T001")]


def test_pg_rls_isolation_and_cross_tenant_blocks(pg_schema_env) -> None:
    db_dsn = pg_schema_env["root_dsn"]
    with _connect_as(db_dsn, "supply_chain_user") as conn:
        assert conn.execute("SELECT current_user;").fetchone()[0] == "supply_chain_user"

        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', 'T001', true);")
            conn.execute(
                """
                INSERT INTO public.po_documents (
                    document_id, tenant_id, plant_id, intake_channel, filename,
                    file_sha256, storage_uri, object_key, mime_type, size_bytes, created_by
                ) VALUES ('DOC-PG-1', 'T001', 'P01', 'upload', 'a.pdf', 'sha-pg-1', 'gs://b/k', 'T001/DOC-PG-1/a.pdf', 'application/pdf', 10, 'USR-1');
                """
            )
            conn.execute(
                """
                INSERT INTO public.po_extraction_outbox (
                    tenant_id, plant_id, document_id, object_key, sha256, dedupe_key
                ) VALUES ('T001', 'P01', 'DOC-PG-1', 'T001/DOC-PG-1/a.pdf', 'sha-pg-1', 'dedupe-pg-1');
                """
            )

        # Without app.tenant_id set (next independent transaction), supply_chain_user sees 0 rows
        with conn.transaction():
            assert conn.execute("SELECT NULLIF(current_setting('app.tenant_id', true), '');").fetchone()[0] is None
            assert conn.execute("SELECT count(*) FROM public.po_documents;").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM public.po_extraction_outbox;").fetchone()[0] == 0

        # Under T002, supply_chain_user cannot read T001 or insert a T001-linked child row
        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', 'T002', true);")
            assert conn.execute("SELECT count(*) FROM public.po_documents;").fetchone()[0] == 0
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                conn.execute(
                    """
                    INSERT INTO public.po_extractions (
                        extraction_id, tenant_id, document_id, extractor_provider, extractor_version, status
                    ) VALUES ('EXT-CROSS', 'T002', 'DOC-PG-1', 'local', '1.0', 'EXTRACTED');
                    """
                )


def test_pg_outbox_crash_recovery_stale_token_and_concurrency(pg_schema_env) -> None:
    db_dsn = pg_schema_env["root_dsn"]
    with _connect_as(db_dsn, "supply_chain_user") as conn:
        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', 'T001', true);")
            conn.execute(
                """
                INSERT INTO public.po_documents (
                    document_id, tenant_id, plant_id, intake_channel, filename,
                    file_sha256, storage_uri, object_key, mime_type, size_bytes, created_by
                ) VALUES
                    ('DOC-PG-2', 'T001', 'P01', 'upload', 'b.pdf', 'sha-pg-2', 'gs://b/k2', 'T001/DOC-PG-2/b.pdf', 'application/pdf', 10, 'USR-1'),
                    ('DOC-PG-3', 'T001', 'P01', 'upload', 'c.pdf', 'sha-pg-3', 'gs://b/k3', 'T001/DOC-PG-3/c.pdf', 'application/pdf', 10, 'USR-1');
                """
            )
            conn.execute(
                """
                INSERT INTO public.po_extraction_outbox (
                    tenant_id, plant_id, document_id, object_key, sha256, dedupe_key, max_attempts
                ) VALUES
                    ('T001', 'P01', 'DOC-PG-2', 'T001/DOC-PG-2/b.pdf', 'sha-pg-2', 'dedupe-pg-2', 2),
                    ('T001', 'P01', 'DOC-PG-3', 'T001/DOC-PG-3/c.pdf', 'sha-pg-3', 'dedupe-pg-3', 3);
                """
            )

        # Worker A claims both rows with 5s lease and NO app.tenant_id set
        with conn.transaction():
            claimed = conn.execute("SELECT * FROM public.claim_po_extraction_outbox_batch(10, 5);").fetchall()
            by_doc = {r[3]: r for r in claimed}
            assert "DOC-PG-2" in by_doc and by_doc["DOC-PG-2"][7] == 1
            assert "DOC-PG-3" in by_doc and by_doc["DOC-PG-3"][7] == 1
            ev2_id, tok2_v1 = by_doc["DOC-PG-2"][0], by_doc["DOC-PG-2"][9]
            ev3_id, tok3_v1 = by_doc["DOC-PG-3"][0], by_doc["DOC-PG-3"][9]
            assert tok2_v1 and tok3_v1

        # Concurrent workers see nothing eligible while leases are active
        def _worker_claim() -> list:
            with _connect_as(db_dsn, "supply_chain_user") as c2:
                with c2.transaction():
                    return c2.execute("SELECT * FROM public.claim_po_extraction_outbox_batch(10, 5);").fetchall()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = [f.result() for f in (pool.submit(_worker_claim), pool.submit(_worker_claim))]
        assert all(not any(r[3] in ("DOC-PG-2", "DOC-PG-3") for r in batch) for batch in res)

        # Normal retry + publish flow on DOC-PG-3 with valid lease_token
        with conn.transaction():
            retry_status = conn.execute(
                "SELECT public.mark_po_extraction_outbox_retry_or_failed(%s, 'T001', %s, 'Transient PubSub 503', 5);",
                (ev3_id, tok3_v1),
            ).fetchone()[0]
            assert retry_status == "pending"

        # Wait 5.2s: DOC-PG-2 lease expires (attempt 1 -> 2), DOC-PG-3 backoff expires (attempt 1 -> 2)
        time.sleep(5.2)
        with conn.transaction():
            reclaimed = conn.execute("SELECT * FROM public.claim_po_extraction_outbox_batch(10, 5);").fetchall()
            by_doc_2 = {r[3]: r for r in reclaimed}
            assert by_doc_2["DOC-PG-2"][0] == ev2_id and by_doc_2["DOC-PG-2"][7] == 2
            assert by_doc_2["DOC-PG-3"][0] == ev3_id and by_doc_2["DOC-PG-3"][7] == 2
            tok2_v2 = by_doc_2["DOC-PG-2"][9]
            tok3_v2 = by_doc_2["DOC-PG-3"][9]
            assert tok2_v2 != tok2_v1
            assert tok3_v2 != tok3_v1

        # Stale Worker A (with old tok2_v1 / tok3_v1) CANNOT publish or retry newer claims!
        with conn.transaction():
            assert conn.execute(
                "SELECT public.mark_po_extraction_outbox_published(%s, 'T001', %s, 'msg-stale');",
                (ev2_id, tok2_v1),
            ).fetchone()[0] is False
            assert conn.execute(
                "SELECT public.mark_po_extraction_outbox_retry_or_failed(%s, 'T001', %s, 'stale err', 5);",
                (ev2_id, tok2_v1),
            ).fetchone()[0] is None

        # Worker B publishes DOC-PG-3 using its valid tok3_v2
        with conn.transaction():
            assert conn.execute(
                "SELECT public.mark_po_extraction_outbox_published(%s, 'T001', %s, 'pubsub-msg-3');",
                (ev3_id, tok3_v2),
            ).fetchone()[0] is True

        # Wait 5.2s for DOC-PG-2's final-attempt lease to expire -> next claim transitions it to terminal 'failed'
        time.sleep(5.2)
        with conn.transaction():
            conn.execute("SELECT * FROM public.claim_po_extraction_outbox_batch(10, 5);").fetchall()

        with conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', 'T001', true);")
            row2 = conn.execute(
                "SELECT status, attempts, lease_until, lease_token, last_error FROM public.po_extraction_outbox WHERE event_id = %s;",
                (ev2_id,),
            ).fetchone()
            assert row2[0] == "failed"
            assert row2[1] == 2
            assert row2[2] is None
            assert row2[3] is None
            assert "max_attempts" in (row2[4] or "")

            row3 = conn.execute(
                "SELECT status, pubsub_message_id, lease_until, lease_token FROM public.po_extraction_outbox WHERE event_id = %s;",
                (ev3_id,),
            ).fetchone()
            assert row3 == ("published", "pubsub-msg-3", None, None)
