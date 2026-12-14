"""Verify schema-level DDL, table-level DDL, and row-level CRUD for supply_chain_user inside rolled-back tx."""

import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings


def verify_colleague_role() -> None:
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    colleague_url = (
        f"postgresql://supply_chain_user:SupplyChain%232026%21Colleague@{host_part}"
        "/supply_chain_management?sslmode=require"
    )

    print("Connecting as supply_chain_user (all checks inside rolled-back transaction)...")
    with psycopg.connect(colleague_url) as conn:
        with conn.transaction(force_rollback=True):
            with conn.cursor() as cur:
                cur.execute("SELECT current_user, current_database();")
                print("1. Connected:", cur.fetchone())

                # Schema-level CRUD: CREATE, ALTER, DROP
                cur.execute("CREATE SCHEMA colleague_verify_schema;")
                cur.execute("ALTER SCHEMA colleague_verify_schema RENAME TO colleague_verify_schema_v2;")
                cur.execute(
                    "CREATE TABLE colleague_verify_schema_v2.sample_items (id SERIAL PRIMARY KEY, name TEXT NOT NULL);"
                )
                cur.execute("ALTER TABLE colleague_verify_schema_v2.sample_items ADD COLUMN qty INT DEFAULT 1;")
                cur.execute("INSERT INTO colleague_verify_schema_v2.sample_items (name, qty) VALUES ('widget', 5);")
                cur.execute("TRUNCATE TABLE colleague_verify_schema_v2.sample_items;")
                cur.execute("DROP TABLE colleague_verify_schema_v2.sample_items;")
                cur.execute("DROP SCHEMA colleague_verify_schema_v2;")
                print("2. Schema & new-table DDL (CREATE/ALTER/TRUNCATE/DROP): OK")

                # Existing table DDL in public & scm (rolled back at exit)
                cur.execute("ALTER TABLE public.customer_orders ADD COLUMN _test_ddl_col TEXT;")
                cur.execute("ALTER TABLE public.customer_orders DROP COLUMN _test_ddl_col;")
                cur.execute("ALTER TABLE scm.inventory_lots ADD COLUMN _test_ddl_col TEXT;")
                cur.execute("ALTER TABLE scm.inventory_lots DROP COLUMN _test_ddl_col;")
                print("3. Existing public & scm table DDL (ALTER ADD/DROP COLUMN): OK")

                # Row-level CRUD on customer_orders
                cur.execute(
                    """
                    INSERT INTO customer_orders (order_id, customer_id, customer_po_no, total_amount, status)
                    VALUES ('SO-TEST-COLLEAGUE', 'CUS-0001', 'PO-TEST-001', 5000.0, 'test')
                    RETURNING id;
                    """
                )
                test_id = cur.fetchone()[0]
                cur.execute("UPDATE customer_orders SET status = 'test_updated' WHERE id = %s;", (test_id,))
                cur.execute("DELETE FROM customer_orders WHERE id = %s;", (test_id,))
                print("4. Row-level CRUD (INSERT/SELECT/UPDATE/DELETE): OK")

    print("supply_chain_user schema/table/row CRUD permissions verified successfully!")


if __name__ == "__main__":
    verify_colleague_role()
