"""Migrate Email Intake Agent schema, permissions, and data from neondb to supply_chain_management."""

import sys
from pathlib import Path
import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings


def main():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    
    owner_url_neondb = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/neondb?sslmode=require"
    owner_url_scm = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"
    
    print("1. Applying DDL migrations to 'supply_chain_management'...")
    with psycopg.connect(owner_url_scm, autocommit=True) as conn:
        with conn.cursor() as cur:
            # 1. Apply 001_init.sql
            sql_001 = Path("migrations/001_init.sql").read_text(encoding="utf-8")
            cur.execute(sql_001)
            print("   - Migration 001_init.sql applied.")
            
            # 2. Apply 003_enquiries.sql
            sql_003 = Path("migrations/003_enquiries.sql").read_text(encoding="utf-8")
            cur.execute(sql_003)
            print("   - Migration 003_enquiries.sql applied.")
            
            # 3. Grant database connect and schema usage to order_intake_service
            cur.execute("GRANT CONNECT ON DATABASE supply_chain_management TO order_intake_service;")
            cur.execute("GRANT USAGE ON SCHEMA public TO order_intake_service;")
            cur.execute("GRANT SELECT, INSERT, UPDATE ON TABLE processed_emails TO order_intake_service;")
            cur.execute("GRANT SELECT, INSERT, UPDATE ON TABLE orders TO order_intake_service;")
            cur.execute("GRANT SELECT, INSERT, UPDATE ON TABLE order_items TO order_intake_service;")
            cur.execute("GRANT SELECT, INSERT, UPDATE ON TABLE enquiries TO order_intake_service;")
            cur.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO order_intake_service;")
            cur.execute("REVOKE DELETE, TRUNCATE ON TABLE processed_emails, orders FROM order_intake_service;")
            cur.execute("REVOKE TRUNCATE ON TABLE order_items, enquiries FROM order_intake_service;")
            print("   - Least-privilege permissions granted to 'order_intake_service'.")

    print("\n2. Copying data from 'neondb' to 'supply_chain_management'...")
    with psycopg.connect(owner_url_neondb) as conn_src, psycopg.connect(owner_url_scm) as conn_dest:
        with conn_src.cursor() as cur_src, conn_dest.cursor() as cur_dest:
            # Copy processed_emails
            cur_src.execute("SELECT id, message_id, sender, subject, received_at, classification, processed_at FROM processed_emails ORDER BY id;")
            emails = cur_src.fetchall()
            for r in emails:
                cur_dest.execute("""
                    INSERT INTO processed_emails (id, message_id, sender, subject, received_at, classification, processed_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (message_id) DO NOTHING;
                """, r)
            print(f"   - Copied {len(emails)} rows to processed_emails.")

            # Copy orders
            cur_src.execute("""
                SELECT id, email_message_id, client_name, po_number, customer_tax_id, currency, total_amount, payment_terms, ship_to_address, status, confidence, raw_extraction, created_at
                FROM orders ORDER BY id;
            """)
            orders = cur_src.fetchall()
            for r in orders:
                cur_dest.execute("""
                    INSERT INTO orders (id, email_message_id, client_name, po_number, customer_tax_id, currency, total_amount, payment_terms, ship_to_address, status, confidence, raw_extraction, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (email_message_id) DO NOTHING;
                """, (r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10], psycopg.types.json.Jsonb(r[11]), r[12]))
            print(f"   - Copied {len(orders)} rows to orders.")

            # Copy order_items
            cur_src.execute("""
                SELECT id, order_id, sku, product, quantity, unit_price, line_total, expected_delivery_date
                FROM order_items ORDER BY id;
            """)
            items = cur_src.fetchall()
            for r in items:
                cur_dest.execute("""
                    INSERT INTO order_items (id, order_id, sku, product, quantity, unit_price, line_total, expected_delivery_date)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING;
                """, r)
            print(f"   - Copied {len(items)} rows to order_items.")

            # Copy enquiries
            cur_src.execute("""
                SELECT id, email_message_id, client_name, contact_email, contact_phone, enquiry_type, product, quantity, target_price, currency, expected_delivery_date, message_summary, missing_information, status, converted_order_id, confidence, raw_extraction, created_at
                FROM enquiries ORDER BY id;
            """)
            enquiries = cur_src.fetchall()
            for r in enquiries:
                cur_dest.execute("""
                    INSERT INTO enquiries (id, email_message_id, client_name, contact_email, contact_phone, enquiry_type, product, quantity, target_price, currency, expected_delivery_date, message_summary, missing_information, status, converted_order_id, confidence, raw_extraction, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (email_message_id) DO NOTHING;
                """, (r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11], psycopg.types.json.Jsonb(r[12]), r[13], r[14], r[15], psycopg.types.json.Jsonb(r[16]), r[17]))
            print(f"   - Copied {len(enquiries)} rows to enquiries.")

            # Reset sequence counters to max(id) + 1
            for tbl in ["processed_emails", "orders", "order_items", "enquiries"]:
                cur_dest.execute(f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), coalesce(max(id), 1), max(id) IS NOT NULL) FROM {tbl};")
                print(f"   - Sequence for {tbl} synchronized.")

            conn_dest.commit()
            print("   - Data migration committed successfully.")

    print("\n3. Testing 'order_intake_service' role connection to 'supply_chain_management'...")
    service_pw = "OrderIntake%23Secure2026!"
    service_url = f"postgresql://order_intake_service:{service_pw}@{host_part}/supply_chain_management?sslmode=require"
    with psycopg.connect(service_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_user, current_database();")
            print("   - User & DB:", cur.fetchone())
            cur.execute("SELECT count(*) FROM processed_emails;")
            print("   - processed_emails count:", cur.fetchone()[0])
            cur.execute("SELECT count(*) FROM orders;")
            print("   - orders count:", cur.fetchone()[0])
            cur.execute("SELECT count(*) FROM order_items;")
            print("   - order_items count:", cur.fetchone()[0])
            cur.execute("SELECT count(*) FROM enquiries;")
            print("   - enquiries count:", cur.fetchone()[0])

    print("\nMigration to supply_chain_management complete and verified!")


if __name__ == "__main__":
    main()
