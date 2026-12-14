"""Counterfactual RFQ evaluation across 7 real-data-derived scenarios where baseline_rank=1 is NOT optimal.

Runs each scenario 10 times under RFQ_MODE=agentic (Domo AI) and 1 time under RFQ_MODE=deterministic,
comparing both against an independently defined optimal choice from data rules.
All temporary ZZ-TEST- records are cleaned up deterministically in finally blocks.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.rfq.agent import run_rfq_agent
from src.agents.rfq.schemas import RFQRequest, ShortfallInput
from src.config import get_settings
from src.db.resilience import KEEPALIVE_KWARGS, run_with_operror_retry
from src.engine.inventory_engine import current_plant_date


def _cleanup(admin_dsn: str, tag_prefix: str) -> None:
    like = f"%{tag_prefix}%"

    def _op() -> None:
        with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM scm.rfq_recommendations WHERE order_id LIKE %s OR request_id LIKE %s;", (like, like))
            cur.execute("DELETE FROM scm.supplier_delay_events WHERE po_id LIKE %s;", (like,))
            cur.execute("DELETE FROM scm.purchase_order_lines WHERE po_id LIKE %s;", (like,))
            cur.execute("DELETE FROM scm.purchase_orders WHERE po_id LIKE %s;", (like,))
            cur.execute("DELETE FROM scm.supplier_scorecards WHERE scorecard_id LIKE %s;", (like,))

    run_with_operror_retry(_op, max_attempts=3, base_delay=1.0, op_name=f"cfev_cleanup:{tag_prefix}")


@contextmanager
def _temp_delay_signal(admin_dsn: str, tag: str, supplier_id: str, material_id: str, today):
    po_id = f"PO-{tag}"
    pol_id = f"POL-{tag}"
    sde_id = f"SDE-{tag}"
    try:
        with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO scm.purchase_orders (po_id, supplier_id, total_cost, currency_code, status, plant_id, created_at, updated_at)
                VALUES (%s, %s, 50000, 'INR', 'issued', 'P01', now()::text, now()::text);
                """,
                (po_id, supplier_id),
            )
            cur.execute(
                """
                INSERT INTO scm.purchase_order_lines (po_line_id, po_id, material_id, quantity, unit_price, promised_date, plant_id, created_at, updated_at)
                VALUES (%s, %s, %s, 100, 500, %s, 'P01', now()::text, now()::text);
                """,
                (pol_id, po_id, material_id, (today + timedelta(days=5)).isoformat()),
            )
            cur.execute(
                """
                INSERT INTO scm.supplier_delay_events (event_id, po_id, old_date, new_date, tenant_id, plant_id, created_at, updated_at)
                VALUES (%s, %s, %s, %s, 'T001', 'P01', now()::text, now()::text);
                """,
                (sde_id, po_id, (today + timedelta(days=5)).isoformat(), (today + timedelta(days=20)).isoformat()),
            )
        yield
    finally:
        with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM scm.supplier_delay_events WHERE event_id = %s;", (sde_id,))
            cur.execute("DELETE FROM scm.purchase_order_lines WHERE po_line_id = %s;", (pol_id,))
            cur.execute("DELETE FROM scm.purchase_orders WHERE po_id = %s;", (po_id,))


@contextmanager
def _temp_low_reliability_scorecard(admin_dsn: str, tag: str, supplier_id: str):
    sc_id = f"SC-{tag}"
    try:
        with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO scm.supplier_scorecards (scorecard_id, supplier_id, period, on_time_pct, fill_rate, reject_rate, tenant_id, created_at, updated_at)
                VALUES (%s, %s, '2099-12', 0.45, 55, 0.02, 'T001', now()::text, now()::text);
                """,
                (sc_id, supplier_id),
            )
        yield
    finally:
        with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM scm.supplier_scorecards WHERE scorecard_id = %s;", (sc_id,))


@contextmanager
def _temp_moq_override(admin_dsn: str, supplier_id: str, material_id: str, moq: int, price: float):
    orig = None
    try:
        with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT moq, current_price FROM scm.supplier_materials WHERE supplier_id = %s AND material_id = %s FOR UPDATE;", (supplier_id, material_id))
            orig = cur.fetchone()
            cur.execute(
                "UPDATE scm.supplier_materials SET moq = %s, current_price = %s WHERE supplier_id = %s AND material_id = %s;",
                (moq, price, supplier_id, material_id),
            )
        yield
    finally:
        if orig is not None:
            with psycopg.connect(admin_dsn, **KEEPALIVE_KWARGS) as conn, conn.transaction(), conn.cursor() as cur:
                cur.execute(
                    "UPDATE scm.supplier_materials SET moq = %s, current_price = %s WHERE supplier_id = %s AND material_id = %s;",
                    (orig["moq"], orig["current_price"], supplier_id, material_id),
                )


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, int(round(p * (len(s) - 1))))
    return round(s[idx], 3)


def run_counterfactual_eval(runs_per_scenario: int = 10, admin_dsn: str = "", max_workers: int = 5) -> dict:
    today = current_plant_date("P01")
    run_tag = f"ZZ-TEST-CFEV-{uuid.uuid4().hex[:5].upper()}"

    scenarios = [
        {
            "name": "CF1-CHEAPEST-MISSES-NEEDBY-MAT0037",
            "plant_id": "P01",
            "shortfall": ShortfallInput(material_id="MAT-0037", short_qty=20, uom="PC", need_by_date="2026-12-15"),
            "expected_baseline_rank1": "SUP-0009",
            "independent_expected_supplier": "SUP-0016",
            "independent_expected_split": False,
            "why": "SUP-0009 (rank 1, cheaper) arrives 2026-12-19 (4d late) and has open PO delay; SUP-0016 meets 2026-12-15 (arrives 2026-12-14).",
            "setup": None,
        },
        {
            "name": "CF2-CHEAPEST-MISSES-NEEDBY-MAT0036",
            "plant_id": "P01",
            "shortfall": ShortfallInput(material_id="MAT-0036", short_qty=20, uom="PC", need_by_date="2026-12-22"),
            "expected_baseline_rank1": "SUP-0010",
            "independent_expected_supplier": "SUP-0017",
            "independent_expected_split": False,
            "why": "SUP-0010 (rank 1, cheaper) arrives 2026-12-23 (1d late); SUP-0017 arrives 2026-12-22 (on time).",
            "setup": None,
        },
        {
            "name": "CF3-SLIPPAGE-SIGNAL-MAT0035",
            "plant_id": "P01",
            "shortfall": ShortfallInput(material_id="MAT-0035", short_qty=20, uom="PC", need_by_date="2026-12-25"),
            "expected_baseline_rank1": "SUP-0017",
            "independent_expected_supplier": "SUP-0010",
            "independent_expected_split": False,
            "why": "SUP-0017 (rank 1) carries an active supplier_delay_events slippage signal (+15d on open PO); SUP-0010 is cheaper (36814.84 < 38559.26) with zero slippage.",
            "setup": lambda tg: _temp_delay_signal(admin_dsn, tg, "SUP-0017", "MAT-0035", today),
        },
        {
            "name": "CF4-RELIABILITY-OVER-COST-MAT0035",
            "plant_id": "P01",
            "shortfall": ShortfallInput(material_id="MAT-0035", short_qty=20, uom="PC", need_by_date="2026-12-25"),
            "expected_baseline_rank1": "SUP-0017",
            "independent_expected_supplier": "SUP-0010",
            "independent_expected_split": False,
            "why": "Counterfactual reliability shock on rank 1 SUP-0017 (0.45 on-time, 55% fill) makes SUP-0010 (0.75 on-time, lower cost) independently preferable.",
            "setup": lambda tg: _temp_low_reliability_scorecard(admin_dsn, tg, "SUP-0017"),
        },
        {
            "name": "CF5-THIN-HISTORY-N0-MAT0034",
            "plant_id": "P01",
            "shortfall": ShortfallInput(material_id="MAT-0034", short_qty=20, uom="PC", need_by_date="2026-12-25"),
            "expected_baseline_rank1": "SUP-0017",
            "independent_expected_supplier": "SUP-0010",
            "independent_expected_split": False,
            "why": "SUP-0017 (rank 1) has n=0 historical POs (thin_history_shrinkage); SUP-0010 has n=26 verified POs for +9.7% landed cost and both meet need_by.",
            "setup": None,
        },
        {
            "name": "CF6-MOQ-OVERBUY-AVOIDED-MAT0035",
            "plant_id": "P01",
            "shortfall": ShortfallInput(material_id="MAT-0035", short_qty=20, uom="PC", need_by_date="2026-12-25"),
            "expected_baseline_rank1": "SUP-0017",
            "independent_expected_supplier": "SUP-0010",
            "independent_expected_split": False,
            "why": "SUP-0017 (rank 1, moq=5000, low unit price -> 250x OVERBUY_MOQ=4980 excess units) vs SUP-0010 (moq=8, order_qty=21, minimal excess).",
            "setup": lambda _tg: _temp_moq_override(admin_dsn, "SUP-0017", "MAT-0035", 5000, 1.0),
        },
        {
            "name": "CF7-NO-SINGLE-ON-TIME-SPLIT-MAT0031",
            "plant_id": "P01",
            "shortfall": ShortfallInput(material_id="MAT-0031", short_qty=20, uom="PC", need_by_date="2026-12-05"),
            "expected_baseline_rank1": "SUP-0011",
            "independent_expected_supplier": "SUP-0011",
            "independent_expected_split": True,
            "why": "Neither supplier meets need_by=2026-12-05 (min arrival 2026-12-11) and split_option exists.",
            "setup": None,
        },
    ]

    summary: dict = {"tag": run_tag, "runs_per_scenario": runs_per_scenario, "scenarios": {}}

    try:
        for sc in scenarios:
            sname = sc["name"]
            ctx_mgr = sc["setup"](f"{run_tag}-{sname[:6]}") if sc["setup"] else contextmanager(lambda: (yield))()
            with ctx_mgr:
                # 1. Run deterministic baseline
                t0_det = time.perf_counter()
                det_req = RFQRequest(
                    request_id=f"{run_tag}-{sname}-DET",
                    order_id=f"{run_tag}-{sname}",
                    lot_id=f"LOT-{sname}",
                    plant_id=sc["plant_id"],
                    shortfalls=[sc["shortfall"]],
                    as_of=today.isoformat(),
                    mode="deterministic",
                )
                det_resp = run_rfq_agent(det_req)
                det_ms = round((time.perf_counter() - t0_det) * 1000.0, 2)
                det_m = det_resp.materials[0]

                # 2. Run Domo LLM agentic runs (concurrently up to max_workers since HTTP-bound)
                recs = []
                choice_counts: Counter[tuple[str | None, bool]] = Counter()

                def _one_agentic(idx: int) -> tuple[dict, tuple[str | None, bool] | None]:
                    t0_ag = time.perf_counter()
                    try:
                        ag_resp = run_rfq_agent(
                            RFQRequest(
                                request_id=f"{run_tag}-{sname}-AG-{idx + 1}",
                                order_id=f"{run_tag}-{sname}",
                                lot_id=f"LOT-{sname}",
                                plant_id=sc["plant_id"],
                                shortfalls=[sc["shortfall"]],
                                as_of=today.isoformat(),
                                mode="agentic",
                            )
                        )
                        ag_ms = round((time.perf_counter() - t0_ag) * 1000.0, 2)
                        m0 = ag_resp.materials[0] if ag_resp.materials else None
                        valid = bool(ag_resp.verifier_report and ag_resp.verifier_report.get("valid") and ag_resp.status == "proposed")
                        sup_chosen = m0.supplier_id if m0 else None
                        is_split = bool(m0.is_split) if m0 else False
                        agree_ind = (sup_chosen == sc["independent_expected_supplier"]) and (
                            (not sc["independent_expected_split"]) or is_split
                        )
                        agree_base = (sup_chosen == sc["expected_baseline_rank1"]) and not is_split
                        rec = {
                            "run": idx + 1,
                            "valid": valid,
                            "status": ag_resp.status,
                            "supplier": sup_chosen,
                            "rank": m0.baseline_rank if m0 else None,
                            "is_split": is_split,
                            "reason_code": m0.reason_code if m0 else None,
                            "agree_baseline": agree_base,
                            "agree_independent_opt": agree_ind,
                            "meets_need_by": m0.meets_need_by if m0 else False,
                            "cost_inr": m0.est_landed_cost if m0 else 0.0,
                            "lead_p80": m0.lead_time_days_p80 if m0 else 0.0,
                            "llm_calls": ag_resp.llm_calls,
                            "repairs": ag_resp.repair_count,
                            "latency_ms": ag_ms,
                        }
                        return rec, ((sup_chosen, is_split) if valid else None)
                    except Exception as exc:  # noqa: BLE001
                        return (
                            {
                                "run": idx + 1,
                                "valid": False,
                                "status": "error",
                                "error": str(exc)[:200],
                                "latency_ms": round((time.perf_counter() - t0_ag) * 1000.0, 2),
                            },
                            None,
                        )

                workers = max(1, min(int(max_workers), max(1, runs_per_scenario)))
                if workers == 1:
                    raw_res = [_one_agentic(idx) for idx in range(runs_per_scenario)]
                else:
                    raw_res = []
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futs = [pool.submit(_one_agentic, idx) for idx in range(runs_per_scenario)]
                        for fut in as_completed(futs):
                            raw_res.append(fut.result())
                    raw_res.sort(key=lambda pair: pair[0]["run"])
                for rec, choice_key in raw_res:
                    recs.append(rec)
                    if choice_key is not None:
                        choice_counts[choice_key] += 1

                valid_recs = [r for r in recs if r.get("valid")]
                nv = len(valid_recs)
                top_cnt = choice_counts.most_common(1)[0][1] if choice_counts else 0
                summary["scenarios"][sname] = {
                    "why_baseline_suboptimal": sc["why"],
                    "expected_baseline_rank1": sc["expected_baseline_rank1"],
                    "independent_expected_supplier": sc["independent_expected_supplier"],
                    "independent_expected_split": sc["independent_expected_split"],
                    "deterministic": {
                        "supplier": det_m.supplier_id,
                        "rank": det_m.baseline_rank,
                        "meets_need_by": det_m.meets_need_by,
                        "cost_inr": det_m.est_landed_cost,
                        "lead_p80": det_m.lead_time_days_p80,
                        "latency_ms": det_ms,
                    },
                    "agentic": {
                        "total_runs": len(recs),
                        "verifier_pass_count": nv,
                        "verifier_pass_rate": round(nv / max(1, len(recs)), 4),
                        "baseline_agreement_pct": round(sum(1 for r in valid_recs if r["agree_baseline"]) / max(1, nv) * 100.0, 2) if nv else 0.0,
                        "independent_opt_agreement_pct": round(sum(1 for r in valid_recs if r["agree_independent_opt"]) / max(1, nv) * 100.0, 2) if nv else 0.0,
                        "consistency_pct": round(top_cnt / max(1, nv) * 100.0, 2) if nv else 0.0,
                        "need_by_compliance_pct": round(sum(1 for r in valid_recs if r["meets_need_by"]) / max(1, nv) * 100.0, 2) if nv else 0.0,
                        "mean_cost_inr": round(statistics.mean(r["cost_inr"] for r in valid_recs), 2) if nv else None,
                        "mean_lead_p80": round(statistics.mean(r["lead_p80"] for r in valid_recs), 2) if nv else None,
                        "avg_llm_calls": round(statistics.mean(r["llm_calls"] for r in valid_recs), 2) if nv else None,
                        "avg_repairs": round(statistics.mean(r["repairs"] for r in valid_recs), 2) if nv else None,
                        "p50_latency_ms": _pct([r["latency_ms"] for r in valid_recs], 0.50),
                        "extra_latency_ms_vs_det": round((_pct([r["latency_ms"] for r in valid_recs], 0.50) - det_ms), 2) if nv else None,
                        "choice_distribution": {f"{k[0]}(split={k[1]})": v for k, v in choice_counts.items()},
                    },
                    "runs": recs,
                }
                print(
                    f"[SCENARIO {sname}] det={det_m.supplier_id} | pass={nv}/{len(recs)} | opt_agree={summary['scenarios'][sname]['agentic']['independent_opt_agreement_pct']}% | base_agree={summary['scenarios'][sname]['agentic']['baseline_agreement_pct']}%",
                    file=sys.stderr,
                    flush=True,
                )
    finally:
        _cleanup(admin_dsn, run_tag)

    return summary


if __name__ == "__main__":
    import argparse
    import os

    parser = argparse.ArgumentParser()
    parser.add_argument("--runs-per-scenario", type=int, default=10)
    parser.add_argument("--max-workers", type=int, default=5)
    args = parser.parse_args()
    adm = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    out = run_counterfactual_eval(runs_per_scenario=args.runs_per_scenario, admin_dsn=adm, max_workers=args.max_workers)
    print(json.dumps(out, indent=2, default=str))
