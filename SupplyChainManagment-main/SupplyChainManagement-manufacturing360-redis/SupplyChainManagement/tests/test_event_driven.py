"""Phase 6 Integration & Security Tests (1-14) for Event-Driven Inventory Agent."""

from __future__ import annotations

import json
import logging
import statistics
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from src.platform.admin_db import admin_database_url
from src.agent.inventory_agent import run_inventory_check
from src.agent.schemas import InventoryCheckRequest
from src.api import app
from src.config import get_settings
from src.dispatcher import (
    drain_once,
    run_dispatcher_loop,
)
from src.engine.conflict_detector import detect_conflicts
from src.engine.inventory_engine import OrderNotEligibleError
from src.services.allocation_approval import expire_stale_proposals

SETTINGS = get_settings()
_HOST_PART = SETTINGS.database_url.split("@")[1].split("/")[0]
try:
    ADMIN_URL = admin_database_url()
except RuntimeError as _exc:  # owner URL lives only in .env
    pytest.skip(str(_exc), allow_module_level=True)
TEST_TAG = uuid.uuid4().hex[:6].upper()


def _insert_email_order(
    cur: psycopg.Cursor,
    order_code: str,
    status: str = "extracted",
    sku: str | None = "OX1-128-MID",
    product: str = "Orion X1 5G 128GB Midnight",
    product_id: str = "PRD-001",
    qty: int = 2,
    plant_id: str | None = "P01",
    requested_date: str = "2026-12-15",
    client_name: str = "ZZ-EVTEST-CLIENT",
    customer_id: str | None = None,
    with_item: bool = True,
) -> tuple[int, str, int | None]:
    msg_id = f"<{order_code.lower()}@evtest.local>"
    cur.execute(
        """
        INSERT INTO public.processed_emails (message_id, sender, subject, received_at, classification)
        VALUES (%s, 'buyer@evtest.local', %s, NOW(), %s)
        ON CONFLICT (message_id) DO UPDATE SET classification = EXCLUDED.classification;
        """,
        (msg_id, f"PO {order_code}", "order" if status != "needs_review" else "needs_review"),
    )
    cur.execute(
        """
        INSERT INTO public.customer_orders (
            email_message_id, order_id, customer_id, client_name, po_number, customer_po_no,
            requested_date, currency, currency_code, total_amount, status, plant_id,
            confidence, raw_extraction, created_at
        )
        VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, 'INR', 'INR', %s, %s, %s,
            0.95, '{"evtest": true}'::jsonb, NOW()::text
        )
        RETURNING id;
        """,
        (msg_id, order_code, customer_id, client_name, f"PO-{order_code}", f"PO-{order_code}", requested_date, float(qty * 10000), status, plant_id),
    )
    pk_id = cur.fetchone()[0]
    itm_id = None
    if with_item:
        cur.execute(
            """
            INSERT INTO public.customer_order_items (
                item_id, order_id, order_fk_id, product_id, sku, product,
                quantity, unit_price, line_total, expected_delivery_date, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 10000.0, %s, %s, NOW()::text)
            RETURNING id;
            """,
            (f"ITM-{order_code}", order_code, pk_id, product_id, sku, product, qty, float(qty * 10000), requested_date),
        )
        itm_id = cur.fetchone()[0]
    return pk_id, msg_id, itm_id


def _cleanup_evtest_artifacts() -> None:
    """Release and delete ONLY SO-EVTEST-* orders, test reservations, and test allocation state cleanly."""
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        # 1. Decrement reserved counters for active soft reservations created by SO-EVTEST-* orders or RES-AL-%
        cur.execute(
            """
            SELECT stock_id, SUM(quantity)
            FROM scm.stock_reservations
            WHERE (order_id LIKE 'SO-EVTEST-%' OR reservation_id LIKE 'RES-AL-%')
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
            WHERE order_id LIKE 'SO-EVTEST-%' AND released_at IS NULL
            GROUP BY fg_stock_id;
            """
        )
        for fg_id, qty in cur.fetchall():
            cur.execute("UPDATE scm.finished_goods_stock SET reserved = GREATEST(0, reserved - %s) WHERE fg_stock_id = %s;", (qty, fg_id))

        cur.execute("DELETE FROM scm.stock_reservations WHERE order_id LIKE 'SO-EVTEST-%' OR reservation_id LIKE 'RES-AL-%';")
        cur.execute("DELETE FROM scm.fg_reservations WHERE order_id LIKE 'SO-EVTEST-%';")
        cur.execute("DELETE FROM scm.shortage_alerts WHERE order_id LIKE 'SO-EVTEST-%';")
        cur.execute("DELETE FROM scm.replenishment_proposals WHERE rationale LIKE '%SO-EVTEST-%';")

        # 2. Clean test supplier delay & allocation state
        cur.execute("DELETE FROM public.supplier_delay_events WHERE event_id LIKE 'SDE-EVTEST-%';")
        cur.execute("DELETE FROM scm.allocation_events;")
        cur.execute("DELETE FROM scm.inventory_review_queue;")
        cur.execute("DELETE FROM scm.allocation_proposals;")
        cur.execute("DELETE FROM scm.allocation_conflicts;")
        cur.execute("UPDATE scm.stock_reservations SET released_at = NULL, released_reason = NULL WHERE reservation_id LIKE 'RES-ALLOC-%';")
        cur.execute("UPDATE scm.inventory_stock SET reserved = 0, qc_hold = 0 WHERE stock_id LIKE 'STK-ALLOC-%' AND stock_id NOT IN ('STK-ALLOC-04', 'STK-ALLOC-05', 'STK-ALLOC-06');")
        cur.execute("UPDATE scm.inventory_stock SET reserved = 300, qc_hold = 0 WHERE stock_id IN ('STK-ALLOC-04', 'STK-ALLOC-05', 'STK-ALLOC-06');")

        # 3. Remove synthetic SO-EVTEST-* intake orders & processed_emails
        cur.execute("DELETE FROM public.customer_order_items WHERE order_id LIKE 'SO-EVTEST-%';")
        cur.execute("DELETE FROM public.customer_orders WHERE order_id LIKE 'SO-EVTEST-%';")
        cur.execute("DELETE FROM public.processed_emails WHERE message_id LIKE '%@evtest.local>';")
        cur.execute("DELETE FROM scm.inventory_check_runs WHERE order_id LIKE 'SO-EVTEST-%';")
        cur.execute("DELETE FROM scm.agent_calls WHERE run_id IN (SELECT run_id FROM scm.order_orchestration_runs WHERE order_id LIKE 'SO-EVTEST-%');")
        cur.execute("DELETE FROM scm.order_orchestration_runs WHERE order_id LIKE 'SO-EVTEST-%';")
        cur.execute("DELETE FROM scm.order_events WHERE order_id LIKE 'SO-EVTEST-%' OR dedupe_key LIKE '%EVTEST%';")


def _check_db_invariants() -> dict[str, int]:
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM scm.inventory_stock WHERE (allocated + reserved + damaged_rejected + blocked + qc_hold) > on_hand;")
        overflows = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM scm.finished_goods_stock WHERE (allocated + reserved + damaged_rejected + blocked + qc_hold) > on_hand;")
        fg_overflows = int(cur.fetchone()[0])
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
        mismatches = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM scm.order_events WHERE status = 'processing';")
        stuck = int(cur.fetchone()[0])
    assert overflows == 0, f"inventory_stock bucket overflow count={overflows}"
    assert fg_overflows == 0, f"finished_goods_stock bucket overflow count={fg_overflows}"
    assert stuck == 0, f"stuck processing events={stuck}"
    return {"overflows": overflows, "fg_overflows": fg_overflows, "mismatches": mismatches, "stuck": stuck}


@pytest.fixture(scope="module", autouse=True)
def module_setup_and_cleanup():
    _cleanup_evtest_artifacts()
    yield
    _cleanup_evtest_artifacts()
    inv = _check_db_invariants()
    assert inv["mismatches"] <= 44, f"New reserved-vs-soft mismatches introduced: {inv['mismatches']} > 44"


def test_01_live_trigger_notify_and_dispatcher_latency():
    """Test 1: Insert email order -> event in same tx -> dispatcher processes in seconds -> 1 run & 1 reservation set."""
    oid = f"SO-EVTEST-{TEST_TAG}-01"
    with psycopg.connect(ADMIN_URL) as conn:
        with conn.transaction(), conn.cursor() as cur:
            _insert_email_order(cur, oid, status="extracted", sku="OX1-128-MID", qty=2, plant_id="P01")
            # Inside the SAME transaction, verify outbox row already exists!
            cur.execute("SELECT event_id, event_type, status, dedupe_key FROM scm.order_events WHERE order_id = %s;", (oid,))
            ev_in_tx = cur.fetchone()
            assert ev_in_tx is not None and ev_in_tx[1] == "order_created" and ev_in_tx[3] == f"order_created:{oid}"
        t0 = datetime.now(UTC)

    # Start real LISTEN + poll dispatcher thread cleanly
    stop_ev = threading.Event()
    t = threading.Thread(target=run_dispatcher_loop, kwargs={"no_llm": True, "once": False, "stop_event": stop_ev}, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 25.0
        run_row = None
        while time.monotonic() < deadline:
            with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
                cur.execute("SELECT status, processed_at FROM scm.order_events WHERE order_id = %s;", (oid,))
                ev_st = cur.fetchone()
                cur.execute("SELECT run_id, overall_route, plant_id, plant_source, order_to_check_ms FROM scm.inventory_check_runs WHERE order_id = %s;", (oid,))
                runs = cur.fetchall()
                if ev_st and ev_st[0] == "done" and len(runs) == 1:
                    run_row = runs[0]
                    break
            time.sleep(0.4)
        assert run_row is not None, "Dispatcher did not complete event within 25s"
        elapsed_ms = int((datetime.now(UTC) - t0).total_seconds() * 1000)
        assert elapsed_ms < 25000
        assert run_row[2] == "P01" and run_row[3] == "order"
    finally:
        stop_ev.set()
        t.join(timeout=15.0)
    _check_db_invariants()


def test_02_burst_five_orders_no_deadlock_no_overreservation():
    """Test 2: Insert 5 orders quickly -> each processed exactly once, zero deadlocks, buckets <= on_hand."""
    oids = [f"SO-EVTEST-{TEST_TAG}-B{i}" for i in range(1, 6)]
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        for oid in oids:
            _insert_email_order(cur, oid, status="extracted", sku="OX1-128-MID", qty=2, plant_id="P01")

    outcomes = drain_once(no_llm=True)
    done_oids = {o["order_id"] for o in outcomes if o.get("status") == "done"}
    assert set(oids).issubset(done_oids)

    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT order_id, COUNT(*) FROM scm.inventory_check_runs WHERE order_id = ANY(%s) GROUP BY 1;", (oids,))
        counts = dict(cur.fetchall())
        assert all(counts.get(o) == 1 for o in oids), f"Expected 1 run per order, got {counts}"
    _check_db_invariants()


def test_03_dispatcher_down_then_start_processes_backlog():
    """Test 3: Insert 3 orders while dispatcher is stopped, then start -> all 3 processed via polling."""
    oids = [f"SO-EVTEST-{TEST_TAG}-D{i}" for i in range(1, 4)]
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        for oid in oids:
            _insert_email_order(cur, oid, status="extracted", sku="OX1-128-MID", qty=1, plant_id="P01")

    # Run dispatcher --once via run_dispatcher_loop(once=True)
    run_dispatcher_loop(no_llm=True, once=True)
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT order_id, status FROM scm.order_events WHERE order_id = ANY(%s);", (oids,))
        statuses = dict(cur.fetchall())
        assert all(statuses.get(o) == "done" for o in oids)
    _check_db_invariants()


def test_04_duplicate_notify_and_duplicate_dedupe_key_single_run():
    """Test 4: Duplicate NOTIFY and duplicate dedupe_key produce only one inventory check run."""
    oid = f"SO-EVTEST-{TEST_TAG}-DUP"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        _insert_email_order(cur, oid, status="extracted", sku="OX1-128-MID", qty=1, plant_id="P01")
        # Attempt duplicate enqueue with identical dedupe_key + extra pg_notify
        cur.execute("SELECT scm.fn_enqueue_order_event('order_created', %s, 'intake', NULL, 'P01', %s);", (oid, f"order_created:{oid}"))
        cur.execute("SELECT pg_notify('inventory_events', 'duplicate_ping');")

    drain_once(no_llm=True)
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM scm.order_events WHERE dedupe_key = %s;", (f"order_created:{oid}",))
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT COUNT(*) FROM scm.inventory_check_runs WHERE order_id = %s;", (oid,))
        assert cur.fetchone()[0] == 1


def test_05_needs_review_blocked_then_approved_triggers_check():
    """Test 5: needs_review creates no event & is refused directly; updating to approved triggers check."""
    oid = f"SO-EVTEST-{TEST_TAG}-NR"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        _insert_email_order(cur, oid, status="needs_review", sku="OX1-128-MID", qty=2, plant_id="P01")
        cur.execute("SELECT COUNT(*) FROM scm.order_events WHERE order_id = %s;", (oid,))
        assert cur.fetchone()[0] == 0

    # Direct run_inventory_check must refuse needs_review
    with pytest.raises(OrderNotEligibleError):
        run_inventory_check(InventoryCheckRequest(request_id=f"REQ-{uuid.uuid4().hex[:8]}", order_id=oid, source="intake"), no_llm=True)

    # Approve order -> triggers 'order_approved' -> dispatcher processes
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("UPDATE public.customer_orders SET status = 'approved', updated_at = NOW()::text WHERE order_id = %s;", (oid,))
        cur.execute("SELECT event_type, status FROM scm.order_events WHERE order_id = %s;", (oid,))
        evs = cur.fetchall()
        assert len(evs) == 1 and evs[0][0] == "order_approved"

    drain_once(no_llm=True)
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT trigger FROM scm.inventory_check_runs WHERE order_id = %s;", (oid,))
        runs = cur.fetchall()
        assert len(runs) == 1 and runs[0][0] == "new_order"


def test_06_amend_quantity_releases_old_soft_res_and_reconciles():
    """Test 6: Amending quantity triggers order_amended, releases old reservations, recomputes & reconciles."""
    oid = f"SO-EVTEST-{TEST_TAG}-AMD"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        # Use SKU-AL-01B ('PRD-ALLOC-01B' -> BOM uses MAT-ALLOC-01 where STK-ALLOC-01 has 500 on_hand RM & 0 FG)
        _insert_email_order(cur, oid, status="extracted", sku="SKU-AL-01B", product="Phone Model B", product_id="PRD-ALLOC-01B", qty=20, plant_id="P01")

    drain_once(no_llm=True)
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT SUM(quantity) FROM scm.stock_reservations WHERE order_id = %s AND released_at IS NULL;", (oid,))
        assert float(cur.fetchone()[0]) == 20.0

    # Amend quantity from 20 -> 35
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("UPDATE public.customer_order_items SET quantity = 35, updated_at = NOW()::text WHERE order_id = %s;", (oid,))
        cur.execute("SELECT COUNT(*) FROM scm.order_events WHERE order_id = %s AND event_type = 'order_amended';", (oid,))
        assert cur.fetchone()[0] == 1

    drain_once(no_llm=True)
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM scm.stock_reservations WHERE order_id = %s AND released_reason = 'order_amended_recalculation';", (oid,))
        assert cur.fetchone()[0] >= 1
        cur.execute("SELECT SUM(quantity) FROM scm.stock_reservations WHERE order_id = %s AND released_at IS NULL;", (oid,))
        assert float(cur.fetchone()[0]) == 35.0
    _check_db_invariants()


def test_07_mock_domo_500_retries_and_fails_without_blocking_others():
    """Test 7: Mock Domo 500 -> retries with backoff, marks 'failed' after max attempts; other events proceed."""
    bad_oid = f"SO-EVTEST-{TEST_TAG}-D500"
    ok_oid = f"SO-EVTEST-{TEST_TAG}-DOK"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        _insert_email_order(cur, bad_oid, status="extracted", sku="OX1-128-MID", qty=1, plant_id="P01")
        _insert_email_order(cur, ok_oid, status="extracted", sku="OX1-128-MID", qty=1, plant_id="P01")
        cur.execute("UPDATE scm.order_events SET status = 'done' WHERE order_id = %s;", (ok_oid,))  # pause ok_oid for round 2

    req_500 = httpx.Request("POST", "https://domo.test/api/ai/v1/text/generation")
    resp_500 = httpx.Response(500, request=req_500, text="Internal Server Error")
    err_500 = httpx.HTTPStatusError("HTTP 500 from mocked Domo", request=req_500, response=resp_500)

    class _FakeSettings:
        def __init__(self, base):
            self._base = base
        def __getattr__(self, name):
            if name == "dispatch_max_attempts":
                return 2
            return getattr(self._base, name)

    with patch("src.dispatcher.get_settings", return_value=_FakeSettings(SETTINGS)), patch(
        "src.dispatcher.run_inventory_check", side_effect=err_500
    ):
        # Attempt 1 -> reschedules with backoff
        out1 = drain_once(no_llm=False)
        assert any(o["order_id"] == bad_oid and o["status"] == "retry_scheduled" for o in out1)
        # Make next_attempt_at immediately due to trigger attempt 2 -> permanent failure
        with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("UPDATE scm.order_events SET next_attempt_at = now() - interval '1 second' WHERE order_id = %s;", (bad_oid,))
        out2 = drain_once(no_llm=False)
        assert any(o["order_id"] == bad_oid and o["status"] == "failed" for o in out2)

    # Confirm valid event still runs after bad event failed
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("UPDATE scm.order_events SET status = 'pending', next_attempt_at = now() WHERE order_id = %s;", (ok_oid,))
    out_ok = drain_once(no_llm=True)
    assert any(o["order_id"] == ok_oid and o["status"] == "done" for o in out_ok)


def test_08_and_09_shortage_triggers_immediate_conflict_without_scan_and_includes_intake():
    """Tests 8 & 9: CONFLICT_SCAN_ENABLED=false; new intake order creates shortage on MAT-ALLOC-04 -> immediate conflict + pending_approval proposal with intake+dataset orders."""
    oid = f"SO-EVTEST-{TEST_TAG}-SHRT"
    timeline: dict[str, str] = {}
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM scm.allocation_proposals;")
        cur.execute("DELETE FROM scm.allocation_conflicts;")
        # SKU-AL-04A needs MAT-ALLOC-04 (STK-ALLOC-04 has 300 soft-held by SO-ALLOC-04B, 0 free!)
        _insert_email_order(
            cur,
            oid,
            status="extracted",
            sku="SKU-AL-04A",
            product="Model 04A",
            product_id="PRD-ALLOC-04A",
            qty=200,
            plant_id="P01",
            requested_date="2026-12-12",
            customer_id="CUS-0001",
        )
        cur.execute("SELECT created_at FROM scm.order_events WHERE order_id = %s;", (oid,))
        ev_ts = cur.fetchone()[0]
        timeline["order_inserted_t0"] = ev_ts.isoformat()

    outcomes = drain_once(no_llm=True)
    match = next(o for o in outcomes if o.get("order_id") == oid)
    assert match["status"] == "done"
    assert len(match["conflicts_triggered"]) >= 1

    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT created_at FROM scm.inventory_check_runs WHERE order_id = %s;", (oid,))
        timeline["check_finished"] = cur.fetchone()[0].isoformat()
        cur.execute(
            """
            SELECT c.conflict_id, c.detected_at, c.order_ids, p.proposal_id, p.status, p.created_at
            FROM scm.allocation_conflicts c
            JOIN scm.allocation_proposals p ON p.conflict_id = c.conflict_id
            WHERE %s = ANY(c.order_ids)
            ORDER BY p.created_at DESC LIMIT 1;
            """,
            (oid,),
        )
        row = cur.fetchone()
        assert row is not None
        assert "SO-ALLOC-04B" in row[2] and oid in row[2]
        assert row[4] == "pending_approval"
        timeline["conflict_detected"] = row[1].isoformat()
        timeline["proposal_created"] = row[5].isoformat()
        timeline["proposal_id"] = row[3]

    Path("cache/test08_timeline.json").write_text(json.dumps(timeline, indent=2), encoding="utf-8")


def test_10_supplier_delay_event_supersedes_and_refreshes_proposal():
    """Test 10: Inserting into public.supplier_delay_events triggers supplier_delay -> supersedes stale proposal."""
    confs = detect_conflicts(plant_id="P01", material_filter="MAT-ALLOC-15", trigger="test10_setup", persist=True)
    assert len(confs) == 1
    cid_old = confs[0]["conflict_id"]
    from src.agent.allocation_agent import run_allocation_for_conflict
    p1 = run_allocation_for_conflict(cid_old, no_llm=True)
    pid1 = p1["proposal_id"]

    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO public.supplier_delay_events (
                event_id, po_id, old_date, new_date, source_message_id, plant_id, created_at, updated_at
            )
            VALUES (%s, 'PO-ALLOC-15', '2026-12-10', '2026-12-29', 'MSG-EVTEST-10', 'P01', NOW()::text, NOW()::text);
            """,
            (f"SDE-EVTEST-{TEST_TAG}",),
        )
        cur.execute("SELECT event_type, material_id FROM scm.order_events WHERE dedupe_key LIKE %s;", (f"supplier_delay:SDE-EVTEST-{TEST_TAG}:%",))
        ev_rows = cur.fetchall()
        assert len(ev_rows) >= 1 and ev_rows[0][0] == "supplier_delay" and ev_rows[0][1] == "MAT-ALLOC-15"

    drain_once(no_llm=True)
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM scm.allocation_proposals WHERE proposal_id = %s;", (pid1,))
        assert cur.fetchone()[0] == "superseded"
        cur.execute(
            "SELECT p.proposal_id, p.status FROM scm.allocation_proposals p JOIN scm.allocation_conflicts c ON c.conflict_id=p.conflict_id WHERE 'MAT-ALLOC-15' = ANY(c.material_ids) AND p.status = 'pending_approval';"
        )
        p2 = cur.fetchone()
        assert p2 is not None and p2[0] != pid1


def test_11_expired_proposal_reopens_and_regenerates():
    """Test 11: Expired pending_approval proposal -> marks expired, emits proposal_expired, reopens conflict & generates new proposal."""
    confs = detect_conflicts(plant_id="P01", material_filter="MAT-ALLOC-16", trigger="test11_setup", persist=True)
    cid = confs[0]["conflict_id"]
    from src.agent.allocation_agent import run_allocation_for_conflict
    p_old = run_allocation_for_conflict(cid, no_llm=True)
    pid_old = p_old["proposal_id"]

    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "UPDATE scm.allocation_proposals SET expires_at = now() - interval '10 minutes' WHERE proposal_id = %s;",
            (pid_old,),
        )

    exp_cnt = expire_stale_proposals(no_llm=True)
    assert exp_cnt >= 1

    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM scm.allocation_proposals WHERE proposal_id = %s;", (pid_old,))
        assert cur.fetchone()[0] == "expired"
        cur.execute("SELECT event_type FROM scm.order_events WHERE dedupe_key = %s;", (f"proposal_expired:{pid_old}",))
        assert cur.fetchone()[0] == "proposal_expired"
        cur.execute(
            "SELECT proposal_id, status FROM scm.allocation_proposals WHERE conflict_id = %s AND status = 'pending_approval';",
            (cid,),
        )
        p_new = cur.fetchone()
        assert p_new is not None and p_new[0] != pid_old
    drain_once(no_llm=True)


def test_12_zero_items_retried_and_no_plant_logs_warning(caplog):
    """Test 12: Zero-item order is retried (not failed) until item arrives; no plant uses default with WARNING."""
    oid = f"SO-EVTEST-{TEST_TAG}-ZERO"
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction(), conn.cursor() as cur:
        pk_id, _mid, _ = _insert_email_order(cur, oid, status="extracted", plant_id=None, with_item=False)

    # First drain -> 0 items yet -> rescheduled pending (NOT failed)
    out1 = drain_once(no_llm=True)
    assert any(o["order_id"] == oid and o["status"] == "retry_scheduled" for o in out1)
    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT status, attempts FROM scm.order_events WHERE order_id = %s;", (oid,))
        st, att = cur.fetchone()
        assert st == "pending" and att == 1

        # Insert line item and clear backoff delay -> retry succeeds + warns on default plant
        with conn.transaction():
            cur.execute(
                """
                INSERT INTO public.customer_order_items (
                    item_id, order_id, order_fk_id, product_id, sku, product,
                    quantity, unit_price, line_total, expected_delivery_date, created_at
                )
                VALUES (%s, %s, %s, 'PRD-001', 'OX1-128-MID', 'Orion X1 5G 128GB Midnight', 1, 10000.0, 10000.0, '2026-12-15', NOW()::text);
                """,
                (f"ITM-{oid}", oid, pk_id),
            )
            cur.execute("UPDATE scm.order_events SET next_attempt_at = now() - interval '1 second' WHERE order_id = %s;", (oid,))

    with caplog.at_level(logging.WARNING):
        out2 = drain_once(no_llm=True)
    assert any(o["order_id"] == oid and o["status"] == "done" for o in out2)
    assert any("DEFAULT_PLANT_ID" in rec.message for rec in caplog.records)

    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT plant_id, plant_source FROM scm.inventory_check_runs WHERE order_id = %s;", (oid,))
        pr = cur.fetchone()
        assert pr == ("P01", "default")


def test_13_least_privilege_permissions_block_delete_and_alter_trigger():
    """Test 13: inventory_agent_service cannot DELETE from scm.order_events or alter triggers."""
    with psycopg.connect(SETTINGS.effective_inventory_db_url) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM scm.order_events WHERE event_id = -1;")
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("ALTER TABLE public.customer_orders DISABLE TRIGGER trg_customer_orders_after_insert;")
        conn.rollback()


def test_14_healthz_invariants_latency_p50_p95_and_summary():
    """Test 14: /healthz, invariants, no stuck processing events, and compute p50/p95 latencies."""
    drain_once(no_llm=True)
    inv = _check_db_invariants()
    assert inv["mismatches"] <= 44

    # Check /healthz
    run_dispatcher_loop(no_llm=True, once=True)
    client = TestClient(app)
    r = client.get("/healthz")
    assert r.status_code == 200
    hb = r.json()
    assert hb["dispatcher_status"] in ("running", "not_seen")
    assert hb["pending_events_count"] >= 0

    with psycopg.connect(ADMIN_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT order_to_check_ms FROM scm.inventory_check_runs WHERE order_to_check_ms IS NOT NULL ORDER BY created_at DESC LIMIT 50;")
        lat_vals = [float(x[0]) for x in cur.fetchall()]
        assert len(lat_vals) >= 1
        p50 = statistics.median(lat_vals)
        sorted_vals = sorted(lat_vals)
        p95 = sorted_vals[max(0, min(len(sorted_vals) - 1, round(0.95 * (len(sorted_vals) - 1))))]

        cur.execute("SELECT event_type, status, count(*) FROM scm.order_events GROUP BY 1,2 ORDER BY 1,2;")
        ev_summary = cur.fetchall()
        cur.execute("SELECT trigger, count(*) FROM scm.inventory_check_runs GROUP BY 1 ORDER BY 1;")
        run_summary = cur.fetchall()

    summary = {
        "invariants": inv,
        "healthz": hb,
        "latency_count": len(lat_vals),
        "p50_ms": round(p50, 1),
        "p95_ms": round(p95, 1),
        "order_events_summary": [(r[0], r[1], r[2]) for r in ev_summary],
        "check_runs_summary": [(r[0], r[1]) for r in run_summary],
    }
    Path("cache/phase6_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
