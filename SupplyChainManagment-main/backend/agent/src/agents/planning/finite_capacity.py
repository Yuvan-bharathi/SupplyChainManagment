"""Finite-capacity, routing-aware planning provider (MILP) behind the stable ``PlanningProvider`` contract.

Selected with ``PLANNING_PROVIDER=finite_capacity``. Compared with the dummy greedy scheduler it:

* schedules all lots of a request **jointly**, minimising total completion time with a heavy
  penalty for every working day a lot finishes after its target date;
* follows each product's **routing** (``scm.product_routings``, migration 051): ordered steps, each
  loading its own work center by ``load_factor`` capacity units per product unit, with ``lag_days``
  working days before the next step may consume that output;
* respects per-work-center, per-day capacity = calendar available - planned - tentative load held
  by other orders (falling back to ``work_centers.daily_capacity`` where the calendar has no row);
* products **without** a routing use the standard routing (one step that loads every work center
  of the plant on the production day) and say so in ``assumptions``. This is the default, not a gap:
  932 of 1,073 completed work orders (87%) finished the day they started and 99.6% within 2 days,
  so routings are only needed for products that really take several days;
* is deterministic, time-boxed (``PLANNING_SOLVER_SECONDS``) and falls back to the dummy provider
  when the solver is unavailable or errors - it never blocks orders.
"""

from __future__ import annotations

import json
import uuid
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from src.agents.planning.provider import (
    DummyCapacityPlanningProvider,
    PlanningFlag,
    PlanningLotResult,
    PlanningProvider,
    PlanningRequest,
    PlanningResponse,
    ScheduleSlot,
    release_tentative_load_for_order,
)
from src.data.backend import is_hybrid
from src.db.resilience import run_with_operror_retry
from src.engine.calendar_utils import is_working_day, load_date_parameters, next_working_day
from src.engine.inventory_engine import current_plant_date, parse_date
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import get_inv_connection, reset_inv_pool

logger = setup_logger("planning.finite_capacity")

LATE_PENALTY = 25.0  # per lot per working day beyond target, relative to 1.0 per day of completion time
PLANT = "__PLANT__"  # pseudo work center used by the scalar-capacity helper


@dataclass(frozen=True)
class Step:
    """One routing operation: capacity units consumed per product unit on each work center it loads."""

    loads: dict[str, float]
    lag_days: int = 0
    label: str = ""

    @property
    def primary_wc(self) -> str:
        return next(iter(self.loads)) if len(self.loads) == 1 else ""


@dataclass(frozen=True)
class LotSpec:
    lot_id: str
    qty: float
    release: date
    target: date | None
    steps: tuple[Step, ...] = ()


@dataclass
class LotPlan:
    lot_id: str
    slots: list[tuple[date, float]]  # final-step output per day (finished units)
    finish: date | None
    remaining: float
    step_slots: list[list[tuple[date, float]]] = field(default_factory=list)


class SolverUnavailableError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Pure solver
# ---------------------------------------------------------------------------


def _solver(pulp: Any, time_limit_s: int) -> Any:
    """Prefer COIN_CMD (PuLP >= 3.3 with pulp[cbc]); fall back to the bundled CBC."""
    try:
        coin = pulp.COIN_CMD(msg=False, timeLimit=time_limit_s)
        if coin.available():
            return coin
    except Exception as exc:  # noqa: BLE001 - COIN_CMD missing in older PuLP builds
        logger.debug(f"COIN_CMD unavailable ({exc}); using bundled CBC.")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        return pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit_s)


def solve_routed_schedule(lots: list[LotSpec], days: list[date], wc_capacity: dict[tuple[str, date], float],
                          time_limit_s: int = 10) -> dict[str, LotPlan]:
    """Joint routed schedule.

    Variables per lot l, step k, day d: x (units processed) and c (cumulative, c[d] = c[d-1] + x[d]).
    Precedence: c[l,k,d] <= c[l,k-1,d-lag_{k-1}] (output of the previous step, after its lag).
    Capacity: sum_{l,k} load[l,k,wc] * x[l,k,d] <= cap[wc,d].
    Completion: qty_l * y[l,d] <= c[l,last,d]; y binary, monotone.
    Minimise sum w[l,d] * (1 - y[l,d]) with w = 1 (+LATE_PENALTY on/after target) - tiny early-work reward.
    """
    try:
        import pulp
    except ImportError as exc:  # pragma: no cover - dependency is in requirements
        raise SolverUnavailableError("PuLP not installed") from exc

    out: dict[str, LotPlan] = {}
    work = []
    for lt in lots:
        if lt.qty <= 1e-9:
            out[lt.lot_id] = LotPlan(lt.lot_id, [], lt.release, 0.0, [[] for _ in lt.steps])
        elif not lt.steps or not days:
            out[lt.lot_id] = LotPlan(lt.lot_id, [], None, lt.qty, [[] for _ in lt.steps])
        else:
            work.append(lt)
    if not work:
        return out

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # PuLP 3.3 deprecates direct LpVariable construction
        prob = pulp.LpProblem("finite_capacity_routed", pulp.LpMinimize)
        n = len(days)
        x: dict[tuple[int, int, int], Any] = {}
        c: dict[tuple[int, int, int], Any] = {}
        obj: list[Any] = []
        usage: dict[tuple[str, int], list[Any]] = defaultdict(list)
        for li, lt in enumerate(work):
            rel = next((i for i, d in enumerate(days) if d >= lt.release), n)
            for k, st in enumerate(lt.steps):
                prev = None
                for i in range(n):
                    if i >= rel:
                        xv = pulp.LpVariable(f"x_{li}_{k}_{i}", lowBound=0, upBound=lt.qty)
                        x[li, k, i] = xv
                        for wc, f in st.loads.items():
                            usage[wc, i].append(f * xv)
                        obj.append(-1e-4 * (n - i) / max(lt.qty, 1.0) * xv)
                    cv = pulp.LpVariable(f"c_{li}_{k}_{i}", lowBound=0, upBound=lt.qty)
                    c[li, k, i] = cv
                    inflow = x.get((li, k, i))
                    if prev is None:
                        prob += cv == (inflow if inflow is not None else 0)
                    else:
                        prob += cv == prev + (inflow if inflow is not None else 0)
                    prev = cv
                    if k > 0:
                        src = i - lt.steps[k - 1].lag_days
                        if src < 0:
                            prob += cv <= 0
                        else:
                            prob += cv <= c[li, k - 1, src]
            last = len(lt.steps) - 1
            prev_y = None
            for i, d in enumerate(days):
                yv = pulp.LpVariable(f"y_{li}_{i}", cat="Binary")
                prob += lt.qty * yv <= c[li, last, i]
                if prev_y is not None:
                    prob += prev_y <= yv
                prev_y = yv
                w = 1.0 + (LATE_PENALTY if lt.target is not None and d >= lt.target else 0.0)
                obj.append(w * (1 - yv))
        for (wc, i), terms in usage.items():
            prob += pulp.lpSum(terms) <= max(0.0, wc_capacity.get((wc, days[i]), 0.0))
        prob += pulp.lpSum(obj)
        status = prob.solve(_solver(pulp, time_limit_s))
    if prob.sol_status not in (1, 2) and pulp.LpStatus[status] != "Optimal":
        raise SolverUnavailableError(f"solver status {pulp.LpStatus[status]}")

    for li, lt in enumerate(work):
        step_slots: list[list[tuple[date, float]]] = []
        for k in range(len(lt.steps)):
            ss = []
            for i, d in enumerate(days):
                v = x.get((li, k, i))
                units = round(float(v.value() or 0.0), 3) if v is not None else 0.0
                if units > 1e-6:
                    ss.append((d, units))
            step_slots.append(ss)
        final = step_slots[-1]
        done, finish = 0.0, None
        for d, u in final:
            done += u
            if finish is None and done >= lt.qty - 1e-3:
                finish = d
        out[lt.lot_id] = LotPlan(lt.lot_id, final, finish, max(0.0, round(lt.qty - done, 3)), step_slots)
    return out


def solve_schedule(lots: list[LotSpec], days: list[date], capacity: dict[date, float],
                   time_limit_s: int = 10) -> dict[str, LotPlan]:
    """Single-resource convenience wrapper: one step per lot against a scalar per-day plant capacity."""
    step = (Step({PLANT: 1.0}),)
    specs = [LotSpec(lt.lot_id, lt.qty, lt.release, lt.target, step) for lt in lots]
    return solve_routed_schedule(specs, days, {(PLANT, d): v for d, v in capacity.items()}, time_limit_s)


def build_wc_capacity(days: list[date], wc_rows: list[dict[str, Any]], cal_map: dict[tuple[str, date], float],
                      held_map: dict[tuple[str, date], float]) -> tuple[dict[tuple[str, date], float], bool]:
    """Free capacity per (work center, day); flags use of the daily_capacity fallback."""
    cap: dict[tuple[str, date], float] = {}
    fallback = False
    for wc in wc_rows:
        wc_id = str(wc["work_center_id"])
        for d in days:
            if (wc_id, d) in cal_map:
                base = cal_map[(wc_id, d)]
            else:
                base = float(wc.get("daily_capacity") or 0.0)
                fallback = True
            cap[(wc_id, d)] = max(0.0, base - held_map.get((wc_id, d), 0.0))
    return cap, fallback


def steps_for(product_id: str, routings: dict[str, list[dict[str, Any]]], wc_ids: list[str]) -> tuple[tuple[Step, ...], bool]:
    """Routing steps for a product (validated against plant work centers) or the all-work-centers default."""
    rows = [r for r in routings.get(product_id, []) if str(r["work_center_id"]) in wc_ids]
    if rows:
        rows = sorted(rows, key=lambda r: int(r["seq"]))
        return tuple(Step({str(r["work_center_id"]): float(r.get("load_factor") or 1.0)}, int(r.get("lag_days") or 0),
                          str(r.get("operation_name") or r["work_center_id"])) for r in rows), True
    return (Step({wc: 1.0 for wc in wc_ids}, 0, "all work centers"),), False


def bottleneck_wc(step: Step, d: date, cap: dict[tuple[str, date], float]) -> str:
    return min(step.loads, key=lambda wc: cap.get((wc, d), 0.0) / step.loads[wc])


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------


class FiniteCapacityPlanningProvider(PlanningProvider):
    PROVIDER_NAME = "finite_capacity_milp_v2"

    def __init__(self, time_limit_s: int = 10, fallback: PlanningProvider | None = None) -> None:
        self.time_limit_s = time_limit_s
        self.fallback = fallback or DummyCapacityPlanningProvider()

    def plan(self, request: PlanningRequest) -> PlanningResponse:
        try:
            if is_hybrid():
                return self._plan_hybrid(request)
            return run_with_operror_retry(lambda: self._plan_once(request), op_name=f"planning:{request.request_id}",
                                          reset_fn=reset_inv_pool)
        except SolverUnavailableError as exc:
            logger.warning(f"Finite-capacity solver unavailable for {request.request_id} ({exc}); using dummy planner.")
            return self.fallback.plan(request)

    @staticmethod
    def _load_routings(cur: Any, plant_id: str, product_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        cur.execute("SELECT to_regclass('scm.product_routings') AS t;")
        if (cur.fetchone() or {}).get("t") is None:
            return {}  # migration 051 not applied yet -> default assumption for every product
        cur.execute("SELECT product_id, seq, work_center_id, load_factor, lag_days, operation_name FROM scm.product_routings "
                    "WHERE plant_id = %s AND product_id = ANY(%s) ORDER BY product_id, seq;", (plant_id, product_ids))
        out: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in cur.fetchall():
            out[str(r["product_id"])].append(r)
        return out

    def _plan_hybrid(self, request: PlanningRequest) -> PlanningResponse:
        """Same MILP on Redis: work centres and capacity calendar from the manufacturing360 snapshot, other orders' capacity
        holds and the results in the Redis planning store. manufacturing360 has no product routings, so every product uses
        the standard routing (every work centre of the plant loaded on the production day), as before migration 051."""
        from src.data import refstore
        from src.data.factory import get_planning_store
        from src.data.redis_lock import named_lock

        store = get_planning_store()
        req_id = request.request_id.strip()
        plant_id = request.plant_id.strip().upper()
        with named_lock(f"planning:{plant_id}"):
            existing = store.get_result(req_id)
            if existing:
                return PlanningResponse(plan_id=str(existing["plan_result_id"]), request_id=req_id,
                                        results=[PlanningLotResult.model_validate(r) for r in (existing.get("results") or [])])
            eval_date = parse_date(request.as_of) or current_plant_date(plant_id)
            horizon_days = int(load_date_parameters(None).get("PLANNING_HORIZON_DAYS", 120))
            horizon_end = eval_date + timedelta(days=horizon_days)
            wc_rows = [{"work_center_id": w["work_center_id"], "daily_capacity": float(w.get("daily_capacity") or 0)}
                       for w in sorted(refstore.all_rows("work_centers"), key=lambda x: str(x["work_center_id"]))
                       if str(w.get("plant_id") or "").upper() == plant_id]
            active_boms: set[str] = set()
            bom_by_prod: dict[str, str] = {}
            for b in refstore.all_rows("bill_of_materials"):
                if b.get("is_active"):
                    active_boms.add(str(b["bom_id"]))
                    bom_by_prod.setdefault(str(b["product_id"]), str(b["bom_id"]))
            cal_map: dict[tuple[str, date], float] = {}
            for c in refstore.all_rows("capacity_calendar"):
                cd = parse_date(c.get("cal_date"))
                if str(c.get("plant_id") or "").upper() == plant_id and cd is not None and eval_date <= cd <= horizon_end:
                    cal_map[(str(c["work_center_id"]), cd)] = max(
                        0.0, float(c.get("available_units") or 0) - float(c.get("planned_units") or 0))
            lot_ids = [lt.lot_id for lt in request.lots]
            held_map: dict[tuple[str, date], float] = defaultdict(float, store.held_units(plant_id, request.order_id, lot_ids))
            plan_id, ordered, held_inserts, overall, all_flags, all_assumptions = self._schedule(
                request, req_id, plant_id, eval_date, horizon_days, horizon_end, wc_rows, active_boms, bom_by_prod,
                cal_map, held_map, {})
            store.release(request.order_id, lot_ids=lot_ids)
            store.add_loads(held_inserts)
            store.save_result({
                "plan_result_id": plan_id, "request_id": req_id, "order_id": request.order_id, "plant_id": plant_id,
                "provider": self.PROVIDER_NAME, "status": overall, "results": [r.model_dump() for r in ordered],
                "flags": all_flags, "assumptions": all_assumptions,
            })
            return PlanningResponse(plan_id=plan_id, request_id=req_id, results=ordered)

    def _plan_once(self, request: PlanningRequest) -> PlanningResponse:
        req_id = request.request_id.strip()
        plant_id = request.plant_id.strip().upper()
        with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", (f"planning:{plant_id}",))
            cur.execute("SELECT * FROM scm.planning_results WHERE request_id = %s;", (req_id,))
            existing = cur.fetchone()
            if existing:
                return PlanningResponse(plan_id=str(existing["plan_result_id"]), request_id=req_id,
                                        results=[PlanningLotResult.model_validate(r) for r in (existing.get("results") or [])])

            eval_date = parse_date(request.as_of) or current_plant_date(plant_id)
            horizon_days = int(load_date_parameters(cur).get("PLANNING_HORIZON_DAYS", 120))
            horizon_end = eval_date + timedelta(days=horizon_days)

            cur.execute("SELECT work_center_id, COALESCE(daily_capacity, 0)::float AS daily_capacity FROM scm.work_centers "
                        "WHERE plant_id = %s ORDER BY work_center_id;", (plant_id,))
            wc_rows = cur.fetchall()
            cur.execute("SELECT bom_id, product_id FROM scm.bill_of_materials WHERE is_active = TRUE;")
            active_boms: set[str] = set()
            bom_by_prod: dict[str, str] = {}
            for b in cur.fetchall():
                active_boms.add(str(b["bom_id"]))
                bom_by_prod.setdefault(str(b["product_id"]), str(b["bom_id"]))
            cur.execute("SELECT work_center_id, cal_date, COALESCE(available_units,0)::float AS avail, "
                        "COALESCE(planned_units,0)::float AS planned FROM scm.capacity_calendar "
                        "WHERE plant_id = %s AND cal_date::date BETWEEN %s AND %s;", (plant_id, eval_date, horizon_end))
            cal_map: dict[tuple[str, date], float] = {}
            for r in cur.fetchall():
                cd = parse_date(r["cal_date"])
                if cd is not None:
                    cal_map[(str(r["work_center_id"]), cd)] = max(0.0, float(r["avail"]) - float(r["planned"]))
            lot_ids = [lt.lot_id for lt in request.lots]
            cur.execute("SELECT work_center_id, load_date, COALESCE(SUM(units),0)::float AS held FROM scm.planning_tentative_load "
                        "WHERE plant_id = %s AND status = 'held' AND NOT (order_id = %s AND lot_id = ANY(%s)) "
                        "GROUP BY work_center_id, load_date;", (plant_id, request.order_id, lot_ids))
            held_map: dict[tuple[str, date], float] = defaultdict(float)
            for r in cur.fetchall():
                ld = parse_date(r["load_date"])
                if ld is not None:
                    held_map[(str(r["work_center_id"]), ld)] = float(r["held"])
            routings = self._load_routings(cur, plant_id, sorted({lt.product_id for lt in request.lots}))

            plan_id, ordered, held_inserts, overall, all_flags, all_assumptions = self._schedule(
                request, req_id, plant_id, eval_date, horizon_days, horizon_end, wc_rows, active_boms, bom_by_prod,
                cal_map, held_map, routings)
            release_tentative_load_for_order(cur, request.order_id, lot_ids=lot_ids)
            if held_inserts:
                cur.executemany(
                    "INSERT INTO scm.planning_tentative_load (plan_id, request_id, order_id, lot_id, plant_id, work_center_id, "
                    "load_date, units, status, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'held',now()) ON CONFLICT DO NOTHING;",
                    held_inserts)
            cur.execute(
                "INSERT INTO scm.planning_results (plan_result_id, request_id, order_id, plant_id, provider, status, results, "
                "flags, assumptions, created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,now(),now()) "
                "ON CONFLICT (request_id) DO NOTHING;",
                (plan_id, req_id, request.order_id, plant_id, self.PROVIDER_NAME, overall,
                 json.dumps([r.model_dump() for r in ordered]), json.dumps(all_flags), json.dumps(all_assumptions)))
            return PlanningResponse(plan_id=plan_id, request_id=req_id, results=ordered)

    def _schedule(self, request: PlanningRequest, req_id: str, plant_id: str, eval_date: date, horizon_days: int,
                  horizon_end: date, wc_rows: list[dict[str, Any]], active_boms: set[str], bom_by_prod: dict[str, str],
                  cal_map: dict[tuple[str, date], float], held_map: dict[tuple[str, date], float],
                  routings: dict[str, list[dict[str, Any]]]) -> tuple[str, list[PlanningLotResult], list[tuple[Any, ...]], str,
                                                                    list[dict[str, Any]], list[str]]:
        """The scheduling core shared by the Postgres and Redis paths (no I/O)."""
        wc_ids = [str(w["work_center_id"]) for w in wc_rows]
        base_assumptions = [
            f"Scheduler={self.PROVIDER_NAME}: joint MILP over all lots of the order, minimising lateness vs target dates.",
            f"Horizon {horizon_days} calendar days from {eval_date.isoformat()}; working days per CAL-STD.",
        ]
        results: dict[str, PlanningLotResult] = {}
        specs: list[LotSpec] = []
        lot_assumptions: dict[str, list[str]] = {}
        for lot in request.lots:
            if not wc_rows:
                results[lot.lot_id] = self._fail(lot.lot_id, "NO_CAPACITY_DATA", f"No work centers for plant {plant_id}.",
                                                 base_assumptions)
                continue
            eff_bom = lot.bom_id if (lot.bom_id and lot.bom_id in active_boms) else bom_by_prod.get(lot.product_id)
            if not eff_bom:
                results[lot.lot_id] = self._fail(lot.lot_id, "NO_BOM", f"No active BOM for product {lot.product_id}.",
                                                 base_assumptions)
                continue
            steps, routed = steps_for(lot.product_id, routings, wc_ids)
            lot_assumptions[lot.lot_id] = [
                f"Routing for {lot.product_id}: " + " -> ".join(f"{s.label} ({s.primary_wc}, x{s.loads[s.primary_wc]:g}, "
                                                                 f"lag {s.lag_days}d)" for s in steps)
                if routed else
                f"Standard routing for {lot.product_id}: every work center of {plant_id} is loaded on the production "
                "day (matches history: ~87% of completed work orders finish the day they start)."
            ]
            mat = parse_date(lot.material_ready_date) or eval_date
            specs.append(LotSpec(lot.lot_id, float(lot.qty), next_working_day(max(mat, eval_date)),
                                 parse_date(lot.target_finish_date) if lot.target_finish_date else None, steps))

        days = []
        d = next_working_day(eval_date)
        while d <= horizon_end:
            if is_working_day(d):
                days.append(d)
            d += timedelta(days=1)
        cap, used_fallback = build_wc_capacity(days, wc_rows, cal_map, held_map)
        if used_fallback:
            base_assumptions = base_assumptions + [
                "Fell back to work_centers.daily_capacity where capacity_calendar rows were absent."]

        plans = solve_routed_schedule(specs, days, cap, self.time_limit_s) if specs else {}
        plan_id = f"PLN-{uuid.uuid4().hex[:10].upper()}"
        held_inserts: list[tuple[Any, ...]] = []
        for spec in specs:
            p = plans[spec.lot_id]
            assumptions = base_assumptions + lot_assumptions[spec.lot_id]
            sched: list[ScheduleSlot] = []
            for st, ss in zip(spec.steps, p.step_slots, strict=False):
                for sd, u in ss:
                    sched.append(ScheduleSlot(date=sd.isoformat(), work_center_id=st.primary_wc or bottleneck_wc(st, sd, cap),
                                              units=u))
                    for wc, f in st.loads.items():
                        held_inserts.append((plan_id, req_id, request.order_id, spec.lot_id, plant_id, wc, sd,
                                             round(u * f, 3)))
            sched.sort(key=lambda s: (s.date, s.work_center_id))
            first = min((ss[0][0] for ss in p.step_slots if ss), default=None)
            start = first.isoformat() if first else None
            flags: list[PlanningFlag] = []
            if p.remaining > 1e-6:
                flags.append(PlanningFlag(code="PAST_HORIZON", message=(
                    f"Lot {spec.lot_id}: {p.remaining} units cannot be completed by {horizon_end.isoformat()}.")))
                results[spec.lot_id] = PlanningLotResult(
                    lot_id=spec.lot_id, status="not_achievable", planned_start_date=start, schedule=sched, flags=flags,
                    assumptions=assumptions, provider=self.PROVIDER_NAME,
                    earliest_feasible_finish_date=p.slots[-1][0].isoformat() if p.slots else None)
                continue
            finish = p.finish or spec.release
            late = spec.target is not None and finish > spec.target
            if late:
                code = "MATERIAL_NOT_READY_IN_TIME" if spec.release > spec.target else "CAPACITY_INSUFFICIENT"
                flags.append(PlanningFlag(code=code, message=(
                    f"Earliest finish {finish.isoformat()} is after target {spec.target.isoformat()} "
                    f"(material release {spec.release.isoformat()}).")))
            results[spec.lot_id] = PlanningLotResult(
                lot_id=spec.lot_id, status="not_achievable" if late else "achievable",
                planned_start_date=start or spec.release.isoformat(), planned_finish_date=finish.isoformat(),
                earliest_feasible_finish_date=finish.isoformat(), schedule=sched, flags=flags,
                assumptions=assumptions, provider=self.PROVIDER_NAME)

        ordered = [results[lt.lot_id] for lt in request.lots]
        statuses = {r.status for r in ordered}
        overall = "achievable" if statuses == {"achievable"} else ("not_achievable" if statuses == {"not_achievable"} else "mixed")
        all_flags = [f.model_dump() for r in ordered for f in r.flags]
        all_assumptions = sorted({a for r in ordered for a in r.assumptions})
        return plan_id, ordered, held_inserts, overall, all_flags, all_assumptions

    def _fail(self, lot_id: str, code: str, msg: str, assumptions: list[str]) -> PlanningLotResult:
        return PlanningLotResult(lot_id=lot_id, status="not_achievable", flags=[PlanningFlag(code=code, message=msg)],
                                 assumptions=assumptions, provider=self.PROVIDER_NAME)
