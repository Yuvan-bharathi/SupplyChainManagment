"""Rolled-back end-to-end verification of Email -> Trigger -> Outbox -> Orchestrator -> Lots -> Per-Lot Agent Chains.

Runs completely inside a single outer PostgreSQL transaction with `force_rollback=True`
and SAVEPOINT isolation per scenario so ZERO database rows are committed.

Requires ADMIN_DATABASE_URL (or OWNER_DATABASE_URL) in the environment so one transaction
spans both `public.customer_orders` (trigger source) and `scm.*` (orchestrator/lots).
No LLM calls are made (`no_llm=True`) and zero secrets are printed.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agent import allocation_agent
from src.engine.inventory_engine import current_plant_date
from src.mcp_servers import allocation_server, inventory_server
from src.orchestrator import batching, consumer, state_machine
from src.services import allocation_approval


class _NoCloseConn:
    """Wrap an open psycopg connection so nested `with conn.transaction()` creates SAVEPOINTs."""

    def __init__(self, inner: psycopg.Connection) -> None:
        self._inner = inner

    def __enter__(self) -> _NoCloseConn:
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def transaction(self):
        return self._inner.transaction()

    def cursor(self, **kwargs):
        return self._inner.cursor(**kwargs)


def _ts() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def _require_admin_url() -> str:
    url = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    if not url:
        raise RuntimeError(
            "ADMIN_DATABASE_URL (or OWNER_DATABASE_URL) must be set in the environment to run rolled-back E2E flow."
        )
    return url


def _insert_extracted_email_order(
    cur: psycopg.Cursor,
    *,
    order_id: str,
    customer_id: str,
    client_name: str,
    ship_to_address: str,
    priority: str,
    total_amount: float,
    requested_date: date,
    product_id: str,
    sku: str,
    product_name: str,
    qty: int,
    unit_price: float,
) -> None:
    msg_id = f"<dry-e2e-{order_id}@synthetic.example.invalid>"
    cur.execute(
        """
        INSERT INTO public.processed_emails (
            message_id, sender, subject, received_at, classification
        )
        VALUES (%s, 'procurement@synthetic.example.invalid', %s, now(), 'order')
        ON CONFLICT (message_id) DO NOTHING;
        """,
        (msg_id, f"[SYNTHETIC DRY E2E] PO-{order_id}"),
    )
    cur.execute(
        """
        INSERT INTO public.customer_orders (
            order_id, customer_id, customer_po_no, po_number, email_message_id,
            client_name, status, requested_date, total_amount, currency, currency_code,
            ship_to, ship_to_address, priority, tenant_id, created_at, updated_at
        )
        VALUES (
            %s, %s, %s, %s, %s,
            %s, 'extracted', %s, %s, 'INR', 'INR',
            %s, %s, %s, 'T001', now(), now()
        )
        RETURNING id;
        """,
        (
            order_id,
            customer_id,
            f"PO-{order_id}",
            f"PO-{order_id}",
            msg_id,
            client_name,
            requested_date,
            total_amount,
            ship_to_address,
            ship_to_address,
            priority,
        ),
    )
    row = cur.fetchone()
    order_fk_id = row["id"] if isinstance(row, dict) else row[0]
    cur.execute(
        """
        INSERT INTO public.customer_order_items (
            item_id, order_id, order_fk_id, product_id, sku, product,
            quantity, unit_price, line_total, uom, line_status, expected_delivery_date,
            tenant_id, created_at, updated_at
        )
        VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s, 'PC', 'open', %s,
            'T001', now(), now()
        );
        """,
        (
            f"ITM-{order_id}",
            order_id,
            order_fk_id,
            product_id,
            sku,
            product_name,
            qty,
            unit_price,
            round(qty * unit_price, 2),
            requested_date,
        ),
    )


def _run_scenario(
    conn: psycopg.Connection,
    label: str,
    setup_fn,
    *,
    order_id: str,
) -> dict:
    timeline: list[str] = []
    with conn.transaction(force_rollback=True):
        with conn.cursor(row_factory=dict_row) as cur:
            timeline.append(f"[{_ts()}] {label}: seeding synthetic scenario inside SAVEPOINT")
            setup_fn(cur)

            # Verify DB trigger inserted order_created outbox event in same transaction
            cur.execute(
                """
                SELECT event_id, event_type, order_id, source, plant_id, dedupe_key, status
                FROM scm.order_events
                WHERE order_id = %s AND event_type = 'order_created'
                ORDER BY event_id DESC LIMIT 1;
                """,
                (order_id,),
            )
            ev = cur.fetchone()
            assert ev is not None, f"Trigger failed to emit order_created for {order_id}"
            timeline.append(
                f"[{_ts()}] {label}: trigger wrote outbox event_id={ev['event_id']} dedupe_key={ev['dedupe_key']}"
            )

            # Claim event cleanly and run orchestrator (no_llm=True)
            cur.execute(
                """
                UPDATE scm.order_events
                SET status = 'processing', attempts = attempts + 1
                WHERE event_id = %s
                RETURNING *;
                """,
                (ev["event_id"],),
            )
            claimed = dict(cur.fetchone())
            timeline.append(f"[{_ts()}] {label}: orchestrator claimed event_id={claimed['event_id']}")

        res = consumer.process_claimed_event(claimed, no_llm=True, as_of_date=current_plant_date("P01"))
        consumer.mark_event_done(int(claimed["event_id"]))
        timeline.append(
            f"[{_ts()}] {label}: orchestrated state={res.get('orchestration_state')} "
            f"plant={res.get('plant_id')} route={res.get('overall_route')}"
        )

        detail = state_machine.get_orchestration_run_detail(order_id)
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT lot_id, order_item_id, product_id, qty, source, status, fg_origin_warehouse_id, bom_id, proposal_id, next_agents "
                "FROM scm.inventory_lots WHERE order_id = %s ORDER BY lot_id;",
                (order_id,),
            )
            db_lots = [dict(r) for r in cur.fetchall()]
        calls_summary = [
            {
                "call_id": c["call_id"],
                "agent": c["agent"],
                "lot_id": c.get("lot_id"),
                "status": c["status"],
                "material_ready_date": (c.get("response") or {}).get("material_ready_date") if isinstance(c.get("response"), dict) else None,
                "ready_to_ship": (c.get("response") or {}).get("ready_to_ship") if isinstance(c.get("response"), dict) else None,
                "estimated_delivery_date": (c.get("response") or {}).get("estimated_delivery_date") if isinstance(c.get("response"), dict) else None,
            }
            for c in detail.get("agent_calls", [])
        ]
        timeline.append(
            f"[{_ts()}] {label}: persisted {len(db_lots)} lot(s) & recorded {len(calls_summary)} agent_calls; rolling back SAVEPOINT"
        )
        return {
            "scenario": label,
            "order_id": order_id,
            "state": detail.get("state"),
            "plant_id": detail.get("plant_id"),
            "plant_source": detail.get("plant_source"),
            "overall_route": (detail.get("inventory_result") or {}).get("overall_route"),
            "pending_agents": detail.get("pending_agents"),
            "pending_proposal_ids": detail.get("pending_proposal_ids"),
            "lots": (detail.get("inventory_result") or {}).get("lots", []),
            "db_lots_count": len(db_lots),
            "agent_calls": calls_summary,
            "timeline": timeline,
        }


def run_all_scenarios() -> list[dict]:
    admin_url = _require_admin_url()
    tag = uuid.uuid4().hex[:6].upper()
    today = current_plant_date("P01")
    outputs: list[dict] = []

    with psycopg.connect(admin_url) as conn:
        with conn.transaction(force_rollback=True):

            @contextmanager
            def _tx():
                yield _NoCloseConn(conn)

            with (
                patch.object(inventory_server, "get_inv_connection", _tx),
                patch.object(state_machine, "get_inv_connection", _tx),
                patch.object(consumer, "get_inv_connection", _tx),
                patch.object(batching, "get_inv_connection", _tx),
                patch.object(allocation_approval, "get_inv_connection", _tx),
                patch.object(allocation_agent, "get_inv_connection", _tx),
                patch.object(allocation_server, "get_inv_connection", _tx),
            ):
                # (a) FG Covered: PRD-002 (10,000 free FG at P01)
                oid_a = f"SO-EDRY-{tag}-A"
                def setup_a(cur):
                    _insert_extracted_email_order(
                        cur,
                        order_id=oid_a,
                        customer_id="CUS-0001",
                        client_name="Sagar Mobiles Distribution Pvt Ltd",
                        ship_to_address="Guindy Industrial Estate, Chennai, TN",
                        priority="normal",
                        total_amount=250000.0,
                        requested_date=today + timedelta(days=5),
                        product_id="PRD-002",
                        sku="OX1-256-MID",
                        product_name="Orion X1 5G 256GB Midnight",
                        qty=25,
                        unit_price=10000.0,
                    )
                outputs.append(_run_scenario(conn, "(a) FG covered", setup_a, order_id=oid_a))

                # (b) Partial FG + Free RM production: PRD-003 has 2,000 free FG at P01; ordering 2,040 splits S1=2000 + S3=40
                oid_b = f"SO-EDRY-{tag}-B"
                def setup_b(cur):
                    _insert_extracted_email_order(
                        cur,
                        order_id=oid_b,
                        customer_id="CUS-0001",
                        client_name="Sagar Mobiles Distribution Pvt Ltd",
                        ship_to_address="Peenya Phase 2, Bengaluru, KA",
                        priority="normal",
                        total_amount=20400000.0,
                        requested_date=today + timedelta(days=15),
                        product_id="PRD-003",
                        sku="OX1-256-FRO",
                        product_name="Orion X1 5G 256GB Frost",
                        qty=2040,
                        unit_price=10000.0,
                    )
                outputs.append(_run_scenario(conn, "(b) FG + free RM production", setup_b, order_id=oid_b))

                # (c) RM short -> S5 lot: PRD-001 (0 FG at P01), hold MAT-0005 down to 10 free units -> order 30 => S3=9, S5=21
                oid_c = f"SO-EDRY-{tag}-C"
                def setup_c(cur):
                    cur.execute(
                        """
                        UPDATE scm.inventory_stock
                        SET blocked = GREATEST(0, on_hand - allocated - reserved - damaged_rejected - qc_hold - 10)
                        WHERE stock_id = (
                            SELECT stock_id FROM scm.inventory_stock
                            WHERE material_id = 'MAT-0005' AND plant_id = 'P01'
                            ORDER BY stock_id ASC LIMIT 1
                        );
                        """
                    )
                    cur.execute(
                        """
                        UPDATE scm.inventory_stock
                        SET blocked = GREATEST(0, on_hand - allocated - reserved - damaged_rejected - qc_hold)
                        WHERE material_id = 'MAT-0005' AND plant_id = 'P01'
                          AND stock_id <> (
                              SELECT stock_id FROM scm.inventory_stock
                              WHERE material_id = 'MAT-0005' AND plant_id = 'P01'
                              ORDER BY stock_id ASC LIMIT 1
                          );
                        """
                    )
                    _insert_extracted_email_order(
                        cur,
                        order_id=oid_c,
                        customer_id="CUS-0001",
                        client_name="Sagar Mobiles Distribution Pvt Ltd",
                        ship_to_address="Guindy, Chennai, TN",
                        priority="normal",
                        total_amount=300000.0,
                        requested_date=today + timedelta(days=12),
                        product_id="PRD-001",
                        sku="OX1-128-MID",
                        product_name="Orion X1 5G 128GB Midnight",
                        qty=30,
                        unit_price=10000.0,
                    )
                outputs.append(_run_scenario(conn, "(c) RM short -> S5 purchase", setup_c, order_id=oid_c))

                # (d) Soft FG reallocation awaiting planner approval: PRD-001 with soft FG donor & zero free FG
                oid_d = f"SO-EDRY-{tag}-D"
                donor_d = f"SO-DRYDON-{tag}"
                def setup_d(cur):
                    # Ensure zero free FG & low RM on MAT-0005 so L2 FG reallocation triggers
                    cur.execute(
                        """
                        UPDATE scm.inventory_stock
                        SET blocked = GREATEST(0, on_hand - allocated - reserved - damaged_rejected - qc_hold)
                        WHERE material_id = 'MAT-0005' AND plant_id = 'P01';
                        """
                    )
                    cur.execute(
                        """
                        SELECT fg_stock_id FROM scm.finished_goods_stock
                        WHERE product_id = 'PRD-001' AND plant_id = 'P01'
                        LIMIT 1;
                        """
                    )
                    fg_r = cur.fetchone()
                    fg_sid = int(fg_r["fg_stock_id"])
                    cur.execute(
                        """
                        INSERT INTO scm.customer_orders (
                            order_id, customer_id, requested_date, total_amount,
                            status, priority, plant_id, tenant_id, is_synthetic, created_at, updated_at
                        )
                        VALUES (%s, 'CUS-0001', %s, 50000, 'confirmed', 'low', 'P01', 'T001', TRUE, now(), now())
                        ON CONFLICT (order_id) DO NOTHING;
                        """,
                        (donor_d, today + timedelta(days=28)),
                    )
                    cur.execute(
                        """
                        INSERT INTO scm.customer_order_items (
                            item_id, order_id, product_id, quantity, unit_price, uom, line_status, tenant_id, plant_id, created_at, updated_at
                        )
                        VALUES (%s, %s, 'PRD-001', 20, 2500, 'PC', 'open', 'T001', 'P01', now(), now())
                        ON CONFLICT DO NOTHING;
                        """,
                        (f"ITM-{donor_d}", donor_d),
                    )
                    cur.execute(
                        """
                        UPDATE scm.finished_goods_stock
                        SET on_hand = on_hand + 20, reserved = reserved + 20
                        WHERE fg_stock_id = %s;
                        """,
                        (fg_sid,),
                    )
                    cur.execute(
                        """
                        INSERT INTO scm.fg_reservations (
                            reservation_id, order_id, order_item_id, fg_stock_id, quantity,
                            reservation_type, expires_at, plant_id, created_at, updated_at
                        )
                        VALUES (%s, %s, %s, %s, 20, 'soft', now() + interval '7 days', 'P01', now(), now());
                        """,
                        (f"FGR-DRY-{tag}", donor_d, f"ITM-{donor_d}", fg_sid),
                    )
                    _insert_extracted_email_order(
                        cur,
                        order_id=oid_d,
                        customer_id="CUS-0003",
                        client_name="Synthetic Strategic Electronics",
                        ship_to_address="Ambattur, Chennai, TN",
                        priority="high",
                        total_amount=2000000.0,
                        requested_date=today + timedelta(days=2),
                        product_id="PRD-001",
                        sku="OX1-128-MID",
                        product_name="Orion X1 5G 128GB Midnight",
                        qty=20,
                        unit_price=100000.0,
                    )
                outputs.append(_run_scenario(conn, "(d) Reallocation awaiting planner approval", setup_d, order_id=oid_d))

    return outputs


if __name__ == "__main__":
    results = run_all_scenarios()
    for r in results:
        print("=" * 72)
        for line in r["timeline"]:
            print(line)
        print(json.dumps({
            "scenario": r["scenario"],
            "order_id": r["order_id"],
            "state": r["state"],
            "plant_id": r["plant_id"],
            "plant_source": r["plant_source"],
            "overall_route": r["overall_route"],
            "pending_agents": r["pending_agents"],
            "pending_proposal_ids": r["pending_proposal_ids"],
            "lots": r["lots"],
            "agent_calls": r["agent_calls"],
        }, indent=2, default=str))
    print("=" * 72)
    print(f"Completed {len(results)} rolled-back E2E scenarios cleanly (force_rollback=True; zero committed DB changes).")
