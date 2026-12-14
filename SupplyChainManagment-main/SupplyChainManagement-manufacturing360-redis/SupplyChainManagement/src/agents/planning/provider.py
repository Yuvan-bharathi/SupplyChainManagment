"""Dummy capacity-based Production Planning agent behind a stable PlanningProvider interface.

NOTE: This module is a deterministic placeholder behind `PlanningProvider` so a real
APS / finite-capacity scheduler can replace `DummyCapacityPlanningProvider` cleanly
without modifying Orchestrator or downstream interfaces.
"""

from __future__ import annotations

import json
import uuid
from abc import ABC, abstractmethod
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Literal

from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from src.data.backend import is_hybrid
from src.db.resilience import run_with_operror_retry
from src.engine.calendar_utils import is_working_day, load_date_parameters, next_working_day
from src.engine.inventory_engine import current_plant_date, parse_date
from src.mcp_servers.inventory_server import get_inv_connection, reset_inv_pool


class PlanningLotInput(BaseModel):
    lot_id: str
    product_id: str
    bom_id: str | None = None
    qty: float = Field(..., ge=0.0)
    material_ready_date: str
    target_finish_date: str | None = None


class PlanningRequest(BaseModel):
    request_id: str
    order_id: str
    plant_id: str
    lots: list[PlanningLotInput]
    as_of: str | None = None


class ScheduleSlot(BaseModel):
    date: str
    work_center_id: str
    units: float


class PlanningFlag(BaseModel):
    code: str
    message: str


class PlanningLotResult(BaseModel):
    lot_id: str
    status: Literal["achievable", "not_achievable"]
    planned_start_date: str | None = None
    planned_finish_date: str | None = None
    earliest_feasible_finish_date: str | None = None
    schedule: list[ScheduleSlot] = Field(default_factory=list)
    flags: list[PlanningFlag] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    provider: str = Field(default="dummy_capacity_v1")


class PlanningResponse(BaseModel):
    plan_id: str
    request_id: str
    results: list[PlanningLotResult]


class PlanningProvider(ABC):
    """Stable provider contract allowing a future real planner drop-in replacement."""

    @abstractmethod
    def plan(self, request: PlanningRequest) -> PlanningResponse:
        """Schedule lots against plant capacity and return achievable/not_achievable per lot."""


def release_tentative_load_for_order(cur: Any, order_id: str, lot_ids: list[str] | None = None) -> int:
    """Release active held tentative planning load rows for `order_id` (optionally scoped to `lot_ids`)."""
    if is_hybrid():
        from src.data.factory import get_planning_store

        return int(get_planning_store().release(order_id, lot_ids))
    if lot_ids:
        cur.execute(
            """
            UPDATE scm.planning_tentative_load
            SET status = 'released', released_at = now()
            WHERE order_id = %s AND lot_id = ANY(%s) AND status = 'held';
            """,
            (order_id, lot_ids),
        )
    else:
        cur.execute(
            """
            UPDATE scm.planning_tentative_load
            SET status = 'released', released_at = now()
            WHERE order_id = %s AND status = 'held';
            """,
            (order_id,),
        )
    return cur.rowcount or 0


class DummyCapacityPlanningProvider(PlanningProvider):
    """Bottleneck capacity-calendar + tentative-load scheduler (Mon-Sat CAL-STD)."""

    PROVIDER_NAME = "dummy_capacity_v1"

    def plan(self, request: PlanningRequest) -> PlanningResponse:
        if is_hybrid():
            return self._plan_hybrid(request)
        return run_with_operror_retry(
            lambda: self._plan_once(request),
            op_name=f"planning:{request.request_id}",
            reset_fn=reset_inv_pool,
        )

    def _compute(
        self,
        request: PlanningRequest,
        clean_req: str,
        plant_id: str,
        eval_date: date,
        horizon_days: int,
        horizon_end: date,
        wc_rows: list[dict[str, Any]],
        active_bom_ids: set[str],
        bom_by_prod: dict[str, str],
        cal_map: dict[tuple[str, date], float],
        held_map: dict[tuple[str, date], float],
    ) -> tuple[str, list[PlanningLotResult], list[tuple[Any, ...]], list[dict[str, str]], set[str]]:
        """Pure scheduling: no I/O, shared by the Postgres and Redis paths."""
        plan_id = f"PLN-{uuid.uuid4().hex[:10].upper()}"
        lot_results: list[PlanningLotResult] = []
        held_inserts: list[tuple[Any, ...]] = []
        all_flags: list[dict[str, str]] = []
        all_assumptions: set[str] = {
            f"Scheduler={self.PROVIDER_NAME} placeholder using bottleneck capacity across plant {plant_id} work centers.",
            f"Calendar=CAL-STD (Mon-Sat, horizon={horizon_days} days).",
        }

        for lot in request.lots:
            lot_flags: list[PlanningFlag] = []
            lot_assumps: list[str] = [
                "Dummy capacity planner placeholder with bottleneck min-across-work-centers availability."
            ]

            if not wc_rows:
                msg = f"No work centers or capacity data found for plant {plant_id}."
                lot_flags.append(PlanningFlag(code="NO_CAPACITY_DATA", message=msg))
                all_flags.append({"code": "NO_CAPACITY_DATA", "message": msg})
                lot_results.append(
                    PlanningLotResult(
                        lot_id=lot.lot_id,
                        status="not_achievable",
                        schedule=[],
                        flags=lot_flags,
                        assumptions=lot_assumps,
                        provider=self.PROVIDER_NAME,
                    )
                )
                continue

            eff_bom = lot.bom_id if (lot.bom_id and lot.bom_id in active_bom_ids) else bom_by_prod.get(lot.product_id)
            if not eff_bom:
                msg = f"No active BOM found for product {lot.product_id} (lot {lot.lot_id})."
                lot_flags.append(PlanningFlag(code="NO_BOM", message=msg))
                all_flags.append({"code": "NO_BOM", "message": msg})
                lot_results.append(
                    PlanningLotResult(
                        lot_id=lot.lot_id,
                        status="not_achievable",
                        schedule=[],
                        flags=lot_flags,
                        assumptions=lot_assumps,
                        provider=self.PROVIDER_NAME,
                    )
                )
                continue

            mat_dt = parse_date(lot.material_ready_date) or eval_date
            target_dt = parse_date(lot.target_finish_date) if lot.target_finish_date else None
            start_cursor = next_working_day(max(mat_dt, eval_date))

            rem = float(lot.qty)
            sched: list[ScheduleSlot] = []
            used_fallback = False

            if rem <= 0:
                planned_start = start_cursor
                planned_finish = start_cursor
            else:
                cur_d = start_cursor
                planned_start: date | None = None
                planned_finish: date | None = None
                while rem > 1e-6 and cur_d <= horizon_end:
                    if not is_working_day(cur_d):
                        cur_d += timedelta(days=1)
                        continue

                    # Compute bottleneck daily capacity across all work centers at plant_id
                    bottleneck_wc = str(wc_rows[0]["work_center_id"])
                    bottleneck_cap = float("inf")
                    for wc in wc_rows:
                        wc_id = str(wc["work_center_id"])
                        if (wc_id, cur_d) in cal_map:
                            base_avail = cal_map[(wc_id, cur_d)]
                        else:
                            base_avail = float(wc["daily_capacity"])
                            used_fallback = True
                        free_wc = max(0.0, base_avail - held_map[(wc_id, cur_d)])
                        if free_wc < bottleneck_cap:
                            bottleneck_cap = free_wc
                            bottleneck_wc = wc_id

                    avail_today = 0.0 if bottleneck_cap == float("inf") else bottleneck_cap
                    if avail_today > 1e-6:
                        take = round(min(rem, avail_today), 3)
                        if take > 0:
                            if planned_start is None:
                                planned_start = cur_d
                            planned_finish = cur_d
                            sched.append(
                                ScheduleSlot(date=cur_d.isoformat(), work_center_id=bottleneck_wc, units=take)
                            )
                            for wc in wc_rows:
                                wc_id = str(wc["work_center_id"])
                                held_map[(wc_id, cur_d)] += take
                                held_inserts.append((
                                    plan_id,
                                    clean_req,
                                    request.order_id,
                                    lot.lot_id,
                                    plant_id,
                                    wc_id,
                                    cur_d,
                                    take,
                                ))
                            rem = round(rem - take, 6)
                    cur_d += timedelta(days=1)

            if used_fallback:
                lot_assumps.append("Fell back to work_centers.daily_capacity where capacity_calendar rows were absent.")
                all_assumptions.add("Fell back to work_centers.daily_capacity where capacity_calendar rows were absent.")

            if rem > 1e-6:
                msg = (
                    f"Lot {lot.lot_id} remaining qty {round(rem, 3)} could not be scheduled within "
                    f"PLANNING_HORIZON_DAYS ({horizon_days} days, ending {horizon_end.isoformat()})."
                )
                lot_flags.append(PlanningFlag(code="PAST_HORIZON", message=msg))
                all_flags.append({"code": "PAST_HORIZON", "message": msg})
                lot_results.append(
                    PlanningLotResult(
                        lot_id=lot.lot_id,
                        status="not_achievable",
                        planned_start_date=planned_start.isoformat() if planned_start else None,
                        planned_finish_date=None,
                        earliest_feasible_finish_date=planned_finish.isoformat() if planned_finish else None,
                        schedule=sched,
                        flags=lot_flags,
                        assumptions=lot_assumps,
                        provider=self.PROVIDER_NAME,
                    )
                )
                continue

            assert planned_start is not None and planned_finish is not None
            if target_dt is not None and planned_finish > target_dt:
                if start_cursor > target_dt:
                    msg = (
                        f"Material ready {mat_dt.isoformat()} starts {start_cursor.isoformat()} after "
                        f"target_finish_date {target_dt.isoformat()} (earliest finish {planned_finish.isoformat()})."
                    )
                    lot_flags.append(PlanningFlag(code="MATERIAL_NOT_READY_IN_TIME", message=msg))
                    all_flags.append({"code": "MATERIAL_NOT_READY_IN_TIME", "message": msg})
                else:
                    bn_wc = sched[-1].work_center_id if sched else str(wc_rows[0]["work_center_id"])
                    msg = (
                        f"Bottleneck capacity at {bn_wc} pushes finish to {planned_finish.isoformat()} "
                        f"after target_finish_date {target_dt.isoformat()}."
                    )
                    lot_flags.append(PlanningFlag(code="CAPACITY_INSUFFICIENT", message=msg))
                    all_flags.append({"code": "CAPACITY_INSUFFICIENT", "message": msg})

                lot_results.append(
                    PlanningLotResult(
                        lot_id=lot.lot_id,
                        status="not_achievable",
                        planned_start_date=planned_start.isoformat(),
                        planned_finish_date=planned_finish.isoformat(),
                        earliest_feasible_finish_date=planned_finish.isoformat(),
                        schedule=sched,
                        flags=lot_flags,
                        assumptions=lot_assumps,
                        provider=self.PROVIDER_NAME,
                    )
                )
            else:
                lot_results.append(
                    PlanningLotResult(
                        lot_id=lot.lot_id,
                        status="achievable",
                        planned_start_date=planned_start.isoformat(),
                        planned_finish_date=planned_finish.isoformat(),
                        earliest_feasible_finish_date=planned_finish.isoformat(),
                        schedule=sched,
                        flags=lot_flags,
                        assumptions=lot_assumps,
                        provider=self.PROVIDER_NAME,
                    )
                )

        return plan_id, lot_results, held_inserts, all_flags, all_assumptions

    def _plan_hybrid(self, request: PlanningRequest) -> PlanningResponse:
        """Same scheduling on Redis: reference data from the manufacturing360 snapshot, holds and results in Redis."""
        from src.data import refstore
        from src.data.factory import get_planning_store
        from src.data.redis_lock import named_lock

        store = get_planning_store()
        clean_req = request.request_id.strip()
        plant_id = request.plant_id.strip().upper()
        with named_lock(f"planning:{plant_id}"):
            existing = store.get_result(clean_req)
            if existing:
                return PlanningResponse(
                    plan_id=str(existing["plan_result_id"]), request_id=clean_req,
                    results=[PlanningLotResult.model_validate(r) for r in (existing.get("results") or [])],
                )
            eval_date = parse_date(request.as_of) or current_plant_date(plant_id)
            horizon_days = int(load_date_parameters(None).get("PLANNING_HORIZON_DAYS", 120))
            horizon_end = eval_date + timedelta(days=horizon_days)
            wc_rows = [{"work_center_id": w["work_center_id"], "name": w.get("name"),
                        "daily_capacity": float(w.get("daily_capacity") or 0)}
                       for w in sorted(refstore.all_rows("work_centers"), key=lambda x: str(x["work_center_id"]))
                       if w.get("plant_id") == plant_id]
            active_bom_ids: set[str] = set()
            bom_by_prod: dict[str, str] = {}
            for b in refstore.all_rows("bill_of_materials"):
                if b.get("is_active"):
                    active_bom_ids.add(str(b["bom_id"]))
                    bom_by_prod.setdefault(str(b["product_id"]), str(b["bom_id"]))
            cal_map: dict[tuple[str, date], float] = {}
            for c in refstore.all_rows("capacity_calendar"):
                if c.get("plant_id") == plant_id:
                    cd = parse_date(c["cal_date"])
                    if cd is not None:
                        cal_map[(str(c["work_center_id"]), cd)] = max(
                            0.0, float(c.get("available_units") or 0) - float(c.get("planned_units") or 0))
            req_lot_ids = [lt.lot_id for lt in request.lots]
            held_map: dict[tuple[str, date], float] = defaultdict(float, store.held_units(plant_id, request.order_id, req_lot_ids))
            plan_id, lot_results, held_inserts, all_flags, all_assumptions = self._compute(
                request, clean_req, plant_id, eval_date, horizon_days, horizon_end, wc_rows, active_bom_ids,
                bom_by_prod, cal_map, held_map,
            )
            store.release(request.order_id, lot_ids=req_lot_ids)
            store.add_loads(held_inserts)
            statuses = {r.status for r in lot_results}
            overall = "achievable" if statuses == {"achievable"} else ("not_achievable" if statuses == {"not_achievable"} else "mixed")
            store.save_result({
                "plan_result_id": plan_id, "request_id": clean_req, "order_id": request.order_id, "plant_id": plant_id,
                "provider": self.PROVIDER_NAME, "status": overall, "results": [r.model_dump() for r in lot_results],
                "flags": all_flags, "assumptions": sorted(all_assumptions),
            })
            return PlanningResponse(plan_id=plan_id, request_id=clean_req, results=lot_results)

    def _plan_once(self, request: PlanningRequest) -> PlanningResponse:
        clean_req = request.request_id.strip()
        plant_id = request.plant_id.strip().upper()

        with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", (f"planning:{plant_id}",))

            cur.execute("SELECT * FROM scm.planning_results WHERE request_id = %s;", (clean_req,))
            existing = cur.fetchone()
            if existing:
                return PlanningResponse(
                    plan_id=str(existing["plan_result_id"]),
                    request_id=clean_req,
                    results=[PlanningLotResult.model_validate(r) for r in (existing.get("results") or [])],
                )

            eval_date = parse_date(request.as_of) or current_plant_date(plant_id)
            params = load_date_parameters(cur)
            horizon_days = int(params.get("PLANNING_HORIZON_DAYS", 120))
            horizon_end = eval_date + timedelta(days=horizon_days)

            # Load work centers for plant
            cur.execute(
                """
                SELECT work_center_id, name, COALESCE(daily_capacity, 0)::float AS daily_capacity
                FROM scm.work_centers
                WHERE plant_id = %s
                ORDER BY work_center_id ASC;
                """,
                (plant_id,),
            )
            wc_rows = cur.fetchall()

            # Load active BOMs indexed by product_id & bom_id for NO_BOM check
            cur.execute("SELECT bom_id, product_id FROM scm.bill_of_materials WHERE is_active = TRUE;")
            active_bom_ids: set[str] = set()
            bom_by_prod: dict[str, str] = {}
            for b in cur.fetchall():
                active_bom_ids.add(str(b["bom_id"]))
                bom_by_prod.setdefault(str(b["product_id"]), str(b["bom_id"]))

            # Load capacity calendar and held tentative loads
            cur.execute(
                """
                SELECT work_center_id, cal_date, COALESCE(available_units, 0)::float AS avail,
                       COALESCE(planned_units, 0)::float AS planned
                FROM scm.capacity_calendar
                WHERE plant_id = %s;
                """,
                (plant_id,),
            )
            cal_map: dict[tuple[str, date], float] = {}
            for r in cur.fetchall():
                cd = parse_date(r["cal_date"])
                if cd is not None:
                    cal_map[(str(r["work_center_id"]), cd)] = max(0.0, float(r["avail"]) - float(r["planned"]))

            req_lot_ids = [lt.lot_id for lt in request.lots]
            cur.execute(
                """
                SELECT work_center_id, load_date, COALESCE(SUM(units), 0)::float AS held_units
                FROM scm.planning_tentative_load
                WHERE plant_id = %s AND status = 'held'
                  AND NOT (order_id = %s AND lot_id = ANY(%s))
                GROUP BY work_center_id, load_date;
                """,
                (plant_id, request.order_id, req_lot_ids),
            )
            held_map: dict[tuple[str, date], float] = defaultdict(float)
            for r in cur.fetchall():
                ld = parse_date(r["load_date"])
                if ld is not None:
                    held_map[(str(r["work_center_id"]), ld)] = float(r["held_units"])

            plan_id, lot_results, held_inserts, all_flags, all_assumptions = self._compute(
                request, clean_req, plant_id, eval_date, horizon_days, horizon_end, wc_rows, active_bom_ids,
                bom_by_prod, cal_map, held_map,
            )

            # Release prior held tentative load only for these lot_id(s) before storing current lot holds
            release_tentative_load_for_order(cur, request.order_id, lot_ids=req_lot_ids)
            if held_inserts:
                cur.executemany(
                    """
                    INSERT INTO scm.planning_tentative_load (
                        plan_id, request_id, order_id, lot_id, plant_id, work_center_id, load_date, units, status, created_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'held', now())
                    ON CONFLICT DO NOTHING;
                    """,
                    held_inserts,
                )

            statuses = {r.status for r in lot_results}
            overall_status = "achievable" if statuses == {"achievable"} else ("not_achievable" if statuses == {"not_achievable"} else "mixed")
            cur.execute(
                """
                INSERT INTO scm.planning_results (
                    plan_result_id, request_id, order_id, plant_id, provider, status,
                    results, flags, assumptions, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, now(), now())
                ON CONFLICT (request_id) DO NOTHING;
                """,
                (
                    plan_id,
                    clean_req,
                    request.order_id,
                    plant_id,
                    self.PROVIDER_NAME,
                    overall_status,
                    json.dumps([r.model_dump() for r in lot_results]),
                    json.dumps(all_flags),
                    json.dumps(sorted(all_assumptions)),
                ),
            )
            return PlanningResponse(plan_id=plan_id, request_id=clean_req, results=lot_results)


def get_planning_provider() -> PlanningProvider:
    """Return the configured PlanningProvider (``PLANNING_PROVIDER``: dummy | finite_capacity)."""
    from src.config import get_settings

    s = get_settings()
    if s.planning_provider == "finite_capacity":
        from src.agents.planning.finite_capacity import FiniteCapacityPlanningProvider

        return FiniteCapacityPlanningProvider(time_limit_s=s.planning_solver_seconds)
    return DummyCapacityPlanningProvider()
