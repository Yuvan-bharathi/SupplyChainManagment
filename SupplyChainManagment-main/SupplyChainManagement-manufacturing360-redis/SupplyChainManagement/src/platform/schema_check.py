"""Fail-fast check that required DB migrations are applied before services start."""

from __future__ import annotations

from src.logging_setup import setup_logger

logger = setup_logger("schema_check")

REQUIRED_OBJECTS: dict[str, str] = {
    # object -> migration that creates it
    "scm.domain_events": "050_agent_platform.sql",
    "scm.api_idempotency": "050_agent_platform.sql",
    "scm.agent_feedback": "050_agent_platform.sql",
    "scm.product_routings": "051_eta_writeback_and_routings.sql",
    "scm.documents": "052_document_agent.sql",
}
REQUIRED_COLUMNS: dict[tuple[str, str], str] = {
    ("agent_calls", "policy_version"): "050_agent_platform.sql",
    ("supplier_updates", "erp_writeback_ref"): "051_eta_writeback_and_routings.sql",
}


def missing_migrations() -> list[str]:
    """Return human-readable descriptions of missing schema objects (empty when up to date)."""
    from src.platform.db import connection

    missing: list[str] = []
    with connection() as conn, conn.cursor() as cur:
        for obj, mig in REQUIRED_OBJECTS.items():
            cur.execute("SELECT to_regclass(%s);", (obj,))
            if (cur.fetchone() or [None])[0] is None:
                missing.append(f"{obj} (apply migrations/{mig})")
        for (table, column), mig in REQUIRED_COLUMNS.items():
            cur.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema='scm' AND table_name=%s AND column_name=%s;",
                (table, column),
            )
            if cur.fetchone() is None:
                missing.append(f"scm.{table}.{column} (apply migrations/{mig})")
    return missing


def assert_schema_current() -> None:
    missing = missing_migrations()
    if missing:
        msg = "Database schema is behind the code. Missing: " + "; ".join(missing)
        logger.error(msg)
        raise RuntimeError(msg)
