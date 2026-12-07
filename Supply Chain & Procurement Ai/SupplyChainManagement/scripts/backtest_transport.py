"""Walk-forward backtest of historical transport transit times over the trailing 6 months."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.transport.stats_model import estimate_transport_duration, load_shipment_observations
from src.engine.inventory_engine import current_plant_date
from src.mcp_servers.inventory_server import get_inv_connection


def _metrics_bucket(rows: list[dict[str, float]]) -> dict[str, float | int]:
    if not rows:
        return {"n": 0, "mae_p50": 0.0, "bias_p50": 0.0, "mae_p80": 0.0, "bias_p80": 0.0, "p80_coverage": 0.0}
    n = len(rows)
    return {
        "n": n,
        "mae_p50": round(sum(abs(r["p50"] - r["actual"]) for r in rows) / n, 3),
        "bias_p50": round(sum(r["p50"] - r["actual"] for r in rows) / n, 3),
        "mae_p80": round(sum(abs(r["p80"] - r["actual"]) for r in rows) / n, 3),
        "bias_p80": round(sum(r["p80"] - r["actual"] for r in rows) / n, 3),
        "p80_coverage": round(sum(1 for r in rows if r["actual"] <= r["p80"]) / n, 4),
        "b1_global_mean_mae": round(sum(abs(r["b1"] - r["actual"]) for r in rows) / n, 3),
        "b1_global_mean_bias": round(sum(r["b1"] - r["actual"] for r in rows) / n, 3),
        "b2_carrier_mean_mae": round(sum(abs(r["b2"] - r["actual"]) for r in rows) / n, 3),
        "b2_carrier_mean_bias": round(sum(r["b2"] - r["actual"] for r in rows) / n, 3),
    }


def run_transport_backtest(as_of_date: date | None = None, window_days: int = 180) -> dict:
    eval_end = as_of_date or current_plant_date("P01")
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION READ ONLY;")
        all_obs = load_shipment_observations(cur, eval_end, history_months=18)

    if not all_obs:
        return {"error": "No delivered shipment observations found."}

    latest_del = max(o.delivered_date for o in all_obs)
    window_start = latest_del - timedelta(days=window_days)
    eval_obs = sorted([o for o in all_obs if o.dispatch_date >= window_start], key=lambda x: x.dispatch_date)

    scored: list[dict] = []
    by_conf: dict[str, list[dict]] = defaultdict(list)
    by_bucket: dict[str, list[dict]] = defaultdict(list)

    for ob in eval_obs:
        cutoff = ob.dispatch_date - timedelta(days=1)
        prior_obs = [o for o in all_obs if o.delivered_date <= cutoff]
        est = estimate_transport_duration(
            prior_obs,
            origin_plant=ob.origin_plant,
            dest_city=ob.dest_city,
            mode=ob.mode,
            as_of_date=cutoff,
            min_samples=5,
            destination_known=bool(ob.dest_city),
        )
        all_prior = [o.transit_days for o in prior_obs]
        car_prior = [o.transit_days for o in prior_obs if o.carrier_id == ob.carrier_id]
        b1_global = (sum(all_prior) / len(all_prior)) if all_prior else 3.0
        b2_carrier = (sum(car_prior) / len(car_prior)) if car_prior else b1_global

        rec = {
            "actual": ob.transit_days,
            "p50": est["transit_p50"],
            "p80": est["transit_p80"],
            "b1": b1_global,
            "b2": b2_carrier,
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
        if m["n"] > 0 and m["mae_p50"] > m["b1_global_mean_mae"]:
            worse_notes.append(f"{lbl}: model MAE_P50={m['mae_p50']} > global_mean MAE={m['b1_global_mean_mae']} (n={m['n']})")
        if m["n"] > 0 and m["mae_p50"] > m["b2_carrier_mean_mae"]:
            worse_notes.append(f"{lbl}: model MAE_P50={m['mae_p50']} > carrier_mean MAE={m['b2_carrier_mean_mae']} (n={m['n']})")

    return {
        "window": f"{window_start.isoformat()} .. {latest_del.isoformat()}",
        "total_eval_rows": len(scored),
        "overall": overall,
        "by_confidence": {k: _metrics_bucket(v) for k, v in sorted(by_conf.items())},
        "by_sample_bucket": {k: _metrics_bucket(v) for k, v in by_bucket.items()},
        "where_worse_than_baseline": worse_notes,
    }


if __name__ == "__main__":
    print(json.dumps(run_transport_backtest(), indent=2))
