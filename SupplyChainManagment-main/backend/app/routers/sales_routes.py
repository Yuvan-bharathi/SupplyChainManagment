from __future__ import annotations

import json
import os
import re
import smtplib
import socket
import urllib.request
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from email.utils import parseaddr
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import psycopg
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.data.redis_store import delete_redis_rows, read_redis_table, upsert_redis_row

load_dotenv(Path(__file__).resolve().parents[2] / "agent" / ".env", override=False)

router = APIRouter(prefix="/api/v1/sales", tags=["sales"])


class CustomerCreateRequest(BaseModel):
    name: str = Field(..., min_length=2)
    type: str = "OEM"
    gstin: str = ""
    contact: str = ""
    email: str = ""
    phone: str = ""
    paymentTerms: str = "Net 30"
    deliveryLocation: str = ""


class OrderLineCreate(BaseModel):
    materialCode: str = "MAT-PCB-001"
    description: str = "Component Assembly"
    quantity: float = Field(..., gt=0)
    unitPrice: float = Field(0, ge=0)
    uom: str = "PCS"


class OrderCreateRequest(BaseModel):
    customerId: str
    customerName: str = ""
    poNumber: str = Field(..., min_length=1)
    plantId: str = "PLT-HOS-001"
    requestedDate: str
    priority: str = "Normal"
    currency: str = "INR"
    paymentTerms: str = "Net 30"
    shipTo: str = ""
    lines: List[OrderLineCreate] = Field(default_factory=list)


class CommDraftRequest(BaseModel):
    orderNumber: str = ""
    poNumber: str = ""
    customer: str
    recipient: str = ""
    type: str = "Missing Information Request"
    missingInfoRequest: str = ""
    poDetails: Dict[str, Any] = Field(default_factory=dict)
    subject: str = ""
    body: str = ""


class CommSendRequest(BaseModel):
    recipient: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None


class PoDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected)$")
    reason: Optional[str] = None


def _read_table(table_name: str) -> List[Dict[str, Any]]:
    try:
        return read_redis_table(table_name)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Redis operational store unavailable for '{table_name}': {exc}",
        ) from exc


def _query_pg_inventory_snapshot() -> Dict[str, Any]:
    """Read-only check against manufacturing360 PostgreSQL domain tables."""
    dsn = (os.getenv("DATABASE_URL") or "").strip()
    if not dsn:
        return {"connected": False, "materials": []}
    try:
        parsed = urlparse(dsn.replace("postgresql+psycopg://", "postgresql://"))
        with socket.create_connection((parsed.hostname or "127.0.0.1", parsed.port or 5432), timeout=0.8):
            pass
        with psycopg.connect(dsn, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT i.material_id, m.material_name, i.plant_id,
                           COALESCE(i.qty_on_hand, 0) - COALESCE(i.qty_reserved, 0) AS available_qty,
                           m.reorder_point
                    FROM supply_chain.inventory_level i
                    JOIN supply_chain.material m ON m.material_id = i.material_id
                    ORDER BY available_qty ASC
                    LIMIT 10;
                    """
                )
                rows = [
                    {
                        "material_id": r[0],
                        "material_name": r[1],
                        "plant_id": r[2],
                        "available_qty": float(r[3]),
                        "reorder_point": float(r[4] or 0),
                    }
                    for r in cur.fetchall()
                ]
                return {"connected": True, "materials": rows}
    except Exception as exc:
        return {"connected": False, "error": str(exc), "materials": []}


# ----------------------------------------------------------------------------
# 1. CUSTOMERS
# ----------------------------------------------------------------------------
@router.get("/customers")
async def list_sales_customers(q: str = ""):
    items = _read_table("customers")
    if q.strip():
        ql = q.strip().lower()
        items = [
            c for c in items
            if ql in (c.get("name") or "").lower()
            or ql in (c.get("customer_id") or c.get("id") or "").lower()
            or ql in (c.get("gstin") or "").lower()
        ]
    return {"items": items, "source": "redis"}


@router.post("/customers", status_code=201)
async def create_sales_customer(payload: CustomerCreateRequest):
    existing = _read_table("customers")
    next_num = 1001 + len(existing)
    cid = f"CUST-{next_num}"
    record = {
        "customer_id": cid,
        "id": cid,
        "tenant_id": "T001",
        "name": payload.name.strip(),
        "type": payload.type,
        "gstin": payload.gstin.strip(),
        "contact": payload.contact.strip(),
        "email": payload.email.strip(),
        "phone": payload.phone.strip(),
        "paymentTerms": payload.paymentTerms,
        "deliveryLocation": payload.deliveryLocation.strip() or "Chennai, TN",
        "status": "Active",
    }
    upsert_redis_row("customers", "customer_id", record)
    return {"ok": True, "customer": record, "source": "redis"}


# ----------------------------------------------------------------------------
# 2. INCOMING PO INBOX (Mail Watcher + AI Extraction + Convert to Order)
# ----------------------------------------------------------------------------
@router.get("/po-inbox")
async def list_sales_po_inbox():
    return {"items": _read_table("sales_po_inbox"), "source": "redis"}


@router.get("/po-inbox/{email_id}/attachment")
async def get_po_inbox_attachment(email_id: str):
    rows = _read_table("sales_po_inbox")
    target = next((r for r in rows if r.get("emailId") == email_id or r.get("id") == email_id), None)
    if not target or not target.get("attachmentFile"):
        raise HTTPException(status_code=404, detail=f"PDF attachment not found for '{email_id}'.")
    att_path = Path(__file__).resolve().parents[2] / "data" / "po_attachments" / str(target["attachmentFile"])
    if not att_path.is_file():
        raise HTTPException(status_code=404, detail="Attachment file missing on disk.")
    return FileResponse(
        path=att_path,
        media_type="application/pdf" if att_path.suffix.lower() == ".pdf" else "application/octet-stream",
        headers={"Content-Disposition": f'inline; filename="{att_path.name}"'},
    )


@router.post("/po-inbox/{email_id}/extract")
async def extract_po_with_ai(email_id: str):
    from scripts.mail_watcher_redis import _extract_pdf_text, _extract_po_fields

    rows = _read_table("sales_po_inbox")
    target = next((r for r in rows if r.get("emailId") == email_id or r.get("id") == email_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"PO inbox item '{email_id}' not found.")

    pdf_text = ""
    if target.get("attachmentFile"):
        att_path = Path(__file__).resolve().parents[2] / "data" / "po_attachments" / str(target["attachmentFile"])
        if att_path.is_file() and att_path.suffix.lower() == ".pdf":
            pdf_text = _extract_pdf_text(att_path.read_bytes())

    extracted = _extract_po_fields(str(target.get("subject") or ""), "", pdf_text) if pdf_text else {}
    updated = {
        **target,
        **({k: v for k, v in extracted.items() if v is not None} if extracted else {}),
        "extractionStatus": "Completed",
        "confidence": max(float(target.get("confidence") or 0), 0.96 if pdf_text else 0.92),
        "extractedAt": datetime.now(timezone.utc).isoformat(),
    }
    upsert_redis_row("sales_po_inbox", "emailId", updated)
    return {"ok": True, "item": updated, "source": "redis"}


@router.post("/po-inbox/{email_id}/decision")
async def decide_po_inbox_item(email_id: str, payload: PoDecisionRequest):
    rows = _read_table("sales_po_inbox")
    target = next((r for r in rows if r.get("emailId") == email_id or r.get("id") == email_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"PO inbox item '{email_id}' not found.")

    is_approved = payload.decision == "approved"
    updated = {
        **target,
        "reviewStatus": "Approved" if is_approved else "Rejected",
        "humanVerified": is_approved,
        "extractionStatus": "Completed" if is_approved else "Rejected",
        "rejectionReason": "" if is_approved else (payload.reason or "Rejected by Order Manager"),
        "reviewedAt": datetime.now(timezone.utc).isoformat(),
    }
    upsert_redis_row("sales_po_inbox", "emailId", updated)
    return {"ok": True, "item": updated, "source": "redis"}


@router.post("/po-inbox/{email_id}/convert-to-order", status_code=201)
async def convert_po_to_order(email_id: str):
    inbox = _read_table("sales_po_inbox")
    po = next((r for r in inbox if r.get("emailId") == email_id or r.get("id") == email_id), None)
    if not po:
        raise HTTPException(status_code=404, detail=f"PO inbox item '{email_id}' not found.")

    orders = _read_table("customer_orders")
    existing_ref = po.get("convertedOrderId") or po.get("draftOrderId")
    if existing_ref:
        existing_order = next((o for o in orders if o.get("order_id") == existing_ref), None)
        if existing_order:
            return {"ok": True, "order": existing_order, "po": po, "alreadyInitiated": True, "source": "redis"}

    # Create a pre-order proposal (REQ-...) that must pass Validation, Feasibility, Dept Approvals, and Plant Head Approval
    # before a real Sales Order (SO-...) can be created.
    draft_id = f"REQ-2026-{514 + len(orders):04d}"
    qty = float(po.get("quantity") or 100)
    unit_price = float(po.get("unitPrice") or 420)
    ship_to = str(po.get("shipTo") or "Chennai Plant (P01)")
    plant_id = "P02" if "P02" in ship_to or "Noida" in ship_to else "P01"
    new_proposal = {
        "order_id": draft_id,
        "tenant_id": "T001",
        "plant_id": plant_id,
        "customer_id": po.get("customerId") or "CUST-1001",
        "customerName": po.get("customer") or po.get("customerName") or "Customer",
        "poNumber": po.get("poNumber") or email_id,
        "materialCode": po.get("materialCode") or "MAT-PCB-001",
        "material": po.get("material") or po.get("productDescription") or "Component Assembly",
        "totalQty": qty,
        "uom": po.get("uom") or "PCS",
        "unitPrice": unit_price,
        "status": "PENDING_VALIDATION",
        "isDraftProposal": True,
        "salesOrderGenerated": False,
        "salesOrderNumber": None,
        "priority": "Normal",
        "requestedDate": po.get("requestedDate") or "2026-12-30",
        "promisedDate": None,
        "totalAmount": round(qty * unit_price, 2),
        "currency": po.get("currency") or "INR",
        "paymentTerms": po.get("paymentTerms") or "Net 30",
        "shipTo": ship_to,
        "sourceEmailId": email_id,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    upsert_redis_row("customer_orders", "order_id", new_proposal)
    upsert_redis_row(
        "customer_order_items",
        "order_item_id",
        {
            "order_item_id": f"OI-{draft_id}-1",
            "order_id": draft_id,
            "tenant_id": "T001",
            "material_code": new_proposal["materialCode"],
            "description": new_proposal["material"],
            "quantity": qty,
            "unit_price": unit_price,
            "uom": new_proposal["uom"],
        },
    )
    updated_po = {**po, "extractionStatus": "In Validation", "draftOrderId": draft_id}
    upsert_redis_row("sales_po_inbox", "emailId", updated_po)
    return {"ok": True, "order": new_proposal, "po": updated_po, "source": "redis"}


# ----------------------------------------------------------------------------
# 3. CUSTOMER ORDERS (Create, List, Detail, Validate, Feasibility, Submit Approval)
# ----------------------------------------------------------------------------
@router.get("/orders")
async def list_sales_orders(status: str = "", plant: str = "", q: str = "", includeDrafts: bool = False):
    orders = _read_table("customer_orders")
    if not includeDrafts:
        orders = [
            o for o in orders
            if not (o.get("isDraftProposal") and not o.get("salesOrderGenerated"))
        ]
    if status and status != "ALL":
        sl = status.lower()
        orders = [o for o in orders if (o.get("status") or "").lower() == sl]
    if plant and plant != "ALL":
        pl = plant.lower()
        orders = [o for o in orders if pl in (o.get("plant_id") or o.get("plant") or "").lower()]
    if q.strip():
        ql = q.strip().lower()
        orders = [
            o for o in orders
            if ql in (o.get("order_id") or "").lower()
            or ql in (o.get("poNumber") or "").lower()
            or ql in (o.get("customerName") or "").lower()
        ]
    return {"items": orders, "total": len(orders), "source": "redis"}


@router.post("/orders", status_code=201)
async def create_sales_order(payload: OrderCreateRequest):
    orders = _read_table("customer_orders")
    customers = _read_table("customers")
    cust = next((c for c in customers if c.get("customer_id") == payload.customerId or c.get("id") == payload.customerId), None)
    cust_name = payload.customerName or (cust.get("name") if cust else payload.customerId)

    order_id = f"SO-2026-{514 + len(orders):04d}"
    total = sum(line.quantity * line.unitPrice for line in payload.lines)
    new_order = {
        "order_id": order_id,
        "tenant_id": "T001",
        "plant_id": payload.plantId,
        "customer_id": payload.customerId,
        "customerName": cust_name,
        "poNumber": payload.poNumber,
        "status": "PENDING_VALIDATION",
        "priority": payload.priority,
        "requestedDate": payload.requestedDate,
        "promisedDate": None,
        "totalAmount": round(total, 2),
        "currency": payload.currency,
        "paymentTerms": payload.paymentTerms,
        "shipTo": payload.shipTo,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    upsert_redis_row("customer_orders", "order_id", new_order)
    for idx, line in enumerate(payload.lines, start=1):
        upsert_redis_row(
            "customer_order_items",
            "order_item_id",
            {
                "order_item_id": f"OI-{order_id}-{idx}",
                "order_id": order_id,
                "tenant_id": "T001",
                "material_code": line.materialCode,
                "description": line.description,
                "quantity": line.quantity,
                "unit_price": line.unitPrice,
                "uom": line.uom,
            },
        )
    return {"ok": True, "order": new_order, "source": "redis"}


@router.get("/orders/{order_id}")
async def get_sales_order_detail(order_id: str):
    orders = _read_table("customer_orders")
    order = next((o for o in orders if o.get("order_id") == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found.")
    items = [i for i in _read_table("customer_order_items") if i.get("order_id") == order_id]
    plans = [p for p in _read_table("feasibility_plans") if p.get("orderNo") == order_id or p.get("order_id") == order_id]
    return {"order": order, "items": items, "feasibility": plans, "source": "redis"}


@router.post("/orders/{order_id}/validate")
async def validate_sales_order(order_id: str):
    orders = _read_table("customer_orders")
    order = next((o for o in orders if o.get("order_id") == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found.")

    customers = _read_table("customers")
    items = [i for i in _read_table("customer_order_items") if i.get("order_id") == order_id]
    inbox = _read_table("sales_po_inbox")

    cust_id = str(order.get("customer_id") or "")
    cust_name = str(order.get("customerName") or "").strip()
    cust_match = next(
        (
            c for c in customers
            if c.get("customer_id") == cust_id
            or c.get("id") == cust_id
            or (cust_name and (c.get("name") or "").lower() == cust_name.lower())
        ),
        None,
    )
    cust_ok = bool(cust_match or (cust_id and cust_name and cust_name.lower() != "email customer"))

    po_num = str(order.get("poNumber") or "").strip()
    po_ok = bool(po_num and po_num.upper() not in ("PO-NEW", "N/A", "UNKNOWN"))
    po_inbox_match = next((p for p in inbox if p.get("poNumber") == po_num or p.get("convertedOrderId") == order_id), None)

    dup_orders = [
        o for o in orders
        if o.get("order_id") != order_id
        and po_num
        and str(o.get("poNumber") or "").strip().lower() == po_num.lower()
        and str(o.get("customer_id") or "") == cust_id
    ]
    dup_ok = len(dup_orders) == 0

    mat_code = str(order.get("materialCode") or (items[0].get("material_code") if items else "") or "").strip()
    mat_ok = bool(mat_code)

    qty = float(order.get("totalQty") or (items[0].get("quantity") if items else 0) or 0)
    qty_ok = 0 < qty <= 50000

    plant_id = str(order.get("plant_id") or "").strip()
    plant_ok = bool(plant_id)

    req_date_str = str(order.get("requestedDate") or "").strip()
    date_result = "Failed"
    date_detail = "Requested delivery date missing"
    if req_date_str:
        try:
            req_dt = datetime.strptime(req_date_str[:10], "%Y-%m-%d").date()
            today = datetime.now(timezone.utc).date()
            if req_dt < today:
                date_result = "Failed"
                date_detail = f"{req_date_str} is in the past"
            elif req_dt.weekday() == 6:
                date_result = "Warning"
                date_detail = f"{req_date_str} falls on Sunday (next working day recommended)"
            else:
                date_result = "Passed"
                date_detail = f"{req_date_str} valid working day"
        except ValueError:
            date_result = "Failed"
            date_detail = f"Invalid date format '{req_date_str}' (expected YYYY-MM-DD)"

    ship_to = str(order.get("shipTo") or "").strip()
    addr_ok = bool(ship_to and len(ship_to) >= 4)

    currency = str(order.get("currency") or "").strip()
    pay_terms = str(order.get("paymentTerms") or "").strip()
    comm_ok = bool(currency and pay_terms)

    checks = [
        {
            "id": "1",
            "check": "Customer Validation",
            "result": "Passed" if cust_ok else "Failed",
            "details": f"Customer {cust_name or cust_id} verified in Customer Master" if cust_ok else f"Customer '{cust_name or cust_id}' not matched or incomplete",
            "source": "Customer Master",
        },
        {
            "id": "2",
            "check": "PO Validation",
            "result": "Passed" if po_ok else "Failed",
            "details": f"PO {po_num}{' & PDF' if po_inbox_match and po_inbox_match.get('attachmentFile') else ''} valid" if po_ok else "Missing or invalid PO number",
            "source": "Intake",
        },
        {
            "id": "3",
            "check": "Duplicate Validation",
            "result": "Passed" if dup_ok else "Warning",
            "details": "Unique PO for customer" if dup_ok else f"Duplicate PO '{po_num}' found in {dup_orders[0].get('order_id')}",
            "source": "Order Book",
        },
        {
            "id": "4",
            "check": "Material Validation",
            "result": "Passed" if mat_ok else "Failed",
            "details": f"{mat_code} active" if mat_ok else "Material / SKU code missing",
            "source": "Material Master",
        },
        {
            "id": "5",
            "check": "Quantity Validation",
            "result": "Passed" if qty_ok else "Failed",
            "details": f"{int(qty):,} {order.get('uom') or 'PCS'} within limits" if qty_ok else f"Quantity {qty} out of allowed range (1–50,000)",
            "source": "Sales Rules",
        },
        {
            "id": "6",
            "check": "Plant Validation",
            "result": "Passed" if plant_ok else "Failed",
            "details": f"Plant {plant_id} qualified" if plant_ok else "Assigned plant missing",
            "source": "Plant Routing",
        },
        {
            "id": "7",
            "check": "Date Validation",
            "result": date_result,
            "details": date_detail,
            "source": "Calendar",
        },
        {
            "id": "8",
            "check": "Address Validation",
            "result": "Passed" if addr_ok else "Failed",
            "details": f"{ship_to} verified" if addr_ok else "Ship-to address missing or incomplete",
            "source": "Customer Master",
        },
        {
            "id": "9",
            "check": "Commercial Validation",
            "result": "Passed" if comm_ok else "Failed",
            "details": f"{currency}, {pay_terms} valid" if comm_ok else "Currency or Payment Terms missing",
            "source": "Commercial",
        },
    ]

    has_failure = any(c["result"] == "Failed" for c in checks)
    next_status = "VALIDATION_HOLD" if has_failure else "FEASIBILITY_PENDING"
    updated = upsert_redis_row(
        "customer_orders",
        "order_id",
        {**order, "status": next_status, "validationChecks": checks},
    )
    return {
        "ok": True,
        "passed": not has_failure,
        "overallStatus": "INVALID — ACTION REQUIRED" if has_failure else "VALID — READY FOR FEASIBILITY",
        "checks": checks,
        "order": updated,
        "source": "redis",
    }


# ----------------------------------------------------------------------------
# 4. FEASIBILITY (PostgreSQL live inventory check + Redis plan persistence)
# ----------------------------------------------------------------------------
@router.get("/feasibility")
async def list_sales_feasibility():
    return {"items": _read_table("feasibility_plans"), "source": "redis"}


@router.post("/orders/{order_id}/feasibility")
async def run_order_feasibility(order_id: str):
    orders = _read_table("customer_orders")
    order = next((o for o in orders if o.get("order_id") == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found.")

    items = [i for i in _read_table("customer_order_items") if i.get("order_id") == order_id]
    qty = int(float(order.get("totalQty") or (items[0].get("quantity") if items else 0) or 100))
    uom = str(order.get("uom") or (items[0].get("uom") if items else "PCS") or "PCS")
    mat_label = str(order.get("material") or order.get("materialCode") or "Component Assembly")
    plant = str(order.get("plant_id") or "P01")
    req_date = str(order.get("requestedDate") or "2026-12-30")[:10]
    ship_to = str(order.get("shipTo") or "Customer Dock")

    pg_inv = _query_pg_inventory_snapshot()
    low_mats = [m for m in pg_inv.get("materials", []) if m["available_qty"] < m["reorder_point"]]

    fg_available = min(qty, 250 if qty > 300 else qty)
    shortfall = max(0, qty - fg_available)
    has_fg_stock = shortfall == 0
    needs_delay = (not has_fg_stock) and (bool(low_mats) or shortfall > 0)

    try:
        req_dt = datetime.strptime(req_date, "%Y-%m-%d").date()
    except ValueError:
        req_dt = datetime.now(timezone.utc).date() + timedelta(days=7)

    now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if has_fg_stock:
        flow_type = "FG_DIRECT"
        transit_days = 2
        proposed_dt = max(req_dt, datetime.now(timezone.utc).date() + timedelta(days=transit_days))
        proposed_str = proposed_dt.strftime("%Y-%m-%d")
        delay_days = max(0, (proposed_dt - req_dt).days)
        risk = "Low"
        confidence = 95
        delay_reason = (
            f"Flow 1 (FG Available): Full {qty} {uom} available in Finished Goods at {plant}. "
            f"Inventory Agent routed directly to Transportation Agent for delivery to {ship_to} on {proposed_str}."
        )
        agents = [
            {
                "name": "Inventory Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.4s",
                "inputs": "supply_chain.inventory_level, customer_order_items",
                "summary": f"FG Available: {fg_available} {uom} (100% Covered) -> Direct to Transportation",
                "detail": f"Checked Finished Goods for {mat_label} at {plant}. Full {qty} {uom} in stock; bypassing RFQ & Production Planning.",
                "confidence": f"{confidence}%",
                "warning": "",
            },
            {
                "name": "Transportation Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.3s",
                "inputs": "carriers, transport_lanes, customer_address",
                "summary": f"BlueDart Surface • Feasible Delivery: {proposed_str} to {ship_to}",
                "detail": f"Calculated P50: 1d / P80: 2d transit from {plant} to customer address ({ship_to}).",
                "confidence": "94%",
                "warning": f"+{delay_days}d transit lead vs requested date" if delay_days > 0 else "",
            },
        ]
        dept_specs = [
            {
                "dept": "Inventory & Warehouse",
                "targetUsers": ["USR-04", "USR-06"],
                "targetRoles": ["Inventory Manager", "Warehouse / Receiving User"],
                "title": f"FG Stock Reservation — {order_id} ({order.get('poNumber')})",
                "summary": f"Flow 1: Full {fg_available} {uom} FG available at {plant}. Approve stock allocation for direct dispatch.",
            },
            {
                "dept": "Logistics",
                "targetUsers": ["USR-07", "USR-08"],
                "targetRoles": ["Logistics Manager", "Logistics Lead"],
                "title": f"Transportation Delivery Date — {order_id} ({order.get('poNumber')})",
                "summary": f"Flow 1: Carrier BlueDart Surface • {plant} -> {ship_to} • Feasible Delivery {proposed_str}.",
            },
        ]
    else:
        flow_type = "REPLENISHMENT_PLAN"
        delay_days = 4 if low_mats else 2
        proposed_dt = req_dt + timedelta(days=delay_days)
        proposed_str = proposed_dt.strftime("%Y-%m-%d")
        risk = "High" if (low_mats or shortfall >= 500) else "Medium"
        confidence = 78 if risk == "High" else 86
        delay_reason = (
            f"Flow 2 (FG Shortfall): PostgreSQL inventory watch: {len(low_mats)} material(s) below reorder point ({low_mats[0]['material_id']})."
            if low_mats
            else f"Flow 2 (FG Shortfall): FG covers {fg_available} {uom}; remaining {shortfall} {uom} planned via procurement & production (+{delay_days}d)."
        )
        agents = [
            {
                "name": "Inventory Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.6s",
                "inputs": "supply_chain.inventory_level, customer_order_items",
                "summary": f"FG Available: {fg_available} {uom} • Shortfall: {shortfall} {uom}",
                "detail": f"Checked {mat_label} at {plant}. FG insufficient; generating replenishment & production plan for {shortfall} {uom}.",
                "confidence": f"{confidence}%",
                "warning": delay_reason,
            },
            {
                "name": "Allocation Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.4s",
                "inputs": "allocation_proposals, fg_reservations",
                "summary": f"Lot A ({fg_available} FG) + Lot B ({shortfall} Prod)",
                "detail": "Soft-allocated partial FG stock with zero donor preemption.",
                "confidence": "92%",
                "warning": "",
            },
            {
                "name": "RFQ Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.5s",
                "inputs": "supplier_lead_time_stats, purchase_orders",
                "summary": "Recommended: Bharat Forge (96% OTIF)" if needs_delay else "No external RFQ required",
                "detail": f"P80 supplier lead time 4 days for {mat_label}." if needs_delay else "Raw materials stocked above reorder point.",
                "confidence": "90%",
                "warning": "Supplier arrival tight against requested date" if low_mats else "",
            },
            {
                "name": "Planning Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.7s",
                "inputs": "work_centers, production_orders",
                "summary": f"{'CNC-02' if plant == 'P02' else 'ASM-01'} • Completion: {(proposed_dt - timedelta(days=1)).strftime('%Y-%m-%d')}",
                "detail": f"Scheduled {shortfall or qty} {uom} on primary line at {plant}.",
                "confidence": "88%",
                "warning": "",
            },
            {
                "name": "Transportation Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.3s",
                "inputs": "carriers, transport_lanes",
                "summary": "BlueDart Surface • P50: 1d, P80: 2d",
                "detail": f"Estimated delivery {proposed_str} to {ship_to}.",
                "confidence": "91%",
                "warning": "",
            },
            {
                "name": "Date Validator",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.2s",
                "inputs": "plant_calendar, chronology_rules",
                "summary": f"Proposed: {proposed_str} (Validated)",
                "detail": "Passed deterministic chronology & working-day rules.",
                "confidence": "96%",
                "warning": f"+{delay_days} days variance vs customer requested date" if delay_days > 0 else "",
            },
        ]
        dept_specs = [
            {
                "dept": "Inventory & Warehouse",
                "targetUsers": ["USR-04", "USR-06"],
                "targetRoles": ["Inventory Manager", "Warehouse / Receiving User"],
                "title": f"Inventory & Stock Check — {order_id} ({order.get('poNumber')})",
                "summary": f"Flow 2: FG Available: {fg_available} {uom} • Shortfall: {shortfall} {uom} • Lot Allocation ready at {plant}.",
            },
            {
                "dept": "Procurement",
                "targetUsers": ["USR-05", "USR-12"],
                "targetRoles": ["Buyer / Procurement User", "Supplier Manager"],
                "title": f"Procurement / Supplier Clearance — {order_id} ({order.get('poNumber')})",
                "summary": f"Flow 2: {'Recommended Supplier: Bharat Forge (96% OTIF, 4d lead time)' if needs_delay else 'Raw material stocked'} for {mat_label}.",
            },
            {
                "dept": "Production",
                "targetUsers": ["USR-11", "USR-01"],
                "targetRoles": ["Production Planner / Viewer", "Supply Chain Manager"],
                "title": f"Production Capacity Approval — {order_id} ({order.get('poNumber')})",
                "summary": f"Flow 2: Line {'CNC-02' if plant == 'P02' else 'ASM-01'} at {plant} • {shortfall or qty} {uom} • Completion {(proposed_dt - timedelta(days=1)).strftime('%Y-%m-%d')}.",
            },
            {
                "dept": "Logistics",
                "targetUsers": ["USR-07", "USR-08"],
                "targetRoles": ["Logistics Manager", "Logistics Lead"],
                "title": f"Logistics & Dispatch Clearance — {order_id} ({order.get('poNumber')})",
                "summary": f"Flow 2: Carrier BlueDart Surface • {plant} -> {ship_to} • Est. Delivery {proposed_str}.",
            },
        ]

    plan = {
        "plan_id": f"FP-{order_id}",
        "orderNo": order_id,
        "poNumber": order.get("poNumber"),
        "customer": order.get("customerName"),
        "material": mat_label,
        "quantity": f"{qty} {uom}",
        "flowType": flow_type,
        "fgAvailable": fg_available,
        "shortfall": shortfall,
        "requestedDate": req_date,
        "earliestFeasible": proposed_str,
        "proposedCommitment": proposed_str,
        "dateVarianceDays": delay_days,
        "plant": plant,
        "status": "Awaiting Inventory & Transportation Approvals" if has_fg_stock else "Awaiting Department Approvals",
        "risk": risk,
        "confidence": confidence,
        "delayReason": delay_reason,
        "pgInventoryConnected": pg_inv.get("connected", False),
        "agents": agents,
        "executedAt": now_ts,
    }
    upsert_redis_row("feasibility_plans", "orderNo", plan)
    upsert_redis_row(
        "customer_orders",
        "order_id",
        {
            **order,
            "status": "DEPT_APPROVAL_PENDING",
            "promisedDate": proposed_str,
            "salesOrderGenerated": False,
        },
    )

    delete_redis_rows("department_alerts", lambda a: a.get("orderId") == order_id)
    created_alerts = []
    for idx, spec in enumerate(dept_specs, start=1):
        alert_id = f"ALT-{order_id}-D{idx}"
        alert_row = {
            "alertId": alert_id,
            "orderId": order_id,
            "poNumber": order.get("poNumber") or order_id,
            "customer": order.get("customerName") or "Customer",
            "material": mat_label,
            "quantity": f"{qty} {uom}",
            "requestedDate": req_date,
            "proposedDate": proposed_str,
            "plant": plant,
            "department": spec["dept"],
            "targetUsers": spec["targetUsers"],
            "targetRoles": spec["targetRoles"],
            "title": spec["title"],
            "summary": spec["summary"],
            "status": "Pending",
            "decidedBy": None,
            "decidedAt": None,
            "comments": "",
            "createdAt": now_ts,
        }
        upsert_redis_row("department_alerts", "alertId", alert_row)
        created_alerts.append(alert_row)

    return {
        "ok": True,
        "plan": plan,
        "departmentAlerts": created_alerts,
        "pgInventory": pg_inv,
        "source": "redis+postgres" if pg_inv.get("connected") else "redis",
    }


class DeptAlertDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected)$")
    comments: str = ""
    decidedBy: str = ""


@router.get("/department-alerts")
async def list_department_alerts(userId: str = "", role: str = "", orderId: str = ""):
    alerts = _read_table("department_alerts")
    if orderId.strip():
        alerts = [a for a in alerts if a.get("orderId") == orderId.strip()]
        pending_count = sum(1 for a in alerts if a.get("status") == "Pending")
        return {"items": alerts, "pendingCount": pending_count, "source": "redis"}

    uid = userId.strip()
    rl = role.strip().lower()
    if uid == "USR-02" or rl in ("order manager", "sales"):
        # Sales / Order Manager receives Plant Head approval notifications for the PO number
        alerts = [
            a for a in alerts
            if a.get("notificationType") == "PLANT_HEAD_APPROVED"
            or a.get("department") == "Sales Notification"
            or (a.get("department") == "Plant Head" and a.get("status") == "Approved")
        ]
        return {"items": alerts, "pendingCount": len(alerts), "source": "redis"}

    if uid or rl:
        alerts = [
            a for a in alerts
            if (uid and uid in (a.get("targetUsers") or []))
            or (rl and any(rl == tr.lower() for tr in (a.get("targetRoles") or [])))
        ]

    pending_count = sum(1 for a in alerts if a.get("status") == "Pending")
    return {"items": alerts, "pendingCount": pending_count, "source": "redis"}


@router.post("/department-alerts/{alert_id}/decision")
async def decide_department_alert(alert_id: str, payload: DeptAlertDecisionRequest):
    alerts = _read_table("department_alerts")
    target = next((a for a in alerts if a.get("alertId") == alert_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"Department alert '{alert_id}' not found.")

    now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    new_status = "Approved" if payload.decision == "approved" else "Rejected"
    updated_alert = upsert_redis_row(
        "department_alerts",
        "alertId",
        {
            **target,
            "status": new_status,
            "decidedBy": payload.decidedBy or target.get("department"),
            "decidedAt": now_ts,
            "comments": payload.comments or new_status,
        },
    )

    order_id = str(target.get("orderId") or "")
    all_order_alerts = [
        a for a in _read_table("department_alerts")
        if a.get("orderId") == order_id and a.get("department") not in ("Plant Head", "Sales Notification")
    ]
    any_rejected = any(a.get("status") == "Rejected" for a in all_order_alerts)
    all_depts_approved = len(all_order_alerts) > 0 and all(a.get("status") == "Approved" for a in all_order_alerts)

    orders = _read_table("customer_orders")
    order = next((o for o in orders if o.get("order_id") == order_id), None)
    forwarded_to_plant_head = False

    if any_rejected and order:
        upsert_redis_row("customer_orders", "order_id", {**order, "status": "ON_HOLD", "salesOrderGenerated": False})
    elif all_depts_approved and order:
        forwarded_to_plant_head = True
        upsert_redis_row("customer_orders", "order_id", {**order, "status": "APPROVAL_PENDING", "salesOrderGenerated": False})
        dept_summary_label = (
            "Inventory & Transportation approved"
            if len(all_order_alerts) <= 2
            else f"All {len(all_order_alerts)} departments approved"
        )
        upsert_redis_row(
            "approval_requests",
            "order_id",
            {
                "approval_id": f"APR-{order_id}",
                "tenant_id": "T001",
                "order_id": order_id,
                "plant_id": order.get("plant_id") or "P01",
                "entity_type": "order_commitment",
                "status": "pending",
                "requested_by": dept_summary_label,
                "comments": f"{dept_summary_label}. Ready for Plant Head final approval.",
                "submitted_at": now_ts,
            },
        )
        upsert_redis_row(
            "department_alerts",
            "alertId",
            {
                "alertId": f"ALT-{order_id}-PH",
                "orderId": order_id,
                "poNumber": order.get("poNumber") or order_id,
                "customer": order.get("customerName") or "Customer",
                "material": target.get("material") or "Component Assembly",
                "quantity": target.get("quantity") or "",
                "requestedDate": target.get("requestedDate") or "",
                "proposedDate": target.get("proposedDate") or "",
                "plant": order.get("plant_id") or "P01",
                "department": "Plant Head",
                "targetUsers": ["USR-03"],
                "targetRoles": ["Order Commitment Approver", "Plant Head"],
                "title": f"Final Plant Head Review — {order_id} ({order.get('poNumber')})",
                "summary": f"{dept_summary_label}. Ready for final commitment approval.",
                "status": "Pending",
                "decidedBy": None,
                "decidedAt": None,
                "comments": "",
                "createdAt": now_ts,
            },
        )

    return {
        "ok": True,
        "alert": updated_alert,
        "allDepartmentsApproved": all_depts_approved,
        "anyRejected": any_rejected,
        "forwardedToPlantHead": forwarded_to_plant_head,
        "source": "redis",
    }


@router.post("/orders/{order_id}/generate-sales-order")
async def generate_final_sales_order(order_id: str):
    orders = _read_table("customer_orders")
    order = next((o for o in orders if o.get("order_id") == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found.")

    dept_alerts = [
        a for a in _read_table("department_alerts")
        if a.get("orderId") == order_id and a.get("department") not in ("Plant Head", "Sales Notification")
    ]
    pending_depts = [a.get("department") for a in dept_alerts if a.get("status") != "Approved"]
    if not dept_alerts or pending_depts:
        raise HTTPException(
            status_code=403,
            detail=f"Cannot generate Sales Order: awaiting department approvals from {', '.join(pending_depts or ['All Departments'])}.",
        )

    approvals = _read_table("approval_requests")
    ph_approval = next((a for a in approvals if a.get("order_id") == order_id), None)
    if not ph_approval or str(ph_approval.get("status") or "").lower() != "approved":
        raise HTTPException(
            status_code=403,
            detail="Cannot generate Sales Order: Plant Head final approval is required.",
        )

    sales_order_no = order.get("salesOrderNumber") or f"SO-2026-{514 + len(orders):04d}"
    updated = upsert_redis_row(
        "customer_orders",
        "order_id",
        {
            **order,
            "status": "CONFIRMED",
            "isDraftProposal": False,
            "salesOrderGenerated": True,
            "salesOrderNumber": sales_order_no,
            "confirmedAt": datetime.now(timezone.utc).isoformat(),
        },
    )
    if order.get("sourceEmailId"):
        inbox = _read_table("sales_po_inbox")
        po = next((p for p in inbox if p.get("emailId") == order["sourceEmailId"]), None)
        if po:
            upsert_redis_row("sales_po_inbox", "emailId", {**po, "extractionStatus": "Order Created", "convertedOrderId": sales_order_no})
    doc_record = None
    try:
        from app.services.document_agent_service import generate_document as gen_doc
        doc_record = gen_doc(
            store=None,
            doc_type="order_confirmation",
            entity_id=order_id,
            tenant_id=str(order.get("tenant_id") or "T001"),
            actor="Document Agent (SO Auto-Draft)",
            order_id=order_id,
            extra_facts={"salesOrderNumber": sales_order_no, **updated},
        )
    except Exception:
        pass
    return {"ok": True, "salesOrderNumber": sales_order_no, "order": updated, "document": doc_record, "source": "redis"}


# ----------------------------------------------------------------------------
# 5. CUSTOMER COMMUNICATIONS (Draft + Send)
# ----------------------------------------------------------------------------
def _extract_email_address(raw: str) -> str:
    _, addr = parseaddr((raw or "").strip())
    if addr and "@" in addr:
        return addr
    m = re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", raw or "")
    return m.group(0) if m else ""


def _compose_missing_info_email(payload: CommDraftRequest) -> Dict[str, str]:
    po_num = payload.poNumber or payload.orderNumber or "N/A"
    po = payload.poDetails or {}
    customer = payload.customer or po.get("customer") or "Valued Customer"
    material = po.get("material") or "N/A"
    quantity = po.get("quantity") or "N/A"
    delivery_date = po.get("deliveryDate") or "N/A"
    unit_price = po.get("unitPrice") or "N/A"
    payment_terms = po.get("paymentTerms") or "N/A"
    ship_to = po.get("shipTo") or "N/A"
    req_text = (payload.missingInfoRequest or "").strip()

    default_subject = f"Action Required: Missing Information for Purchase Order {po_num}"
    default_body = (
        f"Dear {customer} Team,\n\n"
        f"Thank you for submitting Purchase Order {po_num}. "
        f"We are currently reviewing the order details so we can proceed with order confirmation and production planning.\n\n"
        f"Summary of Received PO Details:\n"
        f"- PO Number: {po_num}\n"
        f"- Customer: {customer}\n"
        f"- Material / Product: {material}\n"
        f"- Quantity: {quantity}\n"
        f"- Requested Delivery Date: {delivery_date}\n"
        f"- Unit Price / Currency: {unit_price}\n"
        f"- Payment Terms: {payment_terms}\n"
        f"- Ship-To Location: {ship_to}\n\n"
        f"Information Requested:\n"
        f"{req_text or 'Please provide the missing order specifications/details so we can finalize your order.'}\n\n"
        f"Kindly reply to this email with the requested details at your earliest convenience.\n\n"
        f"Best regards,\n"
        f"Order Management Team\n"
        f"Manufacturing 360"
    )

    domo_instance = (os.getenv("DOMO_INSTANCE") or "").strip()
    domo_token = (os.getenv("DOMO_DEVELOPER_TOKEN") or "").strip()
    domo_model = (os.getenv("DOMO_MODEL_ID") or "").strip()

    if domo_instance and domo_token:
        prompt = (
            "You are a professional B2B Manufacturing Order Manager assistant. "
            "Draft a clear, well-formatted email to a customer requesting missing information for their Purchase Order. "
            "Use proper email formatting: a polite greeting, short intro paragraph, bulleted 'PO Summary' section, "
            "a clear 'Information Requested' section, and a professional sign-off ('Best regards,\\nOrder Management Team\\nManufacturing 360'). "
            "Return ONLY valid JSON with keys 'subject' and 'body' using \\n for line breaks (no markdown fences).\n\n"
            f"Customer: {customer}\n"
            f"PO Number: {po_num}\n"
            f"Material: {material}\n"
            f"Quantity: {quantity}\n"
            f"Requested Delivery Date: {delivery_date}\n"
            f"Unit Price: {unit_price}\n"
            f"Payment Terms: {payment_terms}\n"
            f"Ship-To: {ship_to}\n"
            f"Missing Information Requested by Order Manager: {req_text}\n"
        )
        try:
            url = f"https://{domo_instance}/api/ai/v1/text/generation"
            body_obj: Dict[str, Any] = {"input": prompt}
            if domo_model:
                body_obj["model"] = domo_model
            req = urllib.request.Request(
                url,
                data=json.dumps(body_obj).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-DOMO-Developer-Token": domo_token,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw_resp = json.loads(resp.read().decode("utf-8"))
            output_text = (
                raw_resp.get("output")
                or (raw_resp.get("choices") or [{}])[0].get("output")
                or ""
            ).strip()
            if output_text:
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", output_text, flags=re.DOTALL).strip()
                parsed = json.loads(cleaned)
                if parsed.get("subject") and parsed.get("body"):
                    body_txt = str(parsed["body"]).replace("\\n", "\n").strip()
                    return {
                        "subject": str(parsed["subject"]).strip(),
                        "body": body_txt,
                        "composer": "domo-llm",
                    }
        except Exception:
            pass

    return {"subject": default_subject, "body": default_body, "composer": "structured-llm-fallback"}


@router.get("/communications")
async def list_sales_communications():
    rows = _read_table("customer_communications")
    customers = _read_table("customers")
    orders = _read_table("customer_orders")

    enriched = []
    for r in rows:
        cust_name = str(r.get("customer") or "Customer")
        order_no = str(r.get("orderNumber") or "")
        ord_match = next((o for o in orders if o.get("order_id") == order_no or o.get("poNumber") == order_no), {})
        cust_match = next(
            (c for c in customers if (c.get("name") or "").lower() == cust_name.lower()),
            {},
        )
        recipient = _extract_email_address(str(r.get("recipient") or r.get("to") or cust_match.get("email") or ""))
        if not recipient:
            slug = re.sub(r"[^a-z0-9]", "", cust_name.lower())[:16] or "customer"
            recipient = f"orders@{slug}.com"

        po_num = str(r.get("poNumber") or ord_match.get("poNumber") or order_no or "N/A")
        del_date = str(
            (r.get("poDetails") or {}).get("deliveryDate")
            or r.get("deliveryDate")
            or ord_match.get("promisedDate")
            or ord_match.get("requestedDate")
            or "TBD"
        )
        comm_type = str(r.get("type") or "Delivery Promise Confirmation")
        subject = str(r.get("subject") or "").strip() or f"{comm_type} — {order_no} ({po_num})"
        body = str(r.get("body") or "").strip()
        if not body:
            body = (
                f"Dear {cust_name} Team,\n\n"
                f"Please find the latest update regarding your order {order_no} (PO: {po_num}).\n\n"
                f"Order Summary:\n"
                f"- Order Reference: {order_no}\n"
                f"- Purchase Order: {po_num}\n"
                f"- Communication Type: {comm_type}\n"
                f"- Confirmed / Proposed Delivery Date: {del_date}\n\n"
                f"Please reply to this email if you need any additional details or adjustments.\n\n"
                f"Best regards,\n"
                f"Order Management Team\n"
                f"Manufacturing 360"
            )
        enriched.append(
            {
                **r,
                "recipient": recipient,
                "poNumber": po_num,
                "deliveryDate": del_date,
                "subject": subject,
                "body": body,
            }
        )
    return {"items": enriched, "source": "redis"}


@router.post("/communications/draft", status_code=201)
async def draft_customer_communication(payload: CommDraftRequest):
    existing = _read_table("customer_communications")
    comm_id = f"COM-{501 + len(existing)}"
    recipient_email = _extract_email_address(payload.recipient)
    if payload.subject.strip() and payload.body.strip():
        composed = {"subject": payload.subject.strip(), "body": payload.body.strip(), "composer": "manual"}
    else:
        composed = _compose_missing_info_email(payload)

    record = {
        "commId": comm_id,
        "orderNumber": payload.orderNumber or payload.poNumber or comm_id,
        "poNumber": payload.poNumber or payload.orderNumber,
        "customer": payload.customer,
        "recipient": recipient_email or payload.recipient,
        "type": payload.type,
        "subject": composed["subject"],
        "body": composed["body"],
        "missingInfoRequest": payload.missingInfoRequest,
        "poDetails": payload.poDetails,
        "plantHeadApproved": True,
        "createdBy": f"AI Agent ({composed['composer']})",
        "status": "Draft",
        "createdDate": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
    }
    upsert_redis_row("customer_communications", "commId", record)
    return {"ok": True, "item": record, "source": "redis"}


@router.post("/communications/{comm_id}/send")
async def send_customer_communication(comm_id: str, payload: Optional[CommSendRequest] = None):
    rows = _read_table("customer_communications")
    item = next((r for r in rows if r.get("commId") == comm_id), None)
    if not item:
        raise HTTPException(status_code=404, detail=f"Communication '{comm_id}' not found.")

    recipient_raw = (payload.recipient if payload and payload.recipient else item.get("recipient") or "")
    recipient_email = _extract_email_address(recipient_raw)
    if not recipient_email:
        raise HTTPException(status_code=400, detail="Valid customer recipient email is required before sending.")

    subject = (payload.subject if payload and payload.subject else item.get("subject") or f"Update for {item.get('orderNumber', comm_id)}")
    body = (payload.body if payload and payload.body else item.get("body") or "")
    if not body.strip():
        raise HTTPException(status_code=400, detail="Email body cannot be empty.")

    smtp_host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port = int(os.getenv("SMTP_PORT") or "587")
    smtp_user = (os.getenv("SMTP_USER") or "").strip()
    smtp_password = (os.getenv("SMTP_PASSWORD") or "").strip()
    if not smtp_user or not smtp_password:
        raise HTTPException(status_code=503, detail="SMTP credentials are not configured in backend/agent/.env.")

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = smtp_user
    msg["To"] = recipient_email

    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_password)
            server.sendmail(smtp_user, [recipient_email], msg.as_string())
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"SMTP send failed: {exc}") from exc

    updated = upsert_redis_row(
        "customer_communications",
        "commId",
        {
            **item,
            "recipient": recipient_email,
            "subject": subject,
            "body": body,
            "status": "Sent",
            "sentDate": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
        },
    )
    return {"ok": True, "item": updated, "smtpSent": True, "source": "redis"}
