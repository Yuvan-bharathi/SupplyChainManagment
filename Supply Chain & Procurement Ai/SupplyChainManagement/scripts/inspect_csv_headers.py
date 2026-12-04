import csv
from pathlib import Path

DATA_DIR = Path("cache/supply_chain_data/supply_chain_agent_data_v1_2_1")

TABLES = [
    "plants", "warehouses", "storage_locations", "products", "materials",
    "uom_conversions", "bill_of_materials", "bom_items", "material_policies",
    "material_lots", "inventory_stock", "inventory_movements", "stock_reservations",
    "inventory_projections", "shortage_alerts", "shortage_impacts",
    "replenishment_proposals", "transfer_proposals", "customer_orders",
    "customer_order_items", "business_calendars", "suppliers", "supplier_materials"
]

def main():
    for tbl in TABLES:
        p = DATA_DIR / f"{tbl}.csv"
        if not p.exists():
            print(f"MISSING: {tbl}.csv")
            continue
        with open(p, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            header = next(reader)
            row = next(reader, None)
            print(f"\n{tbl} ({len(header)} cols):")
            print("  Cols:", header)
            if row:
                print("  Sample:", row[:5])

if __name__ == "__main__":
    main()
