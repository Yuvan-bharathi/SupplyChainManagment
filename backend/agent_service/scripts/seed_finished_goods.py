"""Deterministic synthetic finished goods stock seeder with scenario fixtures."""

import argparse
import random
import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def seed_finished_goods(reset: bool = False):
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    print("Connecting as neondb_owner to seed finished goods stock...")
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                if reset:
                    print("Resetting finished goods stock and reservations...")
                    cur.execute("TRUNCATE TABLE scm.fg_reservations CASCADE;")
                    cur.execute("TRUNCATE TABLE scm.finished_goods_stock CASCADE;")

                # Fetch all 12 products
                cur.execute("SELECT product_id, sku, name FROM scm.products ORDER BY product_id;")
                products = cur.fetchall()
                print(f"Loaded {len(products)} products from scm.products.")

                # FG locations
                # P01: LOC-W02-FG-A, LOC-W02-FG-B, LOC-W02-DISPATCH
                # P02: LOC-W04-FG-A, LOC-W04-FG-B, LOC-W04-DISPATCH
                locations = [
                    ("LOC-W02-FG-A", "P01"),
                    ("LOC-W02-FG-B", "P01"),
                    ("LOC-W04-FG-A", "P02"),
                    ("LOC-W04-FG-B", "P02")
                ]

                # Deterministic RNG
                rng = random.Random(42)

                fg_rows = []
                for p in products:
                    prod_id = p[0]

                    # Dedicated Scenario Fixtures
                    if prod_id == "PRD-001":
                        # PRD-001 has 0 FG available so BOM checks & SO-000883 run pure RM checks
                        fg_rows.append((prod_id, "LOC-W02-FG-A", "P01", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
                        fg_rows.append((prod_id, "LOC-W04-FG-A", "P02", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
                    elif prod_id == "PRD-002":
                        # Scenario 1 Fixture: FG covers all (10,000 available at P01)
                        fg_rows.append((prod_id, "LOC-W02-FG-A", "P01", 10000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 500.0))
                        fg_rows.append((prod_id, "LOC-W04-FG-A", "P02", 5000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
                    elif prod_id == "PRD-003":
                        # Scenario 2 Fixture: FG covers part (2,000 units available at P01)
                        fg_rows.append((prod_id, "LOC-W02-FG-A", "P01", 2000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
                        fg_rows.append((prod_id, "LOC-W04-FG-A", "P02", 1000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
                    else:
                        # All other products: 0 FG stock so BOM checks & scenario evaluations run on raw materials
                        fg_rows.append((prod_id, "LOC-W02-FG-A", "P01", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
                        fg_rows.append((prod_id, "LOC-W04-FG-A", "P02", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))

                insert_sql = """
                    INSERT INTO scm.finished_goods_stock (
                        product_id, location_id, plant_id, on_hand, allocated, reserved,
                        damaged_rejected, blocked, qc_hold, in_transit, is_synthetic, tenant_id
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, 'T001')
                    ON CONFLICT (product_id, location_id) DO UPDATE
                    SET on_hand = EXCLUDED.on_hand,
                        allocated = EXCLUDED.allocated,
                        reserved = EXCLUDED.reserved,
                        blocked = EXCLUDED.blocked,
                        qc_hold = EXCLUDED.qc_hold,
                        in_transit = EXCLUDED.in_transit,
                        updated_at = NOW();
                """

                cur.executemany(insert_sql, fg_rows)
                cur.execute("SELECT COUNT(*) FROM scm.finished_goods_stock;")
                total_fg = cur.fetchone()[0]
                print(f"[SUCCESS] Seeded {total_fg} finished goods stock rows (all is_synthetic=TRUE).")

                # Print summary
                cur.execute("""
                    SELECT s.product_id, p.sku, s.location_id, s.plant_id, s.on_hand, s.allocated, s.reserved,
                           (s.on_hand - s.allocated - s.reserved - s.blocked - s.qc_hold) AS available
                    FROM scm.finished_goods_stock s
                    JOIN scm.products p ON p.product_id = s.product_id
                    WHERE s.product_id IN ('PRD-001', 'PRD-002', 'PRD-003')
                    ORDER BY s.product_id, s.location_id;
                """)
                print("\nNamed Scenario Fixtures:")
                for r in cur.fetchall():
                    print(f"  {r[0]} ({r[1]:<12}) at {r[2]} ({r[3]}): on_hand={r[4]:>7.1f}, allocated={r[5]:>5.1f}, available={r[7]:>7.1f}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed synthetic finished goods stock")
    parser.add_argument("--reset", action="store_true", help="Reset FG tables before seeding")
    args = parser.parse_args()
    seed_finished_goods(reset=args.reset)
