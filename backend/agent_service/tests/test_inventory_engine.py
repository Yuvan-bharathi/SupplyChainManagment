"""Unit tests for the deterministic inventory engine."""

from datetime import date
from decimal import Decimal
import pytest

from src.engine.inventory_engine import (
    InventoryEngine,
    EvaluationSnapshot,
    OrderLineInput,
    StockBucket,
    FGStockBucket,
    BOMDef,
    BOMItemDef,
    subtract_working_days,
)


def test_subtract_working_days_calendar():
    """Verify Mon-Sat calendar working day subtraction."""
    # 2026-12-26 is a Saturday
    start_sat = date(2026, 12, 26)
    assert start_sat.weekday() == 5  # Saturday

    # 1 working day before Saturday is Friday (2026-12-25)
    d1 = subtract_working_days(start_sat, 1)
    assert d1 == date(2026, 12, 25)

    # 2026-12-28 is a Monday
    start_mon = date(2026, 12, 28)
    assert start_mon.weekday() == 0  # Monday

    # 1 working day before Monday is Saturday (skipping Sunday 27th)
    d_mon1 = subtract_working_days(start_mon, 1)
    assert d_mon1 == date(2026, 12, 26)

    # 10 working days before 2026-12-26 (lead=7 + buffer=3)
    # Sat 26: 1->Fri 25, 2->Thu 24, 3->Wed 23, 4->Tue 22, 5->Mon 21,
    # 6->Sat 19 (skip Sun 20), 7->Fri 18, 8->Thu 17, 9->Wed 16, 10->Tue 15
    d10 = subtract_working_days(start_sat, 10)
    assert d10 == date(2026, 12, 15)


def test_availability_formula_and_floor():
    """Formula: available = on_hand - allocated - reserved - damaged_rejected - blocked - qc_hold."""
    bucket = StockBucket(
        stock_id="STK-001",
        location_id="LOC-001",
        material_id="MAT-001",
        lot_id=None,
        on_hand=Decimal("1000.0"),
        allocated=Decimal("200.0"),
        reserved=Decimal("100.0"),
        damaged_rejected=Decimal("50.0"),
        blocked=Decimal("150.0"),
        qc_hold=Decimal("100.0"),
        in_transit=Decimal("500.0"),
        plant_id="P01"
    )
    # raw = 1000 - 200 - 100 - 50 - 150 - 100 = 400
    assert bucket.raw_available == Decimal("400.0")
    assert bucket.net_available == Decimal("400.0")

    # Overflow case (raw < 0) floored at 0
    bucket_neg = StockBucket(
        stock_id="STK-002",
        location_id="LOC-001",
        material_id="MAT-001",
        lot_id=None,
        on_hand=Decimal("100.0"),
        allocated=Decimal("50.0"),
        reserved=Decimal("60.0"),
        damaged_rejected=Decimal("0.0"),
        blocked=Decimal("0.0"),
        qc_hold=Decimal("0.0"),
        in_transit=Decimal("0.0"),
        plant_id="P01"
    )
    assert bucket_neg.raw_available == Decimal("-10.0")
    assert bucket_neg.net_available == Decimal("0.0")


def test_scrap_factor_and_uom_conversion():
    """Verify scrap factor per unit requirement calculation."""
    # quantity = 2, scrap_factor = 0.05 -> 2 * 1.05 = 2.10
    bom_item = BOMItemDef(
        material_id="MAT-001",
        quantity=Decimal("2.0"),
        scrap_factor=Decimal("0.05"),
        uom="PC",
        uom_factor=Decimal("1.0")
    )
    assert bom_item.per_unit_requirement == Decimal("2.10")

    # UOM factor conversion (e.g. 1 TRAY = 100 PC)
    bom_item_uom = BOMItemDef(
        material_id="MAT-002",
        quantity=Decimal("1.0"),
        scrap_factor=Decimal("0.0"),
        uom="TRAY",
        uom_factor=Decimal("100.0")
    )
    assert bom_item_uom.per_unit_requirement == Decimal("100.0")


def test_fefo_and_expired_lot_exclusion():
    """Expired lots must be excluded, valid lots sorted earliest expiry first."""
    as_of = date(2026, 11, 30)

    # Lot 1 expired on 2026-11-20
    b_expired = StockBucket(
        stock_id="STK-EXP", location_id="LOC-1", material_id="MAT-001", lot_id="LOT-1",
        on_hand=Decimal("500.0"), allocated=Decimal("0"), reserved=Decimal("0"),
        damaged_rejected=Decimal("0"), blocked=Decimal("0"), qc_hold=Decimal("0"),
        in_transit=Decimal("0"), plant_id="P01", expiry_date=date(2026, 11, 20)
    )
    # Lot 2 expires 2026-12-15 (valid, earlier)
    b_valid1 = StockBucket(
        stock_id="STK-V1", location_id="LOC-1", material_id="MAT-001", lot_id="LOT-2",
        on_hand=Decimal("300.0"), allocated=Decimal("0"), reserved=Decimal("0"),
        damaged_rejected=Decimal("0"), blocked=Decimal("0"), qc_hold=Decimal("0"),
        in_transit=Decimal("0"), plant_id="P01", expiry_date=date(2026, 12, 15)
    )
    # Lot 3 expires 2027-01-30 (valid, later)
    b_valid2 = StockBucket(
        stock_id="STK-V2", location_id="LOC-1", material_id="MAT-001", lot_id="LOT-3",
        on_hand=Decimal("400.0"), allocated=Decimal("0"), reserved=Decimal("0"),
        damaged_rejected=Decimal("0"), blocked=Decimal("0"), qc_hold=Decimal("0"),
        in_transit=Decimal("0"), plant_id="P01", expiry_date=date(2027, 1, 30)
    )

    bom = BOMDef(
        bom_id="BOM-001", product_id="PRD-001", version="v1.0", is_active=True,
        valid_from=None, valid_to=None,
        items=[BOMItemDef(material_id="MAT-001", quantity=Decimal("1.0"))]
    )

    snapshot = EvaluationSnapshot(
        plant_id="P01",
        as_of=as_of,
        fg_stock=[],
        rm_stock=[b_expired, b_valid2, b_valid1],  # mixed order
        boms={"PRD-001": [bom]}
    )

    line = OrderLineInput(
        order_item_id="ITM-001", product_id="PRD-001", sku="SKU-001",
        ordered_qty=Decimal("500"), requested_date=date(2026, 12, 26)
    )

    route, results, handoffs, warnings = InventoryEngine.evaluate_order("SO-001", [line], snapshot)

    # Expired 500 units excluded! Available = 300 + 400 = 700.
    # Ordered = 500, so buildable = 500 -> full_material
    assert route == "full_material"
    res = results[0]
    assert res.lot_a["qty"] == Decimal("500")
    assert res.lot_b["qty"] == Decimal("0")


def test_in_memory_ledger_across_lines():
    """Multi-line order sharing a material: line 2 must see reduced stock."""
    as_of = date(2026, 11, 30)

    # 1,000 units of MAT-SHARED in stock
    stock = StockBucket(
        stock_id="STK-S1", location_id="LOC-1", material_id="MAT-SHARED", lot_id=None,
        on_hand=Decimal("1000.0"), allocated=Decimal("0"), reserved=Decimal("0"),
        damaged_rejected=Decimal("0"), blocked=Decimal("0"), qc_hold=Decimal("0"),
        in_transit=Decimal("0"), plant_id="P01"
    )

    bom1 = BOMDef(
        bom_id="BOM-001", product_id="PRD-A", version="v1.0", is_active=True,
        valid_from=None, valid_to=None,
        items=[BOMItemDef(material_id="MAT-SHARED", quantity=Decimal("1.0"))]
    )
    bom2 = BOMDef(
        bom_id="BOM-002", product_id="PRD-B", version="v1.0", is_active=True,
        valid_from=None, valid_to=None,
        items=[BOMItemDef(material_id="MAT-SHARED", quantity=Decimal("1.0"))]
    )

    snapshot = EvaluationSnapshot(
        plant_id="P01",
        as_of=as_of,
        fg_stock=[],
        rm_stock=[stock],
        boms={"PRD-A": [bom1], "PRD-B": [bom2]}
    )

    # Line 1 requests 600 units of PRD-A
    line1 = OrderLineInput(
        order_item_id="ITM-01", product_id="PRD-A", sku="SKU-A",
        ordered_qty=Decimal("600"), requested_date=date(2026, 12, 26)
    )
    # Line 2 requests 600 units of PRD-B (only 400 left after line 1!)
    line2 = OrderLineInput(
        order_item_id="ITM-02", product_id="PRD-B", sku="SKU-B",
        ordered_qty=Decimal("600"), requested_date=date(2026, 12, 26)
    )

    overall_route, results, handoffs, warnings = InventoryEngine.evaluate_order(
        "SO-MULTI", [line1, line2], snapshot
    )

    # Line 1 gets full_material (600 buildable)
    assert results[0].route == "full_material"
    assert results[0].lot_a["qty"] == Decimal("600")
    assert results[0].lot_b["qty"] == Decimal("0")

    # Line 2 sees only 400 left -> partial_material (lot A = 400, lot B = 200)
    assert results[1].route == "partial_material"
    assert results[1].lot_a["qty"] == Decimal("400")
    assert results[1].lot_b["qty"] == Decimal("200")
    assert results[1].lot_b["shortfalls"][0]["short_qty"] == 200.0

    assert overall_route == "mixed"


def test_property_lot_sum_equals_ordered():
    """Property test: lot_a + lot_b + fg_take == ordered_qty."""
    as_of = date(2026, 11, 30)

    fg = FGStockBucket(
        fg_stock_id=1, product_id="PRD-X", location_id="LOC-FG", plant_id="P01",
        on_hand=Decimal("350.0"), allocated=Decimal("50.0"), reserved=Decimal("0"),
        damaged_rejected=Decimal("0"), blocked=Decimal("0"), qc_hold=Decimal("0"),
        in_transit=Decimal("0")
    )
    # available FG = 300

    rm = StockBucket(
        stock_id="STK-X", location_id="LOC-RM", material_id="MAT-X", lot_id=None,
        on_hand=Decimal("500.0"), allocated=Decimal("0"), reserved=Decimal("0"),
        damaged_rejected=Decimal("0"), blocked=Decimal("0"), qc_hold=Decimal("0"),
        in_transit=Decimal("0"), plant_id="P01"
    )
    # available RM = 500

    bom = BOMDef(
        bom_id="BOM-X", product_id="PRD-X", version="v1.0", is_active=True,
        valid_from=None, valid_to=None,
        items=[BOMItemDef(material_id="MAT-X", quantity=Decimal("1.0"))]
    )

    snapshot = EvaluationSnapshot(
        plant_id="P01", as_of=as_of, fg_stock=[fg], rm_stock=[rm], boms={"PRD-X": [bom]}
    )

    line = OrderLineInput(
        order_item_id="ITM-P", product_id="PRD-X", sku="SKU-X",
        ordered_qty=Decimal("1000"), requested_date=date(2026, 12, 26)
    )

    route, results, handoffs, warnings = InventoryEngine.evaluate_order("SO-P", [line], snapshot)
    res = results[0]

    fg_take = res.fg["reserved_qty"]
    lot_a = res.lot_a["qty"]
    lot_b = res.lot_b["qty"]

    assert fg_take == Decimal("300")
    assert lot_a == Decimal("500")
    assert lot_b == Decimal("200")
    assert fg_take + lot_a + lot_b == line.ordered_qty
    assert route == "partial_material"
