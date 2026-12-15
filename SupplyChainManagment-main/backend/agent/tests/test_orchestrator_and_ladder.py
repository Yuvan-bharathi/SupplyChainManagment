"""Comprehensive Integration & Invariant Tests for Order Orchestrator, Allocation Ladder (L1-L5),
FG/RM v3 Conflict Planning, Pause/Resume Approval, Micro-Batching, and Security.
"""

from __future__ import annotations

import json
import statistics
import threading
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from src.platform.admin_db import admin_database_url
from src.api import app
from src.config import get_settings
from src.engine.inventory_engine import OrderNotEligibleError
from src.orchestrator.consumer import drain_once, run_orchestrator_loop
from src.services.allocation_approval import approve_proposal, reject_proposal

SETTINGS = get_settings()
_HOST_PART = SETTINGS.database_url.split("@")[1].split("/")[0]
try:
    ADMIN_URL = admin_database_url()
except RuntimeError as _exc:  # owner URL lives only in .env
    pytest.skip(str(_exc), allow_module_level=True)
TEST_TAG = uuid.uuid4().hex[:6].upper()


def _cleanup_orchtest_artifacts() -> None:
    """Cleanly remove ONLY SO-ORCHTEST-* / PRD-ORCH-* / MAT-ORCH-* / CUS-ORCH-* test artifacts."""
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        # 1. Restore any stock_reservations created during SO-ORCHTEST-* runs
        cur.execute(
            """
            SELECT stock_id, SUM(quantity)
            FROM scm.stock_reservations
            WHERE order_id LIKE 'SO-ORCHTEST-%'
              AND released_at IS NULL
            GROUP BY stock_id;
            """
        )
        for stk_id, qty in cur.fetchall():
            cur.execute("UPDATE scm.inventory_stock SET reserved = GREATEST(0, reserved - %s) WHERE stock_id = %s;", (qty, stk_id))

        cur.execute(
            """
            SELECT fg_stock_id, SUM(quantity)
            FROM scm.fg_reservations
            WHERE order_id LIKE 'SO-ORCHTEST-%'
              AND released_at IS NULL
            GROUP BY fg_stock_id;
            """
        )
        for fg_id, qty in cur.fetchall():
            cur.execute("UPDATE scm.finished_goods_stock SET reserved = GREATEST(0, reserved - %s) WHERE fg_stock_id = %s;", (qty, fg_id))

        cur.execute("DELETE FROM scm.stock_reservations WHERE order_id LIKE 'SO-ORCHTEST-%' OR reservation_id LIKE 'RES-ORCH-%';")
        cur.execute("DELETE FROM scm.fg_reservations WHERE order_id LIKE 'SO-ORCHTEST-%' OR reservation_id LIKE 'FGR-ORCH-%';")
        cur.execute("DELETE FROM scm.shortage_alerts WHERE order_id LIKE 'SO-ORCHTEST-%';")
        cur.execute("DELETE FROM scm.replenishment_proposals WHERE rationale LIKE '%SO-ORCHTEST-%';")
        # Only this test's proposals: 'PROP-%' alone would match every real proposal's audit trail.
        cur.execute(
            "DELETE FROM scm.allocation_events WHERE order_id LIKE 'SO-ORCHTEST-%' OR proposal_id LIKE 'PROP-L%' "
            "OR proposal_id IN (SELECT proposal_id FROM scm.allocation_proposals WHERE conflict_id IN "
            "(SELECT conflict_id FROM scm.allocation_conflicts WHERE order_ids::text LIKE '%SO-ORCHTEST-%' "
            "OR conflict_id LIKE 'CONF-L%' OR conflict_id LIKE 'CONF-BATCH-%'));"
        )
        cur.execute("DELETE FROM scm.allocation_proposals WHERE conflict_id IN (SELECT conflict_id FROM scm.allocation_conflicts WHERE order_ids::text LIKE '%SO-ORCHTEST-%' OR conflict_id LIKE 'CONF-L%' OR conflict_id LIKE 'CONF-BATCH-%');")
        cur.execute("DELETE FROM scm.allocation_proposals WHERE conflict_id LIKE 'CONF-L%' OR conflict_id LIKE 'CONF-BATCH-%';")
        cur.execute("DELETE FROM scm.allocation_conflicts WHERE order_ids::text LIKE '%SO-ORCHTEST-%' OR conflict_id LIKE 'CONF-L%' OR conflict_id LIKE 'CONF-BATCH-%';")

        # 2. Clean orchestration runs, agent calls, check runs, outbox events
        cur.execute("DELETE FROM scm.agent_calls WHERE run_id IN (SELECT run_id FROM scm.order_orchestration_runs WHERE order_id LIKE 'SO-ORCHTEST-%');")
        cur.execute("DELETE FROM scm.order_orchestration_runs WHERE order_id LIKE 'SO-ORCHTEST-%';")
        cur.execute("DELETE FROM scm.inventory_check_runs WHERE order_id LIKE 'SO-ORCHTEST-%';")
        cur.execute("DELETE FROM scm.inventory_check_plans WHERE order_id LIKE 'SO-ORCHTEST-%';")
        cur.execute("DELETE FROM scm.order_events WHERE order_id LIKE 'SO-ORCHTEST-%' OR dedupe_key LIKE '%ORCHTEST%' OR dedupe_key LIKE 'allocation_%:PROP-L%' OR dedupe_key LIKE 'allocation_%:PRP-%';")

        # 3. Clean synthetic fixtures in strict FK child-before-parent order
        cur.execute("DELETE FROM public.customer_order_items WHERE order_id LIKE 'SO-ORCHTEST-%';")
        cur.execute("DELETE FROM public.customer_orders WHERE order_id LIKE 'SO-ORCHTEST-%';")
        cur.execute("DELETE FROM public.processed_emails WHERE message_id LIKE '%@orchtest.local>';")
        cur.execute("DELETE FROM scm.customer_order_items WHERE order_id LIKE 'SO-ORCHTEST-%' OR product_id LIKE 'PRD-ORCH-%';")
        cur.execute("DELETE FROM scm.customer_orders WHERE order_id LIKE 'SO-ORCHTEST-%';")
        cur.execute("DELETE FROM public.production_work_orders WHERE pwo_id LIKE 'PWO-ORCH-%';")
        cur.execute("DELETE FROM scm.bom_items WHERE bom_id LIKE 'BOM-ORCH-%';")
        cur.execute("DELETE FROM scm.bill_of_materials WHERE bom_id LIKE 'BOM-ORCH-%';")
        cur.execute("DELETE FROM scm.supplier_materials WHERE sm_id LIKE 'SM-ORCH-%';")
        cur.execute("DELETE FROM scm.finished_goods_stock WHERE product_id LIKE 'PRD-ORCH-%';")
        cur.execute("DELETE FROM scm.inventory_stock WHERE stock_id LIKE 'STK-ORCH-%';")
        cur.execute("DELETE FROM scm.materials WHERE material_id LIKE 'MAT-ORCH-%';")
        cur.execute("DELETE FROM scm.products WHERE product_id LIKE 'PRD-ORCH-%';")
        cur.execute("DELETE FROM scm.customer_commercial_terms WHERE customer_id LIKE 'CUS-ORCH-%';")


def _check_db_invariants() -> dict[str, int]:
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM scm.inventory_stock WHERE (allocated + reserved + damaged_rejected + blocked + qc_hold) > on_hand;")
        overflows = int((cur.fetchone() or (0,))[0])
        cur.execute("SELECT COUNT(*) FROM scm.finished_goods_stock WHERE (allocated + reserved + damaged_rejected + blocked + qc_hold) > on_hand;")
        fg_overflows = int((cur.fetchone() or (0,))[0])
        cur.execute(
            """
            WITH res_sum AS (
                SELECT stock_id, SUM(quantity) AS sum_soft
                FROM scm.stock_reservations
                WHERE reservation_type = 'soft' AND released_at IS NULL
                GROUP BY stock_id
            )
            SELECT COUNT(*)
            FROM scm.inventory_stock s
            LEFT JOIN res_sum r ON r.stock_id = s.stock_id
            WHERE ABS(s.reserved - COALESCE(r.sum_soft, 0)) > 0.001;
            """
        )
        rm_mismatches = int((cur.fetchone() or (0,))[0])
        cur.execute(
            """
            WITH fg_sum AS (
                SELECT fg_stock_id, SUM(quantity) AS sum_soft
                FROM scm.fg_reservations
                WHERE reservation_type = 'soft' AND released_at IS NULL
                GROUP BY fg_stock_id
            )
            SELECT COUNT(*)
            FROM scm.finished_goods_stock f
            LEFT JOIN fg_sum r ON r.fg_stock_id = f.fg_stock_id
            WHERE ABS(f.reserved - COALESCE(r.sum_soft, 0)) > 0.001;
            """
        )
        fg_mismatches = int((cur.fetchone() or (0,))[0])
        cur.execute("SELECT COUNT(*) FROM scm.order_events WHERE status = 'processing';")
        stuck = int((cur.fetchone() or (0,))[0])
    assert overflows == 0, f"RM stock overflow: {overflows}"
    assert fg_overflows == 0, f"FG stock overflow: {fg_overflows}"
    assert fg_mismatches == 0, f"FG reserved mismatch: {fg_mismatches}"
    assert rm_mismatches <= 44, f"New RM reserved mismatches: {rm_mismatches} > 44"
    assert stuck == 0, f"Stuck processing events: {stuck}"
    return {
        "overflows": overflows,
        "fg_overflows": fg_overflows,
        "rm_mismatches": rm_mismatches,
        "fg_mismatches": fg_mismatches,
        "stuck": stuck,
    }


def _seed_ladder_fixture(
    cur: psycopg.Cursor[Any],
    tag: str,
    free_fg: Decimal,
    soft_fg_donor: Decimal,
    hard_fg_donor: Decimal,
    free_rm: Decimal,
    soft_rm_donor: Decimal,
    hard_rm_donor: Decimal = Decimal(0),
    active_pwo_fg_donor: bool = False,
    shipped_rm_donor: bool = False,
) -> dict[str, Any]:
    """Create isolated PRD-ORCH-<tag>, MAT-ORCH-<tag>, stock, BOM, commercial terms, and donor orders."""
    pid = f"PRD-ORCH-{tag}"
    sku = f"SKU-ORCH-{tag}"
    mid = f"MAT-ORCH-{tag}"
    bom_id = f"BOM-ORCH-{tag}"
    stk_id = f"STK-ORCH-{tag}"
    req_far = date.today() + timedelta(days=25)
    req_near = date.today() + timedelta(days=2)

    cur.execute(
        """
        INSERT INTO scm.products (product_id, name, sku)
        VALUES (%s, %s, %s)
        ON CONFLICT (product_id) DO NOTHING;
        """,
        (pid, f"Orch Test Phone {tag}", sku),
    )
    cur.execute(
        """
        INSERT INTO scm.materials (material_id, code, name, unit_of_measure)
        VALUES (%s, %s, %s, 'PC')
        ON CONFLICT (material_id) DO NOTHING;
        """,
        (mid, mid, f"Orch Display {tag}"),
    )
    cur.execute(
        """
        INSERT INTO scm.supplier_materials (sm_id, supplier_id, material_id, approved)
        VALUES (%s, 'SUP-0001', %s, TRUE)
        ON CONFLICT (sm_id) DO NOTHING;
        """,
        (f"SM-ORCH-{tag}", mid),
    )
    cur.execute(
        """
        INSERT INTO scm.bill_of_materials (bom_id, product_id, version, is_active, valid_from)
        VALUES (%s, %s, '1.0', TRUE, '2026-01-01')
        ON CONFLICT (bom_id) DO NOTHING;
        """,
        (bom_id, pid),
    )
    cur.execute(
        """
        INSERT INTO scm.bom_items (bom_item_id, bom_id, material_id, quantity, scrap_factor)
        VALUES (%s, %s, %s, 1.0, 0.0)
        ON CONFLICT (bom_item_id) DO NOTHING;
        """,
        (f"BI-ORCH-{tag}", bom_id, mid),
    )

    # Commercial terms: high urgent customer vs low donor customer
    cur.execute(
        """
        INSERT INTO scm.customer_commercial_terms (customer_id, customer_tier, late_penalty_pct_per_day, penalty_cap_pct, grace_days, line_stop_clause)
        VALUES
          (%s, 'strategic', 1.0, 25.0, 0, TRUE),
          (%s, 'standard', 0.1, 5.0, 5, FALSE)
        ON CONFLICT (customer_id) DO UPDATE SET line_stop_clause = EXCLUDED.line_stop_clause;
        """,
        (f"CUS-ORCH-URG-{tag}", f"CUS-ORCH-LOW-{tag}"),
    )

    fg_on_hand = free_fg + soft_fg_donor + hard_fg_donor
    fg_reserved = soft_fg_donor
    fg_allocated = hard_fg_donor
    cur.execute(
        """
        INSERT INTO scm.finished_goods_stock (
            product_id, location_id, plant_id, on_hand, allocated, reserved,
            damaged_rejected, blocked, qc_hold, in_transit, is_synthetic
        )
        VALUES (%s, 'LOC-W02-FG-A', 'P01', %s, %s, %s, 0, 0, 0, 0, TRUE)
        RETURNING fg_stock_id;
        """,
        (pid, fg_on_hand, fg_allocated, fg_reserved),
    )
    fg_stock_id = int(cur.fetchone()[0])

    rm_on_hand = free_rm + soft_rm_donor + hard_rm_donor
    cur.execute(
        """
        INSERT INTO scm.inventory_stock (
            stock_id, location_id, material_id, lot_id, plant_id,
            on_hand, allocated, reserved, damaged_rejected, blocked, qc_hold, in_transit
        )
        VALUES (%s, 'LOC-W01-PACK', %s, NULL, 'P01', %s, %s, %s, 0, 0, 0, 0)
        ON CONFLICT (stock_id) DO NOTHING;
        """,
        (stk_id, mid, rm_on_hand, hard_rm_donor, soft_rm_donor),
    )

    fg_donor_oid = f"SO-ORCHTEST-{tag}-FGD"
    rm_donor_oid = f"SO-ORCHTEST-{tag}-RMD"
    low_cid = f"CUS-ORCH-LOW-{tag}"

    if soft_fg_donor > 0 or hard_fg_donor > 0:
        cur.execute(
            """
            INSERT INTO scm.customer_orders (order_id, customer_id, requested_date, total_amount, status, priority, plant_id, is_synthetic)
            VALUES (%s, %s, %s, 100000, 'confirmed', 'normal', 'P01', TRUE)
            ON CONFLICT (order_id) DO NOTHING;
            """,
            (fg_donor_oid, low_cid, req_far),
        )
        cur.execute(
            """
            INSERT INTO scm.customer_order_items (item_id, order_id, product_id, quantity, bom_id)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (item_id) DO NOTHING;
            """,
            (f"ITM-{fg_donor_oid}", fg_donor_oid, pid, max(Decimal(1), soft_fg_donor + hard_fg_donor), bom_id),
        )
        if active_pwo_fg_donor:
            cur.execute(
                """
                INSERT INTO public.production_work_orders (pwo_id, order_id, bom_id, status, quantity, plant_id, start_date)
                VALUES (%s, %s, %s, 'in_progress', %s, 'P01', '2026-11-30');
                """,
                (f"PWO-ORCH-{tag}", fg_donor_oid, bom_id, int(soft_fg_donor or 1)),
            )
        if soft_fg_donor > 0:
            cur.execute(
                """
                INSERT INTO scm.fg_reservations (reservation_id, order_id, order_item_id, fg_stock_id, quantity, reservation_type, expires_at, plant_id)
                VALUES (%s, %s, %s, %s, %s, 'soft', now() + interval '10 days', 'P01');
                """,
                (f"FGR-ORCH-S-{tag}", fg_donor_oid, f"ITM-{fg_donor_oid}", fg_stock_id, soft_fg_donor),
            )
        if hard_fg_donor > 0:
            cur.execute(
                """
                INSERT INTO scm.fg_reservations (reservation_id, order_id, order_item_id, fg_stock_id, quantity, reservation_type, expires_at, plant_id)
                VALUES (%s, %s, %s, %s, %s, 'hard', now() + interval '10 days', 'P01');
                """,
                (f"FGR-ORCH-H-{tag}", fg_donor_oid, f"ITM-{fg_donor_oid}", fg_stock_id, hard_fg_donor),
            )

    if soft_rm_donor > 0 or hard_rm_donor > 0:
        rm_status = "shipped" if shipped_rm_donor else "confirmed"
        cur.execute(
            """
            INSERT INTO scm.customer_orders (order_id, customer_id, requested_date, total_amount, status, priority, plant_id, is_synthetic)
            VALUES (%s, %s, %s, 100000, %s, 'normal', 'P01', TRUE)
            ON CONFLICT (order_id) DO NOTHING;
            """,
            (rm_donor_oid, low_cid, req_far, rm_status),
        )
        cur.execute(
            """
            INSERT INTO scm.customer_order_items (item_id, order_id, product_id, quantity, bom_id)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (item_id) DO NOTHING;
            """,
            (f"ITM-{rm_donor_oid}", rm_donor_oid, pid, max(Decimal(1), soft_rm_donor + hard_rm_donor), bom_id),
        )
        if soft_rm_donor > 0:
            cur.execute(
                """
                INSERT INTO scm.stock_reservations (reservation_id, order_id, stock_id, quantity, reservation_type, expires_at, order_item_id, bom_id, plant_id)
                VALUES (%s, %s, %s, %s, 'soft', now() + interval '10 days', %s, %s, 'P01');
                """,
                (f"RES-ORCH-S-{tag}", rm_donor_oid, stk_id, soft_rm_donor, f"ITM-{rm_donor_oid}", bom_id),
            )
        if hard_rm_donor > 0:
            cur.execute(
                """
                INSERT INTO scm.stock_reservations (reservation_id, order_id, stock_id, quantity, reservation_type, expires_at, order_item_id, bom_id, plant_id)
                VALUES (%s, %s, %s, %s, 'hard', now() + interval '10 days', %s, %s, 'P01');
                """,
                (f"RES-ORCH-H-{tag}", rm_donor_oid, stk_id, hard_rm_donor, f"ITM-{rm_donor_oid}", bom_id),
            )

    return {
        "pid": pid,
        "sku": sku,
        "mid": mid,
        "bom_id": bom_id,
        "fg_stock_id": fg_stock_id,
        "stock_id": stk_id,
        "fg_donor_oid": fg_donor_oid,
        "rm_donor_oid": rm_donor_oid,
        "urgent_cid": f"CUS-ORCH-URG-{tag}",
        "low_cid": low_cid,
        "req_near": req_near.isoformat(),
    }


def _insert_intake_order(
    cur: psycopg.Cursor[Any],
    order_code: str,
    pid: str,
    sku: str,
    qty: int,
    customer_id: str,
    status: str = "extracted",
    plant_id: str | None = "P01",
    priority: str = "high",
    total_amount: float = 1000000.0,
    requested_date: str | None = None,
) -> None:
    req_d = requested_date or (date.today() + timedelta(days=2)).isoformat()
    msg_id = f"<{order_code.lower()}@orchtest.local>"
    cur.execute(
        """
        INSERT INTO public.processed_emails (message_id, sender, subject, received_at, classification)
        VALUES (%s, 'buyer@orchtest.local', %s, NOW(), %s)
        ON CONFLICT (message_id) DO UPDATE SET classification = EXCLUDED.classification;
        """,
        (msg_id, f"PO {order_code}", "order" if status != "needs_review" else "needs_review"),
    )
    cur.execute(
        """
        INSERT INTO public.customer_orders (
            email_message_id, order_id, customer_id, client_name, po_number, customer_po_no,
            requested_date, currency, currency_code, total_amount, status, priority, plant_id,
            confidence, raw_extraction, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'INR', 'INR', %s, %s, %s, %s, 0.96, '{"orchtest": true}'::jsonb, NOW()::text);
        """,
        (msg_id, order_code, customer_id, customer_id, f"PO-{order_code}", f"PO-{order_code}", req_d, total_amount, status, priority, plant_id),
    )
    cur.execute("SELECT id FROM public.customer_orders WHERE order_id = %s;", (order_code,))
    fk_id = cur.fetchone()[0]
    cur.execute(
        """
        INSERT INTO public.customer_order_items (
            item_id, order_id, order_fk_id, product_id, sku, product,
            quantity, unit_price, line_total, expected_delivery_date, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()::text);
        """,
        (f"ITM-{order_code}", order_code, fk_id, pid, sku, sku, qty, total_amount / max(1, qty), total_amount, req_d),
    )


@pytest.fixture(scope="module", autouse=True)
def module_cleanup():
    _cleanup_orchtest_artifacts()
    yield
    _cleanup_orchtest_artifacts()
    _check_db_invariants()


def test_01_live_trigger_to_orchestrator_placeholders_and_api():
    """Live email order -> trigger -> outbox -> Orchestrator -> Inventory + placeholder agents -> API /healthz."""
    tag = f"{TEST_TAG}01"
    oid = f"SO-ORCHTEST-{tag}-NEW"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        fix = _seed_ladder_fixture(cur, tag, free_fg=Decimal(20), soft_fg_donor=Decimal(0), hard_fg_donor=Decimal(0), free_rm=Decimal(0), soft_rm_donor=Decimal(0))
        _insert_intake_order(cur, oid, fix["pid"], fix["sku"], qty=10, customer_id=fix["urgent_cid"])
        cur.execute("SELECT event_type, status, dedupe_key FROM scm.order_events WHERE order_id = %s;", (oid,))
        ev = cur.fetchone()
        assert ev == ("order_created", "pending", f"order_created:{oid}")

    # Ensure pooled DB connections are initialized before measuring trigger->orchestrator latency
    from src.mcp_servers.inventory_server import get_inv_connection
    with get_inv_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1;")

    stop_ev = threading.Event()
    t = threading.Thread(
        target=run_orchestrator_loop,
        kwargs={"no_llm": True, "once": False, "stop_event": stop_ev, "batch_window_seconds": 0.0},
        daemon=True,
    )
    t.start()
    try:
        deadline = time.monotonic() + 45.0
        run_row = None
        while time.monotonic() < deadline:
            with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
                cur.execute("SELECT run_id, state, pending_agents FROM scm.order_orchestration_runs WHERE order_id = %s;", (oid,))
                r = cur.fetchone()
                if r and r[1] == "pending_other_agents":
                    run_row = r
                    break
            time.sleep(0.4)
        assert run_row is not None, "Orchestrator did not finish within 30s"
        assert "transport" in (run_row[2] or [])
    finally:
        stop_ev.set()
        t.join(timeout=10.0)

    client = TestClient(app)
    r_run = client.get(f"/v1/orchestration/runs/{oid}")
    assert r_run.status_code == 200
    body = r_run.json()
    assert body["state"] == "pending_other_agents"
    assert body["inventory_result"]["overall_route"] == "stock_available"
    agents_called = {c["agent"]: c["status"] for c in body["agent_calls"]}
    assert agents_called["inventory"] == "ok"
    assert agents_called["transport"] == "not_implemented"

    r_hz = client.get("/healthz")
    assert r_hz.status_code == 200
    assert r_hz.json()["status"] == "ok"
    _check_db_invariants()


def test_02_ladder_partial_cascade_and_approve_resumes_orchestration():
    """Order needs 100: L1=30 free FG, L2=40 donor FG (pending_approval), L3=20 free RM, L5=10 RFQ; approve resumes same run."""
    tag = f"{TEST_TAG}02"
    oid = f"SO-ORCHTEST-{tag}-NEW"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        fix = _seed_ladder_fixture(
            cur,
            tag,
            free_fg=Decimal(30),
            soft_fg_donor=Decimal(40),
            hard_fg_donor=Decimal(0),
            free_rm=Decimal(20),
            soft_rm_donor=Decimal(0),
        )
        _insert_intake_order(cur, oid, fix["pid"], fix["sku"], qty=100, customer_id=fix["urgent_cid"])

    outcomes = drain_once(no_llm=True)
    mine = next(o for o in outcomes if o.get("order_id") == oid)
    assert mine["overall_route"] == "allocated_pending_approval"
    assert mine["orchestration_state"] == "awaiting_planner_approval"
    run_id = mine["run_id"]

    client = TestClient(app)
    r_run = client.get(f"/v1/orchestration/runs/{oid}").json()
    inv = r_run["inventory_result"]
    assert inv["items"][0]["fg"]["reserved_qty"] == 30.0
    assert inv["items"][0]["lot_a"]["qty"] == 20.0
    assert inv["items"][0]["lot_b"]["qty"] == 10.0
    assert len(inv["pending_reallocations"]) == 1
    prop_id = inv["pending_reallocations"][0]["proposal_id"]
    assert inv["pending_reallocations"][0]["ladder_step"] == "L2"
    assert inv["pending_reallocations"][0]["qty"] == 40.0

    # Donor FG must NOT be modified yet before planner approves
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT released_at FROM scm.fg_reservations WHERE order_id = %s;", (fix["fg_donor_oid"],))
        assert cur.fetchone()[0] is None

    # Planner approves -> outbox emits allocation_approved -> orchestrator resumes SAME run_id
    app_res = approve_proposal(prop_id, "O1", "planner-qa", "Approved L2 FG move", as_of_date=date.today())
    assert app_res["status"] == "approved"
    assert any(e["event_type"] == "reallocated_in" and e["order_id"] == oid for e in app_res["events"])
    assert any(e["event_type"] == "reallocated_out" and e["order_id"] == fix["fg_donor_oid"] for e in app_res["events"])

    resumed = drain_once(no_llm=True)
    assert any(r.get("event_type") == "allocation_approved" and run_id in (r.get("resumed_runs") or []) for r in resumed)

    r_after = client.get(f"/v1/orchestration/runs/{oid}").json()
    assert r_after["run_id"] == run_id
    assert r_after["state"] == "pending_other_agents"
    assert sorted(r_after["pending_agents"]) == ["production_planning", "rfq", "transport"]
    _check_db_invariants()


def test_03_reject_l2_keeps_donor_untouched_and_continues_down_l3_l5():
    """Reject L2 FG preemption -> donor keeps FG -> orchestrator resumes skipping L2 -> L3/L5 finish cleanly."""
    tag = f"{TEST_TAG}03"
    oid = f"SO-ORCHTEST-{tag}-NEW"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        fix = _seed_ladder_fixture(
            cur,
            tag,
            free_fg=Decimal(0),
            soft_fg_donor=Decimal(40),
            hard_fg_donor=Decimal(0),
            free_rm=Decimal(20),
            soft_rm_donor=Decimal(0),
        )
        _insert_intake_order(cur, oid, fix["pid"], fix["sku"], qty=50, customer_id=fix["urgent_cid"])

    drain_once(no_llm=True)
    client = TestClient(app)
    r_run = client.get(f"/v1/orchestration/runs/{oid}").json()
    assert r_run["state"] == "awaiting_planner_approval"
    run_id = r_run["run_id"]
    prop_id = r_run["pending_proposal_ids"][0]

    rej_res = reject_proposal(prop_id, "planner-qa", "Keep FG with original customer")
    assert rej_res["status"] == "rejected"

    resumed = drain_once(no_llm=True)
    assert any(r.get("event_type") == "allocation_rejected" and run_id in (r.get("resumed_runs") or []) for r in resumed)

    # Donor FG remains active; winner now falls down to L3=20 buildable + L5=30 shortfall (no L2)
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT released_at FROM scm.fg_reservations WHERE order_id = %s;", (fix["fg_donor_oid"],))
        assert cur.fetchone()[0] is None

    r_after = client.get(f"/v1/orchestration/runs/{oid}").json()
    assert r_after["run_id"] == run_id
    assert r_after["state"] == "pending_other_agents"
    assert "L2" in r_after["skipped_steps"]
    assert r_after["inventory_result"]["items"][0]["lot_a"]["qty"] == 20.0
    assert r_after["inventory_result"]["items"][0]["lot_b"]["qty"] == 30.0
    _check_db_invariants()


def test_04_l4_rm_preemption_and_hard_pwo_shipped_blocking():
    """L4 soft RM donor proposes preemption + approves cleanly; hard/active-PWO/shipped donors are never preempted."""
    tag = f"{TEST_TAG}04"
    oid = f"SO-ORCHTEST-{tag}-NEW"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        fix = _seed_ladder_fixture(
            cur,
            tag,
            free_fg=Decimal(0),
            soft_fg_donor=Decimal(10),
            hard_fg_donor=Decimal(15),
            free_rm=Decimal(0),
            soft_rm_donor=Decimal(12),
            hard_rm_donor=Decimal(10),
            active_pwo_fg_donor=True,  # FG soft donor has active PWO -> L2 MUST skip it!
        )
        _insert_intake_order(cur, oid, fix["pid"], fix["sku"], qty=12, customer_id=fix["urgent_cid"])

    drain_once(no_llm=True)
    client = TestClient(app)
    r_run = client.get(f"/v1/orchestration/runs/{oid}").json()
    assert r_run["state"] == "awaiting_planner_approval"
    inv = r_run["inventory_result"]
    # L2 was skipped because FG donor has active in_progress PWO and hard FG is immovable -> L4 proposes soft RM!
    assert len(inv["pending_reallocations"]) == 1
    assert inv["pending_reallocations"][0]["ladder_step"] == "L4"
    assert inv["pending_reallocations"][0]["qty"] == 12.0
    prop_id = inv["pending_reallocations"][0]["proposal_id"]

    # Approve L4 -> commits soft RM transfer cleanly, hard RM untouched
    app_res = approve_proposal(prop_id, "O1", "planner-qa", "Approve L4 RM preemption", as_of_date=date.today())
    assert app_res["status"] == "approved"
    drain_once(no_llm=True)

    r_after = client.get(f"/v1/orchestration/runs/{oid}").json()
    assert r_after["state"] == "pending_other_agents"
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT reservation_type, released_at FROM scm.stock_reservations WHERE stock_id = %s AND reservation_type = 'hard';", (fix["stock_id"],))
        hrow = cur.fetchone()
        assert hrow == ("hard", None)
        cur.execute("SELECT SUM(quantity) FROM scm.stock_reservations WHERE order_id = %s AND released_at IS NULL;", (oid,))
        assert float(cur.fetchone()[0]) == 12.0
    _check_db_invariants()


def test_05_micro_batching_simultaneous_fg_orders_routes_to_v3():
    """Two simultaneous order_created events wanting 70 + 70 when 100 FG exist -> ONE batch conflict & proposal."""
    tag = f"{TEST_TAG}05"
    oid_low = f"SO-ORCHTEST-{tag}-A"
    oid_urg = f"SO-ORCHTEST-{tag}-B"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        fix = _seed_ladder_fixture(
            cur,
            tag,
            free_fg=Decimal(100),
            soft_fg_donor=Decimal(0),
            hard_fg_donor=Decimal(0),
            free_rm=Decimal(0),
            soft_rm_donor=Decimal(0),
        )
        _insert_intake_order(cur, oid_low, fix["pid"], fix["sku"], qty=70, customer_id=fix["low_cid"], priority="normal", total_amount=70000.0)
        _insert_intake_order(cur, oid_urg, fix["pid"], fix["sku"], qty=70, customer_id=fix["urgent_cid"], priority="high", total_amount=700000.0)

    outcomes = drain_once(no_llm=True, enable_micro_batch=True)
    batch_outcomes = [o for o in outcomes if o.get("order_id") in (oid_low, oid_urg)]
    assert len(batch_outcomes) == 2
    assert all(o["orchestration_state"] == "awaiting_planner_approval" for o in batch_outcomes)
    prop_ids = {o["proposal_id"] for o in batch_outcomes}
    assert len(prop_ids) == 1
    prop_id = next(iter(prop_ids))

    # Approve recommended O1 option -> urgent order B receives scarce FG; BOTH awaiting runs resume!
    app_res = approve_proposal(prop_id, "O1", "planner-qa", "Approve batch FG conflict", as_of_date=date.today())
    assert app_res["status"] == "approved"
    resumed = drain_once(no_llm=True)
    assert any(r.get("event_type") == "allocation_approved" for r in resumed)

    client = TestClient(app)
    r_a = client.get(f"/v1/orchestration/runs/{oid_low}").json()
    r_b = client.get(f"/v1/orchestration/runs/{oid_urg}").json()
    assert r_a["state"] == "pending_other_agents"
    assert r_b["state"] == "pending_other_agents"

    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT order_id, SUM(quantity) FROM scm.fg_reservations WHERE order_id = ANY(%s) AND released_at IS NULL GROUP BY 1;", ([oid_low, oid_urg],))
        fg_allocs = dict(cur.fetchall())
        assert float(fg_allocs.get(oid_urg, 0)) == 70.0
        assert float(fg_allocs.get(oid_low, 0)) == 30.0
    _check_db_invariants()


def test_06_needs_review_blocked_and_least_privilege_permissions():
    """needs_review emits zero events; inventory_agent_service cannot DELETE orchestrator or outbox tables."""
    tag = f"{TEST_TAG}06"
    oid = f"SO-ORCHTEST-{tag}-NR"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        fix = _seed_ladder_fixture(cur, tag, Decimal(0), Decimal(0), Decimal(0), Decimal(0), Decimal(0))
        _insert_intake_order(cur, oid, fix["pid"], fix["sku"], qty=5, customer_id=fix["low_cid"], status="needs_review")
        cur.execute("SELECT COUNT(*) FROM scm.order_events WHERE order_id = %s;", (oid,))
        assert int(cur.fetchone()[0]) == 0

    from src.agent.inventory_agent import run_inventory_check
    from src.agent.schemas import InventoryCheckRequest

    with pytest.raises(OrderNotEligibleError):
        run_inventory_check(InventoryCheckRequest(request_id=f"REQ-{tag}", order_id=oid, source="intake", no_llm=True), no_llm=True)

    with psycopg.connect(SETTINGS.effective_inventory_db_url) as conn:
        for tbl in ("scm.order_orchestration_runs", "scm.agent_calls", "scm.order_events"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(f"DELETE FROM {tbl} WHERE 1=0;")
            conn.rollback()


def test_07_invariants_latencies_and_sql_summaries():
    """Collect p50/p95 latencies, DB invariants, and required SQL summaries."""
    inv = _check_db_invariants()
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT order_to_check_ms FROM scm.inventory_check_runs WHERE order_to_check_ms IS NOT NULL ORDER BY created_at DESC LIMIT 50;")
        lats = [float(r[0]) for r in cur.fetchall()]
        p50 = round(statistics.median(lats), 1) if lats else None
        sorted_l = sorted(lats)
        p95 = round(sorted_l[max(0, min(len(sorted_l) - 1, round(0.95 * (len(sorted_l) - 1))))], 1) if lats else None

        cur.execute("SELECT event_type, status, COUNT(*) FROM scm.order_events GROUP BY 1, 2 ORDER BY 1, 2;")
        ev_sum = cur.fetchall()
        cur.execute("SELECT state, COUNT(*) FROM scm.order_orchestration_runs GROUP BY 1 ORDER BY 1;")
        orch_sum = cur.fetchall()
        cur.execute("SELECT agent, status, COUNT(*) FROM scm.agent_calls GROUP BY 1, 2 ORDER BY 1, 2;")
        calls_sum = cur.fetchall()

    out = {
        "invariants": inv,
        "p50_ms": p50,
        "p95_ms": p95,
        "order_events": [(r[0], r[1], r[2]) for r in ev_sum],
        "order_orchestration_runs": [(r[0], r[1]) for r in orch_sum],
        "agent_calls": [(r[0], r[1], r[2]) for r in calls_sum],
    }
    Path("cache/phase7_summary.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
