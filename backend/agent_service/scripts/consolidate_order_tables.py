import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def run_migration():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    print("Connecting as neondb_owner to supply_chain_management...")
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                # --------------------------------------------------------------------
                # Step 1: Customer Orders Table Alterations
                # --------------------------------------------------------------------
                print("Step 1: Adding missing order columns to customer_orders...")
                cur.execute("""
                    ALTER TABLE customer_orders
                        ADD COLUMN IF NOT EXISTS id BIGINT,
                        ADD COLUMN IF NOT EXISTS email_message_id TEXT,
                        ADD COLUMN IF NOT EXISTS client_name TEXT,
                        ADD COLUMN IF NOT EXISTS po_number TEXT,
                        ADD COLUMN IF NOT EXISTS customer_tax_id TEXT,
                        ADD COLUMN IF NOT EXISTS currency TEXT DEFAULT 'INR',
                        ADD COLUMN IF NOT EXISTS ship_to_address TEXT,
                        ADD COLUMN IF NOT EXISTS confidence NUMERIC(3, 2),
                        ADD COLUMN IF NOT EXISTS raw_extraction JSONB DEFAULT '{}'::jsonb;
                """)

                # Number existing 901 rows starting from 1001 so they never collide with email orders (80-98)
                print("Step 1b: Numbering existing customer_orders rows...")
                cur.execute("""
                    WITH numbered AS (
                        SELECT ctid, 1000 + ROW_NUMBER() OVER (ORDER BY order_id) as new_id
                        FROM customer_orders
                        WHERE id IS NULL
                    )
                    UPDATE customer_orders co
                    SET id = numbered.new_id,
                        po_number = co.customer_po_no,
                        currency = co.currency_code,
                        ship_to_address = co.ship_to,
                        confidence = 1.0,
                        raw_extraction = '{}'::jsonb
                    FROM numbered
                    WHERE co.ctid = numbered.ctid;
                """)

                # --------------------------------------------------------------------
                # Step 2: Copy rows from orders into customer_orders
                # --------------------------------------------------------------------
                print("Step 2: Copying 17 email intake orders into customer_orders...")
                cur.execute("""
                    INSERT INTO customer_orders (
                        id, order_id, customer_id, customer_po_no, po_number,
                        email_message_id, client_name, customer_tax_id,
                        currency, currency_code, total_amount, payment_terms,
                        ship_to, ship_to_address, status, confidence, raw_extraction, created_at
                    )
                    SELECT
                        o.id,
                        'SO-E' || LPAD(o.id::text, 5, '0'),
                        NULL,
                        o.po_number,
                        o.po_number,
                        o.email_message_id,
                        o.client_name,
                        o.customer_tax_id,
                        o.currency,
                        o.currency,
                        o.total_amount,
                        o.payment_terms,
                        o.ship_to_address,
                        o.ship_to_address,
                        o.status,
                        o.confidence,
                        o.raw_extraction,
                        o.created_at::text
                    FROM orders o
                    ON CONFLICT DO NOTHING;
                """)

                # Sequence for customer_orders.id
                print("Step 2b: Creating sequence and constraints on customer_orders...")
                cur.execute("SELECT COALESCE(MAX(id), 1999) + 1 FROM customer_orders;")
                next_order_val = max(2000, cur.fetchone()[0])
                cur.execute(f"CREATE SEQUENCE IF NOT EXISTS customer_orders_id_seq START WITH {next_order_val};")
                cur.execute("ALTER TABLE customer_orders ALTER COLUMN id SET DEFAULT nextval('customer_orders_id_seq');")
                cur.execute("ALTER SEQUENCE customer_orders_id_seq OWNED BY customer_orders.id;")

                # Add constraints
                cur.execute("ALTER TABLE customer_orders ADD CONSTRAINT customer_orders_pkey PRIMARY KEY (id);")
                cur.execute("ALTER TABLE customer_orders ADD CONSTRAINT customer_orders_order_id_unique UNIQUE (order_id);")
                cur.execute("ALTER TABLE customer_orders ADD CONSTRAINT customer_orders_email_message_id_unique UNIQUE (email_message_id);")
                cur.execute("""
                    ALTER TABLE customer_orders
                    ADD CONSTRAINT customer_orders_email_message_id_fkey
                    FOREIGN KEY (email_message_id) REFERENCES processed_emails(message_id) ON DELETE SET NULL;
                """)

                # --------------------------------------------------------------------
                # Step 3: Customer Order Items Table Alterations
                # --------------------------------------------------------------------
                print("Step 3: Adding missing item columns to customer_order_items...")
                cur.execute("""
                    ALTER TABLE customer_order_items
                        ADD COLUMN IF NOT EXISTS id BIGINT,
                        ADD COLUMN IF NOT EXISTS order_fk_id BIGINT,
                        ADD COLUMN IF NOT EXISTS sku TEXT,
                        ADD COLUMN IF NOT EXISTS product TEXT,
                        ADD COLUMN IF NOT EXISTS line_total NUMERIC(14, 2),
                        ADD COLUMN IF NOT EXISTS expected_delivery_date DATE;
                """)

                # Number existing 1136 rows and link to customer_orders.id
                print("Step 3b: Numbering existing customer_order_items rows...")
                cur.execute("""
                    WITH numbered AS (
                        SELECT ctid, 1000 + ROW_NUMBER() OVER (ORDER BY item_id) as new_id
                        FROM customer_order_items
                        WHERE id IS NULL
                    )
                    UPDATE customer_order_items coi
                    SET id = numbered.new_id,
                        product = coi.product_id,
                        line_total = (coi.quantity * coi.unit_price)::numeric(14, 2)
                    FROM numbered
                    WHERE coi.ctid = numbered.ctid;
                """)

                # Link order_fk_id for existing rows
                cur.execute("""
                    UPDATE customer_order_items coi
                    SET order_fk_id = co.id
                    FROM customer_orders co
                    WHERE coi.order_id = co.order_id
                      AND coi.order_fk_id IS NULL;
                """)

                # --------------------------------------------------------------------
                # Step 4: Copy rows from order_items into customer_order_items
                # --------------------------------------------------------------------
                print("Step 4: Copying 12 email order items into customer_order_items...")
                cur.execute("""
                    INSERT INTO customer_order_items (
                        id, item_id, order_id, order_fk_id, product_id, sku,
                        product, quantity, unit_price, line_total, expected_delivery_date, created_at
                    )
                    SELECT
                        oi.id,
                        'ITM-E' || LPAD(oi.id::text, 5, '0'),
                        co.order_id,
                        oi.order_id,
                        COALESCE(oi.sku, 'PRD-EMAIL'),
                        oi.sku,
                        oi.product,
                        oi.quantity,
                        oi.unit_price,
                        oi.line_total,
                        oi.expected_delivery_date,
                        NOW()::text
                    FROM order_items oi
                    JOIN customer_orders co ON co.id = oi.order_id
                    ON CONFLICT DO NOTHING;
                """)

                # Sequence for customer_order_items.id
                print("Step 4b: Creating sequence and constraints on customer_order_items...")
                cur.execute("SELECT COALESCE(MAX(id), 2999) + 1 FROM customer_order_items;")
                next_item_val = max(3000, cur.fetchone()[0])
                cur.execute(f"CREATE SEQUENCE IF NOT EXISTS customer_order_items_id_seq START WITH {next_item_val};")
                cur.execute("ALTER TABLE customer_order_items ALTER COLUMN id SET DEFAULT nextval('customer_order_items_id_seq');")
                cur.execute("ALTER SEQUENCE customer_order_items_id_seq OWNED BY customer_order_items.id;")

                # Add constraints
                cur.execute("ALTER TABLE customer_order_items ADD CONSTRAINT customer_order_items_pkey PRIMARY KEY (id);")
                cur.execute("""
                    ALTER TABLE customer_order_items
                    ADD CONSTRAINT customer_order_items_order_fk_id_fkey
                    FOREIGN KEY (order_fk_id) REFERENCES customer_orders(id) ON DELETE CASCADE;
                """)

                # --------------------------------------------------------------------
                # Step 5: Update enquiries foreign key constraint
                # --------------------------------------------------------------------
                print("Step 5: Updating enquiries foreign key to reference customer_orders(id)...")
                cur.execute("ALTER TABLE enquiries DROP CONSTRAINT IF EXISTS enquiries_converted_order_id_fkey;")
                cur.execute("""
                    ALTER TABLE enquiries
                    ADD CONSTRAINT enquiries_converted_order_id_fkey
                    FOREIGN KEY (converted_order_id) REFERENCES customer_orders(id) ON DELETE SET NULL;
                """)

                # --------------------------------------------------------------------
                # Step 6: Drop duplicate tables orders and order_items
                # --------------------------------------------------------------------
                print("Step 6: Dropping legacy duplicate tables order_items and orders...")
                cur.execute("DROP TABLE IF EXISTS order_items CASCADE;")
                cur.execute("DROP TABLE IF EXISTS orders CASCADE;")

                # --------------------------------------------------------------------
                # Step 7: Grant permissions to roles
                # --------------------------------------------------------------------
                print("Step 7: Granting permissions to order_intake_service and supply_chain_user...")
                cur.execute("""
                    GRANT SELECT, INSERT, UPDATE ON customer_orders, customer_order_items TO order_intake_service;
                    GRANT USAGE, SELECT ON SEQUENCE customer_orders_id_seq, customer_order_items_id_seq TO order_intake_service;
                    GRANT SELECT, INSERT, UPDATE, DELETE ON customer_orders, customer_order_items TO supply_chain_user;
                    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO supply_chain_user;
                """)

    print("\nMigration completed successfully!")

if __name__ == "__main__":
    run_migration()
