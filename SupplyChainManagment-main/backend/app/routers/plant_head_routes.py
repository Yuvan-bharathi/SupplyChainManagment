from __future__ import annotations

import os
import socket
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.data.redis_store import read_redis_table, upsert_redis_row

router = APIRouter(prefix="/api/v1/plant-head", tags=["plant-head"])


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected|approve|reject)$")
    comments: str = ""
    approvedDate: Optional[str] = None


def _read_table(table_name: str) -> List[Dict[str, Any]]:
    try:
        return read_redis_table(table_name)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Redis operational store unavailable for '{table_name}': {exc}",
        ) from exc


_PG_REACHABLE_CACHE: tuple[float, bool] = (0.0, False)


def _pg_host_reachable(dsn: str) -> bool:
    global _PG_REACHABLE_CACHE
    now = datetime.now(timezone.utc).timestamp()
    if not _PG_REACHABLE_CACHE[1] and (now - _PG_REACHABLE_CACHE[0]) < 30.0:
        return False
    try:
        parsed = urlparse(dsn.replace("postgresql+psycopg://", "postgresql://"))
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 5432
        with socket.create_connection((host, port), timeout=0.4):
            _PG_REACHABLE_CACHE = (now, True)
            return True
    except Exception:
        _PG_REACHABLE_CACHE = (now, False)
        return False


def _pg_query_readonly(sql: str, params: tuple = ()) -> Optional[List[tuple]]:
    dsn = (os.getenv("DATABASE_URL") or "").strip()
    if not dsn or not _pg_host_reachable(dsn):
        return None
    try:
        with psycopg.connect(dsn, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()
    except Exception:
        return None


def _try_pg_update_order_and_approval(
    order_id: str,
    approval_id: str,
    order_status: str,
    approval_status: str,
    comments: str,
) -> bool:
    dsn = (os.getenv("DATABASE_URL") or "").strip()
    if not dsn or not _pg_host_reachable(dsn):
        return False
    try:
        with psycopg.connect(dsn, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT table_schema, table_name
                    FROM information_schema.tables
                    WHERE table_name IN ('customer_orders', 'approval_requests')
                    """
                )
                tables = {(r[0], r[1]) for r in cur.fetchall()}
                updated_any = False
                if ("public", "customer_orders") in tables and order_id:
                    cur.execute(
                        "UPDATE public.customer_orders SET status = %s, updated_at = NOW() WHERE order_id = %s",
                        (order_status, order_id),
                    )
                    updated_any = updated_any or cur.rowcount > 0
                if ("public", "approval_requests") in tables and approval_id:
                    cur.execute(
                        "UPDATE public.approval_requests SET status = %s, comments = %s, decided_at = NOW() WHERE approval_id = %s",
                        (approval_status.lower(), comments, approval_id),
                    )
                    updated_any = updated_any or cur.rowcount > 0
                conn.commit()
                return updated_any
    except Exception:
        return False


def _build_approval_items() -> List[Dict[str, Any]]:
    approvals = _read_table("approval_requests")
    orders = {o.get("order_id"): o for o in _read_table("customer_orders")}
    plans = {p.get("orderNo"): p for p in _read_table("feasibility_plans")}

    items: List[Dict[str, Any]] = []
    for a in approvals:
        oid = str(a.get("order_id") or "")
        order = orders.get(oid, {})
        plan = plans.get(oid, {})
        raw_status = str(a.get("status") or "pending").lower()
        norm_status = (
            "Approved"
            if raw_status == "approved"
            else "Rejected"
            if raw_status == "rejected"
            else "Under Review"
            if raw_status == "under_review"
            else "Pending"
        )
        plant_raw = str(a.get("plant_id") or order.get("plant_id") or "P01")
        plant_code = "P02" if "P02" in plant_raw or "NOI" in plant_raw else "P01"
        risk_val = str(plan.get("risk") or order.get("risk") or "Medium")
        if risk_val not in ("Low", "Medium", "High", "Critical"):
            risk_val = "Medium"

        items.append(
            {
                "approvalId": a.get("approval_id") or f"APR-{oid}",
                "proposalId": plan.get("plan_id") or f"PROP-{oid}",
                "orderId": oid,
                "customerPo": order.get("poNumber") or plan.get("poNumber") or oid,
                "customer": order.get("customerName") or plan.get("customer") or "Customer",
                "product": plan.get("material") or "Component Assembly",
                "plant": plant_code,
                "qty": int(order.get("totalQty") or 100),
                "uom": "PCS",
                "requestedDate": order.get("requestedDate") or plan.get("requestedDate") or "2026-12-30",
                "proposedDate": plan.get("proposedCommitment") or order.get("requestedDate") or "2026-12-30",
                "approvedDate": a.get("approved_date") or None,
                "risk": risk_val,
                "urgency": "Urgent" if risk_val in ("High", "Critical") else "Standard",
                "approvalType": "Delivery Commitment",
                "submittedOn": str(a.get("submitted_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")),
                "deadline": order.get("requestedDate") or "2026-12-30",
                "status": norm_status,
                "orderStatus": order.get("status") or "APPROVAL_PENDING",
                "comments": a.get("comments") or "",
                "feasibilityStatus": plan.get("status") or "Awaiting Plant Head Approval",
                "confidence": float(plan.get("confidence") or 85) / 100.0 if float(plan.get("confidence") or 85) > 1 else float(plan.get("confidence") or 0.85),
            }
        )
    return items


@router.get("/approvals")
async def list_plant_head_approvals():
    return {"items": _build_approval_items(), "source": "redis"}


@router.post("/approvals/{approval_id}/decision")
async def decide_plant_head_approval(approval_id: str, payload: ApprovalDecisionRequest):
    approvals = _read_table("approval_requests")
    target = next(
        (a for a in approvals if a.get("approval_id") == approval_id or a.get("order_id") == approval_id),
        None,
    )
    if not target:
        raise HTTPException(status_code=404, detail=f"Approval request '{approval_id}' not found.")

    is_approved = payload.decision in ("approved", "approve")
    new_approval_status = "Approved" if is_approved else "Rejected"
    order_id = str(target.get("order_id") or "")
    now_iso = datetime.now(timezone.utc).isoformat()

    if is_approved:
        dept_alerts = [
            a for a in _read_table("department_alerts")
            if a.get("orderId") == order_id and a.get("department") not in ("Plant Head", "Sales Notification")
        ]
        pending_depts = [a.get("department") for a in dept_alerts if a.get("status") != "Approved"]
        if dept_alerts and pending_depts:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot approve order {order_id}: awaiting department approvals from {', '.join(pending_depts)}.",
            )

    orders = _read_table("customer_orders")
    order = next((o for o in orders if o.get("order_id") == order_id), None)
    already_generated = bool(order.get("salesOrderGenerated")) if order else False
    new_order_status = ("CONFIRMED" if already_generated else "PLANT_HEAD_APPROVED") if is_approved else "ON_HOLD"
    sales_order_no = (order.get("salesOrderNumber") if order else None) if (is_approved and already_generated) else None

    updated_approval = upsert_redis_row(
        "approval_requests",
        "approval_id",
        {
            **target,
            "status": new_approval_status.lower(),
            "comments": payload.comments or target.get("comments") or "",
            "approved_date": payload.approvedDate if is_approved else None,
            "decided_by": "Plant Head",
            "decided_at": now_iso,
        },
    )

    if order:
        upsert_redis_row(
            "customer_orders",
            "order_id",
            {
                **order,
                "status": new_order_status,
                "isDraftProposal": False if is_approved else order.get("isDraftProposal", False),
                "salesOrderGenerated": already_generated if is_approved else False,
                "salesOrderNumber": sales_order_no,
                "committedDate": payload.approvedDate or order.get("promisedDate") or order.get("requestedDate"),
                "updatedAt": now_iso,
            },
        )
        email_id = str(order.get("sourceEmailId") or "").strip()
        if email_id:
            inbox = _read_table("sales_po_inbox")
            po = next((r for r in inbox if r.get("emailId") == email_id or r.get("id") == email_id), None)
            if po:
                upsert_redis_row(
                    "sales_po_inbox",
                    "emailId",
                    {
                        **po,
                        "workflowStage": "PLANT_HEAD_APPROVED" if is_approved else "PLANT_HEAD_REJECTED",
                        "workflowUpdatedAt": now_iso,
                    },
                )
        if is_approved:
            po_num = str(order.get("poNumber") or order_id)
            cust_name = str(order.get("customerName") or "Customer")
            upsert_redis_row(
                "department_alerts",
                "alertId",
                {
                    "alertId": f"ALT-{order_id}-SALES",
                    "orderId": order_id,
                    "poNumber": po_num,
                    "customer": cust_name,
                    "material": str(order.get("material") or order.get("materialCode") or "Component Assembly"),
                    "quantity": f"{order.get('totalQty') or ''} {order.get('uom') or 'PCS'}".strip(),
                    "requestedDate": str(order.get("requestedDate") or ""),
                    "proposedDate": str(payload.approvedDate or order.get("promisedDate") or order.get("requestedDate") or ""),
                    "plant": str(order.get("plant_id") or "P01"),
                    "department": "Sales Notification",
                    "notificationType": "PLANT_HEAD_APPROVED",
                    "targetUsers": ["USR-02"],
                    "targetRoles": ["Order Manager", "Sales"],
                    "title": f"Plant Head Approved PO {po_num}",
                    "summary": f"Plant Head approved PO {po_num} ({order_id}) for {cust_name}. Ready for Sales Order creation.",
                    "status": "Approved",
                    "decidedBy": "Plant Head",
                    "decidedAt": now_iso,
                    "comments": payload.comments or f"Approved for PO {po_num}",
                    "createdAt": now_iso,
                },
            )
    ph_alert = next((a for a in _read_table("department_alerts") if a.get("alertId") == f"ALT-{order_id}-PH"), None)
    if ph_alert:
        upsert_redis_row(
            "department_alerts",
            "alertId",
            {
                **ph_alert,
                "status": new_approval_status,
                "decidedBy": "Plant Head",
                "decidedAt": now_iso,
                "comments": payload.comments or new_approval_status,
            },
        )

    plans = _read_table("feasibility_plans")
    plan = next((p for p in plans if p.get("orderNo") == order_id), None)
    if plan:
        upsert_redis_row(
            "feasibility_plans",
            "orderNo",
            {
                **plan,
                "status": "Approved" if is_approved else "On Hold (Rejected)",
                "proposedCommitment": payload.approvedDate or plan.get("proposedCommitment"),
            },
        )

    pg_updated = _try_pg_update_order_and_approval(
        order_id=order_id,
        approval_id=str(target.get("approval_id") or approval_id),
        order_status=new_order_status,
        approval_status=new_approval_status,
        comments=payload.comments,
    )

    return {
        "ok": True,
        "approval": updated_approval,
        "approvalStatus": new_approval_status,
        "orderId": order_id,
        "orderStatus": new_order_status,
        "salesOrderNumber": sales_order_no,
        "pgUpdated": pg_updated,
        "source": "redis+postgres" if pg_updated else "redis",
    }


@router.get("/dashboard")
async def get_plant_head_dashboard(plant: str = "ALL"):
    orders = _read_table("customer_orders")
    approvals = _build_approval_items()
    plans = _read_table("feasibility_plans")

    if plant in ("P01", "P02"):
        orders = [o for o in orders if plant in str(o.get("plant_id") or "P01")]
        approvals = [a for a in approvals if a.get("plant") == plant]
        plans = [p for p in plans if plant in str(p.get("plant") or "P01")]

    pending_approvals = sum(1 for a in approvals if a.get("status") in ("Pending", "Under Review"))
    critical_approvals = sum(
        1 for a in approvals if a.get("status") in ("Pending", "Under Review") and a.get("risk") in ("High", "Critical")
    )
    orders_at_risk = sum(1 for p in plans if p.get("risk") in ("High", "Critical"))
    confirmed_orders = sum(1 for o in orders if o.get("status") == "CONFIRMED")
    on_hold_orders = sum(1 for o in orders if o.get("status") == "ON_HOLD")

    pg_inv = _pg_query_readonly(
        "SELECT COUNT(*), SUM(CASE WHEN available_qty < COALESCE(reorder_point, 0) THEN 1 ELSE 0 END) FROM supply_chain.inventory_level"
    )
    low_stock_count = int(pg_inv[0][1] or 0) if pg_inv and pg_inv[0] else orders_at_risk

    return {
        "kpis": {
            "totalActiveOrders": len(orders),
            "pendingApprovals": pending_approvals,
            "criticalApprovals": critical_approvals,
            "ordersAtRisk": orders_at_risk,
            "confirmedOrders": confirmed_orders,
            "onHoldOrders": on_hold_orders,
            "materialShortages": low_stock_count,
        },
        "recentApprovals": approvals[:5],
        "source": "redis+postgres" if pg_inv is not None else "redis",
    }


@router.get("/overviews/suppliers")
async def get_supplier_overview_readonly():
    pg_sup = _pg_query_readonly("SELECT COUNT(*) FROM supply_chain.supplier")
    pg_po = _pg_query_readonly("SELECT COUNT(*) FROM supply_chain.purchase_order")
    po_inbox = _read_table("sales_po_inbox")
    plans = _read_table("feasibility_plans")
    return {
        "readOnly": True,
        "counts": {
            "totalSuppliers": int(pg_sup[0][0]) if pg_sup else 4,
            "openPurchaseOrders": int(pg_po[0][0]) if pg_po else len(po_inbox),
            "delayedSuppliers": sum(1 for p in plans if p.get("risk") in ("High", "Critical")),
            "avgLeadTimeDays": 6,
            "otifPct": 93.6,
        },
        "source": "redis+postgres" if pg_sup is not None else "redis",
    }


@router.get("/overviews/logistics")
async def get_logistics_overview_readonly():
    shipments = _read_table("shipments")
    carriers = _read_table("carriers")
    in_transit = sum(1 for s in shipments if str(s.get("status") or "").lower() in ("in_transit", "departed", "dispatched", "cargo picked-up"))
    delivered = sum(1 for s in shipments if str(s.get("status") or "").lower() == "delivered")
    delayed = sum(1 for s in shipments if str(s.get("risk") or "").lower() in ("high", "medium", "critical"))
    return {
        "readOnly": True,
        "counts": {
            "totalShipments": len(shipments),
            "inTransit": in_transit,
            "delivered": delivered,
            "delayed": delayed,
            "activeCarriers": len(carriers),
        },
        "source": "redis",
    }


@router.get("/overviews/inventory")
async def get_inventory_overview_readonly():
    pg_inv = _pg_query_readonly(
        """
        SELECT COUNT(*),
               COALESCE(SUM(available_qty), 0),
               SUM(CASE WHEN available_qty < COALESCE(reorder_point, 0) AND available_qty > 0 THEN 1 ELSE 0 END),
               SUM(CASE WHEN available_qty <= 0 THEN 1 ELSE 0 END)
        FROM supply_chain.inventory_level
        """
    )
    order_items = _read_table("customer_order_items")
    plans = _read_table("feasibility_plans")
    if pg_inv and pg_inv[0]:
        total_mats, total_qty, low_stock, out_stock = (
            int(pg_inv[0][0] or 0),
            float(pg_inv[0][1] or 0),
            int(pg_inv[0][2] or 0),
            int(pg_inv[0][3] or 0),
        )
    else:
        total_mats = max(6, len(order_items))
        total_qty = sum(float(i.get("quantity") or 0) for i in order_items)
        low_stock = sum(1 for p in plans if p.get("risk") in ("High", "Critical"))
        out_stock = 0

    return {
        "readOnly": True,
        "counts": {
            "totalMaterials": total_mats,
            "totalAvailableQty": total_qty,
            "lowStockItems": low_stock,
            "outOfStockItems": out_stock,
        },
        "source": "redis+postgres" if pg_inv is not None else "redis",
    }


@router.get("/overviews/warehouse")
async def get_warehouse_overview_readonly():
    orders = _read_table("customer_orders")
    shipments = _read_table("shipments")
    pg_wh = _pg_query_readonly("SELECT COUNT(*) FROM supply_chain.warehouse")
    ready_orders = sum(1 for o in orders if o.get("status") == "CONFIRMED")
    pending_orders = sum(1 for o in orders if o.get("status") in ("NEW", "APPROVAL_PENDING", "FEASIBILITY_PENDING"))
    return {
        "readOnly": True,
        "counts": {
            "totalWarehouses": int(pg_wh[0][0]) if pg_wh else 2,
            "confirmedReadyToShip": ready_orders,
            "pendingOrders": pending_orders,
            "activeShipments": len(shipments),
        },
        "source": "redis+postgres" if pg_wh is not None else "redis",
    }


# ----------------------------------------------------------------------------
# MAIL WATCHER ADMIN CONFIGURATION (Plant Head Admin)
# ----------------------------------------------------------------------------
class MailWatcherConfigPayload(BaseModel):
    enabled: bool = True
    imapHost: str = "imap.gmail.com"
    imapPort: int = 993
    imapUser: str = ""
    imapPassword: str = ""
    keywords: List[str] = ["po", "purchase order"]
    allowedExtensions: List[str] = [".pdf"]
    matchMode: str = "keyword_or_attachment"
    pollIntervalSeconds: int = 30
    lookbackDays: int = 30
    sinceDate: str = ""
    includeSpam: bool = True
    maxEmailsPerFolder: int = 15


def _get_redis_raw():
    import os
    import redis
    url = os.getenv("REDIS_URL", "redis://localhost:6379/0").strip()
    return redis.from_url(url, decode_responses=True, protocol=2, socket_connect_timeout=2)


@router.get("/mail-watcher-config")
async def get_mail_watcher_config():
    import json
    import os
    from scripts.mail_watcher_redis import load_watcher_config

    r = _get_redis_raw()
    cfg = load_watcher_config(r)
    prefix = (os.getenv("REDIS_KEY_PREFIX") or "scm").strip()
    status_raw = r.get(f"{prefix}:mail_watcher:status")
    status_obj = json.loads(status_raw) if status_raw else {}

    safe_cfg = {k: v for k, v in cfg.items() if k != "imapPassword"}
    safe_cfg["hasPassword"] = bool(cfg.get("imapPassword"))
    return {"config": safe_cfg, "status": status_obj}


@router.post("/mail-watcher-config")
async def update_mail_watcher_config(payload: MailWatcherConfigPayload):
    import json
    import os
    from scripts.mail_watcher_redis import _config_file, load_watcher_config

    r = _get_redis_raw()
    current = load_watcher_config(r)
    data = payload.model_dump()
    if not data.get("imapPassword"):
        data["imapPassword"] = current.get("imapPassword") or ""

    _config_file().write_text(json.dumps(data, indent=2), encoding="utf-8")
    prefix = (os.getenv("REDIS_KEY_PREFIX") or "scm").strip()
    r.set(f"{prefix}:mail_watcher:config", json.dumps(data))

    safe_cfg = {k: v for k, v in data.items() if k != "imapPassword"}
    safe_cfg["hasPassword"] = bool(data.get("imapPassword"))
    return {"ok": True, "config": safe_cfg}


@router.post("/mail-watcher-config/poll-now")
async def poll_mail_watcher_now():
    import json
    import os
    from scripts.mail_watcher_redis import poll_once

    r = _get_redis_raw()
    ingested = poll_once(r)
    prefix = (os.getenv("REDIS_KEY_PREFIX") or "scm").strip()
    status_raw = r.get(f"{prefix}:mail_watcher:status")
    status_obj = json.loads(status_raw) if status_raw else {}
    return {"ok": True, "ingested": ingested, "status": status_obj}
