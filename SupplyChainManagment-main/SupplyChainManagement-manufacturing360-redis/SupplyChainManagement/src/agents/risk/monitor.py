"""Risk monitor: snapshot -> pure rules -> upsert alerts (dedup) -> auto-resolve cleared -> delay drafts.

Runs on a schedule (RISK_SCAN_MINUTES). Alerts are idempotent per ``dedupe_key`` while open; an alert
whose condition no longer holds in a full scan is resolved automatically (``resolved_by='risk_monitor'``).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

from psycopg.rows import dict_row

from src.agents.risk import rules
from src.config import get_settings
from src.data.backend import is_hybrid
from src.logging_setup import setup_logger
from src.platform.db import connection, fetch_all, to_jsonable
from src.platform.events import emit_event
from src.services.read_models import _lot_stage_breakdown

logger = setup_logger("risk_monitor")


def _promise_rows() -> list[dict[str, Any]]:
    if is_hybrid():
        from src.data import risk_hybrid

        return risk_hybrid.promise_rows()
    return fetch_all(
        """
        SELECT dp.order_id, o.plant_id, COALESCE(dp.override_delivery_date, dp.complete_delivery_date) AS promised_date,
               EXISTS (SELECT 1 FROM scm.shipments s JOIN scm.proof_of_delivery pod ON pod.shipment_id = s.shipment_id
                       WHERE s.order_id = dp.order_id AND pod.delivered_at IS NOT NULL) AS delivered
        FROM scm.order_date_proposals dp
        JOIN scm.v_orders_unified o ON o.order_id = dp.order_id
        WHERE dp.status = 'confirmed' AND COALESCE(o.status, '') NOT IN ('cancelled', 'rejected');
        """
    )


def _slippage_rows() -> list[dict[str, Any]]:
    if is_hybrid():
        from src.data import risk_hybrid

        return risk_hybrid.slippage_rows(_lot_stage_breakdown)
    proposals = fetch_all(
        """
        SELECT dp.order_id, o.plant_id, dp.status, dp.lots,
               COALESCE(dp.override_delivery_date, dp.complete_delivery_date) AS promised_date
        FROM scm.order_date_proposals dp JOIN scm.v_orders_unified o ON o.order_id = dp.order_id
        WHERE dp.status IN ('confirmed', 'ready_for_review', 'provisional')
          AND COALESCE(o.status, '') NOT IN ('cancelled', 'rejected');
        """
    )
    etas = fetch_all(
        """
        SELECT DISTINCT ON (supplier_id, material_id) supplier_id, material_id, new_eta
        FROM scm.supplier_updates
        WHERE status = 'applied' AND new_eta IS NOT NULL AND update_type IN ('eta_update', 'delay')
        ORDER BY supplier_id, material_id, decided_at DESC NULLS LAST;
        """
    )
    latest = {(e["supplier_id"], e["material_id"]): e["new_eta"] for e in etas}
    by_material = {}
    for e in etas:
        by_material.setdefault(e["material_id"], []).append(e["new_eta"])
    out = []
    for p in proposals:
        for lot in p.get("lots") or []:
            if not isinstance(lot, dict):
                continue
            for st in _lot_stage_breakdown(lot)["stages"]:
                if st["stage"] != "procurement" or not st.get("available_date"):
                    continue
                key = (st.get("supplier_id"), st.get("material_id"))
                new_eta = latest.get(key)
                if new_eta is None and st.get("supplier_id") is None and by_material.get(st.get("material_id")):
                    new_eta = max(by_material[st["material_id"]])
                if new_eta:
                    out.append({"order_id": p["order_id"], "plant_id": p.get("plant_id"), "material_id": st.get("material_id"),
                                "supplier_id": st.get("supplier_id"), "planned_material_date": st["available_date"],
                                "new_eta": new_eta, "promised_date": p.get("promised_date"), "status": p["status"]})
    return out


def _stuck_rows() -> list[dict[str, Any]]:
    if is_hybrid():
        from src.data import risk_hybrid

        return risk_hybrid.stuck_rows()
    return fetch_all(
        """
        SELECT run_id, order_id, plant_id, state, EXTRACT(EPOCH FROM (now() - updated_at)) / 3600.0 AS age_hours
        FROM scm.order_orchestration_runs r
        WHERE state IN ('received', 'inventory_check', 'pending_other_agents', 'awaiting_planner_approval', 'needs_planner_attention')
          AND updated_at < now() - interval '1 hour'
          AND updated_at = (SELECT MAX(updated_at) FROM scm.order_orchestration_runs r2 WHERE r2.order_id = r.order_id);
        """
    )


def _shortage_rows() -> list[dict[str, Any]]:
    if is_hybrid():
        from src.data import risk_hybrid

        return risk_hybrid.shortage_rows()
    return fetch_all(
        """
        SELECT material_id, plant_id, SUM(qty_short) AS qty_short, MIN(shortage_date) AS first_shortage_date,
               COUNT(DISTINCT order_id) AS orders
        FROM scm.shortage_alerts WHERE status = 'open' GROUP BY material_id, plant_id;
        """
    )


def _supplier_rows() -> list[dict[str, Any]]:
    if is_hybrid():
        from src.data import risk_hybrid

        return risk_hybrid.supplier_rows()
    return fetch_all(
        """
        SELECT st.supplier_id, AVG(st.on_time_rate) AS on_time_rate, AVG(st.mean_slip_days) AS mean_slip_days,
               SUM(st.sample_n) AS sample_n,
               (SELECT COUNT(*) FROM scm.purchase_order_lines pol JOIN scm.purchase_orders po ON po.po_id = pol.po_id
                WHERE po.supplier_id = st.supplier_id
                  AND NOT EXISTS (SELECT 1 FROM scm.grn_lines gl WHERE gl.po_line_id = pol.po_line_id)) AS open_po_lines
        FROM scm.supplier_lead_time_stats st
        WHERE st.supplier_id IS NOT NULL AND COALESCE(st.sample_n, 0) >= 5
        GROUP BY st.supplier_id;
        """
    )


def evaluate(today: date) -> list[rules.AlertCandidate]:
    s = get_settings()
    cands: list[rules.AlertCandidate] = []
    cands += rules.promise_breach(_promise_rows(), today)
    cands += rules.eta_slippage(_slippage_rows(), today, s.risk_at_risk_slack_days)
    cands += rules.stuck_runs(_stuck_rows())
    cands += rules.material_shortages(_shortage_rows(), today, s.allocation_horizon_days)
    cands += rules.supplier_degradation(_supplier_rows())
    return cands


def persist(cands: list[rules.AlertCandidate], scan_started: datetime) -> dict[str, int]:
    if is_hybrid():
        from src.data import risk_hybrid

        h_out, h_new = risk_hybrid.persist(cands, scan_started)
        _draft_delay_alerts(h_new)
        return h_out
    opened = refreshed = resolved = 0
    new_alerts: list[rules.AlertCandidate] = []
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        for c in cands:
            alert_id = f"RA-{uuid.uuid4().hex[:10].upper()}"
            cur.execute(
                """
                INSERT INTO scm.risk_alerts (alert_id, alert_type, severity, order_id, material_id, supplier_id, plant_id,
                                             title, causes, suggested_actions, evidence, dedupe_key)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s)
                ON CONFLICT (dedupe_key) WHERE status IN ('open', 'acknowledged')
                DO UPDATE SET last_seen_at = now(), severity = EXCLUDED.severity, title = EXCLUDED.title,
                              evidence = EXCLUDED.evidence
                RETURNING alert_id, (xmax = 0) AS inserted;
                """,
                (alert_id, c.alert_type, c.severity, c.order_id, c.material_id, c.supplier_id, c.plant_id, c.title,
                 json.dumps(c.causes), json.dumps(c.suggested_actions), json.dumps(to_jsonable(c.evidence)), c.dedupe_key),
            )
            row = cur.fetchone()
            if row["inserted"]:
                opened += 1
                new_alerts.append(c)
                emit_event(cur, event_type="risk.alert_opened", entity_type="alert", entity_id=row["alert_id"],
                           order_id=c.order_id, plant_id=c.plant_id,
                           payload={"alert_type": c.alert_type, "severity": c.severity, "title": c.title}, actor="agent:risk")
                c.evidence["_alert_id"] = row["alert_id"]
            else:
                refreshed += 1
        cur.execute(
            """
            UPDATE scm.risk_alerts SET status = 'resolved', resolved_at = now(), resolved_by = 'risk_monitor'
            WHERE status = 'open' AND last_seen_at < %s
            RETURNING alert_id, order_id;
            """,
            (scan_started,),
        )
        for r in cur.fetchall():
            resolved += 1
            emit_event(cur, event_type="risk.alert_resolved", entity_type="alert", entity_id=r["alert_id"],
                       order_id=r["order_id"], payload={"resolved_by": "risk_monitor"}, actor="agent:risk")
    _draft_delay_alerts(new_alerts)
    return {"opened": opened, "refreshed": refreshed, "auto_resolved": resolved}


def _draft_delay_alerts(new_alerts: list[rules.AlertCandidate]) -> None:
    """Customer delay drafts for newly opened high/critical risks on confirmed promises (human-approved send)."""
    from src.agents.communications.agent import draft_delay_alert
    from src.platform.errors import AppError

    for c in new_alerts:
        if c.alert_type not in ("order_at_risk", "promise_breach") or c.severity not in ("high", "critical") or not c.order_id:
            continue
        prev = c.evidence.get("promised_date")
        if prev is None:
            continue
        try:
            draft_delay_alert(c.order_id, alert_id=c.evidence.get("_alert_id") or c.dedupe_key, previous_date=prev,
                              new_date=None, use_llm=False)
        except AppError as exc:
            logger.info(f"Delay draft skipped for {c.order_id}: {exc.code}")


def run_risk_scan(today: date | None = None) -> dict[str, int]:
    started = datetime.now(UTC)
    today = today or started.date()
    cands = evaluate(today)
    out = persist(cands, started)
    out["candidates"] = len(cands)
    logger.info(f"Risk scan complete: {out}")
    return out


def daily_briefing(plant_id: str | None = None) -> dict[str, Any]:
    """Morning summary for leaders: open alerts by severity/type, top items, promises due this week."""
    if is_hybrid():
        from src.data import risk_hybrid

        return to_jsonable(risk_hybrid.briefing(plant_id))
    params: list[Any] = []
    plant_clause = ""
    if plant_id:
        plant_clause = " AND (plant_id = %s OR plant_id IS NULL)"
        params.append(plant_id.upper())
    counts = fetch_all(
        f"SELECT alert_type, severity, COUNT(*) AS n FROM scm.risk_alerts WHERE status IN ('open','acknowledged'){plant_clause} "
        "GROUP BY alert_type, severity ORDER BY alert_type, severity;",
        params,
    )
    top = fetch_all(
        f"SELECT alert_id, alert_type, severity, title, order_id, material_id, supplier_id, suggested_actions, first_seen_at "
        f"FROM scm.risk_alerts WHERE status IN ('open','acknowledged'){plant_clause} "
        "ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, first_seen_at "
        "LIMIT 10;",
        params,
    )
    due = fetch_all(
        """
        SELECT order_id, COALESCE(override_delivery_date, complete_delivery_date) AS promised_date
        FROM scm.order_date_proposals
        WHERE status = 'confirmed'
          AND COALESCE(override_delivery_date, complete_delivery_date) BETWEEN CURRENT_DATE AND CURRENT_DATE + 7
        ORDER BY 2 LIMIT 50;
        """
    )
    return {"generated_at": datetime.now(UTC).isoformat(), "plant_id": plant_id, "open_alert_counts": counts,
            "top_alerts": top, "promises_due_7d": due}
