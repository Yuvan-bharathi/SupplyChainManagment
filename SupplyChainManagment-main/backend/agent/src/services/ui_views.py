"""Read models behind the Order Agents UI screens (dashboard, approvals inbox, stages 2-5).

Every function is read-only and answers in a single SQL round trip where possible (one JSON object built by
Postgres), because each round trip to the hosted database costs far more than the query itself.
Numbers come straight from the agents' own records, so a screen can never disagree with the agent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.agents.documents.common import gstin_format_ok, gstin_state_code
from src.data.backend import is_hybrid
from src.platform.auth import Principal, Role
from src.platform.db import Page, fetch_one, paginate
from src.platform.errors import AppError, ErrorCode

# ---------------------------------------------------------------------------
# Order stage (1-6) shared by the order list, order detail and dashboard
# ---------------------------------------------------------------------------

STAGES: dict[int, str] = {
    1: "Order Intake",
    2: "Stock Check",
    3: "Sourcing & PO",
    4: "Inward Goods",
    5: "Production & Dispatch",
    6: "Settlement",
}
CLOSED_STATUSES = ("closed", "declined", "cancelled")

# Per-order quantity and open shortages. Intake orders keep their lines in public.*; dataset orders in scm.*.
_ORDER_BASE_SQL = """
SELECT o.*, q.total_qty, q.line_count, COALESCE(sa.n, 0) AS open_shortage_alerts
FROM scm.v_order_overview o
LEFT JOIN LATERAL (
    SELECT COALESCE(
        (SELECT json_build_object('total_qty', SUM(ci.quantity), 'line_count', COUNT(*))
           FROM scm.customer_order_items ci WHERE ci.order_id = o.order_id HAVING COUNT(*) > 0),
        (SELECT json_build_object('total_qty', SUM(coi.quantity), 'line_count', COUNT(*))
           FROM public.customer_order_items coi JOIN public.customer_orders co ON co.id = coi.order_fk_id
          WHERE o.source = 'intake'
            AND COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) = o.order_id
         HAVING COUNT(*) > 0)
    ) AS j
) qj ON TRUE
LEFT JOIN LATERAL (SELECT (qj.j->>'total_qty')::numeric AS total_qty, (qj.j->>'line_count')::int AS line_count) q ON TRUE
LEFT JOIN LATERAL (SELECT COUNT(*) AS n FROM scm.shortage_alerts s WHERE s.order_id = o.order_id AND s.status = 'open') sa ON TRUE
"""

# Stage rules, most advanced evidence first. Documented for the UI team in docs/ui_api_mapping.md.
_STAGE_SQL = """
CASE
  WHEN b.status IN ('declined', 'cancelled') THEN NULL
  WHEN b.status IN ('closed', 'delivered') THEN 6
  WHEN b.status IN ('shipped', 'in_production') THEN 5
  WHEN b.status IN ('confirmed', 'promised') AND b.open_shortage_alerts > 0 THEN 4
  WHEN b.status IN ('confirmed', 'promised') THEN 5
  WHEN b.date_proposal_status IN ('ready_for_review', 'provisional', 'needs_planner_attention')
       OR b.workflow_state IN ('pending_other_agents', 'ready_for_review', 'provisional') THEN 3
  WHEN b.status = 'allocation_pending_approval'
       OR b.workflow_state IN ('received', 'inventory_check', 'awaiting_planner_approval',
                               'needs_planner_attention', 'inventory_resolved') THEN 2
  ELSE 1
END
"""
_STAGE_STATUS_SQL = """
CASE
  WHEN b.status IN ('declined', 'cancelled') THEN b.status
  WHEN b.status = 'closed' THEN 'settled'
  WHEN b.status = 'delivered' THEN 'delivered'
  WHEN b.status = 'shipped' THEN 'in_transit'
  WHEN b.status = 'in_production' THEN 'in_production'
  WHEN b.status IN ('confirmed', 'promised') AND b.open_shortage_alerts > 0 THEN 'awaiting_material'
  WHEN b.status IN ('confirmed', 'promised') THEN 'ready_for_production'
  WHEN b.date_proposal_status IN ('ready_for_review', 'provisional', 'needs_planner_attention') THEN 'date_awaiting_review'
  WHEN b.workflow_state IN ('pending_other_agents', 'ready_for_review', 'provisional') THEN 'sourcing_and_planning'
  WHEN b.status = 'allocation_pending_approval' OR b.workflow_state = 'awaiting_planner_approval'
       THEN 'awaiting_allocation_approval'
  WHEN b.workflow_state = 'needs_planner_attention' THEN 'needs_planner_attention'
  WHEN b.workflow_state IN ('received', 'inventory_check', 'inventory_resolved') THEN 'checking_stock'
  WHEN b.status = 'needs_review' THEN 'needs_review'
  ELSE 'received'
END
"""
ORDERS_WITH_STAGE_SQL = (
    f"SELECT b.*, ({_STAGE_SQL}) AS stage, ({_STAGE_STATUS_SQL}) AS stage_status FROM ({_ORDER_BASE_SQL}) b"
)


def stage_name(stage: int | None) -> str | None:
    return STAGES.get(stage) if stage else None


def _ts(col: str) -> str:
    """Source tables mix text and timestamptz columns; normalise for sorting."""
    return f"NULLIF({col}::text, '')::timestamptz"


# ---------------------------------------------------------------------------
# Approvals inbox
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ApprovalSource:
    item_type: str
    roles: tuple[Role, ...]   # who may decide
    sql: str                  # selects item_type, item_id, order_id, title, summary, created_at, expires_at, href
    needs_table: str | None = None


APPROVAL_SOURCES: tuple[ApprovalSource, ...] = (
    ApprovalSource("allocation_proposal", (Role.PLANNER,), f"""
        SELECT 'allocation_proposal'::text, p.proposal_id, c.order_ids[1], 'Stock allocation decision'::text,
               'Orders ' || array_to_string(c.order_ids, ', ') || ' compete for ' || array_to_string(c.material_ids, ', '),
               {_ts('p.created_at')}, {_ts('p.expires_at')}, '/api/v1/allocation-proposals/' || p.proposal_id
        FROM scm.allocation_proposals p JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
        WHERE p.status = 'pending_approval'"""),
    ApprovalSource("date_proposal", (Role.PLANNER,), f"""
        SELECT 'date_proposal'::text, d.proposal_id, d.order_id, 'Delivery date to confirm'::text,
               'Proposed ' || COALESCE(d.complete_delivery_date::text, 'date pending')
                 || CASE WHEN d.meets_request IS FALSE THEN ' (' || COALESCE(d.days_late, 0) || ' days late)' ELSE '' END,
               {_ts('d.created_at')}, NULL::timestamptz, '/api/v1/orders/' || d.order_id || '/explanation'
        FROM scm.order_date_proposals d
        WHERE d.status IN ('ready_for_review', 'provisional', 'needs_planner_attention')"""),
    ApprovalSource("intake_order", (Role.PLANNER,), f"""
        SELECT 'intake_order'::text, o.order_id, o.order_id, 'Extracted order needs review'::text,
               'PO ' || COALESCE(o.po_number, '-') || ' from ' || COALESCE(o.client_name, o.customer_id, 'unknown customer'),
               {_ts('o.created_at')}, NULL::timestamptz, '/api/v1/orders/' || o.order_id
        FROM scm.v_order_overview o WHERE o.status = 'needs_review'"""),
    ApprovalSource("order_change", (Role.PLANNER,), f"""
        SELECT 'order_change'::text, r.change_id, r.order_id, 'Customer change request'::text,
               r.change_type || ' for PO ' || COALESCE(r.po_number, '-'),
               {_ts('r.created_at')}, NULL::timestamptz, '/api/v1/order-changes/' || r.change_id || '/decision'
        FROM scm.order_change_requests r WHERE r.status = 'pending_review'"""),
    ApprovalSource("supplier_update", (Role.BUYER, Role.PLANNER), f"""
        SELECT 'supplier_update'::text, u.update_id, NULL::text, 'Supplier update to apply'::text,
               u.update_type || ' on PO ' || COALESCE(u.po_number, '-') || COALESCE(' for ' || u.material_id, ''),
               {_ts('u.created_at')}, NULL::timestamptz, '/api/v1/supplier-updates/' || u.update_id || '/decision'
        FROM scm.supplier_updates u WHERE u.status = 'pending_review'"""),
    ApprovalSource("draft", (Role.SALES, Role.PLANNER), f"""
        SELECT 'draft'::text, d.draft_id, d.order_id, 'Email draft to send'::text,
               d.kind || ': ' || d.subject,
               {_ts('d.created_at')}, NULL::timestamptz, '/api/v1/drafts/' || d.draft_id
        FROM scm.communication_drafts d WHERE d.status = 'pending_review'"""),
    ApprovalSource("document", (Role.BUYER, Role.SALES, Role.PLANNER), f"""
        SELECT 'document'::text, d.document_id, d.order_id, d.title,
               replace(d.doc_type, '_', ' ') || ' v' || d.version
                 || CASE WHEN d.blocking_issues > 0 THEN ' · ' || d.blocking_issues || ' blocking issue(s)' ELSE '' END,
               {_ts('d.created_at')}, NULL::timestamptz, '/api/v1/documents/' || d.document_id
        FROM scm.documents d WHERE d.status = 'draft'""", needs_table="scm.documents"),
    ApprovalSource("inventory_review", (Role.PLANNER,), f"""
        SELECT 'inventory_review'::text, q.review_id, q.order_id, 'Stock decision needs a person'::text,
               COALESCE(q.reason, 'Agent output failed verification'),
               {_ts('q.created_at')}, NULL::timestamptz, '/api/v1/review-queue'
        FROM scm.inventory_review_queue q WHERE q.status = 'open'"""),
    ApprovalSource("unmapped_product", (Role.PLANNER,), f"""
        SELECT 'unmapped_product'::text, q.item_id::text, q.order_id, 'Unknown product on an order'::text,
               COALESCE(q.product_text, q.sku, 'product not recognised'),
               {_ts('q.created_at')}, NULL::timestamptz, '/api/v1/intake/unmapped-products'
        FROM scm.unmapped_product_queue q WHERE q.status = 'open'"""),
)
APPROVAL_TYPES = tuple(s.item_type for s in APPROVAL_SOURCES)

_existing_tables: set[str] = set()


def _table_exists(name: str) -> bool:
    """Cached once present (tables are never dropped at runtime); re-checked while missing."""
    if is_hybrid() or name in _existing_tables:
        return True
    row = fetch_one("SELECT to_regclass(%s) IS NOT NULL AS ok;", (name,))
    if row and row["ok"]:
        _existing_tables.add(name)
        return True
    return False


def approval_sources_for(principal: Principal | None, *, scope: str = "mine", item_type: str | None = None) -> list[ApprovalSource]:
    out = []
    for src in APPROVAL_SOURCES:
        if item_type and src.item_type != item_type:
            continue
        if scope == "mine" and (principal is None or not principal.has_any(*src.roles)):
            continue
        if src.needs_table and not _table_exists(src.needs_table):
            continue
        out.append(src)
    return out


_APPROVAL_COLUMNS = "item_type, item_id, order_id, title, summary, created_at, expires_at, href"


def _approval_union(sources: list[ApprovalSource]) -> str:
    return " UNION ALL ".join(f"({s.sql})" for s in sources)


def list_approvals(principal: Principal, *, page: Page, scope: str = "mine", item_type: str | None = None,
                   order_id: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    sources = approval_sources_for(principal, scope=scope, item_type=item_type)
    if not sources:
        return [], page.meta(0)
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_approvals(principal, {s.item_type: s.roles for s in APPROVAL_SOURCES}, page=page, scope=scope,
                                           item_type=item_type, order_id=order_id)
    params: list[Any] = []
    where = ""
    if order_id:
        where, params = "WHERE a.order_id = %s", [order_id]
    rows, meta = paginate(
        f"SELECT * FROM (SELECT * FROM ({_approval_union(sources)}) u({_APPROVAL_COLUMNS})) a {where} "
        "ORDER BY a.created_at ASC NULLS LAST, a.item_id",
        params, page,
    )
    roles_by_type = {s.item_type: s.roles for s in APPROVAL_SOURCES}
    for r in rows:
        r["can_decide"] = principal.has_any(*roles_by_type[r["item_type"]])
    return rows, meta


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


def dashboard_summary(principal: Principal) -> dict[str, Any]:
    sources = approval_sources_for(principal, scope="all")
    if is_hybrid():
        from src.data import views_hybrid

        core = views_hybrid.dashboard_core()
        counts = views_hybrid.approval_counts()
        mine_h = {s.item_type for s in sources if principal.has_any(*s.roles)}
        core["approvals_by_type"] = {t: int(counts.get(t, 0)) for t in APPROVAL_TYPES if any(s.item_type == t for s in sources)}
        core["awaiting_my_approval"] = sum(n for t, n in core["approvals_by_type"].items() if t in mine_h)
        by_stage_h = core.get("orders_by_stage") or {}
        core["orders_by_stage"] = [{"stage": k, "name": v, "orders": int(by_stage_h.get(str(k), 0))} for k, v in STAGES.items()]
        return core
    approvals_sql = (
        f"(SELECT json_object_agg(item_type, n) FROM (SELECT item_type, COUNT(*) AS n FROM ({_approval_union(sources)}) "
        f"u({_APPROVAL_COLUMNS}) GROUP BY item_type) t)"
    ) if sources else "NULL::json"
    row = fetch_one(
        f"""
        WITH s AS ({ORDERS_WITH_STAGE_SQL})
        SELECT json_build_object(
          'open_orders', (SELECT COUNT(*) FROM s WHERE s.status IS NULL OR s.status <> ALL(%(closed)s)),
          'orders_by_stage', (SELECT json_object_agg(stage, n) FROM (
               SELECT stage, COUNT(*) AS n FROM s WHERE stage IS NOT NULL AND (s.status IS NULL OR s.status <> ALL(%(closed)s))
               GROUP BY stage) t),
          'orders_at_risk', (SELECT COUNT(*) FROM s WHERE (s.status IS NULL OR s.status <> ALL(%(closed)s)) AND (
               COALESCE(s.open_risk_alerts, 0) > 0 OR s.meets_request IS FALSE
               OR s.workflow_state IN ('failed', 'needs_planner_attention'))),
          'material_shortages', json_build_object(
               'open_alerts', (SELECT COUNT(*) FROM scm.shortage_alerts WHERE status = 'open'),
               'orders_affected', (SELECT COUNT(DISTINCT order_id) FROM scm.shortage_alerts WHERE status = 'open')),
          'shipments_in_transit', (SELECT COUNT(*) FROM scm.shipments WHERE status = 'in_transit'),
          'approvals_by_type', {approvals_sql}
        ) AS summary;
        """,
        {"closed": list(CLOSED_STATUSES)},
    )
    summary = dict((row or {}).get("summary") or {})
    by_type = summary.get("approvals_by_type") or {}
    mine = {s.item_type for s in sources if principal.has_any(*s.roles)}
    summary["approvals_by_type"] = {t: int(by_type.get(t, 0)) for t in APPROVAL_TYPES if any(s.item_type == t for s in sources)}
    summary["awaiting_my_approval"] = sum(n for t, n in summary["approvals_by_type"].items() if t in mine)
    by_stage = summary.get("orders_by_stage") or {}
    summary["orders_by_stage"] = [{"stage": k, "name": v, "orders": int(by_stage.get(str(k), 0))} for k, v in STAGES.items()]
    return summary


# ---------------------------------------------------------------------------
# Order detail additions: credit and GSTIN checks
# ---------------------------------------------------------------------------


def order_checks(order: dict[str, Any]) -> dict[str, Any]:
    if is_hybrid():
        from src.data import views_hybrid

        controls, tax = views_hybrid.order_checks_inputs(order)
        return build_order_checks(order, controls, tax)
    row = fetch_one(
        """
        SELECT json_build_object(
          'controls', (SELECT json_build_object('credit_limit', c.credit_limit, 'credit_hold', c.credit_hold,
                                                'blocked', c.blocked, 'reason', c.reason)
                       FROM scm.customer_account_controls c WHERE c.customer_id = %(cust)s),
          'tax_id', COALESCE(
               (SELECT NULLIF(co.customer_tax_id, '') FROM public.customer_orders co
                 WHERE COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) = %(oid)s LIMIT 1),
               (SELECT NULLIF(cu.gstin, '') FROM scm.customers cu WHERE cu.customer_id = %(cust)s))
        ) AS j;
        """,
        {"cust": order.get("customer_id"), "oid": order["order_id"]},
    )
    j = (row or {}).get("j") or {}
    return build_order_checks(order, j.get("controls"), j.get("tax_id"))


def build_order_checks(order: dict[str, Any], controls: dict[str, Any] | None, tax_id: str | None) -> dict[str, Any]:
    """Pure: credit status from account controls + order value; GSTIN structure."""
    value = order.get("total_amount")
    if not controls:
        credit = {"status": "not_set", "credit_limit": None, "order_value": value}
    else:
        limit = controls.get("credit_limit")
        if controls.get("blocked"):
            status = "blocked"
        elif controls.get("credit_hold"):
            status = "on_hold"
        elif limit is not None and value is not None and float(value) > float(limit):
            status = "over_limit"
        else:
            status = "ok"
        credit = {"status": status, "credit_limit": limit, "order_value": value, "reason": controls.get("reason")}
    credit["overdue_invoices"] = None  # no receivables data in the system yet
    gst = {"value": tax_id, "format_valid": gstin_format_ok(tax_id) if tax_id else None,
           "state_code": gstin_state_code(tax_id), "verified_with_gst_portal": False}
    return {"credit": credit, "gstin": gst}


# ---------------------------------------------------------------------------
# Stage 2: stock check
# ---------------------------------------------------------------------------


def stock_check(order_id: str) -> dict[str, Any]:
    if is_hybrid():
        from src.data import views_hybrid

        res = views_hybrid.stock_check(order_id)
        if res is None:
            raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
        return res
    row = fetch_one(
        """
        WITH r AS (SELECT run_id, created_at, overall_route, mode, result FROM scm.inventory_check_runs
                   WHERE order_id = %(id)s AND result IS NOT NULL ORDER BY created_at DESC LIMIT 1),
             it AS (SELECT i FROM r, jsonb_array_elements(COALESCE(r.result->'items', '[]'::jsonb)) i),
             short AS (SELECT s->>'material_id' AS material_id, SUM((s->>'qty')::numeric) AS qty_short,
                              MIN(s->>'need_by_date') AS need_by_date
                       FROM r, jsonb_array_elements(COALESCE(r.result->'lots', '[]'::jsonb)) l,
                            jsonb_array_elements(COALESCE(l->'shortfalls', '[]'::jsonb)) s
                       GROUP BY 1)
        SELECT json_build_object(
          'order_id', %(id)s,
          'run', (SELECT json_build_object('run_id', r.run_id, 'checked_at', r.created_at, 'route', r.overall_route,
                                           'mode', r.mode, 'plant_id', r.result->>'plant_id',
                                           'explanation', r.result->>'explanation') FROM r),
          'items', COALESCE((SELECT json_agg(json_build_object(
                'order_item_id', i->>'order_item_id', 'product_id', i->>'product_id', 'sku', i->>'sku',
                'bom_id', i->>'bom_id', 'ordered_qty', (i->>'ordered_qty')::numeric,
                'finished_goods_available', (i->'fg'->>'available_qty')::numeric,
                'finished_goods_reserved', (i->'fg'->>'reserved_qty')::numeric,
                'build_qty', (i->>'build_qty')::numeric, 'route', i->>'route',
                'limiting_materials', i->'limiting_materials')) FROM it), '[]'::json),
          'bom_explosion', COALESCE((SELECT json_agg(x ORDER BY x.bom_id, x.material_id) FROM (
                SELECT i->>'bom_id' AS bom_id, bi.material_id, m.name AS material_name, m.unit_of_measure,
                       bi.quantity AS qty_per_unit, bi.scrap_factor,
                       (i->>'build_qty')::numeric * bi.quantity * (1 + COALESCE(bi.scrap_factor, 0)) AS needed,
                       COALESCE(sh.qty_short, 0) AS gap,
                       GREATEST((i->>'build_qty')::numeric * bi.quantity * (1 + COALESCE(bi.scrap_factor, 0))
                                - COALESCE(sh.qty_short, 0), 0) AS covered_by_need_date,
                       sh.need_by_date
                FROM it JOIN scm.bom_items bi ON bi.bom_id = it.i->>'bom_id'
                LEFT JOIN scm.materials m ON m.material_id = bi.material_id
                LEFT JOIN short sh ON sh.material_id = bi.material_id
                WHERE COALESCE((i->>'build_qty')::numeric, 0) > 0) x), '[]'::json),
          'shortage_alerts', COALESCE((SELECT json_agg(json_build_object(
                'alert_id', s.alert_id, 'material_id', s.material_id, 'material_name', m.name, 'qty_short', s.qty_short,
                'shortage_date', s.shortage_date, 'alert_type', s.alert_type, 'status', s.status) ORDER BY s.shortage_date)
                FROM scm.shortage_alerts s LEFT JOIN scm.materials m ON m.material_id = s.material_id
                WHERE s.order_id = %(id)s AND s.status = 'open'), '[]'::json),
          'replenishment_proposals', COALESCE((SELECT json_agg(json_build_object(
                'proposal_id', p.proposal_id, 'material_id', p.material_id, 'material_name', m.name,
                'qty_needed', p.qty_needed, 'status', p.status, 'rationale', p.rationale,
                'rfq_id', (SELECT q.rfq_id FROM scm.rfqs q WHERE q.proposal_id = p.proposal_id LIMIT 1)) ORDER BY p.created_at DESC)
                FROM scm.replenishment_proposals p LEFT JOIN scm.materials m ON m.material_id = p.material_id
                WHERE p.run_id IN (SELECT run_id FROM scm.inventory_check_runs WHERE order_id = %(id)s)), '[]'::json)
        ) AS j;
        """,
        {"id": order_id},
    )
    out = dict((row or {}).get("j") or {})
    if not out.get("run") and not out.get("shortage_alerts"):
        exists = fetch_one("SELECT 1 AS ok FROM scm.v_order_overview WHERE order_id = %s;", (order_id,))
        if not exists:
            raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
    out["notes"] = [
        "needed = build quantity x BOM quantity x (1 + scrap factor), the same rule the inventory agent uses.",
        "gap = shortfall the agent found by the need-by date; inbound stock counts only if it arrives in time.",
    ]
    return out


# ---------------------------------------------------------------------------
# Stage 3: purchase orders and RFQ quote comparison
# ---------------------------------------------------------------------------

_PO_LIST_SQL = """
SELECT po.po_id, po.rfq_id, po.supplier_id, s.name AS supplier_name, s.country AS supplier_country, po.plant_id,
       po.status, po.currency_code, po.total_cost, po.approval_id, po.created_at,
       l.line_count, l.line_total, l.next_promised_date,
       g.grn_count, g.qty_received, g.qty_rejected,
       (l.line_total IS NOT NULL AND ABS(po.total_cost - l.line_total) > 0.005 * GREATEST(l.line_total, 1)) AS total_mismatch
FROM scm.purchase_orders po
LEFT JOIN scm.suppliers s ON s.supplier_id = po.supplier_id
LEFT JOIN LATERAL (SELECT COUNT(*) AS line_count, ROUND(SUM(quantity * unit_price)::numeric, 2) AS line_total,
                          MIN(promised_date) AS next_promised_date
                   FROM scm.purchase_order_lines WHERE po_id = po.po_id) l ON TRUE
LEFT JOIN LATERAL (SELECT COUNT(DISTINCT gn.grn_id) AS grn_count, SUM(gl.qty_received) AS qty_received,
                          SUM(gl.qty_rejected) AS qty_rejected
                   FROM scm.goods_receipt_notes gn JOIN scm.grn_lines gl ON gl.grn_id = gn.grn_id
                   WHERE gn.po_id = po.po_id) g ON TRUE
"""


def list_purchase_orders(*, page: Page, status: str | None = None, supplier_id: str | None = None,
                         plant_id: str | None = None, q: str | None = None,
                         open_only: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_purchase_orders(page=page, status=status, supplier_id=supplier_id, plant_id=plant_id, q=q,
                                                 open_only=open_only)
    clauses, params = ["TRUE"], []
    if status:
        clauses.append("po.status = %s")
        params.append(status)
    if open_only:
        clauses.append("po.status IN ('open', 'issued', 'in_transit', 'partially_received')")
    if supplier_id:
        clauses.append("po.supplier_id = %s")
        params.append(supplier_id)
    if plant_id:
        clauses.append("po.plant_id = %s")
        params.append(plant_id.upper())
    if q:
        clauses.append("(po.po_id ILIKE %s OR s.name ILIKE %s OR po.rfq_id ILIKE %s)")
        params += [f"%{q}%"] * 3
    return paginate(f"{_PO_LIST_SQL} WHERE {' AND '.join(clauses)} ORDER BY po.created_at DESC, po.po_id DESC", params, page)


def _quotes_json(rfq_expr: str) -> str:
    """Quote comparison for one RFQ, cheapest landed cost first, with ranking flags."""
    return f"""COALESCE((SELECT json_agg(json_build_object(
          'quote_id', q.quote_id, 'supplier_id', q.supplier_id, 'supplier_name', s.name, 'supplier_risk_tier', s.risk_tier,
          'quote_currency', q.currency_code, 'unit_price', q.price, 'rate_to_inr', cu.rate_to_inr,
          'unit_price_inr', ROUND((q.price * cu.rate_to_inr)::numeric, 2),
          'freight_inr', q.freight, 'duty_tax_inr', q.duty_tax, 'landed_cost_inr', q.landed_cost,
          'payment_terms', q.payment_terms, 'lead_time_days', q.lead_time,
          'valid_until', q.valid_until, 'selected', COALESCE(q.is_selected, FALSE),
          'lowest_landed_cost', q.landed_cost = mm.min_landed, 'fastest', q.lead_time = mm.min_lead)
          ORDER BY q.landed_cost NULLS LAST, q.lead_time)
        FROM scm.supplier_quotes q LEFT JOIN scm.suppliers s ON s.supplier_id = q.supplier_id
        LEFT JOIN scm.currencies cu ON cu.currency_code = q.currency_code
        CROSS JOIN (SELECT MIN(landed_cost) AS min_landed, MIN(lead_time) AS min_lead
                    FROM scm.supplier_quotes WHERE rfq_id = {rfq_expr}) mm
        WHERE q.rfq_id = {rfq_expr}), '[]'::json)"""


def get_purchase_order(po_id: str) -> dict[str, Any]:
    if is_hybrid():
        from src.data import views_hybrid

        res = views_hybrid.get_purchase_order(po_id)
        if res is None:
            raise AppError(ErrorCode.NOT_FOUND, f"Purchase order '{po_id}' not found.")
        return res
    docs = """COALESCE((SELECT json_agg(json_build_object('document_id', d.document_id, 'doc_type', d.doc_type,
                 'version', d.version, 'status', d.status, 'blocking_issues', d.blocking_issues,
                 'created_at', d.created_at) ORDER BY d.created_at DESC)
              FROM scm.documents d WHERE d.entity_id = %(id)s
                 OR d.entity_id IN (SELECT grn_id FROM scm.goods_receipt_notes WHERE po_id = %(id)s)), '[]'::json)""" \
        if _table_exists("scm.documents") else "'[]'::json"
    row = fetch_one(
        f"""
        WITH po AS ({_PO_LIST_SQL} WHERE po.po_id = %(id)s)
        SELECT json_build_object(
          'purchase_order', (SELECT to_json(po) FROM po),
          'supplier', (SELECT to_json(s) FROM (SELECT s.supplier_id, s.name, s.email, s.gstin, s.country, s.risk_tier
                                                FROM scm.suppliers s JOIN po ON po.supplier_id = s.supplier_id) s),
          'lines', COALESCE((SELECT json_agg(x ORDER BY x.po_line_id) FROM (
                SELECT l.po_line_id, l.material_id, m.code, m.name AS material_name, m.unit_of_measure, m.hsn_code,
                       l.quantity, l.unit_price, ROUND((l.quantity * l.unit_price)::numeric, 2) AS amount, l.promised_date,
                       COALESCE(SUM(gl.qty_received), 0) AS qty_received, COALESCE(SUM(gl.qty_accepted), 0) AS qty_accepted,
                       COALESCE(SUM(gl.qty_rejected), 0) AS qty_rejected
                FROM scm.purchase_order_lines l LEFT JOIN scm.materials m ON m.material_id = l.material_id
                LEFT JOIN scm.grn_lines gl ON gl.po_line_id = l.po_line_id
                WHERE l.po_id = %(id)s
                GROUP BY l.po_line_id, l.material_id, m.code, m.name, m.unit_of_measure, m.hsn_code,
                         l.quantity, l.unit_price, l.promised_date) x), '[]'::json),
          'asns', COALESCE((SELECT json_agg(json_build_object('asn_id', a.asn_id, 'ship_date', a.ship_date, 'eta', a.eta,
                'eway_bill_no', a.eway_bill_no::bigint::text) ORDER BY a.ship_date) FROM scm.asns a WHERE a.po_id = %(id)s), '[]'::json),
          'goods_receipts', COALESCE((SELECT json_agg(json_build_object('grn_id', g.grn_id, 'arrival_date', g.arrival_date,
                'status', g.status, 'asn_id', g.asn_id) ORDER BY g.arrival_date) FROM scm.goods_receipt_notes g
                WHERE g.po_id = %(id)s), '[]'::json),
          'quotes', {_quotes_json('(SELECT rfq_id FROM po)')},
          'documents', {docs}
        ) AS j;
        """,
        {"id": po_id},
    )
    out = dict((row or {}).get("j") or {})
    if not out.get("purchase_order"):
        raise AppError(ErrorCode.NOT_FOUND, f"Purchase order '{po_id}' not found.")
    return out


_RFQ_LIST_SQL = """
SELECT r.rfq_id, r.status, r.deadline, r.plant_id, r.created_at, r.proposal_id,
       p.material_id, m.name AS material_name, p.qty_needed,
       qs.quote_count, qs.best_landed_cost_inr, qs.fastest_lead_time_days,
       aw.supplier_id AS awarded_supplier_id, aw.name AS awarded_supplier_name, aw.landed_cost AS awarded_landed_cost_inr,
       (SELECT array_agg(po_id ORDER BY po_id) FROM scm.purchase_orders WHERE rfq_id = r.rfq_id) AS po_ids
FROM scm.rfqs r
LEFT JOIN scm.replenishment_proposals p ON p.proposal_id = r.proposal_id
LEFT JOIN scm.materials m ON m.material_id = p.material_id
LEFT JOIN LATERAL (SELECT COUNT(*) AS quote_count, MIN(landed_cost) AS best_landed_cost_inr, MIN(lead_time) AS fastest_lead_time_days
                   FROM scm.supplier_quotes WHERE rfq_id = r.rfq_id) qs ON TRUE
LEFT JOIN LATERAL (SELECT q.supplier_id, s.name, q.landed_cost FROM scm.supplier_quotes q
                   LEFT JOIN scm.suppliers s ON s.supplier_id = q.supplier_id
                   WHERE q.rfq_id = r.rfq_id AND q.is_selected LIMIT 1) aw ON TRUE
"""


def list_rfqs(*, page: Page, status: str | None = None, material_id: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_rfqs(page=page, status=status, material_id=material_id)
    clauses, params = ["TRUE"], []
    if status:
        clauses.append("r.status = %s")
        params.append(status)
    if material_id:
        clauses.append("p.material_id = %s")
        params.append(material_id)
    return paginate(f"{_RFQ_LIST_SQL} WHERE {' AND '.join(clauses)} ORDER BY r.created_at DESC, r.rfq_id DESC", params, page)


def get_rfq(rfq_id: str) -> dict[str, Any]:
    if is_hybrid():
        from src.data import views_hybrid

        res = views_hybrid.get_rfq(rfq_id)
        if res is None:
            raise AppError(ErrorCode.NOT_FOUND, f"RFQ '{rfq_id}' not found.")
        return res
    row = fetch_one(
        f"""
        WITH r AS ({_RFQ_LIST_SQL} WHERE r.rfq_id = %(id)s)
        SELECT json_build_object(
          'rfq', (SELECT to_json(r) FROM r),
          'invited_suppliers', COALESCE((SELECT json_agg(json_build_object('supplier_id', x.supplier_id, 'supplier_name', s.name,
                'sent_at', x.sent_at, 'response_status', x.response_status) ORDER BY s.name)
                FROM scm.rfq_suppliers x LEFT JOIN scm.suppliers s ON s.supplier_id = x.supplier_id
                WHERE x.rfq_id = %(id)s), '[]'::json),
          'quotes', {_quotes_json('%(id)s')}
        ) AS j;
        """,
        {"id": rfq_id},
    )
    out = dict((row or {}).get("j") or {})
    if not out.get("rfq"):
        raise AppError(ErrorCode.NOT_FOUND, f"RFQ '{rfq_id}' not found.")
    out["notes"] = ["landed_cost_inr is per unit in INR: unit price x exchange rate to INR + freight + duty and taxes "
                    "(freight and duty are per unit, in INR). Payment terms and lead time are separate criteria, "
                    "not part of landed cost."]
    return out


# ---------------------------------------------------------------------------
# Stage 4: ASNs and goods receipts
# ---------------------------------------------------------------------------

_ASN_SQL = """
SELECT a.asn_id, a.po_id, a.supplier_id, s.name AS supplier_name, a.plant_id, a.ship_date, a.eta,
       a.eway_bill_no::bigint::text AS eway_bill_no, g.grn_id, g.arrival_date,
       CASE WHEN g.grn_id IS NOT NULL THEN 'arrived'
            WHEN NULLIF(a.eta, '')::date < CURRENT_DATE THEN 'overdue'
            ELSE 'in_transit' END AS status
FROM scm.asns a
LEFT JOIN scm.suppliers s ON s.supplier_id = a.supplier_id
LEFT JOIN LATERAL (SELECT grn_id, arrival_date FROM scm.goods_receipt_notes WHERE asn_id = a.asn_id
                   ORDER BY arrival_date LIMIT 1) g ON TRUE
"""


def list_asns(*, page: Page, status: str | None = None, supplier_id: str | None = None,
              po_id: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_asns(page=page, status=status, supplier_id=supplier_id, po_id=po_id)
    clauses, params = ["TRUE"], []
    if status:
        clauses.append("x.status = %s")
        params.append(status)
    if supplier_id:
        clauses.append("x.supplier_id = %s")
        params.append(supplier_id)
    if po_id:
        clauses.append("x.po_id = %s")
        params.append(po_id)
    return paginate(f"SELECT * FROM ({_ASN_SQL}) x WHERE {' AND '.join(clauses)} "
                    "ORDER BY (x.status = 'arrived'), x.eta DESC NULLS LAST, x.asn_id DESC", params, page)


_GRN_SQL = """
SELECT g.grn_id, g.po_id, g.asn_id, g.arrival_date, g.status, g.plant_id, po.supplier_id, s.name AS supplier_name,
       po.currency_code, t.line_count, t.qty_received, t.qty_accepted, t.qty_rejected, t.rejected_value,
       (t.qty_rejected > 0) AS has_rejections
FROM scm.goods_receipt_notes g
LEFT JOIN scm.purchase_orders po ON po.po_id = g.po_id
LEFT JOIN scm.suppliers s ON s.supplier_id = po.supplier_id
LEFT JOIN LATERAL (SELECT COUNT(*) AS line_count, SUM(gl.qty_received) AS qty_received, SUM(gl.qty_accepted) AS qty_accepted,
                          SUM(gl.qty_rejected) AS qty_rejected,
                          ROUND(SUM(gl.qty_rejected * pl.unit_price)::numeric, 2) AS rejected_value
                   FROM scm.grn_lines gl LEFT JOIN scm.purchase_order_lines pl ON pl.po_line_id = gl.po_line_id
                   WHERE gl.grn_id = g.grn_id) t ON TRUE
"""


def list_goods_receipts(*, page: Page, status: str | None = None, po_id: str | None = None,
                        with_rejections: bool | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if is_hybrid():
        from src.data import views_hybrid

        return views_hybrid.list_goods_receipts(page=page, status=status, po_id=po_id, with_rejections=with_rejections)
    clauses: list[str] = ["TRUE"]
    params: list[Any] = []
    if status:
        clauses.append("x.status = %s")
        params.append(status)
    if po_id:
        clauses.append("x.po_id = %s")
        params.append(po_id)
    if with_rejections is not None:
        clauses.append("x.has_rejections = %s")
        params.append(with_rejections)
    return paginate(f"SELECT * FROM ({_GRN_SQL}) x WHERE {' AND '.join(clauses)} "
                    "ORDER BY x.arrival_date DESC NULLS LAST, x.grn_id DESC", params, page)


def get_goods_receipt(grn_id: str) -> dict[str, Any]:
    from src.agents.documents.goods_receipt import load_goods_receipt_facts

    facts = load_goods_receipt_facts(grn_id)
    facts.pop("company", None)
    facts["documents"] = []
    if _table_exists("scm.documents"):
        from src.agents.documents.store import list_documents

        facts["documents"] = list_documents(entity_id=grn_id, limit=20)
    return facts


# ---------------------------------------------------------------------------
# Stage 5: production and dispatch for one order
# ---------------------------------------------------------------------------


def fulfilment(order_id: str) -> dict[str, Any]:
    if is_hybrid():
        from src.data import views_hybrid

        res = views_hybrid.fulfilment(order_id)
        if res is None:
            raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
        return res
    row = fetch_one(
        """
        WITH sh AS (SELECT * FROM scm.shipments WHERE order_id = %(id)s)
        SELECT json_build_object(
          'order_id', %(id)s,
          'work_orders', COALESCE((SELECT json_agg(json_build_object('work_order_id', w.pwo_id, 'bom_id', w.bom_id,
                'quantity', w.quantity, 'status', w.status, 'target_date', w.target_date, 'start_date', w.start_date,
                'finish_date', w.finish_date, 'plant_id', w.plant_id) ORDER BY w.target_date)
                FROM scm.production_work_orders w WHERE w.order_id = %(id)s), '[]'::json),
          'transport_plan', (SELECT json_build_object('carrier_id', t.carrier_id, 'mode', t.mode, 'origin', t.origin,
                'destination', t.destination, 'dispatch_date', t.dispatch_date, 'delivery_date', t.delivery_date,
                'transit_days_p50', t.transit_days_p50, 'transit_days_p80', t.transit_days_p80, 'confidence', t.confidence)
                FROM scm.transport_plans t WHERE t.order_id = %(id)s ORDER BY t.created_at DESC LIMIT 1),
          'shipments', COALESCE((SELECT json_agg(json_build_object(
                'shipment_id', sh.shipment_id, 'carrier_id', sh.carrier_id, 'carrier_name', c.name, 'mode', c.mode,
                'tracking_number', sh.tracking_number, 'lr_number', sh.lr_number, 'vehicle_no', sh.vehicle_no,
                'dispatch_date', sh.dispatch_date, 'eta', sh.eta, 'status', sh.status,
                'tracking_events', COALESCE((SELECT json_agg(json_build_object('time', te.event_time, 'status', te.status,
                      'location', te.location, 'eta_type', te.eta_type, 'provider', te.provider) ORDER BY te.event_time DESC)
                      FROM scm.tracking_events te WHERE te.shipment_id = sh.shipment_id), '[]'::json),
                'proof_of_delivery', (SELECT json_build_object('pod_id', p.pod_id, 'delivered_at', p.delivered_at,
                      'signed_by', p.signed_by, 'receiver_designation', p.receiver_designation,
                      'receiver_organisation', p.receiver_organisation, 'discrepancy_status', p.discrepancy_status)
                      FROM scm.proof_of_delivery p WHERE p.shipment_id = sh.shipment_id ORDER BY p.delivered_at DESC LIMIT 1)
                ) ORDER BY sh.dispatch_date) FROM sh LEFT JOIN scm.carriers c ON c.carrier_id = sh.carrier_id), '[]'::json),
          'order_exists', EXISTS (SELECT 1 FROM scm.v_order_overview WHERE order_id = %(id)s)
        ) AS j;
        """,
        {"id": order_id},
    )
    out = dict((row or {}).get("j") or {})
    if not out.pop("order_exists", False):
        raise AppError(ErrorCode.NOT_FOUND, f"Order '{order_id}' not found.")
    return out
