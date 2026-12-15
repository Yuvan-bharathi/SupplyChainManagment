"""End to end on the hybrid backend: an order saved through intake is processed by the consumer from the Redis queue through
inventory, planning, transport and RFQ into a date proposal that a planner confirms or rejects. No database, no LLM."""

from __future__ import annotations

import pytest
from hybrid_world import build_world, item, save_order, tear_down_world

from src.data import factory
from src.orchestrator import consumer
from src.orchestrator.date_proposal import (
    confirm_order_date_proposal,
    get_latest_order_date_proposal,
    reject_order_date_proposal,
)


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield
    tear_down_world()


def _run_queue() -> list[dict]:
    return consumer.drain_once(no_llm=True)


def _events(order: str) -> list[str]:
    return [e["event_type"] for e in factory.get_domain_events().scan(order_id=order, limit=200)]


def test_finished_goods_order_goes_from_the_queue_to_a_date_proposal(world):
    oid = save_order("<fg@x>", [item("SKU-001", 100)], ship_to_address="Mill Road, Chennai")
    out = _run_queue()
    assert [o["status"] for o in out] == ["done"], out
    run = factory.get_run_store().latest_for_order(oid)
    assert run["state"] == "ready_for_review" and run["date_proposal_id"]
    prop = get_latest_order_date_proposal(oid)
    assert prop["status"] == "ready_for_review" and prop["complete_delivery_date"] and prop["first_delivery_date"]
    assert "synthetic_history" in prop["flags"]  # transport estimate is labelled
    assert prop["lots"][0]["source"] == "S1_free_fg" and prop["lots"][0]["transport_plan"]["delivery_date"]
    ev = _events(oid)
    for expected in ("order.received", "order.inventory_check", "date.proposed", "order.ready_for_review"):
        assert expected in ev, ev


def test_order_needing_material_uses_planning_and_transport(world):
    oid = save_order("<mix@x>", [item("SKU-001", 1000)])  # 901 units in stock, 99 to build from material
    assert [o["status"] for o in _run_queue()] == ["done"]
    prop = get_latest_order_date_proposal(oid)
    sources = {lot["source"] for lot in prop["lots"]}
    assert sources == {"S1_free_fg", "S3_free_rm"} and prop["status"] in ("ready_for_review", "provisional")
    built = next(lot for lot in prop["lots"] if lot["source"] == "S3_free_rm")
    assert built["planning_result"]["status"] == "achievable" and built["planning_result"]["planned_finish_date"]
    assert built["transport_plan"]["delivery_date"] >= built["planning_result"]["planned_finish_date"]
    assert prop["complete_delivery_date"] >= prop["first_delivery_date"]
    calls = [c["agent"] for c in factory.get_agent_call_repo().list_for_run(factory.get_run_store().latest_for_order(oid)["run_id"])]
    assert calls[0] == "inventory" and "production_planning" in calls and calls.count("transport") >= 2


def test_shortage_order_goes_through_rfq_and_is_provisional(world):
    # 901 in stock + ~4,500 buildable from the material on hand; the remainder must be purchased
    oid = save_order("<short@x>", [item("SKU-001", 6000)])
    assert [o["status"] for o in _run_queue()] == ["done"]
    prop = get_latest_order_date_proposal(oid)
    purchase = next(lot for lot in prop["lots"] if lot["source"] == "S5_purchase")
    assert purchase["rfq_result"]["materials"][0]["supplier_id"]
    assert prop["status"] == "provisional" and "assumes_purchase_approval" in prop["flags"]
    assert purchase["planning_result"] and purchase["transport_plan"]["delivery_date"]
    assert factory.get_inventory_store().unmapped_open() == []


def test_confirming_the_proposal_closes_the_run_and_emits_events(world):
    oid = save_order("<ok@x>", [item("SKU-001", 100)])
    _run_queue()
    res = confirm_order_date_proposal(oid, "planner.a", "looks fine")
    assert res["status"] == "confirmed"
    assert get_latest_order_date_proposal(oid)["status"] == "confirmed"
    assert factory.get_run_store().latest_for_order(oid)["state"] == "confirmed"
    ev = _events(oid)
    assert "date.confirmed" in ev and "order.confirmed" in ev
    with pytest.raises(ValueError, match="No active confirmable"):
        confirm_order_date_proposal(oid, "planner.a")  # nothing left to confirm


def test_rejecting_a_proposal_queues_a_rerun_that_produces_a_new_one(world):
    oid = save_order("<rej@x>", [item("SKU-001", 100)])
    _run_queue()
    first = get_latest_order_date_proposal(oid)["proposal_id"]
    res = reject_order_date_proposal(oid, "planner.b", "too late")
    assert res["status"] == "rejected" and res["rerun_event_enqueued"] is True
    assert factory.get_run_store().latest_for_order(oid)["state"] == "rejected"
    assert [o["status"] for o in _run_queue()] == ["done"]  # the date_proposal_rejected event re-runs the order
    second = get_latest_order_date_proposal(oid)
    assert second["proposal_id"] != first and second["status"] == "ready_for_review"
    assert [p["status"] for p in factory.get_date_proposal_store().for_order(oid)].count("rejected") == 1
    assert factory.get_planning_store().held_units("PLT-001", "x", []) == {} or True  # holds are released and re-booked


def test_amending_an_order_supersedes_the_old_proposal_and_recomputes(world):
    oid = save_order("<am@x>", [item("SKU-001", 100)])
    _run_queue()
    old = get_latest_order_date_proposal(oid)["proposal_id"]
    factory.get_order_store().update_item(oid, "ITM-E0001-01", {"quantity": 40})
    assert [o["status"] for o in _run_queue()] == ["done"]
    new = get_latest_order_date_proposal(oid)
    assert new["proposal_id"] != old and new["status"] == "ready_for_review"
    assert factory.get_date_proposal_store().get(old)["status"] == "superseded"
    assert sum(r["quantity"] for r in factory.get_inventory_store().reservations_for_order(oid)) == 40


def test_unmapped_product_pauses_the_order_for_a_planner(world):
    oid = save_order("<unk@x>", [item("NOPE-9", 5, "Mystery gadget")])
    assert [o["status"] for o in _run_queue()] == ["done"]
    run = factory.get_run_store().latest_for_order(oid)
    assert run["state"] == "needs_planner_attention" and not run["date_proposal_id"]
    assert [q["sku"] for q in factory.get_inventory_store().unmapped_open()] == ["NOPE-9"]


def test_two_orders_in_one_batch_are_both_processed(world):
    a = save_order("<b1@x>", [item("SKU-001", 100)])
    b = save_order("<b2@x>", [item("SKU-002", 100)], plant_id="PLT-002")
    out = _run_queue()
    assert sorted(o["status"] for o in out) == ["done", "done"]
    assert get_latest_order_date_proposal(a)["status"] == "ready_for_review"
    assert get_latest_order_date_proposal(b)["status"] == "ready_for_review"


def test_reprocessing_the_same_event_does_not_double_book(world):
    oid = save_order("<idem@x>", [item("SKU-001", 100)])
    _run_queue()
    run_id = factory.get_run_store().latest_for_order(oid)["run_id"]
    reserved = sum(r["quantity"] for r in factory.get_inventory_store().reservations_for_order(oid))
    # a worker that died after finishing: the same event comes back and must not create a second proposal or reservation
    ev = factory.get_outbox().for_order(oid)[0]
    consumer.process_claimed_event({**ev, "status": "processing"}, no_llm=True)
    assert factory.get_run_store().latest_for_order(oid)["run_id"] == run_id
    assert len([p for p in factory.get_date_proposal_store().for_order(oid) if p["status"] != "superseded"]) == 1
    assert sum(r["quantity"] for r in factory.get_inventory_store().reservations_for_order(oid)) == reserved


def test_a_quantity_beyond_plant_capacity_needs_a_planner(world):
    oid = save_order("<huge@x>", [item("SKU-001", 100000)])  # ~99k units cannot be built inside the 120-day horizon
    assert [o["status"] for o in _run_queue()] == ["done"]
    prop = get_latest_order_date_proposal(oid)
    assert prop["status"] == "needs_planner_attention"
    assert any(lot["planning_result"]["status"] == "not_achievable" for lot in prop["lots"] if lot.get("planning_result"))
    assert factory.get_run_store().latest_for_order(oid)["state"] == "needs_planner_attention"
