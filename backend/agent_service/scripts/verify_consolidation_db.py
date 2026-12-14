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
            # Check row counts
            cur.execute("SELECT count(*) FROM customer_orders;")
            total_orders = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM customer_order_items;")
            total_items = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM enquiries;")
            total_enq = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM processed_emails;")
            total_emails = cur.fetchone()[0]

            print(f"customer_orders count: {total_orders} (expected 901 + 17 = 918)")
            print(f"customer_order_items count: {total_items} (expected 1136 + 12 = 1148)")
            print(f"enquiries count: {total_enq}")
            print(f"processed_emails count: {total_emails}")

            # Verify orders and order_items no longer exist
            cur.execute("""
                SELECT table_name 
                FROM information_schema.tables 
                WHERE table_schema = 'public' AND table_name IN ('orders', 'order_items');
            """)
            remaining = cur.fetchall()
            print(f"Legacy tables remaining: {remaining} (expected empty)")

            # Check enquiries foreign key join
            cur.execute("""
                SELECT e.id, e.contact_email, e.status, e.converted_order_id, co.client_name, co.customer_po_no
                FROM enquiries e
                LEFT JOIN customer_orders co ON co.id = e.converted_order_id
                WHERE e.converted_order_id IS NOT NULL;
            """)
            print("\nEnquiries linked to converted customer_orders:")
            for r in cur.fetchall():
                print(" ", r)

            # Check items foreign key join
            cur.execute("""
                SELECT coi.id, coi.item_id, coi.product, coi.quantity, coi.unit_price, coi.line_total, co.client_name, co.customer_po_no
                FROM customer_order_items coi
                JOIN customer_orders co ON co.id = coi.order_fk_id
                WHERE coi.order_fk_id <= 100;
            """)
            print("\nEmail items linked to customer_orders:")
            for r in cur.fetchall():
                print(" ", r)

if __name__ == "__main__":
    main()
