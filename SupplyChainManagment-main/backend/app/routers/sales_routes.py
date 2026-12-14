from __future__ import annotations

import json
import os
from typing import Any, Dict, List

from fastapi import APIRouter

router = APIRouter(prefix="/api/v1/sales", tags=["sales"])

_SEED_CUSTOMERS: List[Dict[str, Any]] = [
    {
        "id": "CUST-1001",
        "name": "Apex Precision Motors Ltd",
        "type": "OEM",
        "gstin": "33AABCA1234F1Z5",
        "contact": "Rajesh Nair",
        "email": "procurement@apexmotors.in",
        "phone": "+91 44 2815 4400",
        "paymentTerms": "Net 45",
        "status": "Active",
    },
    {
        "id": "CUST-1002",
        "name": "Orion Heavy Engineering",
        "type": "Distributor",
        "gstin": "27AABCO5678K1Z2",
        "contact": "Meera Deshmukh",
        "email": "orders@orionheavy.co.in",
        "phone": "+91 20 6621 8900",
        "paymentTerms": "Net 30",
        "status": "Active",
    },
    {
        "id": "CUST-1003",
        "name": "Vanguard Aerospace Systems",
        "type": "Dealer",
        "gstin": "29AABCV9012M1Z8",
        "contact": "Vikramjit Singh",
        "email": "supply@vanguardaero.in",
        "phone": "+91 80 4092 1120",
        "paymentTerms": "Net 60",
        "status": "Active",
    },
]

_SEED_PO_INBOX: List[Dict[str, Any]] = [
    {
        "emailId": "EML-2026-901",
        "sender": "procurement@apexmotors.in",
        "subject": "PO APX/PO/2026/8841 — Backplate Assembly",
        "attachment": "APX_PO_8841.pdf",
        "receivedDate": "2026-12-09 09:14",
        "customer": "Apex Precision Motors Ltd",
        "poNumber": "APX/PO/2026/8841",
        "extractionStatus": "Completed",
        "confidence": 0.94,
    },
    {
        "emailId": "EML-2026-902",
        "sender": "orders@orionheavy.co.in",
        "subject": "Purchase Order ORN/2026/4419",
        "attachment": "ORN_4419_scan.pdf",
        "receivedDate": "2026-12-09 10:02",
        "customer": "Orion Heavy Engineering",
        "poNumber": "ORN/2026/4419",
        "extractionStatus": "Completed",
        "confidence": 0.68,
    },
]

_SEED_FEASIBILITY: List[Dict[str, Any]] = [
    {
        "orderNo": "SO-2026-0512",
        "poNumber": "ORN/2026/4402",
        "customer": "Orion Heavy Engineering",
        "material": "Hydraulic Manifold Block (SKU-HMB-120)",
        "quantity": "600 PCS",
        "requestedDate": "2026-12-16",
        "earliestFeasible": "2026-12-21",
        "proposedCommitment": "2026-12-21",
        "plant": "P02",
        "status": "Awaiting Plant Head Approval",
        "risk": "High",
        "confidence": 78,
        "delayReason": "Raw material shortage (Alloy Steel Bar) · Supplier arrival 2026-12-18 · Production completion 2026-12-20 · Transit 1-2 days.",
    }
]

_SEED_COMMUNICATIONS: List[Dict[str, Any]] = [
    {
        "commId": "COM-501",
        "orderNumber": "SO-2026-0511",
        "customer": "Apex Precision Motors Ltd",
        "type": "Delivery Promise Confirmation",
        "createdBy": "Agent",
        "status": "Approved",
        "createdDate": "2026-12-09 11:20",
    },
    {
        "commId": "COM-502",
        "orderNumber": "SO-2026-0512",
        "customer": "Orion Heavy Engineering",
        "type": "Delivery Promise Confirmation",
        "createdBy": "Agent",
        "status": "Draft",
        "createdDate": "2026-12-09 12:05",
    },
]


def _get_or_seed_redis(key: str, seed: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Reads from Redis if configured, seeding the key if missing; otherwise returns seeded store."""
    redis_url = os.getenv("REDIS_URL", "").strip()
    if redis_url:
        try:
            import redis  # type: ignore

            client = redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=1.5)
            raw = client.get(key)
            if raw:
                return {"items": json.loads(raw), "source": "redis"}
            client.set(key, json.dumps(seed))
            return {"items": seed, "source": "redis_seeded"}
        except Exception:
            pass
    return {"items": seed, "source": "backend_seed"}


@router.get("/customers")
async def list_sales_customers():
    return _get_or_seed_redis("m360:sales:customers", _SEED_CUSTOMERS)


@router.get("/po-inbox")
async def list_sales_po_inbox():
    return _get_or_seed_redis("m360:sales:po_inbox", _SEED_PO_INBOX)


@router.get("/feasibility")
async def list_sales_feasibility():
    return _get_or_seed_redis("m360:sales:feasibility", _SEED_FEASIBILITY)


@router.get("/communications")
async def list_sales_communications():
    return _get_or_seed_redis("m360:sales:communications", _SEED_COMMUNICATIONS)
