"""Hand-calculated pure unit tests for Phase 2-6 components."""

from __future__ import annotations

from datetime import date

from src.agents.rfq.candidates import compute_order_qty_with_moq_and_reject
from src.agents.rfq.lead_time_model import POObservation, estimate_supplier_material_lead_time
from src.agents.rfq.schemas import ShortfallInput, SupplierCandidate
from src.agents.rfq.verifier import verify_rfq_submission
from src.agents.transport.stats_model import ShipmentObs, estimate_transport_duration, normalize_city
from src.engine.calendar_utils import (
    add_working_days,
    confidence_from_sample_size,
    is_working_day,
    next_working_day,
    weighted_quantile,
    working_days_between,
)
from src.orchestrator.validator import validate_order_date_proposal


def test_working_day_arithmetic_mon_sat():
    # 2026-12-05 is Saturday, 2026-12-06 is Sunday, 2026-12-07 is Monday
    sat = date(2026, 12, 5)
    sun = date(2026, 12, 6)
    mon = date(2026, 12, 7)
    assert is_working_day(sat) is True
    assert is_working_day(sun) is False
    assert is_working_day(mon) is True

    assert next_working_day(sat) == sat
    assert next_working_day(sun) == mon
    assert add_working_days(sat, 1) == mon  # skips Sunday
    assert add_working_days(date(2026, 12, 1), 6) == date(2026, 12, 8)  # 6 working days over 1 Sunday
    assert working_days_between(date(2026, 12, 1), date(2026, 12, 8)) == 6


def test_moq_multiple_and_reject_rate_rounding():
    # short=100, reject=0.05 -> ceil(100/0.95)=106; moq=120, multiple=25 -> base 120 -> round up to 125
    adj, order_q, moq_app, excess = compute_order_qty_with_moq_and_reject(
        100.0, reject_rate=0.05, moq=120, order_multiple=25
    )
    assert adj == 106
    assert order_q == 125
    assert moq_app is True
    assert excess == 25.0


def test_shrinkage_percentiles_and_confidence_buckets():
    as_of = date(2026, 12, 1)
    assert confidence_from_sample_size(0) == "low"
    assert confidence_from_sample_size(4) == "low"
    assert confidence_from_sample_size(5) == "medium"
    assert confidence_from_sample_size(14) == "medium"
    assert confidence_from_sample_size(15) == "high"

    # Weighted quantile P50/P80 on [4, 6, 8, 10, 12]
    vals = [4.0, 6.0, 8.0, 10.0, 12.0]
    w = [1.0, 1.0, 1.0, 1.0, 1.0]
    assert weighted_quantile(vals, w, 0.80) == 10.0

    # Shrinkage when exact n=2 < min_samples=5 blends toward supplier_all / master
    obs = [
        POObservation("1", "P1", "P01", "SUP-1", "MAT-1", date(2026, 11, 1), None, date(2026, 11, 11), 10.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("2", "P2", "P01", "SUP-1", "MAT-1", date(2026, 11, 5), None, date(2026, 11, 15), 10.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("3", "P3", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 1), None, date(2026, 11, 6), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("4", "P4", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 2), None, date(2026, 11, 7), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("5", "P5", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 3), None, date(2026, 11, 8), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("6", "P6", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 4), None, date(2026, 11, 9), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("7", "P7", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 5), None, date(2026, 11, 10), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("8", "P8", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 6), None, date(2026, 11, 11), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("9", "P9", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 7), None, date(2026, 11, 12), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("10", "P10", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 8), None, date(2026, 11, 13), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("11", "P11", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 9), None, date(2026, 11, 14), 5.0, 0.0, 1.0, 1.0, 0.0),
        POObservation("12", "P12", "P01", "SUP-1", "MAT-OTHER", date(2026, 11, 10), None, date(2026, 11, 15), 5.0, 0.0, 1.0, 1.0, 0.0),
    ]
    st = estimate_supplier_material_lead_time(
        obs, [], plant_id="P01", supplier_id="SUP-1", material_id="MAT-1",
        master_avg_lead_time=7.0, as_of_date=as_of, min_samples=5,
    )
    assert st["confidence"] == "low"
    assert "shrinkage" in st["basis_level"]
    assert st["lead_p80"] == round(0.4 * 10.0 + 0.6 * 5.0, 2)


def test_transport_city_normalization_and_unknown_dest_fallback():
    assert normalize_city("Guindy Industrial Estate, Chennai, TN") == "chennai"
    assert normalize_city("Madurai, TN") == "madurai"
    obs = [
        ShipmentObs(f"S{i}", "P01", "chennai", "road", "CAR-001", date(2026, 11, 1), None, date(2026, 11, 3), 2.0, 1.0)
        for i in range(6)
    ]
    unk = estimate_transport_duration(obs, origin_plant="P01", dest_city="", mode="road", as_of_date=date(2026, 12, 1), destination_known=False)
    assert unk["confidence"] == "low"
    assert unk["basis_level"] == "plant_level_median_fallback"


def test_rfq_verifier_rules():
    sf = [ShortfallInput(material_id="MAT-1", short_qty=100, uom="PC", need_by_date="2026-12-10")]
    c1 = SupplierCandidate(
        supplier_id="SUP-1", supplier_name="S1", material_id="MAT-1", approved=True, risk_level="low",
        unit_price_inr=100.0, currency_code="INR", raw_unit_price=100.0, moq=50, order_multiple=10,
        reject_rate=0.0, adjusted_raw_qty=100, order_qty=100, moq_applied=False, excess_qty=0.0,
        est_freight_inr=100.0, est_duty_inr=0.0, est_landed_cost_inr=10100.0, procurement_cycle_days=2,
        lead_time_days_p50=5.0, lead_time_days_p80=6.0, expected_arrival_p50="2026-12-09",
        expected_arrival_p80="2026-12-10", confidence="high", basis={"n": 20, "level": "plant_supplier_material"},
        on_time_rate=0.95, fill_rate=0.99, meets_need_by=True, days_late_vs_need_by=0, baseline_score=0.95, baseline_rank=1,
    )
    c2 = c1.model_copy(update={"supplier_id": "SUP-2", "supplier_name": "S2", "baseline_rank": 2, "meets_need_by": False, "expected_arrival_p80": "2026-12-15", "days_late_vs_need_by": 5})

    ok = verify_rfq_submission(
        submission={"recommendations": [{"material_id": "MAT-1", "supplier_id": "SUP-1", "order_qty": 100}], "rationale": "Selected SUP-1 for 100 units arriving 2026-12-10."},
        shortfalls=sf, candidates_by_mat={"MAT-1": [c1, c2]}, excluded_by_mat={},
    )
    assert ok["valid"] is True

    # Fail: unapproved supplier
    bad_sup = verify_rfq_submission(
        submission={"recommendations": [{"material_id": "MAT-1", "supplier_id": "SUP-BAD", "order_qty": 100}]},
        shortfalls=sf, candidates_by_mat={"MAT-1": [c1, c2]}, excluded_by_mat={},
    )
    assert bad_sup["valid"] is False

    # Fail: deviate / choose late supplier without reason_code
    bad_rc = verify_rfq_submission(
        submission={"recommendations": [{"material_id": "MAT-1", "supplier_id": "SUP-2", "order_qty": 100}]},
        shortfalls=sf, candidates_by_mat={"MAT-1": [c1, c2]}, excluded_by_mat={},
    )
    assert bad_rc["valid"] is False

    # Fail: LLM tries to invent date
    bad_date = verify_rfq_submission(
        submission={"recommendations": [{"material_id": "MAT-1", "supplier_id": "SUP-1", "order_qty": 100, "expected_arrival_p80": "2026-12-05"}]},
        shortfalls=sf, candidates_by_mat={"MAT-1": [c1, c2]}, excluded_by_mat={},
    )
    assert bad_date["valid"] is False


def test_validator_each_of_six_rules_fails_independently():
    as_of = date(2026, 12, 1)
    base_lot = {
        "lot_id": "L1", "order_item_id": "I1", "product_id": "PRD-1", "qty": 10.0,
        "source": "S3_free_rm", "status": "allocated", "material_ready_date": "2026-12-01",
        "planning_material_ready_date": "2026-12-01",
        "planning_result": {
            "status": "achievable", "planned_start_date": "2026-12-01", "planned_finish_date": "2026-12-02",
            "schedule": [{"date": "2026-12-01", "work_center_id": "WC-001", "units": 10}],
        },
        "transport_plan": {
            "ready_to_ship_date": "2026-12-03", "dispatch_date": "2026-12-03",
            "delivery_date": "2026-12-05", "confidence": "high",
        },
    }
    base_kw = {
        "as_of_date": as_of,
        "items": [{"order_item_id": "I1", "ordered_qty": 10.0}],
        "lots_eval": [base_lot],
        "complete_delivery_date": "2026-12-05",
        "requested_date": "2026-12-08",
        "meets_request": True,
        "days_late": 0,
        "confidence": "high",
        "critical_stage": "transport",
    }
    assert validate_order_date_proposal(**base_kw)["valid"] is True

    # Rule 1 fail: qty sum mismatch
    r1 = validate_order_date_proposal(**{**base_kw, "items": [{"order_item_id": "I1", "ordered_qty": 12.0}]})
    assert r1["rule_results"]["rule_1_conservation_and_completeness"] == "FAIL"

    # Rule 2 fail: delivery before dispatch
    l_r2 = {**base_lot, "transport_plan": {**base_lot["transport_plan"], "dispatch_date": "2026-12-07", "delivery_date": "2026-12-05"}}
    r2 = validate_order_date_proposal(**{**base_kw, "lots_eval": [l_r2]})
    assert r2["rule_results"]["rule_2_chronology_and_horizon"] == "FAIL"

    # Rule 3 fail: ready_to_ship != finish + 1 working day
    l_r3 = {**base_lot, "transport_plan": {**base_lot["transport_plan"], "ready_to_ship_date": "2026-12-04"}}
    r3 = validate_order_date_proposal(**{**base_kw, "lots_eval": [l_r3]})
    assert r3["rule_results"]["rule_3_cross_stage_consistency"] == "FAIL"

    # Rule 4 fail: dispatch on Sunday (2026-12-06)
    l_r4 = {**base_lot, "planning_result": {**base_lot["planning_result"], "planned_finish_date": "2026-12-05"}, "transport_plan": {**base_lot["transport_plan"], "ready_to_ship_date": "2026-12-07", "dispatch_date": "2026-12-06", "delivery_date": "2026-12-08"}}
    r4 = validate_order_date_proposal(**{**base_kw, "lots_eval": [l_r4]})
    assert r4["rule_results"]["rule_4_working_days_mon_sat"] == "FAIL"

    # Rule 5 fail: S2 reallocation missing proposal_id / donor audit
    l_r5 = {**base_lot, "source": "S2_fg_reallocation", "proposal_id": None, "donor_orders": ["SO-D1"]}
    r5 = validate_order_date_proposal(**{**base_kw, "lots_eval": [l_r5], "donor_audit": []})
    assert r5["rule_results"]["rule_5_reallocation_and_donor_audit"] == "FAIL"

    # Rule 6 fail: claimed high confidence when transport was low
    l_r6 = {**base_lot, "transport_plan": {**base_lot["transport_plan"], "confidence": "low"}}
    r6 = validate_order_date_proposal(**{**base_kw, "lots_eval": [l_r6]})
    assert r6["rule_results"]["rule_6_confidence_provisional_request_fit"] == "FAIL"
