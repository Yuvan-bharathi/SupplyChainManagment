"""Apply Migration 032 (Order Orchestrator tables, allocation decision outbox trigger, least-privilege grants)."""

from __future__ import annotations

import sys
from pathlib import Path

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

ROLE_NAME = "inventory_agent_service"


def apply_migration() -> None:
    """Apply migrations/032_orchestrator_and_ladder.sql as neondb_owner."""
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    mig_path = Path(__file__).resolve().parent.parent / "migrations" / "032_orchestrator_and_ladder.sql"
    sql_032 = mig_path.read_text(encoding="utf-8")

    print("1. Applying migrations/032_orchestrator_and_ladder.sql as neondb_owner...")
    with psycopg.connect(admin_url) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(sql_032)

        # Grant least-privilege permissions on orchestrator tables & outbox
        cur.execute(
            sql.SQL("GRANT SELECT, INSERT, UPDATE ON TABLE scm.order_orchestration_runs TO {}").format(
                sql.Identifier(ROLE_NAME)
            )
        )
        cur.execute(
            sql.SQL("GRANT SELECT, INSERT ON TABLE scm.agent_calls TO {}").format(
                sql.Identifier(ROLE_NAME)
            )
        )
        cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(sql.SQL("REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA scm FROM {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(sql.SQL("REVOKE ALL ON FUNCTION scm.fn_enqueue_order_event(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) FROM PUBLIC"))
        cur.execute(
            sql.SQL("REVOKE ALL ON FUNCTION scm.fn_enqueue_order_event_payload(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, JSONB) FROM PUBLIC")
        )

    print("2. Verifying permissions as inventory_agent_service...")
    with psycopg.connect(settings.effective_inventory_db_url) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM scm.order_orchestration_runs;")
        r1 = (cur.fetchone() or (0,))[0]
        cur.execute("SELECT COUNT(*) FROM scm.agent_calls;")
        r2 = (cur.fetchone() or (0,))[0]
        print(f"   [OK] scm.order_orchestration_runs={r1}, scm.agent_calls={r2}")


if __name__ == "__main__":
    apply_migration()
