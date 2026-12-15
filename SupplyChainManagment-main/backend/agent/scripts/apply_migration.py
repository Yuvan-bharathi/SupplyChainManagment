"""Apply one migration file with verification (and optional dry-run).

Usage:
    ADMIN_DATABASE_URL=postgresql://<owner>@... python scripts/apply_migration.py 051_eta_writeback_and_routings.sql --dry-run
    ADMIN_DATABASE_URL=postgresql://<owner>@... python scripts/apply_migration.py 051_eta_writeback_and_routings.sql

--dry-run runs the migration inside a transaction, verifies the expected objects, then rolls back.
Run migrations in numeric order; each file is idempotent.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"

# Objects each migration must leave behind (checked with to_regclass / to_regprocedure).
EXPECTED: dict[str, list[str]] = {
    "050_agent_platform.sql": [
        "scm.api_idempotency", "scm.domain_events", "scm.webhook_subscriptions", "scm.webhook_deliveries",
        "scm.agent_feedback", "scm.communication_drafts", "scm.quotes", "scm.order_change_requests",
        "scm.risk_alerts", "scm.supplier_updates", "scm.simulation_runs", "scm.copilot_queries",
        "scm.customer_account_controls",
    ],
    "051_eta_writeback_and_routings.sql": [
        "scm.product_routings",
        "fn:scm.fn_record_supplier_eta(text,text,date,text)",
    ],
    "052_document_agent.sql": ["scm.documents"],
}


def _exists(cur: psycopg.Cursor, obj: str) -> bool:
    if obj.startswith("fn:"):
        cur.execute("SELECT to_regprocedure(%s);", (obj[3:],))
    else:
        cur.execute("SELECT to_regclass(%s);", (obj,))
    return (cur.fetchone() or [None])[0] is not None


def _load_dotenv() -> None:
    """Let ADMIN_DATABASE_URL live in the git-ignored .env instead of the shell history."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


def apply(name: str, dry_run: bool) -> None:
    _load_dotenv()
    admin_url = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    if not admin_url:
        raise SystemExit("ADMIN_DATABASE_URL (or OWNER_DATABASE_URL) is required.")
    path = MIGRATIONS / name
    if not path.is_file():
        raise SystemExit(f"No such migration: {path}")
    # Files carry their own BEGIN/COMMIT; strip them so this script controls commit vs rollback.
    body = path.read_text(encoding="utf-8").replace("\nBEGIN;\n", "\n").replace("\nCOMMIT;\n", "\n")
    with psycopg.connect(admin_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(body)
            missing = [o for o in EXPECTED.get(name, []) if not _exists(cur, o)]
            if missing:
                conn.rollback()
                raise SystemExit(f"[FAIL] {name}: missing after apply: {missing} (rolled back)")
            print(f"[OK] {name}: verified {len(EXPECTED.get(name, []))} expected object(s)")
        if dry_run:
            conn.rollback()
            print(f"[DRY-RUN] {name} validated and rolled back; nothing changed.")
        else:
            conn.commit()
            print(f"[OK] {name} committed.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("migration", help="File name inside migrations/, e.g. 051_eta_writeback_and_routings.sql")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    apply(a.migration, a.dry_run)
