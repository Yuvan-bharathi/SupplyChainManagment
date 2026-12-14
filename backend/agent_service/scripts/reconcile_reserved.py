"""Read-only classifier and dry-run reconciler for scm.inventory_stock.reserved mismatches.

Compares scm.inventory_stock.reserved against SUM(active soft reservations) in scm.stock_reservations,
classifies every discrepancy, shows the top 10 largest differences with run/order provenance,
and prints proposed reconciliations. Defaults strictly to --dry-run (no database writes).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.config import get_settings


def _get_dsn(apply: bool) -> str:
    if apply:
        admin_url = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
        if not admin_url:
            raise RuntimeError("ADMIN_DATABASE_URL (or OWNER_DATABASE_URL) must be set when running --apply.")
        return admin_url
    return get_settings().effective_inventory_db_url


def classify_mismatch(row: dict[str, Any]) -> tuple[str, Decimal, bool]:
    """Classify a single stock mismatch row into one of the standard diagnostic classes."""
    scm_res = Decimal(str(row["scm_reserved"] or 0))
    soft = Decimal(str(row["active_soft"] or 0))
    soft_expired = Decimal(str(row["expired_unreleased_soft"] or 0))
    hard = Decimal(str(row["active_hard"] or 0))
    total_rsv_rows = int(row["total_rsv_rows"] or 0)
    stock_id = str(row["stock_id"])
    on_hand = Decimal(str(row["on_hand"] or 0))
    other_buckets = (
        Decimal(str(row["allocated"] or 0))
        + Decimal(str(row["damaged_rejected"] or 0))
        + Decimal(str(row["blocked"] or 0))
        + Decimal(str(row["qc_hold"] or 0))
    )

    if soft_expired > 0:
        cause = "expired_not_released"
        target = soft - soft_expired
    elif stock_id.startswith("STK-ALLOC-") and hard > 0 and abs(scm_res - (soft + hard)) <= Decimal("0.001"):
        cause = "eval_test_residue"
        target = soft
    elif total_rsv_rows == 0 and scm_res > 0:
        cause = "counter_without_reservation"
        target = soft
    elif scm_res == Decimal(0) and soft > 0:
        cause = "reservation_without_counter"
        target = soft
    elif scm_res > soft and total_rsv_rows > 0:
        cause = "original_dataset_value"
        target = soft
    else:
        cause = "other"
        target = soft

    would_overflow = (other_buckets + target) > on_hand
    return cause, target, would_overflow


def run_reconcile(apply: bool = False) -> list[dict[str, Any]]:
    """Inspect all reserved mismatches, print breakdown & top 10 diffs, and optionally apply safe fixes."""
    dsn = _get_dsn(apply=apply)
    opts = "" if apply else "-c default_transaction_read_only=on"
    with psycopg.connect(dsn, options=opts) as conn, conn.cursor(row_factory=dict_row) as cur:
        if not apply:
            cur.execute("BEGIN READ ONLY;")
        cur.execute(
            """
            WITH soft_active AS (
                SELECT stock_id,
                       SUM(quantity) AS sum_soft,
                       SUM(quantity) FILTER (WHERE expires_at < now()) AS sum_exp_soft
                FROM scm.stock_reservations
                WHERE reservation_type = 'soft' AND released_at IS NULL
                GROUP BY stock_id
            ),
            hard_active AS (
                SELECT stock_id, SUM(quantity) AS sum_hard
                FROM scm.stock_reservations
                WHERE reservation_type = 'hard' AND released_at IS NULL
                GROUP BY stock_id
            ),
            rsv_meta AS (
                SELECT stock_id,
                       COUNT(*) AS total_rsv_rows,
                       STRING_AGG(DISTINCT order_id, ', ' ORDER BY order_id)
                           FILTER (WHERE released_at IS NULL) AS active_orders,
                       STRING_AGG(DISTINCT plan_id, ', ' ORDER BY plan_id)
                           FILTER (WHERE plan_id IS NOT NULL) AS plan_ids
                FROM scm.stock_reservations
                GROUP BY stock_id
            )
            SELECT s.stock_id, s.material_id, s.plant_id, s.on_hand, s.allocated,
                   s.reserved AS scm_reserved, s.damaged_rejected, s.blocked, s.qc_hold,
                   s.updated_at,
                   COALESCE(sa.sum_soft, 0) AS active_soft,
                   COALESCE(sa.sum_exp_soft, 0) AS expired_unreleased_soft,
                   COALESCE(ha.sum_hard, 0) AS active_hard,
                   COALESCE(rm.total_rsv_rows, 0) AS total_rsv_rows,
                   rm.active_orders,
                   rm.plan_ids,
                   (s.reserved - COALESCE(sa.sum_soft, 0)) AS diff
            FROM scm.inventory_stock s
            LEFT JOIN soft_active sa ON sa.stock_id = s.stock_id
            LEFT JOIN hard_active ha ON ha.stock_id = s.stock_id
            LEFT JOIN rsv_meta rm ON rm.stock_id = s.stock_id
            WHERE ABS(s.reserved - COALESCE(sa.sum_soft, 0)) > 0.001
            ORDER BY ABS(s.reserved - COALESCE(sa.sum_soft, 0)) DESC, s.stock_id ASC;
            """
        )
        rows = cur.fetchall()

        results: list[dict[str, Any]] = []
        class_counts: Counter[str] = Counter()
        for r in rows:
            cause, target, overflow = classify_mismatch(r)
            class_counts[cause] += 1
            results.append(
                {
                    "stock_id": r["stock_id"],
                    "material_id": r["material_id"],
                    "plant_id": r["plant_id"],
                    "reserved": float(r["scm_reserved"]),
                    "active_soft": float(r["active_soft"]),
                    "active_hard": float(r["active_hard"]),
                    "diff": float(r["diff"]),
                    "target_reserved": float(target),
                    "would_overflow_on_hand": overflow,
                    "active_orders": r.get("active_orders"),
                    "plan_ids": r.get("plan_ids"),
                    "cause": cause,
                }
            )

        mode_lbl = "APPLY" if apply else "DRY-RUN"
        print(f"=== [{mode_lbl}] scm.inventory_stock reserved vs active soft sum: {len(results)} mismatch(es) ===")
        print("Counts by class:")
        for cls_name, cnt in sorted(class_counts.items()):
            print(f"  - {cls_name}: {cnt}")

        print("\nTop 10 largest differences:")
        for idx, item in enumerate(results[:10], 1):
            trace = item["plan_ids"] or item["active_orders"] or "none (dataset/orphaned)"
            warn = " [WOULD OVERFLOW on_hand]" if item["would_overflow_on_hand"] else ""
            print(
                f"  {idx:2d}. {item['stock_id']:10s} | {item['material_id']:12s} | {item['plant_id']} | "
                f"reserved={item['reserved']:10.3f} | soft_sum={item['active_soft']:9.3f} | "
                f"diff={item['diff']:+10.3f} | proposed={item['target_reserved']:9.3f} | "
                f"class={item['cause']} | orders_or_plans={trace}{warn}"
            )

        if apply:
            with conn.transaction():
                applied = 0
                skipped = 0
                for item in results:
                    if item["would_overflow_on_hand"]:
                        skipped += 1
                        continue
                    cur.execute(
                        "UPDATE scm.inventory_stock SET reserved = %s, updated_at = now() WHERE stock_id = %s;",
                        (Decimal(str(item["target_reserved"])), item["stock_id"]),
                    )
                    applied += 1
                print(f"\n=== Applied {applied} safe reconciliation updates (skipped {skipped} overflowing rows) ===")
        else:
            print("\n=== DRY-RUN COMPLETE: Zero database mutations performed. Re-run with --apply only after explicit approval. ===")
        return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Classify and reconcile scm.inventory_stock.reserved mismatches")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", default=True, help="Report discrepancies only (default)")
    group.add_argument("--apply", action="store_true", help="Apply safe reconciliations (requires ADMIN_DATABASE_URL)")
    args = parser.parse_args()
    run_reconcile(apply=bool(args.apply))


if __name__ == "__main__":
    main()
