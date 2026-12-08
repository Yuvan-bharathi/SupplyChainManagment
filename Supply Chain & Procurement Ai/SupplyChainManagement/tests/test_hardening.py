"""Hardening verification tests: connection kill/recovery (a)-(d), OVERBUY_MOQ warnings, and promised_date immutability."""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from unittest.mock import patch

import psycopg
import pytest
from psycopg.rows import dict_row

from src.agents.planning import provider as planning_mod
from src.agents.planning.provider import DummyCapacityPlanningProvider, PlanningLotInput, PlanningRequest
from src.agents.rfq import agent as rfq_agent_mod
from src.agents.rfq.agent import run_rfq_agent
from src.agents.rfq.schemas import RFQRequest, ShortfallInput
from src.config import get_settings
from src.engine.inventory_engine import current_plant_date
from src.mcp_servers import inventory_server, rfq_server
from src.orchestrator import consumer, date_proposal, state_machine
from src.platform.test_db_guard import require_isolated_test_db

ADMIN_DSN = (os.getenv("TEST_DATABASE_URL") or "").strip()


def _cleanup_zz_prefix(prefix: str) -> None:
    dsn, _ = require_isolated_test_db()
    like = f"{prefix}%"
    with psycopg.connect(dsn, keepalives=1, keepalives_idle=15, keepalives_interval=5, keepalives_count=5) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        # Release active soft/hard RM & FG reservations cleanly before deleting order rows
        cur.execute("SELECT reservation_id, stock_id, quantity FROM scm.stock_reservations WHERE order_id LIKE %s AND released_at IS NULL;", (like,))
        for r in cur.fetchall():
            cur.execute("UPDATE scm.stock_reservations SET released_at = now(), released_reason = 'zz_test_cleanup' WHERE reservation_id = %s;", (r["reservation_id"],))
            cur.execute("UPDATE scm.inventory_stock SET reserved = GREATEST(0, reserved - %s) WHERE stock_id = %s;", (r["quantity"], r["stock_id"]))

        cur.execute("SELECT reservation_id, fg_stock_id, quantity FROM scm.fg_reservations WHERE order_id LIKE %s AND released_at IS NULL;", (like,))
        for r in cur.fetchall():
            cur.execute("UPDATE scm.fg_reservations SET released_at = now(), released_reason = 'zz_test_cleanup' WHERE reservation_id = %s;", (r["reservation_id"],))
            cur.execute("UPDATE scm.finished_goods_stock SET reserved = GREATEST(0, reserved - %s) WHERE fg_stock_id = %s;", (r["quantity"], r["fg_stock_id"]))

        for sql_stmt, arg in [
            ("DELETE FROM scm.order_date_proposals WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.planning_tentative_load WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.planning_results WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.transport_plans WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.rfq_recommendations WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.agent_calls WHERE run_id IN (SELECT run_id FROM scm.order_orchestration_runs WHERE order_id LIKE %s);", (like,)),
            ("DELETE FROM scm.inventory_lots WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.order_orchestration_runs WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.order_events WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.stock_reservations WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.fg_reservations WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.shortage_alerts WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.replenishment_proposals WHERE rationale LIKE %s;", (f"%{prefix}%",)),
            ("DELETE FROM scm.inventory_check_runs WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.inventory_check_plans WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM public.customer_order_items WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM public.customer_orders WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.customer_order_items WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM scm.customer_orders WHERE order_id LIKE %s;", (like,)),
            ("DELETE FROM public.processed_emails WHERE message_id LIKE %s;", (f"%{prefix}%",)),
        ]:
            cur.execute(sql_stmt, arg)


@pytest.mark.skipif(not ADMIN_DSN, reason="ADMIN_DATABASE_URL not set.")
def test_connection_kill_recovery_all_four_stages_idempotent():
    """Kill/drop connection mid-stage in (a) inventory, (b) RFQ, (c) planning, (d) date proposal + prove no duplicates."""
    tag = f"ZZ-TEST-KILL-{uuid.uuid4().hex[:6].upper()}"
    today = current_plant_date("P01")
    oid = f"{tag}-ORD"

    try:
        # Seed minimal intake order for (a)-(d)
        msg_id = f"<{tag}@synthetic.invalid>"
        with psycopg.connect(require_isolated_test_db()[0]) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("INSERT INTO public.processed_emails (message_id, sender, subject, received_at, classification) VALUES (%s, 'qa@synthetic.invalid', %s, now(), 'order') ON CONFLICT DO NOTHING;", (msg_id, tag))
            cur.execute(
                """
                INSERT INTO public.customer_orders (
                    order_id, customer_id, customer_po_no, po_number, email_message_id,
                    client_name, status, requested_date, total_amount, currency, currency_code,
                    ship_to, ship_to_address, priority, tenant_id, created_at, updated_at
                )
                VALUES (%s, 'CUS-0001', %s, %s, %s, 'Kill Recovery QA', 'extracted', %s, 200000, 'INR', 'INR', 'Chennai, TN', 'Chennai, TN', 'normal', 'T001', now(), now())
                RETURNING id;
                """,
                (oid, oid, oid, msg_id, today + timedelta(days=25)),
            )
            fk_id = cur.fetchone()["id"]
            cur.execute(
                "INSERT INTO public.customer_order_items (item_id, order_id, order_fk_id, product_id, sku, product, quantity, unit_price, line_total, uom, line_status, expected_delivery_date, tenant_id, created_at, updated_at) VALUES (%s, %s, %s, 'PRD-001', 'OX1-128-MID', 'Orion X1 5G 128GB Midnight', 10, 20000, 200000, 'PC', 'open', %s, 'T001', now(), now());",
                (f"ITM-{oid}", oid, fk_id, today + timedelta(days=25)),
            )

        # (a) Kill real PostgreSQL backend mid-stage during inventory persistence (_upsert_orchestration_run)
        run_id = f"ORCH-{tag}"
        real_upsert = state_machine.get_inv_connection
        killed_once = {"done": False}

        @contextmanager
        def _kill_backend_once_inv():
            with real_upsert() as conn:
                if not killed_once["done"]:
                    killed_once["done"] = True
                    pid_row = conn.execute("SELECT pg_backend_pid()").fetchone()
                    conn.rollback()
                    backend_pid = pid_row[0] if not isinstance(pid_row, dict) else pid_row["pg_backend_pid"]
                    with psycopg.connect(require_isolated_test_db()[0], autocommit=True) as killer:
                        killer.execute("SELECT pg_terminate_backend(%s);", (backend_pid,))
                yield conn

        with patch.object(state_machine, "get_inv_connection", _kill_backend_once_inv):
            state_machine._upsert_orchestration_run({
                "run_id": run_id,
                "order_id": oid,
                "plant_id": "P01",
                "plant_source": "default",
                "state": "inventory_check",
                "pending_agents": [],
                "pending_proposal_ids": [],
                "skipped_steps": [],
            })
            # Also verify _record_agent_call retries cleanly without duplicate rows
            state_machine._record_agent_call(run_id, "inventory", {"request_id": f"{tag}:inv"}, {"ok": True}, "ok", 12)
            state_machine._record_agent_call(run_id, "inventory", {"request_id": f"{tag}:inv"}, {"ok": True}, "ok", 15)

        assert killed_once["done"] is True

        # (b) Simulate connection drop on first attempt of RFQ persistence -> retries & persists once
        rfq_orig = rfq_agent_mod.get_inv_connection
        rfq_drop = {"n": 0}

        @contextmanager
        def _drop_once_rfq():
            rfq_drop["n"] += 1
            if rfq_drop["n"] == 1:
                raise psycopg.OperationalError("simulated mid-RFQ connection drop")
            with rfq_orig() as conn:
                yield conn

        with patch.object(rfq_agent_mod, "get_inv_connection", _drop_once_rfq):
            rfq_resp = run_rfq_agent(
                RFQRequest(
                    request_id=f"{tag}:rfq",
                    order_id=oid,
                    lot_id=f"LOT-{tag}-S5",
                    plant_id="P01",
                    shortfalls=[ShortfallInput(material_id="MAT-0031", short_qty=10, uom="PC", need_by_date=(today + timedelta(days=15)).isoformat())],
                    as_of=today.isoformat(),
                    mode="deterministic",
                )
            )
        assert rfq_resp.status == "proposed"
        assert rfq_drop["n"] >= 2

        # (c) Simulate connection drop during Planning -> retries & writes single planning_result + tentative holds
        pl_orig = planning_mod.get_inv_connection
        pl_drop = {"n": 0}

        @contextmanager
        def _drop_once_pl():
            pl_drop["n"] += 1
            if pl_drop["n"] == 1:
                raise psycopg.OperationalError("simulated mid-planning socket drop")
            with pl_orig() as conn:
                yield conn

        with patch.object(planning_mod, "get_inv_connection", _drop_once_pl):
            pl_resp = DummyCapacityPlanningProvider().plan(
                PlanningRequest(
                    request_id=f"{tag}:planning",
                    order_id=oid,
                    plant_id="P01",
                    lots=[
                        PlanningLotInput(
                            lot_id=f"LOT-{tag}-S3",
                            product_id="PRD-001",
                            bom_id="BOM-0002",
                            qty=10,
                            material_ready_date=(today + timedelta(days=1)).isoformat(),
                            target_finish_date=(today + timedelta(days=15)).isoformat(),
                        )
                    ],
                    as_of=today.isoformat(),
                )
            )
        assert pl_resp.results[0].status == "achievable"
        assert pl_drop["n"] >= 2

        # (d) Simulate connection drop during Date Proposal write -> retries without duplicates
        dp_orig = date_proposal.get_inv_connection
        dp_drop = {"n": 0}

        @contextmanager
        def _drop_on_dp_write():
            dp_drop["n"] += 1
            if dp_drop["n"] == 2:  # Phase 1 read succeeds on attempt 1; Phase 3 write drops once & retries!
                raise psycopg.OperationalError("simulated mid-date-proposal write drop")
            with dp_orig() as conn:
                yield conn

        lots_eval = [{
            "lot_id": f"LOT-{tag}-S1",
            "order_item_id": f"ITM-{oid}",
            "product_id": "PRD-001",
            "qty": 10,
            "source": "S1_free_fg",
            "status": "allocated",
            "transport_plan": {
                "ready_to_ship_date": (today + timedelta(days=1)).isoformat(),
                "dispatch_date": (today + timedelta(days=2)).isoformat(),
                "delivery_date": (today + timedelta(days=5)).isoformat(),
                "confidence": "high",
                "flags": [],
            },
            "delivery_date": (today + timedelta(days=5)).isoformat(),
            "achievable": True,
        }]
        inv_res = {"order_id": oid, "plant_id": "P01", "as_of": today.isoformat(), "items": [{"order_item_id": f"ITM-{oid}", "product_id": "PRD-001", "ordered_qty": 10}]}
        with patch.object(date_proposal, "get_inv_connection", _drop_on_dp_write):
            dp = date_proposal.build_and_persist_order_date_proposal(
                run_id=run_id, order_id=oid, plant_id="P01", inv_result=inv_res, lots_eval=lots_eval, as_of_date=today, no_llm=True
            )
            # Re-invoke again to verify idempotency returns same proposal_id without duplicates
            dp2 = date_proposal.build_and_persist_order_date_proposal(
                run_id=run_id, order_id=oid, plant_id="P01", inv_result=inv_res, lots_eval=lots_eval, as_of_date=today, no_llm=True
            )
        assert dp["proposal_id"] == dp2["proposal_id"]

        # Verify ZERO duplicates in agent_calls, rfq_recommendations, planning_results, planning_tentative_load, order_date_proposals
        with psycopg.connect(require_isolated_test_db()[0]) as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT COUNT(*) AS c FROM scm.agent_calls WHERE run_id = %s;", (run_id,))
            assert int(cur.fetchone()["c"]) == 1
            cur.execute("SELECT COUNT(*) AS c FROM scm.rfq_recommendations WHERE order_id = %s;", (oid,))
            assert int(cur.fetchone()["c"]) == 1
            cur.execute("SELECT COUNT(*) AS c FROM scm.planning_results WHERE order_id = %s;", (oid,))
            assert int(cur.fetchone()["c"]) == 1
            cur.execute("SELECT COUNT(*) AS c FROM scm.planning_tentative_load WHERE order_id = %s AND status = 'held';", (oid,))
            assert int(cur.fetchone()["c"]) == 3  # 1 day * 3 work centers at P01
            cur.execute("SELECT COUNT(*) AS c FROM scm.order_date_proposals WHERE order_id = %s AND status <> 'superseded';", (oid,))
            assert int(cur.fetchone()["c"]) == 1
    finally:
        _cleanup_zz_prefix(tag)


@pytest.mark.skipif(not ADMIN_DSN, reason="ADMIN_DATABASE_URL not set.")
def test_overbuy_moq_flag_details_and_lower_moq_alternative():
    """Verify OVERBUY_MOQ warning on both RFQ recommendation and Date Proposal when order_qty / shortfall > OVERBUY_WARN_RATIO."""
    tag = f"ZZ-TEST-MOQ-{uuid.uuid4().hex[:6].upper()}"
    today = current_plant_date("P01")
    oid = f"{tag}-ORD"

    # MAT-0008 has SUP-0008 with MOQ=1200; shortfall=20 -> ratio=60x > 2.0!
    # Also test synthetic lower-MOQ supplier presence cleanly alongside real DB candidates via MAT-0031 (or direct RFQToolSession test):
    try:
        # 1. Verify MAT-0008 real DB MOQ=1200 vs shortfall=20 produces OVERBUY_MOQ on RFQ + Date Proposal
        rfq_resp = run_rfq_agent(
            RFQRequest(
                request_id=f"{tag}:rfq1",
                order_id=oid,
                lot_id=f"LOT-{tag}-S5",
                plant_id="P01",
                shortfalls=[ShortfallInput(material_id="MAT-0008", short_qty=20.0, uom="PC", need_by_date=(today + timedelta(days=20)).isoformat())],
                as_of=today.isoformat(),
                mode="deterministic",
            )
        )
        assert "OVERBUY_MOQ" in rfq_resp.flags
        m0 = rfq_resp.materials[0]
        assert "OVERBUY_MOQ" in m0.flags
        assert m0.overbuy_details is not None
        assert m0.overbuy_details["shortfall"] == 20.0
        assert m0.overbuy_details["order_qty"] >= 1200
        assert m0.overbuy_details["excess_qty"] > 1000
        assert m0.overbuy_details["extra_cost_inr"] > 0

        # Seed run & persist date proposal -> OVERBUY_MOQ & overbuy_warnings must appear on Date Proposal
        run_id = f"ORCH-{tag}"
        with psycopg.connect(require_isolated_test_db()[0]) as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("INSERT INTO scm.order_orchestration_runs (run_id, order_id, plant_id, state) VALUES (%s, %s, 'P01', 'pending_other_agents');", (run_id, oid))

        dp = date_proposal.build_and_persist_order_date_proposal(
            run_id=run_id,
            order_id=oid,
            plant_id="P01",
            inv_result={"order_id": oid, "plant_id": "P01", "as_of": today.isoformat(), "items": [{"order_item_id": f"ITM-{oid}", "product_id": "PRD-001", "ordered_qty": 20, "requested_date": (today + timedelta(days=30)).isoformat()}]},
            lots_eval=[{
                "lot_id": f"LOT-{tag}-S5",
                "order_item_id": f"ITM-{oid}",
                "product_id": "PRD-001",
                "qty": 20,
                "source": "S5_purchase",
                "status": "shortfall",
                "rfq_result": rfq_resp.model_dump(),
                "planning_result": {"lot_id": f"LOT-{tag}-S5", "status": "achievable", "planned_start_date": (today + timedelta(days=12)).isoformat(), "planned_finish_date": (today + timedelta(days=12)).isoformat()},
                "transport_plan": {"ready_to_ship_date": (today + timedelta(days=13)).isoformat(), "dispatch_date": (today + timedelta(days=14)).isoformat(), "delivery_date": (today + timedelta(days=17)).isoformat(), "confidence": "high", "flags": []},
                "material_ready_date": rfq_resp.material_ready_date,
                "delivery_date": (today + timedelta(days=17)).isoformat(),
                "achievable": True,
            }],
            as_of_date=today,
            no_llm=True,
        )
        assert "OVERBUY_MOQ" in dp["flags"]
        assert len(dp["overbuy_warnings"]) == 1
        assert dp["overbuy_warnings"][0]["extra_cost_inr"] > 0

        # 2. Verify cheaper-score high-MOQ pick ALSO surfaces cheapest lower-MOQ supplier (even if later than need_by!)
        from src.agents.rfq.schemas import SupplierCandidate

        req2 = RFQRequest(
            request_id=f"{tag}:rfq2",
            order_id=f"{oid}-2",
            lot_id=f"LOT-{tag}-2",
            plant_id="P01",
            shortfalls=[ShortfallInput(material_id="MAT-TEST-MOQ", short_qty=10.0, uom="PC", need_by_date=(today + timedelta(days=5)).isoformat())],
            as_of=today.isoformat(),
            mode="deterministic",
        )
        c_big = SupplierCandidate(
            supplier_id="SUP-BIG", supplier_name="Big MOQ Co", material_id="MAT-TEST-MOQ", approved=True, risk_level="low",
            unit_price_inr=100.0, currency_code="INR", raw_unit_price=100.0, moq=100, order_multiple=10,
            reject_rate=0.0, adjusted_raw_qty=10, order_qty=100, moq_applied=True, excess_qty=90.0,
            est_freight_inr=100.0, est_duty_inr=0.0, est_landed_cost_inr=10100.0, procurement_cycle_days=1,
            lead_time_days_p50=3.0, lead_time_days_p80=3.0, expected_arrival_p50=(today + timedelta(days=4)).isoformat(),
            expected_arrival_p80=(today + timedelta(days=4)).isoformat(), confidence="high", basis={"n": 10, "level": "exact"},
            on_time_rate=0.98, fill_rate=0.99, meets_need_by=True, days_late_vs_need_by=0, baseline_score=0.95, baseline_rank=1, flags=["moq_applied"],
        )
        c_low_late = SupplierCandidate(
            supplier_id="SUP-SMALL", supplier_name="Small MOQ Late Co", material_id="MAT-TEST-MOQ", approved=True, risk_level="low",
            unit_price_inr=150.0, currency_code="INR", raw_unit_price=150.0, moq=5, order_multiple=1,
            reject_rate=0.0, adjusted_raw_qty=10, order_qty=10, moq_applied=False, excess_qty=0.0,
            est_freight_inr=50.0, est_duty_inr=0.0, est_landed_cost_inr=1550.0, procurement_cycle_days=2,
            lead_time_days_p50=8.0, lead_time_days_p80=10.0, expected_arrival_p50=(today + timedelta(days=10)).isoformat(),
            expected_arrival_p80=(today + timedelta(days=12)).isoformat(), confidence="high", basis={"n": 10, "level": "exact"},
            on_time_rate=0.90, fill_rate=0.95, meets_need_by=False, days_late_vs_need_by=7, baseline_score=0.60, baseline_rank=2, flags=[],
        )
        with patch.object(rfq_server.RFQToolSession, "_load_all_candidates", lambda self: None):
            sess = rfq_server.RFQToolSession(req2, as_of_date=today)
            sess.params = {"INBOUND_QC_DAYS": 1, "OVERBUY_WARN_RATIO": 2.0}
            sess.pct_label = "P80"
            sess.candidates_by_mat = {"MAT-TEST-MOQ": [c_big, c_low_late]}
            sess.excluded_by_mat = {"MAT-TEST-MOQ": []}
            sess.split_by_mat = {"MAT-TEST-MOQ": None}
            resp2 = sess.materialize_response(
                submission={"recommendations": [{"material_id": "MAT-TEST-MOQ", "supplier_id": "SUP-BIG", "order_qty": 100}], "rationale": "Selected SUP-BIG for 100 units."},
                mode="deterministic",
            )
        ob = resp2.materials[0].overbuy_details
        assert ob is not None
        assert ob["cheapest_lower_moq_alternative"]["supplier_id"] == "SUP-SMALL"
        assert ob["cheapest_lower_moq_alternative"]["moq"] == 5
        assert ob["cheapest_lower_moq_alternative"]["meets_need_by"] is False
    finally:
        _cleanup_zz_prefix(tag)


@pytest.mark.skipif(not ADMIN_DSN, reason="ADMIN_DATABASE_URL not set.")
def test_full_flow_leaves_promised_date_null_and_auto_commit_false():
    """Verify full intake -> inventory -> planning -> transport -> date_proposal -> confirm flow NEVER sets promised_date."""
    assert get_settings().auto_commit_promise is False
    tag = f"ZZ-TEST-PD-{uuid.uuid4().hex[:6].upper()}"
    today = current_plant_date("P01")
    oid = f"{tag}-ORD"
    msg_id = f"<{tag}@synthetic.invalid>"

    try:
        with psycopg.connect(require_isolated_test_db()[0]) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("INSERT INTO public.processed_emails (message_id, sender, subject, received_at, classification) VALUES (%s, 'qa@synthetic.invalid', %s, now(), 'order') ON CONFLICT DO NOTHING;", (msg_id, tag))
            cur.execute(
                """
                INSERT INTO public.customer_orders (
                    order_id, customer_id, customer_po_no, po_number, email_message_id,
                    client_name, status, requested_date, total_amount, currency, currency_code,
                    ship_to, ship_to_address, priority, tenant_id, created_at, updated_at
                )
                VALUES (%s, 'CUS-0001', %s, %s, %s, 'Promised Date Proof QA', 'extracted', %s, 200000, 'INR', 'INR', 'Chennai, TN', 'Chennai, TN', 'normal', 'T001', now(), now())
                RETURNING id;
                """,
                (oid, oid, oid, msg_id, today + timedelta(days=15)),
            )
            fk_id = cur.fetchone()["id"]
            cur.execute(
                "INSERT INTO public.customer_order_items (item_id, order_id, order_fk_id, product_id, sku, product, quantity, unit_price, line_total, uom, line_status, expected_delivery_date, tenant_id, created_at, updated_at) VALUES (%s, %s, %s, 'PRD-002', 'OX1-256-MID', 'Orion X1 5G 256GB Midnight', 10, 20000, 200000, 'PC', 'open', %s, 'T001', now(), now());",
                (f"ITM-{oid}", oid, fk_id, today + timedelta(days=15)),
            )
            cur.execute("UPDATE scm.order_events SET status = 'processing', attempts = attempts + 1 WHERE order_id = %s AND event_type = 'order_created' RETURNING *;", (oid,))
            ev = dict(cur.fetchone())

        consumer.process_claimed_event(ev, no_llm=True, as_of_date=today)
        consumer.mark_event_done(int(ev["event_id"]))
        conf = date_proposal.confirm_order_date_proposal(oid, "planner-qa", "Confirmed in proposal table only")
        assert conf["status"] == "confirmed"

        with psycopg.connect(require_isolated_test_db()[0]) as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT promised_date FROM public.customer_orders WHERE order_id = %s;", (oid,))
            assert cur.fetchone()["promised_date"] is None
    finally:
        _cleanup_zz_prefix(tag)
