"""Risk monitor data access on the hybrid backend.

Rule inputs come from the Redis stores (date proposals, runs, shortage alerts, supplier updates, orders) and the
manufacturing360 snapshot (purchase orders and goods receipts for supplier performance; shipments / proof of delivery).
Alerts live in the ``risk_alerts`` document store; ``risk_alerts:open:<dedupe_key>`` keeps the old partial unique index
(one open/acknowledged alert per dedupe key).

Supplier performance: the old query read ``scm.supplier_lead_time_stats`` (not rebuilt in Redis). Here the same three numbers
are computed directly from completed PO lines with goods receipts: on-time rate (arrival <= promised date), mean slip in
calendar days (late lines only count their lateness, early lines count 0) and the sample size (minimum 5, as before).
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.data import refstore
from src.data.factory import get_date_proposal_store, get_doc_store, get_inventory_store, get_order_store, get_run_store
from src.data.redis_client import get_redis, key
from src.data.redis_lock import named_lock
from src.data.redis_orders import order_code
from src.platform.errors import AppError, ErrorCode
from src.platform.events import emit_event

_CLOSED_ORDER = ("cancelled", "rejected")
_SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
MIN_SAMPLES = 5


def _store() -> Any:
    return get_doc_store("risk_alerts")


def _orders() -> dict[str, dict[str, Any]]:
    return {order_code(o): o for o in get_order_store().list_orders()}


def _promised(p: dict[str, Any]) -> Any:
    return p.get("override_delivery_date") or p.get("complete_delivery_date")


def _live_proposals(statuses: tuple[str, ...]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    orders = _orders()
    out = []
    for p in get_date_proposal_store().recent(limit=100_000, statuses=statuses):
        o = orders.get(p["order_id"])
        if o is not None and (o.get("status") or "") not in _CLOSED_ORDER:
            out.append((p, o))
    return out


def promise_rows() -> list[dict[str, Any]]:
    shipped = {s["shipment_id"]: s.get("order_id") for s in refstore.all_rows("shipments")}
    delivered = {shipped.get(p["shipment_id"]) for p in refstore.all_rows("proof_of_delivery") if p.get("delivered_at")}
    return [{"order_id": p["order_id"], "plant_id": o.get("plant_id"), "promised_date": _promised(p),
             "delivered": p["order_id"] in delivered} for p, o in _live_proposals(("confirmed",))]


def slippage_rows(stage_breakdown: Any) -> list[dict[str, Any]]:
    applied = [u for u in get_doc_store("supplier_updates").by_index("status", "applied")
               if u.get("new_eta") and u.get("update_type") in ("eta_update", "delay")]
    applied.sort(key=lambda u: float(u.get("decided_at") or 0), reverse=True)
    latest: dict[tuple[Any, Any], Any] = {}
    by_material: dict[Any, list[Any]] = defaultdict(list)
    for u in applied:
        latest.setdefault((u["supplier_id"], u.get("material_id")), u["new_eta"])
        by_material[u.get("material_id")].append(u["new_eta"])
    out = []
    for p, o in _live_proposals(("confirmed", "ready_for_review", "provisional")):
        for lot in p.get("lots") or []:
            if not isinstance(lot, dict):
                continue
            for st in stage_breakdown(lot)["stages"]:
                if st["stage"] != "procurement" or not st.get("available_date"):
                    continue
                new_eta = latest.get((st.get("supplier_id"), st.get("material_id")))
                if new_eta is None and st.get("supplier_id") is None and by_material.get(st.get("material_id")):
                    new_eta = max(by_material[st["material_id"]])
                if new_eta:
                    out.append({"order_id": p["order_id"], "plant_id": o.get("plant_id"), "material_id": st.get("material_id"),
                                "supplier_id": st.get("supplier_id"), "planned_material_date": st["available_date"],
                                "new_eta": new_eta, "promised_date": _promised(p), "status": p["status"]})
    return out


def stuck_rows() -> list[dict[str, Any]]:
    waiting = ("received", "inventory_check", "pending_other_agents", "awaiting_planner_approval", "needs_planner_attention")
    now = datetime.now(UTC)
    latest: dict[str, dict[str, Any]] = {}
    for r in get_run_store().recent(limit=100_000):
        cur = latest.get(r["order_id"])
        if cur is None or r["updated_at"] > cur["updated_at"]:
            latest[r["order_id"]] = r
    return [{"run_id": r["run_id"], "order_id": r["order_id"], "plant_id": r.get("plant_id"), "state": r["state"],
             "age_hours": (now - r["updated_at"]).total_seconds() / 3600.0}
            for r in latest.values() if r["state"] in waiting and r["updated_at"] < now - timedelta(hours=1)]


def shortage_rows() -> list[dict[str, Any]]:
    groups: dict[tuple[Any, Any], dict[str, Any]] = {}
    for a in get_inventory_store().all_alerts():
        if a.get("status") != "open":
            continue
        g = groups.setdefault((a["material_id"], a.get("plant_id")),
                              {"material_id": a["material_id"], "plant_id": a.get("plant_id"), "qty_short": 0.0,
                               "first_shortage_date": None, "_orders": set()})
        g["qty_short"] += float(a.get("qty_short") or 0)
        d = a.get("shortage_date")
        if d and (g["first_shortage_date"] is None or str(d) < str(g["first_shortage_date"])):
            g["first_shortage_date"] = d
        g["_orders"].add(a.get("order_id"))
    return [{**{k: v for k, v in g.items() if k != "_orders"}, "orders": len(g["_orders"])} for g in groups.values()]


def supplier_rows() -> list[dict[str, Any]]:
    from src.data.rfq_hybrid import po_observation_rows

    obs: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    for r in po_observation_rows():
        promised = date.fromisoformat(str(r["promised_date"])[:10])
        arrived = date.fromisoformat(str(r["arrival_date"])[:10])
        obs[r["supplier_id"]].append((arrived <= promised, float(max(0, (arrived - promised).days))))
    received = {g["po_line_id"] for g in refstore.all_rows("grn_lines")}
    po_sup = {p["po_id"]: p.get("supplier_id") for p in refstore.all_rows("purchase_orders")}
    open_lines: dict[str, int] = defaultdict(int)
    for ln in refstore.all_rows("purchase_order_lines"):
        if ln["po_line_id"] not in received:
            open_lines[str(po_sup.get(ln["po_id"]))] += 1
    out = []
    for sup, rows in sorted(obs.items()):
        if len(rows) < MIN_SAMPLES:
            continue
        out.append({"supplier_id": sup, "on_time_rate": sum(1 for ok, _ in rows if ok) / len(rows),
                    "mean_slip_days": sum(s for _, s in rows) / len(rows), "sample_n": len(rows),
                    "open_po_lines": open_lines.get(sup, 0)})
    return out


# ---------------------------------------------------------------------------------------------------- persistence
def persist(cands: list[Any], scan_started: datetime) -> tuple[dict[str, int], list[Any]]:
    store = _store()
    r = get_redis()
    opened = refreshed = resolved = 0
    new_alerts = []
    started = scan_started.timestamp()
    with named_lock("risk_scan", wait_s=30):
        for c in cands:
            open_key = key("risk_alerts", "open", c.dedupe_key)
            existing = r.get(open_key)
            now = time.time()
            if existing and store.get(existing):
                store.update(existing, last_seen_at=now, severity=c.severity, title=c.title, evidence=c.evidence)
                refreshed += 1
                continue
            alert_id = f"RA-{uuid.uuid4().hex[:10].upper()}"
            store.put(alert_id, {"alert_id": alert_id, "alert_type": c.alert_type, "severity": c.severity,
                                 "order_id": c.order_id, "material_id": c.material_id, "supplier_id": c.supplier_id,
                                 "plant_id": c.plant_id, "title": c.title, "causes": c.causes,
                                 "suggested_actions": c.suggested_actions, "evidence": c.evidence,
                                 "dedupe_key": c.dedupe_key, "status": "open", "first_seen_at": now, "last_seen_at": now,
                                 "acknowledged_by": None, "acknowledged_at": None, "resolved_by": None,
                                 "resolved_at": None, "note": None})
            r.set(open_key, alert_id)
            opened += 1
            emit_event(None, event_type="risk.alert_opened", entity_type="alert", entity_id=alert_id, order_id=c.order_id,
                       plant_id=c.plant_id, payload={"alert_type": c.alert_type, "severity": c.severity, "title": c.title},
                       actor="agent:risk")
            c.evidence["_alert_id"] = alert_id
            new_alerts.append(c)
        for a in store.by_index("status", "open"):
            if float(a.get("last_seen_at") or 0) < started:
                store.update(a["alert_id"], status="resolved", resolved_at=time.time(), resolved_by="risk_monitor")
                r.delete(key("risk_alerts", "open", a["dedupe_key"]))
                resolved += 1
                emit_event(None, event_type="risk.alert_resolved", entity_type="alert", entity_id=a["alert_id"],
                           order_id=a.get("order_id"), payload={"resolved_by": "risk_monitor"}, actor="agent:risk")
    return {"opened": opened, "refreshed": refreshed, "auto_resolved": resolved}, new_alerts


_TRANSITIONS = {
    "acknowledge": ({"open"}, "acknowledged"),
    "resolve": ({"open", "acknowledged"}, "resolved"),
    "dismiss": ({"open", "acknowledged"}, "dismissed"),
}


def act_on_alert(alert_id: str, action: str, note: str | None, actor: str) -> dict[str, Any]:
    allowed, target = _TRANSITIONS[action]
    store = _store()
    with named_lock(f"risk_alert:{alert_id}", wait_s=10):
        row = store.get(alert_id)
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, f"Alert '{alert_id}' not found.")
        if row["status"] not in allowed:
            raise AppError(ErrorCode.INVALID_STATE, f"Alert is '{row['status']}'; cannot {action}.",
                           details={"status": row["status"]})
        now = time.time()
        if target == "acknowledged":
            store.update(alert_id, status="acknowledged", acknowledged_by=actor, acknowledged_at=now,
                         note=note if note is not None else row.get("note"))
        else:
            store.update(alert_id, status=target, resolved_by=actor, resolved_at=now,
                         note=note if note is not None else row.get("note"))
            get_redis().delete(key("risk_alerts", "open", row["dedupe_key"]))
    emit_event(None, event_type=f"risk.alert_{target}", entity_type="alert", entity_id=alert_id,
               order_id=row.get("order_id"), plant_id=row.get("plant_id"), payload={"note": note}, actor=actor)
    return {"alert_id": alert_id, "status": target}


def list_alerts(*, status: str, severity: str | None, alert_type: str | None, order_id: str | None,
                plant_id: str | None) -> list[dict[str, Any]]:
    statuses = ("open", "acknowledged") if status == "active" else (status,)
    rows = [a for s in statuses for a in _store().by_index("status", s)]
    rows = [a for a in rows if (severity is None or a.get("severity") == severity)
            and (alert_type is None or a.get("alert_type") == alert_type)
            and (order_id is None or a.get("order_id") == order_id)
            and (plant_id is None or a.get("plant_id") == plant_id.upper())]
    rows.sort(key=lambda a: str(a["alert_id"]))
    rows.sort(key=lambda a: -float(a.get("first_seen_at") or 0))
    rows.sort(key=lambda a: _SEVERITY_RANK.get(a.get("severity"), 3))
    return rows


def briefing(plant_id: str | None) -> dict[str, Any]:
    active = list_alerts(status="active", severity=None, alert_type=None, order_id=None, plant_id=None)
    if plant_id:
        active = [a for a in active if a.get("plant_id") in (plant_id.upper(), None)]
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for a in active:
        counts[(a["alert_type"], a["severity"])] += 1
    top = sorted(active, key=lambda a: (_SEVERITY_RANK.get(a.get("severity"), 3), float(a.get("first_seen_at") or 0)))[:10]
    today = datetime.now(UTC).date()
    due = []
    for p in get_date_proposal_store().recent(limit=100_000, statuses=("confirmed",)):
        d = _promised(p)
        if d and today <= date.fromisoformat(str(d)[:10]) <= today + timedelta(days=7):
            due.append({"order_id": p["order_id"], "promised_date": d})
    due.sort(key=lambda x: str(x["promised_date"]))
    return {"generated_at": datetime.now(UTC).isoformat(), "plant_id": plant_id,
            "open_alert_counts": [{"alert_type": t, "severity": s, "n": n} for (t, s), n in sorted(counts.items())],
            "top_alerts": [{k: a.get(k) for k in ("alert_id", "alert_type", "severity", "title", "order_id", "material_id",
                                                  "supplier_id", "suggested_actions", "first_seen_at")} for a in top],
            "promises_due_7d": due[:50]}
