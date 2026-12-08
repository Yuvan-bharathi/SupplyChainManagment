"""Fail-closed DB and tenant guard for SupplyChainManagement tests and demo scripts."""

from __future__ import annotations

import os


def require_isolated_test_db() -> tuple[str, str]:
    """Return (test_database_url, test_tenant_id) or raise RuntimeError.

    Refuses production/Neon DSNs and refuses NULL/empty TEST_TENANT_ID.
    """
    dsn = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError(
            "TEST_DATABASE_URL is required for tests/demos; refusing to fall back to DATABASE_URL."
        )
    lowered = dsn.lower()
    if "neon.tech" in lowered or (
        "sslmode=require" in lowered and "localhost" not in lowered and "127.0.0.1" not in lowered
    ):
        raise RuntimeError(
            "Refusing to run test/demo script against a Neon or remote production database."
        )

    tenant_id = os.environ.get("TEST_TENANT_ID", "").strip()
    if not tenant_id:
        raise RuntimeError(
            "Explicit TEST_TENANT_ID is required for tests/demos; NULL tenant_id is forbidden."
        )
    return dsn, tenant_id
