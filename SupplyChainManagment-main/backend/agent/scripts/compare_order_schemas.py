import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def main():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"
    
    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    tc.table_name, kcu.column_name,
                    ccu.table_name AS foreign_table_name,
                    ccu.column_name AS foreign_column_name
                FROM information_schema.table_constraints AS tc
                JOIN information_schema.key_column_usage AS kcu
                  ON tc.constraint_name = kcu.constraint_name
                JOIN information_schema.constraint_column_usage AS ccu
                  ON ccu.constraint_name = tc.constraint_name
                WHERE tc.constraint_type = 'FOREIGN KEY'
                  AND (ccu.table_name IN ('orders', 'order_items', 'customer_orders', 'customer_order_items')
                       OR tc.table_name IN ('orders', 'order_items', 'customer_orders', 'customer_order_items'));
            """)
            print("Foreign keys:")
            for r in cur.fetchall():
                print(r)
            
            # Check what tables have an order_id column
            cur.execute("""
                SELECT table_name, column_name 
                FROM information_schema.columns 
                WHERE column_name = 'order_id' AND table_schema = 'public'
                ORDER BY table_name;
            """)
            print("\nTables with order_id column:")
            for r in cur.fetchall():
                print(" -", r[0])

if __name__ == "__main__":
    main()
