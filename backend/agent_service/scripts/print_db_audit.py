import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg
from src.config import get_settings

s = get_settings()
with psycopg.connect(s.database_url) as conn:
    with conn.cursor() as cur:
        print("=== QUERY 1: SELECT classification, count(*) FROM processed_emails GROUP BY 1; ===")
        cur.execute("SELECT classification, count(*) FROM processed_emails GROUP BY 1 ORDER BY 1;")
        for r in cur.fetchall():
            print(f"{r[0]:<15} | {r[1]}")

        print("\n=== QUERY 2: SELECT count(*), count(DISTINCT COALESCE(customer_po_no, po_number)) FROM customer_orders; ===")
        cur.execute("SELECT count(*), count(DISTINCT COALESCE(customer_po_no, po_number)) FROM customer_orders;")
        r2 = cur.fetchone()
        print(f"Total customer_orders: {r2[0]} | Distinct POs: {r2[1]}")

        print("\n=== QUERY 3: SELECT id, contact_email, enquiry_type, product, quantity, target_price, expected_delivery_date, status, confidence, message_summary FROM enquiries ORDER BY id; ===")
        cur.execute("""
            SELECT id, contact_email, enquiry_type, product, quantity, target_price, expected_delivery_date, status, confidence, message_summary
            FROM enquiries 
            ORDER BY id;
        """)
        enq_rows = cur.fetchall()
        print(f"{'ID':<4} | {'Contact Email':<28} | {'Type':<14} | {'Product':<24} | {'Qty':<5} | {'Target Price':<12} | {'Delivery Date':<13} | {'Status':<18} | {'Conf':<5} | {'Summary'}")
        print("-" * 150)
        for r in enq_rows:
            qty_str = str(r[4]) if r[4] is not None else "NULL"
            price_str = f"{r[5]:.2f}" if r[5] is not None else "NULL"
            date_str = str(r[6]) if r[6] is not None else "NULL"
            prod_str = str(r[3])[:24] if r[3] is not None else "NULL"
            summary_str = str(r[9])[:50] + "..." if len(str(r[9])) > 50 else str(r[9])
            print(f"{r[0]:<4} | {r[1]:<28} | {r[2]:<14} | {prod_str:<24} | {qty_str:<5} | {price_str:<12} | {date_str:<13} | {r[7]:<18} | {float(r[8]):.2f} | {summary_str}")

        print("\n=== QUERY 4: SELECT o.client_name, i.product, i.quantity, i.unit_price, i.expected_delivery_date, o.status, o.confidence FROM customer_orders o JOIN customer_order_items i ON i.order_fk_id = o.id ORDER BY o.id; ===")
        cur.execute("""
            SELECT COALESCE(o.client_name, o.customer_id), i.product, i.quantity, i.unit_price, i.expected_delivery_date, o.status, o.confidence 
            FROM customer_orders o 
            JOIN customer_order_items i ON i.order_fk_id = o.id 
            ORDER BY o.id;
        """)
        rows4 = cur.fetchall()
        print(f"{'Client':<28} | {'Product':<32} | {'Qty':<5} | {'Unit Price':<12} | {'Delivery Date':<13} | {'Status':<12} | {'Conf':<5}")
        print("-" * 125)
        for r in rows4:
            price_str = f"{r[3]:.2f}" if r[3] is not None else "NULL"
            date_str = str(r[4]) if r[4] is not None else "NULL"
            print(f"{r[0][:28]:<28} | {r[1][:32]:<32} | {r[2]:<5} | {price_str:<12} | {date_str:<13} | {r[5]:<12} | {float(r[6]):.2f}")
