"""Pure deterministic inventory arithmetic and routing engine.

All quantities are handled as Decimal. No LLM calls, unit guessing, or floating point errors.
"""

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal, DecimalException
from typing import Any, Literal
from zoneinfo import ZoneInfo

from psycopg import errors as pg_errors

# Supported routes
RouteType = Literal["stock_available", "full_material", "partial_material", "no_material", "mixed", "exception"]

PLANT_TIMEZONES: dict[str, str] = {
    "P01": "Asia/Kolkata",
    "P02": "Asia/Kolkata",
}

INTAKE_ELIGIBLE_STATUSES = frozenset({"extracted", "approved"})
REFUSED_ORDER_STATUSES = frozenset({
    "needs_review",
    "declined",
    "cancelled",
    "closed",
    "delivered",
    "shipped",
    "in_production",
})


class OrderNotEligibleError(ValueError):
    """Raised when an order status is ineligible for inventory evaluation."""


class NoOrderItemsYetError(ValueError):
    """Raised when an intake order exists but has zero line items committed yet."""


def origin_warehouse_for(plant_id: str | None) -> str:
    """Finished-goods origin for a plant: the legacy W02/W04 warehouses for P01/P02, else the plant itself
    (manufacturing360 tracks stock per plant, not per warehouse)."""
    return {"P01": "W02", "P02": "W04"}.get(str(plant_id or ""), str(plant_id or ""))


def current_plant_date(plant_id: str | None = None) -> date:
    """Return today's calendar date in the target manufacturing plant's local timezone."""
    clean = (plant_id or "P01").strip().upper()
    tz_name = PLANT_TIMEZONES.get(clean, "Asia/Kolkata")
    return datetime.now(ZoneInfo(tz_name)).date()


def check_order_status_eligibility(order_id: str, source: str, order_status: str | None, force: bool = False) -> None:
    """Enforce order eligibility gate before running inventory evaluation."""
    if force:
        return
    clean_st = (order_status or "").strip().lower()
    if source == "intake":
        if clean_st not in INTAKE_ELIGIBLE_STATUSES:
            raise OrderNotEligibleError(
                f"Order '{order_id}' (source=intake) has status '{clean_st or 'NULL'}' and is refused; "
                f"only {sorted(INTAKE_ELIGIBLE_STATUSES)} orders are eligible."
            )
    else:
        if clean_st in REFUSED_ORDER_STATUSES:
            raise OrderNotEligibleError(
                f"Order '{order_id}' (source=dataset) has status '{clean_st}' and is refused for inventory check."
            )


_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)


def normalize_product_name(name: str | None) -> str:
    """Normalize product text by case, spacing, and punctuation only (no fuzzy matching)."""
    if not name:
        return ""
    cleaned = _PUNCT_RE.sub(" ", str(name).lower())
    return " ".join(cleaned.split())


@dataclass
class ProductCatalogMaps:
    """Exact lookup structures for scm.products and scm.product_aliases."""

    valid_product_ids: set[str]
    sku_map: dict[str, str]
    name_norm_map: dict[str, str]
    customer_alias_sku: dict[tuple[str, str], str] = field(default_factory=dict)
    customer_alias_name: dict[tuple[str, str], str] = field(default_factory=dict)
    global_alias_sku: dict[str, str] = field(default_factory=dict)
    global_alias_name: dict[str, str] = field(default_factory=dict)
    customer_name_to_id: dict[str, str] = field(default_factory=dict)


def load_product_maps(cur: Any) -> tuple[dict[str, str], dict[str, str]]:
    """Load exact uppercase-SKU and lowercase-name mappings from scm.products."""
    from src.data.backend import is_hybrid

    if is_hybrid():
        from src.data import refstore

        sku_h: dict[str, str] = {}
        name_h: dict[str, str] = {}
        for p in refstore.all_rows("products"):
            if p.get("sku"):
                sku_h[str(p["sku"]).strip().upper()] = p["product_id"]
            if p.get("name"):
                name_h[str(p["name"]).strip().lower()] = p["product_id"]
        return sku_h, name_h
    cur.execute("SELECT product_id, sku, name FROM scm.products;")
    all_prods = cur.fetchall()
    sku_map: dict[str, str] = {}
    name_map: dict[str, str] = {}
    for p in all_prods:
        pid = p["product_id"] if isinstance(p, dict) else p[0]
        sku = p["sku"] if isinstance(p, dict) else p[1]
        name = p["name"] if isinstance(p, dict) else p[2]
        if sku:
            sku_map[sku.strip().upper()] = pid
        if name:
            name_map[name.strip().lower()] = pid
    return sku_map, name_map


def _load_product_catalog_redis() -> ProductCatalogMaps:
    """Catalogue from the Redis reference collections: manufacturing360 products, runtime aliases, seeded customers."""
    from src.data import refstore

    cat = ProductCatalogMaps(valid_product_ids=set(), sku_map={}, name_norm_map={})
    for p in refstore.all_rows("products"):
        pid = str(p["product_id"]).strip()
        cat.valid_product_ids.add(pid.upper())
        if p.get("sku"):
            cat.sku_map[str(p["sku"]).strip().upper()] = pid
        norm = normalize_product_name(str(p["name"])) if p.get("name") else ""
        if norm:
            cat.name_norm_map[norm] = pid
    from src.data.intake_admin_hybrid import runtime_aliases

    aliases = [*refstore.all_rows("product_aliases"), *runtime_aliases()]  # snapshot aliases + planner-created ones
    for a in sorted(aliases, key=lambda x: str(x.get("alias_id"))):
        apid = str(a.get("product_id") or "").strip()
        if not apid:
            continue
        cid = str(a["customer_id"]).strip().upper() if a.get("customer_id") and str(a["customer_id"]).strip() else None
        if a.get("alias_sku") and str(a["alias_sku"]).strip():
            sku_u = str(a["alias_sku"]).strip().upper()
            (cat.customer_alias_sku.__setitem__((cid, sku_u), apid) if cid else cat.global_alias_sku.__setitem__(sku_u, apid))
        nm = normalize_product_name(str(a["alias_name_norm"])) if a.get("alias_name_norm") else ""
        if nm:
            (cat.customer_alias_name.__setitem__((cid, nm), apid) if cid else cat.global_alias_name.__setitem__(nm, apid))
    for c in refstore.all_rows("customers"):
        if c.get("customer_id") and c.get("name"):
            cat.customer_name_to_id[normalize_product_name(str(c["name"]))] = str(c["customer_id"]).strip().upper()
    return cat


def load_product_catalog(cur: Any) -> ProductCatalogMaps:
    """Load scm.products plus optional scm.product_aliases for exact multi-step matching."""
    from src.data.backend import is_hybrid

    if is_hybrid():
        return _load_product_catalog_redis()
    cur.execute("SELECT product_id, sku, name FROM scm.products;")
    all_prods = cur.fetchall()
    valid_ids: set[str] = set()
    sku_map: dict[str, str] = {}
    name_norm_map: dict[str, str] = {}
    for p in all_prods:
        pid = str(p["product_id"] if isinstance(p, dict) else p[0]).strip()
        sku = p["sku"] if isinstance(p, dict) else p[1]
        name = p["name"] if isinstance(p, dict) else p[2]
        if pid:
            valid_ids.add(pid.upper())
        if sku:
            sku_map[str(sku).strip().upper()] = pid
        if name:
            norm = normalize_product_name(str(name))
            if norm:
                name_norm_map[norm] = pid

    cust_sku: dict[tuple[str, str], str] = {}
    cust_name: dict[tuple[str, str], str] = {}
    glob_sku: dict[str, str] = {}
    glob_name: dict[str, str] = {}

    if cur is not None:
        try:
            cur.execute("SAVEPOINT sp_load_aliases;")
        except Exception:
            pass
        try:
            cur.execute(
                """
                SELECT customer_id, alias_sku, alias_name_norm, product_id
                FROM scm.product_aliases
                ORDER BY alias_id ASC;
                """
            )
            for a in cur.fetchall():
                cid = a["customer_id"] if isinstance(a, dict) else a[0]
                asku = a["alias_sku"] if isinstance(a, dict) else a[1]
                aname = a["alias_name_norm"] if isinstance(a, dict) else a[2]
                apid = str(a["product_id"] if isinstance(a, dict) else a[3]).strip()
                if not apid:
                    continue
                cid_clean = str(cid).strip().upper() if cid and str(cid).strip() else None
                if asku and str(asku).strip():
                    sku_u = str(asku).strip().upper()
                    if cid_clean:
                        cust_sku[(cid_clean, sku_u)] = apid
                    else:
                        glob_sku[sku_u] = apid
                if aname and str(aname).strip():
                    nm = normalize_product_name(str(aname))
                    if nm:
                        if cid_clean:
                            cust_name[(cid_clean, nm)] = apid
                        else:
                            glob_name[nm] = apid
            try:
                cur.execute("RELEASE SAVEPOINT sp_load_aliases;")
            except Exception:
                pass
        except pg_errors.UndefinedTable:
            try:
                cur.execute("ROLLBACK TO SAVEPOINT sp_load_aliases;")
            except Exception:
                pass

    cust_name_to_id: dict[str, str] = {}
    if cur is not None:
        try:
            cur.execute("SAVEPOINT sp_load_custs;")
        except Exception:
            pass
        try:
            cur.execute("SELECT customer_id, name FROM scm.customers;")
            for cr in cur.fetchall():
                cid_v = cr["customer_id"] if isinstance(cr, dict) else cr[0]
                cname_v = cr["name"] if isinstance(cr, dict) else cr[1]
                if cid_v and cname_v:
                    cust_name_to_id[normalize_product_name(str(cname_v))] = str(cid_v).strip().upper()
            try:
                cur.execute("RELEASE SAVEPOINT sp_load_custs;")
            except Exception:
                pass
        except pg_errors.UndefinedTable:
            try:
                cur.execute("ROLLBACK TO SAVEPOINT sp_load_custs;")
            except Exception:
                pass

    return ProductCatalogMaps(
        valid_product_ids=valid_ids,
        sku_map=sku_map,
        name_norm_map=name_norm_map,
        customer_alias_sku=cust_sku,
        customer_alias_name=cust_name,
        global_alias_sku=glob_sku,
        global_alias_name=glob_name,
        customer_name_to_id=cust_name_to_id,
    )


def resolve_product_id(
    sku: str | None,
    product_name: str | None,
    sku_map: dict[str, str] | ProductCatalogMaps,
    name_map: dict[str, str] | None = None,
    explicit_product_id: str | None = None,
    customer_id: str | None = None,
    customer_candidates: list[str] | None = None,
) -> str | None:
    """Resolve an order item to scm.products.product_id using exact matches only (zero fuzzy matching).

    Order:
    1. Valid explicit product_id in scm.products
    2. Exact SKU in scm.products
    3. Customer-specific alias in scm.product_aliases (exact SKU, then normalized alias name)
    4. Global alias in scm.product_aliases (exact SKU, then normalized alias name)
    5. Exact normalized name (case, spacing, punctuation only) in scm.products
    """
    if isinstance(sku_map, ProductCatalogMaps):
        cat = sku_map
    else:
        raw_nm = name_map or {}
        cat = ProductCatalogMaps(
            valid_product_ids={str(v).upper() for v in (set(sku_map.values()) | set(raw_nm.values()))},
            sku_map={str(k).strip().upper(): v for k, v in sku_map.items()},
            name_norm_map={normalize_product_name(k): v for k, v in raw_nm.items() if normalize_product_name(k)},
        )

    if explicit_product_id:
        exp_clean = explicit_product_id.strip().upper()
        if exp_clean in cat.valid_product_ids:
            # Map back to canonical case if present in sku/name values
            for pid in (*cat.sku_map.values(), *cat.name_norm_map.values()):
                if pid.upper() == exp_clean:
                    return pid
            return explicit_product_id.strip()

    sku_clean = (sku or "").strip().upper()
    name_norm = normalize_product_name(product_name)

    # Step 1: exact SKU in scm.products
    if sku_clean and sku_clean in cat.sku_map:
        return cat.sku_map[sku_clean]

    # Step 2: customer-specific alias (check supplied customer_id/client_name and mapped scm.customers ID)
    cust_keys: list[str] = []
    for cand in [customer_id, *(customer_candidates or [])]:
        if cand and str(cand).strip():
            cu = str(cand).strip().upper()
            if cu not in cust_keys:
                cust_keys.append(cu)
            mapped_cid = cat.customer_name_to_id.get(normalize_product_name(str(cand)))
            if mapped_cid and mapped_cid not in cust_keys:
                cust_keys.append(mapped_cid)

    for ckey in cust_keys:
        if sku_clean and (ckey, sku_clean) in cat.customer_alias_sku:
            return cat.customer_alias_sku[(ckey, sku_clean)]
        if name_norm and (ckey, name_norm) in cat.customer_alias_name:
            return cat.customer_alias_name[(ckey, name_norm)]

    # Step 3: global alias (customer_id IS NULL)
    if sku_clean and sku_clean in cat.global_alias_sku:
        return cat.global_alias_sku[sku_clean]
    if name_norm and name_norm in cat.global_alias_name:
        return cat.global_alias_name[name_norm]

    # Step 4: exact normalized name (case, spacing & punctuation only)
    if name_norm and name_norm in cat.name_norm_map:
        return cat.name_norm_map[name_norm]

    return None


def to_decimal(val: Any, default: Decimal = Decimal("0.0")) -> Decimal:
    """Safely convert value to Decimal."""
    if val is None:
        return default
    if isinstance(val, Decimal):
        return val
    try:
        s = str(val).strip()
        if not s or s.lower() == "none" or s.lower() == "null":
            return default
        return Decimal(s)
    except (ValueError, DecimalException):
        return default


def parse_date(val: Any) -> date | None:
    """Safely parse date from date, datetime, or ISO string."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    try:
        s = str(val).strip()
        if "T" in s:
            s = s.split("T")[0]
        elif " " in s:
            s = s.split(" ")[0]
        return date.fromisoformat(s)
    except Exception:
        return None


def subtract_working_days(
    start_date: date,
    working_days: int,
    work_days_of_week: set[int] = {0, 1, 2, 3, 4, 5}  # Mon-Sat (Sunday=6 non-working)
) -> date:
    """Subtract working_days from start_date according to CAL-STD (Mon-Sat working)."""
    current = start_date
    remaining = working_days
    while remaining > 0:
        current -= timedelta(days=1)
        if current.weekday() in work_days_of_week:
            remaining -= 1
    return current


@dataclass
class OrderLineInput:
    order_item_id: str
    product_id: str
    sku: str
    ordered_qty: Decimal
    requested_date: date
    bom_id: str | None = None
    plant_id: str | None = None


@dataclass
class StockBucket:
    stock_id: str
    location_id: str
    material_id: str
    lot_id: str | None
    on_hand: Decimal
    allocated: Decimal
    reserved: Decimal
    damaged_rejected: Decimal
    blocked: Decimal
    qc_hold: Decimal
    in_transit: Decimal
    plant_id: str
    expiry_date: date | None = None

    @property
    def raw_available(self) -> Decimal:
        return self.on_hand - self.allocated - self.reserved - self.damaged_rejected - self.blocked - self.qc_hold

    @property
    def net_available(self) -> Decimal:
        return max(Decimal("0.0"), self.raw_available)


@dataclass
class FGStockBucket:
    fg_stock_id: int
    product_id: str
    location_id: str
    plant_id: str
    on_hand: Decimal
    allocated: Decimal
    reserved: Decimal
    damaged_rejected: Decimal
    blocked: Decimal
    qc_hold: Decimal
    in_transit: Decimal

    @property
    def raw_available(self) -> Decimal:
        return self.on_hand - self.allocated - self.reserved - self.damaged_rejected - self.blocked - self.qc_hold

    @property
    def net_available(self) -> Decimal:
        return max(Decimal("0.0"), self.raw_available)


@dataclass
class BOMItemDef:
    material_id: str
    quantity: Decimal
    scrap_factor: Decimal = Decimal("0.0")
    uom: str = "PC"
    uom_factor: Decimal = Decimal("1.0")  # Conversion factor if BOM unit != Material unit

    @property
    def per_unit_requirement(self) -> Decimal:
        """Effective requirement per 1 unit of product including scrap and UOM conversion."""
        return self.quantity * (Decimal("1.0") + self.scrap_factor) * self.uom_factor


@dataclass
class BOMDef:
    bom_id: str
    product_id: str
    version: str
    is_active: bool
    valid_from: date | None
    valid_to: date | None
    items: list[BOMItemDef] = field(default_factory=list)


@dataclass
class ShortfallItem:
    material_id: str
    name: str
    uom: str
    required_qty: Decimal
    available_qty: Decimal
    short_qty: Decimal
    need_by_date: str
    inbound_in_transit_qty: Decimal = Decimal("0.0")
    other_plant_available_qty: Decimal = Decimal("0.0")


@dataclass
class ItemEvaluationResult:
    order_item_id: str
    product_id: str
    sku: str
    ordered_qty: Decimal
    requested_date: str
    route: RouteType
    fg: dict[str, Any]
    build_qty: Decimal
    bom_id: str | None
    bom_version: str | None
    lot_a: dict[str, Any]
    lot_b: dict[str, Any]
    limiting_materials: list[str] = field(default_factory=list)
    exceptions: list[str] = field(default_factory=list)


@dataclass
class EvaluationSnapshot:
    """Pre-loaded consistent database snapshot for evaluation."""
    plant_id: str
    as_of: date
    fg_stock: list[FGStockBucket]
    rm_stock: list[StockBucket]
    boms: dict[str, list[BOMDef]]  # product_id -> list of BOM revisions
    material_names: dict[str, str] = field(default_factory=dict)
    material_uoms: dict[str, str] = field(default_factory=dict)
    supplier_approved_materials: set[str] = field(default_factory=set)
    production_lead_days: int = 7
    buffer_days: int = 3


class InventoryEngine:
    """Pure deterministic inventory allocation and shortfall computation engine."""

    @classmethod
    def evaluate_order(
        cls,
        order_id: str,
        lines: list[OrderLineInput],
        snapshot: EvaluationSnapshot
    ) -> tuple[RouteType, list[ItemEvaluationResult], dict[str, list[str]], list[str]]:
        """Evaluate order lines in ascending order_item_id order with an in-memory ledger."""
        # Sort lines deterministically
        sorted_lines = sorted(lines, key=lambda l: l.order_item_id)

        # In-memory ledger to prevent double-allocating shared materials across lines
        # Key: stock_id -> Decimal (consumed so far)
        stock_consumed_ledger: dict[str, Decimal] = {}
        fg_consumed_ledger: dict[int, Decimal] = {}

        results: list[ItemEvaluationResult] = []
        warnings: list[str] = []

        handoffs = {
            "logistics": [],
            "production_planning": [],
            "rfq": []
        }

        for line in sorted_lines:
            line_res, line_warnings = cls._evaluate_single_line(
                line=line,
                snapshot=snapshot,
                stock_consumed_ledger=stock_consumed_ledger,
                fg_consumed_ledger=fg_consumed_ledger
            )
            results.append(line_res)
            warnings.extend(line_warnings)

            # Build handoffs
            if line_res.fg.get("reserved_qty", Decimal(0)) > 0:
                handoffs["logistics"].append(f"{line.order_item_id}:{line_res.fg.get('origin_warehouse_id', 'W02')}")

            if line_res.route in ("full_material", "partial_material"):
                handoffs["production_planning"].append(line.order_item_id)

            if line_res.route in ("partial_material", "no_material"):
                handoffs["rfq"].append(line.order_item_id)

        # Compute overall_route
        routes = {r.route for r in results}
        if any(r.exceptions for r in results) or "exception" in routes:
            overall_route: RouteType = "exception"
        elif len(routes) == 1:
            overall_route = list(routes)[0]
        else:
            overall_route = "mixed"

        return overall_route, results, handoffs, warnings

    @classmethod
    def _evaluate_single_line(
        cls,
        line: OrderLineInput,
        snapshot: EvaluationSnapshot,
        stock_consumed_ledger: dict[str, Decimal],
        fg_consumed_ledger: dict[int, Decimal]
    ) -> tuple[ItemEvaluationResult, list[str]]:
        warnings: list[str] = []
        exceptions: list[str] = []

        req_date_str = line.requested_date.isoformat() if line.requested_date else ""

        # Base structure
        fg_info: dict[str, Any] = {
            "available_qty": Decimal("0.0"),
            "reserved_qty": Decimal("0.0"),
            "origin_warehouse_id": origin_warehouse_for(snapshot.plant_id),
            "reservation_ids": []
        }
        lot_a_info: dict[str, Any] = {"qty": Decimal(0), "reserved": []}
        lot_b_info: dict[str, Any] = {"qty": Decimal(0), "shortfalls": []}

        # 1. Product mapping check
        if not line.product_id or line.product_id == "UNMAPPED":
            exceptions.append("product_unmapped")
            return ItemEvaluationResult(
                order_item_id=line.order_item_id,
                product_id=line.product_id or "UNMAPPED",
                sku=line.sku,
                ordered_qty=line.ordered_qty,
                requested_date=req_date_str,
                route="exception",
                fg=fg_info,
                build_qty=Decimal(0),
                bom_id=None,
                bom_version=None,
                lot_a=lot_a_info,
                lot_b=lot_b_info,
                exceptions=exceptions
            ), warnings

        # 2. Finished Goods Check
        plant_fg_stock = [
            b for b in snapshot.fg_stock
            if b.product_id == line.product_id and b.plant_id == snapshot.plant_id
        ]

        total_fg_available = Decimal("0.0")
        for b in plant_fg_stock:
            if b.raw_available < 0:
                warnings.append(f"Negative FG raw availability on {b.location_id}: {b.raw_available}")
            already_consumed = fg_consumed_ledger.get(b.fg_stock_id, Decimal("0.0"))
            avail = max(Decimal("0.0"), b.net_available - already_consumed)
            total_fg_available += avail

        fg_take = min(line.ordered_qty, total_fg_available)
        fg_info["available_qty"] = total_fg_available
        fg_info["reserved_qty"] = fg_take

        # Deduct FG from ledger
        remaining_to_take_fg = fg_take
        for b in plant_fg_stock:
            if remaining_to_take_fg <= 0:
                break
            already_consumed = fg_consumed_ledger.get(b.fg_stock_id, Decimal("0.0"))
            avail = max(Decimal("0.0"), b.net_available - already_consumed)
            take_from_bucket = min(remaining_to_take_fg, avail)
            if take_from_bucket > 0:
                fg_consumed_ledger[b.fg_stock_id] = already_consumed + take_from_bucket
                remaining_to_take_fg -= take_from_bucket

        remainder_needed = line.ordered_qty - fg_take

        # If FG covers all: route = stock_available
        if remainder_needed <= 0:
            return ItemEvaluationResult(
                order_item_id=line.order_item_id,
                product_id=line.product_id,
                sku=line.sku,
                ordered_qty=line.ordered_qty,
                requested_date=req_date_str,
                route="stock_available",
                fg=fg_info,
                build_qty=Decimal(0),
                bom_id=None,
                bom_version=None,
                lot_a=lot_a_info,
                lot_b=lot_b_info
            ), warnings

        # 3. BOM Selection & Validation
        product_boms = snapshot.boms.get(line.product_id, [])
        # Active and valid as of snapshot.as_of
        valid_boms = [
            b for b in product_boms
            if b.is_active
            and (b.valid_from is None or b.valid_from <= snapshot.as_of)
            and (b.valid_to is None or b.valid_to >= snapshot.as_of)
        ]

        # Specific bom_id override if provided by dataset
        if line.bom_id:
            valid_boms = [b for b in valid_boms if b.bom_id == line.bom_id]

        if len(valid_boms) != 1:
            exceptions.append("bom_missing_or_ambiguous")
            return ItemEvaluationResult(
                order_item_id=line.order_item_id,
                product_id=line.product_id,
                sku=line.sku,
                ordered_qty=line.ordered_qty,
                requested_date=req_date_str,
                route="exception",
                fg=fg_info,
                build_qty=remainder_needed,
                bom_id=None,
                bom_version=None,
                lot_a=lot_a_info,
                lot_b=lot_b_info,
                exceptions=exceptions
            ), warnings

        bom = valid_boms[0]

        # 4. Material Availability and Units Buildable Calculation
        units_buildable_per_material: dict[str, Decimal] = {}
        material_available_map: dict[str, Decimal] = {}
        material_buckets_map: dict[str, list[StockBucket]] = {}

        for bi in bom.items:
            mat_id = bi.material_id
            per_unit = bi.per_unit_requirement

            # Plant raw material buckets
            rm_buckets = [
                b for b in snapshot.rm_stock
                if b.material_id == mat_id and b.plant_id == snapshot.plant_id
            ]

            # Exclude expired lots as of snapshot.as_of
            valid_rm_buckets = [
                b for b in rm_buckets
                if b.expiry_date is None or b.expiry_date > snapshot.as_of
            ]

            # FEFO sort: earliest expiry first, non-lot last
            valid_rm_buckets.sort(key=lambda b: (b.expiry_date is None, b.expiry_date))

            # Total available for this material minus ledger
            total_mat_avail = Decimal("0.0")
            for b in valid_rm_buckets:
                if b.raw_available < 0:
                    warnings.append(f"Negative RM raw availability on {b.stock_id}: {b.raw_available}")
                consumed = stock_consumed_ledger.get(b.stock_id, Decimal("0.0"))
                avail = max(Decimal("0.0"), b.net_available - consumed)
                total_mat_avail += avail

            material_available_map[mat_id] = total_mat_avail
            material_buckets_map[mat_id] = valid_rm_buckets

            # Calculate buildable units: floor(available / per_unit_requirement)
            if per_unit > Decimal("0.0"):
                buildable = Decimal(math.floor(total_mat_avail / per_unit))
            else:
                buildable = remainder_needed

            units_buildable_per_material[mat_id] = max(Decimal(0), buildable)

        # Bottleneck buildable is the minimum across all BOM items
        if units_buildable_per_material:
            min_buildable = min(units_buildable_per_material.values())
        else:
            min_buildable = Decimal(0)

        lot_a_qty = min(remainder_needed, min_buildable)
        lot_b_qty = remainder_needed - lot_a_qty

        # Identify limiting materials (those that capped lot_a)
        limiting_materials = [
            m for m, b_qty in units_buildable_per_material.items()
            if b_qty == min_buildable and lot_b_qty > 0
        ]

        # 5. Allocate Lot A Materials & Update In-Memory Ledger
        lot_a_reserved_list = []
        if lot_a_qty > 0:
            for bi in bom.items:
                mat_id = bi.material_id
                # Round reserved quantity UP to ceiling
                req_qty_lot_a = (lot_a_qty * bi.per_unit_requirement).quantize(Decimal("0.001"), rounding=ROUND_CEILING)

                # Consume from buckets using FEFO
                rem_to_consume = req_qty_lot_a
                for b in material_buckets_map.get(mat_id, []):
                    if rem_to_consume <= 0:
                        break
                    consumed_so_far = stock_consumed_ledger.get(b.stock_id, Decimal("0.0"))
                    avail = max(Decimal("0.0"), b.net_available - consumed_so_far)
                    take = min(rem_to_consume, avail)
                    if take > 0:
                        stock_consumed_ledger[b.stock_id] = consumed_so_far + take
                        rem_to_consume -= take

                lot_a_reserved_list.append({
                    "material_id": mat_id,
                    "qty": float(req_qty_lot_a),
                    "reservation_ids": []
                })

        lot_a_info["qty"] = lot_a_qty
        lot_a_info["reserved"] = lot_a_reserved_list

        # 6. Compute Shortfalls for Lot B
        shortfalls_list: list[dict[str, Any]] = []
        if lot_b_qty > 0:
            need_by = subtract_working_days(
                line.requested_date,
                snapshot.production_lead_days + snapshot.buffer_days
            )
            need_by_str = need_by.isoformat()

            if snapshot.plant_id in ("P01", "P02"):
                other_plant = "P02" if snapshot.plant_id == "P01" else "P01"
            else:  # any other plant that holds stock (informational availability at "the other plant")
                other_plant = next((p for p in sorted({b.plant_id for b in snapshot.rm_stock if b.plant_id})
                                    if p != snapshot.plant_id), "")

            for bi in bom.items:
                mat_id = bi.material_id
                req_for_lot_b = (lot_b_qty * bi.per_unit_requirement).quantize(Decimal("0.001"), rounding=ROUND_CEILING)

                # Leftover available after Lot A
                req_for_lot_a = (lot_a_qty * bi.per_unit_requirement).quantize(Decimal("0.001"), rounding=ROUND_CEILING)
                total_avail = material_available_map.get(mat_id, Decimal("0.0"))
                leftover_after_lot_a = max(Decimal("0.0"), total_avail - req_for_lot_a)

                # Shortfall calculation
                short_qty = max(Decimal("0.0"), req_for_lot_b - leftover_after_lot_a)

                # Informational fields: inbound in_transit at plant and availability at other plant
                in_transit_qty = sum(
                    b.in_transit for b in snapshot.rm_stock
                    if b.material_id == mat_id and b.plant_id == snapshot.plant_id
                )
                other_plant_avail = sum(
                    b.net_available for b in snapshot.rm_stock
                    if b.material_id == mat_id and b.plant_id == other_plant
                )

                # Check supplier approval
                if short_qty > 0 and snapshot.supplier_approved_materials and mat_id not in snapshot.supplier_approved_materials:
                    exceptions.append("no_approved_supplier_for_shortfall")

                if short_qty > 0:
                    shortfalls_list.append({
                        "material_id": mat_id,
                        "name": snapshot.material_names.get(mat_id, mat_id),
                        "uom": snapshot.material_uoms.get(mat_id, bi.uom),
                        "required_qty": float(req_for_lot_b),
                        "available_qty": float(leftover_after_lot_a),
                        "short_qty": float(short_qty),
                        "need_by_date": need_by_str,
                        "inbound_in_transit_qty": float(in_transit_qty),
                        "other_plant_available_qty": float(other_plant_avail)
                    })

        lot_b_info["qty"] = lot_b_qty
        lot_b_info["shortfalls"] = shortfalls_list

        # 7. Decide Line Route
        if exceptions:
            route: RouteType = "exception"
        elif lot_b_qty == 0:
            route = "full_material"
        elif lot_a_qty > 0 and lot_b_qty > 0:
            route = "partial_material"
        else:
            route = "no_material"

        return ItemEvaluationResult(
            order_item_id=line.order_item_id,
            product_id=line.product_id,
            sku=line.sku,
            ordered_qty=line.ordered_qty,
            requested_date=req_date_str,
            route=route,
            fg=fg_info,
            build_qty=remainder_needed,
            bom_id=bom.bom_id,
            bom_version=bom.version,
            lot_a=lot_a_info,
            lot_b=lot_b_info,
            limiting_materials=limiting_materials,
            exceptions=exceptions
        ), warnings
