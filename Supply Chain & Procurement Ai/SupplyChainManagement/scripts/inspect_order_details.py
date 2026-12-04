import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def main():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    with psycopg.connect(admin_url) as conn:
        with conn.cursor() as cur:
            for tbl in ["orders", "customer_orders", "order_items", "customer_order_items", "enquiries"]:
                cur.execute(f"SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns WHERE table_name = '{tbl}' ORDER BY ordinal_position")
                cols = cur.fetchall()
                print(f"\n--- {tbl} columns ({len(cols)}) ---")
                for c in cols:
                    print(f"  {c[0]} ({c[1]}, nullable={c[2]}, default={c[3]})")
                
                cur.execute(f"SELECT COUNT(*) FROM {tbl}")
                cnt = cur.fetchone()[0]
                print(f"  Total row count: {cnt}")

            # Check primary keys
            cur.execute("""
                SELECT tc.table_name, c.column_name, tc.constraint_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.constraint_column_usage c ON c.constraint_name = tc.constraint_name
                WHERE tc.constraint_type = 'PRIMARY KEY'
                  AND tc.table_name IN ('orders', 'customer_orders', 'order_items', 'customer_order_items');
            """)
            print("\n--- Primary keys ---")
            for r in cur.fetchall():
                print(f"  {r[0]}: {r[1]} ({r[2]})")

            # Check foreign keys
            cur.execute("""
                SELECT tc.table_name, kcu.column_name, ccu.table_name AS foreign_table, ccu.column_name AS foreign_column, tc.constraint_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name
                JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name
                WHERE tc.constraint_type = 'FOREIGN KEY'
                  AND (ccu.table_name IN ('orders', 'customer_orders', 'order_items', 'customer_order_items')
                       OR tc.table_name IN ('orders', 'customer_orders', 'order_items', 'customer_order_items', 'enquiries'));
            """)
            print("\n--- Foreign keys ---")
            for r in cur.fetchall():
                print(f"  {r[0]}.{r[1]} -> {r[2]}.{r[3]} ({r[4]})")

if __name__ == "__main__":
    main()
