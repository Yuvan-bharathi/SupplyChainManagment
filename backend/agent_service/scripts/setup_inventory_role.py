"""Setup and verify least-privilege role inventory_agent_service."""

import sys
from pathlib import Path
import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

ROLE_NAME = "inventory_agent_service"
ROLE_PASSWORD = "InventoryAgent#Secure2026!"

def setup_and_verify():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    print(f"1. Provisioning role '{ROLE_NAME}' as neondb_owner...")
    with psycopg.connect(admin_url) as conn:
        with conn.cursor() as cur:
            # Check if role exists
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE_NAME,))
            if not cur.fetchone():
                cur.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(
                    sql.Identifier(ROLE_NAME),
                    sql.Literal(ROLE_PASSWORD)
                ))
                print(f"   Created role '{ROLE_NAME}'.")
            else:
                cur.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                    sql.Identifier(ROLE_NAME),
                    sql.Literal(ROLE_PASSWORD)
                ))
                print(f"   Updated password for role '{ROLE_NAME}'.")

            conn.commit()

        with conn.transaction():
            with conn.cursor() as cur:
                # Usage on schemas
                cur.execute(sql.SQL("GRANT USAGE ON SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))
                cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(ROLE_NAME)))

                # SELECT on all scm tables and public order tables
                cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))
                cur.execute(sql.SQL("GRANT SELECT ON TABLE public.customer_orders, public.customer_order_items, public.processed_emails TO {}").format(sql.Identifier(ROLE_NAME)))

                # INSERT on reservation, alert, proposal, plan, and run tables
                cur.execute(sql.SQL("""
                    GRANT INSERT ON TABLE 
                        scm.stock_reservations,
                        scm.fg_reservations,
                        scm.shortage_alerts,
                        scm.replenishment_proposals,
                        scm.inventory_check_plans,
                        scm.inventory_check_runs
                    TO {}
                """).format(sql.Identifier(ROLE_NAME)))

                # Column-level and table UPDATE permissions
                cur.execute(sql.SQL("""
                    GRANT UPDATE ON scm.inventory_check_runs TO {};
                    GRANT UPDATE ON scm.inventory_check_plans TO {};
                    GRANT UPDATE (reserved, updated_at) ON scm.inventory_stock TO {};
                    GRANT UPDATE (reserved, updated_at) ON scm.finished_goods_stock TO {};
                    GRANT UPDATE (released_at, released_reason, updated_at) ON scm.stock_reservations TO {};
                    GRANT UPDATE (released_at, released_reason, updated_at) ON scm.fg_reservations TO {};
                    GRANT UPDATE (status, updated_at) ON scm.shortage_alerts TO {};
                    GRANT UPDATE (status, updated_at) ON scm.replenishment_proposals TO {};
                """).format(*[sql.Identifier(ROLE_NAME)] * 8))

                # Sequences
                cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))

                # Explicitly revoke DELETE / TRUNCATE
                cur.execute(sql.SQL("REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA scm FROM {}").format(sql.Identifier(ROLE_NAME)))
                cur.execute(sql.SQL("REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public FROM {}").format(sql.Identifier(ROLE_NAME)))

    print("\n2. Connecting as 'inventory_agent_service' to prove least-privilege...")
    role_url = f"postgresql://{ROLE_NAME}:{ROLE_PASSWORD.replace('#', '%23').replace('!', '%21')}@{host_part}/supply_chain_management?sslmode=require"

    with psycopg.connect(role_url) as conn:
        with conn.cursor() as cur:
            # Prove current_user
            cur.execute("SELECT current_user, current_database();")
            res = cur.fetchone()
            print(f"   [SUCCESS] Connected as: {res[0]} to db: {res[1]}")
            assert res[0] == ROLE_NAME, f"Expected {ROLE_NAME}, got {res[0]}"

            # Test SELECT
            cur.execute("SELECT COUNT(*) FROM scm.inventory_stock;")
            cnt = cur.fetchone()[0]
            print(f"   [SUCCESS] SELECT permission verified on scm.inventory_stock ({cnt} rows).")

            cur.execute("SELECT COUNT(*) FROM public.customer_orders;")
            cnt_orders = cur.fetchone()[0]
            print(f"   [SUCCESS] SELECT permission verified on public.customer_orders ({cnt_orders} rows).")

            # Test failing DELETE to prove least privilege
            print("   Testing DELETE on scm.inventory_stock (must fail)...")
            try:
                cur.execute("DELETE FROM scm.inventory_stock WHERE stock_id = 'STK-000001';")
                conn.commit()
                print("   [CRITICAL FAILURE] DELETE unexpectedly succeeded!")
                raise AssertionError("Least privilege violated: DELETE succeeded")
            except psycopg.Error as e:
                conn.rollback()
                print(f"   [SUCCESS] PROOF OF LEAST PRIVILEGE - DELETE blocked: {e.args[0]}")

            # Test failing DDL DROP
            print("   Testing DROP TABLE on scm.finished_goods_stock (must fail)...")
            try:
                cur.execute("DROP TABLE scm.finished_goods_stock CASCADE;")
                conn.commit()
                print("   [CRITICAL FAILURE] DROP TABLE unexpectedly succeeded!")
                raise AssertionError("Least privilege violated: DROP succeeded")
            except psycopg.Error as e:
                conn.rollback()
                print(f"   [SUCCESS] PROOF OF LEAST PRIVILEGE - DROP blocked: {e.args[0]}")

    print("\n[SUCCESS] ROLE 'inventory_agent_service' SETUP AND VERIFIED SUCCESSFULLY!")

if __name__ == "__main__":
    setup_and_verify()
