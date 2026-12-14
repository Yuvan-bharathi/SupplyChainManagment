"""Statistics jobs and the finite-capacity planner on the hybrid backend (Redis + manufacturing360 snapshot)."""

from __future__ import annotations

from datetime import date

import pytest
from hybrid_world import build_world, item, save_order, tear_down_world

from src.agents.rfq.lead_time_model import refresh_supplier_lead_time_stats
from src.agents.transport.stats_model import refresh_transport_stats
from src.data import factory, refstore, stats_hybrid
from src.orchestrator import consumer
from src.orchestrator.date_proposal import get_latest_order_date_proposal


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield monkeypatch
    tear_down_world()


def test_lead_time_stats_are_built_per_supplier_material_and_read_back(world):
    n = refresh_supplier_lead_time_stats(as_of_date=date(2026, 12, 10))
    approved = [r for r in refstore.all_rows("supplier_materials") if r.get("approved", True) is not False]
    assert n == len(approved) > 0
    rows = stats_hybrid.lead_time_stats(material_id="MAT-X-001")
    assert rows and all(r["lead_p80"] is not None and r["plant_id"] for r in rows)
    assert stats_hybrid.min_p80_for_material("MAT-X-001") == min(float(r["lead_p80"]) for r in rows)
    # re-running replaces the records instead of duplicating them
    assert refresh_supplier_lead_time_stats(as_of_date=date(2026, 12, 10)) == n
    assert factory.get_doc_store("supplier_lead_time_stats").count() == n


def test_transport_stats_cover_every_plant_and_mode_and_are_labelled_synthetic(world):
    n = refresh_transport_stats(as_of_date=date(2026, 12, 10))
    rows = factory.get_doc_store("transport_stats").all()
    assert n == len(rows) > 0 and all(r["is_synthetic"] for r in rows)
    modes = {str(c["mode"]).lower() for c in refstore.all_rows("carriers") if c.get("mode")}
    plants = {p["plant_id"] for p in refstore.all_rows("plants")}
    assert {(r["origin_plant"], r["mode"]) for r in rows if r["dest_city"] == "*"} == {(p, m) for p in plants for m in modes}


def test_finite_capacity_planner_schedules_on_redis_and_holds_capacity(world):
    world.setenv("PLANNING_PROVIDER", "finite_capacity")
    oid = save_order("<fc@x>", [item("SKU-001", 1000)])  # 99 units must be built from material
    assert [o["status"] for o in consumer.drain_once(no_llm=True)] == ["done"]
    built = next(lot for lot in get_latest_order_date_proposal(oid)["lots"] if lot["source"] == "S3_free_rm")
    pr = built["planning_result"]
    assert pr["provider"] == "finite_capacity_milp_v2" and pr["status"] == "achievable" and pr["planned_finish_date"]
    assert sum(s["units"] for s in pr["schedule"]) == pytest.approx(99)
    assert factory.get_planning_store().held_count_for_order(oid) > 0
    # a second order competes for the same lines: its holds are added, the first order's are kept
    oid2 = save_order("<fc2@x>", [item("SKU-001", 99)])
    consumer.drain_once(no_llm=True)
    assert factory.get_planning_store().held_count_for_order(oid) > 0
    assert get_latest_order_date_proposal(oid2)["status"] in ("ready_for_review", "provisional", "needs_planner_attention")
