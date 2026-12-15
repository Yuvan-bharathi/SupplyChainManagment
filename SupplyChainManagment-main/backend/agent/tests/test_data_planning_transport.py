"""Offline tests: planning and transport on Redis (manufacturing360 snapshot + synthetic shipment history)."""

from __future__ import annotations

import pytest
from hybrid_world import AS_OF, build_world, tear_down_world

from src.agents.planning.provider import DummyCapacityPlanningProvider, PlanningLotInput, PlanningRequest
from src.agents.transport.agent import TransportRequest, plan_transport
from src.data import factory, refstore


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield
    tear_down_world()


def _plan(req_id: str, lots: list[PlanningLotInput], plant: str = "PLT-001", order: str = "SO-1", **kw):
    return DummyCapacityPlanningProvider().plan(
        PlanningRequest(request_id=req_id, order_id=order, plant_id=plant, lots=lots, as_of="2026-12-14", **kw))


def _lot(lot_id="L1", qty=100.0, product="PRD-A01", ready="2026-12-14", target=None):
    return PlanningLotInput(lot_id=lot_id, product_id=product, qty=qty, material_ready_date=ready, target_finish_date=target)


# ------------------------------------------------------------------ planning
def test_small_lot_is_scheduled_on_the_first_working_day(world):
    res = _plan("rq1", [_lot(qty=100)])
    r = res.results[0]
    assert r.status == "achievable" and r.planned_start_date == "2026-12-14" == r.planned_finish_date  # a Monday
    assert r.schedule[0].units == 100 and r.schedule[0].work_center_id == "LN-001"


def test_large_lot_spreads_over_days_using_real_line_capacity(world):
    r = _plan("rq2", [_lot(qty=2000)]).results[0]  # 960 units per weekday on the line (120/h x 8h)
    assert [s.units for s in r.schedule] == [960.0, 960.0, 80.0]
    assert r.planned_start_date == "2026-12-14" and r.planned_finish_date == "2026-12-16"


def test_holds_from_one_order_reduce_capacity_for_the_next(world):
    _plan("a", [_lot(qty=960)], order="SO-A")  # fills Monday completely
    r = _plan("b", [_lot(lot_id="L2", qty=500)], order="SO-B").results[0]
    assert r.planned_start_date == "2026-12-15"  # Monday is already held by SO-A
    store = factory.get_planning_store()
    assert store.held_units("PLT-001", "x", [])[("LN-001", AS_OF.replace(day=14))] == 960.0


def test_same_request_id_returns_the_stored_plan_and_does_not_hold_twice(world):
    first = _plan("same", [_lot(qty=300)])
    again = _plan("same", [_lot(qty=300)])
    assert again.plan_id == first.plan_id
    assert sum(v for v in factory.get_planning_store().held_units("PLT-001", "x", []).values()) == 300.0


def test_replanning_an_order_releases_its_previous_hold(world):
    _plan("r1", [_lot(qty=900)], order="SO-R")
    _plan("r2", [_lot(qty=100)], order="SO-R")  # same order and lot, new request
    held = factory.get_planning_store().held_units("PLT-001", "other", [])
    assert sum(held.values()) == 100.0


def test_releasing_load_for_an_order(world):
    from src.agents.planning.provider import release_tentative_load_for_order

    _plan("rel", [_lot(qty=500)], order="SO-REL")
    assert release_tentative_load_for_order(None, "SO-REL") == 1
    assert factory.get_planning_store().held_units("PLT-001", "x", []) == {}


def test_unknown_plant_and_missing_bom_are_flagged_not_achievable(world):
    r = _plan("np", [_lot()], plant="PLT-NOPE").results[0]
    assert r.status == "not_achievable" and r.flags[0].code == "NO_CAPACITY_DATA"
    r2 = _plan("nb", [_lot(product="PRD-UNKNOWN")]).results[0]
    assert r2.status == "not_achievable" and r2.flags[0].code == "NO_BOM"


def test_a_target_before_the_earliest_finish_is_flagged(world):
    r = _plan("tgt", [_lot(qty=2000, target="2026-12-15")]).results[0]
    assert r.status == "not_achievable" and r.flags[0].code == "CAPACITY_INSUFFICIENT"


# ------------------------------------------------------------------ transport
def _transport(req_id="t1", origin="PLT-001", dest="Bangalore, KA", mode="plan", **kw):
    return plan_transport(TransportRequest(request_id=req_id, order_id="SO-1", lot_id="L1", origin=origin, destination=dest,
                                           ready_to_ship_date="2026-12-14", mode=mode, as_of="2026-12-10", **kw))


def test_transport_plan_is_built_from_seeded_history_and_labelled_synthetic(world):
    r = _transport()
    assert r.origin_plant == "PLT-001" and r.mode in ("road", "air", "rail") and r.delivery_date and r.dispatch_date
    assert r.transit_days_used >= 1 and r.transit_days_p80 >= r.transit_days_p50 > 0
    assert "synthetic_history" in r.flags and r.basis["synthetic_history"] is True
    assert any("SYNTHETIC HISTORY" in a for a in r.assumptions)
    assert r.basis["n"] > 0 and r.basis["level"] != "default_fallback"  # real (seeded) samples, not the hard-coded default


def test_estimate_mode_has_no_dates_and_repeat_calls_are_idempotent(world):
    est = _transport("e1", mode="estimate")
    assert est.request_mode == "estimate" and est.delivery_date is None and est.dispatch_date is None
    assert _transport("e1", mode="estimate").transport_plan_id == est.transport_plan_id


def test_destination_comes_from_the_order_when_not_given(world):
    from hybrid_world import item, save_order

    oid = save_order("<t@x>", [item("SKU-001", 5)], ship_to_address="Mill Road, Chennai")
    r = plan_transport(TransportRequest(request_id="t-ord", order_id=oid, lot_id="L1", origin="PLT-001",
                                        ready_to_ship_date="2026-12-14", mode="plan", as_of="2026-12-10"))
    assert r.destination == "Mill Road, Chennai"


def test_a_destination_without_history_lowers_confidence(world):
    r = _transport("unk", dest="Atlantis")
    assert r.confidence == "low" and "destination_unknown" in r.flags


def test_a_known_synthetic_lane_has_a_usable_sample(world):
    lanes = {(s["origin_plant"], s["dest_city"]) for s in refstore.all_rows("shipments")}
    origin, city = sorted(lanes)[0]
    r = _transport("lane", origin=origin, dest=city)
    assert r.origin_plant == origin and r.basis["n"] >= 1 and "destination_unknown" not in r.flags


def test_stored_plans_are_kept_per_order(world):
    _transport("p1")
    assert [p["request_id"] for p in factory.get_transport_store().for_order("SO-1")] == ["p1"]
