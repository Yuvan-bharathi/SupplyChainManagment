"""Redis order store: customer orders with embedded items, processed emails and enquiries.

Replaces ``public.customer_orders``, ``public.customer_order_items``, ``public.processed_emails`` and
``public.enquiries`` for the hybrid backend. The Postgres triggers of migration 030 that turned order writes into outbox
events are reproduced here in code (``_after_insert``, ``_after_update``, item-change rules) and enqueue on the Redis outbox:
- new email order with status 'extracted'            -> ``order_created:<code>``
- status needs_review -> approved/extracted           -> ``order_approved:<code>:<version>``
- active order's requested_date / total_amount change -> ``order_amended:<code>:<version>``
- item quantity/product/sku/date change, or a late item after a finished check -> ``order_amended:<code>:<version>``
Layout under REDIS_KEY_PREFIX: ``orders:seq``, ``orders:rec:<id>`` (header + ``items`` list), ``orders:code:<code>``,
``orders:email:<message_id>`` (the unique key), ``orders:all`` (zset by id); ``emails:<message_id>``;
``enquiries:seq|rec:<id>|email:<message_id>|all``.
Ids keep the old shape: integer ``id``, code ``SO-E00001``, items ``ITM-E0001-01``.
"""

from __future__ import annotations

import json
import re
import time
from datetime import UTC, datetime
from typing import Any

from src.data.redis_client import get_redis, key

ACTIVE = ("extracted", "approved", "confirmed", "promised")
_ITEM_WATCH = ("quantity", "product_id", "sku", "product", "expected_delivery_date")


def _now_text() -> str:
    return datetime.now(UTC).isoformat(sep=" ")


def order_code(rec: dict[str, Any]) -> str:
    """The order's code: stored ``order_id`` or the 'SO-E' + zero-padded id fallback the triggers used."""
    return rec.get("order_id") or f"SO-E{int(rec['id']):05d}"


def _version() -> str:
    return str(time.time_ns())


class RedisOrderStore:
    # ------------------------------------------------------------ low level
    def _load(self, order_id: int | str) -> dict[str, Any] | None:
        raw = get_redis().get(key("orders", "rec", order_id))
        return json.loads(raw) if raw else None

    def _save(self, rec: dict[str, Any]) -> None:
        get_redis().set(key("orders", "rec", rec["id"]), json.dumps(rec, default=str))

    def _enqueue(self, event_type: str, rec: dict[str, Any], dedupe_key: str) -> None:
        from src.data.factory import get_outbox

        get_outbox().enqueue(
            event_type=event_type, order_id=order_code(rec), source="intake", plant_id=rec.get("plant_id"),
            dedupe_key=dedupe_key,
        )

    # ------------------------------------------------------------ trigger equivalents
    def _after_insert(self, rec: dict[str, Any]) -> None:
        if rec.get("email_message_id") and rec.get("status") == "extracted":
            code = order_code(rec)
            self._enqueue("order_created", rec, f"order_created:{code}")

    def _after_update(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        if not new.get("email_message_id"):
            return
        code = order_code(new)
        if (old.get("status") or "") == "needs_review" and new.get("status") in ("approved", "extracted"):
            self._enqueue("order_approved", new, f"order_approved:{code}:{_version()}")
            return
        if (
            (old.get("status") or "") in ACTIVE
            and new.get("status") in ACTIVE
            and (new.get("requested_date") != old.get("requested_date") or new.get("total_amount") != old.get("total_amount"))
        ):
            self._enqueue("order_amended", new, f"order_amended:{code}:{_version()}")

    # ------------------------------------------------------------ processed emails
    def email_processed(self, message_id: str) -> bool:
        return bool(message_id) and get_redis().exists(key("emails", message_id.strip())) == 1

    def record_email(self, message_id: str, sender: str | None, subject: str | None, received_at: str | None,
                     classification: str) -> None:
        r, k = get_redis(), key("emails", message_id.strip())
        raw = r.get(k)
        rec = json.loads(raw) if raw else {"message_id": message_id.strip(), "sender": sender, "subject": subject,
                                           "received_at": received_at, "processed_at": _now_text()}
        rec["classification"] = classification  # ON CONFLICT ... SET classification only
        r.set(k, json.dumps(rec, default=str))

    def list_emails(self) -> list[dict[str, Any]]:
        """Every processed email record (newest first by processed time)."""
        r = get_redis()
        keys = sorted(r.scan_iter(match=key("emails", "*")))
        rows = [json.loads(x) for x in (r.mget(keys) if keys else []) if x]
        return sorted(rows, key=lambda e: str(e.get("processed_at")), reverse=True)

    def get_email(self, message_id: str) -> dict[str, Any] | None:
        raw = get_redis().get(key("emails", message_id.strip()))
        return json.loads(raw) if raw else None

    # ------------------------------------------------------------ orders
    def find_existing_order(self, client_name: str, po_number: str) -> dict[str, Any] | None:
        want_client, want_po = client_name.strip().lower(), po_number.strip().lower()
        for rec in self.list_orders():
            if (rec.get("client_name") or "").lower() != want_client:
                continue
            if want_po in ((rec.get("customer_po_no") or "").lower(), (rec.get("po_number") or "").lower()):
                return {"id": rec["id"], "client_name": rec.get("client_name"),
                        "po_number": rec.get("po_number") or rec.get("customer_po_no"), "status": rec.get("status"),
                        "confidence": rec.get("confidence"), "created_at": rec.get("created_at")}
        return None

    def save_order(self, header: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
        """Insert the order with its items, or update the header when the email was already saved (upsert on email id)."""
        r = get_redis()
        email = header["email_message_id"]
        existing = r.get(key("orders", "email", email))
        if existing:
            return self._update_on_conflict(int(existing), header)
        oid = int(r.incr(key("orders", "seq")))
        if not r.set(key("orders", "email", email), oid, nx=True):  # lost a race: behave as the conflict path
            return self._update_on_conflict(int(r.get(key("orders", "email", email))), header)
        code = f"SO-E{oid:05d}"
        now = _now_text()
        rec = {**header, "id": oid, "order_id": code, "plant_id": header.get("plant_id"), "created_at": now,
               "updated_at": now,
               "items": [self._new_item(oid, code, idx, it, now) for idx, it in enumerate(items, start=1)]}
        pipe = r.pipeline()
        pipe.set(key("orders", "rec", oid), json.dumps(rec, default=str))
        pipe.set(key("orders", "code", code), oid)
        pipe.zadd(key("orders", "all"), {str(oid): oid})
        pipe.execute()
        self._after_insert(rec)
        return {"id": oid, "order_id": code, "created": True}

    @staticmethod
    def _new_item(oid: int, code: str, idx: int, it: dict[str, Any], now: str) -> dict[str, Any]:
        return {"item_id": f"ITM-E{oid:04d}-{idx:02d}", "order_id": code, "order_fk_id": oid,
                "product_id": it.get("sku") or "PRD-EMAIL", "sku": it.get("sku"), "product": it.get("product"),
                "quantity": it.get("quantity"), "unit_price": it.get("unit_price"), "line_total": it.get("line_total"),
                "expected_delivery_date": it.get("expected_delivery_date"), "created_at": now, "updated_at": now}

    def _update_on_conflict(self, oid: int, header: dict[str, Any]) -> dict[str, Any]:
        old = self._load(oid)
        assert old is not None
        new = dict(old)
        new.update(status=header.get("status"), confidence=header.get("confidence"),
                   raw_extraction=header.get("raw_extraction"),
                   customer_id=old.get("customer_id") or header.get("customer_id"),
                   requested_date=header.get("requested_date") or old.get("requested_date"))
        self._save(new)
        self._after_update(old, new)
        return {"id": oid, "order_id": order_code(new), "created": False}

    def get(self, ref: int | str) -> dict[str, Any] | None:
        """Order by integer id or by code (e.g. SO-E00001)."""
        if isinstance(ref, int) or str(ref).isdigit():
            return self._load(int(ref))
        oid = get_redis().get(key("orders", "code", ref))
        return self._load(int(oid)) if oid else None

    def find_by_ref(self, ref: str) -> dict[str, Any] | None:
        """Newest order whose code, customer PO number or integer id equals ``ref`` (the old ``WHERE order_id = x OR
        customer_po_no = x OR id::text = x ORDER BY id DESC LIMIT 1``)."""
        ref = str(ref).strip()
        hits = [r for r in self.list_orders()
                if ref in (order_code(r), r.get("customer_po_no"), str(r["id"]))]
        return max(hits, key=lambda r: int(r["id"])) if hits else None

    def list_orders(self) -> list[dict[str, Any]]:
        r = get_redis()
        ids = r.zrange(key("orders", "all"), 0, -1)
        return [json.loads(x) for x in (r.mget([key("orders", "rec", i) for i in ids]) if ids else []) if x]

    def items(self, ref: int | str) -> list[dict[str, Any]]:
        rec = self.get(ref)
        return list(rec.get("items") or []) if rec else []

    def update(self, ref: int | str, changes: dict[str, Any]) -> dict[str, Any] | None:
        """Update header fields; fires the same outbox events the UPDATE trigger did."""
        old = self.get(ref)
        if old is None:
            return None
        new = {**old, **changes, "updated_at": _now_text()}
        self._save(new)
        self._after_update(old, new)
        return new

    def update_item(self, ref: int | str, item_id: str, changes: dict[str, Any]) -> bool:
        rec = self.get(ref)
        if rec is None:
            return False
        for it in rec["items"]:
            if it["item_id"] == item_id:
                changed = any(changes.get(f, it.get(f)) != it.get(f) for f in _ITEM_WATCH)
                it.update(changes, updated_at=_now_text())
                self._save(rec)
                if changed and rec.get("email_message_id") and rec.get("status") in ACTIVE:
                    code = order_code(rec)
                    self._enqueue("order_amended", rec, f"order_amended:{code}:{_version()}:itm:{item_id}")
                return True
        return False

    def add_item(self, ref: int | str, item: dict[str, Any]) -> dict[str, Any] | None:
        """Late item addition; emits order_amended only once the initial check finished (trigger rule)."""
        from src.data.factory import get_outbox

        rec = self.get(ref)
        if rec is None:
            return None
        code = order_code(rec)
        new_item = self._new_item(int(rec["id"]), code, len(rec["items"]) + 1, item, _now_text())
        rec["items"].append(new_item)
        self._save(rec)
        if rec.get("email_message_id") and rec.get("status") in ACTIVE and any(
            e["event_type"] in ("order_created", "order_approved") and e["status"] == "done"
            for e in get_outbox().for_order(code)
        ):
            self._enqueue("order_amended", rec, f"order_amended:{code}:ins:{new_item['item_id']}:{_version()}")
        return new_item

    # ------------------------------------------------------------ enquiries
    def save_enquiry(self, email_message_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        r = get_redis()
        existing = r.get(key("enquiries", "email", email_message_id))
        if existing:
            eid = int(existing)
            rec = json.loads(r.get(key("enquiries", "rec", eid)))
            for f in ("client_name", "contact_email", "contact_phone", "enquiry_type", "product", "quantity",
                      "target_price", "currency", "expected_delivery_date", "message_summary", "missing_information",
                      "confidence", "raw_extraction"):
                rec[f] = fields.get(f)
        else:
            eid = int(r.incr(key("enquiries", "seq")))
            r.set(key("enquiries", "email", email_message_id), eid)
            rec = {"id": eid, "email_message_id": email_message_id, "created_at": _now_text(), **fields}
            r.zadd(key("enquiries", "all"), {str(eid): eid})
        r.set(key("enquiries", "rec", eid), json.dumps(rec, default=str))
        return {"enquiry_id": eid, "status": rec.get("status"), "confidence": rec.get("confidence")}

    def get_enquiry(self, enquiry_id: int) -> dict[str, Any] | None:
        raw = get_redis().get(key("enquiries", "rec", int(enquiry_id)))
        return json.loads(raw) if raw else None

    def list_enquiries(self) -> list[dict[str, Any]]:
        r = get_redis()
        ids = r.zrange(key("enquiries", "all"), 0, -1)
        return [json.loads(x) for x in (r.mget([key("enquiries", "rec", i) for i in ids]) if ids else []) if x]

    def find_open_enquiry(self, contact_email: str, product: str | None = None) -> dict[str, Any] | None:
        email = contact_email.strip().lower()
        kw = product.strip()[:20].lower() if product and product.strip() else None
        for rec in reversed(self.list_enquiries()):  # newest first
            if (rec.get("contact_email") or "").lower() != email or rec.get("status") not in ("new", "quoted"):
                continue
            if kw is None or rec.get("product") is None or kw in str(rec["product"]).lower():
                return rec
        return None

    def set_enquiry_status(self, enquiry_id: int, status: str, *, only_from: tuple[str, ...] | None = None) -> bool:
        rec = self.get_enquiry(enquiry_id)
        if not rec or (only_from is not None and rec.get("status") not in only_from):
            return False
        rec["status"] = status
        get_redis().set(key("enquiries", "rec", int(enquiry_id)), json.dumps(rec, default=str))
        return True

    def link_enquiry(self, enquiry_id: int, order_id: int) -> None:
        rec = self.get_enquiry(enquiry_id)
        if rec:
            rec.update(status="converted_to_order", converted_order_id=order_id)
            get_redis().set(key("enquiries", "rec", int(enquiry_id)), json.dumps(rec, default=str))


_EMAIL_RE = re.compile(r"[\w\.-]+@[\w\.-]+")


def sender_email(sender: str) -> str:
    m = _EMAIL_RE.search(sender)
    return (m.group(0) if m else sender).lower()
