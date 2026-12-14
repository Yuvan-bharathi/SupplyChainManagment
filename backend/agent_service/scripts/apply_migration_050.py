"""Apply Migration 050 (production agent platform tables, domain events, webhooks, feedback, quotes...).

Usage:
    ADMIN_DATABASE_URL=postgresql://<owner>@.../supply_chain_management?sslmode=require \
        python scripts/apply_migration_050.py [--dry-run]

--dry-run executes the migration inside a transaction and rolls it back (validates SQL against live schema).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

EXPECTED_TABLES = [
    "api_idempotency", "domain_events", "webhook_subscriptions", "webhook_deliveries", "agent_feedback",
    "communication_drafts", "quotes", "order_change_requests", "risk_alerts", "supplier_updates",
    "simulation_runs", "copilot_queries", "customer_account_controls",
]


def apply_migration(dry_run: bool = False) -> None:
    admin_url = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    if not admin_url:
        raise RuntimeError("ADMIN_DATABASE_URL (or OWNER_DATABASE_URL) is required.")
    sql = (Path(__file__).resolve().parent.parent / "migrations" / "050_agent_platform.sql").read_text(encoding="utf-8")
    # The file carries its own BEGIN/COMMIT; strip them so we control commit vs. rollback here.
    body = sql.replace("\nBEGIN;\n", "\n").replace("\nCOMMIT;\n", "\n")
    with psycopg.connect(admin_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(body)
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema='scm' AND table_name = ANY(%s);",
                (EXPECTED_TABLES,),
            )
            found = sorted(r[0] for r in cur.fetchall())
            missing = sorted(set(EXPECTED_TABLES) - set(found))
            print("[OK] tables present:", found)
            if missing:
                raise RuntimeError(f"Missing tables after migration: {missing}")
        if dry_run:
            conn.rollback()
            print("[DRY-RUN] Migration 050 validated and rolled back.")
        else:
            conn.commit()
            print("[OK] Migration 050 committed.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    apply_migration(dry_run=ap.parse_args().dry_run)
