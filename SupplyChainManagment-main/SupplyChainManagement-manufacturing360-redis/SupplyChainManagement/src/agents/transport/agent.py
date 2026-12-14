"""Transport / Logistics scheduling agent backed by historical shipment & POD statistics."""

from __future__ import annotations

import json
import math
import uuid
from datetime import date
from typing import Any, Literal

from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from src.agents.transport.stats_model import (
    estimate_transport_duration,
    load_shipment_observations,
    load_shipment_observations_redis,
    normalize_city,
)
from src.config import get_settings
from src.data.backend import is_hybrid
from src.db.resilience import run_with_operror_retry
from src.engine.calendar_utils import (
    add_working_days,
    load_date_parameters,
    next_working_day,
    resolve_percentile_value,
)
from src.engine.inventory_engine import current_plant_date, parse_date
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import get_inv_connection, reset_inv_pool

logger = setup_logger("transport_agent")


class TransportRequest(BaseModel):
    request_id: str
    order_id: str
    lot_id: str
    origin: str = Field(..., description="Warehouse (W02/W04) or plant_id (P01/P02)")
    destination: str | None = Field(default=None, description="Shipping destination address or 'City, ST'")
    ready_to_ship_date: str | None = Field(default=None, description="ISO date when goods are ready to ship")
    qty: float = Field(default=1.0, ge=0.0)
    mode: Literal["estimate", "plan"] = Field(default="plan")
    need_by_date: str | None = Field(default=None, description="Optional target delivery date")
    as_of: str | None = Field(default=None, description="Evaluation date override (YYYY-MM-DD)")


class TransportResponse(BaseModel):
    transport_plan_id: str
    request_id: str
    order_id: str
    lot_id: str
    origin: str
    origin_plant: str
    destination: str
    request_mode: Literal["estimate", "plan"]
    mode: Literal["road", "air", "rail"]
    carrier_id: str
    carrier_name: str
    carrier_rating: float
    ready_to_ship_date: str | None = None
    dispatch_date: str | None = None
    transit_days_p50: float
    transit_days_p80: float
    transit_days_used: int
    delivery_date: str | None = None
    confidence: Literal["high", "medium", "low"]
    basis: dict[str, Any]
    flags: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


def _origin_to_plant(origin: str | None) -> str:
    clean = (origin or "").strip().upper()
    if is_hybrid() and clean:  # origin is a plant id (manufacturing360 has no warehouses)
        return clean
    if clean in ("P01", "W01", "W02"):
        return "P01"
    if clean in ("P02", "W03", "W04"):
        return "P02"
    return get_settings().default_plant_id


def _load_order_destination_fallback(cur: Any, order_id: str) -> str:
    cur.execute(
        """
        SELECT COALESCE(NULLIF(TRIM(ship_to_address), ''), NULLIF(TRIM(ship_to), '')) AS ship_addr
        FROM public.customer_orders
        WHERE order_id = %s OR customer_po_no = %s
        ORDER BY id DESC LIMIT 1;
        """,
        (order_id, order_id),
    )
    r = cur.fetchone()
    if r and r.get("ship_addr"):
        return str(r["ship_addr"])
    cur.execute(
        """
        SELECT COALESCE(NULLIF(TRIM(co.ship_to), ''), NULLIF(TRIM(c.billing_address), '')) AS ship_addr
        FROM scm.customer_orders co
        LEFT JOIN scm.customers c ON c.customer_id = co.customer_id
        WHERE co.order_id = %s
        LIMIT 1;
        """,
        (order_id,),
    )
    r2 = cur.fetchone()
    return str(r2["ship_addr"]) if (r2 and r2.get("ship_addr")) else ""


def _stored_plan_to_response(row: dict[str, Any]) -> TransportResponse:
    rts = row.get("ready_to_ship_date")
    dd = row.get("dispatch_date")
    deliv = row.get("delivery_date")
    return TransportResponse(
        transport_plan_id=str(row["transport_plan_id"]),
        request_id=str(row["request_id"]),
        order_id=str(row["order_id"]),
        lot_id=str(row["lot_id"]),
        origin=str(row["origin"]),
        origin_plant=_origin_to_plant(row["origin"]),
        destination=str(row["destination"]),
        request_mode=row["request_mode"],
        mode=row["mode"],
        carrier_id=str(row["carrier_id"] or "CAR-001"),
        carrier_name=str((row.get("basis") or {}).get("carrier_name") or "Apex Roadways"),
        carrier_rating=float((row.get("basis") or {}).get("carrier_rating") or 4.0),
        ready_to_ship_date=rts.isoformat() if isinstance(rts, date) else rts,
        dispatch_date=dd.isoformat() if isinstance(dd, date) else dd,
        transit_days_p50=float(row["transit_days_p50"]),
        transit_days_p80=float(row["transit_days_p80"]),
        transit_days_used=int((row.get("basis") or {}).get("transit_days_used") or math.ceil(float(row["transit_days_p80"]))),
        delivery_date=deliv.isoformat() if isinstance(deliv, date) else deliv,
        confidence=row["confidence"],
        basis=dict(row.get("basis") or {}),
        flags=list(row.get("flags") or []),
        assumptions=list(row.get("assumptions") or []),
    )


def _decide(
    req: TransportRequest,
    origin_plant: str,
    eval_date: date,
    pct_lbl: str,
    hist_months: int,
    min_samples: int,
    dest_city: str,
    obs: list[Any],
    carriers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Carrier and delivery decision from history; pure, shared by the Postgres and Redis paths."""
    # Check whether destination city exists in history at all
    known_cities = {o.dest_city for o in obs if o.dest_city}
    dest_known = bool(dest_city and dest_city in known_cities)

    flags: list[str] = []
    if not dest_known:
        flags.append("destination_unknown")

    ready_dt = parse_date(req.ready_to_ship_date) or eval_date
    dispatch_dt = next_working_day(ready_dt)
    need_by_dt = parse_date(req.need_by_date)

    candidates: list[dict[str, Any]] = []
    for car in carriers:
        m = str(car["mode"] or "road")
        if m not in ("road", "air", "rail"):
            m = "road"
        est = estimate_transport_duration(
            obs,
            origin_plant=origin_plant,
            dest_city=dest_city,
            mode=m,
            as_of_date=eval_date,
            min_samples=min_samples,
            destination_known=dest_known,
        )
        dur_val = est["transit_p50"] if pct_lbl == "P50" else est["transit_p80"]
        t_used = max(1, int(math.ceil(float(dur_val))))
        deliv_dt = add_working_days(dispatch_dt, t_used)
        meets_need = (need_by_dt is None) or (deliv_dt <= need_by_dt)
        candidates.append({
            "carrier_id": str(car["carrier_id"]),
            "carrier_name": str(car["name"]),
            "mode": m,
            "rating": float(car["rating"]),
            "est": est,
            "t_used": t_used,
            "deliv_dt": deliv_dt,
            "meets_need": meets_need,
        })

    # Select carrier: first prefer those meeting need_by_dt with best P80, reliability & rating; else prefer road
    passing = [c for c in candidates if c["meets_need"]]
    pool = passing or [c for c in candidates if c["mode"] == "road"] or candidates
    pool.sort(
        key=lambda c: (
            c["t_used"],
            -float(c["est"]["on_time_rate"]),
            -c["rating"],
            0 if c["mode"] == "road" else 1,
            c["carrier_id"],
        )
    )
    best = pool[0]
    est_best = best["est"]
    conf = "low" if not dest_known else str(est_best["confidence"])

    assumptions = [
        f"Transport duration computed at {pct_lbl} from POD history (trailing {hist_months} months).",
        "Calendar CAL-STD (Mon-Sat, proposed_default_pending_owner_confirmation); mode chosen by reliability and rating (no dataset lane rate table).",
    ]
    if not dest_known:
        assumptions.append("Destination missing or unmatched in shipment history; fell back to plant-level stats (confidence=low).")

    plan_id = f"TRP-{uuid.uuid4().hex[:10].upper()}"
    basis_json = {
        "n": int(est_best["n"]),
        "level": str(est_best["basis_level"]),
        "on_time_rate": float(est_best["on_time_rate"]),
        "percentile": pct_lbl,
        "carrier_name": best["carrier_name"],
        "carrier_rating": best["rating"],
        "transit_days_used": best["t_used"],
        "destination_city_norm": dest_city or None,
    }
    disp_out = dispatch_dt if req.mode == "plan" else None
    deliv_out = best["deliv_dt"] if req.mode == "plan" else None
    ready_out = ready_dt if req.mode == "plan" else None

    return {
        "flags": flags, "best": best, "est_best": est_best, "conf": conf, "assumptions": assumptions,
        "plan_id": plan_id, "basis_json": basis_json, "disp_out": disp_out, "deliv_out": deliv_out,
        "ready_out": ready_out,
    }


def _destination_from_order_redis(order_id: str) -> str:
    """Shipping address of the order (header or customer billing address) from the Redis order store."""
    from src.data import refstore
    from src.data.factory import get_order_store

    o = get_order_store().find_by_ref(order_id)
    if not o:
        return ""
    addr = str(o.get("ship_to_address") or o.get("ship_to") or "").strip()
    if addr:
        return addr
    cust = refstore.get_row("customers", str(o.get("customer_id") or "")) if o.get("customer_id") else None
    return str((cust or {}).get("billing_address") or "").strip()


def _plan_transport_redis(req: TransportRequest) -> TransportResponse:
    """Same decision on Redis: seeded shipment history and carriers, plans stored in Redis."""
    from src.data import refstore
    from src.data.factory import get_transport_store

    store = get_transport_store()
    clean_req_id = req.request_id.strip()
    existing = store.get(clean_req_id)
    if existing:
        return _stored_plan_to_response(existing)
    origin_plant = _origin_to_plant(req.origin)
    eval_date = parse_date(req.as_of) or current_plant_date(origin_plant)
    params = load_date_parameters(None)
    pct_lbl, _ = resolve_percentile_value(None)
    min_samples, hist_months = int(params.get("MIN_SAMPLES", 5)), int(params.get("HISTORY_MONTHS", 18))
    raw_dest = (req.destination or "").strip() or _destination_from_order_redis(req.order_id)
    dest_city = normalize_city(raw_dest)
    obs = load_shipment_observations_redis(eval_date, history_months=hist_months)
    rows = sorted(refstore.all_rows("carriers"), key=lambda c: (-float(c.get("rating") or 3.8), str(c["carrier_id"])))
    carriers = [{"carrier_id": c["carrier_id"], "name": c["name"], "mode": str(c.get("mode") or "road").strip().lower(),
                 "rating": float(c.get("rating") or 3.8)} for c in rows] or [
        {"carrier_id": "CAR-001", "name": "Apex Roadways", "mode": "road", "rating": 4.4}]
    d = _decide(req, origin_plant, eval_date, pct_lbl, hist_months, min_samples, dest_city, obs, carriers)
    flags, assumptions, basis_json = list(d["flags"]), list(d["assumptions"]), dict(d["basis_json"])
    if any(s.get("is_synthetic") for s in refstore.all_rows("shipments")):  # owner decision O2: label synthetic history
        flags.append("synthetic_history")
        basis_json["synthetic_history"] = True
        assumptions.append("ESTIMATE FROM SYNTHETIC HISTORY: transit times come from generated demo shipments, "
                           "not from real delivery records.")
    best, est_best = d["best"], d["est_best"]
    store.save({
        "transport_plan_id": d["plan_id"], "request_id": clean_req_id, "order_id": req.order_id, "lot_id": req.lot_id,
        "origin": req.origin, "destination": raw_dest or "UNKNOWN", "request_mode": req.mode, "mode": best["mode"],
        "carrier_id": best["carrier_id"], "ready_to_ship_date": d["ready_out"], "dispatch_date": d["disp_out"],
        "transit_days_p50": float(est_best["transit_p50"]), "transit_days_p80": float(est_best["transit_p80"]),
        "delivery_date": d["deliv_out"], "confidence": d["conf"], "basis": basis_json, "flags": flags,
        "assumptions": assumptions,
    })
    stored = store.get(clean_req_id)
    assert stored is not None
    return _stored_plan_to_response(stored)


def plan_transport(req: TransportRequest) -> TransportResponse:
    """Compute idempotent historical P80 transit estimate or concrete dispatch/delivery plan."""
    if is_hybrid():
        return _plan_transport_redis(req)
    return run_with_operror_retry(
        lambda: _plan_transport_once(req),
        op_name=f"transport:{req.request_id}",
        reset_fn=reset_inv_pool,
    )


def _plan_transport_once(req: TransportRequest) -> TransportResponse:
    clean_req_id = req.request_id.strip()
    origin_plant = _origin_to_plant(req.origin)

    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM scm.transport_plans WHERE request_id = %s;", (clean_req_id,))
        existing = cur.fetchone()
        if existing:
            return _stored_plan_to_response(existing)

        eval_date = parse_date(req.as_of) or current_plant_date(origin_plant)
        params = load_date_parameters(cur)
        pct_lbl, _ = resolve_percentile_value(cur)
        min_samples = int(params.get("MIN_SAMPLES", 5))
        hist_months = int(params.get("HISTORY_MONTHS", 18))

        raw_dest = (req.destination or "").strip()
        if not raw_dest:
            raw_dest = _load_order_destination_fallback(cur, req.order_id)

        dest_city = normalize_city(raw_dest)
        obs = load_shipment_observations(cur, eval_date, history_months=hist_months)

        cur.execute("SELECT carrier_id, name, LOWER(TRIM(mode)) AS mode, COALESCE(rating, 3.8)::float AS rating FROM scm.carriers ORDER BY rating DESC, carrier_id ASC;")
        carriers = cur.fetchall() or [
            {"carrier_id": "CAR-001", "name": "Apex Roadways", "mode": "road", "rating": 4.4}
        ]

        d = _decide(req, origin_plant, eval_date, pct_lbl, hist_months, min_samples, dest_city, obs, carriers)
        flags, best, est_best, conf, assumptions, plan_id = (
            d["flags"], d["best"], d["est_best"], d["conf"], d["assumptions"], d["plan_id"])
        basis_json, disp_out, deliv_out, ready_out = d["basis_json"], d["disp_out"], d["deliv_out"], d["ready_out"]

        cur.execute(
            """
            INSERT INTO scm.transport_plans (
                transport_plan_id, request_id, order_id, lot_id, origin, destination,
                request_mode, mode, carrier_id, ready_to_ship_date, dispatch_date,
                transit_days_p50, transit_days_p80, delivery_date, confidence,
                basis, flags, assumptions, created_at, updated_at
            )
            VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s::jsonb, %s::jsonb, %s::jsonb, now(), now()
            )
            ON CONFLICT (request_id) DO NOTHING;
            """,
            (
                plan_id,
                clean_req_id,
                req.order_id,
                req.lot_id,
                req.origin,
                raw_dest or "UNKNOWN",
                req.mode,
                best["mode"],
                best["carrier_id"],
                ready_out,
                disp_out,
                float(est_best["transit_p50"]),
                float(est_best["transit_p80"]),
                deliv_out,
                conf,
                json.dumps(basis_json),
                json.dumps(flags),
                json.dumps(assumptions),
            ),
        )
        cur.execute("SELECT * FROM scm.transport_plans WHERE request_id = %s;", (clean_req_id,))
        row = cur.fetchone()
        return _stored_plan_to_response(row)
