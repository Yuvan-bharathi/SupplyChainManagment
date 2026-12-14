"""Every scheduled job runs on the hybrid backend without touching a database (the test database URL is unreachable)."""

from __future__ import annotations

import pytest
from hybrid_world import build_world, item, save_order, tear_down_world

from src.agent.allocation_agent import run_allocation_scan_and_propose
from src.agents.rfq.lead_time_model import refresh_supplier_lead_time_stats
from src.agents.transport.stats_model import refresh_transport_stats
from src.orchestrator import consumer
from src.services.allocation_approval import expire_stale_proposals
from src.services.reservation_cleaner import release_expired_reservations
from src.workers import job_table, run_job


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "s" * 32)
    save_order("<job@x>", [item("SKU-001", 6000)], customer_id="CUS-0001")
    consumer.drain_once(no_llm=True)
    yield
    tear_down_world()


def test_agent_jobs_run_cleanly(world):
    for name in job_table():
        out = run_job(name)
        assert out["status"] == "ok", out


def test_service_jobs_run_cleanly(world):
    assert release_expired_reservations() == {"fg_released": 0, "raw_released": 0}
    assert expire_stale_proposals(no_llm=True) == 0
    assert refresh_supplier_lead_time_stats() > 0
    assert refresh_transport_stats() > 0
    assert isinstance(run_allocation_scan_and_propose(plant_id="PLT-001", no_llm=True), list)
