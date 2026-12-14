"""Scheduled service to automatically release expired soft reservations and reconcile stock counters."""

import json
from datetime import datetime, timezone
from typing import Any
import psycopg
from psycopg.rows import dict_row

from src.config import get_settings
from src.db.resilience import KEEPALIVE_KWARGS
from src.logging_setup import setup_logger

logger = setup_logger("reservation_cleaner")
settings = get_settings()


def release_expired_reservations() -> dict[str, int]:
    """Find active soft reservations past their TTL, mark released, and reconcile stock counters.
    
    Returns:
        Dictionary with count of expired FG and Raw Material reservations released.
    """
    logger.info("Executing scheduled reservation cleanup scan")
    from src.data.backend import is_hybrid

    if is_hybrid():
        from src.data.factory import get_inventory_store

        res = get_inventory_store().release_expired()
        logger.info(f"Reservation cleanup completed. Released {res['fg_released']} FG reservations, "
                    f"{res['rm_released']} RM reservations.")
        return {"fg_released": res["fg_released"], "raw_released": res["rm_released"]}
    now_utc = datetime.now(timezone.utc)
    fg_released_count = 0
    raw_released_count = 0

    with psycopg.connect(settings.effective_inventory_db_url, **KEEPALIVE_KWARGS) as conn:
        with conn.transaction():
            with conn.cursor(row_factory=dict_row) as cur:
                # 1. Clean expired Finished Goods reservations (lock stock rows FIRST in deterministic order)
                cur.execute(
                    """
                    SELECT fg_stock_id
                    FROM scm.finished_goods_stock
                    WHERE fg_stock_id IN (
                        SELECT fg_stock_id
                        FROM scm.fg_reservations
                        WHERE released_at IS NULL
                          AND expires_at < %s
                    )
                    ORDER BY fg_stock_id ASC
                    FOR UPDATE;
                    """,
                    (now_utc,),
                )
                _ = cur.fetchall()

                cur.execute(
                    """
                    SELECT reservation_id, fg_stock_id, quantity
                    FROM scm.fg_reservations
                    WHERE released_at IS NULL
                      AND expires_at < %s
                    ORDER BY reservation_id ASC
                    FOR UPDATE;
                    """,
                    (now_utc,)
                )
                expired_fg = cur.fetchall()

                for r in expired_fg:
                    cur.execute(
                        """
                        UPDATE scm.fg_reservations
                        SET released_at = %s,
                            released_reason = 'ttl_expired',
                            updated_at = %s
                        WHERE reservation_id = %s;
                        """,
                        (now_utc, now_utc, r["reservation_id"])
                    )
                    # Reconcile FG stock row: decrement reserved
                    cur.execute(
                        """
                        UPDATE scm.finished_goods_stock
                        SET reserved = GREATEST(0, reserved - %s),
                            updated_at = %s
                        WHERE fg_stock_id = %s;
                        """,
                        (r["quantity"], now_utc, r["fg_stock_id"])
                    )
                    fg_released_count += 1

                # 2. Clean expired Raw Material reservations (lock stock rows FIRST in deterministic order)
                cur.execute(
                    """
                    SELECT stock_id
                    FROM scm.inventory_stock
                    WHERE stock_id IN (
                        SELECT stock_id
                        FROM scm.stock_reservations
                        WHERE reservation_type = 'soft'
                          AND released_at IS NULL
                          AND expires_at < %s
                    )
                    ORDER BY stock_id ASC
                    FOR UPDATE;
                    """,
                    (now_utc,),
                )
                _ = cur.fetchall()

                cur.execute(
                    """
                    SELECT reservation_id, stock_id, quantity
                    FROM scm.stock_reservations
                    WHERE reservation_type = 'soft'
                      AND released_at IS NULL
                      AND expires_at < %s
                    ORDER BY reservation_id ASC
                    FOR UPDATE;
                    """,
                    (now_utc,)
                )
                expired_raw = cur.fetchall()

                for r in expired_raw:
                    cur.execute(
                        """
                        UPDATE scm.stock_reservations
                        SET released_at = %s,
                            released_reason = 'ttl_expired',
                            updated_at = %s
                        WHERE reservation_id = %s;
                        """,
                        (now_utc, now_utc, r["reservation_id"])
                    )
                    # Reconcile Raw stock row: decrement reserved
                    cur.execute(
                        """
                        UPDATE scm.inventory_stock
                        SET reserved = GREATEST(0, reserved - %s),
                            updated_at = %s
                        WHERE stock_id = %s;
                        """,
                        (r["quantity"], now_utc, r["stock_id"])
                    )
                    raw_released_count += 1

    logger.info(
        f"Reservation cleanup completed. Released {fg_released_count} FG reservations, "
        f"{raw_released_count} RM reservations.",
        extra={"fg_released": fg_released_count, "raw_released": raw_released_count}
    )
    return {"fg_released": fg_released_count, "raw_released": raw_released_count}


if __name__ == "__main__":
    res = release_expired_reservations()
    print(f"Cleanup finished: {res}")
