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
}


def pytest_collection_modifyitems(config, items):
    import pytest

    for item in items:
        if item.path.name in OFFLINE_MODULES:
            item.add_marker(pytest.mark.offline)
        else:
            item.add_marker(pytest.mark.live)
