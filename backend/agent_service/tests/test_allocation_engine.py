"""Unit tests for Inventory Agent v3 conflict detector, cost model, baselines, and PuLP solver."""

from datetime import date
from decimal import Decimal

from src.engine.allocation_cost import (
    CommercialTerms,
    ConflictContext,
    CostParams,
    OrderDemand,
    SubstituteDef,
    VerifiedSignal,
    compute_all_baselines,
    evaluate_allocation_option,
    solve_milp_optimum,
)
from src.engine.conflict_detector import detect_conflicts


def _tiny_context(
    pool_qty: Decimal = Decimal(500),
    allow_sub: bool = True,
    sub_ratio: Decimal = Decimal(1),
    sub_max_pct: Decimal = Decimal(100),
    sub_needs_appr: bool = False,
    signals: list[VerifiedSignal] | None = None,
) -> ConflictContext:
    subs = []
    if allow_sub:
        subs.append(
            SubstituteDef(
                substitute_id="SUB-T1",
                material_id="MAT-X",
                substitute_material_id="MAT-XS",
                product_id="PRD-A",
                conversion_ratio=sub_ratio,
                max_substitution_pct=sub_max_pct,
                cost_delta_per_unit=Decimal(50),
                requires_customer_approval=sub_needs_appr,
                valid_from=date(2025, 1, 1),
                valid_to=date(2028, 12, 31),
                sub_available_qty=Decimal(1000),
            )
        )
    return ConflictContext(
        conflict_id="CONF-TEST",
        plant_id="P01",
        as_of_date=date(2026, 12, 1),
        production_lead_days=7,
        orders=[
            OrderDemand(
                order_id="ORD-A",
                customer_id="CUS-A",
                product_id="PRD-A",
                priority="normal",
                total_amount=Decimal(3000000),
                requested_date=date(2026, 12, 22),
                created_at="2026-11-26",
                material_demands={"MAT-X": Decimal(300)},
            ),
            OrderDemand(
                order_id="ORD-B",
                customer_id="CUS-B",
                product_id="PRD-B",
                priority="high",
                total_amount=Decimal(2500000),
                requested_date=date(2026, 12, 12),
                created_at="2026-11-28",
                material_demands={"MAT-X": Decimal(250)},
            ),
            OrderDemand(
                order_id="ORD-C",
                customer_id="CUS-C",
                product_id="PRD-C",
                priority="normal",
                total_amount=Decimal(4500000),
                requested_date=date(2026, 12, 16),
                created_at="2026-11-29",
                material_demands={"MAT-X": Decimal(150)},
            ),
        ],
        movable_pool={"MAT-X": pool_qty},
        inbound_eta={"MAT-X": date(2026, 12, 18)},
        terms={
            "CUS-A": CommercialTerms("CUS-A", "standard", Decimal("0.2"), Decimal(5), 5, False),
            "CUS-B": CommercialTerms("CUS-B", "key", Decimal("0.5"), Decimal(8), 3, True),
            "CUS-C": CommercialTerms("CUS-C", "strategic", Decimal("1.0"), Decimal(10), 2, False),
        },
        substitutes=subs,
        cost_params=CostParams(),
        verified_signals=signals or [],
    )


def test_cost_components_late_penalty_cap_delay_line_stop_and_sub():
    ctx = _tiny_context()
    # Delay all of ORD-B (250 short, ETA 2026-12-18 + 7 = 2026-12-25, req 2026-12-12 => 13 delay days)
    # Plus ORD-A uses 200 units of substitute (200 * 50 = 10,000)
    allocs = [
        {"order_id": "ORD-A", "material_id": "MAT-X", "from_stock_qty": 100, "substitute": {"substitute_id": "SUB-T1", "substitute_material_id": "MAT-XS", "qty": 200}, "shortfall_qty": 0},
        {"order_id": "ORD-B", "material_id": "MAT-X", "from_stock_qty": 0, "substitute": None, "shortfall_qty": 250},
        {"order_id": "ORD-C", "material_id": "MAT-X", "from_stock_qty": 150, "substitute": None, "shortfall_qty": 0},
    ]
    res = evaluate_allocation_option(ctx, allocs)
    assert res["valid"] is True
    assert res["per_order_cost"]["ORD-A"] == 10000.0
    assert res["per_order_cost"]["ORD-C"] == 0.0
    assert res["delay_days"]["ORD-B"] == 13
    # ORD-B manual check:
    # billable_days = 13 - 3 = 10; pct = 10 * 0.005 = 0.05 (under cap 0.08) -> late_penalty = 0.05 * 2,500,000 = 125,000
    # delay_cost = 0.0005 * 13 * 2,500,000 = 16,250
    # line_stop = 500,000 * 13 = 6,500,000
    # total unweighted = 6,641,250; weights = 1.2 (key) * 1.3 (high) = 1.56 => 10,360,350.00
    assert res["per_order_cost"]["ORD-B"] == 10360350.0


def test_penalty_cap_and_unknown_eta_default():
    ctx = _tiny_context()
    ctx.inbound_eta["MAT-X"] = None  # Unknown ETA => uses unknown_eta_penalty_days = 14
    # Change CUS-A to high penalty rate with 5% cap so 14 days hits cap (14-5=9 * 1% = 9% capped to 5%)
    ctx.terms["CUS-A"] = CommercialTerms("CUS-A", "standard", Decimal("1.0"), Decimal(5), 5, False)
    allocs = [
        {"order_id": "ORD-A", "material_id": "MAT-X", "from_stock_qty": 0, "substitute": None, "shortfall_qty": 300},
        {"order_id": "ORD-B", "material_id": "MAT-X", "from_stock_qty": 250, "substitute": None, "shortfall_qty": 0},
        {"order_id": "ORD-C", "material_id": "MAT-X", "from_stock_qty": 150, "substitute": None, "shortfall_qty": 0},
    ]
    res = evaluate_allocation_option(ctx, allocs)
    assert res["valid"] is True
    assert "unknown_eta:MAT-X" in res["flags"]
    assert res["delay_days"]["ORD-A"] == 14
    # Capped late penalty = 0.05 * 3,000,000 = 150,000; delay_cost = 0.0005 * 14 * 3,000,000 = 21,000 => 171,000
    assert res["per_order_cost"]["ORD-A"] == 171000.0


def test_solver_matches_brute_force_on_tiny_case():
    # Tiny 3-order discrete step brute force check (steps of 50 units, pool = 500)
    # With sub cost 50/unit vs delay cost 15/unit on ORD-A, true optimum delays ORD-A 200 units (3,000 INR)
    ctx = _tiny_context()
    solver_res = solve_milp_optimum(ctx)

    # Brute force in increments of 50 over (a_stk, a_sub, b_stk, c_stk)
    best_bf = float("inf")
    for a_stk in range(0, 301, 50):
        for a_sub in range(0, 301 - a_stk, 50):
            for b_stk in range(0, 251, 50):
                for c_stk in range(0, 151, 50):
                    if a_stk + b_stk + c_stk > 500:
                        continue
                    a_short = 300 - a_stk - a_sub
                    ev = evaluate_allocation_option(
                        ctx,
                        [
                            {"order_id": "ORD-A", "material_id": "MAT-X", "from_stock_qty": a_stk, "substitute": {"substitute_id": "SUB-T1", "substitute_material_id": "MAT-XS", "qty": a_sub}, "shortfall_qty": a_short},
                            {"order_id": "ORD-B", "material_id": "MAT-X", "from_stock_qty": b_stk, "shortfall_qty": 250 - b_stk},
                            {"order_id": "ORD-C", "material_id": "MAT-X", "from_stock_qty": c_stk, "shortfall_qty": 150 - c_stk},
                        ],
                    )
                    if ev["valid"] and ev["total_cost"] < best_bf:
                        best_bf = ev["total_cost"]
    assert solver_res["total_cost"] == best_bf == 3000.0

    # When substitute delta is 10/unit (< 15/unit delay cost on A), optimum uses 200 substitute (2,000 INR)
    ctx_cheap_sub = _tiny_context()
    ctx_cheap_sub.substitutes[0].cost_delta_per_unit = Decimal(10)
    solver_cheap = solve_milp_optimum(ctx_cheap_sub)
    assert solver_cheap["total_cost"] == 2000.0


def test_substitute_conversion_ratio_and_max_pct():
    # conversion_ratio = 2.0 (1 unit base = 2 units substitute), max_substitution_pct = 50%
    ctx = _tiny_context(sub_ratio=Decimal(2), sub_max_pct=Decimal(50))
    # Max base equiv for ORD-A (req=300) is 50% = 150 base -> requires 300 sub units
    ok_alloc = [
        {"order_id": "ORD-A", "material_id": "MAT-X", "from_stock_qty": 150, "substitute": {"substitute_id": "SUB-T1", "substitute_material_id": "MAT-XS", "qty": 300}, "shortfall_qty": 0},
        {"order_id": "ORD-B", "material_id": "MAT-X", "from_stock_qty": 250, "shortfall_qty": 0},
        {"order_id": "ORD-C", "material_id": "MAT-X", "from_stock_qty": 100, "shortfall_qty": 50},
    ]
    res_ok = evaluate_allocation_option(ctx, ok_alloc)
    assert res_ok["valid"] is True
    assert res_ok["per_order_cost"]["ORD-A"] == 15000.0  # 300 sub units * 50

    # Exceed max_substitution_pct (160 base = 320 sub units > 50% of 300)
    bad_alloc = [
        {"order_id": "ORD-A", "material_id": "MAT-X", "from_stock_qty": 140, "substitute": {"substitute_id": "SUB-T1", "substitute_material_id": "MAT-XS", "qty": 320}, "shortfall_qty": 0},
        {"order_id": "ORD-B", "material_id": "MAT-X", "from_stock_qty": 250, "shortfall_qty": 0},
        {"order_id": "ORD-C", "material_id": "MAT-X", "from_stock_qty": 110, "shortfall_qty": 40},
    ]
    res_bad = evaluate_allocation_option(ctx, bad_alloc)
    assert res_bad["valid"] is False
    assert any("max_substitution_pct" in e for e in res_bad["errors"])


def test_signal_changes_recommendation_when_confident():
    ctx_no_sig = _tiny_context(pool_qty=Decimal(300), allow_sub=False)
    # Remove line stop from B and make C clearly higher value than A
    ctx_no_sig.terms["CUS-B"] = CommercialTerms("CUS-B", "standard", Decimal("0.2"), Decimal(5), 5, False)
    ctx_no_sig.orders = [ctx_no_sig.orders[0], ctx_no_sig.orders[2]]  # A (300, standard) vs C (150, strategic) -> C gets 150, A gets 150
    base_no_sig = compute_all_baselines(ctx_no_sig)["solver_optimum"]
    a_alloc_base = next(x["from_stock_qty"] for x in base_no_sig["allocations"] if x["order_id"] == "ORD-A")
    assert a_alloc_base == 150

    # Add line_stop signal on ORD-A with confidence >= 0.8 => ORD-A gets 300, ORD-C gets 0
    ctx_with_sig = _tiny_context(
        pool_qty=Decimal(300),
        allow_sub=False,
        signals=[VerifiedSignal("ORD-A", "line_stop", "line stops Friday", 0.9)],
    )
    ctx_with_sig.orders = [ctx_with_sig.orders[0], ctx_with_sig.orders[2]]
    base_with_sig = compute_all_baselines(ctx_with_sig)["solver_optimum"]
    a_alloc_sig = next(x["from_stock_qty"] for x in base_with_sig["allocations"] if x["order_id"] == "ORD-A")
    assert a_alloc_sig == 300


def test_conflict_detector_real_db_scn05_scn06_scn13_exclusion():
    confs = detect_conflicts(plant_id="P01", as_of=date(2026, 12, 1), persist=False)
    by_mat = {tuple(c["material_ids"]): c for c in confs}

    # SCN-ALLOC-05: hard-reserved order SO-ALLOC-05H must NOT appear in competing order_ids
    assert ("MAT-ALLOC-05",) in by_mat
    assert by_mat[("MAT-ALLOC-05",)]["order_ids"] == ["SO-ALLOC-05A", "SO-ALLOC-05B"]

    # SCN-ALLOC-06: in_production order SO-ALLOC-06P must NOT appear
    assert ("MAT-ALLOC-06",) in by_mat
    assert by_mat[("MAT-ALLOC-06",)]["order_ids"] == ["SO-ALLOC-06A", "SO-ALLOC-06B"]

    # SCN-ALLOC-13: MAT-ALLOC-13X and MAT-ALLOC-13Y merged into ONE conflict
    assert ("MAT-ALLOC-13X", "MAT-ALLOC-13Y") in by_mat
    assert by_mat[("MAT-ALLOC-13X", "MAT-ALLOC-13Y")]["order_ids"] == ["SO-ALLOC-13A", "SO-ALLOC-13B", "SO-ALLOC-13C"]
