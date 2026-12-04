"""Idempotent dataset loader for Supply Chain Management tables into schema scm."""

import argparse
import csv
import sys
from pathlib import Path
from typing import Any
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

DATA_DIR = Path("cache/supply_chain_data/supply_chain_agent_data_v1_2_1")

# Tables in topological dependency order
TABLE_SPECS = [
    ("plants", "plants.csv", [
        "plant_id", "name", "state", "gstin", "tenant_id", "created_at", "updated_at"
    ]),
    ("warehouses", "warehouses.csv", [
        "warehouse_id", "name", "location", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("storage_locations", "storage_locations.csv", [
        "location_id", "warehouse_id", "zone", "bin", "capacity", "condition", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("products", "products.csv", [
        "product_id", "sku", "name", "description", "hsn_code", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("materials", "materials.csv", [
        "material_id", "code", "name", "unit_of_measure", "material_class", "tracking_level",
        "shelf_life_days", "standard_cost", "currency_code", "hsn_code", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("uom_conversions", "uom_conversions.csv", [
        "conversion_id", "material_id", "from_uom", "to_uom", "factor", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("bill_of_materials", "bill_of_materials.csv", [
        "bom_id", "product_id", "version", "is_active", "valid_from", "valid_to", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("bom_items", "bom_items.csv", [
        "bom_item_id", "bom_id", "material_id", "quantity", "scrap_factor", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("material_policies", "material_policies.csv", [
        "policy_id", "material_id", "safety_stock", "max_stock", "reorder_point", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("material_lots", "material_lots.csv", [
        "lot_id", "material_id", "supplier_lot_no", "mfg_date", "expiry_date", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("inventory_stock", "inventory_stock.csv", [
        "stock_id", "location_id", "material_id", "lot_id", "on_hand", "allocated", "reserved",
        "damaged_rejected", "blocked", "qc_hold", "in_transit", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("inventory_movements", "inventory_movements.csv", [
        "movement_id", "material_id", "location_id", "lot_id", "movement_type", "quantity",
        "reference", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("stock_reservations", "stock_reservations.csv", [
        "reservation_id", "order_id", "stock_id", "quantity", "expires_at", "order_item_id",
        "bom_id", "reservation_type", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("inventory_projections", "inventory_projections.csv", [
        "projection_id", "material_id", "projection_date", "projected_qty", "run_id",
        "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("shortage_alerts", "shortage_alerts.csv", [
        "alert_id", "material_id", "order_id", "shortage_date", "qty_short", "alert_type",
        "status", "run_id", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("shortage_impacts", "shortage_impacts.csv", [
        "impact_id", "alert_id", "workflow_id", "material_id", "qty_short", "need_by",
        "production_order_id", "customer_order_id", "earliest_impact_date", "run_id",
        "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("replenishment_proposals", "replenishment_proposals.csv", [
        "proposal_id", "material_id", "qty_needed", "rationale", "status", "run_id",
        "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("transfer_proposals", "transfer_proposals.csv", [
        "transfer_id", "material_id", "from_plant", "to_plant", "quantity", "status",
        "run_id", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("customer_orders", "customer_orders.csv", [
        "order_id", "customer_id", "customer_po_no", "source_document_id", "requested_date",
        "promised_date", "feasibility_status", "total_amount", "currency_code", "status",
        "ship_to", "priority", "payment_terms", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("customer_order_items", "customer_order_items.csv", [
        "item_id", "order_id", "product_id", "quantity", "unit_price", "uom", "line_status",
        "bom_id", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("business_calendars", "business_calendars.csv", [
        "calendar_id", "name", "working_days", "work_start", "work_end", "timezone",
        "holiday_source", "status", "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("suppliers", "suppliers.csv", [
        "supplier_id", "name", "email", "gstin", "country", "risk_tier",
        "tenant_id", "plant_id", "created_at", "updated_at"
    ]),
    ("supplier_materials", "supplier_materials.csv", [
        "sm_id", "supplier_id", "material_id", "current_price", "currency_code",
        "avg_lead_time", "moq", "approved", "order_multiple", "tenant_id", "plant_id",
        "created_at", "updated_at"
    ])
]

# Expected row counts from README
EXPECTED_COUNTS = {
    "plants": 2,
    "warehouses": 4,
    "storage_locations": 14,
    "products": 12,
    "materials": 43,
    "uom_conversions": 43,
    "bill_of_materials": 15,
    "bom_items": 522,
    "material_policies": 84,
    "material_lots": 557,
    "inventory_stock": 108,
    "inventory_movements": 41392,
    "stock_reservations": 562,
    "inventory_projections": 17808,
    "shortage_alerts": 406,
    "shortage_impacts": 317,
    "replenishment_proposals": 2564,
    "transfer_proposals": 44,
    "customer_orders": 901,
    "customer_order_items": 1136,
    "business_calendars": 1,
    "suppliers": 18,
    "supplier_materials": 100
}

def clean_val(v: str) -> Any:
    if v is None:
        return None
    s = str(v).strip()
    if s == "" or s.lower() == "null":
        return None
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    return s

def load_data(reset: bool = False):
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    print("Connecting as neondb_owner...")
    with psycopg.connect(admin_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                if reset:
                    print("Reset requested. Truncating scm tables with CASCADE...")
                    reversed_tables = [spec[0] for spec in reversed(TABLE_SPECS)]
                    for tbl in reversed_tables:
                        cur.execute(f"TRUNCATE TABLE scm.{tbl} CASCADE;")
                    cur.execute("TRUNCATE TABLE scm.fg_reservations CASCADE;")
                    cur.execute("TRUNCATE TABLE scm.finished_goods_stock CASCADE;")
                    cur.execute("TRUNCATE TABLE scm.inventory_check_plans CASCADE;")
                    cur.execute("TRUNCATE TABLE scm.inventory_check_runs CASCADE;")
                    print("Truncation complete.")

                # Load tables
                print("\nLoading dataset tables into schema scm:")
                for tbl, csv_file, cols in TABLE_SPECS:
                    csv_path = DATA_DIR / csv_file
                    if not csv_path.exists():
                        print(f"  [ERROR] File missing: {csv_path}")
                        continue

                    # Check current count
                    cur.execute(f"SELECT COUNT(*) FROM scm.{tbl};")
                    curr_count = cur.fetchone()[0]
                    if curr_count > 0 and not reset:
                        print(f"  scm.{tbl:<25} already has {curr_count} rows (skipping)")
                        continue

                    rows_to_insert = []
                    with open(csv_path, "r", encoding="utf-8") as f:
                        reader = csv.DictReader(f)
                        for r in reader:
                            row_vals = [clean_val(r.get(c)) for c in cols]
                            rows_to_insert.append(row_vals)

                    cols_str = ", ".join(cols)
                    placeholders = ", ".join(["%s"] * len(cols))
                    insert_sql = f"INSERT INTO scm.{tbl} ({cols_str}) VALUES ({placeholders}) ON CONFLICT DO NOTHING;"

                    cur.executemany(insert_sql, rows_to_insert)
                    cur.execute(f"SELECT COUNT(*) FROM scm.{tbl};")
                    final_cnt = cur.fetchone()[0]
                    expected = EXPECTED_COUNTS.get(tbl, "?")
                    print(f"  scm.{tbl:<25} loaded: {final_cnt:>6} rows (expected: {expected})")

    # Verification summary
    print("\n" + "=" * 65)
    print(f"{'Table':<28} | {'Loaded Rows':<12} | {'Expected':<10} | {'Status'}")
    print("-" * 65)
    all_matched = True
    with psycopg.connect(admin_url) as conn:
        with conn.cursor() as cur:
            for tbl, _, _ in TABLE_SPECS:
                cur.execute(f"SELECT COUNT(*) FROM scm.{tbl};")
                cnt = cur.fetchone()[0]
                exp = EXPECTED_COUNTS.get(tbl)
                status = "MATCH" if cnt == exp else f"MISMATCH ({cnt} vs {exp})"
                if cnt != exp:
                    all_matched = False
                print(f"scm.{tbl:<24} | {cnt:<12} | {exp:<10} | {status}")

    print("=" * 65)
    if all_matched:
        print("[SUCCESS] All 23 tables matched exact expected row counts!")
    else:
        print("[WARNING] Some row counts differed from expectations.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Load supply chain dataset into scm schema")
    parser.add_argument("--reset", action="store_true", help="Truncate tables before loading")
    args = parser.parse_args()
    load_data(reset=args.reset)
