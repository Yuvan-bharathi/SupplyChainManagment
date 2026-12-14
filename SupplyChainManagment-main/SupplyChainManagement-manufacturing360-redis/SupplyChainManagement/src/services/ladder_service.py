"""Database integration service for the 5-step Allocation Ladder (L1 -> L5).

Loads live donor reservations, commercial terms, active work orders, and inbound ETAs,
runs the pure Decimal ladder in `src/engine/ladder.py`, updates items/handoffs so
free L1/L3 stock auto-reserves and L5 shortfalls auto-log, and persists L2/L4
preemptions strictly as `pending_approval` allocation proposals (never auto-committed).
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row

from src.config import get_settings
from src.data.backend import is_hybrid
from src.engine.allocation_cost import (
    CommercialTerms,
    CostParams,
    evaluate_allocation_option,
)
from src.engine.conflict_detector import (
    ACTIVE_PO_STATUSES,
    FG_RESOURCE_PREFIX,
    STARTED_OR_CLOSED_STATUSES,
    compute_orderset_hash,
)
from src.engine.inventory_engine import (
    EvaluationSnapshot,
    FGStockBucket,
    OrderLineInput,
    RouteType,
    StockBucket,
    parse_date,
    to_decimal,
)
from src.engine.ladder import (
    ACTIVE_WORK_ORDER_STATUSES,
    DonorReservation,
    LadderItemContext,
    OrderProfile,
    PreemptionMove,
    compute_order_urgency,
    evaluate_item_ladder,
)
from src.logging_setup import setup_logger
from src.mcp_servers.allocation_server import build_conflict_context

logger = setup_logger("ladder_service")


def _load_order_meta(cur: psycopg.Cursor[Any], order_id: str, source: str) -> dict[str, Any]:
    if is_hybrid():
        from src.data import allocation_hybrid

        row = allocation_hybrid.order_meta(order_id)
    elif source == "intake":
        cur.execute(
            """
            SELECT COALESCE(NULLIF(TRIM(customer_id), ''), NULLIF(TRIM(client_name), ''), order_id) AS customer_id,
                   COALESCE(NULLIF(TRIM(priority), ''), 'normal') AS priority,
                   COALESCE(total_amount, 0) AS total_amount,
                   requested_date,
                   COALESCE(status, 'extracted') AS status
            FROM public.customer_orders
            WHERE order_id = %s OR customer_po_no = %s OR id::text = %s
            ORDER BY id DESC LIMIT 1;
            """,
            (order_id, order_id, order_id),
        )
    else:
        cur.execute(
            """
            SELECT customer_id,
                   COALESCE(NULLIF(TRIM(priority), ''), 'normal') AS priority,
                   COALESCE(total_amount, 0) AS total_amount,
                   requested_date,
                   COALESCE(status, 'confirmed') AS status
            FROM scm.customer_orders
            WHERE order_id = %s;
            """,
            (order_id,),
        )
    if not is_hybrid():
        row = cur.fetchone()
    if not row:
        return {
            "customer_id": order_id,
            "priority": "normal",
            "total_amount": Decimal(0),
            "requested_date": None,
            "status": "confirmed",
        }
    return {
        "customer_id": str(row["customer_id"] or order_id),
        "priority": str(row["priority"] or "normal").lower(),
        "total_amount": to_decimal(row["total_amount"]),
        "requested_date": parse_date(row["requested_date"]),
        "status": str(row["status"] or "confirmed").lower(),
    }


def _load_cost_params(cur: psycopg.Cursor[Any]) -> CostParams:
    if is_hybrid():
        from src.data import allocation_hybrid

        return CostParams.from_dict(allocation_hybrid.cost_params_dict())
    cur.execute("SELECT param, value FROM scm.allocation_cost_params;")
    return CostParams.from_dict({r["param"]: r["value"] for r in cur.fetchall()})


def _load_commercial_terms(cur: psycopg.Cursor[Any], customer_ids: list[str]) -> dict[str, CommercialTerms | None]:
    terms: dict[str, CommercialTerms | None] = {cid: None for cid in customer_ids}
    if not customer_ids:
        return terms
    if is_hybrid():
        from src.data import allocation_hybrid

        return _terms_from_rows(terms, allocation_hybrid.commercial_terms_rows(customer_ids))
    cur.execute(
        """
        SELECT customer_id, customer_tier, late_penalty_pct_per_day,
               penalty_cap_pct, grace_days, line_stop_clause, is_synthetic
        FROM scm.customer_commercial_terms
        WHERE customer_id = ANY(%s);
        """,
        (customer_ids,),
    )
    return _terms_from_rows(terms, cur.fetchall())


def _terms_from_rows(terms: dict[str, CommercialTerms | None], rows: Any) -> dict[str, CommercialTerms | None]:
    for tr in rows:
        terms[tr["customer_id"]] = CommercialTerms(
            customer_id=tr["customer_id"],
            customer_tier=tr["customer_tier"],
            late_penalty_pct_per_day=to_decimal(tr["late_penalty_pct_per_day"]),
            penalty_cap_pct=to_decimal(tr["penalty_cap_pct"]),
            grace_days=int(tr["grace_days"]),
            line_stop_clause=bool(tr["line_stop_clause"]),
            is_synthetic=bool(tr["is_synthetic"]),
        )
    return terms


def _load_active_work_order_orders(cur: psycopg.Cursor[Any]) -> set[str]:
    if is_hybrid():
        from src.data import allocation_hybrid

        return allocation_hybrid.active_work_order_orders(ACTIVE_WORK_ORDER_STATUSES)
    cur.execute(
        """
        SELECT DISTINCT order_id
        FROM scm.production_work_orders
        WHERE status = ANY(%s) AND order_id IS NOT NULL;
        """,
        (list(ACTIVE_WORK_ORDER_STATUSES),),
    )
    return {str(r["order_id"]) for r in cur.fetchall() if r["order_id"]}


def _load_donor_order_headers(
    cur: psycopg.Cursor[Any],
    donor_oids: list[str],
    plant_id: str,
    as_of_date: date,
) -> dict[str, dict[str, Any]]:
    """Fetch order metadata & ordered qty for donor orders from scm.customer_orders and public.customer_orders."""
    if not donor_oids:
        return {}
    if is_hybrid():
        from src.data import allocation_hybrid

        return allocation_hybrid.donor_order_headers(donor_oids, plant_id)
    out: dict[str, dict[str, Any]] = {}
    cur.execute(
        """
        SELECT co.order_id, co.customer_id,
               COALESCE(NULLIF(TRIM(co.priority), ''), 'normal') AS priority,
               COALESCE(co.total_amount, 0) AS total_amount,
               co.requested_date,
               COALESCE(co.status, 'confirmed') AS status,
               COALESCE(NULLIF(TRIM(co.plant_id), ''), %s) AS plant_id,
               COALESCE((SELECT SUM(coi.quantity) FROM scm.customer_order_items coi WHERE coi.order_id = co.order_id), 0) AS total_qty
        FROM scm.customer_orders co
        WHERE co.order_id = ANY(%s);
        """,
        (plant_id, donor_oids),
    )
    for r in cur.fetchall():
        out[r["order_id"]] = dict(r)

    missing = [oid for oid in donor_oids if oid not in out]
    if missing:
        cur.execute(
            """
            SELECT COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) AS order_id,
                   COALESCE(NULLIF(TRIM(co.customer_id), ''), NULLIF(TRIM(co.client_name), ''), co.order_id) AS customer_id,
                   COALESCE(NULLIF(TRIM(co.priority), ''), 'normal') AS priority,
                   COALESCE(co.total_amount, 0) AS total_amount,
                   co.requested_date,
                   COALESCE(co.status, 'extracted') AS status,
                   COALESCE(NULLIF(TRIM(co.plant_id), ''), %s) AS plant_id,
                   COALESCE((SELECT SUM(coi.quantity) FROM public.customer_order_items coi WHERE coi.order_fk_id = co.id), 0) AS total_qty
            FROM public.customer_orders co
            WHERE co.email_message_id IS NOT NULL
              AND COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) = ANY(%s);
            """,
            (plant_id, missing),
        )
        for r in cur.fetchall():
            out[r["order_id"]] = dict(r)
    return out


def _load_donor_reservations(
    cur: psycopg.Cursor[Any],
    product_ids: list[str],
    material_ids: list[str],
    exclude_order_id: str,
    plant_id: str,
    as_of_date: date,
    cost_params: CostParams,
) -> tuple[dict[str, list[DonorReservation]], dict[str, list[DonorReservation]], dict[str, CommercialTerms | None]]:
    fg_raw: list[dict[str, Any]] = []
    rm_raw: list[dict[str, Any]] = []
    if is_hybrid():
        from src.data import allocation_hybrid

        fg_raw, rm_raw = allocation_hybrid.donor_reservation_rows(product_ids, material_ids, exclude_order_id, plant_id)
    elif product_ids:
        cur.execute(
            """
            SELECT r.reservation_id, fg.product_id, r.fg_stock_id::text AS stock_ref_id,
                   fg.plant_id, r.order_id, r.quantity, r.reservation_type,
                   r.expires_at, r.released_at
            FROM scm.fg_reservations r
            JOIN scm.finished_goods_stock fg ON fg.fg_stock_id = r.fg_stock_id
            WHERE fg.product_id = ANY(%s)
              AND fg.plant_id = %s
              AND r.order_id <> %s
              AND r.released_at IS NULL
              AND (r.expires_at IS NULL OR r.expires_at > now());
            """,
            (product_ids, plant_id, exclude_order_id),
        )
        fg_raw = [dict(r) for r in cur.fetchall()]

    if material_ids and not is_hybrid():
        cur.execute(
            """
            SELECT r.reservation_id, s.material_id, r.stock_id AS stock_ref_id,
                   s.plant_id, r.order_id, r.quantity, r.reservation_type,
                   r.expires_at, r.released_at
            FROM scm.stock_reservations r
            JOIN scm.inventory_stock s ON s.stock_id = r.stock_id
            WHERE s.material_id = ANY(%s)
              AND s.plant_id = %s
              AND r.order_id <> %s
              AND r.released_at IS NULL
              AND (r.expires_at IS NULL OR r.expires_at > now());
            """,
            (material_ids, plant_id, exclude_order_id),
        )
        rm_raw = [dict(r) for r in cur.fetchall()]

    donor_oids = sorted({r["order_id"] for r in [*fg_raw, *rm_raw] if r.get("order_id")})
    if not donor_oids:
        return {}, {}, {}

    headers = _load_donor_order_headers(cur, donor_oids, plant_id, as_of_date)
    active_pwo_orders = _load_active_work_order_orders(cur)
    cust_ids = sorted({str(h["customer_id"]) for h in headers.values() if h.get("customer_id")})
    terms_map = _load_commercial_terms(cur, cust_ids)

    urgency_cache: dict[str, Decimal] = {}
    for oid, hdr in headers.items():
        cid = str(hdr["customer_id"] or oid)
        req_d = parse_date(hdr.get("requested_date")) or (as_of_date + timedelta(days=30))
        prof = OrderProfile(
            order_id=oid,
            customer_id=cid,
            plant_id=str(hdr.get("plant_id") or plant_id),
            priority=str(hdr.get("priority") or "normal"),
            total_amount=to_decimal(hdr.get("total_amount")),
            requested_date=req_d,
            ordered_qty=max(Decimal(1), to_decimal(hdr.get("total_qty"), Decimal(1))),
            status=str(hdr.get("status") or "confirmed"),
        )
        urgency_cache[oid] = to_decimal(compute_order_urgency(prof, cost_params, terms_map.get(cid))["daily_cost"])

    fg_donors: dict[str, list[DonorReservation]] = defaultdict(list)
    for r in fg_raw:
        oid = r["order_id"]
        hdr = headers.get(oid, {})
        st = str(hdr.get("status") or "confirmed").lower()
        fg_donors[r["product_id"]].append(
            DonorReservation(
                reservation_id=r["reservation_id"],
                resource_type="fg",
                resource_id=r["product_id"],
                stock_ref_id=r["stock_ref_id"],
                plant_id=r["plant_id"],
                order_id=oid,
                customer_id=str(hdr.get("customer_id") or oid),
                order_status=st,
                order_priority=str(hdr.get("priority") or "normal"),
                order_total_amount=to_decimal(hdr.get("total_amount")),
                order_requested_date=parse_date(hdr.get("requested_date")) or (as_of_date + timedelta(days=30)),
                order_total_qty=max(Decimal(1), to_decimal(hdr.get("total_qty"), Decimal(1))),
                reservation_type=str(r["reservation_type"] or "soft").lower(),
                quantity=to_decimal(r["quantity"]),
                expires_at=r["expires_at"],
                released_at=r["released_at"],
                has_active_work_order=oid in active_pwo_orders,
                has_booked_shipment_or_picking=st in STARTED_OR_CLOSED_STATUSES or st in {"picking", "booked"},
                urgency_daily=urgency_cache.get(oid, Decimal(0)),
            )
        )

    rm_donors: dict[str, list[DonorReservation]] = defaultdict(list)
    for r in rm_raw:
        oid = r["order_id"]
        hdr = headers.get(oid, {})
        st = str(hdr.get("status") or "confirmed").lower()
        rm_donors[r["material_id"]].append(
            DonorReservation(
                reservation_id=r["reservation_id"],
                resource_type="rm",
                resource_id=r["material_id"],
                stock_ref_id=r["stock_ref_id"],
                plant_id=r["plant_id"],
                order_id=oid,
                customer_id=str(hdr.get("customer_id") or oid),
                order_status=st,
                order_priority=str(hdr.get("priority") or "normal"),
                order_total_amount=to_decimal(hdr.get("total_amount")),
                order_requested_date=parse_date(hdr.get("requested_date")) or (as_of_date + timedelta(days=30)),
                order_total_qty=max(Decimal(1), to_decimal(hdr.get("total_qty"), Decimal(1))),
                reservation_type=str(r["reservation_type"] or "soft").lower(),
                quantity=to_decimal(r["quantity"]),
                expires_at=r["expires_at"],
                released_at=r["released_at"],
                has_active_work_order=oid in active_pwo_orders,
                has_booked_shipment_or_picking=st in STARTED_OR_CLOSED_STATUSES or st in {"picking", "booked"},
                urgency_daily=urgency_cache.get(oid, Decimal(0)),
            )
        )

    return fg_donors, rm_donors, terms_map


def _load_inbound_etas(
    cur: psycopg.Cursor[Any],
    product_ids: list[str],
    material_ids: list[str],
    plant_id: str,
) -> tuple[dict[str, date | None], dict[str, date | None]]:
    rm_eta: dict[str, date | None] = {m: None for m in material_ids}
    fg_eta: dict[str, date | None] = {p: None for p in product_ids}
    if is_hybrid():
        from src.data import allocation_hybrid

        for r in allocation_hybrid.inbound_po_rows(material_ids, plant_id, ACTIVE_PO_STATUSES):
            d = parse_date(r["delayed_eta"]) or parse_date(r["asn_eta"]) or parse_date(r["promised_date"])
            cur_eta = rm_eta.get(r["material_id"])
            if d is not None and (cur_eta is None or d < cur_eta):
                rm_eta[r["material_id"]] = d
        for w in allocation_hybrid.fg_work_order_rows(product_ids, plant_id):
            d = parse_date(w["eta_date"])
            cur_feta = fg_eta.get(w["product_id"])
            if d is not None and (cur_feta is None or d < cur_feta):
                fg_eta[w["product_id"]] = d
        return fg_eta, rm_eta
    if material_ids:
        cur.execute(
            """
            SELECT pol.material_id,
                   COALESCE(sde.new_date, a.eta, pol.promised_date) AS eff_eta
            FROM scm.purchase_order_lines pol
            JOIN scm.purchase_orders po ON po.po_id = pol.po_id
            LEFT JOIN scm.asn_lines al ON al.po_line_id = pol.po_line_id
            LEFT JOIN scm.asns a ON a.asn_id = al.asn_id
            LEFT JOIN LATERAL (
                SELECT new_date FROM scm.supplier_delay_events s
                WHERE s.po_id = po.po_id
                ORDER BY s.created_at DESC, s.event_id DESC LIMIT 1
            ) sde ON TRUE
            WHERE pol.material_id = ANY(%s)
              AND COALESCE(pol.plant_id, po.plant_id) = %s
              AND po.status = ANY(%s);
            """,
            (material_ids, plant_id, list(ACTIVE_PO_STATUSES)),
        )
        for r in cur.fetchall():
            d = parse_date(r["eff_eta"])
            mid = r["material_id"]
            cur_eta = rm_eta.get(mid)
            if d is not None and (cur_eta is None or d < cur_eta):
                rm_eta[mid] = d

    if product_ids:
        cur.execute(
            """
            SELECT b.product_id, COALESCE(pwo.finish_date, pwo.target_date) AS eta_date
            FROM scm.production_work_orders pwo
            JOIN scm.bill_of_materials b ON b.bom_id = pwo.bom_id
            WHERE b.product_id = ANY(%s)
              AND COALESCE(NULLIF(TRIM(pwo.plant_id), ''), %s) = %s
              AND pwo.status IN ('planned', 'in_progress');
            """,
            (product_ids, plant_id, plant_id),
        )
        for r in cur.fetchall():
            d = parse_date(r["eta_date"])
            pid = r["product_id"]
            cur_feta = fg_eta.get(pid)
            if d is not None and (cur_feta is None or d < cur_feta):
                fg_eta[pid] = d
    return fg_eta, rm_eta


def _load_cooldown_blocked_donors(
    cur: psycopg.Cursor[Any],
    new_order_id: str,
    cooldown_hours: int,
) -> set[str]:
    """Return recipient order_ids that received stock displaced from `new_order_id` within cooldown."""
    if cooldown_hours <= 0:
        return set()
    if is_hybrid():
        from src.data import allocation_hybrid

        return allocation_hybrid.cooldown_blocked_recipients(new_order_id, cooldown_hours)
    cur.execute(
        """
        SELECT DISTINCT ae_in.order_id AS recipient_order_id
        FROM scm.allocation_events ae_in
        JOIN scm.allocation_events ae_out
          ON ae_out.proposal_id = ae_in.proposal_id
         AND ae_out.event_type = 'reallocated_out'
         AND ae_out.order_id = %s
        WHERE ae_in.event_type = 'reallocated_in'
          AND ae_in.order_id <> %s
          AND ae_in.created_at >= now() - (%s || ' hours')::interval;
        """,
        (new_order_id, new_order_id, str(int(cooldown_hours))),
    )
    return {str(r["recipient_order_id"]) for r in cur.fetchall() if r.get("recipient_order_id")}


def build_item_lots(
    *,
    order_id: str,
    order_item_id: str,
    product_id: str,
    origin_wh: str,
    bom_id: str | None,
    l1_qty: Decimal,
    l2_qty: Decimal = Decimal(0),
    l3_qty: Decimal = Decimal(0),
    l4_qty: Decimal = Decimal(0),
    l5_qty: Decimal = Decimal(0),
    l2_moves: list[PreemptionMove] | None = None,
    l4_moves: list[PreemptionMove] | None = None,
    l2_proposal_id: str | None = None,
    l4_proposal_id: str | None = None,
    shortfalls: list[dict[str, Any]] | None = None,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Build deterministic S1..S5 InventoryLot dicts for a single order line."""
    lots: list[dict[str, Any]] = []
    dry_flags = ["dry_run"] if dry_run else []

    if l1_qty > 0:
        lots.append({
            "lot_id": f"LOT-{order_id}-{order_item_id}-S1",
            "order_item_id": order_item_id,
            "product_id": product_id,
            "qty": float(l1_qty),
            "source": "S1_free_fg",
            "status": "allocated",
            "fg_origin_warehouse_id": origin_wh,
            "bom_id": None,
            "reserved_refs": [],
            "donor_orders": [],
            "proposal_id": None,
            "shortfalls": [],
            "next_agents": ["transport"],
            "flags": list(dry_flags),
        })

    if l2_qty > 0:
        m2 = list(l2_moves or [])
        tier2 = "A" if (m2 and all(m.tier == "A" for m in m2)) else "B"
        lots.append({
            "lot_id": f"LOT-{order_id}-{order_item_id}-S2",
            "order_item_id": order_item_id,
            "product_id": product_id,
            "qty": float(l2_qty),
            "source": "S2_fg_reallocation",
            "status": "pending_planner_approval",
            "fg_origin_warehouse_id": origin_wh,
            "bom_id": None,
            "reserved_refs": [],
            "donor_orders": sorted({m.donor_order_id for m in m2}),
            "proposal_id": l2_proposal_id,
            "shortfalls": [],
            "next_agents": ["transport"],
            "flags": ["reallocation_pending", f"donor_impact_tier_{tier2}"] + dry_flags,
        })

    if l3_qty > 0:
        lots.append({
            "lot_id": f"LOT-{order_id}-{order_item_id}-S3",
            "order_item_id": order_item_id,
            "product_id": product_id,
            "qty": float(l3_qty),
            "source": "S3_free_rm",
            "status": "allocated",
            "fg_origin_warehouse_id": None,
            "bom_id": bom_id,
            "reserved_refs": [],
            "donor_orders": [],
            "proposal_id": None,
            "shortfalls": [],
            "next_agents": ["production_planning", "transport"],
            "flags": list(dry_flags),
        })

    if l4_qty > 0:
        m4 = list(l4_moves or [])
        tier4 = "A" if (m4 and all(m.tier == "A" for m in m4)) else "B"
        lots.append({
            "lot_id": f"LOT-{order_id}-{order_item_id}-S4",
            "order_item_id": order_item_id,
            "product_id": product_id,
            "qty": float(l4_qty),
            "source": "S4_rm_reallocation",
            "status": "pending_planner_approval",
            "fg_origin_warehouse_id": None,
            "bom_id": bom_id,
            "reserved_refs": [],
            "donor_orders": sorted({m.donor_order_id for m in m4}),
            "proposal_id": l4_proposal_id,
            "shortfalls": [],
            "next_agents": ["production_planning", "transport"],
            "flags": ["reallocation_pending", f"donor_impact_tier_{tier4}"] + dry_flags,
        })

    if l5_qty > 0:
        sf_items = [
            {
                "material_id": str(sf["material_id"]),
                "qty": float(sf.get("short_qty", sf.get("qty", 0))),
                "uom": str(sf.get("uom") or "PC"),
                "need_by_date": str(sf["need_by_date"]),
            }
            for sf in (shortfalls or [])
        ]
        lots.append({
            "lot_id": f"LOT-{order_id}-{order_item_id}-S5",
            "order_item_id": order_item_id,
            "product_id": product_id,
            "qty": float(l5_qty),
            "source": "S5_purchase",
            "status": "shortfall",
            "fg_origin_warehouse_id": None,
            "bom_id": bom_id,
            "reserved_refs": [],
            "donor_orders": [],
            "proposal_id": None,
            "shortfalls": sf_items,
            "next_agents": ["rfq", "production_planning", "transport"],
            "flags": ["procurement_required"] + dry_flags,
        })

    return lots


def _serialize_econ(econ: dict[str, Any] | None) -> dict[str, Any] | None:
    if not econ:
        return econ
    return {
        k: (float(v) if isinstance(v, Decimal) else v)
        for k, v in econ.items()
    }


def _persist_ladder_proposal(
    cur: psycopg.Cursor[Any],
    plant_id: str,
    as_of_date: date,
    new_order_id: str,
    ladder_step: str,
    moves: list[PreemptionMove],
    l1_fg_reserved_qty: Decimal = Decimal(0),
    l3_rm_reserved_by_mat: dict[str, Decimal] | None = None,
) -> dict[str, Any]:
    """Create (or idempotently reuse) a pending_approval conflict + proposal for L2/L4 preemption."""
    settings = get_settings()
    if settings.auto_approve_max_value > 0:
        raise RuntimeError("Configuration violation: AUTO_APPROVE_MAX_VALUE must remain 0.")

    resource_ids = sorted({m.resource_id for m in moves})
    if ladder_step == "L2":
        conf_res_ids = [f"{FG_RESOURCE_PREFIX}{rid}" for rid in resource_ids]
        trigger = "ladder_l2_fg"
    else:
        conf_res_ids = resource_ids
        trigger = "ladder_l4_rm"

    donor_orders = sorted({m.donor_order_id for m in moves})
    comp_orders = sorted({new_order_id, *donor_orders})
    oset_hash = compute_orderset_hash(plant_id, conf_res_ids, comp_orders)

    if is_hybrid():
        from src.data import allocation_hybrid

        hit = next((c for c in allocation_hybrid.active_conflicts(plant_id) if c["orderset_hash"] == oset_hash), None)
        if hit:
            cid = hit["conflict_id"]
            pend = allocation_hybrid.proposals_for_conflict(cid, ("pending_approval",))
            if pend:
                return {"conflict_id": cid, "proposal_id": pend[0]["proposal_id"], "reused": True}
        else:
            cid = f"CONF-{ladder_step}-{oset_hash[:8].upper()}-{uuid.uuid4().hex[:4].upper()}"
            allocation_hybrid.create_conflict(cid, plant_id, conf_res_ids, comp_orders, oset_hash, trigger, "proposal_ready")
        return _ladder_proposal_options(cur, cid, plant_id, as_of_date, new_order_id, ladder_step, moves, conf_res_ids,
                                        donor_orders, l1_fg_reserved_qty, l3_rm_reserved_by_mat)

    cur.execute(
        """
        SELECT conflict_id, status
        FROM scm.allocation_conflicts
        WHERE plant_id = %s AND orderset_hash = %s
          AND status IN ('open', 'proposal_ready')
        LIMIT 1;
        """,
        (plant_id, oset_hash),
    )
    existing_conf = cur.fetchone()
    if existing_conf:
        cid = existing_conf["conflict_id"]
        cur.execute(
            """
            SELECT proposal_id, status
            FROM scm.allocation_proposals
            WHERE conflict_id = %s AND status = 'pending_approval'
            ORDER BY created_at DESC LIMIT 1;
            """,
            (cid,),
        )
        existing_prop = cur.fetchone()
        if existing_prop:
            return {"conflict_id": cid, "proposal_id": existing_prop["proposal_id"], "reused": True}
    else:
        cid = f"CONF-{ladder_step}-{oset_hash[:8].upper()}-{uuid.uuid4().hex[:4].upper()}"
        cur.execute(
            """
            INSERT INTO scm.allocation_conflicts (
                conflict_id, plant_id, material_ids, order_ids, orderset_hash, trigger, status, detected_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, 'proposal_ready', now(), now());
            """,
            (cid, plant_id, conf_res_ids, comp_orders, oset_hash, trigger),
        )
    return _ladder_proposal_options(cur, cid, plant_id, as_of_date, new_order_id, ladder_step, moves, conf_res_ids,
                                    donor_orders, l1_fg_reserved_qty, l3_rm_reserved_by_mat)


def _ladder_proposal_options(
    cur: Any, cid: str, plant_id: str, as_of_date: date, new_order_id: str, ladder_step: str,
    moves: list[PreemptionMove], conf_res_ids: list[str], donor_orders: list[str],
    l1_fg_reserved_qty: Decimal, l3_rm_reserved_by_mat: dict[str, Decimal] | None,
) -> dict[str, Any]:
    """Price O0 (keep) vs O1 (preempt) on the shared conflict context and store the pending proposal."""
    settings = get_settings()
    # Build ConflictContext using the shared v3 context builder so approval verification matches 1:1
    ctx, _ = build_conflict_context(cur, cid, as_of_date)

    taken_by_donor_res: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    taken_by_res: dict[str, Decimal] = defaultdict(Decimal)
    for m in moves:
        res_key = f"{FG_RESOURCE_PREFIX}{m.resource_id}" if ladder_step == "L2" else m.resource_id
        taken_by_donor_res[(m.donor_order_id, res_key)] += m.take_qty
        taken_by_res[res_key] += m.take_qty

    order_map = {o.order_id: o for o in ctx.orders}
    o0_allocs: list[dict[str, Any]] = []
    o1_allocs: list[dict[str, Any]] = []

    for res_key in conf_res_ids:
        pool_total = ctx.movable_pool.get(res_key, Decimal(0))
        # Option O0: keep status quo (every donor keeps current soft_held; new order keeps current soft/free minus preemption)
        sum_donor_keep = Decimal(0)
        for oid in donor_orders:
            ord_obj = order_map.get(oid)
            if not ord_obj or res_key not in ord_obj.material_demands:
                continue
            dem = ord_obj.material_demands[res_key]
            cur_soft = min(dem, ord_obj.soft_held.get(res_key, Decimal(0)))
            o0_allocs.append({
                "order_id": oid,
                "material_id": res_key,
                "from_stock_qty": float(cur_soft),
                "substitute": None,
                "shortfall_qty": float(max(Decimal(0), dem - cur_soft)),
            })
            take = min(cur_soft, taken_by_donor_res.get((oid, res_key), Decimal(0)))
            donor_keep_after = cur_soft - take
            sum_donor_keep += donor_keep_after
            o1_allocs.append({
                "order_id": oid,
                "material_id": res_key,
                "from_stock_qty": float(donor_keep_after),
                "substitute": None,
                "shortfall_qty": float(max(Decimal(0), dem - donor_keep_after)),
            })

        new_ord_obj = order_map.get(new_order_id)
        if new_ord_obj and res_key in new_ord_obj.material_demands:
            ndem = new_ord_obj.material_demands[res_key]
            if ladder_step == "L2":
                new_base = min(ndem, l1_fg_reserved_qty)
            else:
                new_base = min(ndem, (l3_rm_reserved_by_mat or {}).get(res_key, Decimal(0)))
            o0_new_qty = min(ndem, new_base)
            o0_allocs.append({
                "order_id": new_order_id,
                "material_id": res_key,
                "from_stock_qty": float(o0_new_qty),
                "substitute": None,
                "shortfall_qty": float(max(Decimal(0), ndem - o0_new_qty)),
            })
            avail_for_new = max(Decimal(0), pool_total - sum_donor_keep)
            o1_new_qty = min(ndem, avail_for_new)
            o1_allocs.append({
                "order_id": new_order_id,
                "material_id": res_key,
                "from_stock_qty": float(o1_new_qty),
                "substitute": None,
                "shortfall_qty": float(max(Decimal(0), ndem - o1_new_qty)),
            })

    ev0 = evaluate_allocation_option(ctx, o0_allocs)
    ev1 = evaluate_allocation_option(ctx, o1_allocs)
    if not ev1["valid"]:
        raise RuntimeError(f"Internal ladder proposal validation failed for {cid}: {ev1['errors']}")

    sig_parts = []
    for mid in sorted(ctx.movable_pool.keys()):
        eta_val = ctx.inbound_eta.get(mid)
        sig_parts.append(f"{mid}:{ctx.movable_pool[mid]}:{eta_val.isoformat() if eta_val else 'NONE'}")
    pool_sig = "|".join(sig_parts)

    tier_val = "A" if all(m.tier == "A" for m in moves) else "B"
    max_impact = max((int(m.donor_impact_days) for m in moves), default=0)
    move_impacts = [
        {
            "donor_order_id": m.donor_order_id,
            "donor_reservation_id": m.donor_reservation_id,
            "resource_id": m.resource_id,
            "take_qty": float(m.take_qty),
            "tier": m.tier,
            "donor_impact_days": int(m.donor_impact_days),
            "estimated_refill_date": m.estimated_refill_date.isoformat() if m.estimated_refill_date else None,
        }
        for m in moves
    ]

    options = [
        {
            "option_id": "O0",
            "label": "keep_existing_reservations",
            "allocations": o0_allocs,
            "total_cost": float(to_decimal(ev0["total_cost"]).quantize(Decimal("0.01"))),
            "delay_days": ev0.get("delay_days", {}),
        },
        {
            "option_id": "O1",
            "label": f"ladder_{ladder_step.lower()}_preemption",
            "allocations": o1_allocs,
            "total_cost": float(to_decimal(ev1["total_cost"]).quantize(Decimal("0.01"))),
            "delay_days": ev1.get("delay_days", {}),
            "tier": tier_val,
            "donor_impact_days": max_impact,
            "moves": move_impacts,
        },
    ]
    pid = f"PROP-{ladder_step}-{uuid.uuid4().hex[:10].upper()}"
    expires_at = datetime.now(UTC) + timedelta(hours=settings.proposal_ttl_hours)
    rationale = (
        f"Ladder step {ladder_step} (Tier {tier_val}, max donor_impact_days={max_impact}) "
        f"recommends preempting {', '.join(donor_orders)} in favor of urgent order "
        f"{new_order_id}; awaits planner approval."
    )
    if is_hybrid():
        from src.data import allocation_hybrid

        allocation_hybrid.create_proposal({
            "proposal_id": pid, "conflict_id": cid, "status": "pending_approval", "options": options,
            "recommended_option": "O1",
            "baselines": {"pool_sig": pool_sig, "do_nothing_cost": float(to_decimal(ev0["total_cost"]).quantize(Decimal("0.01")))},
            "risk_signals": [], "verifier_report": {"verified": True, "errors": [], "source": "ladder_deterministic"},
            "rationale": rationale, "mode": "ladder_deterministic", "prompt_version": "ladder_v1",
            "model_id": "deterministic", "expires_at": expires_at})
        return {"conflict_id": cid, "proposal_id": pid, "reused": False}
    cur.execute(
        """
        INSERT INTO scm.allocation_proposals (
            proposal_id, conflict_id, status, options, recommended_option,
            baselines, risk_signals, verifier_report, rationale, mode,
            prompt_version, model_id, expires_at
        )
        VALUES (%s, %s, 'pending_approval', %s::jsonb, 'O1', %s::jsonb, '[]'::jsonb, %s::jsonb, %s, 'ladder_deterministic', 'ladder_v1', 'deterministic', %s);
        """,
        (
            pid,
            cid,
            json.dumps(options),
            json.dumps({"pool_sig": pool_sig, "do_nothing_cost": float(to_decimal(ev0["total_cost"]).quantize(Decimal("0.01")))}),
            json.dumps({"verified": True, "errors": [], "source": "ladder_deterministic"}),
            rationale,
            expires_at,
        ),
    )
    return {"conflict_id": cid, "proposal_id": pid, "reused": False}


@contextmanager
def _write_cursor(plant_id: str) -> Iterator[Any]:
    """Transaction for persisting ladder proposals; in hybrid mode the per-plant conflict lock and no cursor."""
    if is_hybrid():
        from src.data.redis_lock import named_lock

        with named_lock(f"conflicts:{plant_id}"):
            yield None
        return
    from src.mcp_servers.inventory_server import get_inv_connection

    with get_inv_connection() as wconn, wconn.transaction(), wconn.cursor(row_factory=dict_row) as wcur:
        yield wcur


def apply_allocation_ladder(
    read_cur: Any,  # None in hybrid mode
    payload: dict[str, Any],
    snapshot: EvaluationSnapshot,
    order_line_inputs: list[OrderLineInput],
    base_overall_route: RouteType,
    base_items_payload: list[dict[str, Any]],
    base_handoffs: dict[str, list[str]],
    base_warnings: list[str],
) -> tuple[RouteType, list[dict[str, Any]], dict[str, list[str]], list[str], dict[str, Any]]:
    """Run L1->L5 ladder across order lines and create pending_approval L2/L4 proposals when justified."""
    settings = get_settings()
    order_id = str(payload["order_id"])
    source = str(payload.get("source") or "dataset")
    plant_id = str(payload["plant_id"])
    as_of_date = snapshot.as_of
    dry_run = bool(payload.get("dry_run", False))
    skips = {str(s).upper() for s in (payload.get("skip_ladder_steps") or [])}

    meta = _load_order_meta(read_cur, order_id, source)
    cost_params = _load_cost_params(read_cur)

    prod_ids = sorted({ln.product_id for ln in order_line_inputs if ln.product_id != "UNMAPPED"})
    mat_ids_set: set[str] = set()
    for pid in prod_ids:
        for b in snapshot.boms.get(pid, []):
            if b.is_active:
                for bi in b.items:
                    mat_ids_set.add(bi.material_id)
    mat_ids = sorted(mat_ids_set)

    new_terms_map = _load_commercial_terms(read_cur, [meta["customer_id"]])
    new_terms = new_terms_map.get(meta["customer_id"])
    fg_donors, rm_donors, donor_terms = _load_donor_reservations(
        read_cur, prod_ids, mat_ids, order_id, plant_id, as_of_date, cost_params
    )
    fg_eta_map, rm_eta_map = _load_inbound_etas(read_cur, prod_ids, mat_ids, plant_id)
    blocked_donor_orders = _load_cooldown_blocked_donors(
        read_cur, order_id, settings.reallocation_cooldown_hours
    )

    # Mutable copies of snapshot buckets so multi-line free L1/L3 consumption carries accurately across lines
    mut_fg = [
        FGStockBucket(
            fg_stock_id=b.fg_stock_id,
            product_id=b.product_id,
            location_id=b.location_id,
            plant_id=b.plant_id,
            on_hand=b.on_hand,
            allocated=b.allocated,
            reserved=b.reserved,
            damaged_rejected=b.damaged_rejected,
            blocked=b.blocked,
            qc_hold=b.qc_hold,
            in_transit=b.in_transit,
        )
        for b in snapshot.fg_stock
    ]
    mut_rm = [
        StockBucket(
            stock_id=b.stock_id,
            location_id=b.location_id,
            material_id=b.material_id,
            lot_id=b.lot_id,
            on_hand=b.on_hand,
            allocated=b.allocated,
            reserved=b.reserved,
            damaged_rejected=b.damaged_rejected,
            blocked=b.blocked,
            qc_hold=b.qc_hold,
            in_transit=b.in_transit,
            plant_id=b.plant_id,
            expiry_date=b.expiry_date,
        )
        for b in snapshot.rm_stock
    ]

    total_ordered_qty = sum((ln.ordered_qty for ln in order_line_inputs), Decimal(0)) or Decimal(1)
    first_req = order_line_inputs[0].requested_date if order_line_inputs else (meta["requested_date"] or as_of_date + timedelta(days=30))
    order_profile = OrderProfile(
        order_id=order_id,
        customer_id=meta["customer_id"],
        plant_id=plant_id,
        priority=meta["priority"],
        total_amount=meta["total_amount"],
        requested_date=first_req,
        ordered_qty=total_ordered_qty,
        status=meta["status"],
    )

    if is_hybrid():
        from src.engine.inventory_engine import origin_warehouse_for

        origin_wh = origin_warehouse_for(plant_id)
    else:
        origin_wh = "W02" if plant_id == "P01" else "W04"
    new_items: list[dict[str, Any]] = []
    new_lots: list[dict[str, Any]] = []
    new_handoffs: dict[str, list[str]] = {"logistics": [], "production_planning": [], "rfq": []}
    all_ladder_steps: list[dict[str, Any]] = []
    pending_reallocations: list[dict[str, Any]] = []
    item_routes: set[str] = set()
    first_urgency: dict[str, Any] | None = None
    min_slack: int | None = None


    for idx, ln in enumerate(order_line_inputs):
        base_item = base_items_payload[idx] if idx < len(base_items_payload) else {}
        structural_excs = [
            e
            for e in (base_item.get("exceptions") or [])
            if "product_unmapped" in str(e) or "bom_missing" in str(e)
        ]
        if structural_excs or ln.product_id == "UNMAPPED":
            new_items.append(base_item)
            item_routes.add("exception")
            continue

        snap_view = EvaluationSnapshot(
            plant_id=snapshot.plant_id,
            as_of=snapshot.as_of,
            fg_stock=mut_fg,
            rm_stock=mut_rm,
            boms=snapshot.boms,
            material_names=snapshot.material_names,
            material_uoms=snapshot.material_uoms,
            supplier_approved_materials=snapshot.supplier_approved_materials,
            production_lead_days=settings.production_lead_days,
            buffer_days=settings.buffer_days,
        )
        item_ctx = LadderItemContext(
            line=ln,
            snapshot=snap_view,
            fg_donors=fg_donors.get(ln.product_id, []),
            rm_donors_by_mat=rm_donors,
            donor_terms=donor_terms,
            fg_replenish_eta=fg_eta_map.get(ln.product_id),
            rm_inbound_eta=rm_eta_map,
            blocked_donor_orders=blocked_donor_orders,
        )
        lres = evaluate_item_ladder(
            item_ctx=item_ctx,
            order_profile=order_profile,
            new_terms=new_terms,
            cost_params=cost_params,
            as_of_date=as_of_date,
            production_lead_days=settings.production_lead_days,
            buffer_days=settings.buffer_days,
            allow_hard_reallocation=settings.allow_hard_reallocation,
            preempt_min_saving_pct=to_decimal(settings.preempt_min_saving_pct, Decimal("5.0")),
            skip_steps=skips,
        )
        if first_urgency is None:
            first_urgency = {
                **lres["urgency"],
                "daily_cost": float(lres["urgency"]["daily_cost"]),
                "day_1_cost": float(lres["urgency"]["day_1_cost"]),
                "tier_weight": float(lres["urgency"]["tier_weight"]),
                "priority_weight": float(lres["urgency"]["priority_weight"]),
            }
        slk = int(lres["slack_days"])
        min_slack = slk if min_slack is None else min(min_slack, slk)

        # Deduct L1 free FG from mut_fg for subsequent lines
        l1_qty = to_decimal(lres["l1_qty"])
        rem_fg = l1_qty
        free_fg_avail = Decimal(0)
        for fb in mut_fg:
            if fb.product_id == ln.product_id and fb.plant_id == plant_id:
                free_fg_avail += fb.net_available
                take_f = min(rem_fg, fb.net_available)
                if take_f > 0:
                    fb.reserved += take_f
                    rem_fg -= take_f

        # Deduct L3 free RM from mut_rm so subsequent lines see reduced free stock
        l3_qty = to_decimal(lres["l3_qty"])
        rm_reserved_by_mat: dict[str, Decimal] = {}
        for rm_entry in lres["rm_reservations"]:
            mid = rm_entry["material_id"]
            rqty = to_decimal(rm_entry["qty"])
            rm_reserved_by_mat[mid] = rm_reserved_by_mat.get(mid, Decimal(0)) + rqty
            rem_m = rqty
            for mb in sorted(
                [b for b in mut_rm if b.material_id == mid and b.plant_id == plant_id],
                key=lambda b: (b.expiry_date or date.max, b.stock_id),
            ):
                if rem_m <= 0:
                    break
                take_m = min(rem_m, mb.net_available)
                if take_m > 0:
                    mb.reserved += take_m
                    rem_m -= take_m

        # Persist pending_approval proposals for L2 and L4 when live (not dry_run)
        l2_moves: list[PreemptionMove] = lres["l2_result"]["moves"]
        l4_moves: list[PreemptionMove] = lres["l4_result"]["moves"]
        l2_prop_id: str | None = None
        l4_prop_id: str | None = None
        if not dry_run and (l2_moves or l4_moves):
            with _write_cursor(plant_id) as wcur:
                if l2_moves:
                    prop_info = _persist_ladder_proposal(
                        wcur,
                        plant_id,
                        as_of_date,
                        order_id,
                        "L2",
                        l2_moves,
                        l1_fg_reserved_qty=l1_qty,
                    )
                    l2_prop_id = prop_info["proposal_id"]
                    l2_tier = "A" if all(m.tier == "A" for m in l2_moves) else "B"
                    rec = {
                        "proposal_id": prop_info["proposal_id"],
                        "conflict_id": prop_info["conflict_id"],
                        "ladder_step": "L2",
                        "order_item_id": ln.order_item_id,
                        "resource_type": "fg",
                        "resource_id": ln.product_id,
                        "qty": float(lres["l2_qty"]),
                        "status": "pending_approval",
                        "tier": l2_tier,
                        "donor_impact_days": max((m.donor_impact_days for m in l2_moves), default=0),
                        "economics": _serialize_econ(lres["l2_result"]["economics"]),
                        "moves": [
                            {
                                "donor_order_id": m.donor_order_id,
                                "donor_reservation_id": m.donor_reservation_id,
                                "take_qty": float(m.take_qty),
                                "tier": m.tier,
                                "donor_impact_days": m.donor_impact_days,
                                "estimated_refill_date": m.estimated_refill_date.isoformat() if m.estimated_refill_date else None,
                            }
                            for m in l2_moves
                        ],
                    }
                    pending_reallocations.append(rec)
                    for st in lres["ladder_steps"]:
                        if st["step"] == "L2":
                            st["proposal_id"] = prop_info["proposal_id"]
                            st["conflict_id"] = prop_info["conflict_id"]

                if l4_moves:
                    prop_info = _persist_ladder_proposal(
                        wcur,
                        plant_id,
                        as_of_date,
                        order_id,
                        "L4",
                        l4_moves,
                        l3_rm_reserved_by_mat=rm_reserved_by_mat,
                    )
                    l4_prop_id = prop_info["proposal_id"]
                    l4_tier = "A" if all(m.tier == "A" for m in l4_moves) else "B"
                    rec = {
                        "proposal_id": prop_info["proposal_id"],
                        "conflict_id": prop_info["conflict_id"],
                        "ladder_step": "L4",
                        "order_item_id": ln.order_item_id,
                        "resource_type": "rm",
                        "resource_id": ",".join(sorted({m.resource_id for m in l4_moves})),
                        "qty": float(lres["l4_qty"]),
                        "status": "pending_approval",
                        "tier": l4_tier,
                        "donor_impact_days": max((m.donor_impact_days for m in l4_moves), default=0),
                        "economics": _serialize_econ(lres["l4_result"]["economics"]),
                        "moves": [
                            {
                                "donor_order_id": m.donor_order_id,
                                "donor_reservation_id": m.donor_reservation_id,
                                "material_id": m.resource_id,
                                "take_qty": float(m.take_qty),
                                "tier": m.tier,
                                "donor_impact_days": m.donor_impact_days,
                                "estimated_refill_date": m.estimated_refill_date.isoformat() if m.estimated_refill_date else None,
                            }
                            for m in l4_moves
                        ],
                    }
                    pending_reallocations.append(rec)
                    for st in lres["ladder_steps"]:
                        if st["step"] == "L4":
                            st["proposal_id"] = prop_info["proposal_id"]
                            st["conflict_id"] = prop_info["conflict_id"]

        for st in lres["ladder_steps"]:
            st_copy = dict(st)
            if st_copy.get("economics"):
                st_copy["economics"] = _serialize_econ(st_copy["economics"])
            all_ladder_steps.append({"order_item_id": ln.order_item_id, **st_copy})

        l5_qty = to_decimal(lres["l5_shortfall_qty"])
        new_lots.extend(
            build_item_lots(
                order_id=order_id,
                order_item_id=ln.order_item_id,
                product_id=ln.product_id,
                origin_wh=origin_wh,
                bom_id=lres["bom_id"],
                l1_qty=l1_qty,
                l2_qty=to_decimal(lres["l2_qty"]),
                l3_qty=l3_qty,
                l4_qty=to_decimal(lres["l4_qty"]),
                l5_qty=l5_qty,
                l2_moves=l2_moves,
                l4_moves=l4_moves,
                l2_proposal_id=l2_prop_id,
                l4_proposal_id=l4_prop_id,
                shortfalls=lres["shortfalls"],
                dry_run=dry_run,
            )
        )
        if lres["exceptions"]:
            ir_route = "exception"
        elif l1_qty >= ln.ordered_qty:
            ir_route = "stock_available"
        elif l5_qty <= 0 and lres["l2_qty"] == 0 and lres["l4_qty"] == 0:
            ir_route = "full_material"
        elif l3_qty > 0 and l5_qty > 0:
            ir_route = "partial_material"
        elif l3_qty <= 0 and l1_qty <= 0 and l5_qty > 0:
            ir_route = "no_material"
        elif l3_qty > 0:
            ir_route = "partial_material" if l5_qty > 0 else "full_material"
        else:
            ir_route = "partial_material" if l1_qty > 0 else "no_material"
        item_routes.add(ir_route)

        if l1_qty > 0:
            new_handoffs["logistics"].append(f"{ln.order_item_id}:{origin_wh}")
        if l3_qty > 0:
            new_handoffs["production_planning"].append(ln.order_item_id)
        if l5_qty > 0:
            new_handoffs["rfq"].append(ln.order_item_id)

        new_items.append({
            "order_item_id": ln.order_item_id,
            "product_id": ln.product_id,
            "sku": ln.sku,
            "ordered_qty": float(ln.ordered_qty),
            "requested_date": ln.requested_date.isoformat(),
            "route": ir_route,
            "fg": {
                "available_qty": float(free_fg_avail),
                "reserved_qty": float(l1_qty),
                "origin_warehouse_id": origin_wh,
                "reservation_ids": [],
            },
            "build_qty": float(l3_qty + l5_qty),
            "bom_id": lres["bom_id"],
            "bom_version": lres["bom_version"],
            "lot_a": {
                "qty": float(l3_qty),
                "reserved": lres["rm_reservations"],
            },
            "lot_b": {
                "qty": float(l5_qty),
                "shortfalls": lres["shortfalls"],
            },
            "limiting_materials": lres["limiting_materials"],
            "exceptions": lres["exceptions"],
        })

    if pending_reallocations:
        final_route: RouteType = "allocated_pending_approval"  # type: ignore[assignment]
    elif "exception" in item_routes:
        final_route = "exception"
    elif len(item_routes) == 1:
        only_route = next(iter(item_routes))
        final_route = only_route  # type: ignore[assignment]
    else:
        final_route = "mixed"

    extra_meta = {
        "lots": new_lots,
        "ladder_steps": all_ladder_steps,
        "pending_reallocations": pending_reallocations,
        "urgency": first_urgency,
        "slack_days": min_slack,
    }
    return final_route, new_items, new_handoffs, base_warnings, extra_meta
