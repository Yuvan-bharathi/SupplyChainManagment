"""Read models for the v1 agent API (lists, details, explanations, audit) over the unified views.

All functions return JSON-safe dicts. Filtering is whitelisted; no caller-provided SQL fragments.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from src.data.backend import is_hybrid
from src.platform.db import Page, fetch_all, fetch_one, paginate
from src.platform.errors import AppError, ErrorCode

# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

ORDER_SORTS = {
    "created_desc": "created_at DESC NULLS LAST, order_id DESC",
    "created_asc": "created_at ASC NULLS LAST, order_id ASC",
    "requested_asc": "requested_date ASC NULLS LAST, order_id ASC",
    "days_late_desc": "COALESCE(days_late, 0) DESC, order_id ASC",
    "value_desc": "COALESCE(total_amount, 0) DESC, order_id ASC",
}


def list_orders(
    *,
    page: Page,
    workflow_state: str | None = None,
    date_status: str | None = None,
    plant_id: str | None = None,
    customer: str | None = None,
    source: str | None = None,
    requested_from: date | None = None,
    requested_to: date | None = None,
    at_risk: bool | None = None,
    q: str | None = None,
    sort: str = "created_desc",
    stage: int | None = None,
    open_only: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        if sort not in ORDER_SORTS:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"Unknown sort '{sort}'.", details={"allowed": sorted(ORDER_SORTS)})
        rows, meta = views_hybrid.list_orders(
            page=page, workflow_state=workflow_state, date_status=date_status, plant_id=plant_id, customer=customer,
            source=source, requested_from=requested_from, requested_to=requested_to, at_risk=at_risk, q=q, sort=sort,
            stage=stage, open_only=open_only)
        return [_decorate_order(r) for r in rows], meta
    from src.services.ui_views import CLOSED_STATUSES, ORDERS_WITH_STAGE_SQL

    clauses: list[str] = ["TRUE"]
    params: list[Any] = []
    if stage is not None:
        clauses.append("stage = %s")
        params.append(stage)
    if open_only:
        clauses.append("(status IS NULL OR status <> ALL(%s))")
        params.append(list(CLOSED_STATUSES))
    if workflow_state:
        clauses.append("workflow_state = %s")
        params.append(workflow_state)
    if date_status:
        clauses.append("date_proposal_status = %s")
        params.append(date_status)
    if plant_id:
        clauses.append("plant_id = %s")
        params.append(plant_id.upper())
    if source:
        clauses.append("source = %s")
        params.append(source)
    if customer:
        clauses.append("(customer_id ILIKE %s OR client_name ILIKE %s)")
        params += [f"%{customer}%", f"%{customer}%"]
    if requested_from:
        clauses.append("NULLIF(requested_date, '')::date >= %s")
        params.append(requested_from)
    if requested_to:
        clauses.append("NULLIF(requested_date, '')::date <= %s")
        params.append(requested_to)
    if at_risk is True:
        clauses.append("(open_risk_alerts > 0 OR meets_request IS FALSE OR workflow_state IN ('failed', 'needs_planner_attention'))")
    elif at_risk is False:
        clauses.append("(open_risk_alerts = 0 AND meets_request IS NOT FALSE AND COALESCE(workflow_state, '') NOT IN ('failed', 'needs_planner_attention'))")
    if q:
        clauses.append("(order_id ILIKE %s OR po_number ILIKE %s)")
        params += [f"%{q}%", f"%{q}%"]
    order_by = ORDER_SORTS.get(sort)
    if order_by is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"Unknown sort '{sort}'.", details={"allowed": sorted(ORDER_SORTS)})
    sql = f"SELECT * FROM ({ORDERS_WITH_STAGE_SQL}) s WHERE {' AND '.join(clauses)} ORDER BY {order_by}"
    rows, meta = paginate(sql, params, page)
    return [_decorate_order(r) for r in rows], meta


def _decorate_order(r: dict[str, Any]) -> dict[str, Any]:
    """Derive UI-ready flags so every client computes 'at risk' identically."""
    reasons = []
    if (r.get("open_risk_alerts") or 0) > 0:
        reasons.append("open_risk_alerts")
    if r.get("meets_request") is False:
        reasons.append("date_misses_request")
    if r.get("workflow_state") in ("failed", "needs_planner_attention"):
        reasons.append(f"workflow_{r.get('workflow_state')}")
    from src.services.ui_views import stage_name

    if "stage" in r:
        r["stage_name"] = stage_name(r.get("stage"))
    r["at_risk"] = bool(reasons)
    r["at_risk_reasons"] = reasons
    r["needs_action"] = r.get("workflow_state") in ("awaiting_planner_approval", "needs_planner_attention") or r.get(
        "date_proposal_status"
    ) in ("ready_for_review", "provisional", "needs_planner_attention")
    return r


def order_items(order_id: str) -> list[dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.order_items(order_id)
    rows = fetch_all(
        """
        SELECT item_id, product_id, NULL::text AS sku, NULL::text AS product_text, quantity, unit_price, uom,
               line_status, bom_id, NULL::text AS expected_delivery_date
        FROM scm.customer_order_items WHERE order_id = %s
        ORDER BY item_id;
        """,
        (order_id,),
    )
    if rows:
        return rows
    return fetch_all(
        """
        SELECT coi.item_id, coi.product_id, coi.sku, coi.product AS product_text, coi.quantity, coi.unit_price,
               NULL::text AS uom, NULL::text AS line_status, coi.bom_id, coi.expected_delivery_date::text AS expected_delivery_date
        FROM public.customer_order_items coi
        JOIN public.customer_orders co ON co.id = coi.order_fk_id
        WHERE COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) = %s
        ORDER BY coi.item_id;
        """,
        (order_id,),
    )


def get_order(order_id: str) -> dict[str, Any]:
    from src.services.ui_views import ORDERS_WITH_STAGE_SQL, order_checks

    if is_hybrid():
        from src.data import views_hybrid

        hrow = views_hybrid.get_order_row(order_id)
        if hrow is None:
            raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
        horder = _decorate_order(hrow)
        horder["items"] = order_items(order_id)
        horder.update(views_hybrid.order_detail_extras(order_id))
        horder["checks"] = order_checks(horder)
        horder["available_actions"] = available_order_actions(horder)
        return horder
    row = fetch_one(f"SELECT * FROM ({ORDERS_WITH_STAGE_SQL}) s WHERE order_id = %s;", (order_id,))
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
    order = _decorate_order(row)
    order["items"] = order_items(order_id)
    order["pending_allocation_proposals"] = fetch_all(
        """
        SELECT p.proposal_id, p.status, p.recommended_option, p.expires_at
        FROM scm.allocation_proposals p
        JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
        WHERE %s = ANY(c.order_ids) AND p.status = 'pending_approval'
        ORDER BY p.created_at DESC;
        """,
        (order_id,),
    )
    order["open_risk_alerts_detail"] = fetch_all(
        "SELECT alert_id, alert_type, severity, title, suggested_actions, last_seen_at FROM scm.risk_alerts "
        "WHERE order_id = %s AND status IN ('open', 'acknowledged') ORDER BY severity DESC, last_seen_at DESC;",
        (order_id,),
    )
    order["pending_drafts"] = fetch_all(
        "SELECT draft_id, kind, subject, created_at FROM scm.communication_drafts "
        "WHERE order_id = %s AND status = 'pending_review' ORDER BY created_at DESC;",
        (order_id,),
    )
    order["pending_change_requests"] = fetch_all(
        "SELECT change_id, change_type, requested_changes, created_at FROM scm.order_change_requests "
        "WHERE order_id = %s AND status = 'pending_review' ORDER BY created_at DESC;",
        (order_id,),
    )
    order["checks"] = order_checks(order)
    order["available_actions"] = available_order_actions(order)
    return order


def available_order_actions(order: dict[str, Any]) -> list[str]:
    """Server-side action list so the UI never re-implements workflow rules."""
    actions = ["view_audit", "simulate"]
    dps = order.get("date_proposal_status")
    if dps in ("ready_for_review", "provisional", "needs_planner_attention"):
        actions += ["confirm_date", "reject_date", "override_date"]
    if order.get("pending_allocation_proposals"):
        actions.append("decide_allocation")
    if order.get("workflow_state") in ("failed", "needs_planner_attention"):
        actions.append("reprocess")
    if order.get("pending_drafts"):
        actions.append("review_drafts")
    if order.get("pending_change_requests"):
        actions.append("review_changes")
    actions.append("request_change")
    return actions


def order_value(order_id: str) -> Decimal | None:
    if is_hybrid():
        from src.data import views_hybrid

        v = views_hybrid.order_value(order_id)
        return None if v is None else Decimal(str(v))
    row = fetch_one("SELECT total_amount FROM scm.v_orders_unified WHERE order_id = %s LIMIT 1;", (order_id,))
    if not row or row.get("total_amount") is None:
        return None
    return Decimal(str(row["total_amount"]))


def proposal_value_at_stake(proposal_id: str) -> Decimal | None:
    """Sum of order values in the proposal's conflict (used for approval-limit enforcement)."""
    if is_hybrid():
        from src.data import views_hybrid
        from src.data.factory import get_doc_store

        prop = get_doc_store("allocation_proposals").get(proposal_id)
        if not prop:
            return None
        vals = [views_hybrid.order_value(o) for o in prop.get("order_ids") or []]
        return Decimal(str(sum(float(v) for v in vals if v is not None))) if any(v is not None for v in vals) else None
    row = fetch_one(
        """
        SELECT SUM(COALESCE(o.total_amount, 0)) AS v
        FROM scm.allocation_proposals p
        JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
        JOIN scm.v_orders_unified o ON o.order_id = ANY(c.order_ids)
        WHERE p.proposal_id = %s;
        """,
        (proposal_id,),
    )
    if not row or row.get("v") is None:
        return None
    return Decimal(str(row["v"]))


# ---------------------------------------------------------------------------
# Structured explanations ("why this date?")
# ---------------------------------------------------------------------------


def _lot_stage_breakdown(lot: dict[str, Any]) -> dict[str, Any]:
    stages: list[dict[str, Any]] = []
    src = str(lot.get("source") or "")
    stages.append(
        {
            "stage": "inventory",
            "detail": {"S1": "finished goods in stock", "S3": "built from free raw material"}.get(src[:2], src),
            "source": src,
            "qty": lot.get("qty"),
        }
    )
    # lots written by the state machine use rfq_result / planning_result / transport_plan; older keys are still accepted
    for key in ("rfq_result", "rfq", "procurement_rfq", "rfq_response"):
        rfq = lot.get(key)
        if isinstance(rfq, dict):
            recs = rfq.get("recommendations") or rfq.get("materials") or []
            for m in recs if isinstance(recs, list) else []:
                stages.append(
                    {
                        "stage": "procurement",
                        "material_id": m.get("material_id"),
                        "supplier_id": m.get("supplier_id"),
                        "available_date": m.get("material_available_date") or m.get("available_date")
                        or m.get("expected_arrival_p80"),
                        "confidence": m.get("confidence"),
                    }
                )
            break
    for key in ("planning_result", "planning", "production_planning", "planning_response"):
        pl = lot.get(key)
        if isinstance(pl, dict):
            stages.append(
                {
                    "stage": "production",
                    "status": pl.get("status"),
                    "start_date": pl.get("start_date") or pl.get("planned_start_date"),
                    "finish_date": pl.get("finish_date") or pl.get("ready_date") or pl.get("planned_finish_date"),
                    "is_indicative": True,
                }
            )
            break
    for key in ("transport_plan", "transport", "transport_response"):
        tr = lot.get(key)
        if isinstance(tr, dict):
            stages.append(
                {
                    "stage": "transport",
                    "dispatch_date": tr.get("dispatch_date"),
                    "delivery_date": tr.get("delivery_date"),
                    "transit_days": tr.get("transit_days") or tr.get("duration_days") or tr.get("transit_days_used"),
                    "confidence": tr.get("confidence"),
                }
            )
            break
    return {"lot_id": lot.get("lot_id"), "source": src, "qty": lot.get("qty"), "stages": stages, "flags": lot.get("flags") or []}


def build_date_explanation(dp: dict[str, Any], *, planning_is_indicative: bool) -> dict[str, Any]:
    """Convert a stored date proposal into the standard explanation contract."""
    reasons: list[str] = []
    if dp.get("critical_stage"):
        reasons.append(f"Critical path stage: {dp['critical_stage']}.")
    if dp.get("meets_request") is False:
        reasons.append(f"Complete delivery is {dp.get('days_late') or 0} day(s) after the requested date.")
    elif dp.get("meets_request") is True:
        reasons.append("Complete delivery meets the requested date.")
    flags = list(dp.get("flags") or [])
    if "provisional" in flags:
        reasons.append("Date assumes a purchase order is approved (provisional).")
    assumptions = list(dp.get("assumptions") or [])
    if planning_is_indicative:
        assumptions.append("Production dates come from the indicative capacity planner, not a finite scheduler.")
    validation = dp.get("validation_report") or {}
    return {
        "decision": {
            "first_delivery_date": dp.get("first_delivery_date"),
            "complete_delivery_date": dp.get("complete_delivery_date"),
            "status": dp.get("status"),
        },
        "confidence": dp.get("confidence"),
        "is_indicative": planning_is_indicative,
        "reasons": reasons,
        "narrative": dp.get("explanation"),
        "lots": [_lot_stage_breakdown(lt) for lt in (dp.get("lots") or []) if isinstance(lt, dict)],
        "evidence": [
            {"type": "date_proposal", "id": dp.get("proposal_id")},
            {"type": "orchestration_run", "id": dp.get("run_id")},
        ],
        "validation": {"valid": validation.get("valid"), "rules": validation.get("rule_results") or {}},
        "assumptions": assumptions,
        "flags": flags,
        "alternatives": (dp.get("requested_dates") or {}).get("delivery_options") or {},
    }


def get_date_explanation(order_id: str) -> dict[str, Any]:
    from src.config import get_settings

    if is_hybrid():
        from src.data import views_hybrid

        dp = views_hybrid.date_proposal_for_explanation(order_id)
    else:
        dp = fetch_one(
            "SELECT * FROM scm.order_date_proposals WHERE order_id = %s AND status <> 'superseded' "
            "ORDER BY created_at DESC LIMIT 1;",
            (order_id,),
        )
    if dp is None:
        raise AppError(ErrorCode.NOT_FOUND, f"No delivery date proposal for order '{order_id}'.")
    return build_date_explanation(dp, planning_is_indicative=get_settings().planning_provider == "dummy")


# ---------------------------------------------------------------------------
# Audit & intake queues
# ---------------------------------------------------------------------------


def order_audit(order_id: str, page: Page) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.order_audit(order_id, page)
    return paginate(
        "SELECT * FROM scm.v_order_audit_timeline WHERE order_id = %s ORDER BY at ASC",
        [order_id],
        page,
    )


def list_intake_emails(*, page: Page, classification: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_intake_emails(page=page, classification=classification)
    params: list[Any] = []
    where = "TRUE"
    if classification:
        where = "pe.classification = %s"
        params.append(classification)
    sql = f"""
        SELECT pe.message_id, pe.sender, pe.subject, pe.received_at, pe.classification, pe.processed_at,
               COALESCE(NULLIF(co.order_id, ''), CASE WHEN co.id IS NOT NULL THEN 'SO-E' || LPAD(co.id::text, 5, '0') END) AS order_id,
               co.status AS order_status, co.confidence AS order_confidence,
               e.id AS enquiry_id, e.status AS enquiry_status
        FROM public.processed_emails pe
        LEFT JOIN public.customer_orders co ON co.email_message_id = pe.message_id
        LEFT JOIN public.enquiries e ON e.email_message_id = pe.message_id
        WHERE {where}
        ORDER BY pe.processed_at DESC, pe.message_id
    """
    return paginate(sql, params, page)


def list_enquiries(*, page: Page, status: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_enquiries(page=page, status=status)
    params: list[Any] = []
    where = "TRUE"
    if status:
        where = "e.status = %s"
        params.append(status)
    sql = f"""
        SELECT e.id AS enquiry_id, e.email_message_id, e.client_name, e.contact_email, e.enquiry_type, e.product,
               e.quantity, e.target_price, e.currency, e.expected_delivery_date, e.message_summary,
               e.missing_information, e.status, e.confidence, e.created_at,
               (SELECT q.quote_id FROM scm.quotes q WHERE q.enquiry_id = e.id AND q.status <> 'superseded'
                ORDER BY q.created_at DESC LIMIT 1) AS latest_quote_id
        FROM public.enquiries e
        WHERE {where}
        ORDER BY e.created_at DESC, e.id DESC
    """
    return paginate(sql, params, page)


def list_unmapped_products(*, page: Page, status: str = "open") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_unmapped_products(page=page, status=status)
    return paginate(
        "SELECT item_id, order_id, sku, product_text, status, created_at, resolved_by, resolved_at "
        "FROM scm.unmapped_product_queue WHERE status = %s ORDER BY created_at ASC, item_id",
        [status],
        page,
    )


def list_review_queue(*, page: Page, status: str = "open") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_review_queue(page=page, status=status)
    return paginate(
        "SELECT review_id, conflict_id, proposal_id, order_id, reason, missing_fields, errors, status, created_at "
        "FROM scm.inventory_review_queue WHERE status = %s ORDER BY created_at ASC",
        [status],
        page,
    )
