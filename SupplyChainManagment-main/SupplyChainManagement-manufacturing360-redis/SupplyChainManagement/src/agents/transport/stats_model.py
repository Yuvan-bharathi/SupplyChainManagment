"""Historical transport duration learning model for the Transport agent."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from src.engine.calendar_utils import (
    confidence_from_sample_size,
    recency_weight,
    weighted_quantile,
)
from src.engine.inventory_engine import current_plant_date, parse_date
from src.mcp_servers.inventory_server import get_inv_connection


@dataclass(frozen=True)
class ShipmentObs:
    shipment_id: str
    origin_plant: str
    dest_city: str
    mode: str
    carrier_id: str
    dispatch_date: date
    eta_date: date | None
    delivered_date: date
    transit_days: float
    on_time: float


def normalize_city(raw_dest: str | None) -> str:
    """Extract normalized city token from `'City, ST'` or full shipping address."""
    if not raw_dest:
        return ""
    parts = [p.strip() for p in str(raw_dest).split(",") if p.strip()]
    if not parts:
        return ""
    if len(parts) >= 2 and len(parts[-1]) <= 4:
        return parts[-2].lower()
    return parts[0].lower()


def load_shipment_observations_redis(as_of_date: date, history_months: int = 18) -> list[ShipmentObs]:
    """Delivered shipments with a proof of delivery, from the seeded Redis history (same filters as the SQL version)."""
    from src.data import refstore

    cutoff_start = as_of_date - timedelta(days=int(history_months * 31))
    pods = {p["shipment_id"]: p for p in refstore.all_rows("proof_of_delivery") if p.get("delivered_at")}
    carriers = {c["carrier_id"]: c for c in refstore.all_rows("carriers")}
    out: list[ShipmentObs] = []
    for s in refstore.all_rows("shipments"):
        pod = pods.get(s["shipment_id"])
        dd = parse_date(str(s.get("dispatch_date") or "")[:10])
        del_d = parse_date(str((pod or {}).get("delivered_at") or "")[:10])
        if pod is None or dd is None or del_d is None or del_d > as_of_date or dd < cutoff_start:
            continue
        eta_d = parse_date(str(s["eta"])[:10]) if s.get("eta") else None
        mode = str(s.get("mode") or (carriers.get(s.get("carrier_id")) or {}).get("mode") or "road").strip().lower()
        out.append(ShipmentObs(
            shipment_id=str(s["shipment_id"]),
            origin_plant=str(s.get("origin_plant") or s.get("plant_id") or "").strip().upper(),
            dest_city=normalize_city(s.get("dest_city")), mode=mode, carrier_id=str(s.get("carrier_id") or ""),
            dispatch_date=dd, eta_date=eta_d, delivered_date=del_d, transit_days=float(max(1, (del_d - dd).days)),
            on_time=1.0 if (eta_d is None or del_d <= eta_d) else 0.0))
    return out


def load_shipment_observations(cur: Any, as_of_date: date, history_months: int = 18) -> list[ShipmentObs]:
    """Load delivered shipments with POD strictly on or before `as_of_date`."""
    cutoff_start = as_of_date - timedelta(days=int(history_months * 31))
    cur.execute(
        """
        SELECT
            s.shipment_id,
            COALESCE(NULLIF(TRIM(s.plant_id), ''), 'P01') AS origin_plant,
            COALESCE(co_pub.ship_to_address, co_pub.ship_to, co_scm.ship_to, cust.billing_address, '') AS dest_raw,
            COALESCE(NULLIF(LOWER(TRIM(c.mode)), ''), 'road') AS mode,
            s.carrier_id,
            s.dispatch_date,
            s.eta,
            pod.delivered_at
        FROM scm.shipments s
        JOIN scm.proof_of_delivery pod ON pod.shipment_id = s.shipment_id
        LEFT JOIN scm.carriers c ON c.carrier_id = s.carrier_id
        LEFT JOIN public.customer_orders co_pub ON co_pub.order_id = s.order_id
        LEFT JOIN scm.customer_orders co_scm ON co_scm.order_id = s.order_id
        LEFT JOIN scm.customers cust ON cust.customer_id = COALESCE(co_scm.customer_id, co_pub.customer_id)
        WHERE pod.delivered_at IS NOT NULL
          AND s.dispatch_date IS NOT NULL;
        """
    )
    out: list[ShipmentObs] = []
    for r in cur.fetchall():
        dd = parse_date(str(r["dispatch_date"])[:10])
        del_d = parse_date(str(r["delivered_at"])[:10])
        eta_d = parse_date(str(r["eta"])[:10]) if r.get("eta") else None
        if dd is None or del_d is None:
            continue
        if del_d > as_of_date or dd < cutoff_start:
            continue
        t_days = float(max(1, (del_d - dd).days))
        on_t = 1.0 if (eta_d is None or del_d <= eta_d) else 0.0
        out.append(
            ShipmentObs(
                shipment_id=str(r["shipment_id"]),
                origin_plant=str(r["origin_plant"]).strip().upper(),
                dest_city=normalize_city(r["dest_raw"]),
                mode=str(r["mode"] or "road").strip().lower(),
                carrier_id=str(r["carrier_id"] or ""),
                dispatch_date=dd,
                eta_date=eta_d,
                delivered_date=del_d,
                transit_days=t_days,
                on_time=on_t,
            )
        )
    return out


def _agg_transit(obs: list[ShipmentObs], as_of_date: date) -> tuple[float, float, float]:
    vals = [o.transit_days for o in obs]
    weights = [recency_weight(o.delivered_date, as_of_date) for o in obs]
    tot_w = sum(weights) or 1.0
    p50 = weighted_quantile(vals, weights, 0.50)
    p80 = weighted_quantile(vals, weights, 0.80)
    on_t = sum(o.on_time * w for o, w in zip(obs, weights)) / tot_w
    return round(p50, 2), round(p80, 2), round(max(0.0, min(1.0, on_t)), 4)


def estimate_transport_duration(
    observations: list[ShipmentObs],
    *,
    origin_plant: str,
    dest_city: str,
    mode: str,
    as_of_date: date,
    min_samples: int = 5,
    destination_known: bool = True,
) -> dict[str, Any]:
    """Estimate transit days with fallback hierarchy: (plant, city, mode) -> (plant, mode) -> global(mode) -> global."""
    city_norm = normalize_city(dest_city)
    mode_norm = (mode or "road").strip().lower()
    plant_norm = (origin_plant or "P01").strip().upper()
    valid = [o for o in observations if o.delivered_date <= as_of_date]

    exact = [
        o for o in valid
        if o.origin_plant == plant_norm and city_norm and o.dest_city == city_norm and o.mode == mode_norm
    ] if destination_known and city_norm else []
    plant_mode = [o for o in valid if o.origin_plant == plant_norm and o.mode == mode_norm]
    plant_all = [o for o in valid if o.origin_plant == plant_norm]
    global_mode = [o for o in valid if o.mode == mode_norm]

    if destination_known and len(exact) >= min_samples:
        p50, p80, on_t = _agg_transit(exact, as_of_date)
        return {
            "n": len(exact),
            "transit_p50": p50,
            "transit_p80": p80,
            "on_time_rate": on_t,
            "confidence": confidence_from_sample_size(len(exact)),
            "basis_level": "origin_plant_dest_city_mode",
        }
    if len(plant_mode) >= min_samples:
        base_pool = plant_mode
        base_lvl = "origin_plant_mode"
        if destination_known and exact:
            # Partial shrinkage toward plant_mode
            ep50, ep80, eot = _agg_transit(exact, as_of_date)
            pp50, pp80, pot = _agg_transit(base_pool, as_of_date)
            w = len(exact) / float(min_samples)
            return {
                "n": len(exact),
                "transit_p50": round(w * ep50 + (1.0 - w) * pp50, 2),
                "transit_p80": round(w * ep80 + (1.0 - w) * pp80, 2),
                "on_time_rate": round(w * eot + (1.0 - w) * pot, 4),
                "confidence": "low" if not destination_known else confidence_from_sample_size(len(exact)),
                "basis_level": f"shrinkage(origin_plant_dest_city_mode->{base_lvl})",
            }
        p50, p80, on_t = _agg_transit(base_pool, as_of_date)
        return {
            "n": len(base_pool),
            "transit_p50": p50,
            "transit_p80": p80,
            "on_time_rate": on_t,
            "confidence": "low" if not destination_known else confidence_from_sample_size(len(base_pool)),
            "basis_level": base_lvl if destination_known else "plant_level_median_fallback",
        }
    if plant_all:
        p50, p80, on_t = _agg_transit(plant_all, as_of_date)
        return {
            "n": len(plant_all),
            "transit_p50": p50,
            "transit_p80": p80,
            "on_time_rate": on_t,
            "confidence": "low" if not destination_known else confidence_from_sample_size(len(plant_all)),
            "basis_level": "origin_plant_all_modes",
        }
    if global_mode:
        p50, p80, on_t = _agg_transit(global_mode, as_of_date)
        return {
            "n": len(global_mode),
            "transit_p50": p50,
            "transit_p80": p80,
            "on_time_rate": on_t,
            "confidence": "low",
            "basis_level": "global_mode",
        }
    if valid:
        p50, p80, on_t = _agg_transit(valid, as_of_date)
        return {
            "n": len(valid),
            "transit_p50": p50,
            "transit_p80": p80,
            "on_time_rate": on_t,
            "confidence": "low",
            "basis_level": "global_all_shipments",
        }
    return {
        "n": 0,
        "transit_p50": 3.0,
        "transit_p80": 5.0,
        "on_time_rate": 0.85,
        "confidence": "low",
        "basis_level": "default_fallback",
    }


def refresh_transport_stats(as_of_date: date | None = None, history_months: int = 18, min_samples: int = 5) -> int:
    """Compute and upsert `scm.transport_stats` for observed lanes and plant-mode fallbacks."""
    from src.data.backend import is_hybrid

    if is_hybrid():
        from src.config import get_settings
        from src.data import stats_hybrid

        h_date = as_of_date or current_plant_date(get_settings().default_plant_id)
        return stats_hybrid.refresh_transport_stats(h_date, history_months, min_samples)
    eval_date = as_of_date or current_plant_date("P01")
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        obs = load_shipment_observations(cur, eval_date, history_months=history_months)
        cur.execute("SELECT DISTINCT LOWER(TRIM(mode)) AS mode FROM scm.carriers WHERE mode IS NOT NULL;")
        modes = sorted({str(r["mode"]) for r in cur.fetchall() if r.get("mode")} or {"road", "air", "rail"})

        combos: set[tuple[str, str, str]] = set()
        for p in ("P01", "P02"):
            for m in modes:
                combos.add((p, "*", m))
        for o in obs:
            if o.dest_city:
                combos.add((o.origin_plant, o.dest_city, o.mode))

        cnt = 0
        for origin_p, city, m in sorted(combos):
            dest_known = city != "*"
            st = estimate_transport_duration(
                obs,
                origin_plant=origin_p,
                dest_city="" if not dest_known else city,
                mode=m,
                as_of_date=eval_date,
                min_samples=min_samples,
                destination_known=dest_known,
            )
            stat_key = f"{origin_p}|{city}|{m}"
            cur.execute(
                """
                INSERT INTO scm.transport_stats (
                    stat_key, origin_plant, dest_city, mode, sample_n,
                    transit_p50, transit_p80, on_time_rate, confidence, basis_level, as_of_date, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (stat_key) DO UPDATE
                SET sample_n = EXCLUDED.sample_n,
                    transit_p50 = EXCLUDED.transit_p50,
                    transit_p80 = EXCLUDED.transit_p80,
                    on_time_rate = EXCLUDED.on_time_rate,
                    confidence = EXCLUDED.confidence,
                    basis_level = EXCLUDED.basis_level,
                    as_of_date = EXCLUDED.as_of_date,
                    updated_at = now();
                """,
                (
                    stat_key, origin_p, city, m, int(st["n"]),
                    st["transit_p50"], st["transit_p80"], st["on_time_rate"],
                    st["confidence"], st["basis_level"], eval_date,
                ),
            )
            cnt += 1
        return cnt
