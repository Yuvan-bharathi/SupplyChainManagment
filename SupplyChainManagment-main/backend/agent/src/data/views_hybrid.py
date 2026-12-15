"""Read models for the API and UI screens on Redis (replaces the SQL views ``v_order_overview``, ``v_orders_unified``,
``v_order_audit_timeline`` and the ad-hoc joins in ``read_models`` / ``ui_views``).

Each function returns the same keys, filters and sort order as the SQL it replaces, built in Python from the Redis stores and the
manufacturing360 snapshot. Results are JSON-safe (``to_jsonable``). Allocation proposals and the other agent tables not migrated yet
read as empty until their stores exist (they are plain ``DocStore`` lookups, so no code change is needed when they fill up).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any

from src.data import refstore
from src.data.factory import (
    get_date_proposal_store,
    get_doc_store,
    get_domain_events,
    get_inventory_store,
    get_order_store,
    get_run_store,
    get_transport_store,
)
from src.platform.db import Page, to_jsonable

CLOSED_STATUSES = ("closed", "declined", "cancelled")
OPEN_PO_STATUSES = ("open", "issued", "in_transit", "partially_received")
REVIEWABLE = ("ready_for_review", "provisional", "needs_planner_attention")


# ---------------------------------------------------------------------------------------------------- helpers
def paginate_rows(rows: list[dict[str, Any]], page: Page) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    out = rows[page.offset: page.offset + page.limit]
    return [to_jsonable(r) for r in out], page.meta(len(out))


def _ilike(hay: Any, needle: str) -> bool:
    return needle.lower() in str(hay or "").lower()


def _iso_ts(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(float(v), UTC).isoformat()
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def stage_of(o: dict[str, Any]) -> int | None:
    """The order stage 1-6 (same rules as the SQL CASE in ui_views)."""
    st, dps, ws, osa = o.get("status"), o.get("date_proposal_status"), o.get("workflow_state"), o.get("open_shortage_alerts") or 0
    if st in ("declined", "cancelled"):
        return None
    if st in ("closed", "delivered"):
        return 6
    if st in ("shipped", "in_production"):
        return 5
    if st in ("confirmed", "promised") and osa > 0:
        return 4
    if st in ("confirmed", "promised"):
        return 5
    if dps in REVIEWABLE or ws in ("pending_other_agents", "ready_for_review", "provisional"):
        return 3
    if st == "allocation_pending_approval" or ws in (
        "received", "inventory_check", "awaiting_planner_approval", "needs_planner_attention", "inventory_resolved"
    ):
        return 2
    return 1


def stage_status_of(o: dict[str, Any]) -> str:
    st, dps, ws, osa = o.get("status"), o.get("date_proposal_status"), o.get("workflow_state"), o.get("open_shortage_alerts") or 0
    if st in ("declined", "cancelled"):
        return str(st)
    if st == "closed":
        return "settled"
    if st == "delivered":
        return "delivered"
    if st == "shipped":
        return "in_transit"
    if st == "in_production":
        return "in_production"
    if st in ("confirmed", "promised") and osa > 0:
        return "awaiting_material"
    if st in ("confirmed", "promised"):
        return "ready_for_production"
    if dps in REVIEWABLE:
        return "date_awaiting_review"
    if ws in ("pending_other_agents", "ready_for_review", "provisional"):
        return "sourcing_and_planning"
    if st == "allocation_pending_approval" or ws == "awaiting_planner_approval":
        return "awaiting_allocation_approval"
    if ws == "needs_planner_attention":
        return "needs_planner_attention"
    if ws in ("received", "inventory_check", "inventory_resolved"):
        return "checking_stock"
    if st == "needs_review":
        return "needs_review"
    return "received"


def _order_code(o: dict[str, Any]) -> str:
    from src.data.redis_orders import order_code

    return order_code(o)


def overview_row(o: dict[str, Any]) -> dict[str, Any]:
    """One row of the order overview (``v_order_overview`` + quantities + stage)."""
    code = _order_code(o)
    run = get_run_store().latest_for_order(code)
    dp = get_date_proposal_store().latest_for_order(code)
    risk = [a for a in get_doc_store("risk_alerts").by_index("order_id", code) if a.get("status") in ("open", "acknowledged")]
    items = o.get("items") or []
    row = {
        "order_id": code, "source": "intake", "customer_id": o.get("customer_id"), "client_name": o.get("client_name"),
        "po_number": o.get("po_number") or o.get("customer_po_no"), "requested_date": o.get("requested_date"),
        "total_amount": o.get("total_amount"), "currency": o.get("currency"), "status": o.get("status"),
        "priority": o.get("priority"), "plant_id": (run or {}).get("plant_id") or o.get("plant_id"),
        "created_at": o.get("created_at"), "email_message_id": o.get("email_message_id"),
        "extraction_confidence": o.get("confidence"),
        "run_id": (run or {}).get("run_id"), "workflow_state": (run or {}).get("state"),
        "failed_stage": (run or {}).get("failed_stage"), "workflow_summary": (run or {}).get("summary"),
        "workflow_updated_at": (run or {}).get("updated_at"),
        "date_proposal_id": (dp or {}).get("proposal_id"), "date_proposal_status": (dp or {}).get("status"),
        "first_delivery_date": (dp or {}).get("first_delivery_date"),
        "complete_delivery_date": (dp or {}).get("complete_delivery_date"), "meets_request": (dp or {}).get("meets_request"),
        "days_late": (dp or {}).get("days_late"), "date_confidence": (dp or {}).get("confidence"),
        "critical_stage": (dp or {}).get("critical_stage"), "open_risk_alerts": len(risk),
        "total_qty": sum(float(i.get("quantity") or 0) for i in items) if items else None,
        "line_count": len(items) or None,
        "open_shortage_alerts": len(get_inventory_store().alerts_for_order(code, "open")),
    }
    row["stage"] = stage_of(row)
    row["stage_status"] = stage_status_of(row)
    return row


def all_overview_rows() -> list[dict[str, Any]]:
    return [overview_row(o) for o in get_order_store().list_orders()]


# ---------------------------------------------------------------------------------------------------- orders
_SORTS = {
    "created_desc": (lambda r: (r["created_at"] is None, str(r["created_at"] or "")), True),
    "created_asc": (lambda r: (r["created_at"] is None, str(r["created_at"] or "")), False),
    "requested_asc": (lambda r: (r["requested_date"] is None, str(r["requested_date"] or "")), False),
    "days_late_desc": (lambda r: (-(r.get("days_late") or 0), r["order_id"]), False),
    "value_desc": (lambda r: (-(r.get("total_amount") or 0), r["order_id"]), False),
}


def list_orders(*, page: Page, workflow_state: str | None, date_status: str | None, plant_id: str | None,
                customer: str | None, source: str | None, requested_from: date | None, requested_to: date | None,
                at_risk: bool | None, q: str | None, sort: str, stage: int | None, open_only: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = all_overview_rows()

    def keep(r: dict[str, Any]) -> bool:
        if stage is not None and r["stage"] != stage:
            return False
        if open_only and r["status"] in CLOSED_STATUSES:
            return False
        if workflow_state and r["workflow_state"] != workflow_state:
            return False
        if date_status and r["date_proposal_status"] != date_status:
            return False
        if plant_id and r["plant_id"] != plant_id.upper():
            return False
        if source and r["source"] != source:
            return False
        if customer and not (_ilike(r["customer_id"], customer) or _ilike(r["client_name"], customer)):
            return False
        rd = str(r["requested_date"] or "")[:10]
        if requested_from and not (rd and rd >= requested_from.isoformat()):
            return False
        if requested_to and not (rd and rd <= requested_to.isoformat()):
            return False
        risky = (r["open_risk_alerts"] or 0) > 0 or r["meets_request"] is False or r["workflow_state"] in ("failed", "needs_planner_attention")
        if at_risk is True and not risky:
            return False
        if at_risk is False and risky:
            return False
        if q and not (_ilike(r["order_id"], q) or _ilike(r["po_number"], q)):
            return False
        return True

    key_fn, reverse = _SORTS[sort]
    rows = sorted((r for r in rows if keep(r)), key=key_fn, reverse=reverse)
    if sort in ("created_desc", "created_asc"):  # SQL ties break on order_id in the same direction
        rows = sorted(rows, key=lambda r: (r["created_at"] is None, str(r["created_at"] or ""), r["order_id"]), reverse=reverse)
    return paginate_rows(rows, page)


def order_items(order_id: str) -> list[dict[str, Any]]:
    order = get_order_store().find_by_ref(order_id)
    return [{"item_id": i["item_id"], "product_id": i.get("product_id"), "sku": i.get("sku"),
             "product_text": i.get("product"), "quantity": i.get("quantity"), "unit_price": i.get("unit_price"), "uom": None,
             "line_status": None, "bom_id": None, "expected_delivery_date": i.get("expected_delivery_date")}
            for i in (order or {}).get("items", [])]


def get_order_row(order_id: str) -> dict[str, Any] | None:
    o = get_order_store().find_by_ref(order_id)
    return overview_row(o) if o and _order_code(o) == order_id else None


def order_detail_extras(order_id: str) -> dict[str, Any]:
    """The lists ``get_order`` adds to the overview row (allocation proposals, alerts, drafts, change requests)."""
    alloc = [p for p in get_doc_store("allocation_proposals").all(newest_first=True)
             if p.get("status") == "pending_approval" and order_id in (p.get("order_ids") or [])]
    risk = sorted((a for a in get_doc_store("risk_alerts").by_index("order_id", order_id) if a.get("status") in ("open", "acknowledged")),
                  key=lambda a: (str(a.get("severity")), str(a.get("last_seen_at"))), reverse=True)
    drafts = [d for d in get_doc_store("communication_drafts").by_index("order_id", order_id) if d.get("status") == "pending_review"]
    changes = [c for c in get_doc_store("order_change_requests").by_index("order_id", order_id) if c.get("status") == "pending_review"]
    return {
        "pending_allocation_proposals": [{"proposal_id": p["proposal_id"], "status": p["status"],
                                          "recommended_option": p.get("recommended_option"), "expires_at": p.get("expires_at")}
                                         for p in alloc],
        "open_risk_alerts_detail": [{k: a.get(k) for k in ("alert_id", "alert_type", "severity", "title", "suggested_actions",
                                                            "last_seen_at")} for a in risk],
        "pending_drafts": [{"draft_id": d["draft_id"], "kind": d["kind"], "subject": d["subject"],
                            "created_at": _iso_ts(d.get("created_at"))} for d in reversed(drafts)],
        "pending_change_requests": [{"change_id": c["change_id"], "change_type": c.get("change_type"),
                                     "requested_changes": c.get("requested_changes"), "created_at": _iso_ts(c.get("created_at"))}
                                    for c in reversed(changes)],
    }


def order_value(order_id: str) -> Any:
    o = get_order_store().find_by_ref(order_id)
    return None if not o or o.get("total_amount") is None else o["total_amount"]


def date_proposal_for_explanation(order_id: str) -> dict[str, Any] | None:
    rows = [p for p in get_date_proposal_store().for_order(order_id) if p["status"] != "superseded"]
    return to_jsonable(rows[0]) if rows else None


def order_audit(order_id: str, page: Page) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Domain events, agent calls and human feedback of one order, oldest first."""
    rows: list[dict[str, Any]] = []
    for e in get_domain_events().scan(order_id=order_id, limit=1000):
        rows.append({"order_id": order_id, "at": e["created_at"], "source": "event", "action": e["event_type"],
                     "actor": e["actor"], "entity_type": e["entity_type"], "entity_id": e["entity_id"],
                     "details": e["payload"], "policy_version": None})
    calls = get_agent_calls_for_order(order_id)
    for c in calls:
        rows.append({"order_id": order_id, "at": c["created_at"], "source": "agent_call", "action": f"{c['agent']}:{c['status']}",
                     "actor": f"agent:{c['agent']}", "entity_type": "agent_call", "entity_id": str(c["call_id"]),
                     "details": {"lot_id": c.get("lot_id"), "duration_ms": c.get("duration_ms"), "error": c.get("error")},
                     "policy_version": None})
    for f in get_doc_store("agent_feedback").all():
        if f.get("order_id") == order_id:
            rows.append({"order_id": order_id, "at": datetime.fromtimestamp(float(f["created_at"]), UTC), "source": "human_feedback",
                         "action": f["feedback_type"], "actor": f["actor"], "entity_type": f["entity_type"],
                         "entity_id": f["entity_id"], "details": {"field": f.get("field_name"), "agent_value": f.get("agent_value"),
                                                                   "human_value": f.get("human_value"), "reason": f.get("reason")},
                         "policy_version": f.get("policy_version")})
    rows.sort(key=lambda r: r["at"])
    return paginate_rows(rows, page)


def get_agent_calls_for_order(order_id: str) -> list[dict[str, Any]]:
    from src.data.factory import get_agent_call_repo

    out: list[dict[str, Any]] = []
    for run in get_run_store().runs_for_order(order_id):
        out.extend(get_agent_call_repo().list_for_run(run["run_id"]))
    return out


def list_intake_emails(*, page: Page, classification: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    store = get_order_store()
    by_email = {o["email_message_id"]: o for o in store.list_orders() if o.get("email_message_id")}
    enq = {e["email_message_id"]: e for e in store.list_enquiries()}
    rows = []
    for em in store.list_emails():
        if classification and em.get("classification") != classification:
            continue
        o, e = by_email.get(em["message_id"]), enq.get(em["message_id"])
        rows.append({"message_id": em["message_id"], "sender": em.get("sender"), "subject": em.get("subject"),
                     "received_at": em.get("received_at"), "classification": em.get("classification"),
                     "processed_at": em.get("processed_at"), "order_id": _order_code(o) if o else None,
                     "order_status": o.get("status") if o else None, "order_confidence": o.get("confidence") if o else None,
                     "enquiry_id": e["id"] if e else None, "enquiry_status": e.get("status") if e else None})
    return paginate_rows(rows, page)


def list_enquiries(*, page: Page, status: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    quotes = get_doc_store("quotes").all(newest_first=True)
    rows = []
    for e in sorted(get_order_store().list_enquiries(), key=lambda x: (str(x.get("created_at")), x["id"]), reverse=True):
        if status and e.get("status") != status:
            continue
        latest = next((q["quote_id"] for q in quotes if q.get("enquiry_id") == e["id"] and q.get("status") != "superseded"), None)
        rows.append({"enquiry_id": e["id"], **{k: e.get(k) for k in (
            "email_message_id", "client_name", "contact_email", "enquiry_type", "product", "quantity", "target_price", "currency",
            "expected_delivery_date", "message_summary", "missing_information", "status", "confidence", "created_at")},
            "latest_quote_id": latest})
    return paginate_rows(rows, page)


def list_unmapped_products(*, page: Page, status: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = [{**u, "created_at": _iso_ts(u.get("created_at")), "resolved_at": _iso_ts(u.get("resolved_at"))}
            for u in get_inventory_store().unmapped_all() if u.get("status") == status]
    rows.sort(key=lambda u: (str(u["created_at"]), str(u["item_id"])))
    return paginate_rows(rows, page)


def list_review_queue(*, page: Page, status: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = [r for r in get_doc_store("inventory_review_queue").all() if r.get("status") == status]
    rows.sort(key=lambda r: str(r.get("created_at")))
    return paginate_rows([{**r, "created_at": _iso_ts(r.get("created_at"))} for r in rows], page)


# ---------------------------------------------------------------------------------------------------- approvals and dashboard
def _approval_items(roles_filter: Any = None) -> list[dict[str, Any]]:
    """Every pending decision as (item_type, item_id, order_id, title, summary, created_at, expires_at, href)."""
    items: list[dict[str, Any]] = []

    def add(t: str, iid: str, oid: str | None, title: str, summary: str, created: Any, expires: Any, href: str) -> None:
        items.append({"item_type": t, "item_id": str(iid), "order_id": oid, "title": title, "summary": summary,
                      "created_at": _iso_ts(created), "expires_at": _iso_ts(expires), "href": href})

    for p in get_doc_store("allocation_proposals").all():
        if p.get("status") == "pending_approval":
            oids = p.get("order_ids") or []
            add("allocation_proposal", p["proposal_id"], oids[0] if oids else None, "Stock allocation decision",
                f"Orders {', '.join(oids)} compete for {', '.join(p.get('material_ids') or [])}", p.get("created_at"),
                p.get("expires_at"), f"/api/v1/allocation-proposals/{p['proposal_id']}")
    for d in get_date_proposal_store().recent(limit=10_000, statuses=REVIEWABLE):
        late = f" ({d.get('days_late') or 0} days late)" if d.get("meets_request") is False else ""
        add("date_proposal", d["proposal_id"], d["order_id"], "Delivery date to confirm",
            f"Proposed {d.get('complete_delivery_date') or 'date pending'}{late}", d["created_at"], None,
            f"/api/v1/orders/{d['order_id']}/explanation")
    for o in get_order_store().list_orders():
        if o.get("status") == "needs_review":
            add("intake_order", _order_code(o), _order_code(o), "Extracted order needs review",
                f"PO {o.get('po_number') or o.get('customer_po_no') or '-'} from {o.get('client_name') or o.get('customer_id') or 'unknown customer'}",
                o.get("created_at"), None, f"/api/v1/orders/{_order_code(o)}")
    for r in get_doc_store("order_change_requests").all():
        if r.get("status") == "pending_review":
            add("order_change", r["change_id"], r.get("order_id"), "Customer change request",
                f"{r.get('change_type')} for PO {r.get('po_number') or '-'}", r.get("created_at"), None,
                f"/api/v1/order-changes/{r['change_id']}/decision")
    for u in get_doc_store("supplier_updates").all():
        if u.get("status") == "pending_review":
            add("supplier_update", u["update_id"], None, "Supplier update to apply",
                f"{u.get('update_type')} on PO {u.get('po_number') or '-'}" + (f" for {u['material_id']}" if u.get("material_id") else ""),
                u.get("created_at"), None, f"/api/v1/supplier-updates/{u['update_id']}/decision")
    for d in get_doc_store("communication_drafts").all():
        if d.get("status") == "pending_review":
            add("draft", d["draft_id"], d.get("order_id"), "Email draft to send", f"{d['kind']}: {d['subject']}",
                d.get("created_at"), None, f"/api/v1/drafts/{d['draft_id']}")
    for d in get_doc_store("documents").all():
        if d.get("status") == "draft":
            issues = f" · {d['blocking_issues']} blocking issue(s)" if d.get("blocking_issues") else ""
            add("document", d["document_id"], d.get("order_id"), d["title"],
                f"{str(d['doc_type']).replace('_', ' ')} v{d['version']}{issues}", d.get("created_at"), None,
                f"/api/v1/documents/{d['document_id']}")
    for q in get_doc_store("inventory_review_queue").all():
        if q.get("status") == "open":
            add("inventory_review", q["review_id"], q.get("order_id"), "Stock decision needs a person",
                q.get("reason") or "Agent output failed verification", q.get("created_at"), None, "/api/v1/review-queue")
    for u in get_inventory_store().unmapped_open():
        add("unmapped_product", u["item_id"], u["order_id"], "Unknown product on an order",
            u.get("product_text") or u.get("sku") or "product not recognised", u.get("created_at"), None,
            "/api/v1/intake/unmapped-products")
    return items


def list_approvals(principal: Any, roles_by_type: dict[str, tuple[Any, ...]], *, page: Page, scope: str, item_type: str | None,
                   order_id: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = []
    for it in _approval_items():
        roles = roles_by_type[it["item_type"]]
        if item_type and it["item_type"] != item_type:
            continue
        if scope == "mine" and (principal is None or not principal.has_any(*roles)):
            continue
        if order_id and it["order_id"] != order_id:
            continue
        rows.append({**it, "can_decide": principal.has_any(*roles)})
    rows.sort(key=lambda r: (r["created_at"] is None, str(r["created_at"] or ""), r["item_id"]))
    return paginate_rows(rows, page)


def approval_counts() -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for it in _approval_items():
        counts[it["item_type"]] += 1
    return dict(counts)


def dashboard_core() -> dict[str, Any]:
    rows = all_overview_rows()
    open_rows = [r for r in rows if r["status"] not in CLOSED_STATUSES]
    by_stage: dict[str, int] = defaultdict(int)
    for r in open_rows:
        if r["stage"] is not None:
            by_stage[str(r["stage"])] += 1
    risky = [r for r in open_rows if (r["open_risk_alerts"] or 0) > 0 or r["meets_request"] is False
             or r["workflow_state"] in ("failed", "needs_planner_attention")]
    alerts, affected = get_inventory_store().open_alert_count()
    in_transit = sum(1 for s in refstore.all_rows("shipments") if s.get("status") == "in_transit")
    return {"open_orders": len(open_rows), "orders_by_stage": dict(by_stage), "orders_at_risk": len(risky),
            "material_shortages": {"open_alerts": alerts, "orders_affected": affected}, "shipments_in_transit": in_transit}


def order_checks_inputs(order: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    controls = refstore.get_row("customer_account_controls", str(order.get("customer_id") or "")) if order.get("customer_id") else None
    o = get_order_store().find_by_ref(order["order_id"])
    tax = (o or {}).get("customer_tax_id") or None
    if not tax and order.get("customer_id"):
        tax = (refstore.get_row("customers", str(order["customer_id"])) or {}).get("gstin") or None
    ctl = {k: controls.get(k) for k in ("credit_limit", "credit_hold", "blocked", "reason")} if controls else None
    return ctl, tax


# ---------------------------------------------------------------------------------------------------- stage 2: stock check
def stock_check(order_id: str) -> dict[str, Any] | None:
    inv = get_inventory_store()
    run = inv.latest_run_for_order(order_id)
    alerts = inv.alerts_for_order(order_id, "open")
    if not run and not alerts and not get_order_store().find_by_ref(order_id):
        return None
    result = (run or {}).get("result") or {}
    items = result.get("items") or []
    mats = {m["material_id"]: m for m in refstore.all_rows("materials")}
    short: dict[str, dict[str, Any]] = {}
    for lot in result.get("lots") or []:
        for s in lot.get("shortfalls") or []:
            agg = short.setdefault(s["material_id"], {"qty": 0.0, "need_by": None})
            agg["qty"] += float(s.get("qty") or s.get("short_qty") or 0)
            nb = s.get("need_by_date")
            agg["need_by"] = nb if agg["need_by"] is None or (nb and nb < agg["need_by"]) else agg["need_by"]
    bom_items = refstore.all_rows("bom_items")
    explosion = []
    for i in sorted((x for x in items if float(x.get("build_qty") or 0) > 0 and x.get("bom_id")), key=lambda x: str(x["bom_id"])):
        for bi in sorted((b for b in bom_items if b["bom_id"] == i["bom_id"]), key=lambda b: b["material_id"]):
            needed = float(i["build_qty"]) * float(bi["quantity"]) * (1 + float(bi.get("scrap_factor") or 0))
            gap = short.get(bi["material_id"], {}).get("qty", 0.0)
            explosion.append({"bom_id": i["bom_id"], "material_id": bi["material_id"],
                              "material_name": (mats.get(bi["material_id"]) or {}).get("name"),
                              "unit_of_measure": (mats.get(bi["material_id"]) or {}).get("unit_of_measure"),
                              "qty_per_unit": bi["quantity"], "scrap_factor": bi.get("scrap_factor"), "needed": needed, "gap": gap,
                              "covered_by_need_date": max(needed - gap, 0),
                              "need_by_date": short.get(bi["material_id"], {}).get("need_by")})
    out: dict[str, Any] = {
        "order_id": order_id,
        "run": {"run_id": run["run_id"], "checked_at": _iso_ts(run["created_at"]), "route": run.get("overall_route"),
                "mode": run.get("mode"), "plant_id": result.get("plant_id"), "explanation": result.get("explanation")} if run else None,
        "items": [{"order_item_id": i.get("order_item_id"), "product_id": i.get("product_id"), "sku": i.get("sku"),
                   "bom_id": i.get("bom_id"), "ordered_qty": i.get("ordered_qty"),
                   "finished_goods_available": (i.get("fg") or {}).get("available_qty"),
                   "finished_goods_reserved": (i.get("fg") or {}).get("reserved_qty"), "build_qty": i.get("build_qty"),
                   "route": i.get("route"), "limiting_materials": i.get("limiting_materials")} for i in items],
        "bom_explosion": explosion,
        "shortage_alerts": [{"alert_id": a["alert_id"], "material_id": a["material_id"],
                             "material_name": (mats.get(a["material_id"]) or {}).get("name"), "qty_short": a["qty_short"],
                             "shortage_date": a["shortage_date"], "alert_type": a["alert_type"], "status": a["status"]}
                            for a in sorted(alerts, key=lambda a: str(a["shortage_date"]))],
        "replenishment_proposals": [{"proposal_id": p["proposal_id"], "material_id": p["material_id"],
                                     "material_name": (mats.get(p["material_id"]) or {}).get("name"),
                                     "qty_needed": p["qty_needed"], "status": p["status"], "rationale": p["rationale"],
                                     "rfq_id": None}
                                    for p in sorted(inv.replenishments_for_order(order_id), key=lambda p: -float(p["created_at"]))],
        "notes": [
            "needed = build quantity x BOM quantity x (1 + scrap factor), the same rule the inventory agent uses.",
            "gap = shortfall the agent found by the need-by date; inbound stock counts only if it arrives in time.",
        ],
    }
    return to_jsonable(out)


# ---------------------------------------------------------------------------------------------------- stage 3-4: purchasing, receipts
def _po_row(po: dict[str, Any], lines: list[dict[str, Any]], grn_lines_by_po: dict[str, list[dict[str, Any]]],
            grn_count: dict[str, int], sup: dict[str, dict[str, Any]]) -> dict[str, Any]:
    ls = [x for x in lines if x["po_id"] == po["po_id"]]
    total = round(sum(float(x["quantity"]) * float(x["unit_price"]) for x in ls), 2) if ls else None
    gl = grn_lines_by_po.get(po["po_id"], [])
    s = sup.get(po.get("supplier_id") or "") or {}
    return {
        "po_id": po["po_id"], "rfq_id": po.get("rfq_id"), "supplier_id": po.get("supplier_id"), "supplier_name": s.get("name"),
        "supplier_country": s.get("country"), "plant_id": po.get("plant_id"), "status": po.get("status"),
        "currency_code": po.get("currency_code"), "total_cost": po.get("total_cost"), "approval_id": po.get("approval_id"),
        "created_at": po.get("created_at"), "line_count": len(ls) or None, "line_total": total,
        "next_promised_date": min((x["promised_date"] for x in ls if x.get("promised_date")), default=None),
        "grn_count": grn_count.get(po["po_id"], 0) or None,
        "qty_received": sum(float(g.get("qty_received") or 0) for g in gl) if gl else None,
        "qty_rejected": sum(float(g.get("qty_rejected") or 0) for g in gl) if gl else None,
        "total_mismatch": bool(total is not None and po.get("total_cost") is not None
                               and abs(float(po["total_cost"]) - total) > 0.005 * max(total, 1)),
    }


def _po_context() -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, int], dict[str, dict[str, Any]]]:
    lines = refstore.all_rows("purchase_order_lines")
    grns = {g["grn_id"]: g for g in refstore.all_rows("goods_receipt_notes")}
    gl_by_po: dict[str, list[dict[str, Any]]] = defaultdict(list)
    cnt: dict[str, set[str]] = defaultdict(set)
    for gl in refstore.all_rows("grn_lines"):
        g = grns.get(gl["grn_id"])
        if g:
            gl_by_po[g["po_id"]].append(gl)
            cnt[g["po_id"]].add(g["grn_id"])
    return lines, gl_by_po, {k: len(v) for k, v in cnt.items()}, {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}


def list_purchase_orders(*, page: Page, status: str | None, supplier_id: str | None, plant_id: str | None, q: str | None,
                         open_only: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lines, gl_by_po, cnt, sup = _po_context()
    rows = []
    for po in refstore.all_rows("purchase_orders"):
        if status and po.get("status") != status:
            continue
        if open_only and str(po.get("status") or "").lower() not in OPEN_PO_STATUSES:
            continue
        if supplier_id and po.get("supplier_id") != supplier_id:
            continue
        if plant_id and po.get("plant_id") != plant_id.upper():
            continue
        if q and not (_ilike(po["po_id"], q) or _ilike((sup.get(po.get("supplier_id") or "") or {}).get("name"), q)
                      or _ilike(po.get("rfq_id"), q)):
            continue
        rows.append(_po_row(po, lines, gl_by_po, cnt, sup))
    rows.sort(key=lambda r: (str(r["created_at"]), r["po_id"]), reverse=True)
    return paginate_rows(rows, page)


def _quotes_for_rfq(rfq_id: str | None) -> list[dict[str, Any]]:
    if not rfq_id:
        return []
    sup = {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}
    cur = {c["currency_code"]: c for c in refstore.all_rows("currencies")}
    qs = [q for q in refstore.all_rows("supplier_quotes") if q["rfq_id"] == rfq_id]
    min_landed = min((q["landed_cost"] for q in qs if q.get("landed_cost") is not None), default=None)
    min_lead = min((q["lead_time"] for q in qs if q.get("lead_time") is not None), default=None)
    out = []
    for q in sorted(qs, key=lambda q: (q.get("landed_cost") is None, q.get("landed_cost") or 0, q.get("lead_time") or 0)):
        rate = (cur.get(q.get("currency_code")) or {}).get("rate_to_inr")
        out.append({"quote_id": q["quote_id"], "supplier_id": q["supplier_id"],
                    "supplier_name": (sup.get(q["supplier_id"]) or {}).get("name"),
                    "supplier_risk_tier": (sup.get(q["supplier_id"]) or {}).get("risk_tier"),
                    "quote_currency": q.get("currency_code"), "unit_price": q.get("price"), "rate_to_inr": rate,
                    "unit_price_inr": round(float(q["price"]) * float(rate), 2) if rate is not None else None,
                    "freight_inr": q.get("freight"), "duty_tax_inr": q.get("duty_tax"), "landed_cost_inr": q.get("landed_cost"),
                    "payment_terms": q.get("payment_terms"), "lead_time_days": q.get("lead_time"),
                    "valid_until": q.get("valid_until"), "selected": bool(q.get("is_selected")),
                    "lowest_landed_cost": q.get("landed_cost") == min_landed, "fastest": q.get("lead_time") == min_lead})
    return out


def get_purchase_order(po_id: str) -> dict[str, Any] | None:
    po = refstore.get_row("purchase_orders", po_id)
    if not po:
        return None
    lines, gl_by_po, cnt, sup = _po_context()
    mats = {m["material_id"]: m for m in refstore.all_rows("materials")}
    grn_ids = {g["grn_id"] for g in refstore.all_rows("goods_receipt_notes") if g["po_id"] == po_id}
    grn_lines = [g for g in refstore.all_rows("grn_lines") if g["grn_id"] in grn_ids]
    s = sup.get(po.get("supplier_id") or "")
    out_lines = []
    for ln in sorted((x for x in lines if x["po_id"] == po_id), key=lambda x: x["po_line_id"]):
        m = mats.get(ln["material_id"]) or {}
        gls = [g for g in grn_lines if g["po_line_id"] == ln["po_line_id"]]
        out_lines.append({"po_line_id": ln["po_line_id"], "material_id": ln["material_id"], "code": m.get("code"),
                          "material_name": m.get("name"), "unit_of_measure": m.get("unit_of_measure"), "hsn_code": m.get("hsn_code"),
                          "quantity": ln["quantity"], "unit_price": ln["unit_price"],
                          "amount": round(float(ln["quantity"]) * float(ln["unit_price"]), 2),
                          "promised_date": ln.get("promised_date"),
                          "qty_received": sum(float(g.get("qty_received") or 0) for g in gls),
                          "qty_accepted": sum(float(g.get("qty_accepted") or 0) for g in gls),
                          "qty_rejected": sum(float(g.get("qty_rejected") or 0) for g in gls)})
    docs = [d for d in get_doc_store("documents").all(newest_first=True) if d.get("entity_id") == po_id or d.get("entity_id") in grn_ids]
    return to_jsonable({
        "purchase_order": _po_row(po, lines, gl_by_po, cnt, sup),
        "supplier": {k: s.get(k) for k in ("supplier_id", "name", "email", "gstin", "country", "risk_tier")} if s else None,
        "lines": out_lines,
        "asns": [{"asn_id": a["asn_id"], "ship_date": a.get("ship_date"), "eta": a.get("eta"),
                  "eway_bill_no": str(int(a["eway_bill_no"])) if a.get("eway_bill_no") is not None else None}
                 for a in sorted((a for a in refstore.all_rows("asns") if a["po_id"] == po_id), key=lambda a: str(a.get("ship_date")))],
        "goods_receipts": [{"grn_id": g["grn_id"], "arrival_date": g.get("arrival_date"), "status": g.get("status"),
                            "asn_id": g.get("asn_id")}
                           for g in sorted((g for g in refstore.all_rows("goods_receipt_notes") if g["po_id"] == po_id),
                                           key=lambda g: str(g.get("arrival_date")))],
        "quotes": _quotes_for_rfq(po.get("rfq_id")),
        "documents": [{"document_id": d["document_id"], "doc_type": d["doc_type"], "version": d["version"], "status": d["status"],
                       "blocking_issues": d["blocking_issues"], "created_at": _iso_ts(d.get("created_at"))} for d in docs],
    })


def _rfq_rows() -> list[dict[str, Any]]:
    quotes = refstore.all_rows("supplier_quotes")
    sup = {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}
    mats = {m["material_id"]: m for m in refstore.all_rows("materials")}
    pos = refstore.all_rows("purchase_orders")
    rows = []
    for r in refstore.all_rows("rfqs"):
        qs = [q for q in quotes if q["rfq_id"] == r["rfq_id"]]
        aw = next((q for q in qs if q.get("is_selected")), None)
        rows.append({
            "rfq_id": r["rfq_id"], "status": r.get("status"), "deadline": r.get("deadline"), "plant_id": r.get("plant_id"),
            "created_at": r.get("created_at"), "proposal_id": r.get("proposal_id"), "material_id": r.get("material_id"),
            "material_name": (mats.get(r.get("material_id") or "") or {}).get("name"), "qty_needed": None,
            "quote_count": len(qs), "best_landed_cost_inr": min((q["landed_cost"] for q in qs if q.get("landed_cost") is not None), default=None),
            "fastest_lead_time_days": min((q["lead_time"] for q in qs if q.get("lead_time") is not None), default=None),
            "awarded_supplier_id": aw["supplier_id"] if aw else None,
            "awarded_supplier_name": (sup.get(aw["supplier_id"]) or {}).get("name") if aw else None,
            "awarded_landed_cost_inr": aw.get("landed_cost") if aw else None,
            "po_ids": sorted(p["po_id"] for p in pos if p.get("rfq_id") == r["rfq_id"]) or None})
    return rows


def list_rfqs(*, page: Page, status: str | None, material_id: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = [r for r in _rfq_rows() if (not status or r["status"] == status) and (not material_id or r["material_id"] == material_id)]
    rows.sort(key=lambda r: (str(r["created_at"]), r["rfq_id"]), reverse=True)
    return paginate_rows(rows, page)


def get_rfq(rfq_id: str) -> dict[str, Any] | None:
    row = next((r for r in _rfq_rows() if r["rfq_id"] == rfq_id), None)
    if row is None:
        return None
    sup = {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}
    invited = [{"supplier_id": x["supplier_id"], "supplier_name": (sup.get(x["supplier_id"]) or {}).get("name"),
                "sent_at": x.get("sent_at"), "response_status": x.get("response_status")}
               for x in refstore.all_rows("rfq_suppliers") if x["rfq_id"] == rfq_id]
    invited.sort(key=lambda x: str(x["supplier_name"]))
    return to_jsonable({
        "rfq": row, "invited_suppliers": invited, "quotes": _quotes_for_rfq(rfq_id),
        "notes": ["landed_cost_inr is per unit in INR: unit price x exchange rate to INR + freight + duty and taxes "
                  "(freight and duty are per unit, in INR). Payment terms and lead time are separate criteria, "
                  "not part of landed cost."]})


def list_asns(*, page: Page, status: str | None, supplier_id: str | None, po_id: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    sup = {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}
    grns = sorted(refstore.all_rows("goods_receipt_notes"), key=lambda g: str(g.get("arrival_date")))
    today = date.today().isoformat()
    rows = []
    for a in refstore.all_rows("asns"):
        g = next((x for x in grns if x.get("asn_id") == a["asn_id"]), None)
        st = "arrived" if g else ("overdue" if str(a.get("eta") or "")[:10] and str(a["eta"])[:10] < today else "in_transit")
        if (status and st != status) or (supplier_id and a.get("supplier_id") != supplier_id) or (po_id and a["po_id"] != po_id):
            continue
        rows.append({"asn_id": a["asn_id"], "po_id": a["po_id"], "supplier_id": a.get("supplier_id"),
                     "supplier_name": (sup.get(a.get("supplier_id") or "") or {}).get("name"), "plant_id": a.get("plant_id"),
                     "ship_date": a.get("ship_date"), "eta": a.get("eta"),
                     "eway_bill_no": str(int(a["eway_bill_no"])) if a.get("eway_bill_no") is not None else None,
                     "grn_id": g["grn_id"] if g else None, "arrival_date": g.get("arrival_date") if g else None, "status": st})
    # ORDER BY (status = 'arrived'), eta DESC NULLS LAST, asn_id DESC  (stable sorts, last key first)
    rows.sort(key=lambda r: r["asn_id"], reverse=True)
    rows = sorted((r for r in rows if r["eta"]), key=lambda r: str(r["eta"]), reverse=True) + [r for r in rows if not r["eta"]]
    rows.sort(key=lambda r: r["status"] == "arrived")
    return paginate_rows(rows, page)


def list_goods_receipts(*, page: Page, status: str | None, po_id: str | None,
                        with_rejections: bool | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    pos = {p["po_id"]: p for p in refstore.all_rows("purchase_orders")}
    sup = {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}
    pol = {x["po_line_id"]: x for x in refstore.all_rows("purchase_order_lines")}
    gls: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for gl in refstore.all_rows("grn_lines"):
        gls[gl["grn_id"]].append(gl)
    rows = []
    for g in refstore.all_rows("goods_receipt_notes"):
        po = pos.get(g["po_id"]) or {}
        ls = gls.get(g["grn_id"], [])
        rej = sum(float(x.get("qty_rejected") or 0) for x in ls) if ls else None
        row = {"grn_id": g["grn_id"], "po_id": g["po_id"], "asn_id": g.get("asn_id"), "arrival_date": g.get("arrival_date"),
               "status": g.get("status"), "plant_id": g.get("plant_id"), "supplier_id": po.get("supplier_id"),
               "supplier_name": (sup.get(po.get("supplier_id") or "") or {}).get("name"), "currency_code": po.get("currency_code"),
               "line_count": len(ls) or None, "qty_received": sum(float(x.get("qty_received") or 0) for x in ls) if ls else None,
               "qty_accepted": sum(float(x.get("qty_accepted") or 0) for x in ls) if ls else None, "qty_rejected": rej,
               "rejected_value": round(sum(float(x.get("qty_rejected") or 0) * float((pol.get(x["po_line_id"]) or {}).get("unit_price") or 0)
                                           for x in ls), 2) if ls else None,
               "has_rejections": (rej or 0) > 0 if rej is not None else None}
        if (status and row["status"] != status) or (po_id and row["po_id"] != po_id):
            continue
        if with_rejections is not None and row["has_rejections"] != with_rejections:
            continue
        rows.append(row)
    rows.sort(key=lambda r: (str(r["arrival_date"] or ""), r["grn_id"]), reverse=True)
    return paginate_rows(rows, page)


# ---------------------------------------------------------------------------------------------------- stage 5: fulfilment
def fulfilment(order_id: str) -> dict[str, Any] | None:
    if not get_order_store().find_by_ref(order_id):
        return None
    wos = sorted((w for w in refstore.all_rows("production_work_orders") if w.get("order_id") == order_id),
                 key=lambda w: str(w.get("target_date")))
    plans = sorted(get_transport_store().for_order(order_id), key=lambda p: -float(p["created_at"]))
    carriers = {c["carrier_id"]: c for c in refstore.all_rows("carriers")}
    pods = {p["shipment_id"]: p for p in refstore.all_rows("proof_of_delivery")}
    events = refstore.all_rows("tracking_events")
    shipments = []
    for sh in sorted((s for s in refstore.all_rows("shipments") if s.get("order_id") == order_id), key=lambda s: str(s.get("dispatch_date"))):
        c = carriers.get(sh.get("carrier_id")) or {}
        pod = pods.get(sh["shipment_id"])
        shipments.append({
            "shipment_id": sh["shipment_id"], "carrier_id": sh.get("carrier_id"), "carrier_name": c.get("name"), "mode": c.get("mode"),
            "tracking_number": sh.get("tracking_number"), "lr_number": sh.get("lr_number"), "vehicle_no": sh.get("vehicle_no"),
            "dispatch_date": sh.get("dispatch_date"), "eta": sh.get("eta"), "status": sh.get("status"),
            "tracking_events": [{"time": e.get("event_time"), "status": e.get("status"), "location": e.get("location"),
                                 "eta_type": e.get("eta_type"), "provider": e.get("provider")}
                                for e in sorted((e for e in events if e["shipment_id"] == sh["shipment_id"]),
                                                key=lambda e: str(e.get("event_time")), reverse=True)],
            "proof_of_delivery": {k: pod.get(k) for k in ("pod_id", "delivered_at", "signed_by", "receiver_designation",
                                                          "receiver_organisation", "discrepancy_status")} if pod else None})
    tp = plans[0] if plans else None
    return to_jsonable({
        "order_id": order_id,
        "work_orders": [{"work_order_id": w["pwo_id"], "bom_id": w.get("bom_id"), "quantity": w.get("quantity"),
                         "status": w.get("status"), "target_date": w.get("target_date"), "start_date": w.get("start_date"),
                         "finish_date": w.get("finish_date"), "plant_id": w.get("plant_id")} for w in wos],
        "transport_plan": {k: tp.get(k) for k in ("carrier_id", "mode", "origin", "destination", "dispatch_date", "delivery_date",
                                                  "transit_days_p50", "transit_days_p80", "confidence", "flags")} if tp else None,
        "shipments": shipments})


def item_product_resolver() -> Any:
    """Return ``fn(order, item) -> product_id | None``: an order line's catalogue product, matched the way the inventory step
    matches it (intake stores the SKU in ``product_id`` until then)."""
    from src.engine.inventory_engine import load_product_catalog, resolve_product_id

    catalog = load_product_catalog(None)

    def resolve(order: dict[str, Any], it: dict[str, Any]) -> str | None:
        cands = [c for c in (order.get("customer_id"), order.get("client_name")) if c]
        return resolve_product_id(it.get("sku"), it.get("product"), catalog, explicit_product_id=it.get("product_id"),
                                  customer_id=order.get("customer_id"), customer_candidates=cands)

    return resolve
