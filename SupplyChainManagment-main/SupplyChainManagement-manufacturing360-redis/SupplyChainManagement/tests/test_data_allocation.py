"""Allocation on the hybrid backend: the reallocation ladder, multi-order conflicts, the allocation agent (deterministic),
planner approval / rejection, expiry, supplier delays and stale proposals. Redis + manufacturing360 snapshot, no DB, no LLM."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from hybrid_world import build_world, item, save_order, tear_down_world

from src.data import allocation_hybrid as ah
from src.data import factory
from src.orchestrator import consumer
from src.orchestrator.date_proposal import get_latest_order_date_proposal
from src.platform import idempotency
from src.services.allocation_approval import (
    approve_proposal,
    expire_stale_proposals,
    get_proposal_detail,
    reject_proposal,
)


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield
    tear_down_world()


def _drain() -> list[dict]:
    return consumer.drain_once(no_llm=True)


def _held(order_id: str) -> float:
    return sum(r["quantity"] for r in factory.get_inventory_store().reservations_for_order(order_id))


def _ladder_case() -> tuple[str, str, str]:
    """A low-priority order holds 800 of the 901 finished units; an urgent, valuable order then needs 600."""
    a = save_order("<lad-a@x>", [item("SKU-001", 800, when="2027-03-30")], requested_date="2027-03-30", priority="low",
                   total_amount=1000)
    assert [o["status"] for o in _drain()] == ["done"]
    b = save_order("<lad-b@x>", [item("SKU-001", 600, when="2026-12-20")], requested_date="2026-12-20", priority="urgent",
                   total_amount=900000)
    out = _drain()
    assert out[0]["orchestration_state"] == "awaiting_planner_approval", out
    pid = factory.get_run_store().latest_for_order(b)["pending_proposal_ids"][0]
    return a, b, pid


def test_ladder_proposes_taking_soft_stock_from_a_lower_priority_order(world):
    a, b, pid = _ladder_case()
    assert _held(a) == 800 and _held(b) == 101  # B took the free units; the rest waits for a planner
    prop = get_proposal_detail(pid)
    assert prop["status"] == "pending_approval" and prop["mode"] == "ladder_deterministic"
    assert prop["order_ids"] == sorted([a, b]) and prop["material_ids"] == ["FG:PRD-A01"]
    o1 = next(o for o in prop["options"] if o["option_id"] == "O1")
    assert {x["order_id"]: x["from_stock_qty"] for x in o1["allocations"]} == {a: 301.0, b: 600.0}


def test_approving_moves_the_stock_reruns_the_donor_and_resumes_the_order(world):
    a, b, pid = _ladder_case()
    res = approve_proposal(pid, "O1", "planner.a")
    assert res["status"] == "approved" and res["donor_rerun_events"][0]["order_id"] == a
    assert _held(a) == 301 and _held(b) == 600
    assert approve_proposal(pid, "O1", "planner.a")["idempotent"] is True
    with pytest.raises(ValueError):
        approve_proposal(pid, "O0", "planner.a")
    types = {(e["order_id"], e["event_type"]) for e in ah.events().all()}
    assert {(a, "reallocated_out"), (b, "reallocated_in")} <= types
    out = _drain()  # the donor re-run and the allocation_approved resume
    assert sorted(o["event_type"] for o in out) == ["allocation_approved", "donor_reallocated"]
    assert all(o["status"] == "done" for o in out), out
    for oid in (a, b):
        assert factory.get_run_store().latest_for_order(oid)["state"] == "ready_for_review"
        assert get_latest_order_date_proposal(oid)["status"] == "ready_for_review"
    b_lots = {lot["source"]: lot for lot in get_latest_order_date_proposal(b)["lots"]}
    assert b_lots["S2_fg_reallocation"]["status"] == "allocated" and b_lots["S2_fg_reallocation"]["qty"] == 499
    assert ah.conflicts().get(prop_conflict(pid))["status"] == "closed"


def prop_conflict(pid: str) -> str:
    return str(ah.proposals().get(pid)["conflict_id"])


def test_rejecting_keeps_the_stock_and_rechecks_without_that_step(world):
    a, b, pid = _ladder_case()
    assert reject_proposal(pid, "planner.a", "keep A")["status"] == "rejected"
    with pytest.raises(ValueError):
        reject_proposal(pid, "planner.a", "again")
    out = _drain()
    assert [o["event_type"] for o in out] == ["allocation_rejected"] and out[0]["status"] == "done", out
    assert _held(a) == 800  # the donor kept its stock
    run = factory.get_run_store().latest_for_order(b)
    assert run["state"] in ("ready_for_review", "needs_planner_attention") and "L2" in (run.get("skipped_steps") or [])
    assert ah.conflicts().get(prop_conflict(pid))["status"] == "rejected"


def test_expired_proposal_reopens_the_conflict_and_a_replacement_is_made(world):
    a, b, pid = _ladder_case()
    ah.proposals().update(pid, expires_at=time.time() - 60)
    assert expire_stale_proposals(no_llm=True) == 1
    assert ah.proposals().get(pid)["status"] == "expired"
    out = _drain()  # the proposal_expired trigger event
    assert [o["event_type"] for o in out] == ["proposal_expired"] and out[0]["status"] == "done", out
    with pytest.raises(ValueError):
        approve_proposal(pid, "O1", "planner.a")


def test_a_changed_pool_makes_the_proposal_stale_and_it_is_regenerated(world):
    a, b, pid = _ladder_case()
    fg = next(r for r in factory.get_inventory_store().fg_rows("PLT-001") if r["product_id"] == "PRD-A01")
    factory.get_inventory_store().adjust("fg", fg["fg_stock_id"], on_hand=100)  # a production receipt since the proposal
    res = approve_proposal(pid, "O1", "planner.a")
    assert res["status"] == "stale" and ah.proposals().get(pid)["status"] == "stale"
    assert _held(a) == 800 and _held(b) == 101  # nothing moved


def test_a_commit_that_runs_short_is_rolled_back_completely(world):
    a, b, pid = _ladder_case()
    fg = next(r for r in factory.get_inventory_store().fg_rows("PLT-001") if r["product_id"] == "PRD-A01")
    before = dict(fg)
    # 50 units put on hold: the movable pool figure is unchanged (free stock is clamped at zero), so the proposal is
    # not stale, but the commit finds 50 units fewer than planned and must undo everything it did
    factory.get_inventory_store().adjust("fg", fg["fg_stock_id"], blocked=50)
    with pytest.raises(ValueError, match="Insufficient live FG stock"):
        approve_proposal(pid, "O1", "planner.a")
    assert _held(a) == 800 and _held(b) == 101
    after = next(r for r in factory.get_inventory_store().fg_rows("PLT-001") if r["fg_stock_id"] == fg["fg_stock_id"])
    assert after["reserved"] == before["reserved"]
    assert ah.proposals().get(pid)["status"] == "pending_approval" and not ah.events().all()


def _batch_case(terms: bool = True) -> tuple[str, str]:
    hdr = {"customer_id": "CUS-0001"} if terms else {}
    hdr2 = {"customer_id": "CUS-0002"} if terms else {}
    a = save_order("<bat-a@x>", [item("SKU-001", 3000, when="2027-01-20")], requested_date="2027-01-20",
                   total_amount=50000, **hdr)
    b = save_order("<bat-b@x>", [item("SKU-001", 3000, when="2027-01-25")], requested_date="2027-01-25",
                   total_amount=60000, **hdr2)
    out = _drain()  # both orders arrive together: one conflict for the shared stock
    assert {o["status"] for o in out} == {"done"} and len({o["conflicts_triggered"][0] for o in out}) == 1, out
    return a, b


def test_simultaneous_orders_become_one_conflict_with_an_agent_proposal(world):
    a, b = _batch_case()
    (conf,) = ah.conflicts().all()
    assert conf["trigger"] == "batch_order_created" and conf["order_ids"] == sorted([a, b])
    (prop,) = [p for p in ah.proposals().all() if p["conflict_id"] == conf["conflict_id"]]
    assert prop["status"] == "pending_approval" and prop["mode"] == "deterministic"
    assert prop["baselines"]["solver_optimum"]["allocations"]
    for oid in (a, b):
        assert factory.get_run_store().latest_for_order(oid)["state"] == "awaiting_planner_approval"
    res = approve_proposal(prop["proposal_id"], prop["recommended_option"], "planner.a")
    assert res["status"] == "approved"
    assert _drain()[0]["event_type"] == "allocation_approved"
    assert {factory.get_run_store().latest_for_order(o)["state"] for o in (a, b)} <= {
        "ready_for_review", "awaiting_planner_approval", "needs_planner_attention"}


def test_missing_commercial_terms_go_to_the_review_queue(world):
    _batch_case(terms=False)
    (prop,) = ah.proposals().all()
    assert prop["status"] == "needs_information"
    (rev,) = factory.get_doc_store("inventory_review_queue").all()
    assert rev["reason"] == "missing_commercial_or_master_data" and rev["missing_fields"]


def test_a_supplier_delay_supersedes_open_proposals_for_that_material(world):
    _batch_case()
    (prop,) = ah.proposals().all()
    factory.get_outbox().enqueue(event_type="supplier_delay", order_id=None, source="supplier", material_id="MAT-X-001",
                                 plant_id="PLT-001", dedupe_key="supplier_delay:test")
    out = _drain()
    assert out[0]["event_type"] == "supplier_delay" and out[0]["status"] == "done", out
    assert prop["proposal_id"] in out[0]["superseded_proposals"]
    assert ah.proposals().get(prop["proposal_id"])["status"] == "superseded"


def test_proposal_api_lists_details_and_approves(world, monkeypatch):
    idempotency.set_store(idempotency.InMemoryIdempotencyStore())
    monkeypatch.setenv("APPROVAL_LIMIT_PLANNER", "100000000")
    try:
        a, b, pid = _ladder_case()
        from src.api import app

        client = TestClient(app, raise_server_exceptions=True)
        rows = client.get("/api/v1/allocation-proposals").json()["data"]
        assert [r["proposal_id"] for r in rows] == [pid] and rows[0]["seconds_to_expiry"] > 0
        assert client.get(f"/api/v1/allocation-proposals/{pid}").json()["data"]["status"] == "pending_approval"
        assert client.get(f"/api/v1/allocation-proposals/{pid}/explanation").status_code == 200
        r = client.post(f"/api/v1/allocation-proposals/{pid}/approve", json={"option_id": "O1", "note": "ok"})
        assert r.status_code == 200, r.text
        assert _held(b) == 600
        inbox = client.get("/api/v1/approvals").json()["data"]
        assert not any(i["item_type"] == "allocation_proposal" for i in inbox)
    finally:
        idempotency.set_store(None)
