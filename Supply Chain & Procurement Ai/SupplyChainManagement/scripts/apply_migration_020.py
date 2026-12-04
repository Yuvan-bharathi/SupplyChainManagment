"""Apply Migration 020 and extend least-privilege role inventory_agent_service."""

import sys
from pathlib import Path
import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

ROLE_NAME = "inventory_agent_service"


def apply_migration():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    ddl_path = Path(__file__).resolve().parent.parent / "migrations" / "020_allocation.sql"
    ddl_sql = ddl_path.read_text(encoding="utf-8")

    print("1. Applying migrations/020_allocation.sql as neondb_owner...")
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(ddl_sql)

                # Extend least-privilege grants for inventory_agent_service
                cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))
                cur.execute(sql.SQL("GRANT SELECT ON TABLE public.customer_terms TO {}").format(sql.Identifier(ROLE_NAME)))

                cur.execute(sql.SQL("""
                    GRANT INSERT, UPDATE ON TABLE
                        scm.allocation_conflicts,
                        scm.allocation_proposals,
                        scm.allocation_events,
                        scm.inventory_review_queue
                    TO {}
                """).format(sql.Identifier(ROLE_NAME)))

                cur.execute(sql.SQL("GRANT UPDATE (status, updated_at) ON scm.customer_orders TO {}").format(sql.Identifier(ROLE_NAME)))
                cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))

                # Explicitly ensure no DELETE/TRUNCATE on new tables
                cur.execute(sql.SQL("REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA scm FROM {}").format(sql.Identifier(ROLE_NAME)))

    print("2. Verifying new tables, views, and role permissions as inventory_agent_service...")
    with psycopg.connect(settings.effective_inventory_db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT table_name, table_type
                FROM information_schema.tables
                WHERE table_schema = 'scm'
                  AND table_name IN (
                    'asns', 'asn_lines', 'purchase_orders', 'purchase_order_lines',
                    'supplier_delay_events', 'production_work_orders',
                    'approved_substitutes', 'customer_commercial_terms', 'allocation_cost_params',
                    'allocation_conflicts', 'allocation_proposals', 'allocation_events',
                    'order_notes', 'inventory_review_queue'
                  )
                ORDER BY table_type, table_name;
            """)
            rows = cur.fetchall()
            for tbl, ttype in rows:
                cur.execute(f"SELECT COUNT(*) FROM scm.{tbl};")
                cnt = cur.fetchone()[0]
                print(f"   [{ttype:<10}] scm.{tbl:<28} -> readable ({cnt} rows)")

            # Verify DELETE is still denied
            try:
                cur.execute("DELETE FROM scm.allocation_conflicts WHERE 1=0;")
                raise AssertionError("DELETE should have failed for inventory_agent_service!")
            except psycopg.errors.InsufficientPrivilege:
                conn.rollback()
                print("   [SECURITY OK] DELETE on scm.allocation_conflicts denied for inventory_agent_service.")

    print("[SUCCESS] Migration 020 and least-privilege grants verified.")


if __name__ == "__main__":
    apply_migration()
