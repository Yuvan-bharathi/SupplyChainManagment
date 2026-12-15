"""Micro-batching coordinator for simultaneous same-plant order_created events.

When 2+ order_created events for the same plant arrive inside BATCH_WINDOW_SECONDS:
- Uncontested orders reserve free stock immediately.
- Orders sharing a tight FG product or BOM RM material enter v3 conflict detection
  as a single conflict instead of first-come-first-served, pausing on planner approval.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from psycopg.rows import dict_row

from src.agent.allocation_agent import run_allocation_for_conflict
from src.data.backend import is_hybrid
from src.engine.conflict_detector import (
    FG_RESOURCE_PREFIX,
    compute_orderset_hash,
    detect_conflicts,
)
from src.engine.inventory_engine import (
    INTAKE_ELIGIBLE_STATUSES,
    current_plant_date,
    load_product_catalog,
    resolve_product_id,
    to_decimal,
)
from src.mcp_servers.inventory_server import get_inv_connection
from src.orchestrator.consumer import process_claimed_event, resolve_lock_plant
from src.orchestrator.state_machine import run_orchestration_for_event


def _origin_wh(plant_id: str) -> str:
    if is_hybrid():
        from src.engine.inventory_engine import origin_warehouse_for

        return origin_warehouse_for(plant_id)
    return "W02" if plant_id == "P01" else "W04"


def _load_batch_order_demands(
    plant_id: str,
    events: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Decimal]], dict[str, dict[str, Decimal]], dict[str, Decimal], dict[str, Decimal]]:
    """Compute per-order FG and RM demands in the batch alongside current free FG and RM stock."""
    oids = [str(e["order_id"]) for e in events if e.get("order_id")]
    fg_demand_by_order: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    rm_demand_by_order: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    free_fg: dict[str, Decimal] = {}
    free_rm: dict[str, Decimal] = {}
    if not oids:
        return fg_demand_by_order, rm_demand_by_order, free_fg, free_rm
    if is_hybrid():
        return _load_batch_order_demands_hybrid(plant_id, oids)

    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        catalog = load_product_catalog(cur)
        # Intake items
        cur.execute(
            """
            SELECT COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) AS oid,
                   co.customer_id, co.client_name,
                   coi.product_id, coi.sku, coi.product, coi.quantity
            FROM public.customer_orders co
            JOIN public.customer_order_items coi ON coi.order_fk_id = co.id
            WHERE co.email_message_id IS NOT NULL
              AND co.status = ANY(%s)
              AND COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')) = ANY(%s);
            """,
            (list(INTAKE_ELIGIBLE_STATUSES), oids),
        )
        rows = list(cur.fetchall())
        found_oids = {r["oid"] for r in rows}
        missing = [o for o in oids if o not in found_oids]
        if missing:
            cur.execute(
                """
                SELECT coi.order_id AS oid, NULL::text AS customer_id, NULL::text AS client_name,
                       coi.product_id, NULL::text AS sku, NULL::text AS product, coi.quantity
                FROM scm.customer_order_items coi
                WHERE coi.order_id = ANY(%s);
                """,
                (missing,),
            )
            rows.extend(cur.fetchall())

        prod_ids: set[str] = set()
        for r in rows:
            pid = resolve_product_id(
                r.get("sku"),
                r.get("product"),
                catalog,
                explicit_product_id=r.get("product_id"),
                customer_id=r.get("customer_id"),
                customer_candidates=[r.get("client_name")] if r.get("client_name") else None,
            )
            if not pid:
                continue
            qty = to_decimal(r["quantity"])
            fg_demand_by_order[str(r["oid"])][pid] += qty
            prod_ids.add(pid)

        if not prod_ids:
            return fg_demand_by_order, rm_demand_by_order, free_fg, free_rm

        # Free FG at plant
        cur.execute(
            """
            SELECT product_id,
                   COALESCE(SUM(GREATEST(0, on_hand - allocated - reserved - damaged_rejected - blocked - qc_hold)), 0) AS avail
            FROM scm.finished_goods_stock
            WHERE product_id = ANY(%s) AND plant_id = %s
            GROUP BY product_id;
            """,
            (list(prod_ids), plant_id),
        )
        for fr in cur.fetchall():
            free_fg[fr["product_id"]] = to_decimal(fr["avail"])

        # Active BOM RM demands per order
        cur.execute(
            """
            SELECT b.product_id, bi.material_id, bi.quantity, bi.scrap_factor
            FROM scm.bill_of_materials b
            JOIN scm.bom_items bi ON bi.bom_id = b.bom_id
            WHERE b.product_id = ANY(%s) AND b.is_active = TRUE;
            """,
            (list(prod_ids),),
        )
        bom_by_prod: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
        all_mats: set[str] = set()
        for br in cur.fetchall():
            per_u = to_decimal(br["quantity"]) * (Decimal(1) + to_decimal(br["scrap_factor"]))
            bom_by_prod[br["product_id"]].append((br["material_id"], per_u))
            all_mats.add(br["material_id"])

        for oid, pmap in fg_demand_by_order.items():
            for pid, pqty in pmap.items():
                fg_avail = free_fg.get(pid, Decimal(0))
                rem_build = pqty if fg_avail <= 0 else max(Decimal(0), pqty - fg_avail)
                # Note: even if FG > 0, check full RM if FG isn't enough for single order
                if fg_avail == 0 or rem_build > 0:
                    for mid, per_u in bom_by_prod.get(pid, []):
                        rm_demand_by_order[oid][mid] += pqty * per_u

        if all_mats:
            cur.execute(
                """
                SELECT s.material_id,
                       COALESCE(SUM(GREATEST(0, s.on_hand - s.allocated - s.reserved - s.damaged_rejected - s.blocked - s.qc_hold)), 0) AS avail
                FROM scm.inventory_stock s
                LEFT JOIN scm.material_lots l ON l.lot_id = s.lot_id
                WHERE s.material_id = ANY(%s) AND s.plant_id = %s
                  AND (l.expiry_date IS NULL OR l.expiry_date >= current_date)
                GROUP BY s.material_id;
                """,
                (list(all_mats), plant_id),
            )
            for mr in cur.fetchall():
                free_rm[mr["material_id"]] = to_decimal(mr["avail"])

    return fg_demand_by_order, rm_demand_by_order, free_fg, free_rm


def _load_batch_order_demands_hybrid(
    plant_id: str, oids: list[str]
) -> tuple[dict[str, dict[str, Decimal]], dict[str, dict[str, Decimal]], dict[str, Decimal], dict[str, Decimal]]:
    """Redis version of ``_load_batch_order_demands`` (same demand rules; stock from the Redis inventory store)."""
    from datetime import date

    from src.data import allocation_hybrid
    from src.data.factory import get_order_store
    from src.data.redis_orders import order_code
    from src.data.views_hybrid import item_product_resolver

    fg_demand_by_order: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    rm_demand_by_order: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    resolve = item_product_resolver()
    want = set(oids)
    for o in get_order_store().list_orders():
        code = order_code(o)
        if code not in want or not o.get("email_message_id") or o.get("status") not in INTAKE_ELIGIBLE_STATUSES:
            continue
        for it in o.get("items") or []:
            pid = resolve(o, it)
            if pid:
                fg_demand_by_order[code][pid] += to_decimal(it.get("quantity"))
    prod_ids = sorted({pid for pmap in fg_demand_by_order.values() for pid in pmap})
    if not prod_ids:
        return fg_demand_by_order, rm_demand_by_order, {}, {}
    all_free_fg = allocation_hybrid.fg_free_by_product(plant_id)
    free_fg = {pid: all_free_fg.get(pid, Decimal(0)) for pid in prod_ids}
    bom_by_prod: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
    for br in allocation_hybrid.active_bom_rows(None, product_ids=prod_ids):
        bom_by_prod[br["product_id"]].append(
            (br["material_id"], to_decimal(br["quantity"]) * (Decimal(1) + to_decimal(br["scrap_factor"]))))
    for oid, pmap in fg_demand_by_order.items():
        for pid, pqty in pmap.items():
            fg_avail = free_fg.get(pid, Decimal(0))
            rem_build = pqty if fg_avail <= 0 else max(Decimal(0), pqty - fg_avail)
            if fg_avail == 0 or rem_build > 0:
                for mid, per_u in bom_by_prod.get(pid, []):
                    rm_demand_by_order[oid][mid] += pqty * per_u
    mats = sorted({mid for rows in bom_by_prod.values() for mid, _ in rows})
    free_rm = dict(allocation_hybrid.material_free_qty(mats, plant_id, date.today())) if mats else {}
    return fg_demand_by_order, rm_demand_by_order, free_fg, free_rm


def process_order_created_batch(
    events: list[dict[str, Any]],
    no_llm: bool,
    as_of_date: Any,
    mark_done_fn: Callable[[int], None],
    fail_fn: Callable[[dict[str, Any], BaseException], str],
) -> list[dict[str, Any]]:
    """Group claimed order_created events by plant and route shared scarce FG/RM batches to v3."""
    by_plant: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if is_hybrid():
        for ev in events:
            by_plant[resolve_lock_plant(None, ev)].append(ev)
    else:
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            for ev in events:
                p = resolve_lock_plant(cur, ev)
                by_plant[p].append(ev)

    outcomes: list[dict[str, Any]] = []
    for plant_id, plant_evs in by_plant.items():
        if len(plant_evs) < 2:
            for ev in plant_evs:
                try:
                    res = process_claimed_event(ev, no_llm=no_llm, as_of_date=as_of_date)
                    mark_done_fn(int(ev["event_id"]))
                    outcomes.append({"status": "done", **res})
                except Exception as exc:  # noqa: BLE001
                    st = fail_fn(ev, exc)
                    outcomes.append({"event_id": ev["event_id"], "status": st, "error": str(exc)})
            continue

        fg_dem, rm_dem, free_fg, free_rm = _load_batch_order_demands(plant_id, plant_evs)

        # Find FG products shared by >= 2 orders where sum > free_fg and free_fg > 0
        fg_orders_by_prod: dict[str, set[str]] = defaultdict(set)
        fg_tot_by_prod: dict[str, Decimal] = defaultdict(Decimal)
        for oid, pmap in fg_dem.items():
            for pid, q in pmap.items():
                fg_orders_by_prod[pid].add(oid)
                fg_tot_by_prod[pid] += q

        contested_fg_pids = {
            pid
            for pid, oids in fg_orders_by_prod.items()
            if len(oids) >= 2 and free_fg.get(pid, Decimal(0)) > 0 and fg_tot_by_prod[pid] > free_fg.get(pid, Decimal(0))
        }

        # Find RM materials shared by >= 2 orders where sum > free_rm
        rm_orders_by_mat: dict[str, set[str]] = defaultdict(set)
        rm_tot_by_mat: dict[str, Decimal] = defaultdict(Decimal)
        for oid, mmap in rm_dem.items():
            for mid, q in mmap.items():
                rm_orders_by_mat[mid].add(oid)
                rm_tot_by_mat[mid] += q

        contested_rm_mats = {
            mid
            for mid, oids in rm_orders_by_mat.items()
            if len(oids) >= 2 and rm_tot_by_mat[mid] > free_rm.get(mid, Decimal(0))
        }

        contested_orders: set[str] = set()
        for pid in contested_fg_pids:
            contested_orders.update(fg_orders_by_prod[pid])
        for mid in contested_rm_mats:
            contested_orders.update(rm_orders_by_mat[mid])

        # First process any uncontested orders cleanly
        for ev in plant_evs:
            if str(ev.get("order_id")) not in contested_orders:
                try:
                    res = process_claimed_event(ev, no_llm=no_llm, as_of_date=as_of_date)
                    mark_done_fn(int(ev["event_id"]))
                    outcomes.append({"status": "done", **res})
                except Exception as exc:  # noqa: BLE001
                    st = fail_fn(ev, exc)
                    outcomes.append({"event_id": ev["event_id"], "status": st, "error": str(exc)})

        contested_evs = [ev for ev in plant_evs if str(ev.get("order_id")) in contested_orders]
        if len(contested_evs) < 2:
            for ev in contested_evs:
                try:
                    res = process_claimed_event(ev, no_llm=no_llm, as_of_date=as_of_date)
                    mark_done_fn(int(ev["event_id"]))
                    outcomes.append({"status": "done", **res})
                except Exception as exc:  # noqa: BLE001
                    st = fail_fn(ev, exc)
                    outcomes.append({"event_id": ev["event_id"], "status": st, "error": str(exc)})
            continue

        # Route contested batch orders into one v3 conflict & proposal
        eval_date = as_of_date or current_plant_date(plant_id)
        contested_resources = sorted([f"{FG_RESOURCE_PREFIX}{p}" for p in contested_fg_pids] + list(contested_rm_mats))
        contested_oids_sorted = sorted(contested_orders)

        if not is_hybrid():  # detect_conflicts takes the per-plant Redis lock itself in hybrid mode
            with get_inv_connection() as lock_conn, lock_conn.transaction(), lock_conn.cursor() as lcur:
                lcur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", (plant_id,))

        confs = detect_conflicts(
            plant_id=plant_id,
            as_of=eval_date,
            trigger="batch_order_created",
            material_filters=contested_resources,
            persist=True,
            include_fg=True,
        )
        target_conf = next(
            (c for c in confs if set(contested_oids_sorted).issubset(set(c["order_ids"]))),
            confs[0] if confs else None,
        )
        if target_conf is None:
            # Ensure a direct conflict row for exact batch orders & resources
            oset_hash = compute_orderset_hash(plant_id, contested_resources, contested_oids_sorted)
            cid = f"CONF-BATCH-{oset_hash[:8].upper()}"
            if is_hybrid():
                from src.data import allocation_hybrid

                hit = next((c for c in allocation_hybrid.active_conflicts(plant_id) if c["orderset_hash"] == oset_hash), None)
                if hit:
                    cid = hit["conflict_id"]
                elif not allocation_hybrid.conflicts().get(cid):
                    allocation_hybrid.create_conflict(cid, plant_id, contested_resources, contested_oids_sorted, oset_hash,
                                                      "batch_order_created", "open")
                target_conf = {"conflict_id": cid}
        if target_conf is None:
            oset_hash = compute_orderset_hash(plant_id, contested_resources, contested_oids_sorted)
            cid = f"CONF-BATCH-{oset_hash[:8].upper()}"
            with get_inv_connection() as wconn, wconn.transaction(), wconn.cursor(row_factory=dict_row) as wcur:
                wcur.execute(
                    """
                    SELECT conflict_id FROM scm.allocation_conflicts
                    WHERE plant_id = %s AND orderset_hash = %s AND status IN ('open', 'proposal_ready')
                    LIMIT 1;
                    """,
                    (plant_id, oset_hash),
                )
                ex = wcur.fetchone()
                if ex:
                    cid = ex["conflict_id"]
                else:
                    wcur.execute(
                        """
                        INSERT INTO scm.allocation_conflicts (
                            conflict_id, plant_id, material_ids, order_ids, orderset_hash, trigger, status
                        )
                        VALUES (%s, %s, %s, %s, %s, 'batch_order_created', 'open')
                        ON CONFLICT (conflict_id) DO NOTHING;
                        """,
                        (cid, plant_id, contested_resources, contested_oids_sorted, oset_hash),
                    )
            target_conf = {"conflict_id": cid}

        cid = target_conf["conflict_id"]
        alloc_res = run_allocation_for_conflict(cid, as_of_date=eval_date, no_llm=no_llm)
        prop_id = alloc_res.get("proposal_id")
        prop_list = [str(prop_id)] if prop_id else []

        for ev in contested_evs:
            oid = str(ev["order_id"])
            try:
                fg_map = fg_dem.get(oid) or {}
                rm_map = rm_dem.get(oid) or {}
                batch_lots: list[dict[str, Any]] = []
                if fg_map or rm_map:
                    use_rm = bool(contested_rm_mats)
                    prod_key = next(iter(fg_map.keys()), "BATCH")
                    lot_qty = float(sum(fg_map.values()) if fg_map else sum(rm_map.values()))
                    batch_lots.append({
                        "lot_id": f"LOT-{oid}-BATCH-{'S4' if use_rm else 'S2'}",
                        "order_item_id": f"ITM-{oid}",
                        "product_id": prod_key,
                        "qty": lot_qty,
                        "source": "S4_rm_reallocation" if use_rm else "S2_fg_reallocation",
                        "status": "pending_planner_approval",
                        "fg_origin_warehouse_id": _origin_wh(plant_id) if not use_rm else None,
                        "bom_id": None,
                        "reserved_refs": [],
                        "donor_orders": [o for o in contested_oids_sorted if o != oid],
                        "proposal_id": str(prop_id) if prop_id else None,
                        "shortfalls": [],
                        "next_agents": ["production_planning", "transport"] if use_rm else ["transport"],
                        "flags": ["micro_batch_contention", "reallocation_pending"],
                    })
                precomp = {
                    "schema_version": "2.0",
                    "request_id": str(ev["dedupe_key"]),
                    "order_id": oid,
                    "plant_id": plant_id,
                    "plant_source": "order",
                    "as_of": eval_date.isoformat(),
                    "overall_route": "allocated_pending_approval",
                    "items": [],
                    "lots": batch_lots,
                    "handoffs": {
                        "logistics": [f"ITM-{oid}"] if contested_fg_pids else [],
                        "production_planning": [f"ITM-{oid}"] if contested_rm_mats else [],
                        "rfq": [],
                    },
                    "warnings": ["Micro-batch contention routed to v3 allocation planner (awaiting_planner_approval)."],
                    "explanation": f"Order {oid} batched with simultaneous order(s) for shared resources {contested_resources}; awaiting planner approval.",
                    "mode": "deterministic" if no_llm else "agent",
                    "plan_id": f"BATCH-{cid}",
                    "pending_reallocations": [
                        {
                            "proposal_id": prop_id,
                            "conflict_id": cid,
                            "ladder_step": "BATCH",
                            "resource_ids": contested_resources,
                            "status": "pending_approval",
                        }
                    ] if prop_id else [],
                }
                orch = run_orchestration_for_event(
                    event=ev,
                    precomputed_inventory_result=precomp,
                    extra_proposal_ids=prop_list,
                    no_llm=no_llm,
                    as_of=eval_date.isoformat(),
                )
                mark_done_fn(int(ev["event_id"]))
                outcomes.append({
                    "status": "done",
                    "event_id": ev["event_id"],
                    "event_type": ev["event_type"],
                    "order_id": oid,
                    "run_id": orch.get("run_id"),
                    "orchestration_state": orch.get("state"),
                    "plant_id": plant_id,
                    "overall_route": "allocated_pending_approval",
                    "conflicts_triggered": [cid],
                    "proposal_id": prop_id,
                })
            except Exception as exc:  # noqa: BLE001
                st = fail_fn(ev, exc)
                outcomes.append({"event_id": ev["event_id"], "status": st, "error": str(exc)})

    return outcomes
