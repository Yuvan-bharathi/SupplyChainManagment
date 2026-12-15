"""Shared working-day calendar (CAL-STD Mon-Sat), weighted percentiles, and date parameter helpers."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

DEFAULT_DATE_PARAMETERS: dict[str, Any] = {
    "INBOUND_QC_DAYS": 1,
    "POST_PROD_DAYS": 1,
    "FG_HANDLING_DAYS": 1,
    "DATE_PERCENTILE": "P80",
    "MIN_SAMPLES": 5,
    "HISTORY_MONTHS": 18,
    "PLANNING_HORIZON_DAYS": 120,
    "RFQ_WEIGHT_COST": 0.35,
    "RFQ_WEIGHT_LEAD_TIME": 0.30,
    "RFQ_WEIGHT_RELIABILITY": 0.25,
    "RFQ_WEIGHT_RISK": 0.10,
    "OVERBUY_WARN_RATIO": 2.0,
    "CALENDAR_ID": "CAL-STD",
}


def is_working_day(d: date) -> bool:
    """Return True if `d` falls on Mon-Sat under CAL-STD (weekday 0..5); Sunday=6 is non-working."""
    return d.weekday() < 6


def next_working_day(d: date) -> date:
    """Return `d` if it is Mon-Sat, else advance to Monday."""
    cur = d
    while not is_working_day(cur):
        cur += timedelta(days=1)
    return cur


def add_working_days(start: date, working_days: int) -> date:
    """Advance `start` by `working_days` Mon-Sat working days (0 returns next_working_day(start))."""
    if working_days <= 0:
        return next_working_day(start)
    cur = start
    added = 0
    while added < working_days:
        cur += timedelta(days=1)
        if is_working_day(cur):
            added += 1
    return cur


def working_days_between(start: date, end: date) -> int:
    """Count Mon-Sat working days strictly after `start` up to and including `end` (0 if end <= start)."""
    if end <= start:
        return 0
    cur = start
    cnt = 0
    while cur < end:
        cur += timedelta(days=1)
        if is_working_day(cur):
            cnt += 1
    return cnt


def percentile_q_from_label(label: str | None) -> float:
    clean = str(label or "P80").strip().upper()
    if clean == "P50":
        return 0.50
    if clean == "P90":
        return 0.90
    return 0.80


def recency_weight(obs_date: date, as_of_date: date, half_life_days: float = 120.0) -> float:
    """Exponential recency decay weighting recent months higher."""
    age = max(0, (as_of_date - obs_date).days)
    return math.exp(-math.log(2.0) * (age / max(1.0, half_life_days)))


def weighted_quantile(values: list[float], weights: list[float], q: float) -> float:
    """Compute weighted quantile in [0, 1] using empirical cumulative weight interpolation."""
    if not values:
        return 0.0
    pairs = sorted(zip(values, weights), key=lambda p: p[0])
    tot_w = sum(max(0.0, w) for _, w in pairs)
    if tot_w <= 0:
        pairs = [(v, 1.0) for v, _ in pairs]
        tot_w = float(len(pairs))

    target = max(0.0, min(1.0, q)) * tot_w
    cum = 0.0
    for idx, (val, w) in enumerate(pairs):
        w_eff = max(0.0, w)
        cum += w_eff
        if cum >= target:
            if q >= 0.75:
                # Conservative discrete upper rank avoids under-covering discrete integer day durations
                return float(val)
            if idx == 0 or w_eff <= 0:
                return float(val)
            prev_val = pairs[idx - 1][0]
            prev_cum = cum - w_eff
            frac = (target - prev_cum) / w_eff
            return float(prev_val + frac * (val - prev_val))
    return float(pairs[-1][0])


def confidence_from_sample_size(sample_n: int) -> str:
    """Standardized confidence bucket by observation count n."""
    if sample_n >= 15:
        return "high"
    if sample_n >= 5:
        return "medium"
    return "low"


def load_date_parameters(cur: Any | None = None) -> dict[str, Any]:
    """Load seeded assumptions from `scm.date_parameters` (Redis reference data in hybrid mode) over code defaults."""
    from src.data.backend import is_hybrid

    params = dict(DEFAULT_DATE_PARAMETERS)
    if is_hybrid():
        from src.data import refstore

        rows: list[Any] = refstore.all_rows("date_parameters")
    elif cur is None:
        return params
    else:
        cur.execute("SELECT param_key, value_text, value_num FROM scm.date_parameters;")
        rows = cur.fetchall()
    for r in rows:
        k = r["param_key"] if isinstance(r, dict) else r[0]
        vt = r["value_text"] if isinstance(r, dict) else r[1]
        vn = r["value_num"] if isinstance(r, dict) else r[2]
        if k in ("INBOUND_QC_DAYS", "POST_PROD_DAYS", "FG_HANDLING_DAYS", "MIN_SAMPLES", "HISTORY_MONTHS", "PLANNING_HORIZON_DAYS"):
            if vn is not None:
                params[k] = int(round(float(vn)))
        elif k.startswith("RFQ_WEIGHT_"):
            if vn is not None:
                params[k] = float(vn)
        elif k in ("DATE_PERCENTILE", "CALENDAR_ID") and vt:
            params[k] = str(vt).strip()
    return params


def resolve_percentile_value(cur: Any | None = None, percentile_label: str | None = None) -> tuple[str, float]:
    """Return `(label, q)` respecting explicit override or DB/config `DATE_PERCENTILE`."""
    if percentile_label:
        lbl = percentile_label.strip().upper()
    else:
        from src.config import get_settings

        settings = get_settings()
        from src.data.backend import is_hybrid

        db_p = load_date_parameters(cur) if (cur is not None or is_hybrid()) else {}
        lbl = str(db_p.get("DATE_PERCENTILE") or settings.date_percentile or "P80").strip().upper()
    return lbl, percentile_q_from_label(lbl)


def row_val(row: Any, key: str, idx: int) -> Any:
    return row[key] if isinstance(row, dict) else row[idx]


def load_date_parameters_conn(get_conn_fn: Any) -> dict[str, Any]:
    with get_conn_fn() as conn, conn.cursor(row_factory=dict_row) as cur:
        return load_date_parameters(cur)
