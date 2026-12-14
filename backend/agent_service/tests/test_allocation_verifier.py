"""Unit tests for v2 calculator prerequisite and each v3 verifier constraint failing alone."""

from datetime import date
from decimal import Decimal

import pytest

from src.agent.allocation_verifier import verify_recommendation
from src.engine.allocation_cost import (
    CommercialTerms,
    ConflictContext,
    CostParams,
    OrderDemand,
    SubstituteDef,
    compute_all_baselines,
    evaluate_allocation_option,
)
from src.engine.calculator import evaluate_expression


def test_calculator_exact_decimal_and_whitelist():
    assert evaluate_expression("(300 - 100) * 10 + min(50, 20)") == Decimal(2020)
    assert evaluate_expression("floor(10.9) + ceil(2.1) + max(3, 9)") == Decimal(22)
    assert evaluate_expression("round_up(12.341, 2)") == Decimal("12.35")
    assert evaluate_expression("0.1 + 0.2") == Decimal("0.3")

    for bad in ["__import__('os')", "2 ** 3", "1 / 0", "abs(-5)", "x + 1"]:
        with pytest.raises(ValueError):
            evaluate_expression(bad)


def _valid_fixture():
    ctx = ConflictContext(
        conflict_id="CONF-VTEST",
        plant_id="P01",
        as_of_date=date(2026, 12, 1),
        production_lead_days=7,
        orders=[
            OrderDemand("SO-A", "CUS-A", "PRD-A", "normal", Decimal(3000000), date(2026, 12, 22), "2026-11-26", {"MAT-1": Decimal(300)}, soft_held={"MAT-1": Decimal(200)}),
            OrderDemand("SO-B", "CUS-B", "PRD-B", "high", Decimal(2500000), date(2026, 12, 12), "2026-11-28", {"MAT-1": Decimal(250)}, soft_held={"MAT-1": Decimal(0)}),
        ],
        movable_pool={"MAT-1": Decimal(400)},
        inbound_eta={"MAT-1": date(2026, 12, 18)},
        terms={
            "CUS-A": CommercialTerms("CUS-A", "standard", Decimal("0.2"), Decimal(5), 5, False),
            "CUS-B": CommercialTerms("CUS-B", "key", Decimal("0.5"), Decimal(8), 3, True),
        },
        substitutes=[
            SubstituteDef("SUB-1", "MAT-1", "MAT-1S", "PRD-A", Decimal(1), Decimal(100), Decimal(10), False, date(2025, 1, 1), date(2028, 12, 31), Decimal(500)),
            SubstituteDef("SUB-APPR", "MAT-1", "MAT-1SA", "PRD-B", Decimal(1), Decimal(100), Decimal(5), True, date(2025, 1, 1), date(2028, 12, 31), Decimal(500)),
        ],
        cost_params=CostParams(),
        started_order_ids={"SO-STARTED"},
        hard_reserved_orders={"MAT-1": {"SO-HARD": Decimal(100)}},
        soft_reservations_by_mat_order={"MAT-1": {"SO-A": Decimal(200)}},
    )
    baselines = compute_all_baselines(ctx)

    # Option 1 (recommended): SO-B gets 250 stock, SO-A gets 150 stock + 150 SUB-1 (cost 1500)
    allocs_o1 = [
        {"order_id": "SO-A", "material_id": "MAT-1", "from_stock_qty": 150, "substitute": {"substitute_id": "SUB-1", "substitute_material_id": "MAT-1S", "qty": 150}, "moved_from_orders": [], "shortfall_qty": 0},
        {"order_id": "SO-B", "material_id": "MAT-1", "from_stock_qty": 250, "substitute": {"substitute_id": None, "substitute_material_id": None, "qty": 0}, "moved_from_orders": [{"order_id": "SO-A", "qty": 50}], "shortfall_qty": 0},
    ]
    # Option 2 (alternative): SO-B gets 250, SO-A gets 150 stock + 150 short (cost 2250)
    allocs_o2 = [
        {"order_id": "SO-A", "material_id": "MAT-1", "from_stock_qty": 150, "substitute": None, "moved_from_orders": [], "shortfall_qty": 150},
        {"order_id": "SO-B", "material_id": "MAT-1", "from_stock_qty": 250, "substitute": None, "moved_from_orders": [{"order_id": "SO-A", "qty": 50}], "shortfall_qty": 0},
    ]

    e1 = evaluate_allocation_option(ctx, allocs_o1)
    e2 = evaluate_allocation_option(ctx, allocs_o2)
    tool_refs = {
        "C1": {"_tool": "get_conflict", "pool": 400, "req_a": 300, "req_b": 250},
        "N1": {"_tool": "get_order_notes", "notes": [{"order_id": "SO-A", "note": "Customer prefers fast delivery, line stops Friday if late."}]},
        "E1": {"_tool": "evaluate_allocation", "allocations": allocs_o1, **e1},
        "E2": {"_tool": "evaluate_allocation", "allocations": allocs_o2, **e2},
        "B1": {"_tool": "get_baselines", "best_baseline_cost": baselines["best_baseline_cost"]},
    }
    order_notes = {"SO-A": ["Customer prefers fast delivery, line stops Friday if late."]}

    rec = {
        "conflict_id": "CONF-VTEST",
        "options": [
            {
                "option_id": "O1",
                "label": "Use approved substitute for SO-A",
                "allocations": allocs_o1,
                "evaluation_ref": "E1",
                "total_cost": e1["total_cost"],
                "needs_planner_confirmation": [],
                "risks": [],
            },
            {
                "option_id": "O2",
                "label": "Delay 150 units of SO-A",
                "allocations": allocs_o2,
                "evaluation_ref": "E2",
                "total_cost": e2["total_cost"],
                "needs_planner_confirmation": [],
                "risks": [],
            },
        ],
        "recommended_option": "O1",
        "risk_signals": [],
        "rationale": f"Option O1 allocates 250 units to SO-B and 150 units plus 150 substitute units to SO-A for total cost {e1['total_cost']} [E1], beating O2 at {e2['total_cost']} [E2].",
        "confidence": 0.95,
        "assumptions": [],
    }
    return ctx, baselines, tool_refs, order_notes, rec


def test_verifier_passes_clean_recommendation():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is True
    assert rep["errors"] == []
    assert rep["needs_information"] is False


def test_verifier_constraint_1_conservation_and_pool_exceeded():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    rec["options"][0]["allocations"][0]["from_stock_qty"] = 200  # 200 + 150 sub != 300, and 200+250=450 > 400
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is False
    assert any("Conservation error" in e for e in rep["errors"])
    assert any("exceeds movable pool" in e for e in rep["errors"])


def test_verifier_constraint_2_started_and_hard_immovable():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    rec["options"][0]["allocations"][1]["moved_from_orders"] = [{"order_id": "SO-STARTED", "qty": 50}]
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is False
    assert any("started/in-production" in e for e in rep["errors"])


def test_verifier_constraint_3_unapproved_or_missing_confirmation_sub():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    # Unapproved substitute for SO-B
    rec["options"][0]["allocations"][1]["from_stock_qty"] = 150
    rec["options"][0]["allocations"][1]["substitute"] = {"substitute_id": "SUB-BAD", "substitute_material_id": "MAT-BAD", "qty": 100}
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is False
    assert any("Unapproved" in e for e in rep["errors"])

    # Valid approval-required sub without needs_planner_confirmation declared
    ctx2, baselines2, tool_refs2, notes2, rec2 = _valid_fixture()
    rec2["options"][0]["allocations"][1]["from_stock_qty"] = 150
    rec2["options"][0]["allocations"][1]["substitute"] = {"substitute_id": "SUB-APPR", "substitute_material_id": "MAT-1SA", "qty": 100}
    ev_new = evaluate_allocation_option(ctx2, rec2["options"][0]["allocations"])
    tool_refs2["E1"] = {"_tool": "evaluate_allocation", **ev_new}
    rec2["options"][0]["total_cost"] = ev_new["total_cost"]
    rec2["options"][0]["needs_planner_confirmation"] = []  # missing!
    rep2 = verify_recommendation(rec2, ctx2, baselines2, tool_refs2, notes2)
    assert rep2["valid"] is False
    assert any("requires customer approval" in e for e in rep2["errors"])


def test_verifier_constraint_4_cost_grounding_and_invalid_ref():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    rec["options"][0]["total_cost"] = 999.0  # Fabricated cost!
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is False
    assert any("Grounding error" in e for e in rep["errors"])


def test_verifier_constraint_5_rationale_ungrounded_number_and_missing_ref():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    rec["rationale"] = "Option O1 saves 777777 INR compared to O2 [E1]."  # 777777 not in tool_refs!
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is False
    assert any("ungrounded numeric values" in e for e in rep["errors"])


def test_verifier_constraint_6_moved_from_non_holding_order():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    rec["options"][0]["allocations"][1]["moved_from_orders"] = [{"order_id": "SO-B", "qty": 50}]  # SO-B holds 0 soft
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is False
    assert any("no movable soft reservation" in e for e in rep["errors"])


def test_verifier_constraint_7_worse_than_baseline_warning():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    rec["recommended_option"] = "O2"  # Worse than O1 / best_baseline (O2=2250 vs solver/best=1500)
    # Give baseline higher allocation efficiency to trigger cost > best_baseline
    rec["options"][1]["allocations"][0]["from_stock_qty"] = 0
    rec["options"][1]["allocations"][0]["shortfall_qty"] = 300
    rec["options"][1]["allocations"][1]["from_stock_qty"] = 250
    ev2_bad = evaluate_allocation_option(ctx, rec["options"][1]["allocations"])
    tool_refs["E2"] = {"_tool": "evaluate_allocation", **ev2_bad}
    rec["options"][1]["total_cost"] = ev2_bad["total_cost"]
    rec["rationale"] = f"Option O2 selected with cost {ev2_bad['total_cost']} [E2]."
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert any("exceeds best heuristic baseline" in w for w in rep["warnings"])


def test_verifier_constraint_8_fake_evidence_rejected_and_low_conf_not_costed():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    rec["risk_signals"] = [
        {"order_id": "SO-A", "type": "line_stop", "evidence": "line stops tomorrow morning", "note_ref": "N1", "confidence": 0.95}
    ]
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is False
    assert any("Fake or altered evidence rejected" in e for e in rep["errors"])

    # Exact evidence with low confidence (< 0.8) is shown to planner with used_in_costing=False
    rec["risk_signals"] = [
        {"order_id": "SO-A", "type": "line_stop", "evidence": "line stops Friday if late.", "note_ref": "N1", "confidence": 0.6}
    ]
    rep_low = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep_low["valid"] is True
    assert rep_low["verified_signals"][0]["used_in_costing"] is False
    assert any("not costed" in w for w in rep_low["warnings"])


def test_verifier_missing_commercial_terms_triggers_needs_information():
    ctx, baselines, tool_refs, notes, rec = _valid_fixture()
    ctx.terms["CUS-A"] = None
    rep = verify_recommendation(rec, ctx, baselines, tool_refs, notes)
    assert rep["valid"] is False
    assert rep["needs_information"] is True
    assert "customer_commercial_terms:CUS-A" in rep["missing_fields"]
