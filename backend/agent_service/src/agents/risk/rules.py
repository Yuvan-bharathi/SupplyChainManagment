"""Pure risk rules (no I/O). Each rule turns snapshot rows into alert candidates with causes + actions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from src.engine.calendar_utils import working_days_between


@dataclass
class AlertCandidate:
    alert_type: str
    severity: str
    title: str
    dedupe_key: str
    order_id: str | None = None
    material_id: str | None = None
    supplier_id: str | None = None
    plant_id: str | None = None
    causes: list[str] = field(default_factory=list)
    suggested_actions: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)


def _d(v: Any) -> date | None:
    if v is None or v == "":
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def promise_breach(rows: list[dict[str, Any]], today: date) -> list[AlertCandidate]:
    """Confirmed promise date passed and no proof of delivery."""
    out = []
    for r in rows:
        promised = _d(r.get("promised_date"))
        if promised and promised < today and not r.get("delivered"):
            days = (today - promised).days
            out.append(AlertCandidate(
                "promise_breach", "critical" if days > 3 else "high",
                f"Order {r['order_id']} missed its promised date by {days} day(s)",
                f"promise_breach:{r['order_id']}:{promised.isoformat()}", order_id=r["order_id"], plant_id=r.get("plant_id"),
                causes=[f"Promised {promised.isoformat()}, no proof of delivery recorded."],
                suggested_actions=["Confirm shipment status with logistics", "Send a delay update to the customer"],
                evidence={"promised_date": promised, "days_overdue": days},
            ))
    return out


def eta_slippage(rows: list[dict[str, Any]], today: date, slack_threshold: int) -> list[AlertCandidate]:
    """Orders whose plan depended on a material that a supplier has since pushed out."""
    out = []
    for r in rows:
        planned = _d(r.get("planned_material_date"))
        new_eta = _d(r.get("new_eta"))
        promised = _d(r.get("promised_date"))
        if not (planned and new_eta and new_eta > planned):
            continue
        slip = working_days_between(planned, new_eta)
        slack = working_days_between(today, promised) if promised else None
        sev = "critical" if slack is not None and slip > slack else ("high" if slip >= slack_threshold else "medium")
        out.append(AlertCandidate(
            "order_at_risk", sev,
            f"Order {r['order_id']}: supplier ETA for {r.get('material_id')} slipped {slip} working day(s)",
            f"eta_slip:{r['order_id']}:{r.get('material_id')}:{new_eta.isoformat()}",
            order_id=r["order_id"], material_id=r.get("material_id"), supplier_id=r.get("supplier_id"),
            plant_id=r.get("plant_id"),
            causes=[f"Plan assumed {r.get('material_id')} on {planned.isoformat()}; supplier now says {new_eta.isoformat()}."],
            suggested_actions=["Re-run the order to re-plan (reprocess)", "Check alternative suppliers via RFQ",
                               "Consider reallocating stock from a lower-priority order"],
            evidence={"planned_material_date": planned, "new_eta": new_eta, "slip_working_days": slip,
                      "slack_working_days": slack, "promised_date": promised},
        ))
    return out


def stuck_runs(rows: list[dict[str, Any]], max_hours: float = 4.0) -> list[AlertCandidate]:
    out = []
    for r in rows:
        age = float(r.get("age_hours") or 0)
        if age < max_hours:
            continue
        out.append(AlertCandidate(
            "stuck_run", "high" if age > 24 else "medium",
            f"Order {r['order_id']} waiting in '{r['state']}' for {age:.0f}h",
            f"stuck:{r['run_id']}:{r['state']}", order_id=r["order_id"], plant_id=r.get("plant_id"),
            causes=[f"Workflow state '{r['state']}' unchanged for {age:.1f} hours."],
            suggested_actions=["Review the pending decision" if r["state"] == "awaiting_planner_approval"
                               else "Fix the blocking issue and reprocess the order"],
            evidence={"run_id": r["run_id"], "state": r["state"], "age_hours": round(age, 1)},
        ))
    return out


def material_shortages(rows: list[dict[str, Any]], today: date, horizon_days: int) -> list[AlertCandidate]:
    out = []
    for r in rows:
        when = _d(r.get("first_shortage_date"))
        if when is None or (when - today).days > horizon_days:
            continue
        days = (when - today).days
        out.append(AlertCandidate(
            "material_shortage", "high" if days <= 7 else "medium",
            f"{r['material_id']} short by {r.get('qty_short')} affecting {r.get('orders')} order(s)",
            f"shortage:{r['material_id']}:{r.get('plant_id')}", material_id=r["material_id"], plant_id=r.get("plant_id"),
            causes=[f"Open shortage alerts total {r.get('qty_short')} from {when.isoformat()}."],
            suggested_actions=["Raise or expedite a purchase (RFQ)", "Check approved substitutes"],
            evidence={"qty_short": r.get("qty_short"), "first_shortage_date": when, "orders": r.get("orders")},
        ))
    return out


def supplier_degradation(rows: list[dict[str, Any]], min_on_time: float = 0.8, max_slip_days: float = 3.0) -> list[AlertCandidate]:
    out = []
    for r in rows:
        otr = r.get("on_time_rate")
        slip = r.get("mean_slip_days")
        reasons = []
        if otr is not None and float(otr) < min_on_time:
            reasons.append(f"on-time rate {float(otr):.0%} (< {min_on_time:.0%})")
        if slip is not None and float(slip) > max_slip_days:
            reasons.append(f"mean slip {float(slip):.1f} days (> {max_slip_days})")
        if not reasons or not int(r.get("open_po_lines") or 0):
            continue
        out.append(AlertCandidate(
            "supplier_degrading", "medium",
            f"Supplier {r['supplier_id']} performance degrading ({', '.join(reasons)})",
            f"supplier:{r['supplier_id']}", supplier_id=r["supplier_id"],
            causes=reasons, suggested_actions=["Request ETA confirmation on open POs", "Qualify an alternative supplier"],
            evidence={k: r.get(k) for k in ("on_time_rate", "mean_slip_days", "open_po_lines", "sample_n")},
        ))
    return out
