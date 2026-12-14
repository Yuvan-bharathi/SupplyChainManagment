"""Single centralized plant resolution for all order entry points.

Precedence order:
1. Explicit caller override (`request_plant_id`), e.g. API or CLI flag -> plant_source = 'request'
2. Order header `plant_id` (when set on dataset/existing order) -> plant_source = 'order'
3. Active destination rule in `scm.plant_assignment_rules` (matching dest_city/dest_state) -> plant_source = 'rule'
4. Configured `DEFAULT_PLANT_ID` (logs WARNING whenever used) -> plant_source = 'default'

Never writes `plant_id` back to `public.customer_orders`.
"""

from __future__ import annotations

import re
from typing import Any

from psycopg import errors as pg_errors

from src.config import get_settings
from src.data.backend import is_hybrid
from src.logging_setup import setup_logger

logger = setup_logger("plant_resolver")


def _clean_opt(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return s or None


def _tokens_for_address(ship_to: str) -> tuple[str, set[str]]:
    low = ship_to.lower()
    tokens = {tok for tok in re.split(r"[^a-z0-9]+", low) if tok}
    return low, tokens


def _match_rule(dest_city: str | None, dest_state: str | None, ship_to: str) -> bool:
    low, tokens = _tokens_for_address(ship_to)
    if dest_city:
        city_clean = " ".join(re.split(r"[^a-z0-9]+", dest_city.lower())).strip()
        if not city_clean:
            return False
        if " " in city_clean:
            if city_clean not in " ".join(re.split(r"[^a-z0-9]+", low)):
                return False
        elif city_clean not in tokens:
            return False
    if dest_state:
        state_clean = " ".join(re.split(r"[^a-z0-9]+", dest_state.lower())).strip()
        if not state_clean:
            return False
        if " " in state_clean:
            if state_clean not in " ".join(re.split(r"[^a-z0-9]+", low)):
                return False
        elif state_clean not in tokens:
            return False
    return bool(dest_city or dest_state)


def _resolve_plant_redis(order_id: str, source: str, request_plant_id: str | None, order_plant_id: str | None,
                         ship_to: str | None) -> tuple[str, str]:
    """Same precedence as the SQL version, reading the order store and the seeded plant rules from Redis."""
    from src.data import refstore
    from src.data.factory import get_order_store

    settings = get_settings()
    req_p = _clean_opt(request_plant_id)
    if req_p:
        return req_p.upper(), "request"
    ord_p, addr = _clean_opt(order_plant_id), _clean_opt(ship_to)
    clean_oid = str(order_id or "").strip()
    if (ord_p is None or addr is None) and clean_oid:
        row = get_order_store().find_by_ref(clean_oid)
        if row:
            ord_p = ord_p or _clean_opt(row.get("plant_id"))
            addr = addr or _clean_opt(row.get("ship_to_address")) or _clean_opt(row.get("ship_to"))
    if ord_p:
        return ord_p.upper(), "order"
    if addr:
        rules = sorted((r for r in refstore.all_rows("plant_assignment_rules") if r.get("is_active")),
                       key=lambda r: (r.get("priority") or 0, r.get("rule_id") or 0))
        for r in rules:
            if _match_rule(r.get("dest_city"), r.get("dest_state"), addr) and _clean_opt(r.get("plant_id")):
                return str(r["plant_id"]).strip().upper(), "rule"
    default_p = settings.default_plant_id.strip().upper()
    logger.warning(
        f"Order '{order_id}' (source={source}) has no plant_id and matched no plant rule; "
        f"using DEFAULT_PLANT_ID='{default_p}' (plant_source='default').",
        extra={"order_id": order_id, "source": source, "plant_id": default_p, "plant_source": "default"},
    )
    return default_p, "default"


def resolve_plant(
    cur: Any,
    *,
    order_id: str,
    source: str = "intake",
    request_plant_id: str | None = None,
    order_plant_id: str | None = None,
    ship_to: str | None = None,
) -> tuple[str, str]:
    """Resolve `(plant_id, plant_source)` for an order cleanly in one place."""
    if is_hybrid():
        return _resolve_plant_redis(order_id, source, request_plant_id, order_plant_id, ship_to)
    settings = get_settings()

    req_p = _clean_opt(request_plant_id)
    if req_p:
        return req_p.upper(), "request"

    ord_p = _clean_opt(order_plant_id)
    addr = _clean_opt(ship_to)

    # Load order metadata from DB only if caller didn't supply both order_plant_id and ship_to
    if cur is not None and (ord_p is None or addr is None):
        clean_src = (source or "intake").strip().lower()
        clean_oid = str(order_id or "").strip()
        if clean_oid:
            if clean_src == "intake":
                cur.execute(
                    """
                    SELECT plant_id, COALESCE(NULLIF(TRIM(ship_to_address), ''), NULLIF(TRIM(ship_to), '')) AS ship_addr
                    FROM public.customer_orders
                    WHERE order_id = %s OR customer_po_no = %s OR id::text = %s
                    ORDER BY id DESC LIMIT 1;
                    """,
                    (clean_oid, clean_oid, clean_oid),
                )
            else:
                cur.execute(
                    """
                    SELECT plant_id, ship_to AS ship_addr
                    FROM scm.customer_orders
                    WHERE order_id = %s;
                    """,
                    (clean_oid,),
                )
            row = cur.fetchone()
            if row:
                db_p = row["plant_id"] if isinstance(row, dict) else row[0]
                db_addr = row["ship_addr"] if isinstance(row, dict) else row[1]
                if ord_p is None:
                    ord_p = _clean_opt(db_p)
                if addr is None:
                    addr = _clean_opt(db_addr)

    if ord_p:
        return ord_p.upper(), "order"

    if addr and cur is not None:
        try:
            cur.execute(
                """
                SELECT dest_city, dest_state, plant_id
                FROM scm.plant_assignment_rules
                WHERE is_active = TRUE
                ORDER BY priority ASC, rule_id ASC;
                """
            )
            rules = cur.fetchall()
            for r in rules:
                rcity = r["dest_city"] if isinstance(r, dict) else r[0]
                rstate = r["dest_state"] if isinstance(r, dict) else r[1]
                rplant = r["plant_id"] if isinstance(r, dict) else r[2]
                if _match_rule(rcity, rstate, addr) and _clean_opt(rplant):
                    return str(rplant).strip().upper(), "rule"
        except pg_errors.UndefinedTable:
            # Optional table before migration is applied
            pass

    default_p = settings.default_plant_id.strip().upper()
    logger.warning(
        f"Order '{order_id}' (source={source}) has no plant_id and matched no plant rule; "
        f"using DEFAULT_PLANT_ID='{default_p}' (plant_source='default').",
        extra={"order_id": order_id, "source": source, "plant_id": default_p, "plant_source": "default"},
    )
    return default_p, "default"
