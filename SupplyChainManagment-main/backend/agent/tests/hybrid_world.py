"""Shared fixture helpers for the hybrid (Redis + manufacturing360 snapshot) tests."""

from __future__ import annotations

from datetime import date
from typing import Any

import fakeredis
from test_data_m360_seed import make_raw

from src.data import factory, m360, redis_client, refstore, seed

AS_OF = date(2026, 12, 10)


def build_world(monkeypatch: Any, default_plant: str = "PLT-001") -> None:
    """Fresh fakeredis with manufacturing360-shaped reference data and the synthetic seed; hybrid backend on."""
    monkeypatch.setenv("DATA_BACKEND", "hybrid")
    monkeypatch.setenv("DEFAULT_PLANT_ID", default_plant)
    # tests never call outside services: blank any LLM credentials that a developer's .env may contain
    monkeypatch.setenv("DOMO_DEVELOPER_TOKEN", "")
    monkeypatch.setenv("DOMO_INSTANCE", "")
    redis_client.set_redis(fakeredis.FakeRedis(decode_responses=True))
    factory.reset_data_singletons()
    factory.set_worker_state_repo(None)
    m360.store_reference(m360.build_reference(make_raw(), AS_OF))
    seed.store_seed(seed.build_seed({n: refstore.all_rows(n) for n in seed.REQUIRED}, AS_OF, 360))


def tear_down_world() -> None:
    factory.reset_data_singletons()
    factory.set_worker_state_repo(None)
    redis_client.set_redis(None)


def save_order(msg: str, items: list[dict[str, Any]], plant_id: str | None = "PLT-001", **hdr: Any) -> str:
    factory.get_order_store().record_email(msg, "Buyer <buyer@acme.example>", "Purchase order", None, "order")
    res = factory.get_order_store().save_order(
        {"email_message_id": msg, "client_name": "Acme Pvt Ltd", "po_number": msg, "customer_po_no": msg,
         "currency": "INR", "total_amount": 1000.0, "status": "extracted", "confidence": 0.9,
         "requested_date": "2027-02-15", "raw_extraction": {}, "customer_id": None, "plant_id": plant_id, **hdr}, items)
    return str(res["order_id"])


def item(sku: str, qty: int, product: str = "Widget", when: str = "2027-02-15") -> dict[str, Any]:
    return {"sku": sku, "product": product, "quantity": qty, "unit_price": 10.0, "line_total": 10.0 * qty,
            "expected_delivery_date": when}
