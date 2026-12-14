"""Supplier follow-up agent data access on the hybrid backend.

Suppliers, purchase orders and goods receipts are read from the manufacturing360 snapshot. Parsed supplier updates live in
the ``supplier_updates`` document store. Applying an ETA change can NOT be written back to the purchase-order system of
record (manufacturing360 is read-only for this system): the new ETA is recorded in Redis (``supplier_eta_updates``) and the
re-check the old database trigger enqueued (``supplier_delay`` per material on the PO) is enqueued on the Redis outbox.

Known data gap: manufacturing360 suppliers carry no email address, so sender recognition and follow-up drafts only work
for suppliers whose email is known.
"""

from __future__ import annotations

import re
import time
from datetime import date, timedelta
from typing import Any

from src.data import refstore
from src.data.factory import get_doc_store, get_outbox
from src.data.redis_client import get_redis, key
from src.data.redis_lock import named_lock
from src.platform.errors import AppError, ErrorCode
from src.platform.events import emit_event

_FREE_MAIL = ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com")
_CLOSED_PO = ("closed", "cancelled", "received")


def _store() -> Any:
    return get_doc_store("supplier_updates")


def find_supplier_by_sender(sender: str) -> dict[str, Any] | None:
    m = re.search(r"[\w.+-]+@([\w.-]+)", sender or "")
    if not m:
        return None
    addr, domain = m.group(0).lower(), m.group(1).lower()
    sups = [s for s in refstore.all_rows("suppliers") if s.get("email")]
    exact = [s for s in sups if str(s["email"]).lower() == addr]
    if exact:
        return {k: exact[0].get(k) for k in ("supplier_id", "name", "email")}
    if domain in _FREE_MAIL:
        return None
    same = [s for s in sups if str(s["email"]).lower().split("@")[-1] == domain]
    return {k: same[0].get(k) for k in ("supplier_id", "name", "email")} if len(same) == 1 else None


def po_line_for(po_number: str, supplier_id: str) -> dict[str, Any] | None:
    po = next((p for p in refstore.all_rows("purchase_orders")
               if str(p["po_id"]).upper() == po_number.upper() and p.get("supplier_id") == supplier_id), None)
    if po is None:
        return None
    lines = sorted((ln for ln in refstore.all_rows("purchase_order_lines") if ln["po_id"] == po["po_id"]),
                   key=lambda ln: str(ln["po_line_id"]))
    return lines[0] if lines else None


def material_by_code(text: str) -> str | None:
    t = text.upper()
    m = next((x for x in refstore.all_rows("materials")
              if str(x.get("code") or "").upper() == t or str(x["material_id"]).upper() == t), None)
    return m["material_id"] if m else None


def save_update(rec: dict[str, Any]) -> dict[str, Any]:
    r = get_redis()
    if not r.set(key("supplier_updates", "email", rec["email_message_id"]), rec["update_id"], nx=True):
        return _store().get(r.get(key("supplier_updates", "email", rec["email_message_id"]))) or {}
    _store().put(rec["update_id"], {**rec, "status": "pending_review", "decided_by": None, "decided_at": None,
                                    "erp_writeback_ref": None, "erp_written_back_at": None, "erp_writeback_note": None})
    emit_event(None, event_type="supplier.update_received", entity_type="supplier_update", entity_id=rec["update_id"],
               payload={"supplier_id": rec["supplier_id"], "type": rec["update_type"], "po_number": rec["po_number"],
                        "new_eta": rec["new_eta"], "previous_eta": rec["previous_eta"]}, actor="agent:suppliers")
    return _store().get(rec["update_id"]) or {}


def _record_eta(u: dict[str, Any]) -> dict[str, Any]:
    """Redis stand-in for ``scm.fn_record_supplier_eta``: validate the PO, record the ETA, enqueue re-checks."""
    if not u.get("po_number") or not u.get("new_eta"):
        return {"ref": None, "note": "no_po_reference", "recheck": "material"}
    po = next((p for p in refstore.all_rows("purchase_orders") if str(p["po_id"]).upper() == str(u["po_number"]).upper()), None)
    if po is None:
        return {"ref": None, "note": "po_not_found", "recheck": "material"}
    if po.get("supplier_id") != u["supplier_id"]:
        raise AppError(ErrorCode.CONFLICT, "The purchase order belongs to a different supplier.",
                       details={"po_number": u["po_number"]})
    if str(po.get("status") or "").lower() in _CLOSED_PO:
        raise AppError(ErrorCode.INVALID_STATE, "The purchase order is closed; its ETA can no longer change.",
                       details={"po_number": u["po_number"]})
    store = get_doc_store("supplier_eta_updates")
    ref = f"ETA-{u['update_id']}"
    created = store.put(ref, {"eta_update_id": ref, "po_id": po["po_id"], "supplier_id": u["supplier_id"],
                              "new_eta": u["new_eta"], "previous_eta": u.get("previous_eta"),
                              "email_message_id": u.get("email_message_id"), "source": "supplier_update"}, nx=True)
    if not created:
        return {"ref": ref, "note": "duplicate", "recheck": "none"}
    for ln in refstore.all_rows("purchase_order_lines"):
        if ln["po_id"] == po["po_id"]:
            get_outbox().enqueue(event_type="supplier_delay", order_id=None, source="supplier",
                                 material_id=ln["material_id"], plant_id=ln.get("plant_id"),
                                 dedupe_key=f"supplier_delay:{ref}:{ln['material_id']}")
    return {"ref": ref, "note": "recorded", "recheck": "trigger"}


def decide(*, update_id: str, apply: bool, actor: str) -> dict[str, Any]:
    store = _store()
    with named_lock(f"supplier_update:{update_id}", wait_s=10):
        u = store.get(update_id)
        if not u:
            raise AppError(ErrorCode.NOT_FOUND, f"Supplier update '{update_id}' not found.")
        if u["status"] != "pending_review":
            raise AppError(ErrorCode.INVALID_STATE, f"Supplier update is '{u['status']}'.")
        status = "applied" if apply else "rejected"
        writeback: dict[str, Any] = {"ref": None, "note": None, "recheck": "none"}
        outbox = None
        if apply and u["update_type"] in ("eta_update", "delay"):
            writeback = _record_eta(u)
            if writeback["recheck"] == "material" and u.get("material_id"):
                outbox = get_outbox().enqueue(event_type="supplier_delay", order_id=None, source="supplier",
                                              material_id=u["material_id"], dedupe_key=f"supplier_delay:{update_id}")
        now = time.time()
        store.update(update_id, status=status, decided_by=actor, decided_at=now, erp_writeback_ref=writeback["ref"],
                     erp_written_back_at=now if writeback["ref"] else None, erp_writeback_note=writeback["note"])
    if writeback["ref"]:
        emit_event(None, event_type="supplier.eta_written_back", entity_type="supplier_update", entity_id=update_id,
                   payload={"po_number": u["po_number"], "new_eta": u["new_eta"], "previous_eta": u.get("previous_eta"),
                            "delay_event_id": writeback["ref"]}, actor=actor)
    return {"update_id": update_id, "status": status, "erp_writeback_ref": writeback["ref"],
            "erp_writeback_note": writeback["note"], "recheck": writeback["recheck"], "recheck_event_id": outbox}


def followup_rows(today: date, within_days: int) -> list[dict[str, Any]]:
    """Open PO lines promised in [today, today + within_days] with no receipt and no supplier confirmation in 7 days."""
    received = {g["po_line_id"] for g in refstore.all_rows("grn_lines")}
    cutoff = time.time() - 7 * 86400
    confirmed = {str(u.get("po_number") or "").upper() for u in _store().all()
                 if u.get("update_type") in ("confirmation", "eta_update", "delay") and float(u["created_at"]) > cutoff}
    pos = {p["po_id"]: p for p in refstore.all_rows("purchase_orders")}
    sups = {s["supplier_id"]: s for s in refstore.all_rows("suppliers")}
    end = today + timedelta(days=within_days)
    out = []
    for ln in refstore.all_rows("purchase_order_lines"):
        promised = ln.get("promised_date")
        po = pos.get(ln["po_id"])
        if not promised or po is None or not (today <= date.fromisoformat(str(promised)[:10]) <= end):
            continue
        if ln["po_line_id"] in received or str(po["po_id"]).upper() in confirmed:
            continue
        sup = sups.get(po.get("supplier_id")) or {}
        out.append({"po_id": po["po_id"], "supplier_id": po.get("supplier_id"), "supplier_name": sup.get("name"),
                    "email": sup.get("email"), "po_line_id": ln["po_line_id"], "material_id": ln["material_id"],
                    "promised_date": promised})
    return sorted(out, key=lambda r: str(r["promised_date"]))[:200]
