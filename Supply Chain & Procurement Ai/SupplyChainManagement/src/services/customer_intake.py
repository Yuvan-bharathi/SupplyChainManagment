"""Intake enrichment: customer master matching, account controls and per-field confidence.

Fail-open by design: any DB error returns an empty enrichment and the order keeps the existing
guardrail outcome. Only *positive* evidence of a problem (blocked account / credit hold) can
force ``needs_review``; a weak customer match is surfaced to the reviewer, not auto-blocked.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from difflib import SequenceMatcher
from typing import Any

ENRICH_TIMEOUT_S = 3.0

_SUFFIXES = {
    "ltd", "limited", "pvt", "private", "inc", "incorporated", "llc", "llp", "plc", "co", "corp", "corporation",
    "company", "gmbh", "ag", "sa", "bv", "pte", "the", "and", "&",
}


def normalize_company(name: str | None) -> str:
    tokens = re.findall(r"[a-z0-9]+", (name or "").lower())
    # light plural stemming so "Motor"/"Motors", "Industry"/"Industries" compare equal
    stem = [t[:-3] + "y" if t.endswith("ies") and len(t) > 4 else (t[:-1] if t.endswith("s") and len(t) > 3 else t)
            for t in tokens if t not in _SUFFIXES]
    return " ".join(stem)


def name_similarity(a: str | None, b: str | None) -> float:
    """Blend of sequence ratio and token-set Jaccard on normalised names (0..1)."""
    na, nb = normalize_company(a), normalize_company(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    jac = len(ta & tb) / len(ta | tb)
    sorted_seq = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    return round(max(seq, sorted_seq) * 0.6 + jac * 0.4, 4)


def match_customer(client_name: str | None, candidates: list[dict[str, Any]], threshold: float,
                   ambiguity_margin: float = 0.04) -> dict[str, Any]:
    """Best customer master match. ``status``: matched | ambiguous | unmatched."""
    scored = sorted(
        ({"customer_id": str(c["customer_id"]), "name": c.get("name"), "score": name_similarity(client_name, c.get("name"))}
         for c in candidates if c.get("customer_id")),
        key=lambda r: (-r["score"], r["customer_id"]),
    )
    top = scored[:3]
    if not top or top[0]["score"] < threshold:
        return {"status": "unmatched", "customer_id": None, "score": top[0]["score"] if top else 0.0, "alternatives": top}
    if len(top) > 1 and top[0]["score"] - top[1]["score"] < ambiguity_margin and top[1]["score"] >= threshold:
        return {"status": "ambiguous", "customer_id": None, "score": top[0]["score"], "alternatives": top}
    return {"status": "matched", "customer_id": top[0]["customer_id"], "score": top[0]["score"], "alternatives": top[1:]}


def field_confidence(order: Any, notes: list[str]) -> dict[str, Any]:
    """Per-field confidence (0..1) so the review UI can highlight exactly what to check."""
    joined = " ".join(notes).lower()
    inferred = "relative" in joined or "infer" in joined
    header = {
        "client_name": 0.95 if (order.client_name or "").strip() else 0.0,
        "po_number": 0.95 if (order.po_number or "").strip() else 0.4,
        "ship_to_address": 0.9 if (getattr(order, "ship_to_address", None) or "").strip() else 0.5,
        "currency": 0.9 if getattr(order, "currency", None) else 0.6,
    }
    items = []
    for it in order.items or []:
        price = 0.95
        if it.unit_price is None and it.line_total is None:
            price = 0.0
        elif it.unit_price is not None and it.line_total is not None:
            exp = float(it.quantity) * float(it.unit_price)
            if exp > 0 and abs(exp - float(it.line_total)) / exp > 0.01:
                price = 0.4
        items.append({
            "product": 0.95 if (it.product or "").strip() else 0.0,
            "sku": 0.95 if (getattr(it, "sku", None) or "").strip() else 0.6,
            "quantity": 0.95 if it.quantity and it.quantity > 0 else 0.0,
            "price": price,
            "expected_delivery_date": (0.75 if inferred else 0.95) if it.expected_delivery_date else 0.0,
        })
    return {"header": header, "items": items}


def low_confidence_fields(fc: dict[str, Any], threshold: float) -> list[str]:
    out = [f"header.{k}" for k, v in fc["header"].items() if v < threshold]
    for i, it in enumerate(fc["items"], start=1):
        out += [f"items[{i}].{k}" for k, v in it.items() if v < threshold]
    return out


def account_flags(control: dict[str, Any] | None) -> list[str]:
    if not control:
        return []
    flags = []
    if control.get("blocked"):
        flags.append("customer_blocked")
    if control.get("credit_hold"):
        flags.append("credit_hold")
    return flags


def enrich_order(order: Any, notes: list[str], *, tenant_id: str | None = None) -> dict[str, Any]:
    """Customer match + account controls + field confidence (tenant-scoped, fails closed on missing tenant)."""
    from src.config import get_settings

    s = get_settings()
    out: dict[str, Any] = {"field_confidence": field_confidence(order, notes)}
    out["low_confidence_fields"] = low_confidence_fields(out["field_confidence"], s.field_review_confidence)
    clean_tenant = (tenant_id or "").strip()
    if not clean_tenant:
        out["customer_match"] = {"status": "unmatched", "customer_id": None, "score": 0.0, "alternatives": []}
        out["enrichment_error"] = "missing_tenant_id"
        return out

    def lookup() -> dict[str, Any]:
        from psycopg.rows import dict_row
        from src.platform.db import connection

        res: dict[str, Any] = {}
        with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            # Separate enrichment connection establishes its own transaction-local tenant context
            cur.execute("SELECT set_config('app.tenant_id', %s, true);", (clean_tenant,))
            cur.execute("SELECT customer_id, name FROM scm.customers WHERE tenant_id = %s;", (clean_tenant,))
            customers = [dict(r) for r in cur.fetchall()]
            match = match_customer(order.client_name, customers, s.customer_match_threshold)
            res["customer_match"] = match
            if match["customer_id"]:
                cur.execute(
                    "SELECT customer_id, credit_hold, blocked, credit_limit, reason "
                    "FROM scm.customer_account_controls WHERE customer_id = %s AND tenant_id = %s;",
                    (match["customer_id"], clean_tenant),
                )
                row = cur.fetchone()
                control = dict(row) if row else None
                res["account_flags"] = account_flags(control)
                if control and control.get("reason"):
                    res["account_reason"] = control["reason"]
        return res

    # Hard deadline: an unhealthy inventory DB pool must never stall email intake.
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="intake-enrich")
    try:
        out.update(pool.submit(lookup).result(timeout=ENRICH_TIMEOUT_S))
    except FutureTimeout:
        out["enrichment_error"] = "timeout"
    except Exception as exc:  # noqa: BLE001 - enrichment must never block intake
        out["enrichment_error"] = type(exc).__name__
    finally:
        pool.shutdown(wait=False)
    return out


def review_reasons(enrichment: dict[str, Any]) -> list[str]:
    """Reasons that force needs_review (positive evidence only)."""
    reasons = []
    for f in enrichment.get("account_flags") or []:
        reasons.append(f"Customer account control: {f}" + (f" ({enrichment['account_reason']})" if enrichment.get("account_reason") else ""))
    if (enrichment.get("customer_match") or {}).get("status") == "ambiguous":
        alts = ", ".join(a["customer_id"] for a in enrichment["customer_match"]["alternatives"])
        reasons.append(f"Ambiguous customer match between {alts}")
    return reasons
