"""Walk-forward backtest of historical supplier lead times over the trailing 6 months."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.rfq.lead_time_model import (
    estimate_supplier_material_lead_time,
    load_po_observations,
    load_procurement_cycle_observations,
)
from src.engine.inventory_engine import current_plant_date
from src.mcp_servers.inventory_server import get_inv_connection


def _metrics_bucket(rows: list[dict[str, float]]) -> dict[str, float | int]:
    if not rows:
        return {"n": 0, "mae_p50": 0.0, "bias_p50": 0.0, "mae_p80": 0.0, "bias_p80": 0.0, "p80_coverage": 0.0, "b1_mae": 0.0, "b2_mae": 0.0}
    n = len(rows)
    return {
        "n": n,
        "mae_p50": round(sum(abs(r["p50"] - r["actual"]) for r in rows) / n, 3),
        "bias_p50": round(sum(r["p50"] - r["actual"] for r in rows) / n, 3),
        "mae_p80": round(sum(abs(r["p80"] - r["actual"]) for r in rows) / n, 3),
        "bias_p80": round(sum(r["p80"] - r["actual"] for r in rows) / n, 3),
        "p80_coverage": round(sum(1 for r in rows if r["actual"] <= r["p80"]) / n, 4),
        "b1_master_mae": round(sum(abs(r["b1"] - r["actual"]) for r in rows) / n, 3),
        "b1_master_bias": round(sum(r["b1"] - r["actual"] for r in rows) / n, 3),
        "b1_master_cov": round(sum(1 for r in rows if r["actual"] <= r["b1"]) / n, 4),
        "b2_sup_mean_mae": round(sum(abs(r["b2"] - r["actual"]) for r in rows) / n, 3),
        "b2_sup_mean_bias": round(sum(r["b2"] - r["actual"] for r in rows) / n, 3),
        "b2_sup_mean_cov": round(sum(1 for r in rows if r["actual"] <= r["b2"]) / n, 4),
    }


def run_lead_time_backtest(as_of_date: date | None = None, window_days: int = 180) -> dict:
    eval_end = as_of_date or current_plant_date("P01")
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION READ ONLY;")
        all_obs = load_po_observations(cur, eval_end, history_months=18)
        cycles = load_procurement_cycle_observations(cur, eval_end, history_months=18)
        cur.execute("SELECT supplier_id, material_id, COALESCE(avg_lead_time, 7)::float AS avg_lt FROM scm.supplier_materials;")
        master_lt = {(str(r["supplier_id"]), str(r["material_id"])): float(r["avg_lt"]) for r in cur.fetchall()}

    if not all_obs:
        return {"error": "No completed PO observations found."}

    latest_arr = max(o.arrival_date for o in all_obs)
    window_start = latest_arr - timedelta(days=window_days)
    eval_obs = sorted([o for o in all_obs if o.order_date >= window_start], key=lambda x: x.order_date)

    scored: list[dict] = []
    by_conf: dict[str, list[dict]] = defaultdict(list)
    by_bucket: dict[str, list[dict]] = defaultdict(list)

    for ob in eval_obs:
        # Strict walk-forward leakage guard: only observations arriving BEFORE this PO was placed
        cutoff = ob.order_date - timedelta(days=1)
        prior_obs = [o for o in all_obs if o.arrival_date <= cutoff]
        prior_cycles = [c for c in cycles if c.po_date <= cutoff]
        m_lt = master_lt.get((ob.supplier_id, ob.material_id), 7.0)

        est = estimate_supplier_material_lead_time(
            prior_obs,
            prior_cycles,
            plant_id=ob.plant_id,
            supplier_id=ob.supplier_id,
            material_id=ob.material_id,
            master_avg_lead_time=m_lt,
            as_of_date=cutoff,
            min_samples=5,
        )
        sup_prior = [o.lead_days for o in prior_obs if o.supplier_id == ob.supplier_id]
        b2_mean = (sum(sup_prior) / len(sup_prior)) if sup_prior else m_lt

        rec = {
            "actual": ob.lead_days,
            "p50": est["lead_p50"],
            "p80": est["lead_p80"],
            "b1": m_lt,
            "b2": b2_mean,
            "conf": est["confidence"],
            "n": est["n"],
        }
        scored.append(rec)
        by_conf[str(est["confidence"])].append(rec)
        n_val = int(est["n"])
        bkt = "n=0" if n_val == 0 else ("n=1-4" if n_val < 5 else ("n=5-14" if n_val < 15 else "n>=15"))
        by_bucket[bkt].append(rec)

    overall = _metrics_bucket(scored)
    worse_notes: list[str] = []
    for lbl, grp in list(by_conf.items()) + list(by_bucket.items()):
        m = _metrics_bucket(grp)
        if m["n"] > 0 and m["mae_p50"] > m["b1_master_mae"]:
            worse_notes.append(f"{lbl}: model MAE_P50={m['mae_p50']} > master_avg MAE={m['b1_master_mae']} (n={m['n']})")
        if m["n"] > 0 and m["mae_p50"] > m["b2_sup_mean_mae"]:
            worse_notes.append(f"{lbl}: model MAE_P50={m['mae_p50']} > sup_mean MAE={m['b2_sup_mean_mae']} (n={m['n']})")

    return {
        "window": f"{window_start.isoformat()} .. {latest_arr.isoformat()}",
        "total_eval_rows": len(scored),
        "overall": overall,
        "by_confidence": {k: _metrics_bucket(v) for k, v in sorted(by_conf.items())},
        "by_sample_bucket": {k: _metrics_bucket(v) for k, v in by_bucket.items()},
        "where_worse_than_baseline": worse_notes,
    }


if __name__ == "__main__":
    print(json.dumps(run_lead_time_backtest(), indent=2))
