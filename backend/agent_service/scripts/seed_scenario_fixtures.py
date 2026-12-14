"""Seed deterministic scenario fixtures for integration scenarios 1 to 15."""

import sys
from pathlib import Path
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

def seed_fixtures():
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    print("Connecting as neondb_owner to seed scenario fixtures...")
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                # -------------------------------------------------------------
                # 1. Base Stock: Ensure all materials have 50,000 at P01 & P02
                # -------------------------------------------------------------
                cur.execute("""
                    SELECT DISTINCT bi.material_id
                    FROM scm.bom_items bi
                    JOIN scm.bill_of_materials b ON b.bom_id = bi.bom_id
                    WHERE b.is_active = true;
                """)
                all_mats = [r[0] for r in cur.fetchall()]

                for idx, m in enumerate(all_mats, start=100):
                    stk_id_p01 = f"STK-FIXTURE-{idx:04d}-P01"
                    loc_id_p01 = "LOC-W01-ESD" if idx % 2 == 0 else "LOC-W01-MECH"
                    cur.execute("""
                        INSERT INTO scm.inventory_stock (
                            stock_id, location_id, material_id, lot_id, on_hand, allocated,
                            reserved, damaged_rejected, blocked, qc_hold, in_transit, tenant_id, plant_id
                        )
                        VALUES (%s, %s, %s, NULL, 50000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1000.0, 'T001', 'P01')
                        ON CONFLICT (stock_id) DO UPDATE
                        SET on_hand = 50000.0, allocated = 0.0, reserved = 0.0, blocked = 0.0, qc_hold = 0.0;
                    """, (stk_id_p01, loc_id_p01, m))

                    stk_id_p02 = f"STK-FIXTURE-{idx:04d}-P02"
                    loc_id_p02 = "LOC-W03-ESD" if idx % 2 == 0 else "LOC-W03-MECH"
                    cur.execute("""
                        INSERT INTO scm.inventory_stock (
                            stock_id, location_id, material_id, lot_id, on_hand, allocated,
                            reserved, damaged_rejected, blocked, qc_hold, in_transit, tenant_id, plant_id
                        )
                        VALUES (%s, %s, %s, NULL, 50000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1000.0, 'T001', 'P02')
                        ON CONFLICT (stock_id) DO UPDATE
                        SET on_hand = 50000.0, allocated = 0.0, reserved = 0.0, blocked = 0.0, qc_hold = 0.0;
                    """, (stk_id_p02, loc_id_p02, m))

                # Reset all standard inventory stock rows to 50,000 clean base
                cur.execute("""
                    UPDATE scm.inventory_stock
                    SET on_hand = 50000.0, allocated = 0.0, reserved = 0.0, blocked = 0.0, qc_hold = 0.0
                    WHERE stock_id LIKE 'STK-FIXTURE-%';
                """)

                # -------------------------------------------------------------
                # 2. Specific Scenario Stock Adjustments
                # -------------------------------------------------------------

                # Scenario 4: PRD-007 (BOM-0009) at plant P01. MAT-0010 (scrap=0.0153).
                # 600 * 1.0153 = 609.18. Setting on_hand = 609.18 caps PRD-007 to exactly 600 buildable.
                cur.execute("""
                    UPDATE scm.inventory_stock
                    SET on_hand = 0.0, allocated = 0.0, reserved = 0.0, blocked = 0.0, qc_hold = 0.0
                    WHERE material_id = 'MAT-0010' AND plant_id = 'P01';

                    UPDATE scm.inventory_stock
                    SET on_hand = 609.18, allocated = 0.0, reserved = 0.0, blocked = 0.0, qc_hold = 0.0, in_transit = 200.0
                    WHERE stock_id = (SELECT stock_id FROM scm.inventory_stock WHERE material_id = 'MAT-0010' AND plant_id = 'P01' LIMIT 1);
                """)

                # Scenario 6: Multi-line order sharing MAT-0014 for PRD-004 (BOM-0006) at P01.
                # MAT-0014 (scrap=0.0047). 750 * 1.0047 = 753.525.
                # Setting on_hand = 753.53 caps total buildable to exactly 750.
                cur.execute("""
                    UPDATE scm.inventory_stock
                    SET on_hand = 0.0, allocated = 0.0, reserved = 0.0, blocked = 0.0, qc_hold = 0.0
                    WHERE material_id = 'MAT-0014' AND plant_id = 'P01';

                    UPDATE scm.inventory_stock
                    SET on_hand = 753.53, allocated = 0.0, reserved = 0.0, blocked = 0.0, qc_hold = 0.0, in_transit = 0.0
                    WHERE stock_id = (SELECT stock_id FROM scm.inventory_stock WHERE material_id = 'MAT-0014' AND plant_id = 'P01' LIMIT 1);
                """)

                # Scenario 5 & 14: PRD-008 (BOM-0010) at plant P02.
                # MAT-0013 has 0 available at P02, 800 in-transit at P02, and 50,000 available at P01.
                cur.execute("""
                    UPDATE scm.inventory_stock
                    SET on_hand = 0.0, allocated = 0.0, reserved = 0.0, blocked = 0.0, qc_hold = 0.0, in_transit = 800.0
                    WHERE material_id = 'MAT-0013' AND plant_id = 'P02';
                """)

                # Scenario 7: PRD-006 (BOM-0008) at plant P02.
                # MAT-0012 at P02: 1000 on hand but 600 blocked + 400 qc_hold (0 available).
                # Expired lot LOT-SCEN7-EXP at P02 has 2000 on hand (expired 2026-10-01).
                cur.execute("""
                    UPDATE scm.inventory_stock
                    SET on_hand = 1000.0, allocated = 0.0, reserved = 0.0, blocked = 600.0, qc_hold = 400.0
                    WHERE material_id = 'MAT-0012' AND plant_id = 'P02';

                    INSERT INTO scm.material_lots (lot_id, material_id, supplier_lot_no, mfg_date, expiry_date, tenant_id, plant_id)
                    VALUES ('LOT-SCEN7-EXP', 'MAT-0012', 'SUPP-EXP-01', '2026-01-01', '2026-10-01', 'T001', 'P02')
                    ON CONFLICT (lot_id) DO UPDATE SET expiry_date = '2026-10-01';

                    INSERT INTO scm.inventory_stock (
                        stock_id, location_id, material_id, lot_id, on_hand, allocated,
                        reserved, damaged_rejected, blocked, qc_hold, in_transit, tenant_id, plant_id
                    )
                    VALUES ('STK-SCEN7-EXPIRED', 'LOC-W03-MECH', 'MAT-0012', 'LOT-SCEN7-EXP', 2000.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 'T001', 'P02')
                    ON CONFLICT (stock_id) DO UPDATE SET on_hand = 2000.0, lot_id = 'LOT-SCEN7-EXP', blocked = 0.0, qc_hold = 0.0;
                """)

                # -------------------------------------------------------------
                # 3. Seed Scenario Orders in scm.customer_orders & customer_order_items
                # -------------------------------------------------------------
                scenarios = [
                    # Scen 1: FG covers all (PRD-002 has 10,000 FG at P01)
                    ("SO-SCEN-01", "ITM-SCEN-01", "PRD-002", 5000.0, "2026-12-26", "BOM-0003", "P01"),
                    # Scen 2: FG covers part (PRD-003 has 2,000 FG at P01, remainder 500 covered by RM)
                    ("SO-SCEN-02", "ITM-SCEN-02", "PRD-003", 2500.0, "2026-12-26", "BOM-0004", "P01"),
                    # Scen 3: No FG, RM covers all (PRD-010, 1000 units at P01)
                    ("SO-SCEN-03", "ITM-SCEN-03", "PRD-010", 1000.0, "2026-12-26", "BOM-0013", "P01"),
                    # Scen 4: RM covers part (PRD-007 at P01, MAT-0010 limits to 600 buildable)
                    ("SO-SCEN-04", "ITM-SCEN-04", "PRD-007", 1000.0, "2026-12-26", "BOM-0009", "P01"),
                    # Scen 5: RM covers none (PRD-008 at P02, MAT-0013 has 0 available)
                    ("SO-SCEN-05", "ITM-SCEN-05", "PRD-008", 1000.0, "2026-12-26", "BOM-0010", "P02"),
                    # Scen 7: Blocked/expired exclusion (PRD-006 at P02, MAT-0012 blocked/expired)
                    ("SO-SCEN-07", "ITM-SCEN-07", "PRD-006", 1000.0, "2026-12-26", "BOM-0008", "P02"),
                    # Scen 8: Inactive BOM (BOM-0011 is inactive for PRD-009)
                    ("SO-SCEN-08", "ITM-SCEN-08", "PRD-009", 500.0, "2026-12-26", "BOM-0011", "P01"),
                    # Scen 10: Repeat & amendment
                    ("SO-SCEN-10", "ITM-SCEN-10", "PRD-002", 1000.0, "2026-12-26", "BOM-0003", "P01"),
                    # Scen 11: Parallel orders
                    ("SO-SCEN-11A", "ITM-SCEN-11A", "PRD-002", 1500.0, "2026-12-26", "BOM-0003", "P01"),
                    ("SO-SCEN-11B", "ITM-SCEN-11B", "PRD-002", 1500.0, "2026-12-26", "BOM-0003", "P01"),
                    # Scen 14: Cross plant stock reporting (PRD-008 at P02, stock at P01)
                    ("SO-SCEN-14", "ITM-SCEN-14", "PRD-008", 1000.0, "2026-12-26", "BOM-0010", "P02"),
                ]

                for so_id, itm_id, pid, qty, req_d, bid, plant in scenarios:
                    cur.execute("""
                        INSERT INTO scm.customer_orders (
                            order_id, customer_id, customer_po_no, requested_date, total_amount, status, plant_id
                        )
                        VALUES (%s, 'CUS-0001', %s, %s, 100000.0, 'confirmed', %s)
                        ON CONFLICT (order_id) DO UPDATE
                        SET requested_date = EXCLUDED.requested_date, plant_id = EXCLUDED.plant_id;
                    """, (so_id, so_id, req_d, plant))

                    cur.execute("""
                        INSERT INTO scm.customer_order_items (
                            item_id, order_id, product_id, quantity, unit_price, uom, bom_id, plant_id
                        )
                        VALUES (%s, %s, %s, %s, 100.0, 'PC', %s, %s)
                        ON CONFLICT (item_id) DO UPDATE
                        SET quantity = EXCLUDED.quantity, product_id = EXCLUDED.product_id, bom_id = EXCLUDED.bom_id, plant_id = EXCLUDED.plant_id;
                    """, (itm_id, so_id, pid, qty, bid, plant))

                # Scen 6: Multi-line order sharing MAT-0014
                cur.execute("""
                    INSERT INTO scm.customer_orders (
                        order_id, customer_id, customer_po_no, requested_date, total_amount, status, plant_id
                    )
                    VALUES ('SO-SCEN-06', 'CUS-0001', 'PO-SCEN-06', '2026-12-26', 200000.0, 'confirmed', 'P01')
                    ON CONFLICT (order_id) DO UPDATE SET plant_id = 'P01';
                """)

                cur.execute("""
                    INSERT INTO scm.customer_order_items (
                        item_id, order_id, product_id, quantity, unit_price, uom, bom_id, plant_id
                    )
                    VALUES 
                    ('ITM-SCEN-06-1', 'SO-SCEN-06', 'PRD-004', 500.0, 100.0, 'PC', 'BOM-0006', 'P01'),
                    ('ITM-SCEN-06-2', 'SO-SCEN-06', 'PRD-004', 500.0, 100.0, 'PC', 'BOM-0006', 'P01')
                    ON CONFLICT (item_id) DO UPDATE SET quantity = EXCLUDED.quantity, product_id = EXCLUDED.product_id, bom_id = EXCLUDED.bom_id;
                """)

                # Scen 9: Unknown SKU in public intake tables
                cur.execute("""
                    INSERT INTO public.customer_orders (
                        id, order_id, customer_po_no, client_name, requested_date, total_amount, status, currency
                    )
                    VALUES (9999, 'SO-INTAKE-SCEN-09', 'PO-INTAKE-09', 'Mystery Electronics Ltd', '2026-12-26', 50000.0, 'extracted', 'INR')
                    ON CONFLICT (id) DO UPDATE SET order_id = EXCLUDED.order_id;
                """)

                cur.execute("""
                    INSERT INTO public.customer_order_items (
                        id, order_fk_id, item_id, order_id, sku, product, quantity, unit_price, line_total, expected_delivery_date
                    )
                    VALUES (9999, 9999, 'ITM-INTAKE-09', 'SO-INTAKE-SCEN-09', 'UNKNOWN-SKU-999', 'Quantum Holographic Projector', 100, 500.0, 50000.0, '2026-12-26')
                    ON CONFLICT (id) DO UPDATE SET sku = EXCLUDED.sku, product = EXCLUDED.product;
                """)

    print("[SUCCESS] All scenario fixtures seeded successfully!")

if __name__ == "__main__":
    seed_fixtures()
