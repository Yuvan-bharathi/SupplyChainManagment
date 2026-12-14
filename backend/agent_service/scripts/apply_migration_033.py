"""Apply Migration 033 (foundation fixes & least-privilege grants) using ADMIN_DATABASE_URL."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

ROLE_NAME = "inventory_agent_service"


def _require_admin_url() -> str:
    url = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    if not url:
        raise RuntimeError(
            "ADMIN_DATABASE_URL (or OWNER_DATABASE_URL) environment variable is required to run DDL migrations."
        )
    return url


def apply_migration() -> None:
    """Apply migrations/033_foundation_fixes.sql as neondb_owner."""
    admin_url = _require_admin_url()
    settings = get_settings()
    mig_path = Path(__file__).resolve().parent.parent / "migrations" / "033_foundation_fixes.sql"
    sql_033 = mig_path.read_text(encoding="utf-8")

    print("1. Applying migrations/033_foundation_fixes.sql...")
    with psycopg.connect(admin_url) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(sql_033)

        cur.execute(
            sql.SQL("GRANT SELECT ON TABLE scm.plant_assignment_rules, scm.legacy_test_orders, scm.customers TO {}").format(
                sql.Identifier(ROLE_NAME)
            )
        )
        cur.execute(
            sql.SQL("GRANT SELECT, INSERT, UPDATE ON TABLE scm.product_aliases, scm.unmapped_product_queue TO {}").format(
                sql.Identifier(ROLE_NAME)
            )
        )
        cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION scm.fn_enqueue_order_event(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) TO {}").format(
                sql.Identifier(ROLE_NAME)
            )
        )
        cur.execute(sql.SQL("REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA scm FROM {}").format(sql.Identifier(ROLE_NAME)))

    print("2. Verifying permissions as inventory_agent_service...")
    with psycopg.connect(settings.effective_inventory_db_url) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM scm.plant_assignment_rules),
              (SELECT COUNT(*) FROM scm.product_aliases),
              (SELECT COUNT(*) FROM scm.unmapped_product_queue),
              (SELECT COUNT(*) FROM scm.legacy_test_orders),
              (SELECT COUNT(*) FROM scm.customers)
            """
        )
        counts = cur.fetchone()
        print(f"   [OK] rules,aliases,queue,legacy,customers = {counts}")


if __name__ == "__main__":
    apply_migration()
