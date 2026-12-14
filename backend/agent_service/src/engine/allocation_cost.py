"""Deterministic cost model, constraint validator, heuristic baselines, and PuLP CBC MILP solver.

All monetary values, quantities, and penalties use exact Decimal arithmetic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import pulp  # type: ignore[import-untyped]

from src.engine.inventory_engine import to_decimal

TWO_DP = Decimal("0.01")
THREE_DP = Decimal("0.001")


def round_money(val: Decimal) -> Decimal:
    return val.quantize(TWO_DP, rounding=ROUND_HALF_UP)


@dataclass
class CostParams:
    delay_cost_pct_of_order_value_per_day: Decimal = Decimal("0.0005")
    line_stop_cost_per_day: Decimal = Decimal(500000)
    unknown_eta_penalty_days: int = 14
    expedite_cost_pct: Decimal = Decimal("0.02")
    strategic_weight: Decimal = Decimal("1.5")
    key_weight: Decimal = Decimal("1.2")
    standard_weight: Decimal = Decimal("1.0")
    high_priority_weight: Decimal = Decimal("1.3")

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CostParams:
        return cls(
            delay_cost_pct_of_order_value_per_day=to_decimal(d.get("delay_cost_pct_of_order_value_per_day"), Decimal("0.0005")),
            line_stop_cost_per_day=to_decimal(d.get("line_stop_cost_per_day"), Decimal(500000)),
            unknown_eta_penalty_days=int(to_decimal(d.get("unknown_eta_penalty_days"), Decimal(14))),
            expedite_cost_pct=to_decimal(d.get("expedite_cost_pct"), Decimal("0.02")),
            strategic_weight=to_decimal(d.get("strategic_weight"), Decimal("1.5")),
            key_weight=to_decimal(d.get("key_weight"), Decimal("1.2")),
            standard_weight=to_decimal(d.get("standard_weight"), Decimal("1.0")),
            high_priority_weight=to_decimal(d.get("high_priority_weight"), Decimal("1.3")),
        )


@dataclass
class CommercialTerms:
    customer_id: str
    customer_tier: str = "standard"
    late_penalty_pct_per_day: Decimal = Decimal(0)
    penalty_cap_pct: Decimal = Decimal(0)
    grace_days: int = 0
    line_stop_clause: bool = False
    is_synthetic: bool = True


@dataclass
class SubstituteDef:
    substitute_id: str
    material_id: str
    substitute_material_id: str
    product_id: str | None
    conversion_ratio: Decimal
    max_substitution_pct: Decimal
    cost_delta_per_unit: Decimal
    requires_customer_approval: bool
    valid_from: date | None
    valid_to: date | None
    sub_available_qty: Decimal


@dataclass
class OrderDemand:
    order_id: str
    customer_id: str
    product_id: str
    priority: str
    total_amount: Decimal
    requested_date: date
    created_at: str
    material_demands: dict[str, Decimal]
    soft_held: dict[str, Decimal] = field(default_factory=dict)
    hard_held: dict[str, Decimal] = field(default_factory=dict)
    status: str = "confirmed"


@dataclass
class VerifiedSignal:
    order_id: str
    signal_type: str
    evidence: str
    confidence: float


@dataclass
class ConflictContext:
    conflict_id: str
    plant_id: str
    as_of_date: date
    production_lead_days: int
    orders: list[OrderDemand]
    movable_pool: dict[str, Decimal]
    inbound_eta: dict[str, date | None]
    terms: dict[str, CommercialTerms | None]
    substitutes: list[SubstituteDef]
    cost_params: CostParams
    verified_signals: list[VerifiedSignal] = field(default_factory=list)
    signal_min_confidence: float = 0.8
    started_order_ids: set[str] = field(default_factory=set)
    hard_reserved_orders: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    soft_reservations_by_mat_order: dict[str, dict[str, Decimal]] = field(default_factory=dict)


def _valid_substitutes_for(
    ctx: ConflictContext,
    material_id: str,
    product_id: str,
    allow_needs_approval: bool = True,
) -> list[SubstituteDef]:
    out = []
    for s in ctx.substitutes:
        if s.material_id != material_id:
            continue
        if s.product_id is not None and s.product_id != product_id:
            continue
        if s.valid_from is not None and ctx.as_of_date < s.valid_from:
            continue
        if s.valid_to is not None and ctx.as_of_date > s.valid_to:
            continue
        if not allow_needs_approval and s.requires_customer_approval:
            continue
        out.append(s)
    return out


def compute_order_delay_days(
    ctx: ConflictContext,
    order: OrderDemand,
    short_materials: list[str],
) -> tuple[int, list[str]]:
    """Compute delay days when an order has shortfall on one or more materials."""
    if not short_materials:
        return 0, []
    max_delay = 0
    flags: list[str] = []
    for mid in short_materials:
        eta = ctx.inbound_eta.get(mid)
        if eta is None:
            d = ctx.cost_params.unknown_eta_penalty_days
            flags.append(f"unknown_eta:{mid}")
        else:
            ready_date = eta + timedelta(days=ctx.production_lead_days)
            d = max(0, (ready_date - order.requested_date).days)
        max_delay = max(max_delay, d)
    return max_delay, flags


def compute_order_unit_delay_cost_rate(
    ctx: ConflictContext,
    order: OrderDemand,
    delay_days: int,
) -> tuple[Decimal, dict[str, Decimal]]:
    """Compute cost at 100% shortfall (multiply by short_fraction for partial shortfall)."""
    terms = ctx.terms.get(order.customer_id)
    if delay_days <= 0:
        return Decimal(0), {
            "late_penalty": Decimal(0),
            "delay_cost": Decimal(0),
            "line_stop_cost": Decimal(0),
            "tier_weight": Decimal(1),
            "priority_weight": Decimal(1),
        }

    cp = ctx.cost_params
    tier = terms.customer_tier if terms else "standard"
    if tier == "strategic":
        tier_weight = cp.strategic_weight
    elif tier == "key":
        tier_weight = cp.key_weight
    else:
        tier_weight = cp.standard_weight

    prio_weight = cp.high_priority_weight if order.priority.lower() == "high" else Decimal(1)

    # 1. Late penalty
    late_penalty = Decimal(0)
    if terms and terms.late_penalty_pct_per_day > 0:
        billable_days = max(0, delay_days - terms.grace_days)
        raw_pct = (terms.late_penalty_pct_per_day / Decimal(100)) * Decimal(billable_days)
        cap_pct = terms.penalty_cap_pct / Decimal(100)
        eff_pct = min(cap_pct, raw_pct) if cap_pct > 0 else raw_pct
        late_penalty = eff_pct * order.total_amount

    # 2. Delay cost
    delay_cost = cp.delay_cost_pct_of_order_value_per_day * Decimal(delay_days) * order.total_amount

    # 3. Line-stop cost (contract clause OR high-confidence verified line_stop risk signal)
    has_signal_line_stop = any(
        sig.order_id == order.order_id
        and sig.signal_type == "line_stop"
        and sig.confidence >= ctx.signal_min_confidence
        for sig in ctx.verified_signals
    )
    has_line_stop = (terms.line_stop_clause if terms else False) or has_signal_line_stop
    line_stop_cost = (cp.line_stop_cost_per_day * Decimal(delay_days)) if has_line_stop else Decimal(0)

    weighted = (late_penalty + delay_cost + line_stop_cost) * tier_weight * prio_weight
    return weighted, {
        "late_penalty": late_penalty,
        "delay_cost": delay_cost,
        "line_stop_cost": line_stop_cost,
        "tier_weight": tier_weight,
        "priority_weight": prio_weight,
    }


def evaluate_allocation_option(
    ctx: ConflictContext,
    allocations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate an allocation option against hard physical/substitute constraints and compute exact Decimal cost."""
    errors: list[str] = []
    flags: list[str] = []
    needs_confirmation: list[str] = []

    order_map = {o.order_id: o for o in ctx.orders}
    seen_pairs: set[tuple[str, str]] = set()

    mat_stock_used: dict[str, Decimal] = {m: Decimal(0) for m in ctx.movable_pool}
    sub_stock_used: dict[str, Decimal] = {}
    moved_out_by_mat_order: dict[tuple[str, str], Decimal] = {}

    # Track per-(order, mat) results
    alloc_lookup: dict[tuple[str, str], dict[str, Any]] = {}

    for entry in allocations:
        if not isinstance(entry, dict):
            errors.append(f"Each allocation entry must be a JSON object, got {type(entry).__name__}: {entry!r}")
            continue
        oid = str(entry.get("order_id", "")).strip()
        mid = str(entry.get("material_id", "")).strip()

        if oid not in order_map:
            if oid in ctx.started_order_ids or any(oid in d for d in ctx.hard_reserved_orders.values()):
                errors.append(f"Immovable order '{oid}' cannot be modified or allocated in conflict.")
            else:
                errors.append(f"Unknown order_id '{oid}' in allocations.")
            continue

        ord_obj = order_map[oid]
        if mid not in ord_obj.material_demands:
            errors.append(f"Order '{oid}' does not require scarce material '{mid}'.")
            continue

        if (oid, mid) in seen_pairs:
            errors.append(f"Duplicate allocation entry for ({oid}, {mid}).")
            continue
        seen_pairs.add((oid, mid))

        from_stock = to_decimal(entry.get("from_stock_qty", 0))
        shortfall = to_decimal(entry.get("shortfall_qty", 0))
        if from_stock < 0 or shortfall < 0:
            errors.append(f"Negative quantity in allocation for ({oid}, {mid}).")
            continue

        raw_sub = entry.get("substitute")
        if raw_sub is not None and not isinstance(raw_sub, dict):
            errors.append(f"substitute for ({oid}, {mid}) must be an object or null, got {type(raw_sub).__name__}.")
            sub_info: dict[str, Any] = {}
        else:
            sub_info = raw_sub or {}
        sub_id = sub_info.get("substitute_id")
        sub_mat_id = sub_info.get("substitute_material_id")
        sub_qty = to_decimal(sub_info.get("qty", 0))

        sub_base_equiv = Decimal(0)
        sub_cost = Decimal(0)

        if sub_qty < 0:
            errors.append(f"Negative substitute qty for ({oid}, {mid}).")
            continue

        if sub_qty > 0:
                valid_subs = _valid_substitutes_for(ctx, mid, ord_obj.product_id, allow_needs_approval=True)
                matched_sub = next(
                    (
                        s for s in valid_subs
                        if (not sub_id or s.substitute_id == sub_id)
                        and (not sub_mat_id or s.substitute_material_id == sub_mat_id)
                    ),
                    None,
                )
                if matched_sub is None:
                    errors.append(
                        f"Unapproved, expired, or invalid substitute ({sub_id}/{sub_mat_id}) "
                        f"for material '{mid}' on product '{ord_obj.product_id}'."
                    )
                else:
                    sub_base_equiv = (sub_qty / matched_sub.conversion_ratio).quantize(THREE_DP, rounding=ROUND_HALF_UP)
                    req_qty = ord_obj.material_demands[mid]
                    max_sub_base = (req_qty * matched_sub.max_substitution_pct / Decimal(100)).quantize(THREE_DP)
                    if sub_base_equiv > max_sub_base + Decimal("0.01"):
                        errors.append(
                            f"Substitute base quantity {sub_base_equiv} exceeds max_substitution_pct "
                            f"({matched_sub.max_substitution_pct}% -> {max_sub_base}) for ({oid}, {mid})."
                        )
                    sub_stock_used[matched_sub.substitute_material_id] = (
                        sub_stock_used.get(matched_sub.substitute_material_id, Decimal(0)) + sub_qty
                    )
                    if sub_stock_used[matched_sub.substitute_material_id] > matched_sub.sub_available_qty:
                        errors.append(
                            f"Substitute material '{matched_sub.substitute_material_id}' demand "
                            f"{sub_stock_used[matched_sub.substitute_material_id]} exceeds plant available "
                            f"{matched_sub.sub_available_qty}."
                        )
                    sub_cost = sub_qty * matched_sub.cost_delta_per_unit
                    if matched_sub.requires_customer_approval:
                        needs_confirmation.append(f"customer approval for substitute {matched_sub.substitute_id}")
                        flags.append(f"requires_customer_approval:{matched_sub.substitute_id}")

        req_qty = ord_obj.material_demands[mid]
        total_covered_plus_short = from_stock + sub_base_equiv + shortfall
        if abs(total_covered_plus_short - req_qty) > Decimal("0.01"):
            errors.append(
                f"Conservation error for ({oid}, {mid}): from_stock({from_stock}) + "
                f"sub_equiv({sub_base_equiv}) + shortfall({shortfall}) != required({req_qty})."
            )

        mat_stock_used[mid] = mat_stock_used.get(mid, Decimal(0)) + from_stock

        # Validate moved_from_orders references soft non-started orders only
        moved_list = entry.get("moved_from_orders") or []
        if not isinstance(moved_list, list):
            errors.append(f"moved_from_orders for ({oid}, {mid}) must be a list of {{\"order_id\": ..., \"qty\": ...}} objects.")
            moved_list = []
        for mv in moved_list:
            if not isinstance(mv, dict):
                errors.append(
                    f"moved_from_orders entries must be objects like {{\"order_id\": \"SO-...\", \"qty\": 100}}, got {type(mv).__name__} ({mv!r})."
                )
                continue
            src_oid = str(mv.get("order_id") or mv.get("from_order_id") or "").strip()
            mv_qty = to_decimal(mv.get("qty", 0))
            if mv_qty <= 0:
                continue
            if src_oid in ctx.started_order_ids:
                errors.append(f"Cannot move reservation from started/in-production order '{src_oid}'.")
                continue
            if src_oid in ctx.hard_reserved_orders.get(mid, {}):
                errors.append(f"Cannot move hard reservation from order '{src_oid}' on material '{mid}'.")
                continue
            soft_avail = ctx.soft_reservations_by_mat_order.get(mid, {}).get(src_oid, Decimal(0))
            if soft_avail <= 0:
                errors.append(f"Order '{src_oid}' holds no movable soft reservation on material '{mid}'.")
                continue
            moved_out_by_mat_order[(mid, src_oid)] = moved_out_by_mat_order.get((mid, src_oid), Decimal(0)) + mv_qty
            if moved_out_by_mat_order[(mid, src_oid)] > soft_avail:
                errors.append(
                    f"Moved qty {moved_out_by_mat_order[(mid, src_oid)]} from '{src_oid}' "
                    f"exceeds its soft reservation {soft_avail} on '{mid}'."
                )

        alloc_lookup[(oid, mid)] = {
            "from_stock_qty": from_stock,
            "sub_base_equiv": sub_base_equiv,
            "shortfall_qty": shortfall,
            "sub_cost": sub_cost,
        }

    # Verify all (order, material) pairs in conflict are accounted for
    for ord_obj in ctx.orders:
        for mid in ord_obj.material_demands:
            if (ord_obj.order_id, mid) not in alloc_lookup:
                errors.append(f"Missing allocation entry for ({ord_obj.order_id}, {mid}).")

    # Verify material pool limits
    for mid, used in mat_stock_used.items():
        pool_limit = ctx.movable_pool.get(mid, Decimal(0))
        if used > pool_limit + Decimal("0.01"):
            errors.append(f"Material '{mid}' allocated {used} exceeds movable pool {pool_limit}.")

    # Verify missing commercial terms check
    for ord_obj in ctx.orders:
        if ctx.terms.get(ord_obj.customer_id) is None:
            flag = f"missing_commercial_terms:{ord_obj.customer_id}"
            if flag not in flags:
                flags.append(flag)

    # Compute per-order costs and delay days
    per_order_cost: dict[str, float] = {}
    per_order_breakdown: dict[str, dict[str, Any]] = {}
    delay_days_map: dict[str, int] = {}
    total_cost = Decimal(0)

    for ord_obj in ctx.orders:
        short_mats: list[str] = []
        max_short_frac = Decimal(0)
        order_sub_cost = Decimal(0)

        for mid, req_qty in ord_obj.material_demands.items():
            rec = alloc_lookup.get((ord_obj.order_id, mid))
            if not rec:
                short_mats.append(mid)
                max_short_frac = Decimal(1)
                continue
            sf = rec["shortfall_qty"]
            order_sub_cost += rec["sub_cost"]
            if sf > Decimal(0):
                short_mats.append(mid)
                frac = min(Decimal(1), sf / req_qty) if req_qty > 0 else Decimal(0)
                max_short_frac = max(max_short_frac, frac)

        d_days, eta_flags = compute_order_delay_days(ctx, ord_obj, short_mats)
        for fl in eta_flags:
            if fl not in flags:
                flags.append(fl)

        delay_days_map[ord_obj.order_id] = d_days
        full_delay_cost, comp = compute_order_unit_delay_cost_rate(ctx, ord_obj, d_days)
        order_delay_cost = full_delay_cost * max_short_frac
        order_total = round_money(order_delay_cost + order_sub_cost)
        per_order_cost[ord_obj.order_id] = float(order_total)
        per_order_breakdown[ord_obj.order_id] = {
            "total_cost": float(order_total),
            "delay_cost_component": float(round_money(order_delay_cost)),
            "substitute_cost": float(round_money(order_sub_cost)),
            "delay_days": d_days,
            "short_fraction": float(round_money(max_short_frac)),
            "tier_weight": float(comp["tier_weight"]),
            "priority_weight": float(comp["priority_weight"]),
        }
        total_cost += order_total

    total_cost = round_money(total_cost)

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "per_order_cost": per_order_cost,
        "per_order_breakdown": per_order_breakdown,
        "total_cost": float(total_cost),
        "delay_days": delay_days_map,
        "flags": sorted(set(flags)),
        "needs_planner_confirmation": sorted(set(needs_confirmation)),
    }


def _build_greedy_baseline(
    ctx: ConflictContext,
    sorted_orders: list[OrderDemand],
    label: str,
) -> dict[str, Any]:
    """Allocate scarce materials greedily following a deterministic order ranking (no substitutes)."""
    rem_pool = {m: ctx.movable_pool[m] for m in ctx.movable_pool}
    allocations: list[dict[str, Any]] = []

    # Precompute allocated amounts per (order, material)
    temp_alloc: dict[tuple[str, str], Decimal] = {}
    for ord_obj in sorted_orders:
        # For multi-material orders, allocate min fulfillable ratio across its materials so we don't waste partial stock
        max_fulfillable_frac = Decimal(1)
        for mid, req_qty in ord_obj.material_demands.items():
            if req_qty > 0:
                avail = rem_pool.get(mid, Decimal(0))
                frac = min(Decimal(1), avail / req_qty)
                max_fulfillable_frac = min(max_fulfillable_frac, frac)

        for mid, req_qty in ord_obj.material_demands.items():
            alloc = (req_qty * max_fulfillable_frac).quantize(THREE_DP, rounding=ROUND_HALF_UP)
            # If integer exact, keep clean integer
            if req_qty == req_qty.to_integral_value() and rem_pool.get(mid, Decimal(0)) == rem_pool.get(mid, Decimal(0)).to_integral_value():
                alloc = (req_qty * max_fulfillable_frac).to_integral_value()
            alloc = min(alloc, rem_pool.get(mid, Decimal(0)), req_qty)
            rem_pool[mid] = rem_pool.get(mid, Decimal(0)) - alloc
            temp_alloc[(ord_obj.order_id, mid)] = alloc

    for ord_obj in ctx.orders:
        for mid, req_qty in ord_obj.material_demands.items():
            from_stk = temp_alloc[(ord_obj.order_id, mid)]
            short = req_qty - from_stk
            allocations.append({
                "order_id": ord_obj.order_id,
                "material_id": mid,
                "from_stock_qty": float(from_stk),
                "substitute": {"substitute_id": None, "substitute_material_id": None, "qty": 0.0},
                "moved_from_orders": [],
                "shortfall_qty": float(short),
            })

    eval_res = evaluate_allocation_option(ctx, allocations)
    return {
        "strategy": label,
        "total_cost": eval_res["total_cost"],
        "per_order_cost": eval_res["per_order_cost"],
        "delay_days": eval_res["delay_days"],
        "allocations": allocations,
    }


def solve_milp_optimum(
    ctx: ConflictContext,
    allow_needs_approval_subs: bool = True,
) -> dict[str, Any]:
    """Compute exact global optimum over the cost model using PuLP CBC MILP solver."""
    prob = pulp.LpProblem("ScarceMaterialAllocation", pulp.LpMinimize)

    # Deterministic tie-break ordering: requested_date ASC, created_at ASC, order_id ASC
    ranked_orders = sorted(
        ctx.orders,
        key=lambda o: (o.requested_date, o.created_at, o.order_id),
    )
    rank_idx = {o.order_id: idx for idx, o in enumerate(ranked_orders)}

    # Check if all quantities are integral so we can use Integer vs Continuous appropriately
    all_integral = all(
        v == v.to_integral_value()
        for v in ctx.movable_pool.values()
    ) and all(
        q == q.to_integral_value()
        for o in ctx.orders
        for q in o.material_demands.values()
    )
    var_cat = pulp.LpInteger if all_integral else pulp.LpContinuous

    x_stock: dict[tuple[str, str], pulp.LpVariable] = {}
    s_short: dict[tuple[str, str], pulp.LpVariable] = {}
    y_sub: dict[tuple[str, str, str], pulp.LpVariable] = {}
    z_short_frac: dict[str, pulp.LpVariable] = {}

    obj_terms = []

    sub_map: dict[tuple[str, str], list[SubstituteDef]] = {}
    for o in ctx.orders:
        z = pulp.LpVariable(f"short_frac_{o.order_id}", lowBound=0, upBound=1, cat=pulp.LpContinuous)
        z_short_frac[o.order_id] = z

        # Full-order delay cost rate if 100% short
        d_days, _ = compute_order_delay_days(ctx, o, list(o.material_demands.keys()))
        full_delay_cost, _ = compute_order_unit_delay_cost_rate(ctx, o, d_days)
        # Micro tie-breaker gives earlier ranked orders priority (higher cost to short rank 0)
        tie_eps = 1e-4 * (len(ranked_orders) - rank_idx[o.order_id])
        obj_terms.append((float(full_delay_cost) + tie_eps) * z)

        for mid, req_qty in o.material_demands.items():
            req_f = float(req_qty)
            x = pulp.LpVariable(f"stk_{o.order_id}_{mid}", lowBound=0, upBound=req_f, cat=var_cat)
            sh = pulp.LpVariable(f"sh_{o.order_id}_{mid}", lowBound=0, upBound=req_f, cat=var_cat)
            x_stock[(o.order_id, mid)] = x
            s_short[(o.order_id, mid)] = sh

            # Link short fraction: z >= sh / req_qty
            if req_f > 0:
                prob += (z >= sh * (1.0 / req_f), f"link_frac_{o.order_id}_{mid}")

            subs = _valid_substitutes_for(ctx, mid, o.product_id, allow_needs_approval=allow_needs_approval_subs)
            sub_map[(o.order_id, mid)] = subs
            sub_base_terms = []
            for sdef in subs:
                max_sub_base = float(req_qty * sdef.max_substitution_pct / Decimal(100))
                max_sub_qty = min(max_sub_base * float(sdef.conversion_ratio), float(sdef.sub_available_qty))
                yv = pulp.LpVariable(
                    f"sub_{o.order_id}_{mid}_{sdef.substitute_id}",
                    lowBound=0,
                    upBound=max_sub_qty,
                    cat=var_cat,
                )
                y_sub[(o.order_id, mid, sdef.substitute_id)] = yv
                sub_base_terms.append(yv * (1.0 / float(sdef.conversion_ratio)))
                obj_terms.append(float(sdef.cost_delta_per_unit) * yv)

            # Restrict max substitution pct per (order, material) across all substitutes
            if sub_base_terms:
                prob += (pulp.lpSum(sub_base_terms) <= float(req_qty), f"max_sub_{o.order_id}_{mid}")

            # Conservation constraint
            prob += (x + pulp.lpSum(sub_base_terms) + sh == req_f, f"cons_{o.order_id}_{mid}")

    # Movable pool constraints per scarce material
    for mid, pool_qty in ctx.movable_pool.items():
        terms = [x_stock[(o.order_id, mid)] for o in ctx.orders if (o.order_id, mid) in x_stock]
        if terms:
            prob += (pulp.lpSum(terms) <= float(pool_qty), f"pool_{mid}")

    # Substitute material plant inventory limits
    sub_mat_terms: dict[str, list[pulp.LpVariable]] = {}
    sub_mat_cap: dict[str, float] = {}
    for (oid, mid, sid), yv in y_sub.items():
        sdef = next(s for s in sub_map[(oid, mid)] if s.substitute_id == sid)
        sub_mat_terms.setdefault(sdef.substitute_material_id, []).append(yv)
        sub_mat_cap[sdef.substitute_material_id] = float(sdef.sub_available_qty)

    for smid, ylist in sub_mat_terms.items():
        prob += (pulp.lpSum(ylist) <= sub_mat_cap[smid], f"sub_pool_{smid}")

    prob += pulp.lpSum(obj_terms)
    status = prob.solve(pulp.PULP_CBC_CMD(msg=False))
    if pulp.LpStatus[status] != "Optimal":
        raise RuntimeError(f"PuLP solver did not reach Optimal status: {pulp.LpStatus[status]}")

    allocations: list[dict[str, Any]] = []
    for o in ctx.orders:
        for mid, req_qty in o.material_demands.items():
            xv = float(pulp.value(x_stock[(o.order_id, mid)]) or 0.0)
            shv = float(pulp.value(s_short[(o.order_id, mid)]) or 0.0)
            chosen_sub: dict[str, Any] = {"substitute_id": None, "substitute_material_id": None, "qty": 0.0}
            for sdef in sub_map[(o.order_id, mid)]:
                yv = float(pulp.value(y_sub[(o.order_id, mid, sdef.substitute_id)]) or 0.0)
                if yv > 1e-6:
                    chosen_sub = {
                        "substitute_id": sdef.substitute_id,
                        "substitute_material_id": sdef.substitute_material_id,
                        "qty": round(yv, 3),
                    }
                    break
            if all_integral:
                xv = round(xv)
                shv = round(shv)
                if chosen_sub["qty"]:
                    chosen_sub["qty"] = round(chosen_sub["qty"])
            allocations.append({
                "order_id": o.order_id,
                "material_id": mid,
                "from_stock_qty": xv,
                "substitute": chosen_sub,
                "moved_from_orders": [],
                "shortfall_qty": shv,
            })

    eval_res = evaluate_allocation_option(ctx, allocations)
    return {
        "strategy": "solver_optimum" if allow_needs_approval_subs else "solver_optimum_committable",
        "total_cost": eval_res["total_cost"],
        "per_order_cost": eval_res["per_order_cost"],
        "delay_days": eval_res["delay_days"],
        "flags": eval_res["flags"],
        "needs_planner_confirmation": eval_res["needs_planner_confirmation"],
        "allocations": allocations,
    }


def compute_all_baselines(ctx: ConflictContext) -> dict[str, Any]:
    """Compute all 4 deterministic baselines: FCFS, Priority-First, EDD, and PuLP Solver Optimum."""
    fcfs_order = sorted(ctx.orders, key=lambda o: (o.created_at, o.order_id))
    prio_order = sorted(
        ctx.orders,
        key=lambda o: (0 if o.priority.lower() == "high" else 1, o.requested_date, o.created_at, o.order_id),
    )
    edd_order = sorted(ctx.orders, key=lambda o: (o.requested_date, o.created_at, o.order_id))

    fcfs = _build_greedy_baseline(ctx, fcfs_order, "fcfs")
    prio = _build_greedy_baseline(ctx, prio_order, "priority_first")
    edd = _build_greedy_baseline(ctx, edd_order, "earliest_due_date")
    solver_opt = solve_milp_optimum(ctx, allow_needs_approval_subs=True)
    solver_comm = solve_milp_optimum(ctx, allow_needs_approval_subs=False)

    best_heuristic_cost = min(fcfs["total_cost"], prio["total_cost"], edd["total_cost"])

    return {
        "fcfs": fcfs,
        "priority_first": prio,
        "earliest_due_date": edd,
        "solver_optimum": solver_opt,
        "solver_optimum_committable": solver_comm,
        "best_baseline_cost": best_heuristic_cost,
        "tie_break_rule": "requested_date ASC, created_at ASC, order_id ASC",
    }
