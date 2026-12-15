"""Risk monitor, what-if simulator, copilot and intake actions on the hybrid backend. No database, no LLM."""

from __future__ import annotations

from datetime import date

import pytest
from hybrid_world import build_world, item, save_order, tear_down_world

from src.agents.copilot.agent import ask, rate
from src.agents.risk.monitor import daily_briefing, run_risk_scan
from src.agents.simulation.simulator import run_simulation
from src.data import factory, risk_hybrid
from src.orchestrator import consumer
from src.orchestrator.date_proposal import confirm_order_date_proposal, get_latest_order_date_proposal
from src.platform.errors import AppError
from src.services import intake_actions


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield
    tear_down_world()


def _drain() -> list[str]:
    return [o["status"] for o in consumer.drain_once(no_llm=True)]


# ------------------------------------------------------------------------------------------------ risk
def test_risk_scan_opens_dedupes_acts_and_auto_resolves(world):
    # processed one after the other (arriving together they would be one allocation conflict, see test_data_allocation)
    ok = save_order("<risk-ok@x>", [item("SKU-001", 100)])
    assert _drain() == ["done"]
    short = save_order("<risk-short@x>", [item("SKU-001", 6000)])
    assert _drain() == ["done"]
    confirm_order_date_proposal(ok, "planner")
    far = date(2030, 1, 1)  # the confirmed promise is long past and nothing was delivered

    first = run_risk_scan(today=far)
    alerts = risk_hybrid.list_alerts(status="active", severity=None, alert_type=None, order_id=None, plant_id=None)
    types = {a["alert_type"] for a in alerts}
    assert {"promise_breach", "material_shortage"} <= types, alerts
    assert first["opened"] == len(alerts) and first["auto_resolved"] == 0
    breach = next(a for a in alerts if a["alert_type"] == "promise_breach")
    assert breach["order_id"] == ok and breach["severity"] == "critical"
    assert any(d.get("order_id") == ok and d.get("kind") == "delay_alert"
               for d in factory.get_doc_store("communication_drafts").all())

    again = run_risk_scan(today=far)
    assert again["opened"] == 0 and again["refreshed"] == len(alerts)

    risk_hybrid.act_on_alert(breach["alert_id"], "acknowledge", "looking", "planner")
    with pytest.raises(AppError):
        risk_hybrid.act_on_alert(breach["alert_id"], "acknowledge", None, "planner")

    # the shortage order is cancelled upstream: its shortage alerts close, so the next scan resolves the risk
    for a in factory.get_inventory_store().alerts_for_order(short):
        assert a["status"] == "open"
    factory.get_inventory_store().supersede_open_alerts(short)
    third = run_risk_scan(today=far)
    assert third["auto_resolved"] >= 1
    still = {a["alert_type"] for a in risk_hybrid.list_alerts(status="active", severity=None, alert_type=None,
                                                              order_id=None, plant_id=None)}
    assert "material_shortage" not in still and "promise_breach" in still  # acknowledged alerts are not auto-resolved

    brief = daily_briefing()
    assert brief["top_alerts"] and brief["open_alert_counts"]


def test_supplier_performance_needs_five_receipts(world):
    assert risk_hybrid.supplier_rows() == []  # the fixture has one receipt per supplier


# ------------------------------------------------------------------------------------------------ simulation
def test_simulations_are_read_only_and_stored(world):
    oid = save_order("<sim@x>", [item("SKU-001", 6000)])
    assert _drain() == ["done"]
    before = factory.get_inventory_store().reservations_for_order(oid)
    prop = get_latest_order_date_proposal(oid)
    purchase = next(lot for lot in prop["lots"] if lot["source"] == "S5_purchase")
    material = purchase["rfq_result"]["materials"][0]["material_id"]

    delay = run_simulation({"type": "supplier_delay", "material_id": material, "delay_working_days": 10}, "planner")
    assert delay["summary"]["orders_impacted"] == 1 and delay["impacted_orders"][0]["order_id"] == oid

    rush = run_simulation({"type": "rush_order", "product_id": "PRD-A01", "quantity": 2000, "need_by": "2027-01-15"},
                          "planner")
    realloc = next(o for o in rush["options"] if o["option"] == "reallocate_soft_reservations")
    assert [d["order_id"] for d in realloc["donor_orders"]] == [oid]

    item_id = factory.get_order_store().items(oid)[0]["item_id"]
    change = run_simulation({"type": "demand_change", "order_id": oid, "item_id": item_id, "new_quantity": 10}, "planner")
    assert change["product_id"] == "PRD-A01" and change["proposed"]["quantity"] == 10
    assert change["current"]["availability"] == "needs_purchase"  # its own reservations are not netted back (documented)

    assert factory.get_doc_store("simulation_runs").get(change["simulation_id"])["requested_by"] == "planner"
    assert factory.get_inventory_store().reservations_for_order(oid) == before  # nothing reserved or released


# ------------------------------------------------------------------------------------------------ copilot
def test_copilot_fallback_answers_from_redis_and_is_logged(world):
    oid = save_order("<cp@x>", [item("SKU-001", 100)])
    _drain()
    pending = ask("what is pending approval?", asked_by="u1")
    assert pending["mode"] == "deterministic" and "1 date proposal(s)" in pending["answer"]
    status = ask(f"status of {oid}", asked_by="u1")
    assert oid in status["answer"]
    mat = ask("which orders use material MAT-X-001", asked_by="u1")
    assert oid in mat["answer"]
    assert rate(pending["query_id"], True, "u1")["rating"] == 1
    with pytest.raises(AppError):
        rate(pending["query_id"], True, "someone-else")


# ------------------------------------------------------------------------------------------------ intake actions
def test_intake_approve_correct_reclassify_and_reprocess(world):
    oid = save_order("<rv@x>", [item("SKU-001", 100)], status="needs_review")
    assert _drain() == []  # needs_review is not processed
    assert intake_actions.approve_intake_order(order_id=oid, actor="planner")["status"] == "approved"
    assert _drain() == ["done"]
    with pytest.raises(AppError):
        intake_actions.approve_intake_order(order_id=oid, actor="planner")

    out = intake_actions.correct_order_fields(order_id=oid, header={"ship_to_address": "Dock 4, Hosur"},
                                              items=[{"item_id": "ITM-E0001-01", "quantity": 50}], actor="planner")
    assert [c["field"] for c in out["applied_changes"]] == ["ship_to_address", "quantity"]
    order = factory.get_order_store().get(oid)
    assert order["ship_to_address"] == "Dock 4, Hosur" and order["items"][0]["quantity"] == 50
    assert set(_drain()) == {"done"}
    assert sum(r["quantity"] for r in factory.get_inventory_store().reservations_for_order(oid)) == 50
    with pytest.raises(AppError):
        intake_actions.correct_order_fields(order_id=oid, header={"nope": 1}, items=[], actor="planner")

    rc = intake_actions.reclassify_email(message_id="<rv@x>", classification="enquiry", actor="planner", reason="was a question")
    assert rc["changed"] and rc["previous"] == "order"
    assert factory.get_order_store().get_email("<rv@x>")["classification"] == "enquiry"

    rp = intake_actions.reprocess_order(order_id=oid, actor="planner", reason="master data fixed")
    assert rp["status"] == "queued" and _drain() == ["done"]
    assert "order.reprocess_requested" in [e["event_type"] for e in factory.get_domain_events().scan(order_id=oid, limit=500)]
    fb = factory.get_doc_store("agent_feedback").all()
    assert {f.get("field_name") for f in fb} >= {"status", "ship_to_address", "item.quantity", "classification"}


# ------------------------------------------------------------------------------------------------ reservation cleaner
def test_expired_reservations_are_released_once_and_stock_returned(world):
    import time

    from src.services.reservation_cleaner import release_expired_reservations

    oid = save_order("<ttl@x>", [item("SKU-001", 100)])
    assert _drain() == ["done"]
    inv = factory.get_inventory_store()
    held = inv.reservations_for_order(oid)
    fg_id = held[0]["fg_stock_id"]
    reserved_before = next(r for r in inv.fg_rows() if r["fg_stock_id"] == fg_id)["reserved"]
    assert release_expired_reservations() == {"fg_released": 0, "raw_released": 0}  # nothing expired yet
    assert inv.release_expired(now=time.time() + 30 * 86400)["fg_released"] == len(held)
    assert inv.reservations_for_order(oid) == []
    after = next(r for r in inv.fg_rows() if r["fg_stock_id"] == fg_id)["reserved"]
    assert after == reserved_before - sum(r["quantity"] for r in held)
    assert inv.release_expired(now=time.time() + 30 * 86400) == {"fg_released": 0, "rm_released": 0}
