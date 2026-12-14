"""Deterministic 5-step Allocation Ladder (L1 -> L5), Urgency, Slack, and Donor Eligibility.

All quantities, costs, and thresholds use exact Decimal arithmetic grounded in the v3
cost model (`src/engine/allocation_cost.py`). Free stock (L1 FG, L3 RM, L5 Lot A) may be
reserved automatically; L2/L4 preemption candidates are returned strictly for human
planner approval (AUTO_APPROVE_MAX_VALUE = 0, ALLOW_HARD_REALLOCATION = false).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from src.engine.allocation_cost import (
    CommercialTerms,
    ConflictContext,
    CostParams,
    OrderDemand,
    VerifiedSignal,
    compute_order_unit_delay_cost_rate,
    round_money,
)
from src.engine.inventory_engine import (
    BOMDef,
    EvaluationSnapshot,
    InventoryEngine,
    OrderLineInput,
    StockBucket,
    to_decimal,
)

TWO_DP = Decimal("0.01")
THREE_DP = Decimal("0.001")

ACTIVE_WORK_ORDER_STATUSES = frozenset({"in_progress", "completed", "released", "started", "active"})
IMMOVABLE_ORDER_STATUSES = frozenset({
    "in_production",
    "shipped",
    "delivered",
    "closed",
    "cancelled",
    "declined",
    "picking",
    "booked",
})


@dataclass
class OrderProfile:
    order_id: str
    customer_id: str
    plant_id: str
    priority: str
    total_amount: Decimal
    requested_date: date
    ordered_qty: Decimal
    status: str = "confirmed"
    earliest_replenish_date: date | None = None


@dataclass
class DonorReservation:
    reservation_id: str
    resource_type: str  # 'fg' | 'rm'
    resource_id: str    # product_id for fg, material_id for rm
    stock_ref_id: str   # str(fg_stock_id) or stock_id
    plant_id: str
    order_id: str
    customer_id: str
    order_status: str
    order_priority: str
    order_total_amount: Decimal
    order_requested_date: date
    order_total_qty: Decimal
    reservation_type: str  # 'soft' | 'hard'
    quantity: Decimal
    expires_at: datetime | None = None
    released_at: datetime | None = None
    has_active_work_order: bool = False
    has_booked_shipment_or_picking: bool = False
    urgency_daily: Decimal = Decimal(0)
    estimated_refill_date: date | None = None


@dataclass
class PreemptionMove:
    ladder_step: str  # 'L2' | 'L4'
    resource_type: str  # 'fg' | 'rm'
    resource_id: str
    donor_order_id: str
    donor_reservation_id: str
    stock_ref_id: str
    take_qty: Decimal
    donor_urgency_daily: Decimal
    donor_requested_date: date
    donor_delay_days: int
    donor_delay_cost: Decimal
    tier: str = "B"
    donor_impact_days: int = 0
    estimated_refill_date: date | None = None


def compute_order_urgency(
    order: OrderProfile,
    cost_params: CostParams,
    terms: CommercialTerms | None,
    verified_signals: list[VerifiedSignal] | None = None,
    signal_min_confidence: float = 0.8,
) -> dict[str, Any]:
    """Compute exact Decimal daily delay cost (1 extra delay day) using v3 commercial cost rules."""
    dummy_demand = OrderDemand(
        order_id=order.order_id,
        customer_id=order.customer_id,
        product_id="",
        priority=order.priority or "normal",
        total_amount=order.total_amount,
        requested_date=order.requested_date,
        created_at="",
        material_demands={},
        status=order.status,
    )
    ctx = ConflictContext(
        conflict_id="LADDER-URGENCY",
        plant_id=order.plant_id,
        as_of_date=order.requested_date,
        production_lead_days=0,
        orders=[dummy_demand],
        movable_pool={},
        inbound_eta={},
        terms={order.customer_id: terms},
        substitutes=[],
        cost_params=cost_params,
        verified_signals=verified_signals or [],
        signal_min_confidence=signal_min_confidence,
    )
    cost_day_1, comp = compute_order_unit_delay_cost_rate(ctx, dummy_demand, delay_days=1)
    grace = terms.grace_days if terms else 0
    if grace >= 1:
        at_g, _ = compute_order_unit_delay_cost_rate(ctx, dummy_demand, delay_days=grace)
        after_g, _ = compute_order_unit_delay_cost_rate(ctx, dummy_demand, delay_days=grace + 1)
        daily_cost = max(cost_day_1, after_g - at_g)
    else:
        daily_cost = cost_day_1

    return {
        "order_id": order.order_id,
        "daily_cost": round_money(daily_cost),
        "day_1_cost": round_money(cost_day_1),
        "tier": terms.customer_tier if terms else "standard",
        "priority": order.priority or "normal",
        "grace_days": grace,
        "line_stop": bool((terms.line_stop_clause if terms else False) or comp["line_stop_cost"] > 0),
        "tier_weight": comp["tier_weight"],
        "priority_weight": comp["priority_weight"],
    }


def compute_delay_cost_for_days(
    order: OrderProfile,
    delay_days: int,
    qty_fraction: Decimal,
    cost_params: CostParams,
    terms: CommercialTerms | None,
    verified_signals: list[VerifiedSignal] | None = None,
    signal_min_confidence: float = 0.8,
) -> Decimal:
    """Compute exact Decimal delay cost for `delay_days` scaled by `qty_fraction` in [0, 1]."""
    if delay_days <= 0 or qty_fraction <= 0:
        return Decimal(0)
    frac = min(Decimal(1), max(Decimal(0), qty_fraction))
    dummy_demand = OrderDemand(
        order_id=order.order_id,
        customer_id=order.customer_id,
        product_id="",
        priority=order.priority or "normal",
        total_amount=order.total_amount,
        requested_date=order.requested_date,
        created_at="",
        material_demands={},
        status=order.status,
    )
    ctx = ConflictContext(
        conflict_id="LADDER-COST",
        plant_id=order.plant_id,
        as_of_date=order.requested_date,
        production_lead_days=0,
        orders=[dummy_demand],
        movable_pool={},
        inbound_eta={},
        terms={order.customer_id: terms},
        substitutes=[],
        cost_params=cost_params,
        verified_signals=verified_signals or [],
        signal_min_confidence=signal_min_confidence,
    )
    full_cost, _ = compute_order_unit_delay_cost_rate(ctx, dummy_demand, delay_days=delay_days)
    return round_money(full_cost * frac)


def compute_slack_days(
    requested_date: date,
    earliest_replenish_or_rebuild_date: date,
    production_lead_days: int,
) -> int:
    """Exact slack formula: requested_date - (earliest_replenish_or_rebuild_date + PRODUCTION_LEAD_DAYS)."""
    ready_date = earliest_replenish_or_rebuild_date + timedelta(days=production_lead_days)
    return (requested_date - ready_date).days


def is_eligible_donor(
    donor: DonorReservation,
    target_plant_id: str,
    new_order_id: str,
    new_order_urgency_daily: Decimal,
    allow_hard_reallocation: bool = False,
    now_utc: datetime | None = None,
    blocked_donor_orders: set[str] | None = None,
) -> tuple[bool, str | None]:
    """Check strict donor eligibility constraints."""
    ref_now = now_utc or datetime.now(UTC)
    if donor.order_id == new_order_id:
        return False, "same_order"
    if blocked_donor_orders and donor.order_id in blocked_donor_orders:
        return False, "ping_pong_cooldown"
    if donor.plant_id.strip().upper() != target_plant_id.strip().upper():
        return False, "different_plant"
    if donor.released_at is not None:
        return False, "already_released"
    if donor.expires_at is not None:
        exp = donor.expires_at if donor.expires_at.tzinfo else donor.expires_at.replace(tzinfo=UTC)
        if exp <= ref_now:
            return False, "expired_reservation"
    if donor.reservation_type != "soft" and not allow_hard_reallocation:
        return False, "hard_reservation"
    if donor.order_status.strip().lower() in IMMOVABLE_ORDER_STATUSES:
        return False, f"immovable_status:{donor.order_status}"
    if donor.has_active_work_order:
        return False, "active_production_work_order"
    if donor.has_booked_shipment_or_picking:
        return False, "booked_shipment_or_picking"
    if donor.urgency_daily >= new_order_urgency_daily:
        return False, "donor_urgency_not_lower"
    if donor.quantity <= 0:
        return False, "zero_quantity"
    return True, None


def _compute_donor_refill_and_tier(
    donor: DonorReservation,
    *,
    base_inbound_eta: date | None,
    free_rebuild_date: date | None,
    unknown_penalty_days: int,
) -> tuple[date | None, str, int]:
    """Compute estimated refill date, impact tier ('A'|'B'), and donor_impact_days."""
    candidates = [
        d for d in (donor.estimated_refill_date, base_inbound_eta, free_rebuild_date) if d is not None
    ]
    est_refill = min(candidates) if candidates else None
    if est_refill is None:
        return None, "B", max(1, int(unknown_penalty_days))
    impact_days = max(0, (est_refill - donor.order_requested_date).days)
    tier = "A" if impact_days == 0 else "B"
    return est_refill, tier, impact_days


def check_preemption_net_saving(
    new_delay_cost: Decimal,
    donor_delay_cost: Decimal,
    min_saving_pct: Decimal = Decimal("5.0"),
) -> dict[str, Any]:
    """Verify net_saving > 0 and net_saving >= min_saving_pct% of max(new_delay_cost, donor_delay_cost)."""
    net_saving = round_money(new_delay_cost - donor_delay_cost)
    ref_cost = max(new_delay_cost, donor_delay_cost)
    if ref_cost <= 0:
        saving_pct = Decimal(0)
        passes = False
    else:
        saving_pct = ((net_saving / ref_cost) * Decimal(100)).quantize(TWO_DP)
        passes = net_saving > 0 and saving_pct >= min_saving_pct
    return {
        "passes": passes,
        "new_delay_cost": round_money(new_delay_cost),
        "donor_delay_cost": round_money(donor_delay_cost),
        "net_saving": net_saving,
        "saving_pct": saving_pct,
        "min_saving_pct": min_saving_pct,
    }


def _compute_order_delay_days(
    requested_date: date,
    as_of_date: date,
    inbound_eta: date | None,
    production_lead_days: int,
    unknown_eta_penalty_days: int,
    is_fg_only: bool = False,
) -> int:
    if inbound_eta is None:
        return max(1, unknown_eta_penalty_days)
    lead = 0 if is_fg_only else production_lead_days
    ready = max(as_of_date, inbound_eta) + timedelta(days=lead)
    return max(0, (ready - requested_date).days)


def _select_active_bom(snapshot: EvaluationSnapshot, product_id: str, preferred_bom_id: str | None = None) -> BOMDef | None:
    boms = [b for b in snapshot.boms.get(product_id, []) if b.is_active]
    if not boms:
        return None
    if preferred_bom_id:
        for b in boms:
            if b.bom_id == preferred_bom_id:
                return b
    valid = [
        b
        for b in boms
        if (b.valid_from is None or snapshot.as_of >= b.valid_from)
        and (b.valid_to is None or snapshot.as_of <= b.valid_to)
    ]
    pool = valid or boms
    pool.sort(key=lambda x: str(x.version), reverse=True)
    return pool[0]


def _max_free_rebuild_units(bom: BOMDef | None, free_rm_by_mat: dict[str, Decimal] | None) -> int:
    if not bom or not bom.items or not free_rm_by_mat:
        return 0
    possible: int | None = None
    for bitem in bom.items:
        eff = bitem.per_unit_requirement
        if eff <= 0:
            continue
        u = int((free_rm_by_mat.get(bitem.material_id, Decimal(0)) / eff).to_integral_value(rounding=ROUND_DOWN))
        possible = u if possible is None else min(possible, u)
    return max(0, possible or 0)


def _select_fg_preemption_moves(
    needed_qty: Decimal,
    new_order: OrderProfile,
    new_urgency_daily: Decimal,
    new_terms: CommercialTerms | None,
    fg_donors: list[DonorReservation],
    donor_terms: dict[str, CommercialTerms | None],
    cost_params: CostParams,
    as_of_date: date,
    fg_replenish_eta: date | None,
    production_lead_days: int,
    allow_hard_reallocation: bool,
    min_saving_pct: Decimal,
    verified_signals: list[VerifiedSignal] | None = None,
    now_utc: datetime | None = None,
    free_rm_by_mat: dict[str, Decimal] | None = None,
    bom: BOMDef | None = None,
    buffer_days: int = 3,
    blocked_donor_orders: set[str] | None = None,
) -> dict[str, Any]:
    """Select FG soft donors: Tier A (0 impact days) first, then Tier B, sorted by urgency & furthest date."""
    if needed_qty <= 0:
        return {"qty": Decimal(0), "moves": [], "rejected_reasons": [], "economics": None}

    rebuild_units = _max_free_rebuild_units(bom, free_rm_by_mat)
    free_rebuild_date = (
        as_of_date + timedelta(days=int(production_lead_days) + int(buffer_days))
        if rebuild_units > 0
        else None
    )

    eligible_scored: list[tuple[int, Decimal, int, str, str, DonorReservation, date | None, str, int]] = []
    rejected_reasons: list[dict[str, str]] = []
    for d in fg_donors:
        ok, why = is_eligible_donor(
            d,
            target_plant_id=new_order.plant_id,
            new_order_id=new_order.order_id,
            new_order_urgency_daily=new_urgency_daily,
            allow_hard_reallocation=allow_hard_reallocation,
            now_utc=now_utc,
            blocked_donor_orders=blocked_donor_orders,
        )
        if ok:
            est_refill, tier, impact_days = _compute_donor_refill_and_tier(
                d,
                base_inbound_eta=fg_replenish_eta,
                free_rebuild_date=free_rebuild_date,
                unknown_penalty_days=cost_params.unknown_eta_penalty_days,
            )
            eligible_scored.append((
                0 if tier == "A" else 1,
                d.urgency_daily,
                -d.order_requested_date.toordinal(),
                d.order_id,
                d.reservation_id,
                d,
                est_refill,
                tier,
                impact_days,
            ))
        elif why:
            rejected_reasons.append({"order_id": d.order_id, "reservation_id": d.reservation_id, "reason": why})

    eligible_scored.sort(key=lambda t: t[:5])

    new_delay_days = _compute_order_delay_days(
        new_order.requested_date,
        as_of_date,
        fg_replenish_eta,
        production_lead_days,
        cost_params.unknown_eta_penalty_days,
        is_fg_only=True,
    )

    def _build_moves(cands: list[tuple[int, Decimal, int, str, str, DonorReservation, date | None, str, int]]) -> tuple[list[PreemptionMove], Decimal, Decimal]:
        rem = needed_qty
        rem_rebuild = Decimal(rebuild_units)
        picked: list[PreemptionMove] = []
        tot_dcost = Decimal(0)
        for _tr, _urg, _ord, _oid, _rid, d, _est_refill_sort, _tier_sort, _imp_sort in cands:
            if rem <= 0:
                break
            take = min(rem, d.quantity)
            if take <= 0:
                continue
            cand_rebuild = free_rebuild_date if rem_rebuild >= take else None
            est_refill, tier, impact_days = _compute_donor_refill_and_tier(
                d,
                base_inbound_eta=fg_replenish_eta,
                free_rebuild_date=cand_rebuild,
                unknown_penalty_days=cost_params.unknown_eta_penalty_days,
            )
            if cand_rebuild is not None and est_refill == cand_rebuild:
                rem_rebuild -= take
            d_delay = _compute_order_delay_days(
                d.order_requested_date,
                as_of_date,
                est_refill,
                production_lead_days,
                cost_params.unknown_eta_penalty_days,
                is_fg_only=True,
            )
            d_frac = take / d.order_total_qty if d.order_total_qty > 0 else Decimal(1)
            d_profile = OrderProfile(
                order_id=d.order_id,
                customer_id=d.customer_id,
                plant_id=d.plant_id,
                priority=d.order_priority,
                total_amount=d.order_total_amount,
                requested_date=d.order_requested_date,
                ordered_qty=d.order_total_qty,
                status=d.order_status,
            )
            d_cost = compute_delay_cost_for_days(
                d_profile, d_delay, d_frac, cost_params, donor_terms.get(d.customer_id), verified_signals
            )
            picked.append(
                PreemptionMove(
                    ladder_step="L2",
                    resource_type="fg",
                    resource_id=d.resource_id,
                    donor_order_id=d.order_id,
                    donor_reservation_id=d.reservation_id,
                    stock_ref_id=d.stock_ref_id,
                    take_qty=take,
                    donor_urgency_daily=d.urgency_daily,
                    donor_requested_date=d.order_requested_date,
                    donor_delay_days=d_delay,
                    donor_delay_cost=d_cost,
                    tier=tier,
                    donor_impact_days=impact_days,
                    estimated_refill_date=est_refill,
                )
            )
            tot_dcost += d_cost
            rem -= take
        return picked, needed_qty - rem, tot_dcost

    chosen, taken_total, total_donor_cost = _build_moves(eligible_scored)
    if taken_total <= 0:
        return {"qty": Decimal(0), "moves": [], "rejected_reasons": rejected_reasons, "economics": None}

    new_frac = taken_total / new_order.ordered_qty if new_order.ordered_qty > 0 else Decimal(1)
    new_saved_cost = compute_delay_cost_for_days(
        new_order, new_delay_days, new_frac, cost_params, new_terms, verified_signals
    )
    econ = check_preemption_net_saving(new_saved_cost, total_donor_cost, min_saving_pct)

    # If adding Tier B donors caused net_saving % check to fail, retry strictly with Tier A donors
    if not econ["passes"]:
        tier_a_cands = [c for c in eligible_scored if c[7] == "A"]
        if tier_a_cands and len(tier_a_cands) < len(eligible_scored):
            a_chosen, a_taken, a_dcost = _build_moves(tier_a_cands)
            if a_taken > 0:
                a_frac = a_taken / new_order.ordered_qty if new_order.ordered_qty > 0 else Decimal(1)
                a_saved = compute_delay_cost_for_days(
                    new_order, new_delay_days, a_frac, cost_params, new_terms, verified_signals
                )
                a_econ = check_preemption_net_saving(a_saved, a_dcost, min_saving_pct)
                if a_econ["passes"]:
                    for c in eligible_scored:
                        if c[7] == "B":
                            rejected_reasons.append({"order_id": c[3], "reservation_id": c[4], "reason": "tier_b_below_min_saving_pct"})
                    overall_tier = "A" if all(m.tier == "A" for m in a_chosen) else "B"
                    max_imp = max((m.donor_impact_days for m in a_chosen), default=0)
                    a_econ["tier"] = overall_tier
                    a_econ["donor_impact_days"] = max_imp
                    return {"qty": a_taken, "moves": a_chosen, "rejected_reasons": rejected_reasons, "economics": a_econ}

        rejected_reasons.append({"order_id": "L2_AGGREGATE", "reservation_id": "", "reason": "below_min_saving_pct"})
        return {"qty": Decimal(0), "moves": [], "rejected_reasons": rejected_reasons, "economics": econ}

    overall_tier = "A" if all(m.tier == "A" for m in chosen) else "B"
    max_imp = max((m.donor_impact_days for m in chosen), default=0)
    econ["tier"] = overall_tier
    econ["donor_impact_days"] = max_imp
    return {"qty": taken_total, "moves": chosen, "rejected_reasons": rejected_reasons, "economics": econ}


def _select_rm_preemption_moves(
    needed_build_qty: Decimal,
    bom: BOMDef | None,
    free_rm_by_mat: dict[str, Decimal],
    new_order: OrderProfile,
    new_urgency_daily: Decimal,
    new_terms: CommercialTerms | None,
    rm_donors_by_mat: dict[str, list[DonorReservation]],
    donor_terms: dict[str, CommercialTerms | None],
    cost_params: CostParams,
    as_of_date: date,
    rm_inbound_eta: dict[str, date | None],
    production_lead_days: int,
    allow_hard_reallocation: bool,
    min_saving_pct: Decimal,
    verified_signals: list[VerifiedSignal] | None = None,
    now_utc: datetime | None = None,
    blocked_donor_orders: set[str] | None = None,
) -> dict[str, Any]:
    """Compute extra buildable units from L4 RM donor soft reservations: Tier A first, then Tier B."""
    if needed_build_qty <= 0 or not bom or not bom.items:
        return {"qty": Decimal(0), "moves": [], "rejected_reasons": [], "economics": None}

    req_per_unit: dict[str, Decimal] = {}
    eligible_scored_by_mat: dict[str, list[tuple[int, Decimal, int, str, str, DonorReservation, date | None, str, int]]] = {}
    rejected_reasons: list[dict[str, str]] = []
    max_units = int(needed_build_qty.to_integral_value(rounding=ROUND_DOWN))
    if max_units <= 0:
        return {"qty": Decimal(0), "moves": [], "rejected_reasons": [], "economics": None}

    feasible_units_all = max_units
    feasible_units_tier_a = max_units
    for bitem in bom.items:
        eff_per_unit = bitem.per_unit_requirement
        if eff_per_unit <= 0:
            continue
        mid = bitem.material_id
        req_per_unit[mid] = eff_per_unit
        free_avail = free_rm_by_mat.get(mid, Decimal(0))
        eta_m = rm_inbound_eta.get(mid)
        scored_list: list[tuple[int, Decimal, int, str, str, DonorReservation, date | None, str, int]] = []
        for d in rm_donors_by_mat.get(mid, []):
            ok, why = is_eligible_donor(
                d,
                target_plant_id=new_order.plant_id,
                new_order_id=new_order.order_id,
                new_order_urgency_daily=new_urgency_daily,
                allow_hard_reallocation=allow_hard_reallocation,
                now_utc=now_utc,
                blocked_donor_orders=blocked_donor_orders,
            )
            if ok:
                est_refill, tier, impact_days = _compute_donor_refill_and_tier(
                    d,
                    base_inbound_eta=eta_m,
                    free_rebuild_date=None,
                    unknown_penalty_days=cost_params.unknown_eta_penalty_days,
                )
                scored_list.append((
                    0 if tier == "A" else 1,
                    d.urgency_daily,
                    -d.order_requested_date.toordinal(),
                    d.order_id,
                    d.reservation_id,
                    d,
                    est_refill,
                    tier,
                    impact_days,
                ))
            elif why:
                rejected_reasons.append({"order_id": d.order_id, "reservation_id": d.reservation_id, "reason": why})
        scored_list.sort(key=lambda t: t[:5])
        eligible_scored_by_mat[mid] = scored_list

        total_pot = free_avail + sum((t[5].quantity for t in scored_list), Decimal(0))
        tier_a_pot = free_avail + sum((t[5].quantity for t in scored_list if t[7] == "A"), Decimal(0))
        feasible_units_all = min(feasible_units_all, int((total_pot / eff_per_unit).to_integral_value(rounding=ROUND_DOWN)))
        feasible_units_tier_a = min(feasible_units_tier_a, int((tier_a_pot / eff_per_unit).to_integral_value(rounding=ROUND_DOWN)))

    l3_only_units = max_units
    for mid, per_u in req_per_unit.items():
        possible_free = int((free_rm_by_mat.get(mid, Decimal(0)) / per_u).to_integral_value(rounding=ROUND_DOWN))
        l3_only_units = min(l3_only_units, possible_free)

    extra_all = max(0, feasible_units_all - l3_only_units)
    if extra_all <= 0:
        return {"qty": Decimal(0), "moves": [], "rejected_reasons": rejected_reasons, "economics": None}

    def _attempt(extra_u: int, tier_a_only: bool) -> tuple[list[PreemptionMove], dict[str, Any]]:
        chosen: list[PreemptionMove] = []
        donor_cost_by_order: dict[str, Decimal] = {}
        total_units_after_l4 = Decimal(l3_only_units + extra_u)

        for mid, per_u in req_per_unit.items():
            total_mat_needed = total_units_after_l4 * per_u
            free_avail = free_rm_by_mat.get(mid, Decimal(0))
            extra_mat_needed = max(Decimal(0), total_mat_needed - free_avail)
            if extra_mat_needed <= 0:
                continue
            rem_m = extra_mat_needed
            eta_m = rm_inbound_eta.get(mid)
            cands = [t for t in eligible_scored_by_mat.get(mid, []) if not tier_a_only or t[7] == "A"]
            for _tr, _urg, _ord, _oid, _rid, d, est_refill, tier, impact_days in cands:
                if rem_m <= 0:
                    break
                take = min(rem_m, d.quantity)
                if take <= 0:
                    continue
                if tier == "A":
                    d_delay = 0
                    d_cost = Decimal(0)
                else:
                    d_delay = max(
                        impact_days,
                        _compute_order_delay_days(
                            d.order_requested_date,
                            as_of_date,
                            eta_m,
                            production_lead_days,
                            cost_params.unknown_eta_penalty_days,
                            is_fg_only=False,
                        ),
                    )
                    d_frac = take / (d.order_total_qty * per_u) if (d.order_total_qty * per_u) > 0 else Decimal(1)
                    d_profile = OrderProfile(
                        order_id=d.order_id,
                        customer_id=d.customer_id,
                        plant_id=d.plant_id,
                        priority=d.order_priority,
                        total_amount=d.order_total_amount,
                        requested_date=d.order_requested_date,
                        ordered_qty=d.order_total_qty,
                        status=d.order_status,
                    )
                    d_cost = compute_delay_cost_for_days(
                        d_profile, d_delay, d_frac, cost_params, donor_terms.get(d.customer_id), verified_signals
                    )
                donor_cost_by_order[d.order_id] = max(donor_cost_by_order.get(d.order_id, Decimal(0)), d_cost)
                chosen.append(
                    PreemptionMove(
                        ladder_step="L4",
                        resource_type="rm",
                        resource_id=mid,
                        donor_order_id=d.order_id,
                        donor_reservation_id=d.reservation_id,
                        stock_ref_id=d.stock_ref_id,
                        take_qty=take,
                        donor_urgency_daily=d.urgency_daily,
                        donor_requested_date=d.order_requested_date,
                        donor_delay_days=d_delay,
                        donor_delay_cost=d_cost,
                        tier=tier,
                        donor_impact_days=impact_days,
                        estimated_refill_date=est_refill,
                    )
                )
                rem_m -= take

        if not chosen:
            return [], {"passes": False}

        limiting_delays = [
            _compute_order_delay_days(
                new_order.requested_date,
                as_of_date,
                rm_inbound_eta.get(mid),
                production_lead_days,
                cost_params.unknown_eta_penalty_days,
                is_fg_only=False,
            )
            for mid in {m.resource_id for m in chosen}
        ]
        new_delay_days = max(limiting_delays) if limiting_delays else cost_params.unknown_eta_penalty_days
        new_frac = Decimal(extra_u) / new_order.ordered_qty if new_order.ordered_qty > 0 else Decimal(1)
        new_saved_cost = compute_delay_cost_for_days(
            new_order, new_delay_days, new_frac, cost_params, new_terms, verified_signals
        )
        total_donor_cost = sum(donor_cost_by_order.values(), Decimal(0))
        econ = check_preemption_net_saving(new_saved_cost, total_donor_cost, min_saving_pct)
        econ["tier"] = "A" if all(m.tier == "A" for m in chosen) else "B"
        econ["donor_impact_days"] = max((m.donor_impact_days for m in chosen), default=0)
        return chosen, econ

    chosen_all, econ_all = _attempt(extra_all, tier_a_only=False)
    if econ_all.get("passes") and chosen_all:
        return {"qty": Decimal(extra_all), "moves": chosen_all, "rejected_reasons": rejected_reasons, "economics": econ_all}

    extra_a = max(0, feasible_units_tier_a - l3_only_units)
    if extra_a > 0 and extra_a < extra_all:
        chosen_a, econ_a = _attempt(extra_a, tier_a_only=True)
        if econ_a.get("passes") and chosen_a:
            rejected_reasons.append({"order_id": "L4_TIER_B", "reservation_id": "", "reason": "tier_b_below_min_saving_pct"})
            return {"qty": Decimal(extra_a), "moves": chosen_a, "rejected_reasons": rejected_reasons, "economics": econ_a}

    rejected_reasons.append({"order_id": "L4_AGGREGATE", "reservation_id": "", "reason": "below_min_saving_pct"})
    return {"qty": Decimal(0), "moves": [], "rejected_reasons": rejected_reasons, "economics": econ_all if chosen_all else None}


@dataclass
class LadderItemContext:
    line: OrderLineInput
    snapshot: EvaluationSnapshot
    fg_donors: list[DonorReservation] = field(default_factory=list)
    rm_donors_by_mat: dict[str, list[DonorReservation]] = field(default_factory=dict)
    donor_terms: dict[str, CommercialTerms | None] = field(default_factory=dict)
    fg_replenish_eta: date | None = None
    rm_inbound_eta: dict[str, date | None] = field(default_factory=dict)
    blocked_donor_orders: set[str] = field(default_factory=set)


def _bucket_free_rm_by_material(rm_stock: list[StockBucket], as_of: date) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for b in rm_stock:
        if b.expiry_date is not None and b.expiry_date < as_of:
            continue
        out[b.material_id] = out.get(b.material_id, Decimal(0)) + b.net_available
    return out


def evaluate_item_ladder(
    item_ctx: LadderItemContext,
    order_profile: OrderProfile,
    new_terms: CommercialTerms | None,
    cost_params: CostParams,
    as_of_date: date,
    production_lead_days: int = 7,
    buffer_days: int = 3,
    allow_hard_reallocation: bool = False,
    preempt_min_saving_pct: Decimal = Decimal("5.0"),
    skip_steps: set[str] | None = None,
    verified_signals: list[VerifiedSignal] | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Run L1 -> L2 -> L3 -> L4 -> L5 down the entire ladder for a single order line item."""
    skips = {s.upper() for s in (skip_steps or set())}
    line = item_ctx.line
    snap = item_ctx.snapshot
    ordered = line.ordered_qty

    urgency_info = compute_order_urgency(order_profile, cost_params, new_terms, verified_signals)
    new_urg = to_decimal(urgency_info["daily_cost"])

    candidate_etas = [d for d in item_ctx.rm_inbound_eta.values() if d is not None]
    if item_ctx.fg_replenish_eta is not None:
        candidate_etas.append(item_ctx.fg_replenish_eta)
    earliest_date = min(candidate_etas) if candidate_etas else (as_of_date + timedelta(days=cost_params.unknown_eta_penalty_days))
    slack = compute_slack_days(line.requested_date, earliest_date, production_lead_days)

    # L1: Free FG (at target plant)
    fg_buckets = [b for b in snap.fg_stock if b.product_id == line.product_id and b.plant_id == snap.plant_id]
    free_fg_total = sum((b.net_available for b in fg_buckets), Decimal(0))
    l1_qty = min(ordered, max(Decimal(0), free_fg_total))
    rem = ordered - l1_qty

    # Precompute BOM + free RM so L2 can check free-RM rebuild refill ETA for Tier A donors
    bom = _select_active_bom(snap, line.product_id, line.bom_id)
    rm_plant_stock = [b for b in snap.rm_stock if b.plant_id == snap.plant_id]
    free_rm_by_mat = _bucket_free_rm_by_material(rm_plant_stock, snap.as_of)

    # L2: Preempt soft FG donors
    l2_res: dict[str, Any] = {"qty": Decimal(0), "moves": [], "rejected_reasons": [], "economics": None}
    if rem > 0 and "L2" not in skips:
        l2_res = _select_fg_preemption_moves(
            needed_qty=rem,
            new_order=order_profile,
            new_urgency_daily=new_urg,
            new_terms=new_terms,
            fg_donors=item_ctx.fg_donors,
            donor_terms=item_ctx.donor_terms,
            cost_params=cost_params,
            as_of_date=as_of_date,
            fg_replenish_eta=item_ctx.fg_replenish_eta,
            production_lead_days=production_lead_days,
            allow_hard_reallocation=allow_hard_reallocation,
            min_saving_pct=preempt_min_saving_pct,
            verified_signals=verified_signals,
            now_utc=now_utc,
            free_rm_by_mat=free_rm_by_mat,
            bom=bom,
            buffer_days=buffer_days,
            blocked_donor_orders=item_ctx.blocked_donor_orders or None,
        )
    l2_qty = to_decimal(l2_res["qty"])
    rem_after_l2 = rem - l2_qty

    l4_res: dict[str, Any] = {"qty": Decimal(0), "moves": [], "rejected_reasons": [], "economics": None}
    if rem_after_l2 > 0 and "L4" not in skips and bom is not None:
        l4_res = _select_rm_preemption_moves(
            needed_build_qty=rem_after_l2,
            bom=bom,
            free_rm_by_mat=free_rm_by_mat,
            new_order=order_profile,
            new_urgency_daily=new_urg,
            new_terms=new_terms,
            rm_donors_by_mat=item_ctx.rm_donors_by_mat,
            donor_terms=item_ctx.donor_terms,
            cost_params=cost_params,
            as_of_date=as_of_date,
            rm_inbound_eta=item_ctx.rm_inbound_eta,
            production_lead_days=production_lead_days,
            allow_hard_reallocation=allow_hard_reallocation,
            min_saving_pct=preempt_min_saving_pct,
            verified_signals=verified_signals,
            now_utc=now_utc,
            blocked_donor_orders=item_ctx.blocked_donor_orders or None,
        )
    l4_qty = to_decimal(l4_res["qty"])

    free_rm_demand = max(Decimal(0), rem_after_l2 - l4_qty)
    l3_qty = Decimal(0)
    l5_shortfall_qty = Decimal(0)
    shortfalls: list[dict[str, Any]] = []
    limiting: list[str] = []
    rm_reservations: list[dict[str, Any]] = []
    exceptions: list[str] = []

    if free_rm_demand > 0:
        free_engine_snap = EvaluationSnapshot(
            plant_id=snap.plant_id,
            as_of=snap.as_of,
            fg_stock=[],  # L1 FG already accounted above
            rm_stock=snap.rm_stock,
            boms=snap.boms,
            material_names=snap.material_names,
            material_uoms=snap.material_uoms,
            supplier_approved_materials=snap.supplier_approved_materials,
            production_lead_days=production_lead_days,
            buffer_days=buffer_days,
        )
        eval_line = OrderLineInput(
            order_item_id=line.order_item_id,
            product_id=line.product_id,
            sku=line.sku,
            ordered_qty=free_rm_demand,
            requested_date=line.requested_date,
            bom_id=line.bom_id,
            plant_id=line.plant_id,
        )
        _, item_results, _, _ = InventoryEngine.evaluate_order(order_profile.order_id, [eval_line], free_engine_snap)
        if item_results:
            ir = item_results[0]
            l3_qty = to_decimal(ir.lot_a["qty"])
            l5_shortfall_qty = to_decimal(ir.lot_b["qty"])
            shortfalls = ir.lot_b["shortfalls"]
            limiting = ir.limiting_materials
            rm_reservations = ir.lot_a["reserved"]
            exceptions = ir.exceptions

    steps_summary = [
        {"step": "L1", "label": "free_fg", "qty": float(l1_qty), "status": "auto_reserved" if l1_qty > 0 else "none"},
        {
            "step": "L2",
            "label": "preempt_soft_fg",
            "qty": float(l2_qty),
            "status": "skipped" if "L2" in skips else ("pending_approval" if l2_qty > 0 else "none"),
            "economics": l2_res["economics"],
            "rejected_donors": l2_res["rejected_reasons"],
            "moves": [
                {
                    "donor_order_id": m.donor_order_id,
                    "donor_reservation_id": m.donor_reservation_id,
                    "resource_id": m.resource_id,
                    "take_qty": float(m.take_qty),
                    "donor_urgency_daily": float(m.donor_urgency_daily),
                    "donor_delay_days": m.donor_delay_days,
                    "donor_delay_cost": float(m.donor_delay_cost),
                    "tier": m.tier,
                    "donor_impact_days": m.donor_impact_days,
                    "estimated_refill_date": m.estimated_refill_date.isoformat() if m.estimated_refill_date else None,
                }
                for m in l2_res["moves"]
            ],
        },
        {"step": "L3", "label": "free_rm_build", "qty": float(l3_qty), "status": "auto_reserved" if l3_qty > 0 else "none"},
        {
            "step": "L4",
            "label": "preempt_soft_rm",
            "qty": float(l4_qty),
            "status": "skipped" if "L4" in skips else ("pending_approval" if l4_qty > 0 else "none"),
            "economics": l4_res["economics"],
            "rejected_donors": l4_res["rejected_reasons"],
            "moves": [
                {
                    "donor_order_id": m.donor_order_id,
                    "donor_reservation_id": m.donor_reservation_id,
                    "resource_id": m.resource_id,
                    "take_qty": float(m.take_qty),
                    "donor_urgency_daily": float(m.donor_urgency_daily),
                    "donor_delay_days": m.donor_delay_days,
                    "donor_delay_cost": float(m.donor_delay_cost),
                    "tier": m.tier,
                    "donor_impact_days": m.donor_impact_days,
                    "estimated_refill_date": m.estimated_refill_date.isoformat() if m.estimated_refill_date else None,
                }
                for m in l4_res["moves"]
            ],
        },
        {
            "step": "L5",
            "label": "partial_rm_or_rfq",
            "qty": float(l5_shortfall_qty),
            "status": "rfq_shortfall" if l5_shortfall_qty > 0 else "none",
        },
    ]

    return {
        "order_item_id": line.order_item_id,
        "product_id": line.product_id,
        "sku": line.sku,
        "ordered_qty": ordered,
        "urgency": urgency_info,
        "slack_days": slack,
        "l1_qty": l1_qty,
        "l2_qty": l2_qty,
        "l3_qty": l3_qty,
        "l4_qty": l4_qty,
        "l5_shortfall_qty": l5_shortfall_qty,
        "l2_result": l2_res,
        "l4_result": l4_res,
        "rm_reservations": rm_reservations,
        "shortfalls": shortfalls,
        "limiting_materials": limiting,
        "exceptions": exceptions,
        "bom_id": bom.bom_id if bom else None,
        "bom_version": bom.version if bom else None,
        "ladder_steps": steps_summary,
    }
