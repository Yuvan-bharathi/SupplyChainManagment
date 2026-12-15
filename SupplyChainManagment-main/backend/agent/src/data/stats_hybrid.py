"""Daily statistics jobs on the hybrid backend: supplier lead-time and transport-duration statistics.

Same models as the Postgres jobs (``estimate_supplier_material_lead_time`` / ``estimate_transport_duration``); inputs are the
manufacturing360 snapshot (purchase orders, goods receipts, supplier master) and the synthetic shipment history; results are
written to the ``supplier_lead_time_stats`` and ``transport_stats`` document stores (one record per ``stat_key``, replaced on
every run). Plants are the real plant ids: a material's statistics are kept for the plant that stocks it, transport
fallbacks for every plant.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from src.data import refstore
from src.data.factory import get_doc_store

LEAD_STORE = "supplier_lead_time_stats"
TRANSPORT_STORE = "transport_stats"


def refresh_supplier_lead_time_stats(eval_date: date, history_months: int, min_samples: int) -> int:
    from src.agents.rfq.lead_time_model import (
        estimate_supplier_material_lead_time,
        load_po_observations,
        load_procurement_cycle_observations,
    )
    from src.config import get_settings
    from src.data.rfq_hybrid import latest_scorecards, material_plants

    obs = load_po_observations(None, eval_date, history_months=history_months)
    cycles = load_procurement_cycle_observations(None, eval_date, history_months=history_months)
    sm_rows = [r for r in refstore.all_rows("supplier_materials") if r.get("approved", True) is not False]
    sc_map = latest_scorecards(sorted({str(r["supplier_id"]) for r in sm_rows}))
    plants = material_plants()
    default_plant = get_settings().default_plant_id.upper()
    store = get_doc_store(LEAD_STORE)
    count = 0
    for sm in sm_rows:
        sup_id, mat_id = str(sm["supplier_id"]), str(sm["material_id"])
        plant_id = str(plants.get(mat_id) or default_plant).upper()
        sc = sc_map.get(sup_id) or {}
        st = estimate_supplier_material_lead_time(
            obs, cycles, plant_id=plant_id, supplier_id=sup_id, material_id=mat_id,
            master_avg_lead_time=float(sm.get("avg_lead_time") or 7),
            scorecard_on_time=float(sc["on_time_pct"]) if sc.get("on_time_pct") is not None else None,
            scorecard_fill=float(sc["fill_rate"]) if sc.get("fill_rate") is not None else None,
            scorecard_reject=float(sc["reject_rate"]) if sc.get("reject_rate") is not None else None,
            as_of_date=eval_date, min_samples=min_samples,
        )
        stat_key = f"{plant_id}|{sup_id}|{mat_id}"
        store.put(stat_key, {
            "stat_key": stat_key, "plant_id": plant_id, "supplier_id": sup_id, "material_id": mat_id,
            "sample_n": int(st["n"]), "lead_p50": st["lead_p50"], "lead_p80": st["lead_p80"],
            "mean_slip_days": st["mean_slip_days"], "on_time_rate": st["on_time_rate"], "fill_rate": st["fill_rate"],
            "reject_rate": st["reject_rate"], "proc_cycle_p50": st["proc_cycle_p50"], "proc_cycle_p80": st["proc_cycle_p80"],
            "master_avg_lead_time": st["master_avg_lead_time"], "confidence": st["confidence"],
            "basis_level": st["basis_level"], "as_of_date": eval_date.isoformat(),
        })
        count += 1
    return count


def lead_time_stats(*, plant_id: str | None = None, supplier_id: str | None = None,
                    material_id: str | None = None) -> list[dict[str, Any]]:
    rows = [r for r in get_doc_store(LEAD_STORE).all()
            if (plant_id is None or r["plant_id"] == plant_id) and (supplier_id is None or r["supplier_id"] == supplier_id)
            and (material_id is None or r["material_id"] == material_id)]
    return sorted(rows, key=lambda r: (r["material_id"], r["supplier_id"]))


def min_p80_for_material(material_id: str) -> float | None:
    vals = [float(r["lead_p80"]) for r in lead_time_stats(material_id=material_id) if r.get("lead_p80") is not None]
    return min(vals) if vals else None


def refresh_transport_stats(eval_date: date, history_months: int, min_samples: int) -> int:
    from src.agents.transport.stats_model import estimate_transport_duration, load_shipment_observations_redis

    obs = load_shipment_observations_redis(eval_date, history_months=history_months)
    modes = sorted({str(c["mode"]).strip().lower() for c in refstore.all_rows("carriers") if c.get("mode")}
                   or {"road", "air", "rail"})
    combos: set[tuple[str, str, str]] = {(str(p["plant_id"]).upper(), "*", m)
                                          for p in refstore.all_rows("plants") for m in modes}
    for o in obs:
        if o.dest_city:
            combos.add((o.origin_plant, o.dest_city, o.mode))
    store = get_doc_store(TRANSPORT_STORE)
    for origin_p, city, m in sorted(combos):
        known = city != "*"
        st = estimate_transport_duration(obs, origin_plant=origin_p, dest_city=city if known else "", mode=m,
                                         as_of_date=eval_date, min_samples=min_samples, destination_known=known)
        stat_key = f"{origin_p}|{city}|{m}"
        store.put(stat_key, {
            "stat_key": stat_key, "origin_plant": origin_p, "dest_city": city, "mode": m, "sample_n": int(st["n"]),
            "transit_p50": st["transit_p50"], "transit_p80": st["transit_p80"], "on_time_rate": st["on_time_rate"],
            "confidence": st["confidence"], "basis_level": st["basis_level"], "as_of_date": eval_date.isoformat(),
            "is_synthetic": True,  # built from the synthetic shipment history
        })
    return len(combos)
