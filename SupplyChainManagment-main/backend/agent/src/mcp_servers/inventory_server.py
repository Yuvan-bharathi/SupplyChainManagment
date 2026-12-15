"""FastMCP stdio server exposing bounded tools for the Inventory Agent."""

import json
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg
from mcp.server.fastmcp import FastMCP
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from src.agent.schemas import (
    InventoryResult,
)
from src.config import get_settings
from src.data.backend import is_hybrid
from src.db.resilience import KEEPALIVE_KWARGS, run_with_operror_retry
from src.engine.inventory_engine import (
    BOMDef,
    BOMItemDef,
    EvaluationSnapshot,
    FGStockBucket,
    InventoryEngine,
    NoOrderItemsYetError,
    OrderLineInput,
    StockBucket,
    check_order_status_eligibility,
    current_plant_date,
    load_product_catalog,
    load_product_maps,
    parse_date,
    resolve_product_id,
    to_decimal,
)
from src.engine.plant_resolver import resolve_plant
from src.logging_setup import setup_logger

logger = setup_logger("inventory_mcp_server")
settings = get_settings()

mcp = FastMCP("inventory-mcp")

_pool: ConnectionPool | None = None


def get_inv_pool() -> ConnectionPool:
    """Initialize or return the persistent connection pool for inventory service."""
    global _pool
    if _pool is None:
        from src.data.m360_guard import assert_not_protected

        conninfo = assert_not_protected(settings.effective_inventory_db_url, "the inventory connection pool",
                                        settings.manufacturing_database_url)
        _pool = ConnectionPool(
            conninfo=conninfo,
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
            timeout=30.0,
            reconnect_timeout=30.0,
            max_idle=30.0,
            kwargs=dict(KEEPALIVE_KWARGS),
            check=ConnectionPool.check_connection,
            open=True,
        )
    return _pool


def reset_inv_pool() -> None:
    """Discard the singleton pool cleanly so subsequent calls open fresh connections without blocking."""
    global _pool
    old = _pool
    _pool = None
    if old is not None:
        try:
            old.close(timeout=0.5)
        except Exception:  # noqa: BLE001
            pass


@contextmanager
def get_inv_connection():
    """Context manager yielding a pooled connection; discards broken pool AFTER exit on error."""
    pool = get_inv_pool()
    err = False
    try:
        with pool.connection() as conn:
            yield conn
    except (psycopg.OperationalError, psycopg.InternalError):
        err = True
        raise
    finally:
        if err:
            reset_inv_pool()


# ============================================================================
# Tool 1: load_order_lines
# ============================================================================

def preflight_order_eligibility(order_id: str, source: str = "dataset", force: bool = False) -> None:
    """Validate order status eligibility (and item presence for intake) before running check/LLM."""
    if is_hybrid():
        from src.data import inventory_hybrid

        return inventory_hybrid.preflight_order_eligibility(order_id, source, force)
    clean_order = order_id.strip()
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        if source == "intake":
            cur.execute(
                """
                SELECT id, order_id, status
                FROM public.customer_orders
                WHERE order_id = %s OR customer_po_no = %s OR id::text = %s
                ORDER BY id DESC LIMIT 1;
                """,
                (clean_order, clean_order, clean_order),
            )
            hdr = cur.fetchone()
            if not hdr:
                raise ValueError(f"Intake order '{clean_order}' not found in public.customer_orders.")
            if force:
                logger.warning(f"CLI --force bypassing eligibility check for intake order '{clean_order}' (status={hdr['status']})")
            check_order_status_eligibility(clean_order, "intake", hdr["status"], force=force)
            cur.execute("SELECT 1 FROM public.customer_order_items WHERE order_fk_id = %s LIMIT 1;", (hdr["id"],))
            if cur.fetchone() is None:
                raise NoOrderItemsYetError(f"Intake order '{clean_order}' has zero line items yet.")
        else:
            cur.execute("SELECT order_id, status FROM scm.customer_orders WHERE order_id = %s;", (clean_order,))
            hdr = cur.fetchone()
            if hdr:
                if force:
                    logger.warning(f"CLI --force bypassing eligibility check for dataset order '{clean_order}' (status={hdr['status']})")
                check_order_status_eligibility(clean_order, "dataset", hdr["status"], force=force)


@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def load_order_lines(
    order_id: str,
    source: str = "dataset",
    plant_id: str | None = None,
    request_id: str | None = None,
    trigger: str = "new_order",
    as_of: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    enable_ladder: bool = False,
    skip_ladder_steps: list[str] | None = None,
) -> dict[str, Any]:
    """Load and map purchase order lines from either intake or dataset sources, creating a draft plan.

    Args:
        order_id: Unique order identifier (e.g. 'SO-000883' or PO number).
        source: 'intake' (from email order tables) or 'dataset' (from scm.customer_orders).
        plant_id: 'P01' (Chennai) or 'P02' (Noida). If None, uses order.plant_id or configured default.
        request_id: Optional client request UUID for idempotency.
        trigger: 'new_order', 'order_created', 'order_approved', 'order_amended', 'supplier_date_moved', or 'rerun'.
        as_of: Evaluation timestamp in ISO format. If None, uses current time.
        dry_run: If True, indicates reservations must not be committed to DB.
        force: Explicit CLI-only override for eligibility gate.

    Returns:
        Dictionary containing plan_id, order_id, plant_id, plant_source, and summary of mapped order lines.
    """
    if is_hybrid():
        from src.data import inventory_hybrid

        return inventory_hybrid.load_order_lines(
            order_id, source, plant_id, request_id, trigger, as_of, dry_run, force, enable_ladder, skip_ladder_steps
        )
    clean_order = order_id.strip()
    req_plant = (plant_id or "").strip().upper() or None
    clean_plant = req_plant or settings.default_plant_id.strip().upper()
    plant_source = "request" if req_plant else "default"
    order_created_at_iso: str | None = None
    req_id = request_id or str(uuid.uuid4())

    as_of_dt = datetime.now(UTC)
    if as_of:
        parsed_dt = parse_date(as_of)
        if parsed_dt:
            as_of_dt = datetime.combine(parsed_dt, datetime.min.time(), tzinfo=UTC)

    plan_id = f"PLN-{uuid.uuid4().hex[:12].upper()}"
    expires_at = datetime.now(UTC) + timedelta(minutes=settings.plan_ttl_minutes)

    lines: list[dict[str, Any]] = []
    mapping_exceptions: list[str] = []

    with get_inv_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            # Check idempotency: if request_id already has a completed run
            cur.execute(
                "SELECT result FROM scm.inventory_check_runs WHERE request_id = %s LIMIT 1;",
                (req_id,)
            )
            existing_run = cur.fetchone()
            if existing_run:
                logger.info("Found existing run for request_id", extra={"request_id": req_id})
                return {
                    "plan_id": existing_run["result"].get("plan_id", plan_id),
                    "order_id": clean_order,
                    "status": "already_executed",
                    "existing_result": existing_run["result"]
                }

            if source == "intake":
                # Read order header first for eligibility gate & centralized plant resolution
                cur.execute(
                    """
                    SELECT id, order_id, customer_po_no, customer_id, client_name,
                           status, plant_id, ship_to_address, ship_to, requested_date, created_at
                    FROM public.customer_orders
                    WHERE order_id = %s OR customer_po_no = %s OR id::text = %s
                    ORDER BY id DESC LIMIT 1;
                    """,
                    (clean_order, clean_order, clean_order),
                )
                hdr = cur.fetchone()
                if not hdr:
                    raise ValueError(f"Intake order '{clean_order}' not found in public.customer_orders.")
                if force:
                    logger.warning(f"CLI --force bypassing eligibility gate for '{clean_order}' (status={hdr['status']})")
                check_order_status_eligibility(clean_order, "intake", hdr["status"], force=force)

                clean_plant, plant_source = resolve_plant(
                    cur,
                    order_id=clean_order,
                    source="intake",
                    request_plant_id=req_plant,
                    order_plant_id=hdr.get("plant_id"),
                    ship_to=hdr.get("ship_to_address") or hdr.get("ship_to"),
                )

                if hdr.get("created_at"):
                    order_created_at_iso = str(hdr["created_at"])

                cur.execute(
                    """
                    SELECT item_id, product_id, sku, product, quantity, expected_delivery_date
                    FROM public.customer_order_items
                    WHERE order_fk_id = %s
                    ORDER BY id ASC;
                    """,
                    (hdr["id"],),
                )
                rows = cur.fetchall()
                if not rows:
                    raise NoOrderItemsYetError(f"Intake order '{clean_order}' has zero line items yet.")

                catalog = load_product_catalog(cur)
                cust_cands = [c for c in (hdr.get("customer_id"), hdr.get("client_name")) if c]

                for r in rows:
                    matched_pid = resolve_product_id(
                        r["sku"],
                        r["product"],
                        catalog,
                        explicit_product_id=r.get("product_id"),
                        customer_id=hdr.get("customer_id"),
                        customer_candidates=cust_cands,
                    )
                    if not matched_pid:
                        matched_pid = "UNMAPPED"
                        mapping_exceptions.append(f"product_unmapped:{r['sku'] or r['product']}")
                        if not dry_run:
                            prod_txt = str(r["product"] or r["sku"] or "UNKNOWN_PRODUCT")
                            cur.execute(
                                """
                                INSERT INTO scm.unmapped_product_queue (item_id, order_id, sku, product_text, status)
                                VALUES (%s, %s, %s, %s, 'open')
                                ON CONFLICT (order_id, item_id) DO UPDATE
                                SET sku = EXCLUDED.sku,
                                    product_text = EXCLUDED.product_text,
                                    status = 'open',
                                    resolved_by = NULL,
                                    resolved_at = NULL;
                                """,
                                (str(r["item_id"]), clean_order, r["sku"], prod_txt),
                            )

                    req_d = parse_date(r["expected_delivery_date"]) or parse_date(hdr["requested_date"]) or (as_of_dt.date() + timedelta(days=30))

                    lines.append({
                        "order_item_id": str(r["item_id"]),
                        "product_id": matched_pid,
                        "sku": r["sku"] or matched_pid,
                        "ordered_qty": float(r["quantity"]),
                        "requested_date": req_d.isoformat(),
                        "bom_id": None,
                        "plant_id": clean_plant
                    })

            else:
                # Read from scm.customer_orders & scm.customer_order_items
                cur.execute(
                    """
                    SELECT order_id, requested_date, plant_id AS order_plant, ship_to, status, created_at
                    FROM scm.customer_orders
                    WHERE order_id = %s;
                    """,
                    (clean_order,),
                )
                hdr = cur.fetchone()
                if hdr:
                    if force:
                        logger.warning(f"CLI --force bypassing eligibility gate for dataset order '{clean_order}' (status={hdr['status']})")
                    check_order_status_eligibility(clean_order, "dataset", hdr["status"], force=force)
                    clean_plant, plant_source = resolve_plant(
                        cur,
                        order_id=clean_order,
                        source="dataset",
                        request_plant_id=req_plant,
                        order_plant_id=hdr.get("order_plant"),
                        ship_to=hdr.get("ship_to"),
                    )
                    if hdr.get("created_at"):
                        c_raw = hdr["created_at"]
                        order_created_at_iso = c_raw.isoformat() if isinstance(c_raw, datetime) else str(c_raw)
                else:
                    clean_plant, plant_source = resolve_plant(
                        cur,
                        order_id=clean_order,
                        source="dataset",
                        request_plant_id=req_plant,
                    )

                cur.execute(
                    """
                    SELECT co.order_id, co.requested_date, co.plant_id AS order_plant,
                           coi.item_id, coi.product_id, coi.quantity, coi.bom_id, p.sku
                    FROM scm.customer_orders co
                    JOIN scm.customer_order_items coi ON coi.order_id = co.order_id
                    LEFT JOIN scm.products p ON p.product_id = coi.product_id
                    WHERE co.order_id = %s
                    ORDER BY coi.item_id ASC;
                    """,
                    (clean_order,)
                )
                rows = cur.fetchall()
                for r in rows:
                    p_plant = clean_plant or r["order_plant"] or settings.default_plant_id
                    req_d = parse_date(r["requested_date"]) or (as_of_dt.date() + timedelta(days=30))

                    lines.append({
                        "order_item_id": str(r["item_id"]),
                        "product_id": r["product_id"],
                        "sku": r["sku"] or r["product_id"],
                        "ordered_qty": float(r["quantity"]),
                        "requested_date": req_d.isoformat(),
                        "bom_id": r["bom_id"],
                        "plant_id": p_plant
                    })

            # Save initial draft plan
            plan_payload = {
                "request_id": req_id,
                "order_id": clean_order,
                "source": source,
                "plant_id": clean_plant,
                "plant_source": plant_source,
                "order_created_at": order_created_at_iso,
                "trigger": trigger,
                "as_of": as_of_dt.isoformat(),
                "dry_run": dry_run,
                "enable_ladder": bool(enable_ladder),
                "skip_ladder_steps": list(skip_ladder_steps or []),
                "lines": lines,
                "exceptions": mapping_exceptions,
                "step": "loaded"
            }

            cur.execute(
                """
                INSERT INTO scm.inventory_check_plans (plan_id, request_id, order_id, payload, status, created_at, expires_at)
                VALUES (%s, %s, %s, %s, 'draft', NOW(), %s);
                """,
                (plan_id, req_id, clean_order, json.dumps(plan_payload), expires_at)
            )

    logger.info("Order lines loaded into plan", extra={"plan_id": plan_id, "lines_count": len(lines)})
    return {
        "plan_id": plan_id,
        "order_id": clean_order,
        "plant_id": clean_plant,
        "lines_count": len(lines),
        "lines_summary": [
            {"item_id": l["order_item_id"], "product_id": l["product_id"], "qty": l["ordered_qty"]}
            for l in lines
        ],
        "exceptions": mapping_exceptions
    }


# ============================================================================
# Tool 2: check_finished_goods
# ============================================================================

@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def check_finished_goods(plan_id: str) -> dict[str, Any]:
    """Check finished goods availability per order line and calculate FG take quantity.

    Args:
        plan_id: Active plan identifier created by load_order_lines.

    Returns:
        Summary of finished goods availability and remaining quantity to build per line.
    """
    if is_hybrid():
        from src.data import inventory_hybrid

        return inventory_hybrid.check_finished_goods(plan_id)
    clean_plan = plan_id.strip()

    with get_inv_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT payload, status, expires_at FROM scm.inventory_check_plans WHERE plan_id = %s;", (clean_plan,))
            row = cur.fetchone()
            if not row:
                raise ValueError(f"Plan '{clean_plan}' not found.")
            if row["status"] != "draft":
                raise ValueError(f"Plan '{clean_plan}' has status '{row['status']}', expected 'draft'.")

            payload = row["payload"]
            plant_id = payload["plant_id"]
            lines = payload.get("lines", [])

            # Pre-load plant FG stock buckets
            cur.execute(
                """
                SELECT fg_stock_id, product_id, location_id, plant_id, on_hand, allocated,
                       reserved, damaged_rejected, blocked, qc_hold, in_transit
                FROM scm.finished_goods_stock
                WHERE plant_id = %s;
                """,
                (plant_id,)
            )
            fg_rows = cur.fetchall()

            fg_buckets: list[FGStockBucket] = [
                FGStockBucket(
                    fg_stock_id=r["fg_stock_id"],
                    product_id=r["product_id"],
                    location_id=r["location_id"],
                    plant_id=r["plant_id"],
                    on_hand=to_decimal(r["on_hand"]),
                    allocated=to_decimal(r["allocated"]),
                    reserved=to_decimal(r["reserved"]),
                    damaged_rejected=to_decimal(r["damaged_rejected"]),
                    blocked=to_decimal(r["blocked"]),
                    qc_hold=to_decimal(r["qc_hold"]),
                    in_transit=to_decimal(r["in_transit"])
                )
                for r in fg_rows
            ]

            fg_ledger: dict[int, Decimal] = {}
            fg_results: list[dict[str, Any]] = []

            for line in lines:
                pid = line["product_id"]
                ordered_qty = to_decimal(line["ordered_qty"])

                line_buckets = [b for b in fg_buckets if b.product_id == pid]
                avail_total = Decimal("0.0")
                for b in line_buckets:
                    consumed = fg_ledger.get(b.fg_stock_id, Decimal("0.0"))
                    avail_total += max(Decimal("0.0"), b.net_available - consumed)

                fg_take = min(ordered_qty, avail_total)
                rem_needed = ordered_qty - fg_take

                # Update in-memory FG ledger
                rem_take = fg_take
                for b in line_buckets:
                    if rem_take <= 0:
                        break
                    consumed = fg_ledger.get(b.fg_stock_id, Decimal("0.0"))
                    avail = max(Decimal("0.0"), b.net_available - consumed)
                    take = min(rem_take, avail)
                    if take > 0:
                        fg_ledger[b.fg_stock_id] = consumed + take
                        rem_take -= take

                fg_results.append({
                    "order_item_id": line["order_item_id"],
                    "product_id": pid,
                    "available_qty": float(avail_total),
                    "fg_take": float(fg_take),
                    "remainder_needed": float(rem_needed),
                    "origin_warehouse_id": "W02" if plant_id == "P01" else "W04"
                })

            payload["fg_results"] = fg_results
            payload["step"] = "fg_checked"

            cur.execute(
                "UPDATE scm.inventory_check_plans SET payload = %s WHERE plan_id = %s;",
                (json.dumps(payload), clean_plan)
            )

    return {
        "plan_id": clean_plan,
        "fg_checked": True,
        "lines": fg_results
    }


# ============================================================================
# Tool 3: check_bom_availability
# ============================================================================

@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def check_bom_availability(plan_id: str) -> dict[str, Any]:
    """Explode BOM for remaining required quantities, check material availability, and compute lot A / lot B splits.

    Args:
        plan_id: Active plan identifier.

    Returns:
        Summary of the evaluation: overall_route, per-line buildable units, lot splits, and shortfalls.
    """
    if is_hybrid():
        from src.data import inventory_hybrid

        return inventory_hybrid.check_bom_availability(plan_id)
    clean_plan = plan_id.strip()

    with get_inv_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT payload, status FROM scm.inventory_check_plans WHERE plan_id = %s;", (clean_plan,))
            row = cur.fetchone()
            if not row:
                raise ValueError(f"Plan '{clean_plan}' not found.")

            payload = row["payload"]
            plant_id = payload["plant_id"]
            as_of_date = parse_date(payload.get("as_of")) or current_plant_date(plant_id)
            lines = payload.get("lines", [])

            # 1. Pre-load FG buckets
            cur.execute(
                "SELECT fg_stock_id, product_id, location_id, plant_id, on_hand, allocated, reserved, damaged_rejected, blocked, qc_hold, in_transit FROM scm.finished_goods_stock;"
            )
            fg_buckets = [
                FGStockBucket(
                    fg_stock_id=r["fg_stock_id"],
                    product_id=r["product_id"],
                    location_id=r["location_id"],
                    plant_id=r["plant_id"],
                    on_hand=to_decimal(r["on_hand"]),
                    allocated=to_decimal(r["allocated"]),
                    reserved=to_decimal(r["reserved"]),
                    damaged_rejected=to_decimal(r["damaged_rejected"]),
                    blocked=to_decimal(r["blocked"]),
                    qc_hold=to_decimal(r["qc_hold"]),
                    in_transit=to_decimal(r["in_transit"])
                )
                for r in cur.fetchall()
            ]

            # 2. Pre-load RM stock with material lots (expiry dates)
            cur.execute(
                """
                SELECT s.stock_id, s.location_id, s.material_id, s.lot_id, s.on_hand, s.allocated,
                       s.reserved, s.damaged_rejected, s.blocked, s.qc_hold, s.in_transit, s.plant_id,
                       l.expiry_date
                FROM scm.inventory_stock s
                LEFT JOIN scm.material_lots l ON l.lot_id = s.lot_id;
                """
            )
            rm_buckets = [
                StockBucket(
                    stock_id=r["stock_id"],
                    location_id=r["location_id"],
                    material_id=r["material_id"],
                    lot_id=r["lot_id"],
                    on_hand=to_decimal(r["on_hand"]),
                    allocated=to_decimal(r["allocated"]),
                    reserved=to_decimal(r["reserved"]),
                    damaged_rejected=to_decimal(r["damaged_rejected"]),
                    blocked=to_decimal(r["blocked"]),
                    qc_hold=to_decimal(r["qc_hold"]),
                    in_transit=to_decimal(r["in_transit"]),
                    plant_id=r["plant_id"],
                    expiry_date=parse_date(r["expiry_date"])
                )
                for r in cur.fetchall()
            ]

            # 3. Pre-load BOMs & BOM items & UOM conversions
            cur.execute("SELECT conversion_id, material_id, from_uom, to_uom, factor FROM scm.uom_conversions;")
            uom_convs = {(r["material_id"], r["from_uom"], r["to_uom"]): to_decimal(r["factor"]) for r in cur.fetchall()}

            cur.execute("SELECT bom_id, product_id, version, is_active, valid_from, valid_to FROM scm.bill_of_materials;")
            bom_headers = cur.fetchall()

            cur.execute("SELECT bom_item_id, bom_id, material_id, quantity, scrap_factor FROM scm.bom_items;")
            bom_items_rows = cur.fetchall()
            bom_items_by_bom: dict[str, list[BOMItemDef]] = {}
            for bi in bom_items_rows:
                bid = bi["bom_id"]
                bom_items_by_bom.setdefault(bid, []).append(
                    BOMItemDef(
                        material_id=bi["material_id"],
                        quantity=to_decimal(bi["quantity"]),
                        scrap_factor=to_decimal(bi["scrap_factor"])
                    )
                )

            boms_by_product: dict[str, list[BOMDef]] = {}
            for bh in bom_headers:
                pid = bh["product_id"]
                bid = bh["bom_id"]
                boms_by_product.setdefault(pid, []).append(
                    BOMDef(
                        bom_id=bid,
                        product_id=pid,
                        version=bh["version"],
                        is_active=bh["is_active"],
                        valid_from=parse_date(bh["valid_from"]),
                        valid_to=parse_date(bh["valid_to"]),
                        items=bom_items_by_bom.get(bid, [])
                    )
                )

            # 4. Pre-load Materials metadata
            cur.execute("SELECT material_id, name, unit_of_measure FROM scm.materials;")
            mats = cur.fetchall()
            mat_names = {m["material_id"]: m["name"] for m in mats}
            mat_uoms = {m["material_id"]: m["unit_of_measure"] for m in mats}

            cur.execute("SELECT DISTINCT material_id FROM scm.supplier_materials WHERE approved = true;")
            approved_mats = {r["material_id"] for r in cur.fetchall()}

            # Build EvaluationSnapshot
            snapshot = EvaluationSnapshot(
                plant_id=plant_id,
                as_of=as_of_date,
                fg_stock=fg_buckets,
                rm_stock=rm_buckets,
                boms=boms_by_product,
                material_names=mat_names,
                material_uoms=mat_uoms,
                supplier_approved_materials=approved_mats,
                production_lead_days=settings.production_lead_days,
                buffer_days=settings.buffer_days
            )

            # Build OrderLineInputs
            order_line_inputs = [
                OrderLineInput(
                    order_item_id=l["order_item_id"],
                    product_id=l["product_id"],
                    sku=l["sku"],
                    ordered_qty=to_decimal(l["ordered_qty"]),
                    requested_date=parse_date(l["requested_date"]) or as_of_date,
                    bom_id=l.get("bom_id"),
                    plant_id=l.get("plant_id")
                )
                for l in lines
            ]

            overall_route, eval_results, handoffs, warnings = InventoryEngine.evaluate_order(
                order_id=payload["order_id"],
                lines=order_line_inputs,
                snapshot=snapshot
            )

            # Convert eval_results to serializable format
            items_payload = []
            for r in eval_results:
                items_payload.append({
                    "order_item_id": r.order_item_id,
                    "product_id": r.product_id,
                    "sku": r.sku,
                    "ordered_qty": float(r.ordered_qty),
                    "requested_date": r.requested_date,
                    "route": r.route,
                    "fg": {
                        "available_qty": float(r.fg["available_qty"]),
                        "reserved_qty": float(r.fg["reserved_qty"]),
                        "origin_warehouse_id": r.fg["origin_warehouse_id"],
                        "reservation_ids": r.fg.get("reservation_ids", [])
                    },
                    "build_qty": float(r.build_qty),
                    "bom_id": r.bom_id,
                    "bom_version": r.bom_version,
                    "lot_a": {
                        "qty": float(r.lot_a["qty"]),
                        "reserved": r.lot_a["reserved"]
                    },
                    "lot_b": {
                        "qty": float(r.lot_b["qty"]),
                        "shortfalls": r.lot_b["shortfalls"]
                    },
                    "limiting_materials": r.limiting_materials,
                    "exceptions": r.exceptions
                })

            if payload.get("enable_ladder"):
                from src.services.ladder_service import apply_allocation_ladder

                overall_route, items_payload, handoffs, warnings, ladder_meta = apply_allocation_ladder(
                    read_cur=cur,
                    payload=payload,
                    snapshot=snapshot,
                    order_line_inputs=order_line_inputs,
                    base_overall_route=overall_route,
                    base_items_payload=items_payload,
                    base_handoffs=handoffs,
                    base_warnings=warnings,
                )
                payload["lots"] = ladder_meta["lots"]
                payload["ladder_steps"] = ladder_meta["ladder_steps"]
                payload["pending_reallocations"] = ladder_meta["pending_reallocations"]
                payload["urgency"] = ladder_meta["urgency"]
                payload["slack_days"] = ladder_meta["slack_days"]
            else:
                from src.services.ladder_service import build_item_lots

                dry_flag = bool(payload.get("dry_run", False))
                fallback_lots: list[dict[str, Any]] = []
                for it in items_payload:
                    excs = it.get("exceptions") or []
                    if it.get("product_id") == "UNMAPPED" or any(
                        "product_unmapped" in str(e) or "bom_missing" in str(e) for e in excs
                    ):
                        continue
                    fg_obj = it.get("fg") or {}
                    fallback_lots.extend(
                        build_item_lots(
                            order_id=str(payload["order_id"]),
                            order_item_id=str(it["order_item_id"]),
                            product_id=str(it["product_id"]),
                            origin_wh=str(fg_obj.get("origin_warehouse_id") or ("W02" if plant_id == "P01" else "W04")),
                            bom_id=it.get("bom_id"),
                            l1_qty=to_decimal(fg_obj.get("reserved_qty", 0)),
                            l3_qty=to_decimal((it.get("lot_a") or {}).get("qty", 0)),
                            l5_qty=to_decimal((it.get("lot_b") or {}).get("qty", 0)),
                            shortfalls=(it.get("lot_b") or {}).get("shortfalls", []),
                            dry_run=dry_flag,
                        )
                    )
                payload["lots"] = fallback_lots

            payload["overall_route"] = overall_route
            payload["items"] = items_payload
            payload["handoffs"] = handoffs
            payload["warnings"] = warnings
            payload["step"] = "bom_checked"

            cur.execute(
                "UPDATE scm.inventory_check_plans SET payload = %s WHERE plan_id = %s;",
                (json.dumps(payload, default=str), clean_plan)
            )

    return {
        "plan_id": clean_plan,
        "overall_route": overall_route,
        "items_count": len(items_payload),
        "items_summary": [
            {
                "order_item_id": it["order_item_id"],
                "product_id": it["product_id"],
                "route": it["route"],
                "fg_reserved": it["fg"]["reserved_qty"],
                "lot_a_qty": it["lot_a"]["qty"],
                "lot_b_qty": it["lot_b"]["qty"],
                "shortfalls_count": len(it["lot_b"]["shortfalls"])
            }
            for it in items_payload
        ],
        "warnings": warnings
    }


# ============================================================================
# Tool 4: reserve_stock
# ============================================================================

@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def reserve_stock(plan_id: str) -> dict[str, Any]:
    """Atomically commit soft reservations for finished goods and raw materials in a single database transaction.

    Args:
        plan_id: Active plan identifier.

    Returns:
        Confirmation of created reservation IDs and updated stock counters.
    """
    if is_hybrid():
        from src.data import inventory_hybrid

        return inventory_hybrid.reserve_stock(plan_id)
    clean_plan = plan_id.strip()

    with get_inv_connection() as conn:
        with conn.transaction():
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT payload, status, expires_at FROM scm.inventory_check_plans WHERE plan_id = %s FOR UPDATE;",
                    (clean_plan,)
                )
                row = cur.fetchone()
                if not row:
                    raise ValueError(f"Plan '{clean_plan}' not found.")

                payload = row["payload"]
                if payload.get("dry_run"):
                    logger.info("Dry run enabled, skipping DB reservations commit", extra={"plan_id": clean_plan})
                    cur.execute("UPDATE scm.inventory_check_plans SET status = 'committed' WHERE plan_id = %s;", (clean_plan,))
                    return {"plan_id": clean_plan, "status": "skipped_dry_run", "fg_reservations": [], "rm_reservations": []}

                if row["status"] == "committed" or payload.get("reservations_committed"):
                    logger.info("Plan already committed; returning idempotent reservation summary", extra={"plan_id": clean_plan})
                    existing_fg = [
                        rid
                        for it in payload.get("items", [])
                        for rid in (it.get("fg") or {}).get("reservation_ids", [])
                    ]
                    existing_rm = [
                        rid
                        for it in payload.get("items", [])
                        for mat_e in (it.get("lot_a") or {}).get("reserved", [])
                        for rid in mat_e.get("reservation_ids", [])
                    ]
                    return {
                        "plan_id": clean_plan,
                        "status": "already_committed",
                        "fg_reservations_count": len(existing_fg),
                        "rm_reservations_count": len(existing_rm),
                        "fg_reservations": existing_fg,
                        "rm_reservations": existing_rm,
                    }

                order_id = payload["order_id"]
                plant_id = payload["plant_id"]
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", (plant_id,))
                trigger = payload.get("trigger", "new_order")
                expires_at = datetime.now(UTC) + timedelta(days=settings.reservation_ttl_days)

                # 1. Amendment Handling: Lock stock rows FIRST in deterministic order, then release active soft reservations
                if trigger in ("order_amended", "supplier_date_moved", "rerun"):
                    # Lock RM stock rows referenced by active soft reservations before updating reservations
                    cur.execute(
                        """
                        SELECT stock_id
                        FROM scm.inventory_stock
                        WHERE stock_id IN (
                            SELECT stock_id FROM scm.stock_reservations
                            WHERE order_id = %s AND released_at IS NULL AND reservation_type = 'soft'
                        )
                        ORDER BY stock_id ASC
                        FOR UPDATE;
                        """,
                        (order_id,),
                    )
                    _ = cur.fetchall()
                    cur.execute(
                        """
                        SELECT reservation_id, stock_id, quantity
                        FROM scm.stock_reservations
                        WHERE order_id = %s AND released_at IS NULL AND reservation_type = 'soft'
                        ORDER BY reservation_id ASC
                        FOR UPDATE;
                        """,
                        (order_id,)
                    )
                    rm_to_release = cur.fetchall()
                    for r_rel in rm_to_release:
                        cur.execute(
                            "UPDATE scm.stock_reservations SET released_at = NOW(), released_reason = 'order_amended_recalculation' WHERE reservation_id = %s;",
                            (r_rel["reservation_id"],)
                        )
                        cur.execute(
                            "UPDATE scm.inventory_stock SET reserved = GREATEST(0, reserved - %s), updated_at = NOW() WHERE stock_id = %s;",
                            (r_rel["quantity"], r_rel["stock_id"])
                        )

                    # Lock FG stock rows referenced by active soft reservations before updating reservations
                    cur.execute(
                        """
                        SELECT fg_stock_id
                        FROM scm.finished_goods_stock
                        WHERE fg_stock_id IN (
                            SELECT fg_stock_id FROM scm.fg_reservations
                            WHERE order_id = %s AND released_at IS NULL AND reservation_type = 'soft'
                        )
                        ORDER BY fg_stock_id ASC
                        FOR UPDATE;
                        """,
                        (order_id,),
                    )
                    _ = cur.fetchall()
                    cur.execute(
                        """
                        SELECT reservation_id, fg_stock_id, quantity
                        FROM scm.fg_reservations
                        WHERE order_id = %s AND released_at IS NULL AND reservation_type = 'soft'
                        ORDER BY reservation_id ASC
                        FOR UPDATE;
                        """,
                        (order_id,)
                    )
                    fg_to_release = cur.fetchall()
                    for f_rel in fg_to_release:
                        cur.execute(
                            "UPDATE scm.fg_reservations SET released_at = NOW(), released_reason = 'order_amended_recalculation' WHERE reservation_id = %s;",
                            (f_rel["reservation_id"],)
                        )
                        cur.execute(
                            "UPDATE scm.finished_goods_stock SET reserved = GREATEST(0, reserved - %s), updated_at = NOW() WHERE fg_stock_id = %s;",
                            (f_rel["quantity"], f_rel["fg_stock_id"])
                        )

                    # Supersede existing alerts/proposals
                    cur.execute("UPDATE scm.shortage_alerts SET status = 'superseded', updated_at = NOW() WHERE order_id = %s AND status = 'open';", (order_id,))

                # 2. Commit FG Reservations
                created_fg_res = []
                fg_refs_by_item: dict[str, list[str]] = defaultdict(list)
                for item in payload.get("items", []):
                    fg_take = to_decimal(item["fg"].get("reserved_qty", 0))
                    if fg_take > 0:
                        cur.execute(
                            """
                            SELECT fg_stock_id, on_hand, allocated, reserved, damaged_rejected, blocked, qc_hold
                            FROM scm.finished_goods_stock
                            WHERE product_id = %s AND plant_id = %s
                            ORDER BY fg_stock_id ASC
                            FOR UPDATE;
                            """,
                            (item["product_id"], plant_id)
                        )
                        fg_rows = cur.fetchall()
                        rem_to_take = fg_take
                        for f_row in fg_rows:
                            if rem_to_take <= 0:
                                break
                            avail = f_row["on_hand"] - f_row["allocated"] - f_row["reserved"] - f_row["damaged_rejected"] - f_row["blocked"] - f_row["qc_hold"]
                            take = min(rem_to_take, max(Decimal(0), avail))
                            if take > 0:
                                rsv_id = f"RSV-FG-{uuid.uuid4().hex[:8].upper()}"
                                cur.execute(
                                    """
                                    INSERT INTO scm.fg_reservations (
                                        reservation_id, order_id, order_item_id, fg_stock_id,
                                        quantity, reservation_type, expires_at, plan_id, plant_id
                                    )
                                    VALUES (%s, %s, %s, %s, %s, 'soft', %s, %s, %s);
                                    """,
                                    (rsv_id, order_id, item["order_item_id"], f_row["fg_stock_id"], float(take), expires_at, clean_plan, plant_id)
                                )
                                cur.execute(
                                    "UPDATE scm.finished_goods_stock SET reserved = reserved + %s, updated_at = NOW() WHERE fg_stock_id = %s;",
                                    (float(take), f_row["fg_stock_id"])
                                )
                                created_fg_res.append(rsv_id)
                                fg_refs_by_item[str(item["order_item_id"])].append(rsv_id)
                                item["fg"].setdefault("reservation_ids", []).append(rsv_id)
                                rem_to_take -= take
                        if rem_to_take > Decimal("0.001"):
                            raise ValueError(
                                f"Insufficient live FG stock under lock for '{item['product_id']}' at plant {plant_id} "
                                f"(short {rem_to_take}); aborting partial reservation commit."
                            )

                # 3. Commit RM Reservations (FEFO order, batched for high throughput)
                created_rm_res = []
                mat_ids = list({
                    mat_entry["material_id"]
                    for it in payload.get("items", [])
                    for mat_entry in it.get("lot_a", {}).get("reserved", [])
                    if to_decimal(mat_entry["qty"]) > 0
                })

                stock_by_mat: dict[str, list[dict[str, Any]]] = defaultdict(list)
                if mat_ids:
                    cur.execute(
                        """
                        SELECT s.stock_id, s.material_id, s.on_hand, s.allocated, s.reserved, s.damaged_rejected,
                               s.blocked, s.qc_hold, l.expiry_date
                        FROM scm.inventory_stock s
                        LEFT JOIN scm.material_lots l ON l.lot_id = s.lot_id
                        WHERE s.material_id = ANY(%s) AND s.plant_id = %s
                        ORDER BY (l.expiry_date IS NULL), l.expiry_date ASC, s.stock_id ASC
                        FOR UPDATE OF s;
                        """,
                        (mat_ids, plant_id)
                    )
                    for r in cur.fetchall():
                        stock_by_mat[r["material_id"]].append(r)

                rm_insert_rows = []
                rm_update_rows = []
                rm_refs_by_item: dict[str, list[str]] = defaultdict(list)

                for item in payload.get("items", []):
                    lot_a = item.get("lot_a", {})
                    for mat_entry in lot_a.get("reserved", []):
                        mat_id = mat_entry["material_id"]
                        needed_qty = to_decimal(mat_entry["qty"])
                        if needed_qty <= 0:
                            continue

                        rm_rows = stock_by_mat.get(mat_id, [])
                        rem_to_take = needed_qty

                        for s_row in rm_rows:
                            if rem_to_take <= 0:
                                break
                            avail = s_row["on_hand"] - s_row["allocated"] - s_row["reserved"] - s_row["damaged_rejected"] - s_row["blocked"] - s_row["qc_hold"]
                            take = min(rem_to_take, max(Decimal(0), avail))
                            if take > 0:
                                rsv_id = f"RSV-RM-{uuid.uuid4().hex[:8].upper()}"
                                rm_insert_rows.append((
                                    rsv_id, order_id, s_row["stock_id"], float(take), expires_at,
                                    item["order_item_id"], item.get("bom_id"), clean_plan, plant_id
                                ))
                                rm_update_rows.append((float(take), s_row["stock_id"]))
                                s_row["reserved"] += take
                                created_rm_res.append(rsv_id)
                                rm_refs_by_item[str(item["order_item_id"])].append(rsv_id)
                                mat_entry.setdefault("reservation_ids", []).append(rsv_id)
                                rem_to_take -= take
                        if rem_to_take > Decimal("0.001"):
                            raise ValueError(
                                f"Insufficient live RM stock under lock for '{mat_id}' at plant {plant_id} "
                                f"(short {rem_to_take}); aborting partial reservation commit."
                            )

                if rm_insert_rows:
                    cur.executemany(
                        """
                        INSERT INTO scm.stock_reservations (
                            reservation_id, order_id, stock_id, quantity, expires_at,
                            order_item_id, bom_id, reservation_type, plan_id, plant_id
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, 'soft', %s, %s);
                        """,
                        rm_insert_rows
                    )
                if rm_update_rows:
                    cur.executemany(
                        "UPDATE scm.inventory_stock SET reserved = reserved + %s, updated_at = NOW() WHERE stock_id = %s;",
                        rm_update_rows
                    )

                for lot in payload.get("lots", []):
                    iid = str(lot.get("order_item_id") or "")
                    if lot.get("source") == "S1_free_fg" and fg_refs_by_item.get(iid):
                        lot["reserved_refs"] = list(fg_refs_by_item[iid])
                    elif lot.get("source") == "S3_free_rm" and rm_refs_by_item.get(iid):
                        lot["reserved_refs"] = list(rm_refs_by_item[iid])

                payload["reservations_committed"] = True
                cur.execute(
                    "UPDATE scm.inventory_check_plans SET status = 'committed', payload = %s WHERE plan_id = %s;",
                    (json.dumps(payload), clean_plan)
                )

    return {
        "plan_id": clean_plan,
        "status": "committed",
        "fg_reservations_count": len(created_fg_res),
        "rm_reservations_count": len(created_rm_res),
        "fg_reservations": created_fg_res,
        "rm_reservations": created_rm_res
    }


# ============================================================================
# Tool 5: record_shortfall
# ============================================================================

@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def record_shortfall(plan_id: str) -> dict[str, Any]:
    """Persist shortage alerts and replenishment proposals for Lot B material shortfalls into NeonDB.

    Args:
        plan_id: Active plan identifier.

    Returns:
        Summary of created shortage alerts and replenishment proposals.
    """
    if is_hybrid():
        from src.data import inventory_hybrid

        return inventory_hybrid.record_shortfall(plan_id)
    clean_plan = plan_id.strip()

    with get_inv_connection() as conn:
        with conn.transaction():
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT payload FROM scm.inventory_check_plans WHERE plan_id = %s;", (clean_plan,))
                row = cur.fetchone()
                if not row:
                    raise ValueError(f"Plan '{clean_plan}' not found.")

                payload = row["payload"]
                order_id = payload["order_id"]
                plant_id = payload["plant_id"]

                alerts_created = []
                proposals_created = []

                for item in payload.get("items", []):
                    lot_b = item.get("lot_b", {})
                    for sf in lot_b.get("shortfalls", []):
                        mat_id = sf["material_id"]
                        raw_need_by = sf.get("need_by_date")
                        need_by = parse_date(raw_need_by)
                        if need_by is None:
                            err_msg = (
                                f"Invalid or missing need_by_date ({raw_need_by!r}) for material '{mat_id}' on order '{order_id}'."
                            )
                            _record_shortfall_error_run(payload, err_msg)
                            raise ValueError(err_msg)
                        short_qty = float(sf["short_qty"])

                        alert_id = f"ALR-INV-{uuid.uuid4().hex[:8].upper()}"
                        cur.execute(
                            """
                            INSERT INTO scm.shortage_alerts (
                                alert_id, material_id, order_id, shortage_date, qty_short,
                                alert_type, status, tenant_id, plant_id
                            )
                            VALUES (%s, %s, %s, %s, %s, 'shortage', 'open', 'T001', %s);
                            """,
                            (alert_id, mat_id, order_id, need_by, short_qty, plant_id)
                        )
                        alerts_created.append(alert_id)

                        prop_id = f"PRP-INV-{uuid.uuid4().hex[:8].upper()}"
                        rationale = f"Order {order_id} needs {sf.get('name', mat_id)} before {sf['need_by_date']}; short by {short_qty} {sf.get('uom', 'PC')}"
                        cur.execute(
                            """
                            INSERT INTO scm.replenishment_proposals (
                                proposal_id, material_id, qty_needed, rationale, status,
                                tenant_id, plant_id
                            )
                            VALUES (%s, %s, %s, %s, 'proposed', 'T001', %s);
                            """,
                            (prop_id, mat_id, short_qty, rationale, plant_id)
                        )
                        proposals_created.append(prop_id)

                payload["shortfalls_recorded"] = True
                cur.execute(
                    "UPDATE scm.inventory_check_plans SET payload = %s WHERE plan_id = %s;",
                    (json.dumps(payload), clean_plan)
                )

    return {
        "plan_id": clean_plan,
        "alerts_count": len(alerts_created),
        "proposals_count": len(proposals_created),
        "alert_ids": alerts_created,
        "proposal_ids": proposals_created
    }


def _record_shortfall_error_run(payload: dict[str, Any], error_msg: str) -> None:
    """Persist an error run audit row in an independent transaction before raising."""
    try:
        run_id = f"RUN-ERR-{uuid.uuid4().hex[:12].upper()}"
        req_id = str(payload.get("request_id") or f"REQ-ERR-{uuid.uuid4().hex[:10].upper()}")
        with get_inv_connection() as econn, econn.transaction(), econn.cursor() as ecur:
            ecur.execute(
                """
                INSERT INTO scm.inventory_check_runs (
                    run_id, request_id, order_id, trigger, mode, overall_route,
                    plant_id, plant_source, result, error, duration_ms, created_at
                )
                VALUES (%s, %s, %s, %s, %s, 'exception', %s, %s, %s::jsonb, %s, 0, NOW())
                ON CONFLICT (request_id) DO UPDATE
                SET overall_route = 'exception',
                    error = EXCLUDED.error,
                    result = EXCLUDED.result;
                """,
                (
                    run_id,
                    req_id,
                    payload.get("order_id"),
                    payload.get("trigger", "new_order"),
                    payload.get("mode", "deterministic"),
                    payload.get("plant_id"),
                    payload.get("plant_source"),
                    json.dumps({"error": error_msg, "status": "error"}),
                    error_msg[:1000],
                ),
            )
    except Exception as log_exc:
        logger.warning(f"Failed to record shortfall error run: {log_exc}")


# ============================================================================
# Tool 6: get_inventory_result
# ============================================================================

@retry(
    retry=retry_if_exception_type((psycopg.OperationalError, psycopg.DatabaseError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def get_inventory_result(plan_id: str, explanation: str = "") -> dict[str, Any]:
    """Assemble final InventoryResult contract and write audit entry into scm.inventory_check_runs.

    Args:
        plan_id: Active plan identifier.
        explanation: Optional concise explanation (at most 3 sentences) from the LLM.

    Returns:
        Structured InventoryResult object matching the Orchestrator contract.
    """
    if is_hybrid():
        from src.data import inventory_hybrid

        return inventory_hybrid.get_inventory_result(plan_id, explanation)
    clean_plan = plan_id.strip()

    with get_inv_connection() as conn:
        with conn.transaction():
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT payload, status, created_at FROM scm.inventory_check_plans WHERE plan_id = %s;", (clean_plan,))
                row = cur.fetchone()
                if not row:
                    raise ValueError(f"Plan '{clean_plan}' not found.")

                payload = row["payload"]
                order_id = payload["order_id"]
                req_id = payload["request_id"]
                plant_id = payload["plant_id"]
                as_of = payload.get("as_of", datetime.now(UTC).isoformat())
                overall_route = payload.get("overall_route", "exception")
                items = payload.get("items", [])
                handoffs = payload.get("handoffs", {"logistics": [], "production_planning": [], "rfq": []})
                warnings = payload.get("warnings", [])

                # Generate fallback explanation if blank
                clean_exp = explanation.strip()
                if not clean_exp:
                    if overall_route == "stock_available":
                        clean_exp = f"Order {order_id} is fully covered by finished goods stock at plant {plant_id} and reserved for logistics dispatch."
                    elif overall_route == "full_material":
                        clean_exp = f"Order {order_id} is fully covered by available raw materials at plant {plant_id} and handed off to Production Planning."
                    elif overall_route == "partial_material":
                        clean_exp = f"Order {order_id} split into Lot A for immediate production and Lot B with raw material shortfalls sent to RFQ procurement."
                    elif overall_route == "no_material":
                        clean_exp = f"Order {order_id} has zero buildable units from available raw materials and is entirely routed to RFQ procurement."
                    elif overall_route == "allocated_pending_approval":
                        clean_exp = f"Order {order_id} evaluated at plant {plant_id} with reallocation candidate(s) awaiting planner approval."
                    elif overall_route == "exception":
                        clean_exp = f"Order {order_id} encountered an exception during inventory evaluation: {', '.join(payload.get('exceptions', ['validation_failure']))}."
                    else:
                        clean_exp = f"Order {order_id} evaluated with mixed routes across multi-line items."

                result_dict = {
                    "schema_version": "2.0",
                    "request_id": req_id,
                    "order_id": order_id,
                    "plant_id": plant_id,
                    "plant_source": payload.get("plant_source"),
                    "as_of": as_of,
                    "overall_route": overall_route,
                    "items": items,
                    "lots": payload.get("lots", []),
                    "handoffs": handoffs,
                    "warnings": warnings,
                    "explanation": clean_exp,
                    "mode": payload.get("mode", "deterministic"),
                    "plan_id": clean_plan,
                    "ladder_steps": payload.get("ladder_steps", []),
                    "pending_reallocations": payload.get("pending_reallocations", []),
                    "urgency": payload.get("urgency"),
                    "slack_days": payload.get("slack_days"),
                }

                # Validate with Pydantic
                InventoryResult.model_validate(result_dict)

                # Persist lot rows cleanly (zero DELETE so inventory_agent_service least-privilege holds)
                if not payload.get("dry_run", False):
                    active_lot_ids: list[str] = []
                    for lot in result_dict["lots"]:
                        active_lot_ids.append(lot["lot_id"])
                        cur.execute(
                            """
                            INSERT INTO scm.inventory_lots (
                                lot_id, run_id, order_id, order_item_id, product_id, qty,
                                source, status, fg_origin_warehouse_id, bom_id,
                                reserved_refs, donor_orders, proposal_id, shortfalls, next_agents, flags,
                                created_at, updated_at
                            )
                            VALUES (
                                %s, NULL, %s, %s, %s, %s,
                                %s, %s, %s, %s,
                                %s::jsonb, %s::jsonb, %s, %s::jsonb, %s::jsonb, %s::jsonb,
                                NOW(), NOW()
                            )
                            ON CONFLICT (lot_id) DO UPDATE
                            SET order_id = EXCLUDED.order_id,
                                order_item_id = EXCLUDED.order_item_id,
                                product_id = EXCLUDED.product_id,
                                qty = EXCLUDED.qty,
                                source = EXCLUDED.source,
                                status = EXCLUDED.status,
                                fg_origin_warehouse_id = EXCLUDED.fg_origin_warehouse_id,
                                bom_id = EXCLUDED.bom_id,
                                reserved_refs = EXCLUDED.reserved_refs,
                                donor_orders = EXCLUDED.donor_orders,
                                proposal_id = EXCLUDED.proposal_id,
                                shortfalls = EXCLUDED.shortfalls,
                                next_agents = EXCLUDED.next_agents,
                                flags = EXCLUDED.flags,
                                updated_at = NOW();
                            """,
                            (
                                lot["lot_id"],
                                order_id,
                                lot["order_item_id"],
                                lot["product_id"],
                                float(lot["qty"]),
                                lot["source"],
                                lot["status"],
                                lot.get("fg_origin_warehouse_id"),
                                lot.get("bom_id"),
                                json.dumps(lot.get("reserved_refs") or []),
                                json.dumps(lot.get("donor_orders") or []),
                                lot.get("proposal_id"),
                                json.dumps(lot.get("shortfalls") or []),
                                json.dumps(lot.get("next_agents") or []),
                                json.dumps(lot.get("flags") or []),
                            ),
                        )
                    if active_lot_ids:
                        cur.execute(
                            """
                            UPDATE scm.inventory_lots
                            SET qty = 0,
                                flags = COALESCE(flags, '[]'::jsonb) || '["superseded"]'::jsonb,
                                updated_at = NOW()
                            WHERE order_id = %s
                              AND NOT (lot_id = ANY(%s))
                              AND qty > 0;
                            """,
                            (order_id, active_lot_ids),
                        )

                order_to_check_ms: int | None = None
                raw_created = payload.get("order_created_at")
                if raw_created:
                    try:
                        created_dt = datetime.fromisoformat(str(raw_created))
                        if created_dt.tzinfo is None:
                            created_dt = created_dt.replace(tzinfo=UTC)
                        order_to_check_ms = max(0, int((datetime.now(UTC) - created_dt).total_seconds() * 1000))
                    except ValueError:
                        order_to_check_ms = None

                # Insert audit log into scm.inventory_check_runs
                run_id = f"RUN-INV-{uuid.uuid4().hex[:12].upper()}"
                cur.execute(
                    """
                    INSERT INTO scm.inventory_check_runs (
                        run_id, request_id, order_id, trigger, mode, overall_route,
                        result, duration_ms, plant_id, plant_source, order_to_check_ms, created_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 100, %s, %s, %s, NOW())
                    ON CONFLICT (request_id) DO UPDATE
                    SET result = EXCLUDED.result,
                        overall_route = EXCLUDED.overall_route,
                        plant_id = EXCLUDED.plant_id,
                        plant_source = EXCLUDED.plant_source,
                        order_to_check_ms = EXCLUDED.order_to_check_ms;
                    """,
                    (
                        run_id,
                        req_id,
                        order_id,
                        payload.get("trigger", "new_order"),
                        payload.get("mode", "deterministic"),
                        overall_route,
                        json.dumps(result_dict),
                        plant_id,
                        payload.get("plant_source"),
                        order_to_check_ms,
                    )
                )

    return result_dict
