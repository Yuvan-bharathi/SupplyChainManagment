"""Intake administration on the hybrid backend: product alias mapping with re-queue, and the order_created backfill.

Aliases created by planners are agent-owned data: they live in the ``product_aliases`` document store (the reference
snapshot is replaced on every manufacturing360 sync, so they are not kept there). The catalogue reads both.
"""

from __future__ import annotations

import json
import time
from typing import Any

from src.data import refstore
from src.data.factory import get_doc_store, get_inventory_store, get_order_store, get_outbox
from src.data.redis_client import get_redis, key
from src.data.redis_orders import order_code


def runtime_aliases() -> list[dict[str, Any]]:
    return get_doc_store("product_aliases").all()


def map_product_alias(*, alias_id: str, product_id: str, sku: str | None, name_norm: str | None, customer_id: str | None,
                      resolved_by: str, normalize: Any) -> dict[str, Any]:
    if refstore.get_row("products", product_id) is None:
        raise ValueError(f"Unknown catalogue product_id '{product_id}' in scm.products.")
    get_doc_store("product_aliases").put(alias_id, {
        "alias_id": alias_id, "customer_id": customer_id, "alias_sku": sku, "alias_name_norm": name_norm,
        "product_id": product_id, "created_by": resolved_by, "is_synthetic": False})
    equivalents: set[str] = set()
    if customer_id:
        equivalents |= {customer_id.upper(), normalize(customer_id)}
        for c in refstore.all_rows("customers"):
            cid_u, cname_n = str(c["customer_id"]).strip().upper(), normalize(c.get("name"))
            if customer_id.upper() == cid_u or normalize(customer_id) == cname_n:
                equivalents.add(cid_u)
                if cname_n:
                    equivalents.add(cname_n)
    orders = {order_code(o): o for o in get_order_store().list_orders()}
    matched: list[tuple[str, str]] = []
    for q in sorted(get_inventory_store().unmapped_open(), key=lambda x: float(x.get("created_at") or 0)):
        if customer_id:
            o = orders.get(q["order_id"]) or {}
            if (str(o.get("customer_id") or "").strip().upper() not in equivalents
                    and normalize(o.get("client_name")) not in equivalents):
                continue
        sku_hit = sku is not None and str(q.get("sku") or "").strip().upper() == sku
        name_hit = name_norm is not None and normalize(q.get("product_text")) == name_norm
        if sku_hit or name_hit:
            matched.append((q["order_id"], q["item_id"]))
    r = get_redis()
    for oid, iid in matched:
        k = key("unmapped", f"{oid}|{iid}")
        raw = r.get(k)
        if raw:
            rec = json.loads(raw)
            rec.update(status="mapped", resolved_by=resolved_by, resolved_at=time.time())
            r.set(k, json.dumps(rec, default=str))
    requeued = []
    for oid in sorted({o for o, _ in matched}):
        get_outbox().enqueue(event_type="order_amended", order_id=oid, source="intake",
                             dedupe_key=f"order_amended:{oid}:map:{alias_id}")
        requeued.append(oid)
    return {"alias_id": alias_id, "product_id": product_id, "customer_id": customer_id, "alias_sku": sku,
            "alias_name_norm": name_norm, "resolved_items_count": len(matched), "requeued_orders": requeued}


def backfill_intake_events(eligible: frozenset[str], dry_run: bool) -> list[dict[str, Any]]:
    """Enqueue order_created for eligible intake orders that never had an inventory check."""
    checked = {str(x.get("order_id")) for x in _inventory_runs()}
    out = []
    for o in get_order_store().list_orders():
        code = order_code(o)
        if not o.get("email_message_id") or o.get("status") not in eligible:
            continue
        if code in checked or (o.get("customer_po_no") and o["customer_po_no"] in checked):
            continue
        out.append({"id": o["id"], "order_id": code, "customer_po_no": o.get("customer_po_no"),
                    "client_name": o.get("client_name"), "status": o.get("status"), "plant_id": o.get("plant_id"),
                    "created_at": o.get("created_at")})
    if not dry_run:
        for c in out:
            get_outbox().enqueue(event_type="order_created", order_id=c["order_id"], source="intake",
                                 plant_id=c["plant_id"], dedupe_key=f"order_created:{c['order_id']}")
    return out


def _inventory_runs() -> list[dict[str, Any]]:
    r = get_redis()
    keys = list(r.scan_iter(match=key("inv", "run", "*")))
    return [json.loads(x) for x in (r.mget(keys) if keys else []) if x]
