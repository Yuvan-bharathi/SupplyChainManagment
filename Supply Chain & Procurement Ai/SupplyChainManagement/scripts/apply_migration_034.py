"""Apply Migration 034 (inventory_lots, agent_calls.lot_id, donor_reallocated event, synthetic plant rules)."""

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
    """Apply migrations/034_lot_model_and_donor_rerun.sql as neondb_owner."""
    admin_url = _require_admin_url()
    settings = get_settings()
    mig_path = Path(__file__).resolve().parent.parent / "migrations" / "034_lot_model_and_donor_rerun.sql"
    sql_034 = mig_path.read_text(encoding="utf-8")

    print("1. Applying migrations/034_lot_model_and_donor_rerun.sql...")
    with psycopg.connect(admin_url) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(sql_034)
        cur.execute(
            sql.SQL("GRANT SELECT, INSERT, UPDATE ON TABLE scm.inventory_lots TO {}").format(
                sql.Identifier(ROLE_NAME)
            )
        )
        cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(sql.SQL("REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA scm FROM {}").format(sql.Identifier(ROLE_NAME)))

    print("2. Verifying permissions as inventory_agent_service...")
    with psycopg.connect(settings.effective_inventory_db_url) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM scm.inventory_lots) AS lots_cnt,
              (SELECT COUNT(*) FROM scm.plant_assignment_rules WHERE plant_id = 'P01') AS p01_rules,
              (SELECT COUNT(*) FROM scm.plant_assignment_rules WHERE plant_id = 'P02') AS p02_rules
            """
        )
        counts = cur.fetchone()
        print(f"   [OK] lots={counts[0]}, p01_rules={counts[1]}, p02_rules={counts[2]}")


if __name__ == "__main__":
    apply_migration()
