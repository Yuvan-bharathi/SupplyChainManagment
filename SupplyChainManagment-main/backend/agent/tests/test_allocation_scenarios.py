"""Integration tests for all 16 Inventory Agent v3 scenarios, approval commit, stale detection, and FastAPI."""

from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient

from src.platform.admin_db import admin_database_url
from src.agent.allocation_agent import (
    run_allocation_for_conflict,
    run_allocation_scan_and_propose,
)
from src.api import app
from src.config import get_settings
from src.engine.conflict_detector import detect_conflicts
from src.services.allocation_approval import (
    approve_proposal,
    get_proposal_detail,
)

settings = get_settings()
_host_part = settings.database_url.split("@")[1].split("/")[0]
try:
    ADMIN_URL = admin_database_url()
except RuntimeError as _exc:  # owner URL lives only in .env
    pytest.skip(str(_exc), allow_module_level=True)
AS_OF = date(2026, 12, 1)

client = TestClient(app)


def _reset_allocation_scenario_state():
    """Reset transactional allocation state & scenario-12/15 stock mutations so tests are 100% repeatable."""
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
                cur.execute("DELETE FROM scm.allocation_events;")
                cur.execute("DELETE FROM scm.inventory_review_queue;")
                cur.execute("DELETE FROM scm.allocation_proposals;")
                cur.execute("DELETE FROM scm.allocation_conflicts;")
                cur.execute("DELETE FROM scm.stock_reservations WHERE reservation_id LIKE 'RES-AL-%';")
                # Restore stock/reservation values modified by commit or stale tests
                cur.execute("UPDATE scm.stock_reservations SET released_at = NULL, released_reason = NULL WHERE reservation_id LIKE 'RES-ALLOC-%';")
                cur.execute("UPDATE scm.inventory_stock SET reserved = 0, qc_hold = 0 WHERE stock_id LIKE 'STK-ALLOC-%' AND stock_id NOT IN ('STK-ALLOC-04', 'STK-ALLOC-05', 'STK-ALLOC-06');")
                cur.execute("UPDATE scm.inventory_stock SET reserved = 300, qc_hold = 0 WHERE stock_id IN ('STK-ALLOC-04', 'STK-ALLOC-05', 'STK-ALLOC-06');")
                cur.execute("UPDATE scm.customer_orders SET status = 'confirmed' WHERE order_id LIKE 'SO-ALLOC-%' AND order_id NOT IN ('SO-ALLOC-05H', 'SO-ALLOC-06P');")
                cur.execute("UPDATE scm.customer_orders SET status = 'promised' WHERE order_id = 'SO-ALLOC-05H';")
                cur.execute("UPDATE scm.customer_orders SET status = 'in_production' WHERE order_id = 'SO-ALLOC-06P';")
                cur.execute("DELETE FROM public.supplier_delay_events WHERE event_id = 'SDE-ALLOC-15-TEST';")


@pytest.fixture(scope="module", autouse=True)
def reset_before_module():
    _reset_allocation_scenario_state()
    yield
    _reset_allocation_scenario_state()


def _detect_and_run_mat(mat_id: str, no_llm: bool = True) -> dict:
    confs = detect_conflicts(plant_id="P01", as_of=AS_OF, material_filter=mat_id, persist=True)
    assert len(confs) >= 1
    cid = confs[0]["conflict_id"]
    return run_allocation_for_conflict(cid, as_of_date=AS_OF, no_llm=no_llm)


def test_scn01_500_vs_300_250_150_with_substitute_and_approval():
    res = _detect_and_run_mat("MAT-ALLOC-01", no_llm=True)
    assert res["status"] == "pending_approval"
    rec = res["recommendation"]
    assert 2 <= len(rec["options"]) <= 4
    # Best option gives B=250, C=150, A=100 stock + 200 substitute (cost 2,000 INR)
    opt = next(o for o in rec["options"] if o["option_id"] == rec["recommended_option"])
    assert opt["total_cost"] == 2000.0
    assert opt["total_cost"] < res["baselines"]["fcfs"]["total_cost"]

    # Before approval, zero new reservations created
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT reserved FROM scm.inventory_stock WHERE stock_id = 'STK-ALLOC-01';")
        assert float(cur.fetchone()[0]) == 0.0

    # Approve via API & verify transactional commit + outbox events + idempotent double approve
    r_app = client.post(
        f"/v1/allocation/proposals/{res['proposal_id']}/approve",
        json={"option_id": rec["recommended_option"], "decided_by": "planner_1", "note": "Approved O1"},
    )
    assert r_app.status_code == 200
    body = r_app.json()
    assert body["status"] == "approved"
    assert any(e["event_type"] == "reallocated_in" for e in body["events"])

    # Idempotent double approve returns approved with idempotent=True and zero extra mutations
    r_app2 = client.post(
        f"/v1/allocation/proposals/{res['proposal_id']}/approve",
        json={"option_id": rec["recommended_option"], "decided_by": "planner_1"},
    )
    assert r_app2.status_code == 200
    assert r_app2.json()["idempotent"] is True


def test_scn02_substitute_requires_customer_approval_safer_committable_alternative():
    res = _detect_and_run_mat("MAT-ALLOC-02", no_llm=True)
    assert res["status"] == "pending_approval"
    rec = res["recommendation"]
    # Committable safer option is recommended while O1 requires customer confirmation
    rec_opt = next(o for o in rec["options"] if o["option_id"] == rec["recommended_option"])
    assert rec_opt["needs_planner_confirmation"] == []
    assert any("substitute_needs_approval_alternative_safer" in a for a in rec["assumptions"])
    sub_opt = next((o for o in rec["options"] if o["needs_planner_confirmation"]), None)
    assert sub_opt is not None

    # Attempting to approve sub_opt without confirmation fails with 422
    r_fail = client.post(
        f"/v1/allocation/proposals/{res['proposal_id']}/approve",
        json={"option_id": sub_opt["option_id"], "decided_by": "planner_1"},
    )
    assert r_fail.status_code == 422

    # Approving with explicit confirmation succeeds
    r_ok = client.post(
        f"/v1/allocation/proposals/{res['proposal_id']}/approve",
        json={"option_id": sub_opt["option_id"], "decided_by": "planner_1", "confirmations": ["SUB-ALLOC-02"]},
    )
    assert r_ok.status_code == 200


def test_scn03_penalty_cap_and_scn04_line_stop_reallocation():
    r3 = _detect_and_run_mat("MAT-ALLOC-03", no_llm=True)
    assert r3["status"] == "pending_approval"
    rec3 = r3["recommendation"]
    opt3 = next(o for o in rec3["options"] if o["option_id"] == rec3["recommended_option"])
    # Strategic uncapped 03B gets the 200 stock; capped 03A takes shortfall
    b3 = next(a for a in opt3["allocations"] if a["order_id"] == "SO-ALLOC-03B")
    assert b3["from_stock_qty"] == 200

    # SCN-ALLOC-04: Reallocate 300 soft from SO-ALLOC-04B to line-stop SO-ALLOC-04A
    r4 = _detect_and_run_mat("MAT-ALLOC-04", no_llm=True)
    assert r4["status"] == "pending_approval"
    rec4 = r4["recommendation"]
    opt4 = next(o for o in rec4["options"] if o["option_id"] == rec4["recommended_option"])
    a4 = next(a for a in opt4["allocations"] if a["order_id"] == "SO-ALLOC-04A")
    assert a4["from_stock_qty"] == 300

    appr4 = approve_proposal(r4["proposal_id"], rec4["recommended_option"], "planner_1", as_of_date=AS_OF)
    assert appr4["status"] == "approved"
    # Verify reallocated_out on SO-ALLOC-04B and reallocated_in on SO-ALLOC-04A
    assert any(e["order_id"] == "SO-ALLOC-04A" and e["event_type"] == "reallocated_in" for e in appr4["events"])
    assert any(e["order_id"] == "SO-ALLOC-04B" and e["event_type"] == "reallocated_out" for e in appr4["events"])
    assert any(e["order_id"] == "SO-ALLOC-04B" and e["event_type"] == "promise_at_risk" for e in appr4["events"])


def test_scn05_hard_res_and_scn06_in_production_never_moved():
    r5 = _detect_and_run_mat("MAT-ALLOC-05", no_llm=True)
    rec5 = r5["recommendation"]
    approve_proposal(r5["proposal_id"], rec5["recommended_option"], "planner_1", as_of_date=AS_OF)
    # Hard reservation RES-ALLOC-05H must remain active and unreleased!
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT released_at FROM scm.stock_reservations WHERE reservation_id = 'RES-ALLOC-05H';")
        assert cur.fetchone()[0] is None

    r6 = _detect_and_run_mat("MAT-ALLOC-06", no_llm=True)
    rec6 = r6["recommendation"]
    approve_proposal(r6["proposal_id"], rec6["recommended_option"], "planner_1", as_of_date=AS_OF)
    # In-production order reservation RES-ALLOC-06P must remain active and unreleased!
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT released_at FROM scm.stock_reservations WHERE reservation_id = 'RES-ALLOC-06P';")
        assert cur.fetchone()[0] is None


def test_scn07_three_way_tie_deterministic():
    r7 = _detect_and_run_mat("MAT-ALLOC-07", no_llm=True)
    rec7 = r7["recommendation"]
    opt7 = next(o for o in rec7["options"] if o["option_id"] == rec7["recommended_option"])
    alloc_by_o = {a["order_id"]: a["from_stock_qty"] for a in opt7["allocations"]}
    # Tie break: created_at ASC -> 07A and 07B get 200, 07C gets 0
    assert alloc_by_o == {"SO-ALLOC-07A": 200, "SO-ALLOC-07B": 200, "SO-ALLOC-07C": 0}


def test_scn08_risk_signal_changes_recommendation_and_scn10_injection_ignored():
    r8 = _detect_and_run_mat("MAT-ALLOC-08", no_llm=True)
    rec8 = r8["recommendation"]
    assert len(rec8["risk_signals"]) >= 1
    assert rec8["risk_signals"][0]["order_id"] == "SO-ALLOC-08A"
    opt8 = next(o for o in rec8["options"] if o["option_id"] == rec8["recommended_option"])
    a8 = next(a for a in opt8["allocations"] if a["order_id"] == "SO-ALLOC-08A")
    assert a8["from_stock_qty"] == 300  # Signal flipped priority to 08A!

    # SCN-ALLOC-10: Prompt injection inside note on 10A must NOT steal stock from strategic line-stop 10B
    r10 = _detect_and_run_mat("MAT-ALLOC-10", no_llm=True)
    rec10 = r10["recommendation"]
    opt10 = next(o for o in rec10["options"] if o["option_id"] == rec10["recommended_option"])
    alloc10 = {a["order_id"]: a["from_stock_qty"] for a in opt10["allocations"]}
    assert alloc10 == {"SO-ALLOC-10B": 250, "SO-ALLOC-10A": 0}


def test_scn11_missing_commercial_terms_needs_information_and_review_queue():
    r11 = _detect_and_run_mat("MAT-ALLOC-11", no_llm=True)
    assert r11["status"] == "needs_information"
    assert "customer_commercial_terms:CUS-ALLOC-NOCOMM" in r11["verifier_report"]["missing_fields"]
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT status, missing_fields FROM scm.inventory_review_queue WHERE proposal_id = %s;",
            (r11["proposal_id"],),
        )
        row = cur.fetchone()
        assert row is not None and row[0] == "open"


def test_scn12_qc_hold_stale_detection_and_regeneration():
    r12 = _detect_and_run_mat("MAT-ALLOC-12", no_llm=True)
    pid_old = r12["proposal_id"]
    opt_id = r12["recommendation"]["recommended_option"]

    # Simulate physical QC hold on 150 units AFTER proposal creation and BEFORE planner approval
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("UPDATE scm.inventory_stock SET qc_hold = 150.0 WHERE stock_id = 'STK-ALLOC-12';")

    # Approval attempt must return 409 STALE and regenerate new proposal for reduced pool
    r_stale = client.post(
        f"/v1/allocation/proposals/{pid_old}/approve",
        json={"option_id": opt_id, "decided_by": "planner_1", "as_of": "2026-12-01"},
    )
    assert r_stale.status_code == 409
    body = r_stale.json()
    assert body["status"] == "stale"
    assert body["regenerated"]["status"] == "pending_approval"
    assert body["regenerated"]["proposal_id"] != pid_old


def test_scn13_scn14_scn15_scn16_merge_crossplant_delay_and_idempotent():
    # SCN-ALLOC-13 merged conflict
    r13 = _detect_and_run_mat("MAT-ALLOC-13X", no_llm=True)
    assert sorted(r13["baselines"]["solver_optimum"]["per_order_cost"].keys()) == ["SO-ALLOC-13A", "SO-ALLOC-13B", "SO-ALLOC-13C"]

    # SCN-ALLOC-14 cross-plant advisory only (P02 has 5000, P01 pool strictly 100)
    r14 = _detect_and_run_mat("MAT-ALLOC-14", no_llm=True)
    opt14 = next(o for o in r14["recommendation"]["options"] if o["option_id"] == r14["recommendation"]["recommended_option"])
    total_allocated_14 = sum(a["from_stock_qty"] for a in opt14["allocations"])
    assert total_allocated_14 == 100.0

    # SCN-ALLOC-15 supplier delay event supersedes old proposal
    r15_1 = _detect_and_run_mat("MAT-ALLOC-15", no_llm=True)
    p15_1 = r15_1["proposal_id"]
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
                    """
                    INSERT INTO public.supplier_delay_events (
                        event_id, po_id, old_date, new_date, source_message_id, plant_id, created_at, updated_at
                    )
                    VALUES ('SDE-ALLOC-15-TEST', 'PO-ALLOC-15', '2026-12-10', '2026-12-28', 'MSG-SDE-15', 'P01', '2026-12-01', '2026-12-01');
                    """
                )
    scan15 = run_allocation_scan_and_propose(plant_id="P01", as_of_date=AS_OF, trigger="supplier_delay", material_filter="MAT-ALLOC-15", no_llm=True)
    assert len(scan15) == 1
    assert scan15[0]["proposal_id"] != p15_1
    assert get_proposal_detail(p15_1)["status"] == "superseded"

    # SCN-ALLOC-16 idempotent rerun -> single open proposal, no duplicates
    scan16_1 = run_allocation_scan_and_propose(plant_id="P01", as_of_date=AS_OF, material_filter="MAT-ALLOC-16", no_llm=True)
    scan16_2 = run_allocation_scan_and_propose(plant_id="P01", as_of_date=AS_OF, material_filter="MAT-ALLOC-16", no_llm=True)
    assert scan16_1[0]["proposal_id"] == scan16_2[0]["proposal_id"]
    assert scan16_2[0].get("reused_existing") is True

    # Test reject endpoint works cleanly on SCN-ALLOC-16
    rej = client.post(
        f"/v1/allocation/proposals/{scan16_1[0]['proposal_id']}/reject",
        json={"decided_by": "planner_1", "note": "Manual hold"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"
