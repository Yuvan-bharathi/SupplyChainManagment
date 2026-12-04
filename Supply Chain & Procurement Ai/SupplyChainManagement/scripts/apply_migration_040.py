"""Apply Migration 040 (downstream RFQ, Planning, Transport, and Order Date Proposals) with least-privilege grants."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

ROLE_NAME = "inventory_agent_service"


def _require_admin_url() -> str:
    url = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    if not url:
        raise RuntimeError(
            "ADMIN_DATABASE_URL (or OWNER_DATABASE_URL) environment variable is required to run DDL migrations."
        )
    return url


def apply_migration() -> None:
    """Apply migrations/040_downstream_agents.sql as neondb_owner."""
    admin_url = _require_admin_url()
    settings = get_settings()
    mig_path = Path(__file__).resolve().parent.parent / "migrations" / "040_downstream_agents.sql"
    sql_040 = mig_path.read_text(encoding="utf-8")

    print("1. Applying migrations/040_downstream_agents.sql...")
    with psycopg.connect(admin_url) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(sql_040)

        readonly_views = [
            "supplier_scorecards",
            "supplier_risk_assessments",
            "supplier_quotes",
            "rfqs",
            "rfq_suppliers",
            "award_decisions",
            "goods_receipt_notes",
            "grn_lines",
            "shipments",
            "carriers",
            "tracking_events",
            "proof_of_delivery",
            "capacity_calendar",
            "work_centers",
            "currencies",
            "date_parameters",
        ]
        for vname in readonly_views:
            cur.execute(
                sql.SQL("GRANT SELECT ON TABLE scm.{} TO {}").format(
                    sql.Identifier(vname), sql.Identifier(ROLE_NAME)
                )
            )

        rw_tables = [
            "supplier_lead_time_stats",
            "transport_stats",
            "rfq_recommendations",
            "planning_results",
            "planning_tentative_load",
            "transport_plans",
            "order_date_proposals",
        ]
        for tname in rw_tables:
            cur.execute(
                sql.SQL("GRANT SELECT, INSERT, UPDATE ON TABLE scm.{} TO {}").format(
                    sql.Identifier(tname), sql.Identifier(ROLE_NAME)
                )
            )

        cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(sql.SQL("REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA scm FROM {}").format(sql.Identifier(ROLE_NAME)))

    print("2. Verifying permissions as inventory_agent_service...")
    with psycopg.connect(settings.effective_inventory_db_url) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM scm.date_parameters),
              (SELECT COUNT(*) FROM scm.supplier_quotes),
              (SELECT COUNT(*) FROM scm.goods_receipt_notes),
              (SELECT COUNT(*) FROM scm.shipments),
              (SELECT COUNT(*) FROM scm.proof_of_delivery),
              (SELECT COUNT(*) FROM scm.capacity_calendar),
              (SELECT COUNT(*) FROM scm.work_centers),
              (SELECT COUNT(*) FROM scm.order_date_proposals)
            """
        )
        print(f"   [OK] counts (params,quotes,grn,shipments,pod,cap_cal,wc,date_props) = {cur.fetchone()}")


if __name__ == "__main__":
    apply_migration()
