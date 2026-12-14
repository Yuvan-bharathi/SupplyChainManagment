"""Apply Migration 041 (resilience idempotency indexes + OVERBUY_WARN_RATIO)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def apply_migration() -> None:
    admin_url = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    if not admin_url:
        raise RuntimeError("ADMIN_DATABASE_URL (or OWNER_DATABASE_URL) is required.")
    sql_041 = (Path(__file__).resolve().parent.parent / "migrations" / "041_hardening_resilience_and_overbuy.sql").read_text(encoding="utf-8")
    with psycopg.connect(admin_url) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(sql_041)
        cur.execute("SELECT param_key, value_text FROM scm.date_parameters WHERE param_key = 'OVERBUY_WARN_RATIO';")
        print("[OK] OVERBUY_WARN_RATIO:", cur.fetchone())
        cur.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'scm' AND indexname IN ('uq_scm_agent_calls_idemp', 'uq_scm_plan_tentative_load_idemp', 'uq_scm_order_date_proposals_active_run') ORDER BY 1;"
        )
        print("[OK] Unique indexes:", [r[0] for r in cur.fetchall()])


if __name__ == "__main__":
    apply_migration()
