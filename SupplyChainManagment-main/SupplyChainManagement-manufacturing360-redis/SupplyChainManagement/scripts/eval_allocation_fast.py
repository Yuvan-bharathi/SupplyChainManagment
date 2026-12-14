"""Non-destructive check of the fast allocation advisor against the open conflicts in the database.

Unlike scripts/run_evals_allocation.py, this deletes and saves nothing: every recommendation is verified
with the same 8 hard constraints as a real submit (dry run), then compared with the solver optimum, the best
rule baseline and the proposal the ReAct agent saved earlier. Safe to run against the shared database.

    python scripts/eval_allocation_fast.py [--workers 4] [--out cache/eval_allocation_fast.json]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from psycopg.rows import dict_row  # noqa: E402

from src.agent.allocation_fast import FAST_PROMPT_VERSION, run_fast_allocation  # noqa: E402
from src.config import get_settings  # noqa: E402
from src.mcp_servers.allocation_server import AllocationToolSession  # noqa: E402
from src.mcp_servers.inventory_server import get_inv_connection  # noqa: E402

# Seeded scenarios with a known right answer for the note-reading part.
EXPECTED_SIGNALS = {"MAT-ALLOC-08": {("SO-ALLOC-08A", "line_stop")}, "MAT-ALLOC-09": set(), "MAT-ALLOC-10": set()}
EXPECT_NEEDS_INFO = {"MAT-ALLOC-11"}


def open_conflicts() -> list[dict[str, Any]]:
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT c.conflict_id, c.material_ids,
                   p.proposal_id, p.recommended_option, p.options, p.status AS prior_status, p.duration_ms, p.llm_calls
            FROM scm.allocation_conflicts c
            LEFT JOIN LATERAL (
                SELECT * FROM scm.allocation_proposals x
                WHERE x.conflict_id = c.conflict_id AND x.status IN ('pending_approval', 'needs_information')
                ORDER BY x.created_at DESC LIMIT 1
            ) p ON true
            WHERE c.status IN ('open', 'proposal_ready')
            ORDER BY c.conflict_id;
            """
        )
        return cur.fetchall()


def run_one(row: dict[str, Any]) -> dict[str, Any]:
    s = get_settings()
    session = AllocationToolSession(mode="agent", model_id=s.domo_model_id, prompt_version=FAST_PROMPT_VERSION)
    t0 = time.perf_counter()
    try:
        res = run_fast_allocation(session, row["conflict_id"], dry_run=True)
    except Exception as exc:
        return {"conflict_id": row["conflict_id"], "materials": row["material_ids"], "status": "error", "error": str(exc)}
    rec = res["recommendation"]
    report = res["verifier_report"] or {}
    base = res["baselines"]
    rec_opt = next(o for o in rec["options"] if o["option_id"] == rec["recommended_option"])
    prior_cost = None
    if row.get("options") and row.get("recommended_option"):
        prior = next((o for o in row["options"] if o.get("option_id") == row["recommended_option"]), None)
        prior_cost = float(prior["total_cost"]) if prior and prior.get("total_cost") is not None else None
    return {
        "conflict_id": row["conflict_id"],
        "materials": row["material_ids"],
        "status": res["status"],
        "errors": res["errors"],
        "warnings": report.get("warnings", []),
        "seconds": round(time.perf_counter() - t0, 1),
        "llm_calls": res["llm_calls"],
        "repairs": res["repair_count"],
        "recommended": rec["recommended_option"],
        "recommended_label": rec_opt["label"],
        "recommended_cost": float(rec_opt["total_cost"]),
        "needs_customer_approval": bool(rec_opt["needs_planner_confirmation"]),
        "solver_cost": float(base.get("solver_optimum", {}).get("total_cost", 0)),
        "committable_solver_cost": float(base.get("solver_optimum_committable", {}).get("total_cost", 0)),
        "best_rule_cost": float(base.get("best_baseline_cost", 0)),
        "gap_to_solver_pct": report.get("gap_to_solver_pct"),
        "signals": sorted({(s["order_id"], s["type"]) for s in rec["risk_signals"] if s["confidence"] >= 0.8}),
        "assumptions": rec["assumptions"],
        "rationale": rec["rationale"],
        "react_proposal": {"proposal_id": row.get("proposal_id"), "status": row.get("prior_status"),
                           "recommended_cost": prior_cost, "seconds": round((row.get("duration_ms") or 0) / 1000, 1) or None,
                           "llm_calls": row.get("llm_calls")},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default="cache/eval_allocation_fast.json")
    args = ap.parse_args()

    rows = open_conflicts()
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(run_one, rows))
    wall = time.perf_counter() - t0

    checks: list[str] = []
    for r in results:
        if r["status"] == "error":
            checks.append(f"{r['conflict_id']}: ERROR {r['error']}")
            continue
        mats = set(r["materials"] or [])
        if r["status"] == "failed":
            checks.append(f"{r['conflict_id']}: failed verification {r['errors']}")
        for m, exp in EXPECTED_SIGNALS.items():
            if m in mats and set(map(tuple, r["signals"])) != exp:
                checks.append(f"{r['conflict_id']} ({m}): signals {r['signals']} expected {sorted(exp)}")
        if mats & EXPECT_NEEDS_INFO and r["status"] != "needs_information":
            checks.append(f"{r['conflict_id']}: expected needs_information, got {r['status']}")
        if r["status"] == "pending_approval" and r["recommended_cost"] > r["best_rule_cost"] + 0.01 and not any(
            a in ("risk_signal_used", "substitute_needs_approval_alternative_safer") for a in r["assumptions"]
        ):
            checks.append(f"{r['conflict_id']}: costs more than the best simple rule without a stated reason")

    ok = [r for r in results if r["status"] in ("pending_approval", "needs_information")]
    summary = {
        "prompt_version": FAST_PROMPT_VERSION,
        "conflicts": len(results),
        "verified": len(ok),
        "pending_approval": sum(r["status"] == "pending_approval" for r in results),
        "needs_information": sum(r["status"] == "needs_information" for r in results),
        "failed": len(results) - len(ok),
        "wall_seconds": round(wall, 1),
        "median_seconds_per_conflict": sorted(r.get("seconds", 0) for r in results)[len(results) // 2] if results else None,
        "total_llm_calls": sum(r.get("llm_calls", 0) for r in results),
        "matches_or_beats_solver": sum(1 for r in ok if r["recommended_cost"] <= r["solver_cost"] + 0.01),
        "check_failures": checks,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"summary": summary, "results": results}, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    for r in results:
        print(f"{r['conflict_id']} {r.get('materials')} {r['status']} {r.get('seconds')}s calls={r.get('llm_calls')} "
              f"rec={r.get('recommended')} cost={r.get('recommended_cost')} solver={r.get('solver_cost')} "
              f"rule={r.get('best_rule_cost')} react={(r.get('react_proposal') or {}).get('recommended_cost')}")
    return 0 if not checks else 1


if __name__ == "__main__":
    raise SystemExit(main())
