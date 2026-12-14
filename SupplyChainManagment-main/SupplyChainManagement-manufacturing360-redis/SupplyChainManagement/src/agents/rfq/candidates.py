"""Code-computed RFQ candidate builder: MOQ/multiple rounding, reject rate, landed cost, P80 dates, and scoring."""

from __future__ import annotations

import math
from datetime import date
from typing import Any

from src.agents.rfq.lead_time_model import (
    estimate_supplier_material_lead_time,
    load_po_observations,
    load_procurement_cycle_observations,
)
from src.agents.rfq.schemas import ShortfallInput, SupplierCandidate
from src.config import get_settings
from src.data import rfq_hybrid
from src.data.backend import is_hybrid
from src.engine.calendar_utils import add_working_days, load_date_parameters, resolve_percentile_value
from src.engine.inventory_engine import parse_date


def compute_order_qty_with_moq_and_reject(
    short_qty: float,
    *,
    reject_rate: float,
    moq: float,
    order_multiple: float,
) -> tuple[int, int, bool, float]:
    """Return `(adjusted_raw_qty, order_qty, moq_applied, excess_qty)` with integer ceiling rounding."""
    clean_rej = min(0.5, max(0.0, float(reject_rate)))
    adj_raw = int(math.ceil(float(short_qty) / max(0.05, 1.0 - clean_rej)))
    eff_moq = max(1, int(math.ceil(float(moq or 1))))
    eff_mult = max(1, int(math.ceil(float(order_multiple or 1))))
    base_q = max(adj_raw, eff_moq)
    order_qty = ((base_q + eff_mult - 1) // eff_mult) * eff_mult
    moq_applied = eff_moq > adj_raw
    excess_qty = round(float(order_qty) - float(short_qty), 3)
    return adj_raw, order_qty, moq_applied, excess_qty


def build_candidates_for_material(
    cur: Any,
    *,
    shortfall: ShortfallInput,
    plant_id: str,
    as_of_date: date,
    allow_high_risk: bool | None = None,
    min_samples: int | None = None,
    history_months: int | None = None,
    percentile_label: str | None = None,
) -> dict[str, Any]:
    """Compute ranked approved supplier candidates (+ open PO signals and split option) for a shortfall material."""
    settings = get_settings()
    params = load_date_parameters(cur)
    pct_lbl, _ = resolve_percentile_value(cur, percentile_label)
    eff_min_samples = int(min_samples if min_samples is not None else params.get("MIN_SAMPLES", settings.min_samples))
    eff_hist_months = int(history_months if history_months is not None else params.get("HISTORY_MONTHS", settings.history_months))
    eff_allow_hr = bool(allow_high_risk if allow_high_risk is not None else settings.allow_high_risk)

    w_cost = float(params.get("RFQ_WEIGHT_COST", 0.35))
    w_lt = float(params.get("RFQ_WEIGHT_LEAD_TIME", 0.30))
    w_rel = float(params.get("RFQ_WEIGHT_RELIABILITY", 0.25))
    w_risk = float(params.get("RFQ_WEIGHT_RISK", 0.10))

    mat_id = shortfall.material_id.strip()
    need_by = parse_date(shortfall.need_by_date) or as_of_date

    if is_hybrid():  # Redis reference data: manufacturing360 snapshot + seeded supplier history
        fx_map = rfq_hybrid.currency_rates()
        sm_rows = rfq_hybrid.approved_supplier_rows(mat_id)
        if not sm_rows:
            return {"candidates": [], "excluded": [], "split_option": None, "params": params, "percentile": pct_lbl}
        sup_ids = [str(r["supplier_id"]) for r in sm_rows]
        risk_map = rfq_hybrid.latest_risk(sup_ids)
        sc_map = rfq_hybrid.latest_scorecards(sup_ids)
        from src.data import stats_hybrid

        stats_map: dict[str, Any] = {}  # the daily statistics from Redis; used only when computed for today
        for st_rec in stats_hybrid.lead_time_stats(plant_id=plant_id, material_id=mat_id):
            if st_rec["supplier_id"] in sup_ids:
                stats_map[st_rec["supplier_id"]] = {**st_rec, "as_of_date": parse_date(st_rec["as_of_date"])}
        quotes_by_sup: dict[str, list[dict[str, float]]] = {}
        for q in rfq_hybrid.quotes_for(sup_ids):
            base_inr = float(q["price"]) * fx_map.get(str(q.get("currency_code") or "INR").upper(), 1.0)
            if base_inr > 0:
                quotes_by_sup.setdefault(str(q["supplier_id"]), []).append({
                    "freight_ratio": max(0.0, float(q.get("freight") or 0) / base_inr),
                    "duty_ratio": max(0.0, float(q.get("duty_tax") or 0) / base_inr)})
        delay_signals_by_sup: dict[str, list[dict[str, Any]]] = {}
        for srow in rfq_hybrid.open_po_delay_signals(sup_ids, mat_id):
            delay_signals_by_sup.setdefault(str(srow["supplier_id"]), []).append({
                "po_id": str(srow["po_id"]), "old_date": str(srow["old_date"] or ""),
                "new_date": str(srow["new_date"] or ""), "signal": "current_slippage_signal"})
    else:
        # Load FX multipliers to INR
        cur.execute("SELECT currency_code, COALESCE(rate_to_inr, 1.0)::float AS fx FROM scm.currencies;")
        fx_map = {str(r["currency_code"]).upper(): float(r["fx"]) for r in cur.fetchall()}

        # Load approved supplier_materials rows (strictly approved=TRUE)
        cur.execute(
            """
            SELECT sm.supplier_id, s.name AS supplier_name, COALESCE(s.risk_tier, 'medium') AS sup_risk_tier,
                   sm.current_price::float AS current_price, COALESCE(sm.currency_code, 'INR') AS currency_code,
                   COALESCE(sm.avg_lead_time, 7)::float AS avg_lead_time,
                   COALESCE(sm.moq, 1)::float AS moq,
                   COALESCE(sm.order_multiple, 1)::float AS order_multiple,
                   sm.approved
            FROM scm.supplier_materials sm
            JOIN scm.suppliers s ON s.supplier_id = sm.supplier_id
            WHERE sm.material_id = %s
              AND sm.approved = TRUE
            ORDER BY sm.supplier_id ASC;
            """,
            (mat_id,),
        )
        sm_rows = cur.fetchall()
        if not sm_rows:
            return {"candidates": [], "excluded": [], "split_option": None, "params": params, "percentile": pct_lbl}

        sup_ids = [str(r["supplier_id"]) for r in sm_rows]

        # Latest risk assessments per supplier
        cur.execute(
            """
            SELECT DISTINCT ON (supplier_id) supplier_id, LOWER(TRIM(risk_level)) AS risk_level, reason
            FROM scm.supplier_risk_assessments
            WHERE supplier_id = ANY(%s)
            ORDER BY supplier_id, updated_at DESC, created_at DESC;
            """,
            (sup_ids,),
        )
        risk_map = {str(r["supplier_id"]): r for r in cur.fetchall()}

        # Latest scorecards per supplier
        cur.execute(
            """
            SELECT DISTINCT ON (supplier_id) supplier_id, on_time_pct, fill_rate, reject_rate
            FROM scm.supplier_scorecards
            WHERE supplier_id = ANY(%s)
            ORDER BY supplier_id, period DESC, updated_at DESC;
            """,
            (sup_ids,),
        )
        sc_map = {str(r["supplier_id"]): r for r in cur.fetchall()}

        # Load persisted stats first; fallback to on-demand model if absent/older
        cur.execute(
            """
            SELECT * FROM scm.supplier_lead_time_stats
            WHERE plant_id = %s AND material_id = %s AND supplier_id = ANY(%s);
            """,
            (plant_id, mat_id, sup_ids),
        )
        stats_map = {str(r["supplier_id"]): r for r in cur.fetchall()}

        obs_cache = None
        cyc_cache = None

        # Median quote freight/duty ratios in INR per supplier from historical supplier_quotes
        cur.execute(
            """
            SELECT sq.supplier_id, sq.price::float AS price, sq.currency_code,
                   COALESCE(sq.freight, 0)::float AS freight,
                   COALESCE(sq.duty_tax, 0)::float AS duty_tax,
                   COALESCE(sq.landed_cost, 0)::float AS landed_cost
            FROM scm.supplier_quotes sq
            WHERE sq.supplier_id = ANY(%s)
              AND sq.price > 0;
            """,
            (sup_ids,),
        )
        quotes_by_sup: dict[str, list[dict[str, float]]] = {}
        for q in cur.fetchall():
            sid = str(q["supplier_id"])
            q_fx = fx_map.get(str(q["currency_code"] or "INR").upper(), 1.0)
            base_inr = float(q["price"]) * q_fx
            if base_inr <= 0:
                continue
            quotes_by_sup.setdefault(sid, []).append({
                "freight_ratio": max(0.0, float(q["freight"]) / base_inr),
                "duty_ratio": max(0.0, float(q["duty_tax"]) / base_inr),
            })

        # Open POs with supplier_delay_events -> current_slippage_signal (flagged, not silently added)
        cur.execute(
            """
            SELECT po.supplier_id, po.po_id, pol.material_id, pol.promised_date,
                   sde.old_date, sde.new_date, sde.created_at
            FROM scm.purchase_orders po
            JOIN scm.purchase_order_lines pol ON pol.po_id = po.po_id
            JOIN scm.supplier_delay_events sde ON sde.po_id = po.po_id
            WHERE po.supplier_id = ANY(%s)
              AND po.status NOT IN ('closed', 'cancelled', 'received')
              AND (pol.material_id = %s)
            ORDER BY sde.created_at DESC;
            """,
            (sup_ids, mat_id),
        )
        delay_signals_by_sup: dict[str, list[dict[str, Any]]] = {}
        for srow in cur.fetchall():
            delay_signals_by_sup.setdefault(str(srow["supplier_id"]), []).append({
                "po_id": str(srow["po_id"]),
                "old_date": str(srow["old_date"] or ""),
                "new_date": str(srow["new_date"] or ""),
                "signal": "current_slippage_signal",
            })


    obs_cache = None
    cyc_cache = None
    raw_cands: list[SupplierCandidate] = []
    excluded: list[dict[str, Any]] = []

    for r in sm_rows:
        sid = str(r["supplier_id"])
        r_info = risk_map.get(sid)
        risk_level = str(r_info["risk_level"] if r_info and r_info.get("risk_level") else r["sup_risk_tier"] or "medium").lower()
        if risk_level == "high" and not eff_allow_hr:
            excluded.append({
                "supplier_id": sid,
                "supplier_name": str(r["supplier_name"]),
                "reason": "excluded_high_risk",
                "risk_level": risk_level,
            })
            continue

        sc = sc_map.get(sid)
        sc_ot = float(sc["on_time_pct"]) if sc and sc.get("on_time_pct") is not None else None
        sc_fill = float(sc["fill_rate"]) if sc and sc.get("fill_rate") is not None else None
        sc_rej = float(sc["reject_rate"]) if sc and sc.get("reject_rate") is not None else None

        st_row = stats_map.get(sid)
        if st_row and st_row.get("as_of_date") == as_of_date:
            lt_stat = {
                "n": int(st_row["sample_n"]),
                "lead_p50": float(st_row["lead_p50"]),
                "lead_p80": float(st_row["lead_p80"]),
                "on_time_rate": float(st_row["on_time_rate"]),
                "fill_rate": float(st_row["fill_rate"]),
                "reject_rate": float(st_row["reject_rate"]),
                "proc_cycle_p50": float(st_row["proc_cycle_p50"]),
                "proc_cycle_p80": float(st_row["proc_cycle_p80"]),
                "confidence": str(st_row["confidence"]),
                "basis_level": str(st_row["basis_level"]),
                "mean_slip_days": float(st_row["mean_slip_days"] or 0.0),
            }
        else:
            if obs_cache is None:
                obs_cache = load_po_observations(cur, as_of_date, history_months=eff_hist_months)
                cyc_cache = load_procurement_cycle_observations(cur, as_of_date, history_months=eff_hist_months)
            lt_stat = estimate_supplier_material_lead_time(
                obs_cache,
                cyc_cache or [],
                plant_id=plant_id,
                supplier_id=sid,
                material_id=mat_id,
                master_avg_lead_time=float(r["avg_lead_time"]),
                scorecard_on_time=sc_ot,
                scorecard_fill=sc_fill,
                scorecard_reject=sc_rej,
                as_of_date=as_of_date,
                min_samples=eff_min_samples,
            )

        adj_raw, order_qty, moq_applied, excess_qty = compute_order_qty_with_moq_and_reject(
            shortfall.short_qty,
            reject_rate=lt_stat["reject_rate"],
            moq=float(r["moq"]),
            order_multiple=float(r["order_multiple"]),
        )

        fx = fx_map.get(str(r["currency_code"] or "INR").upper(), 1.0)
        unit_price_inr = round(float(r["current_price"]) * fx, 4)

        q_list = quotes_by_sup.get(sid) or []
        if q_list:
            f_ratios = sorted(x["freight_ratio"] for x in q_list)
            d_ratios = sorted(x["duty_ratio"] for x in q_list)
            med_f = f_ratios[len(f_ratios) // 2]
            med_d = d_ratios[len(d_ratios) // 2]
        else:
            med_f = 0.015
            med_d = 0.12 if str(r["currency_code"]).upper() != "INR" else 0.0

        base_total_inr = unit_price_inr * float(order_qty)
        est_freight = round(base_total_inr * med_f, 2)
        est_duty = round(base_total_inr * med_d, 2)
        est_landed = round(base_total_inr + est_freight + est_duty, 2)

        proc_days = max(1, int(math.ceil(float(lt_stat["proc_cycle_p80"] if pct_lbl == "P80" else lt_stat["proc_cycle_p50"]))))
        lt_p50_i = max(1, int(math.ceil(float(lt_stat["lead_p50"]))))
        lt_p80_i = max(1, int(math.ceil(float(lt_stat["lead_p80"]))))
        arr_p50 = add_working_days(as_of_date, proc_days + lt_p50_i)
        arr_p80 = add_working_days(as_of_date, proc_days + lt_p80_i)
        arr_eff = arr_p50 if pct_lbl == "P50" else arr_p80

        meets_need = arr_eff <= need_by
        days_late = max(0, (arr_eff - need_by).days)

        flags: list[str] = []
        if moq_applied:
            flags.append("moq_applied")
        if int(lt_stat["n"]) < eff_min_samples:
            flags.append("thin_history_shrinkage")
        signals = delay_signals_by_sup.get(sid, [])
        if signals:
            flags.append("current_slippage_signal")

        raw_cands.append(
            SupplierCandidate(
                supplier_id=sid,
                supplier_name=str(r["supplier_name"]),
                material_id=mat_id,
                approved=True,
                risk_level=risk_level,
                unit_price_inr=unit_price_inr,
                currency_code=str(r["currency_code"]),
                raw_unit_price=float(r["current_price"]),
                moq=int(math.ceil(float(r["moq"]))),
                order_multiple=int(math.ceil(float(r["order_multiple"]))),
                reject_rate=round(float(lt_stat["reject_rate"]), 4),
                adjusted_raw_qty=adj_raw,
                order_qty=order_qty,
                moq_applied=moq_applied,
                excess_qty=excess_qty,
                est_freight_inr=est_freight,
                est_duty_inr=est_duty,
                est_landed_cost_inr=est_landed,
                procurement_cycle_days=proc_days,
                lead_time_days_p50=float(lt_stat["lead_p50"]),
                lead_time_days_p80=float(lt_stat["lead_p80"]),
                expected_arrival_p50=arr_p50.isoformat(),
                expected_arrival_p80=arr_p80.isoformat(),
                confidence=lt_stat["confidence"],
                basis={
                    "n": int(lt_stat["n"]),
                    "level": str(lt_stat["basis_level"]),
                    "mean_slip_days": float(lt_stat.get("mean_slip_days", 0.0)),
                    "percentile": pct_lbl,
                },
                on_time_rate=float(lt_stat["on_time_rate"]),
                fill_rate=float(lt_stat["fill_rate"]),
                meets_need_by=meets_need,
                days_late_vs_need_by=days_late,
                baseline_score=0.0,
                baseline_rank=0,
                flags=flags,
                open_po_signals=signals,
            )
        )

    if not raw_cands:
        return {"candidates": [], "excluded": excluded, "split_option": None, "params": params, "percentile": pct_lbl}

    # Normalize & compute transparent baseline rank using scm.date_parameters weights
    min_cost = min(c.est_landed_cost_inr for c in raw_cands) or 1.0
    min_lt = min((c.procurement_cycle_days + c.lead_time_days_p80) for c in raw_cands) or 1.0
    risk_score_map = {"low": 1.0, "medium": 0.65, "high": 0.2}

    scored_cands: list[SupplierCandidate] = []
    for c in raw_cands:
        cost_sc = min(1.0, min_cost / max(1e-6, c.est_landed_cost_inr))
        lt_tot = max(1e-6, float(c.procurement_cycle_days) + c.lead_time_days_p80)
        lt_sc = min(1.0, min_lt / lt_tot)
        rel_sc = 0.6 * c.on_time_rate + 0.4 * c.fill_rate
        rk_sc = risk_score_map.get(c.risk_level, 0.5)
        tot_sc = round(w_cost * cost_sc + w_lt * lt_sc + w_rel * rel_sc + w_risk * rk_sc, 4)
        scored_cands.append(c.model_copy(update={"baseline_score": tot_sc}))

    scored_cands.sort(key=lambda c: (-c.baseline_score, c.days_late_vs_need_by, c.est_landed_cost_inr, c.supplier_id))
    ranked = [c.model_copy(update={"baseline_rank": idx + 1}) for idx, c in enumerate(scored_cands)]

    # Split-source candidate ONLY when no single supplier meets the need-by date
    split_opt: dict[str, Any] | None = None
    if ranked and not any(c.meets_need_by for c in ranked) and len(ranked) >= 2:
        half1 = round(shortfall.short_qty / 2.0, 3)
        half2 = round(shortfall.short_qty - half1, 3)
        c1, c2 = ranked[0], ranked[1]
        _, q1, _, _ = compute_order_qty_with_moq_and_reject(half1, reject_rate=c1.reject_rate, moq=c1.moq, order_multiple=c1.order_multiple)
        _, q2, _, _ = compute_order_qty_with_moq_and_reject(half2, reject_rate=c2.reject_rate, moq=c2.moq, order_multiple=c2.order_multiple)
        split_opt = {
            "is_split": True,
            "reason": "no_single_supplier_meets_need_by",
            "legs": [
                {
                    "supplier_id": c1.supplier_id,
                    "supplier_name": c1.supplier_name,
                    "order_qty": q1,
                    "expected_arrival_p80": c1.expected_arrival_p80,
                },
                {
                    "supplier_id": c2.supplier_id,
                    "supplier_name": c2.supplier_name,
                    "order_qty": q2,
                    "expected_arrival_p80": c2.expected_arrival_p80,
                },
            ],
            "combined_order_qty": q1 + q2,
            "combined_expected_arrival_p80": max(c1.expected_arrival_p80, c2.expected_arrival_p80),
        }

    return {
        "candidates": ranked,
        "excluded": excluded,
        "split_option": split_opt,
        "params": params,
        "percentile": pct_lbl,
    }
