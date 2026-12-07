"""Rolled-back end-to-end timeline script for ONE mixed-lot order containing S1, S3, and S5 lots."""

from __future__ import annotations

import json
import os
import sys
import uuid
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agent import allocation_agent, inventory_agent
from src.agents.planning import provider as planning_mod
from src.agents.rfq import agent as rfq_agent_mod
from src.agents.rfq import lead_time_model as rfq_lt_mod
from src.agents.transport import agent as tr_agent_mod
from src.agents.transport import stats_model as tr_stats_mod
from src.engine import conflict_detector
from src.engine.inventory_engine import current_plant_date
from src.mcp_servers import allocation_server, inventory_server, rfq_server
from src.orchestrator import batching, consumer, date_proposal, state_machine
from src.services import allocation_approval


class _NoCloseConn:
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


def run_demo() -> dict:
    admin_dsn = (os.getenv("ADMIN_DATABASE_URL") or "").strip()
    if not admin_dsn:
        raise RuntimeError("ADMIN_DATABASE_URL must be set to insert rolled-back synthetic demo order.")

    today = current_plant_date("P01")
    tag = uuid.uuid4().hex[:6].upper()
    oid = f"SO-DEMO-MIX-{tag}"

    with psycopg.connect(
        admin_dsn,
        keepalives=1,
        keepalives_idle=15,
        keepalives_interval=5,
        keepalives_count=5,
    ) as conn:
        @contextmanager
        def _tx():
            yield _NoCloseConn(conn)

        with conn.transaction(force_rollback=True):
            with (
                patch.object(inventory_server, "get_inv_connection", _tx),
                patch.object(inventory_agent, "get_inv_connection", _tx),
                patch.object(conflict_detector, "get_inv_connection", _tx),
                patch.object(state_machine, "get_inv_connection", _tx),
                patch.object(consumer, "get_inv_connection", _tx),
                patch.object(batching, "get_inv_connection", _tx),
                patch.object(allocation_approval, "get_inv_connection", _tx),
                patch.object(allocation_agent, "get_inv_connection", _tx),
                patch.object(allocation_server, "get_inv_connection", _tx),
                patch.object(tr_agent_mod, "get_inv_connection", _tx),
                patch.object(tr_stats_mod, "get_inv_connection", _tx),
                patch.object(planning_mod, "get_inv_connection", _tx),
                patch.object(rfq_server, "get_inv_connection", _tx),
                patch.object(rfq_agent_mod, "get_inv_connection", _tx),
                patch.object(rfq_lt_mod, "get_inv_connection", _tx),
                patch.object(date_proposal, "get_inv_connection", _tx),
            ):
                with conn.cursor(row_factory=dict_row) as cur:
                    # Block MAT-0008 (in PRD-001 BOM-0002 with eligible non-high-risk SUP-0008; NOT in PRD-007 BOM)
                    block_mat = "MAT-0008"
                    cur.execute(
                        """
                        UPDATE scm.inventory_stock
                        SET blocked = GREATEST(0, on_hand - allocated - reserved - damaged_rejected - qc_hold)
                        WHERE material_id = %s AND plant_id = 'P01';
                        """,
                        (block_mat,),
                    )

                    # Item 1: PRD-002 qty 20 -> S1 (free FG at P01)
                    # Item 2: PRD-007 qty 15 -> S3 (0 FG, RM free -> production planning)
                    # Item 3: PRD-001 qty 20 -> S5 (0 FG, MAT-0008 blocked -> RFQ + planning + transport)
                    msg_id = f"<demo-mix-{oid}@synthetic.invalid>"
                    req_date = today + timedelta(days=30)
                    cur.execute(
                        "INSERT INTO public.processed_emails (message_id, sender, subject, received_at, classification) VALUES (%s, 'buyer@synthetic.invalid', %s, now(), 'order') ON CONFLICT DO NOTHING;",
                        (msg_id, f"Mixed Lot PO {oid}"),
                    )
                    cur.execute(
                        """
                        INSERT INTO public.customer_orders (
                            order_id, customer_id, customer_po_no, po_number, email_message_id,
                            client_name, status, requested_date, total_amount, currency, currency_code,
                            ship_to, ship_to_address, priority, tenant_id, created_at, updated_at
                        )
                        VALUES (%s, 'CUS-0001', %s, %s, %s, 'Mixed Order Demo Buyer', 'extracted', %s, 550000, 'INR', 'INR',
                                'Chennai, TN', 'Guindy Industrial Estate, Chennai, TN', 'normal', 'T001', now(), now())
                        RETURNING id;
                        """,
                        (oid, f"PO-{oid}", f"PO-{oid}", msg_id, req_date),
                    )
                    fk_id = cur.fetchone()["id"]
                    cur.execute(
                        """
                        INSERT INTO public.customer_order_items (
                            item_id, order_id, order_fk_id, product_id, sku, product, quantity, unit_price,
                            line_total, uom, line_status, expected_delivery_date, tenant_id, created_at, updated_at
                        )
                        VALUES
                            (%s, %s, %s, 'PRD-002', 'OX1-256-MID', 'Orion X1 5G 256GB Midnight', 20, 10000, 200000, 'PC', 'open', %s, 'T001', now(), now()),
                            (%s, %s, %s, 'PRD-007', 'SS3-064-BLK', 'Spark S3 4G 64GB Black', 15, 10000, 150000, 'PC', 'open', %s, 'T001', now(), now()),
                            (%s, %s, %s, 'PRD-001', 'OX1-128-MID', 'Orion X1 5G 128GB Midnight', 20, 10000, 200000, 'PC', 'open', %s, 'T001', now(), now());
                        """,
                        (
                            f"ITM-{oid}-1", oid, fk_id, req_date,
                            f"ITM-{oid}-2", oid, fk_id, req_date,
                            f"ITM-{oid}-3", oid, fk_id, req_date,
                        ),
                    )
                    cur.execute(
                        "UPDATE scm.order_events SET status = 'processing', attempts = attempts + 1 WHERE order_id = %s AND event_type = 'order_created' RETURNING *;",
                        (oid,),
                    )
                    ev = dict(cur.fetchone())

                    consumer.process_claimed_event(ev, no_llm=True, as_of_date=today)
                    consumer.mark_event_done(int(ev["event_id"]))
                    det = state_machine.get_orchestration_run_detail(oid)

                    inv_lots = (det.get("inventory_result") or {}).get("lots") or []
                    calls = [
                        {
                            "call_id": c["call_id"],
                            "agent": c["agent"],
                            "lot_id": c.get("lot_id"),
                            "status": c["status"],
                            "duration_ms": c.get("duration_ms"),
                            "created_at": c.get("created_at"),
                            "error": c.get("error"),
                        }
                        for c in (det.get("agent_calls") or [])
                    ]

                    return {
                        "order_id": oid,
                        "blocked_material_for_s5": block_mat,
                        "requested_date": req_date.isoformat(),
                        "event": {"event_id": ev["event_id"], "event_type": ev["event_type"], "created_at": ev.get("created_at")},
                        "orchestration_run": {"run_id": det["run_id"], "state": det["state"], "created_at": det.get("created_at"), "updated_at": det.get("updated_at")},
                        "inventory_lots": inv_lots,
                        "agent_calls_timeline": calls,
                        "rfq_recommendations": det.get("rfq_recommendations"),
                        "planning_results": det.get("planning_results"),
                        "transport_plans": det.get("transport_plans"),
                        "date_proposal": det["date_proposal"],
                    }


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2, default=str))
