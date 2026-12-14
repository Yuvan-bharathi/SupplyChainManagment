"""Test reservation cleaner releases expired reservations and restores stock counters."""

import uuid
from datetime import datetime, timezone, timedelta
import psycopg
from psycopg.rows import dict_row

from src.config import get_settings
from src.services.reservation_cleaner import release_expired_reservations

settings = get_settings()


def test_cleaner_releases_expired_fg_and_rm_reservations():
    now_utc = datetime.now(timezone.utc)
    expired_time = now_utc - timedelta(days=2)
    valid_time = now_utc + timedelta(days=5)

    test_id = uuid.uuid4().hex[:8]
    fg_res_id = f"RES-FG-TEST-{test_id}"
    rm_res_id = f"RES-RM-TEST-{test_id}"

    with psycopg.connect(settings.effective_inventory_db_url) as conn:
        with conn.transaction():
            with conn.cursor(row_factory=dict_row) as cur:
                # 1. Setup expired FG reservation on existing PRD-002 stock row
                cur.execute("SELECT fg_stock_id, reserved FROM scm.finished_goods_stock WHERE product_id = 'PRD-002' LIMIT 1;")
                fg_row = cur.fetchone()
                assert fg_row is not None
                fg_stock_id = fg_row["fg_stock_id"]
                orig_fg_res = float(fg_row["reserved"])

                # Increment reserved on stock
                cur.execute(
                    "UPDATE scm.finished_goods_stock SET reserved = reserved + 50 WHERE fg_stock_id = %s;",
                    (fg_stock_id,)
                )

                # Insert expired FG reservation
                cur.execute(
                    """
                    INSERT INTO scm.fg_reservations (
                        reservation_id, order_id, fg_stock_id, quantity, reservation_type,
                        expires_at, plant_id, tenant_id
                    )
                    VALUES (%s, 'SO-TEST-EXP', %s, 50.0, 'soft', %s, 'P01', 'T001');
                    """,
                    (fg_res_id, fg_stock_id, expired_time)
                )

                # 2. Setup expired Raw Material reservation on stock row with available headroom
                cur.execute(
                    """
                    SELECT stock_id, reserved 
                    FROM scm.inventory_stock 
                    WHERE on_hand - (allocated + reserved + damaged_rejected + blocked + qc_hold) >= 100 
                    LIMIT 1;
                    """
                )
                rm_row = cur.fetchone()
                assert rm_row is not None
                rm_stock_id = rm_row["stock_id"]
                orig_rm_res = float(rm_row["reserved"])

                # Increment reserved on RM stock
                cur.execute(
                    "UPDATE scm.inventory_stock SET reserved = reserved + 30 WHERE stock_id = %s;",
                    (rm_stock_id,)
                )

                # Insert expired RM reservation
                cur.execute(
                    """
                    INSERT INTO scm.stock_reservations (
                        reservation_id, order_id, stock_id, quantity, reservation_type,
                        expires_at, plant_id, tenant_id
                    )
                    VALUES (%s, 'SO-TEST-EXP', %s, 30.0, 'soft', %s, 'P01', 'T001');
                    """,
                    (rm_res_id, rm_stock_id, expired_time)
                )

    try:
        # Run cleaner
        stats = release_expired_reservations()
        assert stats["fg_released"] >= 1
        assert stats["raw_released"] >= 1

        # Verify DB state
        with psycopg.connect(settings.effective_inventory_db_url) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT released_at, released_reason FROM scm.fg_reservations WHERE reservation_id = %s;", (fg_res_id,))
                r = cur.fetchone()
                assert r["released_at"] is not None
                assert r["released_reason"] == "ttl_expired"

                cur.execute("SELECT released_at, released_reason FROM scm.stock_reservations WHERE reservation_id = %s;", (rm_res_id,))
                r = cur.fetchone()
                assert r["released_at"] is not None
                assert r["released_reason"] == "ttl_expired"

                # Check reserved counter reconciled
                cur.execute("SELECT reserved FROM scm.finished_goods_stock WHERE fg_stock_id = %s;", (fg_stock_id,))
                fg_after = float(cur.fetchone()["reserved"])
                assert fg_after == orig_fg_res

                cur.execute("SELECT reserved FROM scm.inventory_stock WHERE stock_id = %s;", (rm_stock_id,))
                rm_after = float(cur.fetchone()["reserved"])
                assert rm_after == orig_rm_res

    finally:
        # Cleanup test reservations using admin credentials
        host_part = settings.database_url.split("@")[1].split("/")[0]
        admin_url = f"postgresql://neondb_owner:npg_0dl7KytrDCgL@{host_part}/supply_chain_management?sslmode=require"
        with psycopg.connect(admin_url) as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM scm.fg_reservations WHERE reservation_id = %s;", (fg_res_id,))
                    cur.execute("DELETE FROM scm.stock_reservations WHERE reservation_id = %s;", (rm_res_id,))
