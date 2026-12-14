import sys
from pathlib import Path
import json

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.mcp_servers.inventory_server import (
    load_order_lines,
    check_finished_goods,
    check_bom_availability,
    reserve_stock,
    record_shortfall,
    get_inventory_result
)

def run_demo():
    print("Testing demo order SO-000883 via Inventory FastMCP tools (dry-run)...")

    # 1. load_order_lines
    res1 = load_order_lines(
        order_id="SO-000883",
        source="dataset",
        plant_id="P01",
        as_of="2026-11-26",
        dry_run=True
    )
    plan_id = res1["plan_id"]
    print(f"1. load_order_lines -> plan_id: {plan_id}, lines: {res1['lines_count']}")

    # 2. check_finished_goods
    res2 = check_finished_goods(plan_id)
    print(f"2. check_finished_goods -> FG take: {res2['lines'][0]['fg_take']}, remainder: {res2['lines'][0]['remainder_needed']}")

    # 3. check_bom_availability
    res3 = check_bom_availability(plan_id)
    summary = res3["items_summary"][0]
    print(f"3. check_bom_availability -> Route: {res3['overall_route']}, Lot A: {summary['lot_a_qty']}, Lot B: {summary['lot_b_qty']}, Shortfalls: {summary['shortfalls_count']}")

    # 4. reserve_stock (dry_run)
    res4 = reserve_stock(plan_id)
    print(f"4. reserve_stock -> status: {res4['status']}")

    # 5. record_shortfall
    if summary["shortfalls_count"] > 0:
        res5 = record_shortfall(plan_id)
        print(f"5. record_shortfall -> alerts: {res5['alerts_count']}, proposals: {res5['proposals_count']}")
    else:
        print("5. record_shortfall -> skipped (no shortfalls)")

    # 6. get_inventory_result
    result = get_inventory_result(plan_id)
    print("\n" + "=" * 65)
    print("DEMO ORDER SO-000883 RESULT:")
    print("=" * 65)
    print(f"Order ID:       {result['order_id']}")
    print(f"Overall Route:  {result['overall_route']}")
    item = result["items"][0]
    print(f"Product:        {item['product_id']} ({item['sku']})")
    print(f"Ordered Qty:    {item['ordered_qty']}")
    print(f"FG Reserved:    {item['fg']['reserved_qty']}")
    print(f"Lot A (Build):  {item['lot_a']['qty']}")
    print(f"Lot B (Short):  {item['lot_b']['qty']}")
    print(f"Limiting Mats:  {item['limiting_materials']}")
    print(f"Handoffs:       {result['handoffs']}")
    print(f"Explanation:    {result['explanation']}")
    print("=" * 65)

if __name__ == "__main__":
    run_demo()
