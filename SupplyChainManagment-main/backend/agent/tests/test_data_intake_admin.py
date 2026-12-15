"""Product alias mapping (with re-run of the waiting orders) and the order_created backfill on the hybrid backend."""

from __future__ import annotations

import pytest
from hybrid_world import build_world, item, save_order, tear_down_world

from src.data import factory
from src.data.redis_client import get_redis, key
from src.main import backfill_intake_events, map_product_alias_and_requeue
from src.orchestrator import consumer
from src.orchestrator.date_proposal import get_latest_order_date_proposal


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield
    tear_down_world()


def test_mapping_an_unknown_product_resolves_the_queue_and_reruns_the_order(world):
    oid = save_order("<map@x>", [item("ACME-WIDGET-7", 50, "Acme widget seven")])
    consumer.drain_once(no_llm=True)
    assert factory.get_run_store().latest_for_order(oid)["state"] == "needs_planner_attention"
    with pytest.raises(ValueError):
        map_product_alias_and_requeue(product_id="NOPE", sku="ACME-WIDGET-7")
    res = map_product_alias_and_requeue(product_id="PRD-A01", sku="ACME-WIDGET-7", resolved_by="planner")
    assert res["resolved_items_count"] == 1 and res["requeued_orders"] == [oid]
    assert factory.get_inventory_store().unmapped_open() == []
    assert [o["status"] for o in consumer.drain_once(no_llm=True)] == ["done"]
    prop = get_latest_order_date_proposal(oid)
    assert prop["status"] == "ready_for_review" and prop["lots"][0]["product_id"] == "PRD-A01"


def test_backfill_queues_only_orders_never_checked(world):
    done = save_order("<bf1@x>", [item("SKU-001", 10)])
    consumer.drain_once(no_llm=True)
    late = save_order("<bf2@x>", [item("SKU-001", 10)])
    # simulate an order saved while event creation was off: drop its queued order_created event entirely
    r = get_redis()
    for ev in factory.get_outbox().for_order(late):
        r.zrem(key("outbox", "pending"), str(ev["event_id"]))
        r.delete(key("outbox", "dedupe", ev["dedupe_key"]))
    assert consumer.drain_once(no_llm=True) == []
    rows = backfill_intake_events(dry_run=True)
    assert [r["order_id"] for r in rows] == [late] and done not in [r["order_id"] for r in rows]
    assert backfill_intake_events(dry_run=False)[0]["order_id"] == late
    assert [o["order_id"] for o in consumer.drain_once(no_llm=True)] == [late]
    assert backfill_intake_events(dry_run=True) == []  # checked now
