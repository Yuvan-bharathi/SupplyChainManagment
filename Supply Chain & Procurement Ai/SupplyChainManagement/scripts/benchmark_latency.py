"""Stage-by-stage and end-to-end latency benchmark (10 runs each: S1, S3, S5, Mixed) + inventory check profiler."""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db.resilience import KEEPALIVE_KWARGS, run_with_operror_retry
from src.engine.inventory_engine import current_plant_date
from src.mcp_servers import inventory_server
from src.orchestrator import consumer, state_machine
from tests.test_downstream_e2e_15 import _cleanup_zz_prefix


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, int(round(p * (len(s) - 1))))
    return round(s[idx], 1)


def _insert_order(admin_dsn: str, oid: str, items: list[tuple[str, str, str, int]], req_date) -> dict:
    msg_id = f"<{oid}@synthetic.invalid>"
    tot = sum(q * 10000 for _, _, _, q in items)
    with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("INSERT INTO public.processed_emails (message_id, sender, subject, received_at, classification) VALUES (%s, 'bench@synthetic.invalid', %s, now(), 'order') ON CONFLICT DO NOTHING;", (msg_id, oid))
        cur.execute(
            """
            INSERT INTO public.customer_orders (
                order_id, customer_id, customer_po_no, po_number, email_message_id,
                client_name, status, requested_date, total_amount, currency, currency_code,
                ship_to, ship_to_address, priority, tenant_id, created_at, updated_at
            )
            VALUES (%s, 'CUS-0001', %s, %s, %s, 'Latency Bench', 'extracted', %s, %s, 'INR', 'INR', 'Chennai, TN', 'Chennai, TN', 'normal', 'T001', now(), now())
            RETURNING id;
            """,
            (oid, oid, oid, msg_id, req_date, tot),
        )
        fk_id = cur.fetchone()["id"]
        for idx, (pid, sku, pname, qty) in enumerate(items, 1):
            cur.execute(
                """
                INSERT INTO public.customer_order_items (
                    item_id, order_id, order_fk_id, product_id, sku, product, quantity, unit_price,
                    line_total, uom, line_status, expected_delivery_date, tenant_id, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, 10000, %s, 'PC', 'open', %s, 'T001', now(), now());
                """,
                (f"ITM-{oid}-{idx}", oid, fk_id, pid, sku, pname, qty, qty * 10000, req_date),
            )
        cur.execute("UPDATE scm.order_events SET status = 'processing', attempts = attempts + 1 WHERE order_id = %s AND event_type = 'order_created' RETURNING *;", (oid,))
        return dict(cur.fetchone())


def run_benchmark(runs_each: int = 10) -> dict:
    admin_dsn = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    if not admin_dsn:
        raise RuntimeError("ADMIN_DATABASE_URL is required.")
    today = current_plant_date("P01")
    tag = f"ZZ-TEST-BENCH-{uuid.uuid4().hex[:5].upper()}"

    profiles = {
        "S1_ONLY": [("PRD-002", "OX1-256-MID", "Orion X1 5G 256GB Midnight", 10)],
        "S3_ONLY": [("PRD-004", "NN5-128-GRA", "Nova N5 5G 128GB Graphite", 10)],
        "S5_ONLY": [("PRD-004", "NN5-128-GRA", "Nova N5 5G 128GB Graphite", 10)],
        "MIXED_S1_S3_S5": [
            ("PRD-002", "OX1-256-MID", "Orion X1 5G 256GB Midnight", 10),
            ("PRD-007", "SS3-064-BLK", "Spark S3 4G 64GB Black", 10),
            ("PRD-004", "NN5-128-GRA", "Nova N5 5G 128GB Graphite", 10),
        ],
    }

    report: dict = {"runs_each": runs_each, "profiles": {}, "inventory_breakdown_ms": {}}

    for pname, items in profiles.items():
        needs_block = pname in ("S5_ONLY", "MIXED_S1_S3_S5")
        orig_blocks: list[tuple[str, object]] = []
        e2e_ms: list[float] = []
        stage_ms: dict[str, list[float]] = {}
        try:
            if needs_block:
                with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                    cur.execute("SELECT stock_id, blocked FROM scm.inventory_stock WHERE material_id = 'MAT-0008' AND plant_id = 'P01' FOR UPDATE;")
                    orig_blocks = [(str(r["stock_id"]), r["blocked"]) for r in cur.fetchall()]
                    cur.execute("UPDATE scm.inventory_stock SET blocked = GREATEST(0, on_hand - allocated - reserved - damaged_rejected - qc_hold) WHERE material_id = 'MAT-0008' AND plant_id = 'P01';")

            for i in range(runs_each):
                oid = f"{tag}-{pname}-{i + 1}"
                try:
                    t0 = time.perf_counter()
                    ev = _insert_order(admin_dsn, oid, items, today + timedelta(days=25))
                    consumer.process_claimed_event(ev, no_llm=True, as_of_date=today)
                    consumer.mark_event_done(int(ev["event_id"]))
                    tot = (time.perf_counter() - t0) * 1000.0
                    e2e_ms.append(tot)
                    det = state_machine.get_orchestration_run_detail(oid)
                    dp_call_sum = 0.0
                    for c in det.get("agent_calls") or []:
                        ag = str(c["agent"])
                        if ag == "transport" and (c.get("request") or {}).get("mode") == "estimate":
                            ag = "transport_estimate"
                        elif ag == "transport":
                            ag = "transport_plan"
                        dur = float(c.get("duration_ms") or 0.0)
                        stage_ms.setdefault(ag, []).append(dur)
                        dp_call_sum += dur
                    stage_ms.setdefault("orchestrator_overhead_plus_dp", []).append(max(0.0, tot - dp_call_sum))
                finally:
                    _cleanup_zz_prefix(oid)
        finally:
            if orig_blocks:
                def _restore_blocks() -> None:
                    with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor() as cur:
                        for sid, blk in orig_blocks:
                            cur.execute("UPDATE scm.inventory_stock SET blocked = %s WHERE stock_id = %s;", (blk, sid))

                run_with_operror_retry(_restore_blocks, max_attempts=3, base_delay=1.0, op_name=f"bench_restore:{pname}")

        report["profiles"][pname] = {
            "e2e_p50_ms": _pct(e2e_ms, 0.50),
            "e2e_p95_ms": _pct(e2e_ms, 0.95),
            "stages_ms": {
                k: {"n": len(v), "p50_ms": _pct(v, 0.50), "p95_ms": _pct(v, 0.95)}
                for k, v in sorted(stage_ms.items())
            },
        }
        print(f"[BENCH {pname}] p50={report['profiles'][pname]['e2e_p50_ms']}ms p95={report['profiles'][pname]['e2e_p95_ms']}ms", file=sys.stderr, flush=True)

    # Profile internal inventory tool calls on 1 fresh mixed order
    prof_oid = f"{tag}-INV-PROF"
    try:
        ev = _insert_order(admin_dsn, prof_oid, profiles["S3_ONLY"], today + timedelta(days=20))
        req_id = f"PROF-{prof_oid}"
        t_a = time.perf_counter()
        inventory_server.preflight_order_eligibility(prof_oid, "intake", force=False)
        t_b = time.perf_counter()
        loaded = inventory_server.load_order_lines(
            prof_oid, source="intake", request_id=req_id, trigger="new_order", as_of=today.isoformat(), enable_ladder=True
        )
        pid = loaded["plan_id"]
        t_c = time.perf_counter()
        inventory_server.check_finished_goods(pid)
        t_d = time.perf_counter()
        inventory_server.check_bom_availability(pid)
        t_e = time.perf_counter()
        inventory_server.reserve_stock(pid)
        t_f = time.perf_counter()
        inventory_server.record_shortfall(pid)
        t_g = time.perf_counter()
        inventory_server.get_inventory_result(pid)
        t_h = time.perf_counter()
        report["inventory_breakdown_ms"] = {
            "preflight_order_eligibility": round((t_b - t_a) * 1000.0, 1),
            "load_order_lines": round((t_c - t_b) * 1000.0, 1),
            "check_finished_goods": round((t_d - t_c) * 1000.0, 1),
            "check_bom_availability": round((t_e - t_d) * 1000.0, 1),
            "reserve_stock": round((t_f - t_e) * 1000.0, 1),
            "record_shortfall": round((t_g - t_f) * 1000.0, 1),
            "get_inventory_result": round((t_h - t_g) * 1000.0, 1),
            "total_inventory_ms": round((t_h - t_a) * 1000.0, 1),
        }
    finally:
        _cleanup_zz_prefix(prof_oid)

    return report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--runs-each", type=int, default=10)
    args = parser.parse_args()
    print(json.dumps(run_benchmark(runs_each=args.runs_each), indent=2, default=str))
