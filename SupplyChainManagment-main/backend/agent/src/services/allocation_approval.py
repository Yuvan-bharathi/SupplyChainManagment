"""Planner approval, transactional commit, stale detection, and events outbox (Inventory Agent v3).

Enforces strict planner-approval gating:
- No autonomous commits (AUTO_APPROVE_MAX_VALUE must remain 0).
- Locks affected stock & soft reservation rows in deterministic order.
- Re-runs constraints 1, 2, 3, and 6 on live data before committing; marks stale & regenerates if changed.
- Idempotent double-approve returns cleanly with zero duplicate mutations.
- Never modifies hard reservations or started/in-production orders.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row

from src.config import get_settings
from src.data.backend import is_hybrid
from src.engine.allocation_cost import evaluate_allocation_option
from src.engine.conflict_detector import (
    FG_RESOURCE_PREFIX,
    STARTED_OR_CLOSED_STATUSES,
    detect_conflicts,
)
from src.engine.inventory_engine import (
    INTAKE_ELIGIBLE_STATUSES,
    current_plant_date,
    to_decimal,
)
from src.logging_setup import setup_logger
from src.mcp_servers.allocation_server import build_conflict_context
from src.mcp_servers.inventory_server import get_inv_connection

logger = setup_logger("allocation_approval")


def list_proposals(status_filter: str | None = "pending_approval") -> list[dict[str, Any]]:
    """List allocation proposals optionally filtered by status."""
    if is_hybrid():
        from src.data import allocation_approval_hybrid

        return allocation_approval_hybrid.list_proposals(status_filter)
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            if status_filter:
                cur.execute(
                    """
                    SELECT p.proposal_id, p.conflict_id, c.plant_id, c.material_ids, c.order_ids,
                           p.status, p.recommended_option, p.mode, p.model_id,
                           p.created_at, p.expires_at, p.decided_by, p.decided_at, p.decision_option
                    FROM scm.allocation_proposals p
                    JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
                    WHERE p.status = %s
                    ORDER BY p.created_at DESC;
                    """,
                    (status_filter,),
                )
            else:
                cur.execute(
                    """
                    SELECT p.proposal_id, p.conflict_id, c.plant_id, c.material_ids, c.order_ids,
                           p.status, p.recommended_option, p.mode, p.model_id,
                           p.created_at, p.expires_at, p.decided_by, p.decided_at, p.decision_option
                    FROM scm.allocation_proposals p
                    JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
                    ORDER BY p.created_at DESC;
                    """
                )
            rows = cur.fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("created_at", "expires_at", "decided_at"):
            if isinstance(d.get(k), datetime):
                d[k] = d[k].isoformat()
        out.append(d)
    return out


def get_proposal_detail(proposal_id: str) -> dict[str, Any]:
    """Return full proposal details including baselines, risk signals, verifier report, and synthetic warnings."""
    if is_hybrid():
        from src.data import allocation_approval_hybrid

        row = allocation_approval_hybrid.get_proposal_detail(proposal_id)
        if not row:
            raise ValueError(f"Proposal '{proposal_id}' not found.")
        return {**row, "synthetic_data_warnings": _SYNTHETIC_WARNINGS}
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT p.*, c.plant_id, c.material_ids, c.order_ids, c.trigger AS conflict_trigger, c.status AS conflict_status
                FROM scm.allocation_proposals p
                JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
                WHERE p.proposal_id = %s;
                """,
                (proposal_id.strip(),),
            )
            row = cur.fetchone()
    if not row:
        raise ValueError(f"Proposal '{proposal_id}' not found.")

    d = dict(row)
    for k in ("created_at", "expires_at", "decided_at"):
        if isinstance(d.get(k), datetime):
            d[k] = d[k].isoformat()

    d["synthetic_data_warnings"] = _SYNTHETIC_WARNINGS
    return d


_SYNTHETIC_WARNINGS = [
    "scm.allocation_cost_params contains business ASSUMPTIONS (is_synthetic=TRUE) pending financial sign-off.",
    "scm.customer_commercial_terms contains synthetic customer tiers, penalty rates, and line-stop flags (is_synthetic=TRUE).",
    "scm.approved_substitutes contains synthetic engineering substitute rules (is_synthetic=TRUE).",
    "Business calendar CAL-STD is status 'proposed_default_pending_owner_confirmation'.",
    "All cost and delay metrics are indicative planning figures, NOT final customer promise dates.",
]


def _reopen_conflict_if_orders_open(cur: psycopg.Cursor[Any], conflict_id: str) -> bool:
    """Reopen a conflict when its competing orders remain open; return True if reopened."""
    cur.execute(
        "SELECT order_ids FROM scm.allocation_conflicts WHERE conflict_id = %s FOR UPDATE;",
        (conflict_id,),
    )
    crow = cur.fetchone()
    if not crow:
        return False
    oids = list(crow["order_ids"] if isinstance(crow, dict) else crow[0] or [])
    if not oids:
        return False

    cur.execute(
        """
        SELECT COUNT(*)
        FROM scm.customer_orders
        WHERE order_id = ANY(%s)
          AND COALESCE(status, 'confirmed') <> ALL(%s);
        """,
        (oids, list(STARTED_OR_CLOSED_STATUSES)),
    )
    r1 = cur.fetchone()
    scm_open = int((r1["count"] if isinstance(r1, dict) else r1[0]) or 0) if r1 else 0

    cur.execute(
        """
        SELECT COUNT(*)
        FROM public.customer_orders
        WHERE email_message_id IS NOT NULL
          AND COALESCE(NULLIF(order_id, ''), 'SO-E' || LPAD(id::text, 5, '0')) = ANY(%s)
          AND status = ANY(%s);
        """,
        (oids, list(INTAKE_ELIGIBLE_STATUSES | {"confirmed", "promised"})),
    )
    r2 = cur.fetchone()
    intake_open = int((r2["count"] if isinstance(r2, dict) else r2[0]) or 0) if r2 else 0

    if scm_open + intake_open > 0:
        cur.execute(
            "UPDATE scm.allocation_conflicts SET status = 'open', updated_at = now() WHERE conflict_id = %s;",
            (conflict_id,),
        )
        return True

    cur.execute(
        "UPDATE scm.allocation_conflicts SET status = 'expired', updated_at = now() WHERE conflict_id = %s;",
        (conflict_id,),
    )
    return False


def approve_proposal(
    proposal_id: str,
    option_id: str,
    decided_by: str,
    note: str = "",
    confirmations: list[str] | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Verify live stock & constraints in one transaction, detect stale state, and commit soft reservations + events."""
    settings = get_settings()
    if settings.auto_approve_max_value > 0:
        raise RuntimeError("Configuration violation: AUTO_APPROVE_MAX_VALUE must remain 0 in v3.")

    clean_pid = proposal_id.strip()
    clean_oid = option_id.strip()
    clean_by = decided_by.strip()
    if not clean_by:
        raise ValueError("decided_by is required for planner approval.")
    confs_lower = [c.strip().lower() for c in (confirmations or []) if c.strip()]
    eval_date = as_of_date or current_plant_date()
    expired_info: tuple[str, str] | None = None
    if is_hybrid():
        return _approve_hybrid(clean_pid, clean_oid, clean_by, note, confirmations, eval_date)

    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        for _once in (1,):
                # 1. Lock proposal row
                cur.execute(
                    """
                    SELECT p.*, c.plant_id, c.material_ids, c.order_ids, c.status AS conflict_status
                    FROM scm.allocation_proposals p
                    JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
                    WHERE p.proposal_id = %s
                    FOR UPDATE OF p;
                    """,
                    (clean_pid,),
                )
                prop = cur.fetchone()
                if not prop:
                    raise ValueError(f"Proposal '{clean_pid}' not found.")

                # Idempotency check
                if prop["status"] == "approved":
                    if prop["decision_option"] == clean_oid:
                        return {
                            "proposal_id": clean_pid,
                            "conflict_id": prop["conflict_id"],
                            "status": "approved",
                            "decision_option": clean_oid,
                            "idempotent": True,
                        }
                    raise ValueError(
                        f"Proposal '{clean_pid}' already approved with option '{prop['decision_option']}', cannot re-approve '{clean_oid}'."
                    )

                if prop["status"] != "pending_approval":
                    raise ValueError(f"Proposal '{clean_pid}' has status '{prop['status']}' and cannot be approved.")

                # TTL expiration check (PROPOSAL_TTL_HOURS = how long a planner has to approve a proposal)
                if prop["expires_at"] and prop["expires_at"] < datetime.now(UTC):
                    cur.execute("UPDATE scm.allocation_proposals SET status = 'expired' WHERE proposal_id = %s;", (clean_pid,))
                    reopened = _reopen_conflict_if_orders_open(cur, prop["conflict_id"])
                    if reopened:
                        expired_info = (prop["conflict_id"], prop["expires_at"].isoformat())
                        break
                    raise ValueError(f"Proposal '{clean_pid}' expired at {prop['expires_at'].isoformat()} (no open orders remain).")

                options = prop["options"] or []
                chosen_opt = next((o for o in options if o.get("option_id") == clean_oid), None)
                if not chosen_opt:
                    raise ValueError(f"Option '{clean_oid}' not found in proposal '{clean_pid}'.")

                # Verify planner explicitly confirmed any customer-approval substitutes
                needed_confs = chosen_opt.get("needs_planner_confirmation") or []
                for req_c in needed_confs:
                    sub_tok = str(req_c).split()[-1].lower()
                    if not any(sub_tok in c or str(req_c).lower() in c for c in confs_lower):
                        raise ValueError(
                            f"Missing required confirmation '{req_c}' in confirmations={confirmations}."
                        )

                plant_id = prop["plant_id"]
                allocs = chosen_opt.get("allocations") or []

                # Collect all resource IDs (FG:<product_id>, scarce RM, and RM substitutes) to lock deterministically
                all_mats = set(prop["material_ids"] or [])
                for al in allocs:
                    all_mats.add(al["material_id"])
                    sub = al.get("substitute") or {}
                    if sub.get("substitute_material_id"):
                        all_mats.add(sub["substitute_material_id"])
                lock_fg_pids = sorted({m[len(FG_RESOURCE_PREFIX) :] for m in all_mats if m.startswith(FG_RESOURCE_PREFIX)})
                lock_rm_mats = sorted({m for m in all_mats if not m.startswith(FG_RESOURCE_PREFIX)})

                # 2. Lock inventory_stock / finished_goods_stock & active soft reservations in deterministic order
                locked_stock_ids: list[str] = []
                if lock_rm_mats:
                    cur.execute(
                        """
                        SELECT stock_id, material_id, lot_id, on_hand, allocated, reserved,
                               damaged_rejected, blocked, qc_hold
                        FROM scm.inventory_stock
                        WHERE material_id = ANY(%s) AND plant_id = %s
                        ORDER BY stock_id ASC
                        FOR UPDATE;
                        """,
                        (lock_rm_mats, plant_id),
                    )
                    locked_stock_ids = [s["stock_id"] for s in cur.fetchall()]
                    if locked_stock_ids:
                        cur.execute(
                            """
                            SELECT reservation_id, order_id, stock_id, quantity, reservation_type
                            FROM scm.stock_reservations
                            WHERE stock_id = ANY(%s) AND released_at IS NULL
                            ORDER BY reservation_id ASC
                            FOR UPDATE;
                            """,
                            (locked_stock_ids,),
                        )
                        _ = cur.fetchall()

                locked_fg_ids: list[int] = []
                if lock_fg_pids:
                    cur.execute(
                        """
                        SELECT fg_stock_id, product_id, on_hand, allocated, reserved,
                               damaged_rejected, blocked, qc_hold
                        FROM scm.finished_goods_stock
                        WHERE product_id = ANY(%s) AND plant_id = %s
                        ORDER BY fg_stock_id ASC
                        FOR UPDATE;
                        """,
                        (lock_fg_pids, plant_id),
                    )
                    locked_fg_ids = [int(s["fg_stock_id"]) for s in cur.fetchall()]
                    if locked_fg_ids:
                        cur.execute(
                            """
                            SELECT reservation_id, order_id, fg_stock_id, quantity, reservation_type
                            FROM scm.fg_reservations
                            WHERE fg_stock_id = ANY(%s) AND released_at IS NULL
                            ORDER BY reservation_id ASC
                            FOR UPDATE;
                            """,
                            (locked_fg_ids,),
                        )
                        _ = cur.fetchall()

                # 3. Re-run hard constraints 1, 2, 3, and 6 against live locked DB state
                live_ctx, _ = build_conflict_context(cur, prop["conflict_id"], eval_date)
                live_eval = evaluate_allocation_option(live_ctx, allocs)

                # Also detect if movable pool changed since proposal generation
                prev_sig = (prop.get("baselines") or {}).get("pool_sig")
                live_sig_parts = []
                for mid in sorted(live_ctx.movable_pool.keys()):
                    eta_val = live_ctx.inbound_eta.get(mid)
                    eta_s = eta_val.isoformat() if eta_val is not None else "NONE"
                    live_sig_parts.append(f"{mid}:{live_ctx.movable_pool[mid]}:{eta_s}")
                live_sig = "|".join(live_sig_parts)

                is_stale = (not live_eval["valid"]) or (bool(prev_sig) and prev_sig != live_sig)
                if is_stale:
                    stale_reason = "; ".join(live_eval["errors"]) if live_eval["errors"] else f"Pool/ETA changed ({prev_sig} -> {live_sig})"
                    cur.execute(
                        """
                        UPDATE scm.allocation_proposals
                        SET status = 'stale',
                            decided_by = %s,
                            decided_at = now(),
                            decision_note = %s
                        WHERE proposal_id = %s;
                        """,
                        (clean_by, f"STALE: {stale_reason}", clean_pid),
                    )
                    # Commit stale status and trigger regeneration outside current tx after return
                    stale_conflict_id = prop["conflict_id"]
                    stale_mats = list(prop["material_ids"] or [])
                    is_stale_flag = True
                else:
                    is_stale_flag = False

                if not is_stale_flag:
                    # 4. Commit soft reservation changes & outbox events
                    now_utc = datetime.now(UTC)
                    res_expires = now_utc + timedelta(days=settings.reservation_ttl_days)
                    competing_order_ids = [o.order_id for o in live_ctx.orders]

                    # Record old soft reservations held by competing orders per (order_id, material_id)
                    old_soft_by_ord_mat: dict[tuple[str, str], Decimal] = {}
                    for o in live_ctx.orders:
                        for mid, sq in o.soft_held.items():
                            old_soft_by_ord_mat[(o.order_id, mid)] = sq

                    # Release all existing active SOFT reservations held by competing orders on locked RM & FG stocks
                    # (Never touch HARD reservations or started orders!)
                    if locked_stock_ids and competing_order_ids:
                        cur.execute(
                            """
                            SELECT r.reservation_id, r.stock_id, r.quantity, r.order_id, s.material_id
                            FROM scm.stock_reservations r
                            JOIN scm.inventory_stock s ON s.stock_id = r.stock_id
                            WHERE r.stock_id = ANY(%s)
                              AND r.order_id = ANY(%s)
                              AND r.reservation_type = 'soft'
                              AND r.released_at IS NULL
                            ORDER BY r.reservation_id ASC;
                            """,
                            (locked_stock_ids, competing_order_ids),
                        )
                        for rrow in cur.fetchall():
                            cur.execute(
                                """
                                UPDATE scm.stock_reservations
                                SET released_at = %s, released_reason = 'allocation_reallocated', updated_at = %s
                                WHERE reservation_id = %s;
                                """,
                                (now_utc, now_utc, rrow["reservation_id"]),
                            )
                            cur.execute(
                                """
                                UPDATE scm.inventory_stock
                                SET reserved = GREATEST(0, reserved - %s), updated_at = %s
                                WHERE stock_id = %s;
                                """,
                                (rrow["quantity"], now_utc, rrow["stock_id"]),
                            )

                    if locked_fg_ids and competing_order_ids:
                        cur.execute(
                            """
                            SELECT r.reservation_id, r.fg_stock_id, r.quantity, r.order_id, fg.product_id
                            FROM scm.fg_reservations r
                            JOIN scm.finished_goods_stock fg ON fg.fg_stock_id = r.fg_stock_id
                            WHERE r.fg_stock_id = ANY(%s)
                              AND r.order_id = ANY(%s)
                              AND r.reservation_type = 'soft'
                              AND r.released_at IS NULL
                            ORDER BY r.reservation_id ASC;
                            """,
                            (locked_fg_ids, competing_order_ids),
                        )
                        for fgrow in cur.fetchall():
                            cur.execute(
                                """
                                UPDATE scm.fg_reservations
                                SET released_at = %s, released_reason = 'allocation_reallocated', updated_at = %s
                                WHERE reservation_id = %s;
                                """,
                                (now_utc, now_utc, fgrow["reservation_id"]),
                            )
                            cur.execute(
                                """
                                UPDATE scm.finished_goods_stock
                                SET reserved = GREATEST(0, reserved - %s), updated_at = %s
                                WHERE fg_stock_id = %s;
                                """,
                                (fgrow["quantity"], now_utc, fgrow["fg_stock_id"]),
                            )

                    # Reload available RM stock rows ordered FEFO
                    avail_by_mat: dict[str, list[dict[str, Any]]] = {}
                    if lock_rm_mats:
                        cur.execute(
                            """
                            SELECT s.stock_id, s.material_id,
                                   GREATEST(0, s.on_hand - s.allocated - s.reserved - s.damaged_rejected - s.blocked - s.qc_hold) AS avail
                            FROM scm.inventory_stock s
                            LEFT JOIN scm.material_lots l ON l.lot_id = s.lot_id
                            WHERE s.material_id = ANY(%s)
                              AND s.plant_id = %s
                              AND (l.expiry_date IS NULL OR l.expiry_date >= %s)
                            ORDER BY s.material_id ASC, l.expiry_date ASC NULLS LAST, s.stock_id ASC;
                            """,
                            (lock_rm_mats, plant_id, eval_date),
                        )
                        for sr in cur.fetchall():
                            avail_by_mat.setdefault(sr["material_id"], []).append({
                                "stock_id": sr["stock_id"],
                                "avail": to_decimal(sr["avail"]),
                            })

                    # Reload available FG stock rows ordered by fg_stock_id ASC
                    avail_by_fg: dict[str, list[dict[str, Any]]] = {}
                    if lock_fg_pids:
                        cur.execute(
                            """
                            SELECT fg_stock_id, product_id,
                                   GREATEST(0, on_hand - allocated - reserved - damaged_rejected - blocked - qc_hold) AS avail
                            FROM scm.finished_goods_stock
                            WHERE product_id = ANY(%s) AND plant_id = %s
                            ORDER BY product_id ASC, fg_stock_id ASC;
                            """,
                            (lock_fg_pids, plant_id),
                        )
                        for fr in cur.fetchall():
                            avail_by_fg.setdefault(f"{FG_RESOURCE_PREFIX}{fr['product_id']}", []).append({
                                "fg_stock_id": int(fr["fg_stock_id"]),
                                "avail": to_decimal(fr["avail"]),
                            })

                    def _reserve_material(
                        oid: str,
                        mid_res: str,
                        qty_needed: Decimal,
                        bom_id_val: str | None,
                        _avail: dict[str, list[dict[str, Any]]] = avail_by_mat,
                        _avail_fg: dict[str, list[dict[str, Any]]] = avail_by_fg,
                        _exp: datetime = res_expires,
                        _plant: str = plant_id,
                        _now: datetime = now_utc,
                    ) -> list[str]:
                        rem = qty_needed
                        created_ids: list[str] = []
                        if mid_res.startswith(FG_RESOURCE_PREFIX):
                            for bucket in _avail_fg.get(mid_res, []):
                                if rem <= 0:
                                    break
                                take = min(rem, bucket["avail"])
                                if take <= 0:
                                    continue
                                rid = f"FGR-AL-{uuid.uuid4().hex[:10].upper()}"
                                cur.execute(
                                    """
                                    INSERT INTO scm.fg_reservations (
                                        reservation_id, order_id, order_item_id, fg_stock_id, quantity,
                                        reservation_type, expires_at, plant_id, created_at, updated_at
                                    )
                                    VALUES (%s, %s, %s, %s, %s, 'soft', %s, %s, %s, %s);
                                    """,
                                    (rid, oid, f"ITM-{oid}", bucket["fg_stock_id"], take, _exp, _plant, _now, _now),
                                )
                                cur.execute(
                                    """
                                    UPDATE scm.finished_goods_stock
                                    SET reserved = reserved + %s, updated_at = %s
                                    WHERE fg_stock_id = %s;
                                    """,
                                    (take, _now, bucket["fg_stock_id"]),
                                )
                                bucket["avail"] -= take
                                rem -= take
                                created_ids.append(rid)
                            if rem > Decimal("0.001"):
                                raise ValueError(f"Insufficient live FG stock while committing {mid_res} for {oid} (short {rem}).")
                            return created_ids

                        for bucket in _avail.get(mid_res, []):
                            if rem <= 0:
                                break
                            take = min(rem, bucket["avail"])
                            if take <= 0:
                                continue
                            rid = f"RES-AL-{uuid.uuid4().hex[:10].upper()}"
                            cur.execute(
                                """
                                INSERT INTO scm.stock_reservations (
                                    reservation_id, order_id, stock_id, quantity, expires_at,
                                    order_item_id, bom_id, reservation_type, plant_id, created_at, updated_at
                                )
                                VALUES (%s, %s, %s, %s, %s, %s, %s, 'soft', %s, %s, %s);
                                """,
                                (rid, oid, bucket["stock_id"], take, _exp, f"ITM-{oid}", bom_id_val, _plant, _now, _now),
                            )
                            cur.execute(
                                """
                                UPDATE scm.inventory_stock
                                SET reserved = reserved + %s, updated_at = %s
                                WHERE stock_id = %s;
                                """,
                                (take, _now, bucket["stock_id"]),
                            )
                            bucket["avail"] -= take
                            rem -= take
                            created_ids.append(rid)
                        if rem > Decimal("0.001"):
                            raise ValueError(f"Insufficient live stock while committing {mid_res} for {oid} (short {rem}).")
                        return created_ids

                    events_created: list[dict[str, Any]] = []
                    recipient_orders: set[str] = set()
                    displaced_donors: dict[str, list[str]] = {}
                    order_shortfall_totals: dict[str, Decimal] = {}
                    order_delay_map = live_eval.get("delay_days", {})

                    for al in allocs:
                        oid = al["order_id"]
                        mid = al["material_id"]
                        from_stk = to_decimal(al.get("from_stock_qty", 0))
                        shortfall = to_decimal(al.get("shortfall_qty", 0))
                        order_shortfall_totals[oid] = order_shortfall_totals.get(oid, Decimal(0)) + shortfall

                        res_ids_new: list[str] = []
                        if from_stk > 0:
                            res_ids_new.extend(_reserve_material(oid, mid, from_stk, None))

                        sub = al.get("substitute") or {}
                        sub_qty = to_decimal(sub.get("qty", 0))
                        sub_mid = sub.get("substitute_material_id")
                        if sub_qty > 0 and sub_mid:
                            res_ids_new.extend(_reserve_material(oid, sub_mid, sub_qty, None))
                            if any(sub.get("substitute_id", "").lower() in c for c in confs_lower):
                                # Confirmed customer approval substitute
                                pass
                            elif sub.get("substitute_id"):
                                sub_row = next((s for s in live_ctx.substitutes if s.substitute_id == sub.get("substitute_id")), None)
                                if sub_row and sub_row.requires_customer_approval:
                                    cur.execute(
                                        """
                                        INSERT INTO scm.allocation_events (order_id, event_type, proposal_id, payload)
                                        VALUES (%s, 'awaiting_substitute_approval', %s, %s);
                                        """,
                                        (oid, clean_pid, json.dumps({"substitute_id": sub.get("substitute_id"), "qty": float(sub_qty)})),
                                    )
                                    events_created.append({"order_id": oid, "event_type": "awaiting_substitute_approval"})

                        old_soft = old_soft_by_ord_mat.get((oid, mid), Decimal(0))
                        if from_stk > old_soft:
                            recipient_orders.add(oid)
                            cur.execute(
                                """
                                INSERT INTO scm.allocation_events (order_id, event_type, proposal_id, payload)
                                VALUES (%s, 'reallocated_in', %s, %s);
                                """,
                                (oid, clean_pid, json.dumps({"material_id": mid, "old_qty": float(old_soft), "new_qty": float(from_stk), "reservation_ids": res_ids_new})),
                            )
                            events_created.append({"order_id": oid, "event_type": "reallocated_in"})
                        elif from_stk < old_soft:
                            displaced_donors.setdefault(oid, []).append(mid)
                            cur.execute(
                                """
                                INSERT INTO scm.allocation_events (order_id, event_type, proposal_id, payload)
                                VALUES (%s, 'reallocated_out', %s, %s);
                                """,
                                (oid, clean_pid, json.dumps({"material_id": mid, "old_qty": float(old_soft), "new_qty": float(from_stk)})),
                            )
                            events_created.append({"order_id": oid, "event_type": "reallocated_out"})

                    for oid, tot_sf in order_shortfall_totals.items():
                        d_days = int(order_delay_map.get(oid, 0))
                        if tot_sf > 0 or d_days > 0:
                            cur.execute(
                                """
                                INSERT INTO scm.allocation_events (order_id, event_type, proposal_id, payload)
                                VALUES (%s, 'promise_at_risk', %s, %s);
                                """,
                                (oid, clean_pid, json.dumps({"shortfall_qty": float(tot_sf), "indicative_delay_days": d_days})),
                            )
                            events_created.append({"order_id": oid, "event_type": "promise_at_risk"})

                    # Enqueue transactional outbox events to re-run displaced donor orders
                    donor_rerun_events: list[dict[str, Any]] = []
                    for donor_oid in sorted(displaced_donors.keys()):
                        cur.execute(
                            "SELECT 1 FROM public.customer_orders WHERE order_id = %s OR customer_po_no = %s LIMIT 1;",
                            (donor_oid, donor_oid),
                        )
                        donor_src = "intake" if cur.fetchone() else "dataset"
                        d_mats = sorted(set(displaced_donors[donor_oid]))
                        dedupe_key = f"donor_reallocated:{clean_pid}:{donor_oid}"
                        ev_payload = {
                            "proposal_id": clean_pid,
                            "conflict_id": prop["conflict_id"],
                            "recipient_order_ids": sorted(recipient_orders),
                            "donor_order_id": donor_oid,
                            "material_ids": d_mats,
                            "cooldown_hours": settings.reallocation_cooldown_hours,
                        }
                        cur.execute(
                            """
                            INSERT INTO scm.order_events (
                                event_type, order_id, source, material_id, plant_id, dedupe_key, payload
                            )
                            VALUES ('donor_reallocated', %s, %s, %s, %s, %s, %s::jsonb)
                            ON CONFLICT (dedupe_key) DO NOTHING
                            RETURNING event_id;
                            """,
                            (donor_oid, donor_src, d_mats[0], plant_id, dedupe_key, json.dumps(ev_payload)),
                        )
                        ev_row = cur.fetchone()
                        if ev_row:
                            ev_id_str = str(ev_row["event_id"])
                            cur.execute(
                                "SELECT pg_notify('order_events', %s), pg_notify('inventory_events', %s);",
                                (ev_id_str, ev_id_str),
                            )
                            donor_rerun_events.append({
                                "event_id": int(ev_row["event_id"]),
                                "order_id": donor_oid,
                                "dedupe_key": dedupe_key,
                            })

                    # Promote matching inventory_lots status to allocated
                    cur.execute(
                        """
                        UPDATE scm.inventory_lots
                        SET status = 'allocated',
                            flags = (COALESCE(flags, '[]'::jsonb) - 'reallocation_pending') || '["reallocation_approved"]'::jsonb,
                            updated_at = %s
                        WHERE proposal_id = %s;
                        """,
                        (now_utc, clean_pid),
                    )

                    # Close proposal and conflict, update order status
                    cur.execute(
                        """
                        UPDATE scm.allocation_proposals
                        SET status = 'approved',
                            decided_by = %s,
                            decided_at = %s,
                            decision_option = %s,
                            decision_note = %s
                        WHERE proposal_id = %s;
                        """,
                        (clean_by, now_utc, clean_oid, note, clean_pid),
                    )
                    cur.execute(
                        """
                        UPDATE scm.allocation_conflicts
                        SET status = 'closed', updated_at = %s
                        WHERE conflict_id = %s;
                        """,
                        (now_utc, prop["conflict_id"]),
                    )
                    cur.execute(
                        """
                        UPDATE scm.customer_orders
                        SET status = 'confirmed', updated_at = %s
                        WHERE order_id = ANY(%s)
                          AND status = 'allocation_pending_approval';
                        """,
                        (now_utc, competing_order_ids),
                    )

                    return {
                        "proposal_id": clean_pid,
                        "conflict_id": prop["conflict_id"],
                        "status": "approved",
                        "decision_option": clean_oid,
                        "decided_by": clean_by,
                        "events": events_created,
                        "donor_rerun_events": donor_rerun_events,
                        "idempotent": False,
                    }

    if expired_info is not None:
        exp_cid, exp_ts = expired_info
        from src.agent.allocation_agent import run_allocation_for_conflict
        regen = run_allocation_for_conflict(exp_cid, as_of_date=eval_date, no_llm=True)
        raise ValueError(
            f"Proposal '{clean_pid}' expired at {exp_ts} (PROPOSAL_TTL_HOURS exceeded); "
            f"reopened conflict '{exp_cid}' and generated replacement proposal '{regen.get('proposal_id')}'."
        )

    # If stale, regenerate conflict & proposal once (outside the rolled-back/committed stale transaction)
    from src.agent.allocation_agent import run_allocation_for_conflict
    mat_filter = stale_mats[0] if stale_mats else None
    detect_conflicts(
        plant_id=plant_id,
        as_of=eval_date,
        trigger="stock_status_change",
        material_filter=mat_filter,
        persist=True,
    )
    # Find newest active conflict overlapping those materials
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
                SELECT conflict_id FROM scm.allocation_conflicts
                WHERE plant_id = %s AND status = 'open'
                  AND material_ids && %s::text[]
                ORDER BY detected_at DESC LIMIT 1;
                """,
            (plant_id, stale_mats),
        )
        new_c = cur.fetchone()
    regen_res = None
    if new_c:
        regen_res = run_allocation_for_conflict(new_c["conflict_id"], as_of_date=eval_date, no_llm=True)
    return {
        "proposal_id": clean_pid,
        "conflict_id": stale_conflict_id,
        "status": "stale",
        "regenerated": regen_res,
        "message": "Stock or constraints changed since proposal generation. Old proposal marked stale and regenerated; new approval required.",
    }


def _approve_hybrid(pid: str, option_id: str, decided_by: str, note: str, confirmations: list[str] | None,
                    eval_date: date) -> dict[str, Any]:
    from src.agent.allocation_agent import run_allocation_for_conflict
    from src.data import allocation_approval_hybrid as aah

    res = aah.approve(pid, option_id, decided_by, note, confirmations, eval_date)
    if "_expired" in res:
        exp_cid, exp_ts = res["_expired"]
        regen = run_allocation_for_conflict(exp_cid, as_of_date=eval_date, no_llm=True)
        raise ValueError(
            f"Proposal '{pid}' expired at {exp_ts} (PROPOSAL_TTL_HOURS exceeded); "
            f"reopened conflict '{exp_cid}' and generated replacement proposal '{regen.get('proposal_id')}'.")
    if "_stale" in res:
        stale_cid, stale_mats, plant_id = res["_stale"]
        detect_conflicts(plant_id=plant_id, as_of=eval_date, trigger="stock_status_change",
                         material_filter=stale_mats[0] if stale_mats else None, persist=True)
        new_cid = aah.newest_open_conflict(plant_id, stale_mats)
        regen_res = run_allocation_for_conflict(new_cid, as_of_date=eval_date, no_llm=True) if new_cid else None
        return {"proposal_id": pid, "conflict_id": stale_cid, "status": "stale", "regenerated": regen_res,
                "message": "Stock or constraints changed since proposal generation. Old proposal marked stale and "
                           "regenerated; new approval required."}
    return res


def reject_proposal(proposal_id: str, decided_by: str, note: str = "") -> dict[str, Any]:
    """Reject a pending allocation proposal with zero reservation changes."""
    clean_pid = proposal_id.strip()
    if is_hybrid():
        from src.data import allocation_approval_hybrid

        return allocation_approval_hybrid.reject(clean_pid, decided_by, note)
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT conflict_id, status FROM scm.allocation_proposals WHERE proposal_id = %s FOR UPDATE;", (clean_pid,))
                row = cur.fetchone()
                if not row:
                    raise ValueError(f"Proposal '{clean_pid}' not found.")
                if row["status"] != "pending_approval":
                    raise ValueError(f"Proposal '{clean_pid}' has status '{row['status']}' and cannot be rejected.")
                now_utc = datetime.now(UTC)
                cur.execute(
                    """
                    UPDATE scm.allocation_proposals
                    SET status = 'rejected', decided_by = %s, decided_at = %s, decision_note = %s
                    WHERE proposal_id = %s;
                    """,
                    (decided_by.strip(), now_utc, note, clean_pid),
                )
                cur.execute(
                    "UPDATE scm.allocation_conflicts SET status = 'rejected', updated_at = %s WHERE conflict_id = %s;",
                    (now_utc, row["conflict_id"]),
                )
    return {"proposal_id": clean_pid, "conflict_id": row["conflict_id"], "status": "rejected"}


def rerun_proposal(proposal_id: str, as_of_date: date | None = None, no_llm: bool = False) -> dict[str, Any]:
    """Supersede existing proposal and rerun allocation evaluation on live data."""
    clean_pid = proposal_id.strip()
    if is_hybrid():
        from src.agent.allocation_agent import run_allocation_for_conflict as _run
        from src.data import allocation_approval_hybrid

        return _run(allocation_approval_hybrid.supersede_for_rerun(clean_pid), as_of_date=as_of_date, no_llm=no_llm)
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT conflict_id, status FROM scm.allocation_proposals WHERE proposal_id = %s FOR UPDATE;", (clean_pid,))
                row = cur.fetchone()
                if not row:
                    raise ValueError(f"Proposal '{clean_pid}' not found.")
                cur.execute(
                    "UPDATE scm.allocation_proposals SET status = 'superseded' WHERE proposal_id = %s AND status IN ('pending_approval', 'needs_information');",
                    (clean_pid,),
                )
    from src.agent.allocation_agent import run_allocation_for_conflict
    return run_allocation_for_conflict(row["conflict_id"], as_of_date=as_of_date, no_llm=no_llm)


def expire_stale_proposals(no_llm: bool = False, as_of_date: date | None = None) -> int:
    """Expire proposals past PROPOSAL_TTL_HOURS, reopen open conflicts, refresh, and sync paused runs."""
    reopened_cids: list[str] = []
    expired_by_cid: dict[str, list[str]] = {}
    expired_count = 0
    if is_hybrid():
        from src.data import allocation_approval_hybrid

        expired_count, expired_by_cid, reopened_cids = allocation_approval_hybrid.expire_due()
        return _after_expiry(expired_count, expired_by_cid, reopened_cids, no_llm, as_of_date)
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            UPDATE scm.allocation_proposals
            SET status = 'expired'
            WHERE status = 'pending_approval'
              AND expires_at < now()
            RETURNING proposal_id, conflict_id;
            """
        )
        expired_rows = cur.fetchall()
        expired_count = len(expired_rows)
        seen_cids: set[str] = set()
        for r in expired_rows:
            cid = str(r["conflict_id"])
            expired_by_cid.setdefault(cid, []).append(str(r["proposal_id"]))
            if cid in seen_cids:
                continue
            seen_cids.add(cid)
            if _reopen_conflict_if_orders_open(cur, cid):
                reopened_cids.append(cid)
    return _after_expiry(expired_count, expired_by_cid, reopened_cids, no_llm, as_of_date)


def _after_expiry(expired_count: int, expired_by_cid: dict[str, list[str]], reopened_cids: list[str], no_llm: bool,
                  as_of_date: date | None) -> int:
    from src.agent.allocation_agent import run_allocation_for_conflict
    from src.orchestrator.state_machine import sync_paused_runs_after_expiry

    reopened_set = set(reopened_cids)
    as_of_iso = as_of_date.isoformat() if as_of_date else None
    for cid, exp_pids in expired_by_cid.items():
        replacement_pid: str | None = None
        if cid in reopened_set:
            regen = run_allocation_for_conflict(cid, as_of_date=as_of_date, no_llm=no_llm)
            cand_pid = regen.get("proposal_id") if isinstance(regen, dict) else None
            if cand_pid and (regen.get("status") in (None, "pending_approval", "needs_information")):
                replacement_pid = str(cand_pid)
        sync_paused_runs_after_expiry(
            exp_pids,
            replacement_proposal_id=replacement_pid,
            no_llm=no_llm,
            as_of=as_of_iso,
        )
    return expired_count
