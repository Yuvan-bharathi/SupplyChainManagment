"""Apply Migrations 030 (outbox/triggers) and 031 (inventory_stock trigger) with least-privilege grants."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings

ROLE_NAME = "inventory_agent_service"


def apply_migration(include_stock_trigger: bool = True) -> None:
    """Apply 030_event_outbox.sql (and optionally 031_stock_status_trigger.sql) as neondb_owner."""
    settings = get_settings()
    host_part = settings.database_url.split("@")[1].split("/")[0]
    admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"

    mig_dir = Path(__file__).resolve().parent.parent / "migrations"
    sql_030 = (mig_dir / "030_event_outbox.sql").read_text(encoding="utf-8")
    sql_031 = (mig_dir / "031_stock_status_trigger.sql").read_text(encoding="utf-8") if include_stock_trigger else ""

    print("1. Applying migrations/030_event_outbox.sql as neondb_owner...")
    with psycopg.connect(admin_url) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(sql_030)
        if include_stock_trigger and sql_031:
            print("2. Applying migrations/031_stock_status_trigger.sql as neondb_owner...")
            cur.execute(sql_031)

        # Grant least-privilege permissions on outbox, heartbeats, and check_runs latency columns
        cur.execute(sql.SQL("GRANT SELECT, UPDATE ON TABLE scm.order_events TO {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE ON TABLE scm.service_heartbeats TO {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(sql.SQL("GRANT SELECT ON TABLE public.customer_orders, public.customer_order_items TO {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(
            sql.SQL(
                "GRANT UPDATE (duration_ms, plant_id, plant_source, order_to_check_ms) ON scm.inventory_check_runs TO {}"
            ).format(sql.Identifier(ROLE_NAME))
        )
        cur.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(sql.SQL("REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA scm FROM {}").format(sql.Identifier(ROLE_NAME)))
        cur.execute(sql.SQL("REVOKE ALL ON FUNCTION scm.fn_enqueue_order_event(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT) FROM PUBLIC"))

    print("3. Verifying permissions as inventory_agent_service...")
    with psycopg.connect(settings.effective_inventory_db_url) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM scm.order_events;")
        ev_cnt = (cur.fetchone() or (0,))[0]
        print(f"   [OK] SELECT scm.order_events -> {ev_cnt} rows")
        cur.execute("SELECT COUNT(*) FROM scm.service_heartbeats;")
        hb_cnt = (cur.fetchone() or (0,))[0]
        print(f"   [OK] SELECT scm.service_heartbeats -> {hb_cnt} rows")


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply migration 030 (and optional 031)")
    parser.add_argument("--skip-stock-trigger", action="store_true", help="Skip 031_stock_status_trigger.sql")
    args = parser.parse_args()
    apply_migration(include_stock_trigger=not args.skip_stock_trigger)


if __name__ == "__main__":
    main()
