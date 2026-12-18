from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import redis


_POOL: Optional[redis.ConnectionPool] = None
_POOL_URL: Optional[str] = None
_TABLE_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_CACHE_TTL_SEC = 1.5


def _prefix() -> str:
    return (os.getenv("REDIS_KEY_PREFIX") or "scm").strip()


def get_redis_client() -> redis.Redis:
    global _POOL, _POOL_URL
    url = (os.getenv("REDIS_URL") or "redis://localhost:6379/0").strip()
    if _POOL is None or _POOL_URL != url:
        _POOL = redis.ConnectionPool.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=2.0,
            max_connections=32,
            protocol=2,
        )
        _POOL_URL = url
    return redis.Redis(connection_pool=_POOL)


_INITIAL_OPERATIONAL_TABLES: Dict[str, List[Dict[str, Any]]] = {
    "customers": [
        {"customer_id": "CUST-1001", "tenant_id": "T001", "name": "Apex Precision Motors Ltd", "type": "OEM", "gstin": "33AABCA1234F1Z5", "contact": "Rajesh Nair", "email": "procurement@apexmotors.in", "phone": "+91 44 2815 4400", "paymentTerms": "Net 45", "status": "Active"},
        {"customer_id": "CUST-1002", "tenant_id": "T001", "name": "Orion Heavy Engineering", "type": "Distributor", "gstin": "27AABCO5678K1Z2", "contact": "Meera Deshmukh", "email": "orders@orionheavy.co.in", "phone": "+91 20 6621 8900", "paymentTerms": "Net 30", "status": "Active"},
        {"customer_id": "CUST-1003", "tenant_id": "T001", "name": "Vanguard Aerospace Systems", "type": "Dealer", "gstin": "29AABCV9012M1Z8", "contact": "Vikramjit Singh", "email": "supply@vanguardaero.in", "phone": "+91 80 4092 1120", "paymentTerms": "Net 60", "status": "Active"},
    ],
    "customer_orders": [
        {"order_id": "SO-2026-0512", "tenant_id": "T001", "plant_id": "PLT-HOS-001", "customer_id": "CUST-1002", "customerName": "Orion Heavy Engineering", "poNumber": "ORN/2026/4402", "status": "FEASIBILITY_PENDING", "priority": "High", "requestedDate": "2026-12-16", "promisedDate": "2026-12-21", "totalAmount": 425000.0, "currency": "INR"},
        {"order_id": "SO-2026-0513", "tenant_id": "T001", "plant_id": "PLT-HOS-001", "customer_id": "CUST-1001", "customerName": "Apex Precision Motors Ltd", "poNumber": "APX/PO/2026/8841", "status": "CONFIRMED", "priority": "Normal", "requestedDate": "2026-12-20", "promisedDate": "2026-12-20", "totalAmount": 612000.0, "currency": "INR"},
    ],
    "customer_order_items": [
        {"order_item_id": "OI-0512-1", "order_id": "SO-2026-0512", "tenant_id": "T001", "product_id": "PRD-A01", "material_code": "MAT-PCB-001", "description": "Hydraulic Manifold Block", "quantity": 600, "unit_price": 708.33, "uom": "PCS"},
        {"order_item_id": "OI-0513-1", "order_id": "SO-2026-0513", "tenant_id": "T001", "product_id": "PRD-A01", "material_code": "MAT-PCB-001", "description": "Backplate Assembly", "quantity": 450, "unit_price": 1360.0, "uom": "PCS"},
    ],
    "sales_po_inbox": [
        {"emailId": "EML-2026-901", "tenant_id": "T001", "sender": "procurement@apexmotors.in", "subject": "PO APX/PO/2026/8841 — Backplate Assembly", "attachment": "APX_PO_8841.pdf", "receivedDate": "2026-12-09 09:14", "customer": "Apex Precision Motors Ltd", "poNumber": "APX/PO/2026/8841", "extractionStatus": "Completed", "confidence": 0.94},
        {"emailId": "EML-2026-902", "tenant_id": "T001", "sender": "orders@orionheavy.co.in", "subject": "Purchase Order ORN/2026/4419", "attachment": "ORN_4419_scan.pdf", "receivedDate": "2026-12-09 10:02", "customer": "Orion Heavy Engineering", "poNumber": "ORN/2026/4419", "extractionStatus": "Completed", "confidence": 0.68},
    ],
    "feasibility_plans": [
        {"plan_id": "FP-2026-0512", "orderNo": "SO-2026-0512", "poNumber": "ORN/2026/4402", "customer": "Orion Heavy Engineering", "material": "Hydraulic Manifold Block (SKU-HMB-120)", "quantity": "600 PCS", "requestedDate": "2026-12-16", "earliestFeasible": "2026-12-21", "proposedCommitment": "2026-12-21", "plant": "PLT-HOS-001", "status": "Awaiting Plant Head Approval", "risk": "High", "confidence": 78, "delayReason": "Raw material shortage · Supplier arrival 2026-12-18 · Production completion 2026-12-20"},
    ],
    "approval_requests": [
        {"approval_id": "APR-000001", "tenant_id": "T001", "order_id": "SO-2026-0512", "plant_id": "PLT-HOS-001", "entity_type": "order_commitment", "status": "pending", "requested_by": "USR-04", "comments": "Proposed commitment 2026-12-21 (+5 days vs requested)"},
    ],
    "carriers": [
        {"carrier_id": "CAR-001", "tenant_id": "T001", "name": "BlueDart Freight", "mode": "Road", "on_time_rate": 96.4, "status": "Active"},
        {"carrier_id": "CAR-002", "tenant_id": "T001", "name": "DHL Supply Chain", "mode": "Air/Road", "on_time_rate": 98.1, "status": "Active"},
    ],
    "shipments": [
        {"shipment_id": "SHP-2026-841", "tenant_id": "T001", "order_id": "SO-2026-0513", "carrier_id": "CAR-001", "plant_id": "PLT-HOS-001", "vehicle": "TN-09-TR-4412", "status": "In Transit", "eta": "Today 04:30 PM", "risk": "Low"},
    ],
    "customer_communications": [
        {"commId": "COM-501", "orderNumber": "SO-2026-0512", "customer": "Orion Heavy Engineering", "type": "Delivery Promise Confirmation", "createdBy": "Agent", "status": "Approved", "createdDate": "2026-12-09 11:20"},
        {"commId": "COM-502", "orderNumber": "SO-2026-0513", "customer": "Apex Precision Motors Ltd", "type": "Delivery Promise Confirmation", "createdBy": "Agent", "status": "Draft", "createdDate": "2026-12-09 12:05"},
    ],
}


def seed_redis_tables(client: Optional[redis.Redis] = None) -> Dict[str, int]:
    r = client or get_redis_client()
    counts: Dict[str, int] = {}
    for table_name, rows in _INITIAL_OPERATIONAL_TABLES.items():
        key = f"{_prefix()}:table:{table_name}"
        if not r.exists(key):
            r.set(key, json.dumps(rows))
            counts[table_name] = len(rows)
        else:
            existing = json.loads(r.get(key) or "[]")
            counts[table_name] = len(existing)
    return counts


def read_redis_table(table_name: str) -> List[Dict[str, Any]]:
    now = time.monotonic()
    if table_name != "sales_po_inbox":
        cached = _TABLE_CACHE.get(table_name)
        if cached and (now - cached[0]) < _CACHE_TTL_SEC:
            return [dict(item) for item in cached[1]]
    r = get_redis_client()
    key = f"{_prefix()}:table:{table_name}"
    raw = r.get(key)
    if raw is None:
        seed_redis_tables(r)
        raw = r.get(key) or "[]"
    parsed = json.loads(raw)
    _TABLE_CACHE[table_name] = (now, parsed)
    return [dict(item) for item in parsed]


def upsert_redis_row(table_name: str, pk_field: str, row: Dict[str, Any]) -> Dict[str, Any]:
    r = get_redis_client()
    key = f"{_prefix()}:table:{table_name}"
    _TABLE_CACHE.pop(table_name, None)
    rows = read_redis_table(table_name)
    pk_val = row.get(pk_field)
    idx = next((i for i, item in enumerate(rows) if item.get(pk_field) == pk_val), None)
    if idx is not None:
        rows[idx] = {**rows[idx], **row}
        saved = rows[idx]
    else:
        rows.append(row)
        saved = row
    r.set(key, json.dumps(rows))
    _TABLE_CACHE[table_name] = (time.monotonic(), rows)
    return saved


def delete_redis_rows(table_name: str, predicate) -> int:
    r = get_redis_client()
    key = f"{_prefix()}:table:{table_name}"
    rows = read_redis_table(table_name)
    kept = [row for row in rows if not predicate(row)]
    removed = len(rows) - len(kept)
    if removed:
        r.set(key, json.dumps(kept))
    return removed
