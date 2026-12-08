from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

import pytest


MIGRATION_006 = Path(__file__).resolve().parents[1] / "migrations" / "006_po_documents_extraction_DRAFT.sql"


def test_migration_006_sql_security_and_integrity_clauses() -> None:
    sql = MIGRATION_006.read_text(encoding="utf-8")

    # Execution role & draft guard
    assert "DRAFT ONLY" in sql
    assert "supply_chain_admin" in sql

    # All 4 tables + composite tenant-aware FKs & matching unique constraints
    for tbl in (
        "public.po_documents",
        "public.po_extractions",
        "public.po_extraction_fields",
        "public.po_extraction_outbox",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {tbl}" in sql

    assert "CONSTRAINT uq_po_documents_tenant_doc UNIQUE (tenant_id, document_id)" in sql
    assert "CONSTRAINT uq_po_extractions_tenant_ext UNIQUE (tenant_id, extraction_id)" in sql
    assert "CONSTRAINT uq_po_extraction_fields_ext_path UNIQUE (extraction_id, field_path)" in sql
    assert "FOREIGN KEY (tenant_id, document_id)\n        REFERENCES public.po_documents (tenant_id, document_id)" in sql
    assert "FOREIGN KEY (tenant_id, extraction_id)\n        REFERENCES public.po_extractions (tenant_id, extraction_id)" in sql

    # RLS: FORCE on po_documents/po_extractions/po_extraction_fields; NO FORCE on po_extraction_outbox
    for tbl in ("public.po_documents", "public.po_extractions", "public.po_extraction_fields"):
        assert f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;" in sql
        assert f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;" in sql
    assert "ALTER TABLE public.po_extraction_outbox ENABLE ROW LEVEL SECURITY;" in sql
    assert "ALTER TABLE public.po_extraction_outbox NO FORCE ROW LEVEL SECURITY;" in sql

    # SECURITY DEFINER functions, search_path, PUBLIC revoke, supply_chain_user grants
    for fn in (
        "public.claim_po_extraction_outbox_batch",
        "public.mark_po_extraction_outbox_published",
        "public.mark_po_extraction_outbox_retry_or_failed",
    ):
        assert f"CREATE OR REPLACE FUNCTION {fn}" in sql
        assert f"REVOKE ALL ON FUNCTION {fn}" in sql
        assert f"GRANT EXECUTE ON FUNCTION {fn}" in sql

    assert sql.count("\nSECURITY DEFINER\n") == 3
    assert sql.count("\nSET search_path = public, pg_temp\n") == 3
    assert "GRANT USAGE, SELECT ON SEQUENCE public.po_extraction_outbox_event_id_seq TO supply_chain_user;" in sql

    # Outbox claim bounds, skip locked, lease expiry, max_attempts
    assert "LEAST(GREATEST(COALESCE(p_limit, 25), 1), 100)" in sql
    assert "LEAST(GREATEST(COALESCE(p_lease_seconds, 60), 5), 300)" in sql
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "o.attempts < o.max_attempts" in sql
    assert "o.lease_until IS NOT NULL AND o.lease_until <= now()" in sql
    assert "AND o.attempts >= o.max_attempts;" in sql
    assert "Processing lease expired at max_attempts" in sql
    assert "lease_token" in sql
    assert "o.lease_token = p_lease_token" in sql

    # scm.order_events: nullable, no fallback tenant, no RLS
    assert "ALTER TABLE scm.order_events\n    ADD COLUMN IF NOT EXISTS tenant_id TEXT;" in sql
    assert "'T001'" not in sql
    assert "ENABLE ROW LEVEL SECURITY" not in sql.split("ALTER TABLE scm.order_events")[1]


def _create_sqlite_po_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(
        """
        CREATE TABLE po_documents (
            document_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            plant_id TEXT NOT NULL,
            file_sha256 TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'STORED',
            UNIQUE (tenant_id, file_sha256),
            UNIQUE (tenant_id, document_id)
        );

        CREATE TABLE po_extractions (
            extraction_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            attempt_no INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL,
            UNIQUE (tenant_id, extraction_id),
            UNIQUE (tenant_id, document_id, attempt_no),
            FOREIGN KEY (tenant_id, document_id)
                REFERENCES po_documents (tenant_id, document_id) ON DELETE RESTRICT
        );

        CREATE TABLE po_extraction_fields (
            field_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            extraction_id TEXT NOT NULL,
            field_path TEXT NOT NULL,
            extracted_value TEXT,
            UNIQUE (extraction_id, field_path),
            FOREIGN KEY (tenant_id, extraction_id)
                REFERENCES po_extractions (tenant_id, extraction_id) ON DELETE RESTRICT
        );

        CREATE TABLE po_extraction_outbox (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            dedupe_key TEXT UNIQUE NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 2,
            next_attempt_at TEXT NOT NULL,
            lease_until TEXT,
            last_error TEXT,
            FOREIGN KEY (tenant_id, document_id)
                REFERENCES po_documents (tenant_id, document_id) ON DELETE RESTRICT
        );
        """
    )


def test_composite_tenant_foreign_keys_block_cross_tenant_references() -> None:
    conn = sqlite3.connect(":memory:")
    _create_sqlite_po_schema(conn)

    conn.execute(
        "INSERT INTO po_documents (document_id, tenant_id, plant_id, file_sha256) VALUES (?, ?, ?, ?)",
        ("DOC-T1", "T001", "P01", "sha-1"),
    )
    conn.execute(
        "INSERT INTO po_extractions (extraction_id, tenant_id, document_id, attempt_no, status) VALUES (?, ?, ?, ?, ?)",
        ("EXT-T1", "T001", "DOC-T1", 1, "EXTRACTED"),
    )

    # Cross-tenant extraction referencing T001 document under T002 -> rejected
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO po_extractions (extraction_id, tenant_id, document_id, attempt_no, status) VALUES (?, ?, ?, ?, ?)",
            ("EXT-CROSS", "T002", "DOC-T1", 1, "EXTRACTED"),
        )

    # Cross-tenant field referencing T001 extraction under T002 -> rejected
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO po_extraction_fields (field_id, tenant_id, extraction_id, field_path, extracted_value) VALUES (?, ?, ?, ?, ?)",
            ("FLD-CROSS", "T002", "EXT-T1", "header.po_number", "PO-1"),
        )

    # Cross-tenant outbox row referencing T001 document under T002 -> rejected
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO po_extraction_outbox (tenant_id, document_id, dedupe_key, next_attempt_at) VALUES (?, ?, ?, ?)",
            ("T002", "DOC-T1", "dedupe-cross", datetime.now(timezone.utc).isoformat()),
        )
    conn.close()


def test_outbox_lease_expiry_retry_and_terminal_failure_lifecycle() -> None:
    conn = sqlite3.connect(":memory:")
    _create_sqlite_po_schema(conn)
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)

    conn.execute(
        "INSERT INTO po_documents (document_id, tenant_id, plant_id, file_sha256) VALUES (?, ?, ?, ?)",
        ("DOC-1", "T001", "P01", "sha-o1"),
    )
    conn.execute(
        "INSERT INTO po_extraction_outbox (tenant_id, document_id, dedupe_key, status, attempts, max_attempts, next_attempt_at) VALUES (?, ?, ?, 'pending', 0, 2, ?)",
        ("T001", "DOC-1", "k-1", now.isoformat()),
    )

    def _claim(at_time: datetime, lease_seconds: int = 60) -> list[tuple]:
        cur = conn.execute(
            """
            SELECT event_id, attempts, max_attempts
            FROM po_extraction_outbox
            WHERE attempts < max_attempts
              AND (
                (status = 'pending' AND next_attempt_at <= ?)
                OR (status = 'processing' AND lease_until IS NOT NULL AND lease_until <= ?)
              )
            ORDER BY next_attempt_at, event_id
            LIMIT 10
            """,
            (at_time.isoformat(), at_time.isoformat()),
        )
        rows = cur.fetchall()
        claimed = []
        for event_id, attempts, max_attempts in rows:
            lease_until = (at_time + timedelta(seconds=lease_seconds)).isoformat()
            conn.execute(
                "UPDATE po_extraction_outbox SET status = 'processing', attempts = ?, lease_until = ? WHERE event_id = ?",
                (attempts + 1, lease_until, event_id),
            )
            claimed.append((event_id, attempts + 1, max_attempts))
        return claimed

    # Worker 1 claims attempt 1; Worker 2 immediately sees nothing eligible
    assert _claim(now, lease_seconds=60) == [(1, 1, 2)]
    assert _claim(now + timedelta(seconds=10), lease_seconds=60) == []

    # Lease expires after 60s -> reclaimed as attempt 2
    assert _claim(now + timedelta(seconds=61), lease_seconds=60) == [(1, 2, 2)]

    # Attempt 2 fails -> attempts == max_attempts (2) -> terminal 'failed'
    conn.execute(
        """
        UPDATE po_extraction_outbox
        SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'pending' END,
            lease_until = NULL,
            last_error = ?
        WHERE event_id = 1 AND status = 'processing'
        """,
        ("Pub/Sub timeout",),
    )
    row = conn.execute("SELECT status, attempts, lease_until, last_error FROM po_extraction_outbox WHERE event_id = 1").fetchone()
    assert row == ("failed", 2, None, "Pub/Sub timeout")

    # Terminal 'failed' row is never reclaimed
    assert _claim(now + timedelta(minutes=10)) == []
    conn.close()
