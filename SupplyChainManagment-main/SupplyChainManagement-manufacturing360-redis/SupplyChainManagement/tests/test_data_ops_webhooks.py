"""Ops metrics, dead-letter recovery and outbound webhooks on the hybrid backend (Redis). No database, no network."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from hybrid_world import build_world, tear_down_world

from src.data import factory
from src.platform import idempotency, webhooks


@pytest.fixture
def client(monkeypatch):
    build_world(monkeypatch)
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "s" * 32)
    monkeypatch.setenv("WEBHOOK_MAX_ATTEMPTS", "2")
    idempotency.set_store(idempotency.InMemoryIdempotencyStore())
    from src.api import app

    yield TestClient(app, raise_server_exceptions=True)
    idempotency.set_store(None)
    tear_down_world()


def _failed_event() -> int:
    ob = factory.get_outbox()
    eid = ob.enqueue(event_type="order_created", order_id="SO-X", dedupe_key="dlq-test")
    ev = ob.claim_next(60)
    assert ev and ev["event_id"] == eid
    assert ob.fail(ev, "boom", max_attempts=1) == "failed"
    return int(eid)


def test_metrics_report_outbox_runs_and_agents(client):
    _failed_event()
    body = client.get("/api/v1/ops/metrics").json()["data"]
    assert body["outbox"]["failed"] == 1 and body["stuck_runs"] == 0
    assert body["webhooks"] == {"backlog": 0, "dead": 0} and body["orders"]["orders"] == 0


def test_dead_letter_list_retry_and_skip(client):
    eid = _failed_event()
    rows = client.get("/api/v1/ops/dead-letter").json()["data"]
    assert [r["event_id"] for r in rows] == [eid] and rows[0]["last_error"] == "boom"
    r = client.post(f"/api/v1/ops/dead-letter/order-events/{eid}", json={"action": "retry", "reason": "fixed it"})
    assert r.status_code == 200, r.text
    assert factory.get_outbox().get(eid)["status"] == "pending"
    again = client.post(f"/api/v1/ops/dead-letter/order-events/{eid}", json={"action": "skip", "reason": "nope"})
    assert again.status_code == 409 or again.json()["error"]["code"] == "INVALID_STATE"
    assert "ops.dead_letter_retry" in [e["event_type"] for e in factory.get_domain_events().scan(limit=50)]


def test_webhook_subscription_delivery_and_dead_letter(client):
    factory.get_domain_events().emit(event_type="order.received", entity_type="order", entity_id="OLD")  # before subscribing
    r = client.post("/api/v1/webhooks", json={"name": "erp hook", "target_url": "https://erp.example/hook",
                                              "event_types": ["order.*"]})
    sub_id = r.json()["data"]["subscription_id"]
    assert [s["subscription_id"] for s in client.get("/api/v1/webhooks").json()["data"]] == [sub_id]
    ev = factory.get_domain_events()
    ev.emit(event_type="order.received", entity_type="order", entity_id="SO-1", order_id="SO-1")
    ev.emit(event_type="date.proposed", entity_type="date_proposal", entity_id="DP-1", order_id="SO-1")  # not matched

    seen: list[httpx.Request] = []
    ok = httpx.Client(transport=httpx.MockTransport(lambda req: seen.append(req) or httpx.Response(200)))
    assert webhooks.enqueue_new_deliveries() == 1
    assert webhooks.deliver_due(client=ok) == {"delivered": 1, "failed": 0, "skipped": 0}
    assert seen[0].headers["X-SCM-Event"] == "order.received"
    assert webhooks.verify_signature("s" * 32, seen[0].headers["X-SCM-Timestamp"], seen[0].content,
                                     seen[0].headers["X-SCM-Signature"])
    assert webhooks.enqueue_new_deliveries() == 0  # cursor advanced, nothing new

    # a receiver that keeps failing: retried with backoff, then dead after WEBHOOK_MAX_ATTEMPTS
    ev.emit(event_type="order.confirmed", entity_type="order", entity_id="SO-1", order_id="SO-1")
    bad = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(500, text="down")))
    webhooks.enqueue_new_deliveries()
    assert webhooks.deliver_due(client=bad)["failed"] == 1
    assert webhooks.deliver_due(client=bad)["failed"] == 0  # backing off
    from src.data import webhooks_hybrid
    from src.data.redis_client import get_redis, key

    get_redis().zadd(key("webhook", "dlv", "due"), {"2": 0})  # make the retry due now
    assert webhooks.deliver_due(client=bad)["failed"] == 1
    dead = client.get("/api/v1/ops/dead-letter", params={"kind": "webhooks"}).json()["data"]
    assert [(d["delivery_id"], d["event_type"], d["attempts"]) for d in dead] == [(2, "order.confirmed", 2)]
    assert client.post("/api/v1/ops/dead-letter/webhooks/2/retry").status_code == 200
    assert webhooks_hybrid.get_delivery(2)["status"] == "pending"
    assert webhooks.deliver_due(client=ok)["delivered"] == 1

    assert client.delete(f"/api/v1/webhooks/{sub_id}").status_code == 200
    assert client.get("/api/v1/webhooks").json()["data"][0]["is_active"] is False
