import csv
from pathlib import Path
from collections import Counter

DATA_DIR = Path("cache/supply_chain_data/supply_chain_agent_data_v1_2_1")

def inspect_vocab():
    # 1. stock_reservations
    with open(DATA_DIR / "stock_reservations.csv", "r", encoding="utf-8") as f:
        r = csv.DictReader(f)
        types = Counter(row["reservation_type"] for row in r)
        print("stock_reservations.reservation_type:", types)

    # 2. shortage_alerts
    with open(DATA_DIR / "shortage_alerts.csv", "r", encoding="utf-8") as f:
        r = csv.DictReader(f)
        rows = list(r)
        alert_types = Counter(row["alert_type"] for row in rows)
        statuses = Counter(row["status"] for row in rows)
        print("shortage_alerts.alert_type:", alert_types)
        print("shortage_alerts.status:", statuses)

    # 3. replenishment_proposals
    with open(DATA_DIR / "replenishment_proposals.csv", "r", encoding="utf-8") as f:
        r = csv.DictReader(f)
        statuses = Counter(row["status"] for row in r)
        print("replenishment_proposals.status:", statuses)

    # 4. storage_locations
    with open(DATA_DIR / "storage_locations.csv", "r", encoding="utf-8") as f:
        r = csv.DictReader(f)
        print("\nStorage locations:")
        for row in r:
            print(f"  {row['location_id']} | wh={row['warehouse_id']} | plant={row['plant_id']} | zone={row['zone']} | cond={row['condition']}")

    # 5. warehouses
    with open(DATA_DIR / "warehouses.csv", "r", encoding="utf-8") as f:
        r = csv.DictReader(f)
        print("\nWarehouses:")
        for row in r:
            print(f"  {row['warehouse_id']} | {row['name']} | plant={row['plant_id']}")

    # 6. check existing inventory_stock for reserved vs soft reservations
    with open(DATA_DIR / "inventory_stock.csv", "r", encoding="utf-8") as f:
        r = csv.DictReader(f)
        stock_rows = list(r)
        print(f"\nTotal inventory_stock rows: {len(stock_rows)}")
        total_reserved = sum(float(x["reserved"]) for x in stock_rows)
        print(f"Total inventory_stock.reserved: {total_reserved}")

    with open(DATA_DIR / "stock_reservations.csv", "r", encoding="utf-8") as f:
        r = csv.DictReader(f)
        res_rows = list(r)
        print(f"Total stock_reservations rows: {len(res_rows)}")
        soft_qty = sum(float(x["quantity"]) for x in res_rows if x["reservation_type"] == "soft")
        print(f"Total soft reservations quantity: {soft_qty}")

if __name__ == "__main__":
    inspect_vocab()
