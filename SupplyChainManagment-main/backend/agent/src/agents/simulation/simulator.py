"""What-if simulator. Strictly read-only: never reserves, commits or emits workflow events.

Scenarios
---------
* ``supplier_delay`` - material (optionally supplier) arrives N working days later: which orders slip,
  by how much, which now miss the customer's requested date, and the value at risk.
* ``rush_order``     - a hypothetical order (product, qty, need-by): earliest date from free stock / build /
  purchase, plus donor orders whose soft FG reservations could be re-allocated, ranked by slack.
* ``demand_change``  - an existing order line's quantity changes: new availability tier and earliest date.

Results are approximations over the current plan (documented in ``assumptions``) and stored in
``scm.simulation_runs`` for audit.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from psycopg.rows import dict_row

from src.agents.quotes.engine import LeadParams, availability
from src.config import get_settings
from src.data.backend import is_hybrid
from src.engine.calendar_utils import add_working_days, working_days_between
from src.platform.db import connection, fetch_all, fetch_one, to_jsonable
from src.platform.errors import AppError, ErrorCode
from src.services.read_models import _lot_stage_breakdown


def _line_inputs(product_id: str, qty: Decimal, plant: str) -> Any:
    """Availability inputs for one line (read-only): Redis + snapshot in hybrid mode, the legacy database otherwise."""
    if is_hybrid():
        from src.data import quotes_hybrid

        return quotes_hybrid.gather_line_inputs(product_id, qty, plant, None)
    from src.agents.quotes.service import gather_line_inputs

    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        return gather_line_inputs(cur, product_id, qty, plant, None)


def _d(v: Any) -> date | None:
    if v in (None, ""):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


# ---------------------------------------------------------------------------
# Pure computations
# ---------------------------------------------------------------------------


def shift_for_delay(lot: dict[str, Any], material_id: str, supplier_id: str | None, delay_wd: int) -> tuple[int, date | None]:
    """Working days a lot's delivery shifts when ``material_id`` arrives ``delay_wd`` working days later.

    The delay propagates fully when procurement of that material is on the lot's path (conservative:
    no slack is assumed between material arrival and production start).
    """
    stages = _lot_stage_breakdown(lot)["stages"]
    hit = [s for s in stages if s["stage"] == "procurement" and s.get("material_id") == material_id
           and (supplier_id is None or s.get("supplier_id") in (None, supplier_id))]
    if not hit:
        return 0, None
    delivery = next((_d(s.get("delivery_date")) for s in stages if s["stage"] == "transport"), None)
    return delay_wd, add_working_days(delivery, delay_wd) if delivery else None


def rank_donors(donors: list[dict[str, Any]], qty_needed: Decimal, today: date) -> tuple[list[dict[str, Any]], Decimal]:
    """Rank donor reservations by slack (most slack first, then lowest priority); return chosen + covered qty."""
    prio = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
    for d in donors:
        need = _d(d.get("need_date"))
        d["slack_working_days"] = working_days_between(today, need) if need else 9999
    ranked = sorted(donors, key=lambda d: (-d["slack_working_days"], prio.get(str(d.get("priority") or "normal"), 1)))
    covered = Decimal(0)
    chosen = []
    for d in ranked:
        if covered >= qty_needed:
            break
        take = min(Decimal(str(d["quantity"])), qty_needed - covered)
        covered += take
        chosen.append({**d, "take_qty": take})
    return chosen, covered


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


def simulate_supplier_delay(material_id: str, delay_working_days: int, supplier_id: str | None = None) -> dict[str, Any]:
    if delay_working_days <= 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, "delay_working_days must be positive.")
    if is_hybrid():
        from src.data import simulation_hybrid

        proposals = simulation_hybrid.proposal_rows()
    else:
        proposals = _legacy_proposals()
    return _supplier_delay_result(proposals, material_id, delay_working_days, supplier_id)


def _legacy_proposals() -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT dp.order_id, dp.status, dp.lots, COALESCE(dp.override_delivery_date, dp.complete_delivery_date) AS complete_date,
               dp.requested_dates->>'order_requested_date' AS requested_date, o.total_amount, o.customer_id, o.client_name
        FROM scm.order_date_proposals dp JOIN scm.v_orders_unified o ON o.order_id = dp.order_id
        WHERE dp.status IN ('confirmed', 'ready_for_review', 'provisional', 'needs_planner_attention')
          AND COALESCE(o.status, '') NOT IN ('cancelled', 'rejected');
        """
    )


def _supplier_delay_result(proposals: list[dict[str, Any]], material_id: str, delay_working_days: int,
                           supplier_id: str | None) -> dict[str, Any]:
    impacted = []
    value_at_risk = Decimal(0)
    for p in proposals:
        new_lot_dates = []
        for lot in p.get("lots") or []:
            if isinstance(lot, dict):
                shift, new_date = shift_for_delay(lot, material_id, supplier_id, delay_working_days)
                if shift and new_date:
                    new_lot_dates.append(new_date)
        if not new_lot_dates:
            continue
        old_complete = _d(p.get("complete_date"))
        new_complete = max([*new_lot_dates, old_complete] if old_complete else new_lot_dates)
        req = _d(p.get("requested_date"))
        newly_late = bool(req and new_complete > req and (old_complete is None or old_complete <= req))
        if newly_late and p.get("total_amount") is not None:
            value_at_risk += Decimal(str(p["total_amount"]))
        impacted.append({
            "order_id": p["order_id"], "customer": p.get("client_name") or p.get("customer_id"), "status": p["status"],
            "old_complete_date": old_complete, "new_complete_date": new_complete, "requested_date": req,
            "days_late_vs_request": max(0, (new_complete - req).days) if req else None,
            "newly_misses_request": newly_late, "order_value": p.get("total_amount"),
        })
    impacted.sort(key=lambda r: (not r["newly_misses_request"], r["order_id"]))
    return {
        "scenario": "supplier_delay",
        "impacted_orders": impacted,
        "summary": {"orders_impacted": len(impacted), "orders_newly_late": sum(1 for r in impacted if r["newly_misses_request"]),
                    "value_newly_at_risk": value_at_risk},
        "assumptions": ["Delay propagates fully to every lot whose plan procures this material (no slack absorbed).",
                        "Only orders with an active delivery-date proposal are evaluated."],
    }


def simulate_rush_order(product_id: str, quantity: float, need_by: date, plant_id: str | None = None,
                        today: date | None = None) -> dict[str, Any]:
    s = get_settings()
    plant = (plant_id or s.default_plant_id).upper()
    today = today or datetime.now(UTC).date()
    qty = Decimal(str(quantity))
    if qty <= 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, "quantity must be positive.")
    lp = LeadParams(s.fg_handling_days, s.production_lead_days, s.post_prod_days, s.inbound_qc_days, s.quote_default_transit_days)
    inputs = _line_inputs(product_id, qty, plant)
    tier, lead, flags = availability(inputs, lp)
    earliest = add_working_days(today, lead) if lead is not None else None
    options: list[dict[str, Any]] = [{"option": "standard", "availability": tier, "earliest_delivery": earliest,
                                      "meets_need_by": bool(earliest and earliest <= need_by), "flags": flags}]
    shortfall = max(Decimal(0), qty - inputs.fg_free)
    if shortfall > 0:
        if is_hybrid():
            from src.data import simulation_hybrid

            donors = simulation_hybrid.donor_rows(product_id, plant)
        else:
            donors = _legacy_donors(product_id, plant)
        chosen, covered = rank_donors(donors, shortfall, today)
        realloc_date = add_working_days(today, lp.fg_handling_days + lp.transit_days)
        options.append(_realloc_option(chosen, covered, shortfall, realloc_date, need_by))
    return {
        "scenario": "rush_order", "product_id": product_id, "quantity": qty, "need_by": need_by, "plant_id": plant,
        "evidence": {"fg_free": inputs.fg_free, "buildable_units": inputs.buildable_units,
                     "purchase_lead_days_p80": inputs.purchase_lead_days_p80},
        "options": options,
        "assumptions": [f"Transit {lp.transit_days} working days; no capacity contention modelled for the build path.",
                        "Reallocation only considers soft finished-goods reservations (hard reservations are never moved)."],
    }


def _realloc_option(chosen: list[dict[str, Any]], covered: Decimal, shortfall: Decimal, realloc_date: date,
                    need_by: date) -> dict[str, Any]:
    return {
        "option": "reallocate_soft_reservations", "requires_planner_approval": True,
        "covered_qty": covered, "shortfall_qty": shortfall, "fully_covered": covered >= shortfall,
        "earliest_delivery": realloc_date if covered >= shortfall else None,
        "meets_need_by": covered >= shortfall and realloc_date <= need_by,
        "donor_orders": chosen,
        "note": "Donors keep their requested dates only if they can be refilled in their slack; review in the allocation ladder.",
    }


def _legacy_donors(product_id: str, plant: str) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT r.reservation_id, r.order_id, r.quantity, o.priority,
               COALESCE(NULLIF(o.requested_date, ''), NULL) AS need_date
        FROM scm.fg_reservations r
        JOIN scm.finished_goods_stock f ON f.fg_stock_id = r.fg_stock_id
        JOIN scm.v_orders_unified o ON o.order_id = r.order_id
        WHERE f.product_id = %s AND f.plant_id = %s AND r.released_at IS NULL
          AND COALESCE(r.reservation_type, 'soft') = 'soft';
        """,
        (product_id, plant),
    )


def simulate_demand_change(order_id: str, item_id: str, new_quantity: float, today: date | None = None) -> dict[str, Any]:
    s = get_settings()
    item = _order_item(order_id, item_id)
    if not item:
        raise AppError(ErrorCode.NOT_FOUND, f"Item '{item_id}' on order '{order_id}' not found.")
    today = today or datetime.now(UTC).date()
    lp = LeadParams(s.fg_handling_days, s.production_lead_days, s.post_prod_days, s.inbound_qc_days, s.quote_default_transit_days)
    plant = (item.get("plant_id") or s.default_plant_id).upper()
    out = {}
    for label, q in (("current", item["quantity"]), ("proposed", new_quantity)):
        inp = _line_inputs(item["product_id"], Decimal(str(q)), plant)
        tier, lead, flags = availability(inp, lp)
        out[label] = {"quantity": q, "availability": tier, "lead_time_working_days": lead,
                      "earliest_delivery": add_working_days(today, lead) if lead is not None else None, "flags": flags}
    return {"scenario": "demand_change", "order_id": order_id, "item_id": item_id, "product_id": item["product_id"], **out,
            "assumptions": ["Availability is evaluated as if the line were unreserved (its own reservations are not netted)."]}


def _order_item(order_id: str, item_id: str) -> dict[str, Any] | None:
    if is_hybrid():
        from src.data import simulation_hybrid

        return simulation_hybrid.order_item(order_id, item_id)
    return fetch_one(
        "SELECT o.plant_id, i.product_id, i.quantity FROM scm.v_orders_unified o "
        "JOIN LATERAL (SELECT item_id, product_id, quantity FROM scm.customer_order_items WHERE order_id = o.order_id "
        "UNION ALL SELECT coi.item_id, coi.product_id, coi.quantity FROM public.customer_order_items coi "
        "JOIN public.customer_orders co ON co.id = coi.order_fk_id "
        "WHERE COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) = o.order_id) i ON i.item_id = %s "
        "WHERE o.order_id = %s LIMIT 1;",
        (item_id, order_id),
    )


def run_simulation(scenario: dict[str, Any], requested_by: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    kind = scenario.get("type")
    if kind == "supplier_delay":
        result = simulate_supplier_delay(scenario["material_id"], int(scenario["delay_working_days"]), scenario.get("supplier_id"))
    elif kind == "rush_order":
        result = simulate_rush_order(scenario["product_id"], float(scenario["quantity"]), _d(scenario["need_by"]),
                                     scenario.get("plant_id"))
    elif kind == "demand_change":
        result = simulate_demand_change(scenario["order_id"], scenario["item_id"], float(scenario["new_quantity"]))
    else:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"Unknown scenario type '{kind}'.")
    sim_id = f"SIM-{uuid.uuid4().hex[:10].upper()}"
    dur = int((time.perf_counter() - t0) * 1000)
    result = to_jsonable(result)
    if is_hybrid():
        from src.data import simulation_hybrid

        simulation_hybrid.save(sim_id, to_jsonable(scenario), result, requested_by, dur)
        return {"simulation_id": sim_id, "duration_ms": dur, **result}
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("INSERT INTO scm.simulation_runs (simulation_id, scenario, result, requested_by, duration_ms) "
                    "VALUES (%s, %s::jsonb, %s::jsonb, %s, %s);",
                    (sim_id, json.dumps(to_jsonable(scenario)), json.dumps(result), requested_by, dur))
    return {"simulation_id": sim_id, "duration_ms": dur, **result}
