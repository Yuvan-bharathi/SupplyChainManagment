"""Hybrid (Redis + manufacturing360 snapshot) versions of the inventory tools.

Same contracts and plan payloads as ``src.mcp_servers.inventory_server``; ``inventory_server`` delegates here when
``DATA_BACKEND=hybrid``. Reference data (products, BOM, materials, plants, supplier offers, stock base) is read from the Redis
reference collections; plans, runs, reservations, alerts and lots are Redis state (``redis_inventory``).
The allocation ladder (reallocation from other orders, ``src.services.ladder_service``) runs when the inventory agent asks for
it, with its loaders reading Redis. Known deviations: ``source='dataset'`` orders do not exist; a failed reservation commit is
rolled back by compensation.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.agent.schemas import InventoryResult
from src.config import get_settings
from src.data import refstore
from src.data.factory import get_inventory_store, get_order_store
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
    origin_warehouse_for,
    parse_date,
    resolve_product_id,
    to_decimal,
)
from src.engine.plant_resolver import resolve_plant
from src.logging_setup import setup_logger

logger = setup_logger("inventory_hybrid")


def _hdr_or_raise(order_ref: str) -> dict[str, Any]:
    hdr = get_order_store().find_by_ref(order_ref)
    if not hdr:
        raise ValueError(f"Intake order '{order_ref}' not found in the order store.")
    return hdr


def preflight_order_eligibility(order_id: str, source: str = "intake", force: bool = False) -> None:
    if source != "intake":
        return  # no dataset orders in hybrid mode
    clean = order_id.strip()
    hdr = _hdr_or_raise(clean)
    if force:
        logger.warning(f"CLI --force bypassing eligibility check for intake order '{clean}' (status={hdr['status']})")
    check_order_status_eligibility(clean, "intake", hdr["status"], force=force)
    if not hdr.get("items"):
        raise NoOrderItemsYetError(f"Intake order '{clean}' has zero line items yet.")


def load_order_lines(
    order_id: str,
    source: str = "intake",
    plant_id: str | None = None,
    request_id: str | None = None,
    trigger: str = "new_order",
    as_of: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    enable_ladder: bool = False,
    skip_ladder_steps: list[str] | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    store = get_inventory_store()
    clean_order = order_id.strip()
    req_plant = (plant_id or "").strip().upper() or None
    req_id = request_id or str(uuid.uuid4())
    if source != "intake":
        raise ValueError(f"source '{source}' is not available in hybrid mode (orders come from intake).")

    as_of_dt = datetime.now(UTC)
    if as_of:
        parsed = parse_date(as_of)
        if parsed:
            as_of_dt = datetime.combine(parsed, datetime.min.time(), tzinfo=UTC)

    existing = store.get_run(req_id)
    if existing:
        res = existing.get("result") or {}
        return {"plan_id": res.get("plan_id", f"PLN-{uuid.uuid4().hex[:12].upper()}"), "order_id": clean_order,
                "status": "already_executed", "existing_result": res}

    hdr = _hdr_or_raise(clean_order)
    if force:
        logger.warning(f"CLI --force bypassing eligibility gate for '{clean_order}' (status={hdr['status']})")
    check_order_status_eligibility(clean_order, "intake", hdr["status"], force=force)
    clean_plant, plant_source = resolve_plant(
        None, order_id=clean_order, source="intake", request_plant_id=req_plant, order_plant_id=hdr.get("plant_id"),
        ship_to=hdr.get("ship_to_address") or hdr.get("ship_to"),
    )
    rows = hdr.get("items") or []
    if not rows:
        raise NoOrderItemsYetError(f"Intake order '{clean_order}' has zero line items yet.")

    catalog = load_product_catalog(None)
    cust_cands = [c for c in (hdr.get("customer_id"), hdr.get("client_name")) if c]
    lines: list[dict[str, Any]] = []
    mapping_exceptions: list[str] = []
    for r in rows:
        matched = resolve_product_id(r.get("sku"), r.get("product"), catalog, explicit_product_id=r.get("product_id"),
                                     customer_id=hdr.get("customer_id"), customer_candidates=cust_cands)
        if not matched:
            matched = "UNMAPPED"
            mapping_exceptions.append(f"product_unmapped:{r.get('sku') or r.get('product')}")
            if not dry_run:
                store.upsert_unmapped(str(r["item_id"]), clean_order, r.get("sku"),
                                      str(r.get("product") or r.get("sku") or "UNKNOWN_PRODUCT"))
        req_d = parse_date(r.get("expected_delivery_date")) or parse_date(hdr.get("requested_date")) or (
            as_of_dt.date() + timedelta(days=30))
        lines.append({"order_item_id": str(r["item_id"]), "product_id": matched, "sku": r.get("sku") or matched,
                      "ordered_qty": float(r["quantity"]), "requested_date": req_d.isoformat(), "bom_id": None,
                      "plant_id": clean_plant})
    if plant_source == "default":
        by_product = _plants_by_product()
        votes = [p for ln in lines for p in by_product.get(ln["product_id"], [])]
        if votes:  # manufacturing360 makes each product at specific plants: prefer the plant that covers most lines
            best = sorted(set(votes), key=lambda p: (-votes.count(p), p))[0]
            logger.info(f"Order '{clean_order}': no plant given and no rule matched; using producing plant {best}.")
            clean_plant, plant_source = best, "product"
            for ln in lines:
                ln["plant_id"] = clean_plant

    plan_id = f"PLN-{uuid.uuid4().hex[:12].upper()}"
    payload = {
        "request_id": req_id, "order_id": clean_order, "source": source, "plant_id": clean_plant,
        "plant_source": plant_source, "order_created_at": str(hdr["created_at"]) if hdr.get("created_at") else None,
        "trigger": trigger, "as_of": as_of_dt.isoformat(), "dry_run": dry_run,
        "enable_ladder": bool(enable_ladder),
        "skip_ladder_steps": list(skip_ladder_steps or []), "lines": lines, "exceptions": mapping_exceptions,
        "step": "loaded",
    }
    store.create_plan(plan_id, req_id, clean_order, payload, datetime.now(UTC) + timedelta(minutes=settings.plan_ttl_minutes))
    logger.info("Order lines loaded into plan", extra={"plan_id": plan_id, "lines_count": len(lines)})
    return {"plan_id": plan_id, "order_id": clean_order, "plant_id": clean_plant, "lines_count": len(lines),
            "lines_summary": [{"item_id": ln["order_item_id"], "product_id": ln["product_id"], "qty": ln["ordered_qty"]}
                              for ln in lines],
            "exceptions": mapping_exceptions}


def _plants_by_product() -> dict[str, list[str]]:
    """product_id -> plants that hold its finished goods or have produced it (from the manufacturing360 snapshot)."""
    out: dict[str, set[str]] = defaultdict(set)
    for r in refstore.all_rows("finished_goods_stock"):
        out[r["product_id"]].add(r["plant_id"])
    for w in refstore.all_rows("production_work_orders"):
        if w.get("product_id") and w.get("plant_id"):
            out[w["product_id"]].add(w["plant_id"])
    return {k: sorted(v) for k, v in out.items()}


def _plan(plan_id: str, *, require_draft: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    rec = get_inventory_store().get_plan(plan_id)
    if not rec:
        raise ValueError(f"Plan '{plan_id}' not found.")
    if require_draft and rec["status"] != "draft":
        raise ValueError(f"Plan '{plan_id}' has status '{rec['status']}', expected 'draft'.")
    return rec, rec["payload"]


def _fg_bucket(r: dict[str, Any]) -> FGStockBucket:
    return FGStockBucket(
        fg_stock_id=r["fg_stock_id"], product_id=r["product_id"], location_id=r["location_id"], plant_id=r["plant_id"],
        on_hand=to_decimal(r["on_hand"]), allocated=to_decimal(r["allocated"]), reserved=to_decimal(r["reserved"]),
        damaged_rejected=to_decimal(r["damaged_rejected"]), blocked=to_decimal(r["blocked"]),
        qc_hold=to_decimal(r["qc_hold"]), in_transit=to_decimal(r["in_transit"]))


def check_finished_goods(plan_id: str) -> dict[str, Any]:
    clean = plan_id.strip()
    _, payload = _plan(clean, require_draft=True)
    plant_id, lines = payload["plant_id"], payload.get("lines", [])
    buckets = [_fg_bucket(r) for r in get_inventory_store().fg_rows(plant_id)]
    ledger: dict[Any, Decimal] = {}
    results: list[dict[str, Any]] = []
    for line in lines:
        pid, ordered = line["product_id"], to_decimal(line["ordered_qty"])
        mine = [b for b in buckets if b.product_id == pid]
        avail_total = sum((max(Decimal("0.0"), b.net_available - ledger.get(b.fg_stock_id, Decimal("0.0"))) for b in mine),
                          Decimal("0.0"))
        take = min(ordered, avail_total)
        rem = take
        for b in mine:
            if rem <= 0:
                break
            avail = max(Decimal("0.0"), b.net_available - ledger.get(b.fg_stock_id, Decimal("0.0")))
            t = min(rem, avail)
            if t > 0:
                ledger[b.fg_stock_id] = ledger.get(b.fg_stock_id, Decimal("0.0")) + t
                rem -= t
        results.append({"order_item_id": line["order_item_id"], "product_id": pid, "available_qty": float(avail_total),
                        "fg_take": float(take), "remainder_needed": float(ordered - take),
                        "origin_warehouse_id": origin_warehouse_for(plant_id)})
    payload["fg_results"], payload["step"] = results, "fg_checked"
    get_inventory_store().save_plan(clean, payload=payload)
    return {"plan_id": clean, "fg_checked": True, "lines": results}


def _snapshot(payload: dict[str, Any]) -> tuple[EvaluationSnapshot, Any]:
    settings = get_settings()
    store = get_inventory_store()
    plant_id = payload["plant_id"]
    as_of = parse_date(payload.get("as_of")) or current_plant_date(plant_id)
    rm = [StockBucket(
        stock_id=r["stock_id"], location_id=r["location_id"], material_id=r["material_id"], lot_id=r.get("lot_id"),
        on_hand=to_decimal(r["on_hand"]), allocated=to_decimal(r["allocated"]), reserved=to_decimal(r["reserved"]),
        damaged_rejected=to_decimal(r["damaged_rejected"]), blocked=to_decimal(r["blocked"]),
        qc_hold=to_decimal(r["qc_hold"]), in_transit=to_decimal(r["in_transit"]), plant_id=r["plant_id"],
        expiry_date=parse_date(r.get("expiry_date"))) for r in store.rm_rows()]
    items_by_bom: dict[str, list[BOMItemDef]] = defaultdict(list)
    for bi in refstore.all_rows("bom_items"):
        items_by_bom[bi["bom_id"]].append(BOMItemDef(material_id=bi["material_id"], quantity=to_decimal(bi["quantity"]),
                                                     scrap_factor=to_decimal(bi.get("scrap_factor") or 0)))
    boms: dict[str, list[BOMDef]] = defaultdict(list)
    for bh in refstore.all_rows("bill_of_materials"):
        boms[bh["product_id"]].append(BOMDef(
            bom_id=bh["bom_id"], product_id=bh["product_id"], version=bh["version"], is_active=bh["is_active"],
            valid_from=parse_date(bh.get("valid_from")), valid_to=parse_date(bh.get("valid_to")),
            items=items_by_bom.get(bh["bom_id"], [])))
    mats = refstore.all_rows("materials")
    snap = EvaluationSnapshot(
        plant_id=plant_id, as_of=as_of, fg_stock=[_fg_bucket(r) for r in store.fg_rows()], rm_stock=rm, boms=dict(boms),
        material_names={m["material_id"]: m["name"] for m in mats},
        material_uoms={m["material_id"]: m["unit_of_measure"] for m in mats},
        supplier_approved_materials={s["material_id"] for s in refstore.all_rows("supplier_materials") if s.get("approved")},
        production_lead_days=settings.production_lead_days, buffer_days=settings.buffer_days)
    return snap, as_of


def check_bom_availability(plan_id: str) -> dict[str, Any]:
    from src.services.ladder_service import build_item_lots

    clean = plan_id.strip()
    _, payload = _plan(clean)
    plant_id, lines = payload["plant_id"], payload.get("lines", [])
    snapshot, as_of_date = _snapshot(payload)
    inputs = [OrderLineInput(order_item_id=ln["order_item_id"], product_id=ln["product_id"], sku=ln["sku"],
                             ordered_qty=to_decimal(ln["ordered_qty"]),
                             requested_date=parse_date(ln["requested_date"]) or as_of_date, bom_id=ln.get("bom_id"),
                             plant_id=ln.get("plant_id")) for ln in lines]
    overall_route, results, handoffs, warnings = InventoryEngine.evaluate_order(
        order_id=payload["order_id"], lines=inputs, snapshot=snapshot)
    items: list[dict[str, Any]] = [{
        "order_item_id": r.order_item_id, "product_id": r.product_id, "sku": r.sku, "ordered_qty": float(r.ordered_qty),
        "requested_date": r.requested_date, "route": r.route,
        "fg": {"available_qty": float(r.fg["available_qty"]), "reserved_qty": float(r.fg["reserved_qty"]),
               "origin_warehouse_id": r.fg["origin_warehouse_id"], "reservation_ids": r.fg.get("reservation_ids", [])},
        "build_qty": float(r.build_qty), "bom_id": r.bom_id, "bom_version": r.bom_version,
        "lot_a": {"qty": float(r.lot_a["qty"]), "reserved": r.lot_a["reserved"]},
        "lot_b": {"qty": float(r.lot_b["qty"]), "shortfalls": r.lot_b["shortfalls"]},
        "limiting_materials": r.limiting_materials, "exceptions": r.exceptions} for r in results]

    if payload.get("enable_ladder"):
        from src.services.ladder_service import apply_allocation_ladder

        overall_route, items, handoffs, warnings, ladder_meta = apply_allocation_ladder(
            read_cur=None, payload=payload, snapshot=snapshot, order_line_inputs=inputs, base_overall_route=overall_route,
            base_items_payload=items, base_handoffs=handoffs, base_warnings=warnings)
        payload.update(lots=ladder_meta["lots"], ladder_steps=ladder_meta["ladder_steps"],
                       pending_reallocations=ladder_meta["pending_reallocations"], urgency=ladder_meta["urgency"],
                       slack_days=ladder_meta["slack_days"], overall_route=overall_route, items=items, handoffs=handoffs,
                       warnings=warnings, step="bom_checked")
        get_inventory_store().save_plan(clean, payload=payload)
        return _bom_summary(clean, overall_route, items, warnings)

    dry = bool(payload.get("dry_run", False))
    lots: list[dict[str, Any]] = []
    for it in items:
        excs = it.get("exceptions") or []
        if it.get("product_id") == "UNMAPPED" or any("product_unmapped" in str(e) or "bom_missing" in str(e) for e in excs):
            continue
        fg = it.get("fg") or {}
        lots.extend(build_item_lots(
            order_id=str(payload["order_id"]), order_item_id=str(it["order_item_id"]), product_id=str(it["product_id"]),
            origin_wh=str(fg.get("origin_warehouse_id") or origin_warehouse_for(plant_id)), bom_id=it.get("bom_id"),
            l1_qty=to_decimal(fg.get("reserved_qty", 0)), l3_qty=to_decimal((it.get("lot_a") or {}).get("qty", 0)),
            l5_qty=to_decimal((it.get("lot_b") or {}).get("qty", 0)), shortfalls=(it.get("lot_b") or {}).get("shortfalls", []),
            dry_run=dry))
    payload.update(lots=lots, overall_route=overall_route, items=items, handoffs=handoffs, warnings=warnings, step="bom_checked")
    get_inventory_store().save_plan(clean, payload=payload)
    return _bom_summary(clean, overall_route, items, warnings)


def _bom_summary(clean: str, overall_route: Any, items: list[dict[str, Any]], warnings: list[str]) -> dict[str, Any]:
    return {"plan_id": clean, "overall_route": overall_route, "items_count": len(items),
            "items_summary": [{"order_item_id": it["order_item_id"], "product_id": it["product_id"], "route": it["route"],
                               "fg_reserved": it["fg"]["reserved_qty"], "lot_a_qty": it["lot_a"]["qty"],
                               "lot_b_qty": it["lot_b"]["qty"], "shortfalls_count": len(it["lot_b"]["shortfalls"])}
                              for it in items],
            "warnings": warnings}


def reserve_stock(plan_id: str) -> dict[str, Any]:
    settings = get_settings()
    store = get_inventory_store()
    clean = plan_id.strip()
    rec, payload = _plan(clean)
    if payload.get("dry_run"):
        store.save_plan(clean, status="committed")
        return {"plan_id": clean, "status": "skipped_dry_run", "fg_reservations": [], "rm_reservations": []}
    if rec["status"] == "committed" or payload.get("reservations_committed"):
        done_fg = [rid for it in payload.get("items", []) for rid in (it.get("fg") or {}).get("reservation_ids", [])]
        done_rm = [rid for it in payload.get("items", []) for m in (it.get("lot_a") or {}).get("reserved", [])
                   for rid in m.get("reservation_ids", [])]
        return {"plan_id": clean, "status": "already_committed", "fg_reservations_count": len(done_fg),
                "rm_reservations_count": len(done_rm), "fg_reservations": done_fg, "rm_reservations": done_rm}

    order_id, plant_id = payload["order_id"], payload["plant_id"]
    expires_at = datetime.now(UTC) + timedelta(days=settings.reservation_ttl_days)
    created: list[tuple[str, str, Any, float]] = []  # (kind, reservation_id, stock row id, qty) for rollback
    fg_refs: dict[str, list[str]] = defaultdict(list)
    rm_refs: dict[str, list[str]] = defaultdict(list)
    fg_ids: list[str] = []
    rm_ids: list[str] = []

    with store.plant_lock(plant_id):
        try:
            if payload.get("trigger", "new_order") in ("order_amended", "supplier_date_moved", "rerun"):
                store.release_soft_for_order(order_id, "order_amended_recalculation")
                store.supersede_open_alerts(order_id)

            for item in payload.get("items", []):
                take_total = to_decimal(item["fg"].get("reserved_qty", 0))
                if take_total <= 0:
                    continue
                rem = take_total
                for row in sorted(store.fg_rows(plant_id), key=lambda x: int(x["fg_stock_id"])):
                    if row["product_id"] != item["product_id"] or rem <= 0:
                        continue
                    avail = (to_decimal(row["on_hand"]) - to_decimal(row["allocated"]) - to_decimal(row["reserved"])
                             - to_decimal(row["damaged_rejected"]) - to_decimal(row["blocked"]) - to_decimal(row["qc_hold"]))
                    take = min(rem, max(Decimal(0), avail))
                    if take > 0:
                        rid = store.reserve_fg(order_id=order_id, order_item_id=item["order_item_id"],
                                               fg_stock_id=row["fg_stock_id"], qty=float(take), expires_at=expires_at,
                                               plan_id=clean, plant_id=plant_id)
                        created.append(("fg", rid, row["fg_stock_id"], float(take)))
                        fg_ids.append(rid)
                        fg_refs[str(item["order_item_id"])].append(rid)
                        item["fg"].setdefault("reservation_ids", []).append(rid)
                        rem -= take
                if rem > Decimal("0.001"):
                    raise ValueError(f"Insufficient live FG stock under lock for '{item['product_id']}' at plant {plant_id} "
                                     f"(short {rem}); aborting partial reservation commit.")

            mats = sorted({m["material_id"] for it in payload.get("items", []) for m in it.get("lot_a", {}).get("reserved", [])
                           if to_decimal(m["qty"]) > 0})
            by_mat: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in store.rm_rows(plant_id, mats) if mats else []:
                by_mat[row["material_id"]].append(row)
            for item in payload.get("items", []):
                for m in item.get("lot_a", {}).get("reserved", []):
                    need = to_decimal(m["qty"])
                    if need <= 0:
                        continue
                    rem = need
                    for row in by_mat.get(m["material_id"], []):
                        if rem <= 0:
                            break
                        avail = (to_decimal(row["on_hand"]) - to_decimal(row["allocated"]) - to_decimal(row["reserved"])
                                 - to_decimal(row["damaged_rejected"]) - to_decimal(row["blocked"]) - to_decimal(row["qc_hold"]))
                        take = min(rem, max(Decimal(0), avail))
                        if take > 0:
                            rid = store.reserve_rm(order_id=order_id, order_item_id=item["order_item_id"],
                                                   stock_id=row["stock_id"], qty=float(take), expires_at=expires_at,
                                                   bom_id=item.get("bom_id"), plan_id=clean, plant_id=plant_id)
                            created.append(("rm", rid, row["stock_id"], float(take)))
                            row["reserved"] = float(row["reserved"]) + float(take)
                            rm_ids.append(rid)
                            rm_refs[str(item["order_item_id"])].append(rid)
                            m.setdefault("reservation_ids", []).append(rid)
                            rem -= take
                    if rem > Decimal("0.001"):
                        raise ValueError(f"Insufficient live RM stock under lock for '{m['material_id']}' at plant "
                                         f"{plant_id} (short {rem}); aborting partial reservation commit.")
        except Exception:
            _rollback(store, created)  # Postgres rolled the transaction back; Redis needs compensation
            raise

        for lot in payload.get("lots", []):
            iid = str(lot.get("order_item_id") or "")
            if lot.get("source") == "S1_free_fg" and fg_refs.get(iid):
                lot["reserved_refs"] = list(fg_refs[iid])
            elif lot.get("source") == "S3_free_rm" and rm_refs.get(iid):
                lot["reserved_refs"] = list(rm_refs[iid])
        payload["reservations_committed"] = True
        store.save_plan(clean, payload=payload, status="committed")
    return {"plan_id": clean, "status": "committed", "fg_reservations_count": len(fg_ids),
            "rm_reservations_count": len(rm_ids), "fg_reservations": fg_ids, "rm_reservations": rm_ids}


def _rollback(store: Any, created: list[tuple[str, str, Any, float]]) -> None:
    from src.data.redis_client import get_redis, key

    r = get_redis()
    for kind, rid, stock_id, qty in reversed(created):
        r.delete(key("resv", kind, rid))
        store.adjust(kind, stock_id, reserved=-qty)


def record_shortfall(plan_id: str) -> dict[str, Any]:
    store = get_inventory_store()
    clean = plan_id.strip()
    _, payload = _plan(clean)
    order_id, plant_id = payload["order_id"], payload["plant_id"]
    alerts: list[str] = []
    proposals: list[str] = []
    for item in payload.get("items", []):
        for sf in item.get("lot_b", {}).get("shortfalls", []):
            mat = sf["material_id"]
            need_by = parse_date(sf.get("need_by_date"))
            if need_by is None:
                msg = f"Invalid or missing need_by_date ({sf.get('need_by_date')!r}) for material '{mat}' on order '{order_id}'."
                _record_error_run(payload, msg)
                raise ValueError(msg)
            short = float(sf["short_qty"])
            alerts.append(store.add_shortage_alert(material_id=mat, order_id=order_id, shortage_date=need_by.isoformat(),
                                                   qty_short=short, plant_id=plant_id))
            proposals.append(store.add_replenishment(
                material_id=mat, qty_needed=short, plant_id=plant_id, order_id=order_id,
                rationale=f"Order {order_id} needs {sf.get('name', mat)} before {sf['need_by_date']}; "
                          f"short by {short} {sf.get('uom', 'PC')}"))
    payload["shortfalls_recorded"] = True
    store.save_plan(clean, payload=payload)
    return {"plan_id": clean, "alerts_count": len(alerts), "proposals_count": len(proposals), "alert_ids": alerts,
            "proposal_ids": proposals}


def _record_error_run(payload: dict[str, Any], error_msg: str) -> None:
    try:
        req_id = str(payload.get("request_id") or f"REQ-ERR-{uuid.uuid4().hex[:10].upper()}")
        fields = {"order_id": payload.get("order_id"), "trigger": payload.get("trigger", "new_order"),
                  "mode": payload.get("mode", "deterministic"), "overall_route": "exception",
                  "plant_id": payload.get("plant_id"), "plant_source": payload.get("plant_source"),
                  "result": {"error": error_msg, "status": "error"}, "error": error_msg[:1000], "duration_ms": 0}
        get_inventory_store().upsert_run(req_id, create_fields=fields, update_fields={
            "overall_route": "exception", "error": fields["error"], "result": fields["result"]})
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Failed to record shortfall error run: {exc}")


def get_inventory_result(plan_id: str, explanation: str = "") -> dict[str, Any]:
    store = get_inventory_store()
    clean = plan_id.strip()
    rec, payload = _plan(clean)
    order_id, req_id, plant_id = payload["order_id"], payload["request_id"], payload["plant_id"]
    route = payload.get("overall_route", "exception")
    exp = explanation.strip()
    if not exp:
        exp = {
            "stock_available": f"Order {order_id} is fully covered by finished goods stock at plant {plant_id} and reserved for logistics dispatch.",
            "full_material": f"Order {order_id} is fully covered by available raw materials at plant {plant_id} and handed off to Production Planning.",
            "partial_material": f"Order {order_id} split into Lot A for immediate production and Lot B with raw material shortfalls sent to RFQ procurement.",
            "no_material": f"Order {order_id} has zero buildable units from available raw materials and is entirely routed to RFQ procurement.",
            "allocated_pending_approval": f"Order {order_id} evaluated at plant {plant_id} with reallocation candidate(s) awaiting planner approval.",
            "exception": f"Order {order_id} encountered an exception during inventory evaluation: "
                         f"{', '.join(payload.get('exceptions', ['validation_failure']))}.",
        }.get(route, f"Order {order_id} evaluated with mixed routes across multi-line items.")
    result = {
        "schema_version": "2.0", "request_id": req_id, "order_id": order_id, "plant_id": plant_id,
        "plant_source": payload.get("plant_source"), "as_of": payload.get("as_of", datetime.now(UTC).isoformat()),
        "overall_route": route, "items": payload.get("items", []), "lots": payload.get("lots", []),
        "handoffs": payload.get("handoffs", {"logistics": [], "production_planning": [], "rfq": []}),
        "warnings": payload.get("warnings", []), "explanation": exp, "mode": payload.get("mode", "deterministic"),
        "plan_id": clean, "ladder_steps": payload.get("ladder_steps", []),
        "pending_reallocations": payload.get("pending_reallocations", []), "urgency": payload.get("urgency"),
        "slack_days": payload.get("slack_days"),
    }
    InventoryResult.model_validate(result)
    if not payload.get("dry_run", False):
        store.save_lots(order_id, result["lots"])
    order_to_check_ms: int | None = None
    if payload.get("order_created_at"):
        try:
            created = datetime.fromisoformat(str(payload["order_created_at"]))
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            order_to_check_ms = max(0, int((datetime.now(UTC) - created).total_seconds() * 1000))
        except ValueError:
            order_to_check_ms = None
    store.upsert_run(
        req_id,
        create_fields={"order_id": order_id, "trigger": payload.get("trigger", "new_order"),
                       "mode": payload.get("mode", "deterministic"), "overall_route": route, "result": result,
                       "duration_ms": 100, "plant_id": plant_id, "plant_source": payload.get("plant_source"),
                       "order_to_check_ms": order_to_check_ms},
        update_fields={"result": result, "overall_route": route, "plant_id": plant_id,
                       "plant_source": payload.get("plant_source"), "order_to_check_ms": order_to_check_ms})
    _ = rec
    return result


def update_run_duration(request_id: str, duration_ms: int) -> None:
    store = get_inventory_store()
    run = store.get_run(request_id)
    if run is not None:
        store.upsert_run(request_id, create_fields={}, update_fields={"duration_ms": duration_ms})


def record_error_run(order_id: str, request_id: str, trigger: str, mode: str, error_msg: str, duration_ms: int) -> None:
    result = {"error": error_msg, "status": "failed"}
    get_inventory_store().upsert_run(
        request_id,
        create_fields={"order_id": order_id, "trigger": trigger, "mode": mode, "overall_route": "exception",
                       "result": result, "duration_ms": duration_ms},
        update_fields={"overall_route": "exception", "duration_ms": duration_ms, "result": result})
