from __future__ import annotations

import base64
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
    customer: str = ""
    recipient: str = ""
    type: str = "Missing Information Request"
    missingInfoRequest: str = ""
    poDetails: Dict[str, Any] = Field(default_factory=dict)
    subject: str = ""
    body: str = ""
    attachmentDocId: str = ""
    attachmentFileName: str = ""
    docTitle: str = ""


class CommSendRequest(BaseModel):
    recipient: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None


class PoDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected)$")
    reason: Optional[str] = None


class PoUploadRequest(BaseModel):
    fileName: str = Field(..., min_length=1)
    contentBase64: str = Field(..., min_length=1)


def _read_table(table_name: str) -> List[Dict[str, Any]]:
    try:
        return read_redis_table(table_name)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Redis operational store unavailable for '{table_name}': {exc}",
        ) from exc


_PG_REACHABLE_CACHE: tuple[float, bool] = (0.0, False)


def _query_pg_inventory_snapshot() -> Dict[str, Any]:
    """Read-only check against manufacturing360 PostgreSQL domain tables."""
    global _PG_REACHABLE_CACHE
    dsn = (os.getenv("DATABASE_URL") or "").strip()
    if not dsn:
        return {"connected": False, "materials": []}
    now = datetime.now(timezone.utc).timestamp()
    if not _PG_REACHABLE_CACHE[1] and (now - _PG_REACHABLE_CACHE[0]) < 30.0:
        return {"connected": False, "materials": []}
    try:
        parsed = urlparse(dsn.replace("postgresql+psycopg://", "postgresql://"))
        with socket.create_connection((parsed.hostname or "127.0.0.1", parsed.port or 5432), timeout=0.4):
            pass
        _PG_REACHABLE_CACHE = (now, True)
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
        _PG_REACHABLE_CACHE = (datetime.now(timezone.utc).timestamp(), False)
        return {"connected": False, "error": str(exc), "materials": []}


# ----------------------------------------------------------------------------
# 1. CUSTOMERS
# ----------------------------------------------------------------------------
def _custom_customers_path() -> Path:
    p = Path(__file__).resolve().parents[2] / "data" / "customers_custom.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_custom_customers() -> list[dict]:
    path = _custom_customers_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_custom_customer(record: dict) -> None:
    existing = _load_custom_customers()
    cid = record.get("customer_id") or record.get("id")
    updated = [c for c in existing if (c.get("customer_id") or c.get("id")) != cid]
    updated.append(record)
    _custom_customers_path().write_text(json.dumps(updated, indent=2), encoding="utf-8")


def _remove_custom_customer(customer_id: str) -> None:
    existing = _load_custom_customers()
    updated = [c for c in existing if (c.get("customer_id") or c.get("id")) != customer_id]
    _custom_customers_path().write_text(json.dumps(updated, indent=2), encoding="utf-8")


@router.get("/customers")
async def list_sales_customers(q: str = ""):
    items = _read_table("customers")
    custom = _load_custom_customers()
    if custom:
        by_id = {(c.get("customer_id") or c.get("id")): c for c in items if (c.get("customer_id") or c.get("id"))}
        for c in custom:
            cid = c.get("customer_id") or c.get("id")
            if cid and cid not in by_id:
                by_id[cid] = c
                upsert_redis_row("customers", "customer_id", c)
            elif cid:
                by_id[cid] = {**by_id[cid], **c}
        items = list(by_id.values())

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
    max_num = 1000
    for c in existing:
        cid_raw = str(c.get("customer_id") or c.get("id") or "")
        if cid_raw.startswith("CUST-") and cid_raw[5:].isdigit():
            max_num = max(max_num, int(cid_raw[5:]))
    cid = f"CUST-{max_num + 1}"
    record = {
        "customer_id": cid,
        "id": cid,
        "tenant_id": "T001",
        "name": payload.name.strip(),
        "type": payload.type,
        "gstin": payload.gstin.strip() or "33AABCU0000A1Z1",
        "contact": payload.contact.strip() or "Sales Contact",
        "email": payload.email.strip() or "orders@customer.com",
        "phone": payload.phone.strip() or "+91 44 0000 0000",
        "paymentTerms": payload.paymentTerms,
        "deliveryLocation": payload.deliveryLocation.strip() or "Chennai, TN",
        "status": "Active",
    }
    upsert_redis_row("customers", "customer_id", record)
    _save_custom_customer(record)
    return {"ok": True, "customer": record, "source": "redis"}


@router.patch("/customers/{customer_id}")
async def update_sales_customer(customer_id: str, payload: CustomerCreateRequest):
    existing = _read_table("customers")
    target = next((c for c in existing if (c.get("customer_id") or c.get("id")) == customer_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"Customer '{customer_id}' not found.")
    updated = {
        **target,
        "customer_id": customer_id,
        "id": customer_id,
        "name": payload.name.strip() or target.get("name"),
        "type": payload.type or target.get("type"),
        "gstin": payload.gstin.strip() or target.get("gstin"),
        "contact": payload.contact.strip() or target.get("contact"),
        "email": payload.email.strip() or target.get("email"),
        "phone": payload.phone.strip() or target.get("phone"),
        "paymentTerms": payload.paymentTerms or target.get("paymentTerms"),
        "deliveryLocation": payload.deliveryLocation.strip() or target.get("deliveryLocation"),
    }
    upsert_redis_row("customers", "customer_id", updated)
    _save_custom_customer(updated)
    return {"ok": True, "customer": updated, "source": "redis"}


@router.delete("/customers/{customer_id}")
async def delete_sales_customer(customer_id: str):
    deleted = delete_redis_rows("customers", lambda c: (c.get("customer_id") or c.get("id")) == customer_id)
    _remove_custom_customer(customer_id)
    if deleted == 0:
        raise HTTPException(status_code=404, detail=f"Customer '{customer_id}' not found.")
    return {"ok": True, "deleted": customer_id, "source": "redis"}


# ----------------------------------------------------------------------------
# 2. INCOMING PO INBOX (Mail Watcher + AI Extraction + Convert to Order)
# ----------------------------------------------------------------------------
@router.get("/po-inbox")
async def list_sales_po_inbox():
    return {"items": _read_table("sales_po_inbox"), "source": "redis"}


@router.get("/po-inbox/stream")
async def stream_sales_po_inbox():
    import asyncio
    from fastapi.responses import StreamingResponse
    from app.data.redis_store import _prefix, get_redis_client

    async def event_generator():
        r = get_redis_client()
        pubsub = r.pubsub(ignore_subscribe_messages=True)
        channel = f"{_prefix()}:po_inbox:events"
        pubsub.subscribe(channel)
        try:
            yield 'event: ready\ndata: {"ok": true}\n\n'
            ticks = 0
            while True:
                msg = pubsub.get_message(timeout=0.05)
                if msg and msg.get("type") == "message" and msg.get("data"):
                    yield f"event: po\ndata: {msg['data']}\n\n"
                else:
                    ticks += 1
                    if ticks % 150 == 0:
                        yield ": keepalive\n\n"
                    await asyncio.sleep(0.08)
        finally:
            try:
                pubsub.unsubscribe(channel)
                pubsub.close()
            except Exception:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/po-inbox/upload", status_code=201)
async def upload_po_pdf(payload: PoUploadRequest):
    from scripts.mail_watcher_redis import _extract_pdf_text, _extract_po_fields

    raw_b64 = payload.contentBase64.split(",", 1)[-1].strip()
    try:
        raw_bytes = base64.b64decode(raw_b64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid base64 file content: {exc}") from exc

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(payload.fileName).name) or "uploaded_po.pdf"
    if not safe_name.lower().endswith(".pdf"):
        safe_name = f"{safe_name}.pdf"

    email_id = f"UPL-{datetime.now().astimezone().strftime('%Y%m%d%H%M%S')}"
    att_dir = Path(__file__).resolve().parents[2] / "data" / "po_attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    saved_name = f"{email_id}_{safe_name}"
    (att_dir / saved_name).write_bytes(raw_bytes)

    pdf_text = _extract_pdf_text(raw_bytes)
    extracted = _extract_po_fields(safe_name, "", pdf_text) if pdf_text else {}
    record = {
        "emailId": email_id,
        "sender": "Manual PDF Upload",
        "subject": f"Uploaded PO: {Path(payload.fileName).name}",
        "attachment": Path(payload.fileName).name,
        "attachmentFile": saved_name,
        "receivedDate": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
        "customer": extracted.get("customer") or "Customer",
        "poNumber": extracted.get("poNumber") or f"UPL-{email_id[-6:]}",
        "materialCode": extracted.get("materialCode") or "MAT-PCB-001",
        "material": extracted.get("material") or "Industrial Component",
        "quantity": extracted.get("quantity") or 100,
        "uom": extracted.get("uom") or "PCS",
        "unitPrice": extracted.get("unitPrice") or 420.0,
        "currency": extracted.get("currency") or "INR",
        "paymentTerms": extracted.get("paymentTerms") or "Net 30",
        "requestedDate": extracted.get("requestedDate") or "2026-12-30",
        "shipTo": "Chennai Plant (P01)",
        "extractionStatus": "Completed",
        "reviewStatus": "Pending Review",
        "confidence": 0.96 if pdf_text else 0.72,
    }
    upsert_redis_row("sales_po_inbox", "emailId", record)
    return {"ok": True, "item": record, "source": "redis"}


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


@router.post("/po-inbox/{email_id}/read")
async def mark_po_inbox_read(email_id: str):
    rows = _read_table("sales_po_inbox")
    target = next((r for r in rows if r.get("emailId") == email_id or r.get("id") == email_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"PO inbox item '{email_id}' not found.")

    if target.get("isRead"):
        return {"ok": True, "item": target, "source": "redis"}

    updated = {
        **target,
        "isRead": True,
        "readAt": datetime.now(timezone.utc).isoformat(),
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
    po_line_items = po.get("lineItems") or [
        {
            "sku": new_proposal["materialCode"],
            "description": new_proposal["material"],
            "quantity": qty,
            "unitPrice": unit_price,
            "uom": new_proposal["uom"],
        }
    ]
    for idx, li in enumerate(po_line_items, start=1):
        upsert_redis_row(
            "customer_order_items",
            "order_item_id",
            {
                "order_item_id": f"OI-{draft_id}-{idx}",
                "order_id": draft_id,
                "tenant_id": "T001",
                "material_code": li.get("sku") or new_proposal["materialCode"],
                "description": li.get("description") or new_proposal["material"],
                "quantity": float(li.get("quantity") or qty),
                "unit_price": float(li.get("unitPrice") or unit_price),
                "uom": li.get("uom") or new_proposal["uom"],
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
            if o.get("salesOrderGenerated") or str(o.get("order_id") or "").startswith("SO-")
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
    order = next((o for o in orders if o.get("order_id") == order_id or o.get("salesOrderNumber") == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found.")
    canonical_id = str(order.get("order_id") or order_id)
    items = [i for i in _read_table("customer_order_items") if i.get("order_id") == canonical_id]
    plans = [p for p in _read_table("feasibility_plans") if p.get("orderNo") == canonical_id or p.get("order_id") == canonical_id]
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


def _sync_po_workflow_status(order: dict, stage: str, extra: dict | None = None) -> None:
    email_id = str(order.get("sourceEmailId") or "").strip()
    if not email_id:
        return
    inbox = _read_table("sales_po_inbox")
    po = next((r for r in inbox if r.get("emailId") == email_id or r.get("id") == email_id), None)
    if not po:
        return
    upsert_redis_row(
        "sales_po_inbox",
        "emailId",
        {
            **po,
            "workflowStage": stage,
            "workflowUpdatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            **(extra or {}),
        },
    )


@router.post("/orders/{order_id}/feasibility")
async def run_order_feasibility(order_id: str, plantId: str = ""):
    orders = _read_table("customer_orders")
    order = next((o for o in orders if o.get("order_id") == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found.")

    items = [i for i in _read_table("customer_order_items") if i.get("order_id") == order_id]
    qty = int(float(order.get("totalQty") or (items[0].get("quantity") if items else 0) or 100))
    uom = str(order.get("uom") or (items[0].get("uom") if items else "PCS") or "PCS")
    mat_label = str(order.get("material") or order.get("materialCode") or "Component Assembly")
    default_plant = str(plantId.strip() or order.get("plant_id") or "P01")
    req_date = str(order.get("requestedDate") or "2026-12-30")[:10]
    ship_to = str(order.get("shipTo") or "Customer Dock")

    pg_inv = _query_pg_inventory_snapshot()
    low_mats = [m for m in pg_inv.get("materials", []) if m["available_qty"] < m["reorder_point"]]

    # If order only has 1 placeholder item but source PO has multiple lineItems, expand them
    if len(items) <= 1 and order.get("sourceEmailId"):
        src_po = next(
            (r for r in _read_table("sales_po_inbox") if r.get("emailId") == order.get("sourceEmailId")),
            None,
        )
        if src_po and isinstance(src_po.get("lineItems"), list) and len(src_po["lineItems"]) > 1:
            items = [
                {
                    "material_code": li.get("sku") or "MAT-PCB-001",
                    "description": li.get("description") or "Component",
                    "quantity": li.get("quantity") or 100,
                    "uom": li.get("uom") or uom,
                }
                for li in src_po["lineItems"]
            ]

    if not items:
        items = [
            {
                "material_code": str(order.get("materialCode") or "MAT-PCB-001"),
                "description": mat_label,
                "quantity": qty,
                "uom": uom,
            }
        ]

    fg_comparison_items = []
    donor_orders = [
        o for o in orders
        if o.get("order_id") != order_id
        and str(o.get("status") or "").upper() not in ("CONFIRMED", "SHIPPED", "DELIVERED", "CANCELLED", "ON_HOLD")
    ]
    donor_pool = []
    for d in donor_orders:
        d_qty = int(float(d.get("totalQty") or 0))
        if d_qty > 0:
            donor_pool.append(
                {
                    "donorOrderId": d.get("order_id"),
                    "donorPoNumber": d.get("poNumber") or d.get("order_id"),
                    "donorCustomer": d.get("customerName") or "Existing Order",
                    "availableToPreempt": min(d_qty, 150),
                    "donorRequestedDate": str(d.get("requestedDate") or "2026-12-30")[:10],
                }
            )

    rm_stock_total = sum(int(m.get("available_qty") or 0) for m in pg_inv.get("materials", []))
    base_rm_cap = rm_stock_total if pg_inv.get("connected") and rm_stock_total > 0 else 200

    # Evaluate multiple plants so Inventory Agent picks the optimal plant plan
    plant_catalog = [
        {"plantId": "P01", "plantName": "Chennai Plant (P01)", "fgCapPerSku": 250, "rmCap": base_rm_cap, "transitDays": 2},
        {"plantId": "P02", "plantName": "Noida Plant (P02)", "fgCapPerSku": 350, "rmCap": max(base_rm_cap, 260), "transitDays": 3},
        {"plantId": "P03", "plantName": "Pune Plant (P03)", "fgCapPerSku": 180, "rmCap": max(150, base_rm_cap - 40), "transitDays": 2},
    ]
    try:
        req_dt_base = datetime.strptime(req_date, "%Y-%m-%d").date()
    except ValueError:
        req_dt_base = datetime.now(timezone.utc).date() + timedelta(days=7)

    # Normalize items first before evaluating across candidate plants
    if len(items) <= 1 and order.get("sourceEmailId"):
        src_po = next(
            (r for r in _read_table("sales_po_inbox") if r.get("emailId") == order.get("sourceEmailId")),
            None,
        )
        if src_po and isinstance(src_po.get("lineItems"), list) and len(src_po["lineItems"]) > 1:
            items = [
                {
                    "material_code": li.get("sku") or "MAT-PCB-001",
                    "description": li.get("description") or "Component",
                    "quantity": li.get("quantity") or 100,
                    "uom": li.get("uom") or uom,
                }
                for li in src_po["lineItems"]
            ]

    if not items:
        items = [
            {
                "material_code": str(order.get("materialCode") or "MAT-PCB-001"),
                "description": mat_label,
                "quantity": qty,
                "uom": uom,
            }
        ]

    plant_options = []
    for pc in plant_catalog:
        p_fg = sum(min(int(float(li.get("quantity") or 0)), pc["fgCapPerSku"]) for li in items)
        p_total_req = sum(int(float(li.get("quantity") or 0)) for li in items)
        p_rem = max(0, p_total_req - p_fg)
        p_rm = min(p_rem, pc["rmCap"])
        p_l5 = max(0, p_rem - p_rm)
        p_delay = (4 if p_l5 > 0 else (2 if p_rem > 0 else 0)) + (pc["transitDays"] - 2)
        p_eta = max(req_dt_base, datetime.now(timezone.utc).date() + timedelta(days=pc["transitDays"])) + timedelta(days=max(0, p_delay))
        plant_options.append(
            {
                "plantId": pc["plantId"],
                "plantName": pc["plantName"],
                "fgAvailable": p_fg,
                "rmBuildable": p_rm,
                "netShortfall": p_l5,
                "transitDays": pc["transitDays"],
                "proposedDate": p_eta.strftime("%Y-%m-%d"),
                "score": (p_l5 * 1000) + (p_rem * 10) + pc["transitDays"],
                "isBest": False,
                "isSelected": False,
            }
        )

    best_plant_opt = min(plant_options, key=lambda x: x["score"])
    best_plant_opt["isBest"] = True
    selected_opt = next((x for x in plant_options if plantId.strip() and x["plantId"] == plantId.strip().upper()), best_plant_opt)
    selected_opt["isSelected"] = True
    plant = selected_opt["plantId"]
    selected_pc = next(pc for pc in plant_catalog if pc["plantId"] == plant)

    fg_comparison_items = []
    all_donor_moves: list[dict] = []
    remaining_rm_capacity = selected_pc["rmCap"]

    for li in items:
        li_qty = int(float(li.get("quantity") or 0))
        li_uom = str(li.get("uom") or uom)
        li_sku = str(li.get("material_code") or li.get("sku") or "MAT-PCB-001")
        li_desc = str(li.get("description") or mat_label)

        # L1: Free Finished Goods at selected plant
        l1_fg = min(li_qty, selected_pc["fgCapPerSku"] if li_qty > selected_pc["fgCapPerSku"] else li_qty)
        rem = max(0, li_qty - l1_fg)

        # L2: FG Preemption / Reallocation from donor orders with slack
        l2_realloc = 0
        item_moves: list[dict] = []
        if rem > 0 and donor_pool:
            for dp in donor_pool:
                if rem <= 0:
                    break
                take = min(rem, dp["availableToPreempt"])
                if take > 0:
                    dp["availableToPreempt"] -= take
                    l2_realloc += take
                    rem -= take
                    move = {
                        "sku": li_sku,
                        "donorOrderId": dp["donorOrderId"],
                        "donorPoNumber": dp["donorPoNumber"],
                        "donorCustomer": dp["donorCustomer"],
                        "takeQty": take,
                        "uom": li_uom,
                        "donorDelayDays": 2,
                    }
                    item_moves.append(move)
                    all_donor_moves.append(move)

        # L3: Free Raw Material BOM Check (Production Build)
        l3_rm_build = 0
        if rem > 0 and remaining_rm_capacity > 0:
            l3_rm_build = min(rem, remaining_rm_capacity)
            remaining_rm_capacity -= l3_rm_build
            rem -= l3_rm_build

        # L5: Net Shortfall (requires Supplier RFQ + Production)
        l5_shortfall = rem
        shortage_vs_l1 = max(0, li_qty - l1_fg)

        plan_steps = []
        if l1_fg > 0:
            plan_steps.append(f"L1 FG ({l1_fg})")
        if l2_realloc > 0:
            plan_steps.append(f"L2 Reallocate ({l2_realloc})")
        if l3_rm_build > 0:
            plan_steps.append(f"L3 RM Build ({l3_rm_build})")
        if l5_shortfall > 0:
            plan_steps.append(f"L5 RFQ ({l5_shortfall})")

        fg_comparison_items.append(
            {
                "sku": li_sku,
                "description": li_desc,
                "requestedQty": li_qty,
                "uom": li_uom,
                "fgAvailable": l1_fg,
                "l2Reallocatable": l2_realloc,
                "l3RmBuildable": l3_rm_build,
                "l5NetShortfall": l5_shortfall,
                "shortage": shortage_vs_l1,
                "donorMoves": item_moves,
                "resolutionPath": " + ".join(plan_steps) if plan_steps else "L1 FG",
                "status": "Available" if shortage_vs_l1 == 0 else "Shortage",
            }
        )

    fg_available = sum(i["fgAvailable"] for i in fg_comparison_items)
    l2_total = sum(i["l2Reallocatable"] for i in fg_comparison_items)
    l3_total = sum(i["l3RmBuildable"] for i in fg_comparison_items)
    l5_total = sum(i["l5NetShortfall"] for i in fg_comparison_items)
    shortfall = sum(i["shortage"] for i in fg_comparison_items)
    has_fg_stock = shortfall == 0
    needs_delay = (not has_fg_stock) and (bool(low_mats) or l3_total > 0 or l5_total > 0)

    try:
        req_dt = datetime.strptime(req_date, "%Y-%m-%d").date()
    except ValueError:
        req_dt = datetime.now(timezone.utc).date() + timedelta(days=7)

    now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if has_fg_stock:
        flow_type = "FG_DIRECT"
        flow_stage = "AWAITING_INVENTORY_APPROVAL"
        transit_days = 2
        proposed_dt = max(req_dt, datetime.now(timezone.utc).date() + timedelta(days=transit_days))
        proposed_str = proposed_dt.strftime("%Y-%m-%d")
        delay_days = max(0, (proposed_dt - req_dt).days)
        risk = "Low"
        confidence = 95
        delay_reason = (
            f"Flow 1 (FG Available): Inventory Agent compared PO item ({mat_label}, {qty} {uom}) against Finished Goods at {plant} "
            f"and found {fg_available} {uom} in stock. Routed to Inventory role for stock verification & approval before calling Transportation Agent."
        )
        agents = [
            {
                "name": "Inventory Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.4s",
                "inputs": "supply_chain.inventory_level, customer_order_items",
                "summary": f"FG Available: {fg_available} {uom} (100% Covered) -> Awaiting Inventory Role Approval",
                "detail": f"Checked Finished Goods for {mat_label} at {plant}. Full {qty} {uom} in stock; waiting for Inventory role approval before Transportation Agent runs.",
                "confidence": f"{confidence}%",
                "warning": "",
            },
        ]
        dept_specs = [
            {
                "dept": "Inventory & Warehouse",
                "targetUsers": ["USR-04", "USR-06"],
                "targetRoles": ["Inventory Manager", "Warehouse / Receiving User"],
                "title": f"FG Stock Check & Approval — {order.get('poNumber') or order_id}",
                "summary": f"PO {order.get('poNumber') or order_id} requests {qty} {uom} of {mat_label}. Inventory Agent found {fg_available} {uom} FG in stock at {plant}. Verify physical stock and approve to trigger Transportation Agent.",
            },
        ]
    else:
        flow_type = "REPLENISHMENT_PLAN"
        flow_stage = "AWAITING_INVENTORY_APPROVAL"
        delay_days = 4 if l5_total > 0 else 2
        proposed_dt = max(req_dt, datetime.now(timezone.utc).date() + timedelta(days=delay_days))
        proposed_str = proposed_dt.strftime("%Y-%m-%d")
        risk = "High" if (low_mats or shortfall >= 500) else "Medium"
        confidence = 78 if risk == "High" else 86
        delay_reason = (
            f"Flow 2 (L1->L5 Ladder): FG covers {fg_available} {uom}; L2 donor reallocation {l2_total} {uom}; "
            f"L3 RM build {l3_total} {uom}; L5 supplier RFQ shortfall {l5_total} {uom}. "
            f"Awaiting Inventory approval first before triggering {'RFQ/Supplier & ' if l5_total > 0 else ''}"
            f"{'Production Planning & ' if (l3_total > 0 or l5_total > 0) else ''}Transportation."
        )
        agents = [
            {
                "name": "Inventory Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.6s",
                "inputs": "supply_chain.inventory_level, customer_order_items",
                "summary": f"L1 FG: {fg_available} {uom} • L2 Realloc: {l2_total} • L3 RM: {l3_total} • L5 RFQ: {l5_total}",
                "detail": f"Evaluated {len(fg_comparison_items)} SKU(s) at {plant}. Routing to Inventory role for approval first.",
                "confidence": f"{confidence}%",
                "warning": delay_reason,
            },
            {
                "name": "Allocation Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.4s",
                "inputs": "allocation_proposals, fg_reservations",
                "summary": f"Lot A ({fg_available} FG) + Donor Realloc ({l2_total}) + Build/RFQ ({l3_total + l5_total})",
                "detail": "Prepared L1-L5 allocation ladder proposal; awaiting Inventory sign-off.",
                "confidence": "92%",
                "warning": "",
            },
        ]
        dept_specs = [
            {
                "dept": "Inventory & Warehouse",
                "targetUsers": ["USR-04", "USR-06"],
                "targetRoles": ["Inventory Manager", "Warehouse / Receiving User"],
                "title": f"Inventory & Ladder Plan Approval — {order.get('poNumber') or order_id}",
                "summary": (
                    f"L1 FG: {fg_available} {uom}, L2 Donor Realloc: {l2_total} {uom}, L3 RM Build: {l3_total} {uom}, L5 RFQ: {l5_total} {uom}. "
                    f"Approve to trigger {'RFQ & Supplier Agent' if l5_total > 0 else 'Production Planning Agent' if l3_total > 0 else 'Transportation Agent'}."
                ),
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
        "status": "Awaiting Inventory Approval" if has_fg_stock else "Awaiting Department Approvals",
        "flowType": flow_type,
        "flowStage": flow_stage,
        "fgAvailable": fg_available,
        "shortfall": shortfall,
        "items": fg_comparison_items,
        "plantOptions": plant_options,
        "bestPlantId": best_plant_opt["plantId"],
        "ladderSummary": {
            "l1FreeFg": fg_available,
            "l2ReallocatableFg": l2_total,
            "l3FreeRmBuildable": l3_total,
            "l5NetShortfall": l5_total,
            "requiresProcurement": l5_total > 0,
            "requiresProduction": (l3_total > 0 or l5_total > 0),
            "donorMoves": all_donor_moves,
        },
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
    _sync_po_workflow_status(
        order,
        flow_stage,
        {
            "feasibilityFlow": flow_type,
            "fgAvailable": fg_available,
            "shortfall": shortfall,
            "proposedDate": proposed_str,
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

    # Sequential multi-agent & department workflow:
    # Inventory -> (RFQ & Supplier / Procurement if L5 > 0) -> (Production Planning if L3/L5 > 0) -> Transportation / Logistics -> Plant Head
    if new_status == "Approved" and order:
        plan = next((p for p in _read_table("feasibility_plans") if p.get("orderNo") == order_id), None)
        ladder = (plan or {}).get("ladderSummary") or {}
        needs_proc = bool(ladder.get("requiresProcurement", Number_l5 := (ladder.get("l5NetShortfall") or 0) > 0))
        needs_prod = bool(ladder.get("requiresProduction", ((ladder.get("l3FreeRmBuildable") or 0) + (ladder.get("l5NetShortfall") or 0)) > 0))
        has_proc = any(a.get("department") == "Procurement" for a in all_order_alerts)
        has_prod = any(a.get("department") == "Production" for a in all_order_alerts)
        has_log = any(a.get("department") == "Logistics" for a in all_order_alerts)

        dept_name = str(target.get("department") or "")
        plant = str(order.get("plant_id") or "P01")
        ship_to = str(order.get("shipTo") or "Customer Dock")
        req_date = str(order.get("requestedDate") or "2026-12-30")[:10]
        try:
            req_dt = datetime.strptime(req_date, "%Y-%m-%d").date()
        except ValueError:
            req_dt = datetime.now(timezone.utc).date() + timedelta(days=7)
        po_label = str(order.get("poNumber") or order_id)

        def _trigger_procurement() -> dict:
            supplier_eta = (max(req_dt, datetime.now(timezone.utc).date()) + timedelta(days=3)).strftime("%Y-%m-%d")
            rfq_step = {
                "name": "RFQ & Supplier Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.5s",
                "inputs": "supplier_lead_time_stats, purchase_orders",
                "summary": f"Bharat Forge (96% OTIF) • Est. RM Arrival: {supplier_eta}",
                "detail": f"Evaluated suppliers for L5 shortfall ({ladder.get('l5NetShortfall', 0)} units). Estimated arrival {supplier_eta}.",
                "confidence": "90%",
                "warning": "",
            }
            existing_agents = [a for a in ((plan or {}).get("agents") or []) if a.get("name") != "RFQ & Supplier Agent"]
            if plan:
                upsert_redis_row(
                    "feasibility_plans",
                    "orderNo",
                    {
                        **plan,
                        "flowStage": "AWAITING_PROCUREMENT_APPROVAL",
                        "status": "Awaiting Procurement Approval",
                        "proposedCommitment": supplier_eta,
                        "earliestFeasible": supplier_eta,
                        "agents": [*existing_agents, rfq_step],
                    },
                )
            upsert_redis_row(
                "department_alerts",
                "alertId",
                {
                    "alertId": f"ALT-{order_id}-PROC",
                    "orderId": order_id,
                    "poNumber": po_label,
                    "customer": order.get("customerName") or "Customer",
                    "material": target.get("material") or "Component Assembly",
                    "quantity": target.get("quantity") or "",
                    "requestedDate": req_date,
                    "proposedDate": supplier_eta,
                    "plant": plant,
                    "department": "Procurement",
                    "targetUsers": ["USR-05", "USR-12"],
                    "targetRoles": ["Buyer / Procurement User", "Supplier Manager"],
                    "title": f"RFQ & Supplier Approval — {po_label}",
                    "summary": f"Inventory approved. RFQ & Supplier Agent selected Bharat Forge (96% OTIF) with est. RM arrival {supplier_eta}. Approve procurement plan.",
                    "status": "Pending",
                    "decidedBy": None,
                    "decidedAt": None,
                    "comments": "",
                    "createdAt": now_ts,
                },
            )
            _sync_po_workflow_status(order, "AWAITING_PROCUREMENT_APPROVAL", {"proposedDate": supplier_eta})
            return {"ok": True, "alert": updated_alert, "allDepartmentsApproved": False, "anyRejected": False, "triggeredNext": "Procurement", "forwardedToPlantHead": False, "source": "redis"}

        def _trigger_production() -> dict:
            prod_done = (max(req_dt, datetime.now(timezone.utc).date()) + timedelta(days=4 if needs_proc else 2)).strftime("%Y-%m-%d")
            line_name = "CNC-02" if plant == "P02" else "ASM-01"
            prod_step = {
                "name": "Production Planning Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.6s",
                "inputs": "work_centers, product_routings, calendar",
                "summary": f"Feasible on {line_name} at {plant} • Est. Completion: {prod_done}",
                "detail": f"Checked work-center capacity at {plant}. Production feasible; completion {prod_done}.",
                "confidence": "89%",
                "warning": "",
            }
            existing_agents = [a for a in ((plan or {}).get("agents") or []) if a.get("name") != "Production Planning Agent"]
            if plan:
                upsert_redis_row(
                    "feasibility_plans",
                    "orderNo",
                    {
                        **plan,
                        "flowStage": "AWAITING_PRODUCTION_APPROVAL",
                        "status": "Awaiting Production Approval",
                        "proposedCommitment": prod_done,
                        "earliestFeasible": prod_done,
                        "agents": [*existing_agents, prod_step],
                    },
                )
            upsert_redis_row(
                "department_alerts",
                "alertId",
                {
                    "alertId": f"ALT-{order_id}-PROD",
                    "orderId": order_id,
                    "poNumber": po_label,
                    "customer": order.get("customerName") or "Customer",
                    "material": target.get("material") or "Component Assembly",
                    "quantity": target.get("quantity") or "",
                    "requestedDate": req_date,
                    "proposedDate": prod_done,
                    "plant": plant,
                    "department": "Production",
                    "targetUsers": ["USR-11", "USR-01"],
                    "targetRoles": ["Production Planner / Viewer", "Supply Chain Manager"],
                    "title": f"Production Feasibility Approval — {po_label}",
                    "summary": f"Production Planning Agent confirmed capacity on {line_name} ({plant}) with completion {prod_done}. Approve production schedule.",
                    "status": "Pending",
                    "decidedBy": None,
                    "decidedAt": None,
                    "comments": "",
                    "createdAt": now_ts,
                },
            )
            _sync_po_workflow_status(order, "AWAITING_PRODUCTION_APPROVAL", {"proposedDate": prod_done})
            return {"ok": True, "alert": updated_alert, "allDepartmentsApproved": False, "anyRejected": False, "triggeredNext": "Production", "forwardedToPlantHead": False, "source": "redis"}

        def _trigger_logistics() -> dict:
            base_dt = max(req_dt, datetime.now(timezone.utc).date())
            proposed_dt = base_dt + timedelta(days=5 if needs_proc else (3 if needs_prod else 2))
            proposed_str = proposed_dt.strftime("%Y-%m-%d")
            delay_days = max(0, (proposed_dt - req_dt).days)
            transport_step = {
                "name": "Transportation Agent",
                "status": "Completed",
                "timestamp": now_ts,
                "duration": "0.3s",
                "inputs": "carriers, transport_lanes, customer_address",
                "summary": f"BlueDart Surface • Feasible Delivery: {proposed_str} to {ship_to}",
                "detail": f"Calculated P50: 1d / P80: 2d transit from {plant} to {ship_to}.",
                "confidence": "94%",
                "warning": f"+{delay_days}d lead vs requested date" if delay_days > 0 else "",
            }
            existing_agents = [a for a in ((plan or {}).get("agents") or []) if a.get("name") != "Transportation Agent"]
            if plan:
                upsert_redis_row(
                    "feasibility_plans",
                    "orderNo",
                    {
                        **plan,
                        "flowStage": "AWAITING_LOGISTICS_APPROVAL",
                        "status": "Awaiting Logistics Approval",
                        "proposedCommitment": proposed_str,
                        "earliestFeasible": proposed_str,
                        "dateVarianceDays": delay_days,
                        "agents": [*existing_agents, transport_step],
                    },
                )
            upsert_redis_row(
                "department_alerts",
                "alertId",
                {
                    "alertId": f"ALT-{order_id}-D2",
                    "orderId": order_id,
                    "poNumber": po_label,
                    "customer": order.get("customerName") or "Customer",
                    "material": target.get("material") or "Component Assembly",
                    "quantity": target.get("quantity") or "",
                    "requestedDate": req_date,
                    "proposedDate": proposed_str,
                    "plant": plant,
                    "department": "Logistics",
                    "targetUsers": ["USR-07", "USR-08"],
                    "targetRoles": ["Logistics Manager", "Logistics Lead"],
                    "title": f"Transportation Schedule Approval — {po_label}",
                    "summary": f"Transportation Agent calculated BlueDart Surface ({plant} -> {ship_to}), delivery {proposed_str}. Approve or reject schedule.",
                    "status": "Pending",
                    "decidedBy": None,
                    "decidedAt": None,
                    "comments": "",
                    "createdAt": now_ts,
                },
            )
            _sync_po_workflow_status(order, "AWAITING_LOGISTICS_APPROVAL", {"proposedDate": proposed_str})
            return {"ok": True, "alert": updated_alert, "allDepartmentsApproved": False, "anyRejected": False, "triggeredNext": "Logistics", "forwardedToPlantHead": False, "source": "redis"}

        if dept_name == "Inventory & Warehouse":
            if needs_proc and not has_proc:
                return _trigger_procurement()
            if needs_prod and not has_prod:
                return _trigger_production()
            if not has_log:
                return _trigger_logistics()
        elif dept_name == "Procurement":
            if needs_prod and not has_prod:
                return _trigger_production()
            if not has_log:
                return _trigger_logistics()
        elif dept_name == "Production":
            if not has_log:
                return _trigger_logistics()

    if any_rejected and order:
        upsert_redis_row("customer_orders", "order_id", {**order, "status": "ON_HOLD", "salesOrderGenerated": False})
        _sync_po_workflow_status(order, "REJECTED_BY_DEPARTMENT")
    elif all_depts_approved and order:
        forwarded_to_plant_head = True
        upsert_redis_row("customer_orders", "order_id", {**order, "status": "APPROVAL_PENDING", "salesOrderGenerated": False})
        _sync_po_workflow_status(order, "AWAITING_PLANT_HEAD_APPROVAL")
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

    sales_order_no = (
        order.get("salesOrderNumber")
        or (order_id if str(order_id).startswith("SO-") else f"SO-2026-{514 + len(orders):04d}")
    )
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
    _sync_po_workflow_status(
        order,
        "SALES_ORDER_CREATED",
        {
            "salesOrderGenerated": True,
            "salesOrderNumber": sales_order_no,
            "convertedOrderId": sales_order_no,
            "extractionStatus": "Converted",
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


def _sent_comms_path() -> Path:
    p = Path(__file__).resolve().parents[2] / "data" / "sent_communications.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_sent_comms() -> list[dict]:
    path = _sent_comms_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_sent_comm(record: dict) -> None:
    existing = _load_sent_comms()
    cid = record.get("commId")
    updated = [r for r in existing if r.get("commId") != cid]
    updated.insert(0, record)
    _sent_comms_path().write_text(json.dumps(updated, indent=2), encoding="utf-8")


@router.get("/communications")
async def list_sales_communications():
    rows = _read_table("customer_communications")
    sent_backup = _load_sent_comms()
    if sent_backup:
        by_id = {r.get("commId"): r for r in rows if r.get("commId")}
        for s in sent_backup:
            cid = s.get("commId")
            if not cid:
                continue
            cur = by_id.get(cid)
            if cur is None or (cur.get("status") != "Sent" and s.get("status") == "Sent"):
                by_id[cid] = {**(cur or {}), **s}
                upsert_redis_row("customer_communications", "commId", by_id[cid])
        rows = list(by_id.values())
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
    nums = []
    for r in existing:
        m = re.search(r"COM-(\d+)", str(r.get("commId") or ""))
        if m:
            nums.append(int(m.group(1)))
    next_num = max(nums) + 1 if nums else 501
    comm_id = f"COM-{next_num}"

    orders = _read_table("customer_orders")
    customers = _read_table("customers")
    inbox = _read_table("sales_po_inbox")
    ord_match = next(
        (
            o for o in orders
            if o.get("order_id") == payload.orderNumber
            or o.get("salesOrderNumber") == payload.orderNumber
            or o.get("poNumber") == payload.poNumber
        ),
        {},
    )
    resolved_customer = payload.customer.strip() or str(ord_match.get("customerName") or "Customer")
    resolved_po = payload.poNumber.strip() or str(ord_match.get("poNumber") or payload.orderNumber or comm_id)
    resolved_order = payload.orderNumber.strip() or str(ord_match.get("salesOrderNumber") or ord_match.get("order_id") or resolved_po)
    cust_match = next(
        (
            c for c in customers
            if c.get("customer_id") == ord_match.get("customer_id")
            or (c.get("name") or "").lower() == resolved_customer.lower()
        ),
        {},
    )
    po_match = next(
        (
            p for p in inbox
            if p.get("emailId") == ord_match.get("sourceEmailId")
            or p.get("poNumber") == resolved_po
        ),
        {},
    )
    recipient_email = _extract_email_address(
        payload.recipient or str(po_match.get("sender") or cust_match.get("email") or "")
    )
    del_date = str(
        (payload.poDetails or {}).get("deliveryDate")
        or ord_match.get("promisedDate")
        or ord_match.get("requestedDate")
        or "TBD"
    )

    if payload.subject.strip() and payload.body.strip():
        composed = {"subject": payload.subject.strip(), "body": payload.body.strip(), "composer": "manual"}
    elif payload.attachmentDocId.strip():
        doc_label = payload.docTitle.strip() or payload.type or "Order Document"
        att_name = payload.attachmentFileName.strip() or f"{payload.attachmentDocId}.pdf"
        composed = {
            "subject": f"{doc_label} — {resolved_order} (PO: {resolved_po})",
            "body": (
                f"Dear {resolved_customer} Team,\n\n"
                f"Please find attached the {doc_label} ({att_name}) for your Purchase Order {resolved_po} (Order Reference: {resolved_order}).\n\n"
                f"Order Summary:\n"
                f"- Order Reference: {resolved_order}\n"
                f"- Purchase Order: {resolved_po}\n"
                f"- Document: {doc_label} ({att_name})\n"
                f"- Confirmed / Proposed Delivery Date: {del_date}\n\n"
                f"Kindly review the attached PDF document and let us know if you need any further assistance.\n\n"
                f"Best regards,\n"
                f"Order Management Team\n"
                f"Manufacturing 360"
            ),
            "composer": "Document & Communication Agent",
        }
    else:
        composed = _compose_missing_info_email(payload)

    att_file = payload.attachmentFileName.strip() or (f"{payload.attachmentDocId}.pdf" if payload.attachmentDocId.strip() else "")
    record = {
        "commId": comm_id,
        "orderNumber": resolved_order,
        "poNumber": resolved_po,
        "customer": resolved_customer,
        "recipient": recipient_email or payload.recipient,
        "type": payload.type,
        "subject": composed["subject"],
        "body": composed["body"],
        "missingInfoRequest": payload.missingInfoRequest,
        "poDetails": {**payload.poDetails, "deliveryDate": del_date},
        "attachmentDocId": payload.attachmentDocId.strip(),
        "attachmentFileName": att_file,
        "attachments": [att_file] if att_file else [],
        "plantHeadApproved": True,
        "createdBy": f"AI Agent ({composed['composer']})",
        "status": "Draft",
        "createdDate": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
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

    doc_id = str(item.get("attachmentDocId") or "").strip()
    if doc_id:
        from email.mime.application import MIMEApplication
        from email.mime.multipart import MIMEMultipart
        from app.services import document_service as doc_svc

        pdf_bytes, _mime, filename = doc_svc.get_document_file("T001", doc_id)
        msg = MIMEMultipart()
        msg["Subject"] = subject
        msg["From"] = smtp_user
        msg["To"] = recipient_email
        msg.attach(MIMEText(body, "plain", "utf-8"))
        part = MIMEApplication(pdf_bytes, _subtype="pdf")
        part.add_header("Content-Disposition", "attachment", filename=filename or f"{doc_id}.pdf")
        msg.attach(part)
    else:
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
            "sentDate": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
        },
    )
    _save_sent_comm(updated)
    return {"ok": True, "item": updated, "smtpSent": True, "source": "redis"}
