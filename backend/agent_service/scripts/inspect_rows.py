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
            cur.execute("SELECT id, email_message_id, client_name, po_number, total_amount, currency, status, created_at FROM orders ORDER BY id")
            print("--- orders rows ---")
            orders = cur.fetchall()
            for o in orders:
                print(o)

            cur.execute("SELECT id, order_id, sku, product, quantity, unit_price, line_total FROM order_items ORDER BY id")
            print("\n--- order_items rows ---")
            for item in cur.fetchall():
                print(item)

            cur.execute("SELECT id, email_message_id, client_name, converted_order_id, status FROM enquiries ORDER BY id")
            print("\n--- enquiries rows ---")
            for e in cur.fetchall():
                print(e)

            cur.execute("SELECT order_id, customer_id, customer_po_no, total_amount, currency_code FROM customer_orders LIMIT 5")
            print("\n--- customer_orders sample ---")
            for co in cur.fetchall():
                print(co)

            cur.execute("SELECT item_id, order_id, product_id, quantity, unit_price FROM customer_order_items LIMIT 5")
            print("\n--- customer_order_items sample ---")
            for coi in cur.fetchall():
                print(coi)

if __name__ == "__main__":
    main()
