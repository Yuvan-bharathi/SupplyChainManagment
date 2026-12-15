"""Shared pytest configuration.

Legacy tests call the API without tokens, so the default test environment runs with AUTH_MODE=disabled
(APP_ENV=local). Platform/auth tests override these per-test with monkeypatch.
"""

import os

os.environ.setdefault("APP_ENV", "local")
os.environ.setdefault("AUTH_MODE", "disabled")


# Test modules verified to run without a database, LLM or network (CI runs `pytest -m offline`).
# Add a module here only after running it with DATABASE_URL pointing at an unreachable host.
OFFLINE_MODULES = {
    "test_platform.py",
    "test_api_v1.py",
    "test_agents_phase2.py",
    "test_agents_phase3.py",
    "test_allocation_verifier.py",
    "test_domo_llm.py",
    "test_downstream_unit.py",
    "test_documents_unit.py",
    "test_ui_views_unit.py",
    "test_allocation_fast_unit.py",
    "test_data_worker_state.py",
    "test_data_redis_idempotency.py",
    "test_data_redis_worker_state.py",
    "test_data_redis_agent_calls.py",
    "test_data_m360_seed.py",
    "test_data_redis_events_outbox.py",
    "test_data_redis_orders.py",
    "test_data_redis_runs_consumer.py",
    "test_data_inventory_hybrid.py",
    "test_manufacturing360_never_written.py",
    "test_data_planning_transport.py",
    "test_data_rfq.py",
    "test_hybrid_end_to_end.py",
    "test_hybrid_api.py",
    "test_data_ops_webhooks.py",
    "test_data_side_agents.py",
    "test_data_insights_intake.py",
    "test_data_stats_planner.py",
    "test_data_allocation.py",
    "test_data_intake_admin.py",
    "test_hybrid_jobs.py",
    "test_data_comms.py",
    "test_data_documents_decisions.py",
}


# Live modules that are unsafe on the shared database. They run only when ALLOW_DESTRUCTIVE_TESTS=1, which
# must be set ONLY for a disposable database (e.g. a Neon branch made for testing), never the live one.
# - test_event_driven, test_allocation_scenarios: setup/teardown DELETE whole allocation tables, wiping every
#   pending allocation decision.
# - test_orchestrator_and_ladder: drain_once() claims EVERY pending outbox event, so it also processes real
#   customer orders (with the AI off), and a second orchestrator on the same database steals its events.
DESTRUCTIVE_MODULES = {
    "test_event_driven.py",
    "test_allocation_scenarios.py",
    "test_orchestrator_and_ladder.py",
}


def pytest_collection_modifyitems(config, items):
    import pytest

    allow_destructive = os.getenv("ALLOW_DESTRUCTIVE_TESTS") == "1"
    guard = pytest.mark.skip(
        reason="Unsafe on the shared database (wipes allocation tables or processes real orders); set ALLOW_DESTRUCTIVE_TESTS=1 only against a disposable test database."
    )
    for item in items:
        if item.path.name in OFFLINE_MODULES:
            item.add_marker(pytest.mark.offline)
        else:
            item.add_marker(pytest.mark.live)
            if item.path.name in DESTRUCTIVE_MODULES and not allow_destructive:
                item.add_marker(guard)
