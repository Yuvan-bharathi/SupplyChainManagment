"""Historical supplier lead-time & procurement-cycle learning model for the RFQ agent."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from src.data.backend import is_hybrid
from src.engine.calendar_utils import (
    confidence_from_sample_size,
    recency_weight,
    weighted_quantile,
    working_days_between,
)
from src.engine.inventory_engine import current_plant_date, parse_date
from src.mcp_servers.inventory_server import get_inv_connection


@dataclass(frozen=True)
class POObservation:
    po_line_id: str
    po_id: str
    plant_id: str
    supplier_id: str
    material_id: str
    order_date: date
    promised_date: date | None
    arrival_date: date
    lead_days: float
    slip_days: float
    on_time: float
    fill_rate: float
    reject_rate: float


@dataclass(frozen=True)
class ProcCycleObs:
    plant_id: str
    material_id: str
    po_date: date
    cycle_working_days: float


def _po_observations_redis(as_of_date: date, cutoff_start: date) -> list[POObservation]:
    """Observations from the Redis snapshot: order date = promised date - supplier master lead time (derived)."""
    from src.data import rfq_hybrid

    out: list[POObservation] = []
    for r in rfq_hybrid.po_observation_rows():
        prom, ad = parse_date(r["promised_date"]), parse_date(r["arrival_date"])
        if prom is None or ad is None:
            continue
        od = prom - timedelta(days=int(r["lead_time_days"]))
        if ad > as_of_date or od < cutoff_start:
            continue
        rec_q, rej_q = float(r["received_qty"]), float(r["rejected_qty"])
        out.append(POObservation(
            po_line_id=str(r["po_line_id"]), po_id=str(r["po_id"]), plant_id=str(r["plant_id"] or "").strip().upper(),
            supplier_id=str(r["supplier_id"]), material_id=str(r["material_id"]), order_date=od, promised_date=prom,
            arrival_date=ad, lead_days=float(max(0, (ad - od).days)), slip_days=float((ad - prom).days),
            on_time=1.0 if ad <= prom else 0.0,
            fill_rate=min(1.0, max(0.0, rec_q / max(1.0, float(r["ordered_qty"])))),
            reject_rate=min(0.5, max(0.0, rej_q / max(1.0, rec_q))) if rec_q > 0 else 0.0))
    return out


def load_po_observations(cur: Any, as_of_date: date, history_months: int = 18) -> list[POObservation]:
    """Load completed PO-line -> GRN observations arriving strictly on or before `as_of_date`."""
    cutoff_start = as_of_date - timedelta(days=int(history_months * 31))
    if is_hybrid():
        return _po_observations_redis(as_of_date, cutoff_start)
    cur.execute(
        """
        SELECT
            pol.po_line_id,
            pol.po_id,
            COALESCE(NULLIF(TRIM(pol.plant_id), ''), po.plant_id) AS plant_id,
            po.supplier_id,
            pol.material_id,
            po.created_at AS po_created_at,
            COALESCE(sde_last.new_date, pol.promised_date) AS eff_promised_date,
            pol.promised_date AS orig_promised_date,
            MIN(grn.arrival_date::date) AS arrival_date,
            pol.quantity::numeric AS ordered_qty,
            COALESCE(SUM(gl.qty_received), 0)::numeric AS received_qty,
            COALESCE(SUM(gl.qty_rejected), 0)::numeric AS rejected_qty
        FROM scm.purchase_order_lines pol
        JOIN scm.purchase_orders po ON po.po_id = pol.po_id
        JOIN scm.grn_lines gl ON gl.po_line_id = pol.po_line_id
        JOIN scm.goods_receipt_notes grn ON grn.grn_id = gl.grn_id
        LEFT JOIN LATERAL (
            SELECT new_date
            FROM scm.supplier_delay_events s
            WHERE s.po_id = po.po_id
            ORDER BY s.created_at DESC, s.event_id DESC
            LIMIT 1
        ) sde_last ON TRUE
        WHERE grn.arrival_date IS NOT NULL
        GROUP BY
            pol.po_line_id, pol.po_id, COALESCE(NULLIF(TRIM(pol.plant_id), ''), po.plant_id),
            po.supplier_id, pol.material_id, po.created_at,
            sde_last.new_date, pol.promised_date, pol.quantity;
        """
    )
    out: list[POObservation] = []
    for r in cur.fetchall():
        od = parse_date(str(r["po_created_at"])[:10])
        ad = parse_date(r["arrival_date"])
        if od is None or ad is None:
            continue
        if ad > as_of_date or od < cutoff_start:
            continue
        lead_d = float(max(0, (ad - od).days))
        prom = parse_date(r["orig_promised_date"] or r["eff_promised_date"])
        slip_d = float((ad - prom).days) if prom is not None else 0.0
        on_time = 1.0 if (prom is None or ad <= prom) else 0.0
        ord_q = max(1.0, float(r["ordered_qty"] or 1))
        rec_q = float(r["received_qty"] or 0)
        rej_q = float(r["rejected_qty"] or 0)
        fill = min(1.0, max(0.0, rec_q / ord_q))
        rej = min(0.5, max(0.0, rej_q / max(1.0, rec_q))) if rec_q > 0 else 0.0
        out.append(
            POObservation(
                po_line_id=str(r["po_line_id"]),
                po_id=str(r["po_id"]),
                plant_id=str(r["plant_id"] or "P01").strip().upper(),
                supplier_id=str(r["supplier_id"]),
                material_id=str(r["material_id"]),
                order_date=od,
                promised_date=prom,
                arrival_date=ad,
                lead_days=lead_d,
                slip_days=slip_d,
                on_time=on_time,
                fill_rate=fill,
                reject_rate=rej,
            )
        )
    return out


def load_procurement_cycle_observations(cur: Any, as_of_date: date, history_months: int = 18) -> list[ProcCycleObs]:
    """Load working-day durations from replenishment proposal -> PO creation."""
    cutoff_start = as_of_date - timedelta(days=int(history_months * 31))
    if is_hybrid():
        return []  # manufacturing360 does not link purchase orders to RFQs; the estimator uses its default cycle time
    cur.execute(
        """
        SELECT
            COALESCE(NULLIF(TRIM(po.plant_id), ''), 'P01') AS plant_id,
            COALESCE(rp.material_id, '') AS material_id,
            COALESCE(rp.created_at::text, r.created_at::text) AS start_ts,
            po.created_at::text AS po_ts
        FROM scm.purchase_orders po
        JOIN scm.rfqs r ON r.rfq_id = po.rfq_id
        LEFT JOIN scm.replenishment_proposals rp ON rp.proposal_id = r.proposal_id
        WHERE po.rfq_id IS NOT NULL;
        """
    )
    cycles: list[ProcCycleObs] = []
    for row in cur.fetchall():
        sd = parse_date(str(row["start_ts"])[:10]) if row["start_ts"] else None
        pd = parse_date(str(row["po_ts"])[:10]) if row["po_ts"] else None
        if sd is None or pd is None or pd > as_of_date or pd < cutoff_start:
            continue
        wdays = float(max(0, working_days_between(sd, pd)))
        cycles.append(
            ProcCycleObs(
                plant_id=str(row["plant_id"]).strip().upper(),
                material_id=str(row["material_id"] or ""),
                po_date=pd,
                cycle_working_days=wdays,
            )
        )
    return cycles


def _summarize_obs(obs: list[POObservation], as_of_date: date) -> dict[str, float]:
    vals = [o.lead_days for o in obs]
    weights = [recency_weight(o.arrival_date, as_of_date) for o in obs]
    tot_w = sum(weights) or 1.0
    p50 = weighted_quantile(vals, weights, 0.50)
    p80 = weighted_quantile(vals, weights, 0.80)
    mean_slip = sum(o.slip_days * w for o, w in zip(obs, weights)) / tot_w
    on_time = sum(o.on_time * w for o, w in zip(obs, weights)) / tot_w
    fill = sum(o.fill_rate * w for o, w in zip(obs, weights)) / tot_w
    rej = sum(o.reject_rate * w for o, w in zip(obs, weights)) / tot_w
    return {
        "n": float(len(obs)),
        "p50": p50,
        "p80": p80,
        "mean_slip": mean_slip,
        "on_time": on_time,
        "fill": fill,
        "rej": rej,
    }


def _summarize_cycle(cycles: list[ProcCycleObs], plant_id: str, material_id: str, as_of_date: date) -> tuple[float, float]:
    exact = [c for c in cycles if c.plant_id == plant_id and c.material_id == material_id]
    pool = exact if len(exact) >= 3 else ([c for c in cycles if c.plant_id == plant_id] or cycles)
    if not pool:
        return 1.0, 2.0
    vals = [c.cycle_working_days for c in pool]
    weights = [recency_weight(c.po_date, as_of_date) for c in pool]
    return round(weighted_quantile(vals, weights, 0.50), 2), round(weighted_quantile(vals, weights, 0.80), 2)


def estimate_supplier_material_lead_time(
    observations: list[POObservation],
    cycle_observations: list[ProcCycleObs],
    *,
    plant_id: str,
    supplier_id: str,
    material_id: str,
    master_avg_lead_time: float,
    scorecard_on_time: float | None = None,
    scorecard_fill: float | None = None,
    scorecard_reject: float | None = None,
    as_of_date: date,
    min_samples: int = 5,
) -> dict[str, Any]:
    """Estimate lead time with hierarchical empirical shrinkage when n < MIN_SAMPLES."""
    exact_plant = [
        o
        for o in observations
        if o.plant_id == plant_id and o.supplier_id == supplier_id and o.material_id == material_id and o.arrival_date <= as_of_date
    ]
    sup_mat = [
        o
        for o in observations
        if o.supplier_id == supplier_id and o.material_id == material_id and o.arrival_date <= as_of_date
    ]
    sup_all = [o for o in observations if o.supplier_id == supplier_id and o.arrival_date <= as_of_date]
    mat_all = [o for o in observations if o.material_id == material_id and o.arrival_date <= as_of_date]

    # Pick strongest statistical basis: exact (plant, supplier, material), else hierarchy
    n_exact = len(exact_plant)
    conf = confidence_from_sample_size(n_exact)

    # Compute parent anchor prior (supplier-material across plants -> supplier -> material -> master)
    if len(sup_mat) >= min_samples:
        parent = _summarize_obs(sup_mat, as_of_date)
        parent_level = "supplier_material_all_plants"
    elif len(sup_all) >= min_samples:
        parent = _summarize_obs(sup_all, as_of_date)
        parent_level = "supplier_level"
    elif len(mat_all) >= min_samples:
        parent = _summarize_obs(mat_all, as_of_date)
        parent_level = "material_level"
    else:
        parent = {
            "n": 0.0,
            "p50": float(master_avg_lead_time),
            "p80": float(math.ceil(master_avg_lead_time * 1.15)),
            "mean_slip": 0.0,
            "on_time": scorecard_on_time if scorecard_on_time is not None else 0.85,
            "fill": scorecard_fill if scorecard_fill is not None else 0.95,
            "rej": scorecard_reject if scorecard_reject is not None else 0.01,
        }
        parent_level = "master_avg_lead_time"

    if n_exact >= min_samples:
        own = _summarize_obs(exact_plant, as_of_date)
        lead_p50 = own["p50"]
        lead_p80 = own["p80"]
        mean_slip = own["mean_slip"]
        on_time = own["on_time"]
        fill = own["fill"]
        rej = own["rej"]
        basis_level = "plant_supplier_material"
    elif n_exact > 0:
        own = _summarize_obs(exact_plant, as_of_date)
        w = n_exact / float(min_samples)
        lead_p50 = w * own["p50"] + (1.0 - w) * parent["p50"]
        lead_p80 = w * own["p80"] + (1.0 - w) * parent["p80"]
        mean_slip = w * own["mean_slip"] + (1.0 - w) * parent["mean_slip"]
        on_time = w * own["on_time"] + (1.0 - w) * parent["on_time"]
        fill = w * own["fill"] + (1.0 - w) * parent["fill"]
        rej = w * own["rej"] + (1.0 - w) * parent["rej"]
        basis_level = f"shrinkage(plant_supplier_material->{parent_level})"
    elif sup_mat:
        own = _summarize_obs(sup_mat, as_of_date)
        n_sm = len(sup_mat)
        conf = confidence_from_sample_size(n_sm)
        if n_sm >= min_samples:
            lead_p50, lead_p80 = own["p50"], own["p80"]
            mean_slip, on_time, fill, rej = own["mean_slip"], own["on_time"], own["fill"], own["rej"]
            basis_level = "supplier_material_all_plants"
        else:
            w = n_sm / float(min_samples)
            lead_p50 = w * own["p50"] + (1.0 - w) * parent["p50"]
            lead_p80 = w * own["p80"] + (1.0 - w) * parent["p80"]
            mean_slip = w * own["mean_slip"] + (1.0 - w) * parent["mean_slip"]
            on_time = w * own["on_time"] + (1.0 - w) * parent["on_time"]
            fill = w * own["fill"] + (1.0 - w) * parent["fill"]
            rej = w * own["rej"] + (1.0 - w) * parent["rej"]
            basis_level = f"shrinkage(supplier_material->{parent_level})"
    elif sup_all:
        own = _summarize_obs(sup_all, as_of_date)
        n_sa = len(sup_all)
        conf = "low" if n_exact == 0 else confidence_from_sample_size(n_sa)
        lead_p50, lead_p80 = own["p50"], own["p80"]
        mean_slip, on_time, fill, rej = own["mean_slip"], own["on_time"], own["fill"], own["rej"]
        basis_level = "supplier_level"
    elif mat_all:
        own = _summarize_obs(mat_all, as_of_date)
        conf = "low"
        lead_p50, lead_p80 = own["p50"], own["p80"]
        mean_slip, on_time, fill, rej = own["mean_slip"], own["on_time"], own["fill"], own["rej"]
        basis_level = "material_level"
    else:
        conf = "low"
        lead_p50, lead_p80 = parent["p50"], parent["p80"]
        mean_slip, on_time, fill, rej = parent["mean_slip"], parent["on_time"], parent["fill"], parent["rej"]
        basis_level = "master_avg_lead_time"

    cyc_p50, cyc_p80 = _summarize_cycle(cycle_observations, plant_id, material_id, as_of_date)
    # Blend reject_rate with latest scorecard if present and own n is thin
    if scorecard_reject is not None and n_exact < min_samples:
        rej = max(rej, min(0.5, float(scorecard_reject)))
    if scorecard_on_time is not None and n_exact == 0:
        on_time = float(scorecard_on_time) / (100.0 if scorecard_on_time > 1.0 else 1.0)
    if scorecard_fill is not None and n_exact == 0:
        fill = float(scorecard_fill) / (100.0 if scorecard_fill > 1.0 else 1.0)

    return {
        "n": n_exact,
        "lead_p50": round(max(1.0, lead_p50), 2),
        "lead_p80": round(max(1.0, lead_p80), 2),
        "mean_slip_days": round(mean_slip, 2),
        "on_time_rate": round(max(0.0, min(1.0, on_time)), 4),
        "fill_rate": round(max(0.0, min(1.0, fill)), 4),
        "reject_rate": round(max(0.0, min(0.5, rej)), 4),
        "proc_cycle_p50": cyc_p50,
        "proc_cycle_p80": cyc_p80,
        "master_avg_lead_time": round(float(master_avg_lead_time), 2),
        "confidence": conf,
        "basis_level": basis_level,
    }


def refresh_supplier_lead_time_stats(as_of_date: date | None = None, history_months: int = 18, min_samples: int = 5) -> int:
    """Compute and upsert `scm.supplier_lead_time_stats` for every `(plant, supplier, material)` tuple."""
    if is_hybrid():
        from src.config import get_settings
        from src.data import stats_hybrid

        h_date = as_of_date or current_plant_date(get_settings().default_plant_id)
        return stats_hybrid.refresh_supplier_lead_time_stats(h_date, history_months, min_samples)
    eval_date = as_of_date or current_plant_date("P01")
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        obs = load_po_observations(cur, eval_date, history_months=history_months)
        cycles = load_procurement_cycle_observations(cur, eval_date, history_months=history_months)

        cur.execute(
            """
            SELECT DISTINCT ON (supplier_id) supplier_id, on_time_pct, fill_rate, reject_rate
            FROM scm.supplier_scorecards
            ORDER BY supplier_id, period DESC, updated_at DESC;
            """
        )
        sc_map = {r["supplier_id"]: r for r in cur.fetchall()}

        cur.execute("SELECT supplier_id, material_id, COALESCE(avg_lead_time, 7)::float AS avg_lt FROM scm.supplier_materials;")
        sm_rows = cur.fetchall()

        count = 0
        for plant_id in ("P01", "P02"):
            for sm in sm_rows:
                sup_id = str(sm["supplier_id"])
                mat_id = str(sm["material_id"])
                sc = sc_map.get(sup_id)
                st = estimate_supplier_material_lead_time(
                    obs,
                    cycles,
                    plant_id=plant_id,
                    supplier_id=sup_id,
                    material_id=mat_id,
                    master_avg_lead_time=float(sm["avg_lt"]),
                    scorecard_on_time=float(sc["on_time_pct"]) if sc and sc.get("on_time_pct") is not None else None,
                    scorecard_fill=float(sc["fill_rate"]) if sc and sc.get("fill_rate") is not None else None,
                    scorecard_reject=float(sc["reject_rate"]) if sc and sc.get("reject_rate") is not None else None,
                    as_of_date=eval_date,
                    min_samples=min_samples,
                )
                stat_key = f"{plant_id}|{sup_id}|{mat_id}"
                cur.execute(
                    """
                    INSERT INTO scm.supplier_lead_time_stats (
                        stat_key, plant_id, supplier_id, material_id, sample_n,
                        lead_p50, lead_p80, mean_slip_days, on_time_rate, fill_rate, reject_rate,
                        proc_cycle_p50, proc_cycle_p80, master_avg_lead_time,
                        confidence, basis_level, as_of_date, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                    ON CONFLICT (stat_key) DO UPDATE
                    SET sample_n = EXCLUDED.sample_n,
                        lead_p50 = EXCLUDED.lead_p50,
                        lead_p80 = EXCLUDED.lead_p80,
                        mean_slip_days = EXCLUDED.mean_slip_days,
                        on_time_rate = EXCLUDED.on_time_rate,
                        fill_rate = EXCLUDED.fill_rate,
                        reject_rate = EXCLUDED.reject_rate,
                        proc_cycle_p50 = EXCLUDED.proc_cycle_p50,
                        proc_cycle_p80 = EXCLUDED.proc_cycle_p80,
                        master_avg_lead_time = EXCLUDED.master_avg_lead_time,
                        confidence = EXCLUDED.confidence,
                        basis_level = EXCLUDED.basis_level,
                        as_of_date = EXCLUDED.as_of_date,
                        updated_at = now();
                    """,
                    (
                        stat_key, plant_id, sup_id, mat_id, int(st["n"]),
                        st["lead_p50"], st["lead_p80"], st["mean_slip_days"],
                        st["on_time_rate"], st["fill_rate"], st["reject_rate"],
                        st["proc_cycle_p50"], st["proc_cycle_p80"], st["master_avg_lead_time"],
                        st["confidence"], st["basis_level"], eval_date,
                    ),
                )
                count += 1
        return count
