"""Rolled-back RFQ Domo LLM evaluation harness (10 runs per synthetic scenario by default)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.rfq import agent as rfq_agent_mod
from src.agents.rfq.agent import run_rfq_agent
from src.agents.rfq.schemas import RFQRequest, ShortfallInput
from src.config import get_settings
from src.engine.inventory_engine import current_plant_date
from src.mcp_servers import rfq_server


class _NoCloseConn:
    def __init__(self, inner: psycopg.Connection) -> None:
        self._inner = inner

    def __enter__(self) -> _NoCloseConn:
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def transaction(self):
        return self._inner.transaction()

    def cursor(self, **kwargs):
        return self._inner.cursor(**kwargs)


def run_eval(runs_per_scenario: int = 10) -> dict:
    s = get_settings()
    admin_dsn = (os.getenv("ADMIN_DATABASE_URL") or s.database_url or "").strip()
    today = current_plant_date("P01")

    scenarios = [
        {
            "name": "SCEN-A-SINGLE-MAT0031-TIGHT",
            "plant_id": "P01",
            "shortfalls": [
                ShortfallInput(material_id="MAT-0031", short_qty=40, uom="PC", need_by_date=(today + timedelta(days=10)).isoformat()),
            ],
        },
        {
            "name": "SCEN-B-MULTI-MAT0001-MAT0037",
            "plant_id": "P01",
            "shortfalls": [
                ShortfallInput(material_id="MAT-0001", short_qty=10, uom="PC", need_by_date=(today + timedelta(days=18)).isoformat()),
                ShortfallInput(material_id="MAT-0037", short_qty=25, uom="PC", need_by_date=(today + timedelta(days=18)).isoformat()),
            ],
        },
    ]

    report: dict = {"runs_per_scenario": runs_per_scenario, "as_of": today.isoformat(), "scenarios": {}}

    for sc in scenarios:
        sc_name = sc["name"]
        run_records: list[dict] = []
        choice_counter: Counter[tuple[tuple[str, str | None], ...]] = Counter()
        reason_counter: Counter[str] = Counter()

        with psycopg.connect(admin_dsn) as conn:
            @contextmanager
            def _tx():
                yield _NoCloseConn(conn)

            with conn.transaction(force_rollback=True):
                with patch.object(rfq_server, "get_inv_connection", _tx), patch.object(rfq_agent_mod, "get_inv_connection", _tx):
                    base_resp = run_rfq_agent(
                        RFQRequest(
                            request_id=f"RFQ-EVAL-BASE-{sc_name}-{uuid.uuid4().hex[:6]}",
                            order_id=f"SO-EVAL-{sc_name}",
                            lot_id=f"LOT-EVAL-{sc_name}",
                            plant_id=sc["plant_id"],
                            shortfalls=sc["shortfalls"],
                            as_of=today.isoformat(),
                            mode="deterministic",
                        )
                    )
                    base_cost = sum(m.est_landed_cost for m in base_resp.materials)
                    base_lead = sum(m.lead_time_days_p80 for m in base_resp.materials) / max(1, len(base_resp.materials))
                    base_choice = {m.material_id: m.supplier_id for m in base_resp.materials}

                    for idx in range(runs_per_scenario):
                        req_id = f"RFQ-EVAL-{sc_name}-{idx + 1}-{uuid.uuid4().hex[:6]}"
                        try:
                            resp = run_rfq_agent(
                                RFQRequest(
                                    request_id=req_id,
                                    order_id=f"SO-EVAL-{sc_name}-{idx + 1}",
                                    lot_id=f"LOT-EVAL-{sc_name}-{idx + 1}",
                                    plant_id=sc["plant_id"],
                                    shortfalls=sc["shortfalls"],
                                    as_of=today.isoformat(),
                                    mode="agentic",
                                )
                            )
                            valid = bool(resp.verifier_report and resp.verifier_report.get("valid") and resp.status == "proposed")
                            cost = sum(m.est_landed_cost for m in resp.materials)
                            lead = sum(m.lead_time_days_p80 for m in resp.materials) / max(1, len(resp.materials))
                            choice_key = tuple(sorted((m.material_id, m.supplier_id) for m in resp.materials))
                            if valid:
                                choice_counter[choice_key] += 1
                            rank1_agree = all(m.baseline_rank == 1 or m.supplier_id == base_choice.get(m.material_id) for m in resp.materials) if resp.materials else False
                            for m in resp.materials:
                                if m.reason_code:
                                    reason_counter[m.reason_code] += 1
                            run_records.append({
                                "run": idx + 1,
                                "status": resp.status,
                                "verifier_valid": valid,
                                "rank1_agreement": rank1_agree,
                                "choices": [f"{m.material_id}:{m.supplier_id}(r{m.baseline_rank})" for m in resp.materials],
                                "reason_codes": [m.reason_code for m in resp.materials if m.reason_code],
                                "landed_cost_diff_pct": round(((cost - base_cost) / base_cost) * 100.0, 2) if base_cost > 0 else 0.0,
                                "lead_time_diff_days": round(lead - base_lead, 2),
                                "llm_calls": resp.llm_calls,
                                "repair_count": resp.repair_count,
                            })
                        except Exception as exc:
                            run_records.append({
                                "run": idx + 1,
                                "status": "error",
                                "verifier_valid": False,
                                "error": str(exc)[:250],
                            })

        n = len(run_records)
        valid_runs = [r for r in run_records if r.get("verifier_valid")]
        nv = len(valid_runs)
        top_choice_count = choice_counter.most_common(1)[0][1] if choice_counter else 0
        report["scenarios"][sc_name] = {
            "total_runs": n,
            "verifier_pass_count": nv,
            "verifier_pass_rate": round(nv / max(1, n), 4),
            "baseline_rank_agreement_pct": round((sum(1 for r in valid_runs if r.get("rank1_agreement")) / max(1, nv)) * 100.0, 2) if nv else 0.0,
            "supplier_consistency_pct": round((top_choice_count / max(1, nv)) * 100.0, 2) if nv else 0.0,
            "reason_code_counts": dict(reason_counter),
            "mean_landed_cost_diff_pct": round(sum(r["landed_cost_diff_pct"] for r in valid_runs) / max(1, nv), 2) if nv else None,
            "mean_lead_time_diff_days": round(sum(r["lead_time_diff_days"] for r in valid_runs) / max(1, nv), 2) if nv else None,
            "avg_llm_calls": round(sum(r["llm_calls"] for r in valid_runs) / max(1, nv), 2) if nv else None,
            "avg_repairs": round(sum(r["repair_count"] for r in valid_runs) / max(1, nv), 2) if nv else None,
            "baseline": {
                "choices": {m.material_id: {"supplier_id": m.supplier_id, "cost_inr": m.est_landed_cost, "lead_p80": m.lead_time_days_p80} for m in base_resp.materials},
            },
            "runs": run_records,
        }

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run rolled-back Domo RFQ LLM evaluations.")
    parser.add_argument("--runs-per-scenario", type=int, default=10)
    args = parser.parse_args()
    out = run_eval(runs_per_scenario=args.runs_per_scenario)
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
