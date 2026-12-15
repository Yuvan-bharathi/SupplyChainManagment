"""Remove leftover live-test orders (SO-EVTEST-*, ZZ-TEST-*, SO-ORCHTEST-*) and everything that hangs off them.

Narrow by design: only rows tied to those order ids are touched. Stock held by their reservations is given
back to the stock counters before the reservations are deleted. Allocation conflicts that include one of
these orders are removed with their proposals, because the next conflict scan rebuilds them from the real
orders alone. Runs as a dry run (counts only) unless --apply is given; --apply is one transaction.

    python scripts/purge_test_orders.py            # show what would go
    python scripts/purge_test_orders.py --apply    # do it
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg  # noqa: E402

from src.platform.admin_db import admin_database_url  # noqa: E402

PATTERNS = ["SO-EVTEST-%", "ZZ-TEST-%", "SO-ORCHTEST-%"]

# (table, where clause). %(ids)s is the list of test order ids, %(runs)s their orchestration run ids,
# %(confs)s the conflicts that include them, %(mails)s their email message ids. Children before parents.
STEPS: list[tuple[str, str]] = [
    ("scm.allocation_events", "order_id = ANY(%(ids)s) OR proposal_id IN "
     "(SELECT proposal_id FROM scm.allocation_proposals WHERE conflict_id = ANY(%(confs)s))"),
    ("scm.inventory_review_queue", "conflict_id = ANY(%(confs)s) OR order_id = ANY(%(ids)s)"),
    ("scm.allocation_proposals", "conflict_id = ANY(%(confs)s)"),
    ("scm.allocation_conflicts", "conflict_id = ANY(%(confs)s)"),
    ("scm.agent_calls", "run_id = ANY(%(runs)s)"),
    ("scm.order_date_proposals", "order_id = ANY(%(ids)s)"),
    ("scm.transport_plans", "order_id = ANY(%(ids)s)"),
    ("scm.planning_tentative_load", "order_id = ANY(%(ids)s)"),
    ("scm.planning_results", "order_id = ANY(%(ids)s)"),
    ("scm.rfq_recommendations", "order_id = ANY(%(ids)s)"),
    ("scm.inventory_lots", "order_id = ANY(%(ids)s)"),
    ("scm.shortage_alerts", "order_id = ANY(%(ids)s)"),
    ("scm.stock_reservations", "order_id = ANY(%(ids)s)"),
    ("scm.fg_reservations", "order_id = ANY(%(ids)s)"),
    ("scm.inventory_check_plans", "order_id = ANY(%(ids)s)"),
    ("scm.inventory_check_runs", "order_id = ANY(%(ids)s)"),
    ("scm.order_orchestration_runs", "order_id = ANY(%(ids)s)"),
    ("scm.order_events", "order_id = ANY(%(ids)s)"),
    ("scm.domain_events", "order_id = ANY(%(ids)s)"),
    ("scm.customer_order_items", "order_id = ANY(%(ids)s)"),
    ("scm.customer_orders", "order_id = ANY(%(ids)s)"),
    ("public.customer_order_items", "order_id = ANY(%(ids)s)"),
    ("public.customer_orders", "order_id = ANY(%(ids)s)"),
    ("public.processed_emails", "message_id = ANY(%(mails)s)"),
]


def _exists(cur: psycopg.Cursor, table: str) -> bool:
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    row = cur.fetchone()
    return bool(row and row[0])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="delete (default is a dry run)")
    args = ap.parse_args()

    with psycopg.connect(admin_database_url()) as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            SELECT order_id FROM scm.customer_orders WHERE order_id ILIKE ANY(%(p)s)
            UNION SELECT order_id FROM public.customer_orders WHERE order_id ILIKE ANY(%(p)s)
            UNION SELECT DISTINCT order_id FROM scm.domain_events WHERE order_id ILIKE ANY(%(p)s)
            UNION SELECT DISTINCT order_id FROM scm.stock_reservations WHERE order_id ILIKE ANY(%(p)s)
            UNION SELECT DISTINCT order_id FROM scm.fg_reservations WHERE order_id ILIKE ANY(%(p)s)
            """,
            {"p": PATTERNS},
        )
        ids = sorted(r[0] for r in cur.fetchall())
        cur.execute("SELECT run_id FROM scm.order_orchestration_runs WHERE order_id = ANY(%s)", (ids,))
        runs = [r[0] for r in cur.fetchall()]
        cur.execute(
            "SELECT conflict_id FROM scm.allocation_conflicts WHERE EXISTS (SELECT 1 FROM jsonb_array_elements_text(to_jsonb(order_ids)) x WHERE x = ANY(%s))",
            (ids,),
        )
        confs = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT email_message_id FROM public.customer_orders WHERE order_id = ANY(%s) AND email_message_id IS NOT NULL", (ids,))
        mails = [r[0] for r in cur.fetchall()]
        params = {"ids": ids, "runs": runs, "confs": confs, "mails": mails}
        print(f"Test orders: {len(ids)}  orchestration runs: {len(runs)}  conflicts: {confs}  emails: {len(mails)}")
        print(", ".join(ids))

        # Stock held by the test orders' live reservations goes back to the counters.
        cur.execute(
            "SELECT stock_id, SUM(quantity) FROM scm.stock_reservations WHERE order_id = ANY(%s) AND released_at IS NULL GROUP BY stock_id",
            (ids,),
        )
        rm = cur.fetchall()
        cur.execute(
            "SELECT fg_stock_id, SUM(quantity) FROM scm.fg_reservations WHERE order_id = ANY(%s) AND released_at IS NULL GROUP BY fg_stock_id",
            (ids,),
        )
        fg = cur.fetchall()
        print(f"Raw-material stock rows to release: {rm}")
        print(f"Finished-goods stock rows to release: {fg}")

        for table, where in STEPS:
            if not _exists(cur, table):
                continue
            cur.execute(f"SELECT count(*) FROM {table} WHERE {where}", params)
            n = cur.fetchone()[0]  # type: ignore[index]
            if n:
                print(f"  {table}: {n}")

        if not args.apply:
            print("Dry run: nothing changed. Re-run with --apply to delete.")
            raise psycopg.Rollback()

        for stk, qty in rm:
            cur.execute("UPDATE scm.inventory_stock SET reserved = GREATEST(0, reserved - %s) WHERE stock_id = %s", (qty, stk))
        for fgs, qty in fg:
            cur.execute("UPDATE scm.finished_goods_stock SET reserved = GREATEST(0, reserved - %s) WHERE fg_stock_id = %s", (qty, fgs))
        for table, where in STEPS:
            if _exists(cur, table):
                cur.execute(f"DELETE FROM {table} WHERE {where}", params)
        print("Deleted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
