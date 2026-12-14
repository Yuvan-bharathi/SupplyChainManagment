"""Deterministic scarce material conflict detection engine (Inventory Agent v3).

Detects material conflicts where summed open order demand within ALLOCATION_HORIZON_DAYS
exceeds the movable pool (free available + soft reservations held by competing orders).
Never includes hard reservations, started/in-production orders, blocked/QC-hold/expired/damaged,
in-transit, or other-plant stock in the movable pool.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row

from src.config import get_settings
from src.data.backend import is_hybrid
from src.engine.inventory_engine import (
    INTAKE_ELIGIBLE_STATUSES,
    current_plant_date,
    load_product_catalog,
    parse_date,
    resolve_product_id,
    subtract_working_days,
    to_decimal,
)
from src.engine.plant_resolver import resolve_plant
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import get_inv_connection

logger = setup_logger("conflict_detector")

STARTED_OR_CLOSED_STATUSES = frozenset({
    "in_production",
    "shipped",
    "delivered",
    "closed",
    "cancelled",
    "declined",
})

ACTIVE_PO_STATUSES = frozenset({"open", "issued", "in_transit", "partially_received"})
FG_RESOURCE_PREFIX = "FG:"


@dataclass
class CompetingOrderLine:
    order_id: str
    order_item_id: str
    customer_id: str
    product_id: str
    bom_id: str
    plant_id: str
    priority: str
    status: str
    total_amount: Decimal
    requested_date: date
    need_by_date: date
    created_at: str
    material_id: str
    required_qty: Decimal
    soft_reserved_qty: Decimal = Decimal(0)
    hard_reserved_qty: Decimal = Decimal(0)


@dataclass
class MaterialPoolSnapshot:
    material_id: str
    plant_id: str
    free_available: Decimal
    movable_soft_qty: Decimal
    movable_pool: Decimal
    movable_soft_by_order: dict[str, Decimal] = field(default_factory=dict)
    hard_reserved_qty: Decimal = Decimal(0)
    hard_reserved_by_order: dict[str, Decimal] = field(default_factory=dict)
    started_soft_qty: Decimal = Decimal(0)
    started_soft_by_order: dict[str, Decimal] = field(default_factory=dict)
    blocked_qty: Decimal = Decimal(0)
    qc_hold_qty: Decimal = Decimal(0)
    damaged_rejected_qty: Decimal = Decimal(0)
    expired_qty: Decimal = Decimal(0)
    in_transit_qty: Decimal = Decimal(0)
    earliest_inbound_eta: date | None = None
    inbound_etas: list[dict[str, Any]] = field(default_factory=list)
    other_plant_available_qty: Decimal = Decimal(0)


def compute_orderset_hash(plant_id: str, material_ids: list[str], order_ids: list[str]) -> str:
    """Compute canonical SHA-256 hash identifying a material-plant-orderset conflict."""
    mats_str = ",".join(sorted(set(material_ids)))
    ords_str = ",".join(sorted(set(order_ids)))
    raw = f"{plant_id}|{mats_str}|{ords_str}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def fetch_started_order_ids(cur: psycopg.Cursor[Any]) -> set[str]:
    """Return all order IDs with active/completed production work orders or started statuses."""
    if is_hybrid():
        from src.data import allocation_hybrid

        return allocation_hybrid.started_order_ids(STARTED_OR_CLOSED_STATUSES)
    cur.execute(
        """
        SELECT DISTINCT order_id FROM scm.production_work_orders
        WHERE status IN ('in_progress', 'completed')
          AND order_id IS NOT NULL
        UNION
        SELECT order_id FROM scm.customer_orders
        WHERE COALESCE(status, '') = ANY(%s);
        """,
        (list(STARTED_OR_CLOSED_STATUSES),),
    )
    return {
        (r["order_id"] if isinstance(r, dict) else r[0])
        for r in cur.fetchall()
        if (r["order_id"] if isinstance(r, dict) else r[0])
    }


def get_material_pool_snapshots_batch(
    cur: psycopg.Cursor[Any],
    material_ids: list[str],
    plant_id: str,
    as_of_date: date,
    competing_orders_by_mat: dict[str, set[str]] | None = None,
    started_order_ids: set[str] | None = None,
) -> dict[str, MaterialPoolSnapshot]:
    """Batch-load MaterialPoolSnapshot for multiple materials in 4 queries total."""
    if not material_ids:
        return {}
    if started_order_ids is None:
        started_order_ids = fetch_started_order_ids(cur)

    snaps: dict[str, MaterialPoolSnapshot] = {
        mid: MaterialPoolSnapshot(
            material_id=mid,
            plant_id=plant_id,
            free_available=Decimal(0),
            movable_soft_qty=Decimal(0),
            movable_pool=Decimal(0),
        )
        for mid in material_ids
    }
    if is_hybrid():
        from src.data import allocation_hybrid

        allocation_hybrid.material_pool_snapshots(snaps, list(material_ids), plant_id, as_of_date, started_order_ids,
                                                  ACTIVE_PO_STATUSES)
        for snap in snaps.values():
            snap.inbound_etas.sort(key=lambda x: x["eta"])
            snap.movable_pool = snap.free_available + snap.movable_soft_qty
        return snaps

    # 1. Stock rows across all materials at target plant
    cur.execute(
        """
        SELECT s.stock_id, s.material_id, s.on_hand, s.allocated, s.reserved,
               s.damaged_rejected, s.blocked, s.qc_hold, s.in_transit,
               l.expiry_date
        FROM scm.inventory_stock s
        LEFT JOIN scm.material_lots l ON l.lot_id = s.lot_id
        WHERE s.material_id = ANY(%s) AND s.plant_id = %s;
        """,
        (material_ids, plant_id),
    )
    stock_to_mat: dict[str, str] = {}
    all_stock_ids: list[str] = []

    for row in cur.fetchall():
        stk_id = row["stock_id"] if isinstance(row, dict) else row[0]
        mid = row["material_id"] if isinstance(row, dict) else row[1]
        on_hand = to_decimal(row["on_hand"] if isinstance(row, dict) else row[2])
        allocated = to_decimal(row["allocated"] if isinstance(row, dict) else row[3])
        reserved = to_decimal(row["reserved"] if isinstance(row, dict) else row[4])
        dmg = to_decimal(row["damaged_rejected"] if isinstance(row, dict) else row[5])
        blk = to_decimal(row["blocked"] if isinstance(row, dict) else row[6])
        qc = to_decimal(row["qc_hold"] if isinstance(row, dict) else row[7])
        intr = to_decimal(row["in_transit"] if isinstance(row, dict) else row[8])
        exp = parse_date(row["expiry_date"] if isinstance(row, dict) else row[9])

        snap = snaps[mid]
        stock_to_mat[stk_id] = mid
        all_stock_ids.append(stk_id)
        snap.blocked_qty += blk
        snap.qc_hold_qty += qc
        snap.damaged_rejected_qty += dmg
        snap.in_transit_qty += intr

        if exp is not None and exp < as_of_date:
            snap.expired_qty += max(Decimal(0), on_hand - allocated - reserved - dmg - blk - qc)
        else:
            snap.free_available += max(Decimal(0), on_hand - allocated - reserved - dmg - blk - qc)

    # 2. Active reservations
    if all_stock_ids:
        cur.execute(
            """
            SELECT r.stock_id, r.order_id, r.quantity, r.reservation_type
            FROM scm.stock_reservations r
            WHERE r.stock_id = ANY(%s)
              AND r.released_at IS NULL;
            """,
            (all_stock_ids,),
        )
        for r in cur.fetchall():
            stk_id = r["stock_id"] if isinstance(r, dict) else r[0]
            oid = r["order_id"] if isinstance(r, dict) else r[1]
            qty = to_decimal(r["quantity"] if isinstance(r, dict) else r[2])
            rtype = (r["reservation_type"] if isinstance(r, dict) else r[3]) or "soft"
            mid = stock_to_mat[stk_id]
            snap = snaps[mid]
            if rtype == "hard":
                snap.hard_reserved_qty += qty
                snap.hard_reserved_by_order[oid] = snap.hard_reserved_by_order.get(oid, Decimal(0)) + qty
            elif oid in started_order_ids:
                snap.started_soft_qty += qty
                snap.started_soft_by_order[oid] = snap.started_soft_by_order.get(oid, Decimal(0)) + qty
            else:
                snap.movable_soft_qty += qty
                snap.movable_soft_by_order[oid] = snap.movable_soft_by_order.get(oid, Decimal(0)) + qty

    # 3. Inbound ETAs
    cur.execute(
        """
        SELECT pol.material_id, pol.po_id, pol.quantity AS po_qty, pol.promised_date,
               a.asn_id, a.eta AS asn_eta, al.quantity AS asn_qty,
               sde.new_date AS delayed_eta, sde.old_date AS orig_eta
        FROM scm.purchase_order_lines pol
        JOIN scm.purchase_orders po ON po.po_id = pol.po_id
        LEFT JOIN scm.asn_lines al ON al.po_line_id = pol.po_line_id
        LEFT JOIN scm.asns a ON a.asn_id = al.asn_id
        LEFT JOIN LATERAL (
            SELECT new_date, old_date
            FROM scm.supplier_delay_events s
            WHERE s.po_id = po.po_id
            ORDER BY s.created_at DESC, s.event_id DESC
            LIMIT 1
        ) sde ON TRUE
        WHERE pol.material_id = ANY(%s)
          AND COALESCE(pol.plant_id, po.plant_id) = %s
          AND po.status = ANY(%s);
        """,
        (material_ids, plant_id, list(ACTIVE_PO_STATUSES)),
    )
    for r in cur.fetchall():
        mid = r["material_id"] if isinstance(r, dict) else r[0]
        po_id = r["po_id"] if isinstance(r, dict) else r[1]
        asn_id = r["asn_id"] if isinstance(r, dict) else r[4]
        delayed_eta = parse_date(r["delayed_eta"] if isinstance(r, dict) else r[7])
        asn_eta = parse_date(r["asn_eta"] if isinstance(r, dict) else r[5])
        promised = parse_date(r["promised_date"] if isinstance(r, dict) else r[3])
        effective_eta = delayed_eta or asn_eta or promised
        qty = to_decimal((r["asn_qty"] if isinstance(r, dict) else r[6]) or (r["po_qty"] if isinstance(r, dict) else r[2]))
        if effective_eta is not None:
            snap = snaps[mid]
            if snap.earliest_inbound_eta is None or effective_eta < snap.earliest_inbound_eta:
                snap.earliest_inbound_eta = effective_eta
            snap.inbound_etas.append({
                "po_id": po_id,
                "asn_id": asn_id,
                "qty": float(qty),
                "eta": effective_eta.isoformat(),
                "delayed_from": (r["orig_eta"] if isinstance(r, dict) else r[8]) if delayed_eta else None,
            })

    # 4. Advisory other-plant stock
    cur.execute(
        """
        SELECT s.material_id,
               COALESCE(SUM(GREATEST(0, s.on_hand - s.allocated - s.reserved - s.damaged_rejected - s.blocked - s.qc_hold)), 0) AS other_avail
        FROM scm.inventory_stock s
        LEFT JOIN scm.material_lots l ON l.lot_id = s.lot_id
        WHERE s.material_id = ANY(%s)
          AND s.plant_id <> %s
          AND (l.expiry_date IS NULL OR l.expiry_date >= %s)
        GROUP BY s.material_id;
        """,
        (material_ids, plant_id, as_of_date),
    )
    for r in cur.fetchall():
        mid = r["material_id"] if isinstance(r, dict) else r[0]
        snaps[mid].other_plant_available_qty = to_decimal(r["other_avail"] if isinstance(r, dict) else r[1])

    for mid, snap in snaps.items():
        snap.inbound_etas.sort(key=lambda x: x["eta"])
        snap.movable_pool = snap.free_available + snap.movable_soft_qty

    return snaps


def get_material_pool_snapshot(
    cur: psycopg.Cursor[Any],
    material_id: str,
    plant_id: str,
    as_of_date: date,
    competing_order_ids: set[str] | None = None,
    started_order_ids: set[str] | None = None,
) -> MaterialPoolSnapshot:
    """Compute exact movable pool, immovable reservations, inbound ETAs, and advisory cross-plant stock."""
    if material_id.startswith(FG_RESOURCE_PREFIX):
        pid = material_id[len(FG_RESOURCE_PREFIX) :]
        fg_res = get_fg_pool_snapshots_batch(
            cur,
            [pid],
            plant_id,
            as_of_date,
            {pid: competing_order_ids or set()},
            started_order_ids,
        )
        return fg_res[material_id]
    res = get_material_pool_snapshots_batch(
        cur,
        [material_id],
        plant_id,
        as_of_date,
        {material_id: competing_order_ids or set()},
        started_order_ids,
    )
    return res[material_id]


def get_fg_pool_snapshots_batch(
    cur: psycopg.Cursor[Any],
    product_ids: list[str],
    plant_id: str,
    as_of_date: date,
    competing_orders_by_prod: dict[str, set[str]] | None = None,
    started_order_ids: set[str] | None = None,
) -> dict[str, MaterialPoolSnapshot]:
    """Batch-load FG MaterialPoolSnapshot (keyed 'FG:<product_id>') from scm.finished_goods_stock + fg_reservations."""
    if not product_ids:
        return {}
    if started_order_ids is None:
        started_order_ids = fetch_started_order_ids(cur)

    snaps: dict[str, MaterialPoolSnapshot] = {
        f"{FG_RESOURCE_PREFIX}{pid}": MaterialPoolSnapshot(
            material_id=f"{FG_RESOURCE_PREFIX}{pid}",
            plant_id=plant_id,
            free_available=Decimal(0),
            movable_soft_qty=Decimal(0),
            movable_pool=Decimal(0),
        )
        for pid in product_ids
    }
    if is_hybrid():
        from src.data import allocation_hybrid

        allocation_hybrid.fg_pool_snapshots(snaps, list(product_ids), plant_id, started_order_ids, FG_RESOURCE_PREFIX)
        for snap in snaps.values():
            snap.inbound_etas.sort(key=lambda x: x["eta"])
            snap.movable_pool = snap.free_available + snap.movable_soft_qty
        return snaps

    cur.execute(
        """
        SELECT fg_stock_id, product_id, on_hand, allocated, reserved,
               damaged_rejected, blocked, qc_hold, in_transit
        FROM scm.finished_goods_stock
        WHERE product_id = ANY(%s) AND plant_id = %s;
        """,
        (product_ids, plant_id),
    )
    fg_to_prod: dict[int, str] = {}
    all_fg_ids: list[int] = []
    for row in cur.fetchall():
        fg_id = int(row["fg_stock_id"] if isinstance(row, dict) else row[0])
        pid = row["product_id"] if isinstance(row, dict) else row[1]
        on_hand = to_decimal(row["on_hand"] if isinstance(row, dict) else row[2])
        allocated = to_decimal(row["allocated"] if isinstance(row, dict) else row[3])
        reserved = to_decimal(row["reserved"] if isinstance(row, dict) else row[4])
        dmg = to_decimal(row["damaged_rejected"] if isinstance(row, dict) else row[5])
        blk = to_decimal(row["blocked"] if isinstance(row, dict) else row[6])
        qc = to_decimal(row["qc_hold"] if isinstance(row, dict) else row[7])
        intr = to_decimal(row["in_transit"] if isinstance(row, dict) else row[8])

        key = f"{FG_RESOURCE_PREFIX}{pid}"
        snap = snaps[key]
        fg_to_prod[fg_id] = pid
        all_fg_ids.append(fg_id)
        snap.blocked_qty += blk
        snap.qc_hold_qty += qc
        snap.damaged_rejected_qty += dmg
        snap.in_transit_qty += intr
        snap.free_available += max(Decimal(0), on_hand - allocated - reserved - dmg - blk - qc)

    if all_fg_ids:
        cur.execute(
            """
            SELECT fg_stock_id, order_id, quantity, reservation_type
            FROM scm.fg_reservations
            WHERE fg_stock_id = ANY(%s)
              AND released_at IS NULL
              AND (expires_at IS NULL OR expires_at > now());
            """,
            (all_fg_ids,),
        )
        for r in cur.fetchall():
            fg_id = int(r["fg_stock_id"] if isinstance(r, dict) else r[0])
            oid = r["order_id"] if isinstance(r, dict) else r[1]
            qty = to_decimal(r["quantity"] if isinstance(r, dict) else r[2])
            rtype = (r["reservation_type"] if isinstance(r, dict) else r[3]) or "soft"
            pid = fg_to_prod[fg_id]
            snap = snaps[f"{FG_RESOURCE_PREFIX}{pid}"]
            if rtype == "hard":
                snap.hard_reserved_qty += qty
                snap.hard_reserved_by_order[oid] = snap.hard_reserved_by_order.get(oid, Decimal(0)) + qty
            elif oid in started_order_ids:
                snap.started_soft_qty += qty
                snap.started_soft_by_order[oid] = snap.started_soft_by_order.get(oid, Decimal(0)) + qty
            else:
                snap.movable_soft_qty += qty
                snap.movable_soft_by_order[oid] = snap.movable_soft_by_order.get(oid, Decimal(0)) + qty

    # Production work order completion dates for FG inbound replenish ETA
    cur.execute(
        """
        SELECT b.product_id, pwo.pwo_id, pwo.quantity, COALESCE(pwo.finish_date, pwo.target_date) AS eta_date
        FROM scm.production_work_orders pwo
        JOIN scm.bill_of_materials b ON b.bom_id = pwo.bom_id
        WHERE b.product_id = ANY(%s)
          AND COALESCE(NULLIF(TRIM(pwo.plant_id), ''), %s) = %s
          AND pwo.status IN ('planned', 'in_progress');
        """,
        (product_ids, plant_id, plant_id),
    )
    for r in cur.fetchall():
        pid = r["product_id"] if isinstance(r, dict) else r[0]
        eta = parse_date(r["eta_date"] if isinstance(r, dict) else r[3])
        if eta is not None:
            snap = snaps[f"{FG_RESOURCE_PREFIX}{pid}"]
            if snap.earliest_inbound_eta is None or eta < snap.earliest_inbound_eta:
                snap.earliest_inbound_eta = eta
            snap.inbound_etas.append({
                "pwo_id": r["pwo_id"] if isinstance(r, dict) else r[1],
                "qty": float(to_decimal(r["quantity"] if isinstance(r, dict) else r[2])),
                "eta": eta.isoformat(),
            })

    for snap in snaps.values():
        snap.inbound_etas.sort(key=lambda x: x["eta"])
        snap.movable_pool = snap.free_available + snap.movable_soft_qty

    return snaps


def fetch_unified_order_rows(
    cur: psycopg.Cursor[Any],
    plant_id: str,
    as_of_date: date,
    order_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Fetch competing order+item rows from BOTH scm.customer_orders (dataset/synthetic) and eligible public.customer_orders (intake)."""
    if is_hybrid():
        from src.data import allocation_hybrid

        return allocation_hybrid.unified_order_rows(plant_id, as_of_date, order_ids, INTAKE_ELIGIBLE_STATUSES)
    if order_ids is not None:
        cur.execute(
            """
            SELECT co.order_id, co.customer_id, co.requested_date,
                   COALESCE(co.total_amount, 0) AS total_amount,
                   COALESCE(co.status, 'confirmed') AS status,
                   COALESCE(NULLIF(TRIM(co.priority), ''), 'normal') AS priority,
                   COALESCE(NULLIF(TRIM(co.plant_id), ''), %s) AS plant_id,
                   co.created_at,
                   coi.item_id, coi.product_id, coi.quantity, coi.bom_id
            FROM scm.customer_orders co
            JOIN scm.customer_order_items coi ON coi.order_id = co.order_id
            WHERE co.order_id = ANY(%s)
            ORDER BY co.requested_date ASC, co.created_at ASC, co.order_id ASC;
            """,
            (plant_id, order_ids),
        )
    else:
        cur.execute(
            """
            SELECT co.order_id, co.customer_id, co.requested_date,
                   COALESCE(co.total_amount, 0) AS total_amount,
                   COALESCE(co.status, 'confirmed') AS status,
                   COALESCE(NULLIF(TRIM(co.priority), ''), 'normal') AS priority,
                   COALESCE(NULLIF(TRIM(co.plant_id), ''), %s) AS plant_id,
                   co.created_at,
                   coi.item_id, coi.product_id, coi.quantity, coi.bom_id
            FROM scm.customer_orders co
            JOIN scm.customer_order_items coi ON coi.order_id = co.order_id
            WHERE COALESCE(NULLIF(TRIM(co.plant_id), ''), %s) = %s
              AND (co.is_synthetic = TRUE OR co.order_id SIMILAR TO 'SO-[0-9]{6}')
              AND COALESCE(co.status, 'confirmed') <> ALL(%s)
              AND co.requested_date IS NOT NULL
            ORDER BY co.requested_date ASC, co.created_at ASC, co.order_id ASC;
            """,
            (plant_id, plant_id, plant_id, list(STARTED_OR_CLOSED_STATUSES)),
        )
    scm_rows = [dict(r) for r in cur.fetchall()]
    seen_scm_oids = {r["order_id"] for r in scm_rows}

    # Include eligible email intake orders (extracted/approved only; NEVER needs_review)
    if order_ids is not None:
        missing_oids = [oid for oid in order_ids if oid not in seen_scm_oids]
        if not missing_oids:
            return scm_rows
        cur.execute(
            """
            SELECT COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) AS order_id,
                   COALESCE(NULLIF(TRIM(co.customer_id), ''), NULLIF(TRIM(co.client_name), ''), co.order_id) AS customer_id,
                   co.client_name,
                   co.requested_date,
                   COALESCE(co.total_amount, 0) AS total_amount,
                   co.status,
                   COALESCE(NULLIF(TRIM(co.priority), ''), 'normal') AS priority,
                   COALESCE(NULLIF(TRIM(co.plant_id), ''), %s) AS plant_id,
                   co.created_at,
                   coi.item_id, coi.product_id, coi.sku, coi.product, coi.quantity, coi.bom_id,
                   coi.expected_delivery_date
            FROM public.customer_orders co
            JOIN public.customer_order_items coi ON coi.order_fk_id = co.id
            WHERE co.email_message_id IS NOT NULL
              AND COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) = ANY(%s)
            ORDER BY co.created_at ASC, coi.id ASC;
            """,
            (plant_id, missing_oids),
        )
    else:
        cur.execute(
            """
            SELECT COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) AS order_id,
                   COALESCE(NULLIF(TRIM(co.customer_id), ''), NULLIF(TRIM(co.client_name), ''), co.order_id) AS customer_id,
                   co.client_name,
                   co.requested_date,
                   COALESCE(co.total_amount, 0) AS total_amount,
                   co.status,
                   COALESCE(NULLIF(TRIM(co.priority), ''), 'normal') AS priority,
                   co.plant_id AS order_plant_id,
                   COALESCE(NULLIF(TRIM(co.ship_to_address), ''), NULLIF(TRIM(co.ship_to), '')) AS ship_addr,
                   co.created_at,
                   coi.item_id, coi.product_id, coi.sku, coi.product, coi.quantity, coi.bom_id,
                   coi.expected_delivery_date
            FROM public.customer_orders co
            JOIN public.customer_order_items coi ON coi.order_fk_id = co.id
            WHERE co.email_message_id IS NOT NULL
              AND co.status = ANY(%s)
              AND NOT EXISTS (
                  SELECT 1 FROM scm.legacy_test_orders l
                  WHERE l.intake_id = co.id
                     OR l.order_id = COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0'))
              )
            ORDER BY co.created_at ASC, coi.id ASC;
            """,
            (list(INTAKE_ELIGIBLE_STATUSES),),
        )
    intake_rows = [dict(r) for r in cur.fetchall()]
    if intake_rows:
        catalog = load_product_catalog(cur)
        resolved_plant_cache: dict[str, str] = {}
        for r in intake_rows:
            if order_ids is None:
                oid_key = r["order_id"]
                if oid_key not in resolved_plant_cache:
                    rp, _ = resolve_plant(
                        cur,
                        order_id=oid_key,
                        source="intake",
                        order_plant_id=r.get("order_plant_id"),
                        ship_to=r.get("ship_addr"),
                    )
                    resolved_plant_cache[oid_key] = rp
                if resolved_plant_cache[oid_key] != plant_id:
                    continue
                r["plant_id"] = resolved_plant_cache[oid_key]
            mapped_pid = resolve_product_id(
                r.get("sku"),
                r.get("product"),
                catalog,
                explicit_product_id=r.get("product_id"),
                customer_id=r.get("customer_id"),
                customer_candidates=[r.get("client_name")] if r.get("client_name") else None,
            )
            r["product_id"] = mapped_pid
            eff_date = parse_date(r.get("expected_delivery_date")) or parse_date(r.get("requested_date")) or (as_of_date + timedelta(days=30))
            r["requested_date"] = eff_date.isoformat()
            if r["product_id"]:
                scm_rows.append(r)

    return scm_rows


def _fetch_competing_order_lines(
    cur: psycopg.Cursor[Any],
    plant_id: str,
    as_of_date: date,
    horizon_days: int,
    lead_days: int,
    buffer_days: int,
) -> tuple[list[CompetingOrderLine], set[str]]:
    """Load open, unstarted competing orders within the allocation horizon and explode active BOMs."""
    started_ids = fetch_started_order_ids(cur)
    horizon_end = as_of_date + timedelta(days=horizon_days)

    order_rows = fetch_unified_order_rows(cur, plant_id, as_of_date)

    # Load active BOMs valid on as_of_date
    if is_hybrid():
        from src.data import allocation_hybrid

        bom_rows: list[dict[str, Any]] = allocation_hybrid.active_bom_rows(as_of_date)
    else:
        bom_rows = _legacy_bom_rows(cur, as_of_date)
    bom_by_id: dict[str, list[tuple[str, Decimal, Decimal]]] = defaultdict(list)
    bom_by_prod: dict[str, list[str]] = defaultdict(list)
    for b in bom_rows:
        bid, pid, mid = b["bom_id"], b["product_id"], b["material_id"]
        bom_by_id[bid].append((mid, to_decimal(b["quantity"]), to_decimal(b["scrap_factor"])))
        if bid not in bom_by_prod[pid]:
            bom_by_prod[pid].append(bid)

    # Load active soft and hard reservations grouped by (order_id, material_id)
    if is_hybrid():
        soft_map, hard_map = allocation_hybrid.reservation_maps(plant_id)
        fg_avail_map = allocation_hybrid.fg_free_by_product(plant_id)
    else:
        soft_map, hard_map, fg_avail_map = _legacy_reservation_and_fg_maps(cur, plant_id)
    return _explode_lines(order_rows, started_ids, bom_by_id, bom_by_prod, soft_map, hard_map, fg_avail_map,
                          plant_id, as_of_date, horizon_end, lead_days, buffer_days)


def _legacy_bom_rows(cur: psycopg.Cursor[Any], as_of_date: date) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT b.bom_id, b.product_id, bi.material_id, bi.quantity, bi.scrap_factor
        FROM scm.bill_of_materials b
        JOIN scm.bom_items bi ON bi.bom_id = b.bom_id
        WHERE b.is_active = TRUE
          AND (b.valid_from IS NULL OR b.valid_from <= %s)
          AND (b.valid_to IS NULL OR b.valid_to >= %s);
        """,
        (as_of_date, as_of_date),
    )
    return [b if isinstance(b, dict) else {"bom_id": b[0], "product_id": b[1], "material_id": b[2], "quantity": b[3],
                                           "scrap_factor": b[4]} for b in cur.fetchall()]


def _legacy_reservation_and_fg_maps(
    cur: psycopg.Cursor[Any], plant_id: str
) -> tuple[dict[tuple[str, str], Decimal], dict[tuple[str, str], Decimal], dict[str, Decimal]]:
    cur.execute(
        """
        SELECT r.order_id, s.material_id, r.reservation_type, SUM(r.quantity) AS res_qty
        FROM scm.stock_reservations r
        JOIN scm.inventory_stock s ON s.stock_id = r.stock_id
        WHERE s.plant_id = %s
          AND r.released_at IS NULL
        GROUP BY r.order_id, s.material_id, r.reservation_type;
        """,
        (plant_id,),
    )
    soft_map: dict[tuple[str, str], Decimal] = {}
    hard_map: dict[tuple[str, str], Decimal] = {}
    for r in cur.fetchall():
        oid = r["order_id"] if isinstance(r, dict) else r[0]
        mid = r["material_id"] if isinstance(r, dict) else r[1]
        rtype = (r["reservation_type"] if isinstance(r, dict) else r[2]) or "soft"
        rq = to_decimal(r["res_qty"] if isinstance(r, dict) else r[3])
        if rtype == "hard":
            hard_map[(oid, mid)] = rq
        else:
            soft_map[(oid, mid)] = rq

    # Also ignore finished-goods covered quantities when computing RM demand
    cur.execute(
        """
        SELECT product_id, COALESCE(SUM(GREATEST(0, on_hand - allocated - reserved - damaged_rejected - blocked - qc_hold)), 0) AS fg_avail
        FROM scm.finished_goods_stock
        WHERE plant_id = %s
        GROUP BY product_id;
        """,
        (plant_id,),
    )
    fg_avail_map: dict[str, Decimal] = {}
    for r in cur.fetchall():
        pid = r["product_id"] if isinstance(r, dict) else r[0]
        fg_avail_map[pid] = to_decimal(r["fg_avail"] if isinstance(r, dict) else r[1])
    return soft_map, hard_map, fg_avail_map


def _explode_lines(
    order_rows: list[dict[str, Any]], started_ids: set[str], bom_by_id: dict[str, list[tuple[str, Decimal, Decimal]]],
    bom_by_prod: dict[str, list[str]], soft_map: dict[tuple[str, str], Decimal], hard_map: dict[tuple[str, str], Decimal],
    fg_avail_map: dict[str, Decimal], plant_id: str, as_of_date: date, horizon_end: date, lead_days: int, buffer_days: int,
) -> tuple[list[CompetingOrderLine], set[str]]:
    lines: list[CompetingOrderLine] = []
    for r in order_rows:
        oid = r["order_id"] if isinstance(r, dict) else r[0]
        if oid in started_ids:
            continue

        req_date = parse_date(r["requested_date"] if isinstance(r, dict) else r[2])
        if req_date is None:
            continue
        need_by = subtract_working_days(req_date, lead_days + buffer_days)
        # Include overdue and within horizon; exclude distant historical orders (> 60d before as_of) unless synthetic
        if need_by > horizon_end:
            continue

        pid = r["product_id"] if isinstance(r, dict) else r[9]
        ord_qty = to_decimal(r["quantity"] if isinstance(r, dict) else r[10])
        bid = r["bom_id"] if isinstance(r, dict) else r[11]
        if not bid or bid not in bom_by_id:
            candidates = bom_by_prod.get(pid, [])
            if len(candidates) == 1:
                bid = candidates[0]
            else:
                continue

        # Check if fully covered by FG stock? If order qty <= free FG stock and no soft RM reservation, skip
        if ord_qty <= fg_avail_map.get(pid, Decimal(0)) and not any(k[0] == oid for k in soft_map):
            continue

        created_raw = r["created_at"] if isinstance(r, dict) else r[7]
        created_str = created_raw.isoformat() if isinstance(created_raw, datetime) else str(created_raw or "")

        for mid, bom_qty, scrap in bom_by_id[bid]:
            gross_mat = (ord_qty * bom_qty * (Decimal(1) + scrap)).quantize(Decimal("0.001"))
            hard_held = hard_map.get((oid, mid), Decimal(0))
            net_mat = max(Decimal(0), gross_mat - hard_held)
            if net_mat <= Decimal(0):
                continue
            lines.append(
                CompetingOrderLine(
                    order_id=oid,
                    order_item_id=r["item_id"] if isinstance(r, dict) else r[8],
                    customer_id=r["customer_id"] if isinstance(r, dict) else r[1],
                    product_id=pid,
                    bom_id=bid,
                    plant_id=plant_id,
                    priority=(r["priority"] if isinstance(r, dict) else r[5]).lower(),
                    status=r["status"] if isinstance(r, dict) else r[4],
                    total_amount=to_decimal(r["total_amount"] if isinstance(r, dict) else r[3]),
                    requested_date=req_date,
                    need_by_date=need_by,
                    created_at=created_str,
                    material_id=mid,
                    required_qty=net_mat,
                    soft_reserved_qty=soft_map.get((oid, mid), Decimal(0)),
                    hard_reserved_qty=hard_held,
                )
            )

    return lines, started_ids


@contextmanager
def _detection_cursor(plant_id: str) -> Iterator[Any]:
    """One transaction for detection + persistence; in hybrid mode a per-plant Redis lock and no cursor."""
    if is_hybrid():
        from src.data.redis_lock import named_lock

        with named_lock(f"conflicts:{plant_id}"):
            yield None
        return
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        yield cur


def _persist_conflict_hybrid(ah: Any, plant_id: str, conflict_id: str, oset_hash: str, mats: list[str],
                             orders: list[str], trigger: str, pool_sig: str) -> dict[str, Any]:
    """Redis version of the persistence block of ``detect_conflicts`` (same rules, same outputs)."""
    existing = [c for c in ah.active_conflicts(plant_id)
                if c["orderset_hash"] == oset_hash or set(c.get("material_ids") or []) & set(mats)]
    exact = [c for c in existing if c["orderset_hash"] == oset_hash]
    supersede = False
    if exact and trigger in ("supplier_delay", "stock_status_change"):
        supersede = True
    elif exact:
        active = ah.proposals_for_conflict(exact[0]["conflict_id"], ("pending_approval", "needs_information"))
        prev_sig = (active[0].get("baselines") or {}).get("pool_sig") if active else None
        if prev_sig and prev_sig != pool_sig:
            supersede = True
    base = {"plant_id": plant_id, "material_ids": mats, "order_ids": orders, "orderset_hash": oset_hash,
            "pool_sig": pool_sig}
    if exact and not supersede:
        return {"conflict_id": exact[0]["conflict_id"], **base, "status": exact[0]["status"], "is_new": False}
    for e in existing:
        ah.supersede_open_proposals(e["conflict_id"])
        ah.set_conflict_status(e["conflict_id"], "superseded")
    if ah.conflicts().get(conflict_id):
        conflict_id = f"CONF-{oset_hash[:8].upper()}-{uuid.uuid4().hex[:4].upper()}"
    ah.create_conflict(conflict_id, plant_id, mats, orders, oset_hash, trigger, "open")
    return {"conflict_id": conflict_id, **base, "status": "open", "is_new": True}


def detect_conflicts(
    plant_id: str | None = None,
    as_of: date | str | None = None,
    trigger: str = "scheduled_scan",
    material_filter: str | None = None,
    order_filter: str | None = None,
    persist: bool = True,
    material_filters: list[str] | None = None,
    include_fg: bool = True,
) -> list[dict[str, Any]]:
    """Detect scarce RM and FG conflicts across competing orders and persist idempotently.

    Groups connected orders sharing scarce materials or FG products at the same plant into one conflict.
    Supersedes outdated conflicts & pending proposals if order sets or pools/ETAs change.
    """
    settings = get_settings()
    clean_plant = (plant_id or settings.default_plant_id).strip().upper()
    as_of_date = parse_date(as_of) or current_plant_date(clean_plant)
    filter_set = set(material_filters) if material_filters else ({material_filter} if material_filter else None)

    with _detection_cursor(clean_plant) as cur:
                lines, started_ids = _fetch_competing_order_lines(
                    cur,
                    clean_plant,
                    as_of_date,
                    settings.allocation_horizon_days,
                    settings.production_lead_days,
                    settings.buffer_days,
                )

                # Group demand by material
                mat_lines: dict[str, list[CompetingOrderLine]] = defaultdict(list)
                for ln in lines:
                    mat_lines[ln.material_id].append(ln)

                # Add contested Finished Goods demand (where >0 FG movable stock exists and competing orders exceed it)
                if include_fg:
                    order_rows_fg = fetch_unified_order_rows(cur, clean_plant, as_of_date)
                    horizon_end = as_of_date + timedelta(days=settings.allocation_horizon_days)
                    fg_comp_orders: dict[str, set[str]] = defaultdict(set)
                    fg_rows_by_prod: dict[str, list[dict[str, Any]]] = defaultdict(list)
                    for r in order_rows_fg:
                        oid = r["order_id"]
                        if oid in started_ids:
                            continue
                        req_d = parse_date(r.get("requested_date"))
                        if req_d is None:
                            continue
                        need_d = subtract_working_days(req_d, settings.production_lead_days + settings.buffer_days)
                        if need_d > horizon_end:
                            continue
                        pid = r.get("product_id")
                        if not pid:
                            continue
                        fg_comp_orders[str(pid)].add(oid)
                        fg_rows_by_prod[str(pid)].append(r)

                    multi_fg_pids = [pid for pid, oids in fg_comp_orders.items() if len(oids) >= 2]
                    if multi_fg_pids:
                        fg_snaps = get_fg_pool_snapshots_batch(
                            cur,
                            multi_fg_pids,
                            clean_plant,
                            as_of_date,
                            competing_orders_by_prod=fg_comp_orders,
                            started_order_ids=started_ids,
                        )
                        for pid in multi_fg_pids:
                            fg_key = f"{FG_RESOURCE_PREFIX}{pid}"
                            pool = fg_snaps[fg_key]
                            if pool.movable_pool <= 0:
                                continue
                            for r in fg_rows_by_prod[pid]:
                                oid = r["order_id"]
                                oqty = to_decimal(r["quantity"])
                                h_held = pool.hard_reserved_by_order.get(oid, Decimal(0))
                                net_fg = max(Decimal(0), oqty - h_held)
                                if net_fg <= 0:
                                    continue
                                req_d = parse_date(r["requested_date"]) or as_of_date
                                need_d = subtract_working_days(req_d, settings.production_lead_days + settings.buffer_days)
                                cr_raw = r.get("created_at")
                                cr_str = cr_raw.isoformat() if isinstance(cr_raw, datetime) else str(cr_raw or "")
                                mat_lines[fg_key].append(
                                    CompetingOrderLine(
                                        order_id=oid,
                                        order_item_id=r["item_id"],
                                        customer_id=r["customer_id"],
                                        product_id=pid,
                                        bom_id=r.get("bom_id") or "",
                                        plant_id=clean_plant,
                                        priority=str(r.get("priority") or "normal").lower(),
                                        status=r.get("status") or "confirmed",
                                        total_amount=to_decimal(r.get("total_amount")),
                                        requested_date=req_d,
                                        need_by_date=need_d,
                                        created_at=cr_str,
                                        material_id=fg_key,
                                        required_qty=net_fg,
                                        soft_reserved_qty=pool.movable_soft_by_order.get(oid, Decimal(0)),
                                        hard_reserved_qty=h_held,
                                    )
                                )
                    else:
                        fg_snaps = {}
                else:
                    fg_snaps = {}

                # Determine which RM & FG pools are genuinely scarce & competed over
                candidate_rm = {
                    mid: {ln.order_id for ln in mlines}
                    for mid, mlines in mat_lines.items()
                    if not mid.startswith(FG_RESOURCE_PREFIX) and len({ln.order_id for ln in mlines}) >= 2
                }
                batch_snaps = get_material_pool_snapshots_batch(
                    cur,
                    list(candidate_rm.keys()),
                    clean_plant,
                    as_of_date,
                    competing_orders_by_mat=candidate_rm,
                    started_order_ids=started_ids,
                )
                batch_snaps.update(fg_snaps)

                scarce_mats: dict[str, MaterialPoolSnapshot] = {}
                for mid, mlines in mat_lines.items():
                    if len({ln.order_id for ln in mlines}) < 2 or mid not in batch_snaps:
                        continue
                    total_req = sum((ln.required_qty for ln in mlines), Decimal(0))
                    pool = batch_snaps[mid]
                    if mid.startswith(FG_RESOURCE_PREFIX):
                        if pool.movable_pool > 0 and total_req > pool.movable_pool:
                            scarce_mats[mid] = pool
                    elif total_req > pool.movable_pool:
                        scarce_mats[mid] = pool

                if not scarce_mats:
                    return []

                # Build bipartite adjacency graph (scarce_material <-> order_id)
                order_to_mats: dict[str, set[str]] = defaultdict(set)
                mat_to_orders: dict[str, set[str]] = defaultdict(set)
                for mid in scarce_mats:
                    for ln in mat_lines[mid]:
                        order_to_mats[ln.order_id].add(mid)
                        mat_to_orders[mid].add(ln.order_id)

                # Connected components via BFS
                visited_mats: set[str] = set()
                components: list[tuple[list[str], list[str]]] = []
                for start_mid in sorted(scarce_mats.keys()):
                    if start_mid in visited_mats:
                        continue
                    comp_mats: set[str] = set()
                    comp_orders: set[str] = set()
                    q: deque[str] = deque([start_mid])
                    visited_mats.add(start_mid)
                    while q:
                        m = q.popleft()
                        comp_mats.add(m)
                        for oid in mat_to_orders[m]:
                            if oid not in comp_orders:
                                comp_orders.add(oid)
                                for adj_m in order_to_mats[oid]:
                                    if adj_m not in visited_mats:
                                        visited_mats.add(adj_m)
                                        q.append(adj_m)
                    components.append((sorted(comp_mats), sorted(comp_orders)))

                detected_conflicts: list[dict[str, Any]] = []

                for comp_mats_list, comp_orders_list in components:
                    if filter_set and not (filter_set & set(comp_mats_list)):
                        continue
                    if order_filter and order_filter not in comp_orders_list:
                        continue

                    oset_hash = compute_orderset_hash(clean_plant, comp_mats_list, comp_orders_list)
                    # Snapshot signature for pool + ETAs so Scenario 12/15 detect pool/ETA changes
                    pool_sig_parts = []
                    for mid in comp_mats_list:
                        snap = scarce_mats[mid]
                        eta_str = snap.earliest_inbound_eta.isoformat() if snap.earliest_inbound_eta else "NONE"
                        pool_sig_parts.append(f"{mid}:{snap.movable_pool}:{eta_str}")
                    pool_sig = "|".join(pool_sig_parts)

                    conflict_id = f"CONF-{oset_hash[:12].upper()}"

                    if persist and is_hybrid():
                        from src.data import allocation_hybrid

                        detected_conflicts.append(_persist_conflict_hybrid(
                            allocation_hybrid, clean_plant, conflict_id, oset_hash, comp_mats_list, comp_orders_list,
                            trigger, pool_sig))
                        continue
                    if persist:
                        # Check for existing active conflicts sharing hash or overlapping materials at this plant
                        cur.execute(
                            """
                            SELECT conflict_id, orderset_hash, status, material_ids, order_ids
                            FROM scm.allocation_conflicts
                            WHERE plant_id = %s
                              AND status IN ('open', 'proposal_ready')
                              AND (orderset_hash = %s OR material_ids && %s::text[]);
                            """,
                            (clean_plant, oset_hash, comp_mats_list),
                        )
                        existing = cur.fetchall()
                        exact_active = [e for e in existing if e["orderset_hash"] == oset_hash]

                        # Check if force-refresh trigger or pool/ETA shifted
                        should_supersede = False
                        if exact_active and trigger in ("supplier_delay", "stock_status_change"):
                            should_supersede = True
                        elif exact_active:
                            # Check if existing active proposal has stale pool/ETA baseline
                            cur.execute(
                                """
                                SELECT proposal_id, baselines
                                FROM scm.allocation_proposals
                                WHERE conflict_id = %s
                                  AND status IN ('pending_approval', 'needs_information')
                                ORDER BY created_at DESC LIMIT 1;
                                """,
                                (exact_active[0]["conflict_id"],),
                            )
                            prop_row = cur.fetchone()
                            if prop_row and isinstance(prop_row["baselines"], dict):
                                prev_sig = prop_row["baselines"].get("pool_sig")
                                if prev_sig and prev_sig != pool_sig:
                                    should_supersede = True

                        if exact_active and not should_supersede:
                            cid_existing = exact_active[0]["conflict_id"]
                            detected_conflicts.append({
                                "conflict_id": cid_existing,
                                "plant_id": clean_plant,
                                "material_ids": comp_mats_list,
                                "order_ids": comp_orders_list,
                                "orderset_hash": oset_hash,
                                "status": exact_active[0]["status"],
                                "is_new": False,
                                "pool_sig": pool_sig,
                            })
                            continue

                        # Supersede any old overlapping or refreshed active conflicts & their pending proposals
                        for e in existing:
                            old_cid = e["conflict_id"]
                            cur.execute(
                                """
                                UPDATE scm.allocation_proposals
                                SET status = 'superseded'
                                WHERE conflict_id = %s
                                  AND status IN ('pending_approval', 'needs_information');
                                """,
                                (old_cid,),
                            )
                            cur.execute(
                                """
                                UPDATE scm.allocation_conflicts
                                SET status = 'superseded', updated_at = now()
                                WHERE conflict_id = %s;
                                """,
                                (old_cid,),
                            )

                        # Generate unique conflict_id if previous one was superseded
                        cur.execute("SELECT 1 FROM scm.allocation_conflicts WHERE conflict_id = %s;", (conflict_id,))
                        if cur.fetchone():
                            conflict_id = f"CONF-{oset_hash[:8].upper()}-{uuid.uuid4().hex[:4].upper()}"

                        cur.execute(
                            """
                            INSERT INTO scm.allocation_conflicts (
                                conflict_id, plant_id, material_ids, order_ids,
                                orderset_hash, trigger, status, detected_at, updated_at
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, 'open', now(), now());
                            """,
                            (conflict_id, clean_plant, comp_mats_list, comp_orders_list, oset_hash, trigger),
                        )

                    detected_conflicts.append({
                        "conflict_id": conflict_id,
                        "plant_id": clean_plant,
                        "material_ids": comp_mats_list,
                        "order_ids": comp_orders_list,
                        "orderset_hash": oset_hash,
                        "status": "open",
                        "is_new": True,
                        "pool_sig": pool_sig,
                    })

    return detected_conflicts
