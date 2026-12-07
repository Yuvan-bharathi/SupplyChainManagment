"""Unit tests for the pure Decimal 5-step Allocation Ladder (Phase 3)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from src.engine.allocation_cost import CommercialTerms, CostParams
from src.engine.inventory_engine import (
    BOMDef,
    BOMItemDef,
    EvaluationSnapshot,
    FGStockBucket,
    OrderLineInput,
    StockBucket,
)
from src.engine.ladder import (
    DonorReservation,
    LadderItemContext,
    OrderProfile,
    check_preemption_net_saving,
    compute_order_urgency,
    compute_slack_days,
    evaluate_item_ladder,
)

AS_OF = date(2026, 12, 1)


def _base_cost_params() -> CostParams:
    return CostParams(
        delay_cost_pct_of_order_value_per_day=Decimal("0.0005"),
        line_stop_cost_per_day=Decimal(500000),
        unknown_eta_penalty_days=14,
        expedite_cost_pct=Decimal("0.02"),
        strategic_weight=Decimal("1.5"),
        key_weight=Decimal("1.2"),
        standard_weight=Decimal("1.0"),
        high_priority_weight=Decimal("1.3"),
    )


def _sample_snapshot(free_fg: Decimal, free_mat_a: Decimal, free_mat_b: Decimal) -> EvaluationSnapshot:
    return EvaluationSnapshot(
        plant_id="P01",
        as_of=AS_OF,
        fg_stock=[
            FGStockBucket(
                fg_stock_id=1,
                product_id="PRD-001",
                location_id="W01",
                plant_id="P01",
                on_hand=free_fg,
                allocated=Decimal(0),
                reserved=Decimal(0),
                damaged_rejected=Decimal(0),
                blocked=Decimal(0),
                qc_hold=Decimal(0),
                in_transit=Decimal(0),
            )
        ],
        rm_stock=[
            StockBucket(
                stock_id="STK-A",
                location_id="W01",
                material_id="MAT-A",
                lot_id="LOT-A",
                on_hand=free_mat_a,
                allocated=Decimal(0),
                reserved=Decimal(0),
                damaged_rejected=Decimal(0),
                blocked=Decimal(0),
                qc_hold=Decimal(0),
                in_transit=Decimal(0),
                plant_id="P01",
                expiry_date=date(2027, 6, 1),
            ),
            StockBucket(
                stock_id="STK-B",
                location_id="W01",
                material_id="MAT-B",
                lot_id="LOT-B",
                on_hand=free_mat_b,
                allocated=Decimal(0),
                reserved=Decimal(0),
                damaged_rejected=Decimal(0),
                blocked=Decimal(0),
                qc_hold=Decimal(0),
                in_transit=Decimal(0),
                plant_id="P01",
                expiry_date=date(2027, 6, 1),
            ),
        ],
        boms={
            "PRD-001": [
                BOMDef(
                    bom_id="BOM-001",
                    product_id="PRD-001",
                    version="1.0",
                    is_active=True,
                    valid_from=date(2026, 1, 1),
                    valid_to=None,
                    items=[
                        BOMItemDef("MAT-A", Decimal(1), Decimal(0)),
                        BOMItemDef("MAT-B", Decimal(2), Decimal(0)),
                    ],
                )
            ]
        },
        material_names={"MAT-A": "Display Panel", "MAT-B": "Battery Cell"},
        material_uoms={"MAT-A": "pcs", "MAT-B": "pcs"},
    )


def test_urgency_and_slack_hand_calculated():
    cp = _base_cost_params()
    # Standard order: total 100,000, late penalty 0.5%/day => 500 + 50 (0.05%) = 550.00/day
    std_ord = OrderProfile("SO-STD", "CUST-S", "P01", "normal", Decimal(100000), date(2026, 12, 20), Decimal(10))
    std_terms = CommercialTerms("CUST-S", "standard", Decimal("0.5"), Decimal(10), 0, False)
    u_std = compute_order_urgency(std_ord, cp, std_terms)
    assert u_std["daily_cost"] == Decimal("550.00")

    # Line-stop + key tier (1.2) + high prio (1.3) => (50 + 500000) * 1.2 * 1.3 = 780078.00/day
    ls_ord = OrderProfile("SO-LS", "CUST-L", "P01", "high", Decimal(100000), date(2026, 12, 5), Decimal(10))
    ls_terms = CommercialTerms("CUST-L", "key", Decimal(0), Decimal(0), 0, True)
    u_ls = compute_order_urgency(ls_ord, cp, ls_terms)
    assert u_ls["daily_cost"] == Decimal("780078.00")
    assert u_ls["daily_cost"] > u_std["daily_cost"]

    # Slack: requested 2026-12-20, earliest_replenish 2026-12-10, lead 7 -> ready 2026-12-17 -> +3 days
    assert compute_slack_days(date(2026, 12, 20), date(2026, 12, 10), 7) == 3
    # Requested 2026-12-15 -> -2 days
    assert compute_slack_days(date(2026, 12, 15), date(2026, 12, 10), 7) == -2


def test_full_ladder_l1_l2_l3_l5_partial_cascade():
    """Order needs 100: L1=30 free FG, L2=40 soft donor FG, L3=20 free RM, L5=10 shortfall."""
    cp = _base_cost_params()
    new_ord = OrderProfile("SO-NEW", "CUST-URG", "P01", "high", Decimal(1000000), date(2026, 12, 3), Decimal(100))
    new_terms = CommercialTerms("CUST-URG", "strategic", Decimal("1.0"), Decimal(20), 0, True)

    donor_terms = {
        "CUST-LOW": CommercialTerms("CUST-LOW", "standard", Decimal("0.1"), Decimal(5), 2, False),
    }
    fg_donors = [
        DonorReservation(
            reservation_id="FG-RES-1",
            resource_type="fg",
            resource_id="PRD-001",
            stock_ref_id="1",
            plant_id="P01",
            order_id="SO-DONOR-1",
            customer_id="CUST-LOW",
            order_status="confirmed",
            order_priority="normal",
            order_total_amount=Decimal(200000),
            order_requested_date=date(2026, 12, 28),
            order_total_qty=Decimal(40),
            reservation_type="soft",
            quantity=Decimal(40),
            expires_at=datetime.now(UTC) + timedelta(days=5),
            urgency_daily=Decimal("100.00"),
        )
    ]
    # Free RM allows 20 units: MAT-A needs 1/u (>=20), MAT-B needs 2/u (=40 for 20 units)
    snap = _sample_snapshot(free_fg=Decimal(30), free_mat_a=Decimal(25), free_mat_b=Decimal(40))
    ctx = LadderItemContext(
        line=OrderLineInput("ITM-1", "PRD-001", "OX1-128", Decimal(100), date(2026, 12, 3)),
        snapshot=snap,
        fg_donors=fg_donors,
        donor_terms=donor_terms,
        fg_replenish_eta=date(2026, 12, 10),
        rm_inbound_eta={"MAT-A": date(2026, 12, 12), "MAT-B": date(2026, 12, 12)},
    )
    res = evaluate_item_ladder(ctx, new_ord, new_terms, cp, AS_OF)
    assert res["l1_qty"] == Decimal(30)
    assert res["l2_qty"] == Decimal(40)
    assert res["l3_qty"] == Decimal(20)
    assert res["l4_qty"] == Decimal(0)
    assert res["l5_shortfall_qty"] == Decimal(10)
    assert len(res["l2_result"]["moves"]) == 1
    assert res["l2_result"]["moves"][0].donor_order_id == "SO-DONOR-1"


def test_donor_guards_and_ordering_lowest_urgency_furthest_date():
    cp = _base_cost_params()
    new_ord = OrderProfile("SO-NEW", "CUST-U", "P01", "high", Decimal(500000), date(2026, 12, 2), Decimal(20))
    new_terms = CommercialTerms("CUST-U", "strategic", Decimal("1.0"), Decimal(20), 0, True)

    fg_donors = [
        DonorReservation("R-HARD", "fg", "PRD-001", "1", "P01", "SO-HARD", "C1", "confirmed", "normal", Decimal(50000), date(2026, 12, 30), Decimal(20), "hard", Decimal(20), urgency_daily=Decimal(10)),
        DonorReservation("R-PWO", "fg", "PRD-001", "1", "P01", "SO-PWO", "C1", "confirmed", "normal", Decimal(50000), date(2026, 12, 30), Decimal(20), "soft", Decimal(20), has_active_work_order=True, urgency_daily=Decimal(10)),
        DonorReservation("R-SHIP", "fg", "PRD-001", "1", "P01", "SO-SHIP", "C1", "shipped", "normal", Decimal(50000), date(2026, 12, 30), Decimal(20), "soft", Decimal(20), urgency_daily=Decimal(10)),
        DonorReservation("R-P02", "fg", "PRD-001", "2", "P02", "SO-P02", "C1", "confirmed", "normal", Decimal(50000), date(2026, 12, 30), Decimal(20), "soft", Decimal(20), urgency_daily=Decimal(10)),
        DonorReservation("R-HIGH", "fg", "PRD-001", "1", "P01", "SO-HIGH", "C1", "confirmed", "high", Decimal(900000), date(2026, 12, 30), Decimal(20), "soft", Decimal(20), urgency_daily=Decimal(1500000)),
        DonorReservation("R-A", "fg", "PRD-001", "1", "P01", "SO-A", "C1", "confirmed", "normal", Decimal(100000), date(2026, 12, 15), Decimal(15), "soft", Decimal(15), urgency_daily=Decimal(200)),
        DonorReservation("R-B", "fg", "PRD-001", "1", "P01", "SO-B", "C1", "confirmed", "normal", Decimal(100000), date(2026, 12, 29), Decimal(12), "soft", Decimal(12), urgency_daily=Decimal(200)),
    ]
    ctx = LadderItemContext(
        line=OrderLineInput("ITM-1", "PRD-001", "OX1", Decimal(20), date(2026, 12, 2)),
        snapshot=_sample_snapshot(Decimal(0), Decimal(0), Decimal(0)),
        fg_donors=fg_donors,
        donor_terms={"C1": CommercialTerms("C1", "standard", Decimal(0), Decimal(0), 0, False)},
        fg_replenish_eta=date(2026, 12, 10),
    )
    res = evaluate_item_ladder(ctx, new_ord, new_terms, cp, AS_OF, allow_hard_reallocation=False)
    moves = res["l2_result"]["moves"]
    assert res["l2_qty"] == Decimal(20)
    assert [m.donor_order_id for m in moves] == ["SO-B", "SO-A"]
    assert moves[0].take_qty == Decimal(12)
    assert moves[1].take_qty == Decimal(8)
    reasons = {r["order_id"]: r["reason"] for r in res["l2_result"]["rejected_reasons"]}
    assert reasons["SO-HARD"] == "hard_reservation"
    assert reasons["SO-PWO"] == "active_production_work_order"
    assert reasons["SO-SHIP"] == "immovable_status:shipped"
    assert reasons["SO-P02"] == "different_plant"
    assert reasons["SO-HIGH"] == "donor_urgency_not_lower"


def test_net_saving_min_pct_and_l4_rejection_fallback():
    chk_fail = check_preemption_net_saving(Decimal("1000.00"), Decimal("960.00"), Decimal("5.0"))
    assert chk_fail["passes"] is False
    assert chk_fail["saving_pct"] == Decimal("4.00")

    chk_ok = check_preemption_net_saving(Decimal("1000.00"), Decimal("900.00"), Decimal("5.0"))
    assert chk_ok["passes"] is True
    assert chk_ok["net_saving"] == Decimal("100.00")

    cp = _base_cost_params()
    new_ord = OrderProfile("SO-N", "CU", "P01", "high", Decimal(500000), date(2026, 12, 3), Decimal(10))
    new_terms = CommercialTerms("CU", "strategic", Decimal("1.0"), Decimal(10), 0, True)
    snap = _sample_snapshot(Decimal(0), free_mat_a=Decimal(10), free_mat_b=Decimal(0))
    rm_donors = {
        "MAT-B": [
            DonorReservation(
                "RM-D1", "rm", "MAT-B", "STK-B", "P01", "SO-RM-DONOR", "CD",
                "confirmed", "normal", Decimal(50000), date(2026, 12, 28), Decimal(10),
                "soft", Decimal(12), urgency_daily=Decimal(50),
            )
        ]
    }
    ctx = LadderItemContext(
        line=OrderLineInput("ITM-1", "PRD-001", "OX1", Decimal(10), date(2026, 12, 3)),
        snapshot=snap,
        rm_donors_by_mat=rm_donors,
        donor_terms={"CD": CommercialTerms("CD", "standard", Decimal(0), Decimal(0), 0, False)},
        rm_inbound_eta={"MAT-B": date(2026, 12, 15)},
    )
    res = evaluate_item_ladder(ctx, new_ord, new_terms, cp, AS_OF, skip_steps={"L2"})
    assert res["l3_qty"] == Decimal(0)
    assert res["l4_qty"] == Decimal(6)
    assert res["l5_shortfall_qty"] == Decimal(4)
