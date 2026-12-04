"""Deterministic 6-rule validator for Order Delivery Date Proposals."""

from __future__ import annotations

from datetime import date
from typing import Any

from src.engine.calendar_utils import add_working_days, is_working_day
from src.engine.inventory_engine import parse_date


def _parse_iso(val: Any) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, date):
        return val
    return parse_date(str(val)[:10])


def validate_order_date_proposal(
    *,
    as_of_date: date,
    items: list[dict[str, Any]],
    lots_eval: list[dict[str, Any]],
    complete_delivery_date: str | None,
    requested_date: str | None,
    meets_request: bool | None,
    days_late: int,
    confidence: str,
    critical_stage: str | None,
    inbound_qc_days: int = 1,
    post_prod_days: int = 1,
    donor_audit: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate all 6 orchestrator delivery-date integrity rules; returns `{valid, errors, rule_results}`."""
    errors: list[str] = []
    rule_results: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Rule 1: Lot qty conservation per item & required stage completeness
    # ------------------------------------------------------------------
    r1_errs: list[str] = []
    lots_by_item: dict[str, list[dict[str, Any]]] = {}
    for lt in lots_eval:
        lots_by_item.setdefault(str(lt.get("order_item_id") or ""), []).append(lt)

    for it in items:
        iid = str(it.get("order_item_id") or "")
        ord_qty = float(it.get("ordered_qty") or 0)
        it_lots = lots_by_item.get(iid, [])
        lot_sum = sum(float(l.get("qty") or 0) for l in it_lots)
        if abs(lot_sum - ord_qty) > 0.001:
            r1_errs.append(f"Item {iid}: sum of lot quantities ({lot_sum}) != ordered_qty ({ord_qty}).")

    for lt in lots_eval:
        lid = str(lt.get("lot_id"))
        src = str(lt.get("source"))
        if lt.get("status") == "pending_planner_approval":
            continue
        if lt.get("failed_stage"):
            r1_errs.append(f"Lot {lid} failed at stage '{lt['failed_stage']}'.")
            continue
        tr = lt.get("transport_plan")
        pl = lt.get("planning_result")
        rfq = lt.get("rfq_result")
        if src in ("S1_free_fg", "S2_fg_reallocation"):
            if not tr or not tr.get("delivery_date"):
                r1_errs.append(f"Lot {lid} ({src}) missing transport delivery_date.")
        elif src in ("S3_free_rm", "S4_rm_reallocation"):
            if not pl:
                r1_errs.append(f"Lot {lid} ({src}) missing planning result.")
            elif pl.get("status") == "achievable" and (not tr or not tr.get("delivery_date")):
                r1_errs.append(f"Lot {lid} ({src}) achievable in planning but missing transport delivery_date.")
        elif src == "S5_purchase":
            if not rfq:
                r1_errs.append(f"Lot {lid} (S5) missing RFQ recommendation.")
            elif rfq.get("status") == "proposed":
                if not pl:
                    r1_errs.append(f"Lot {lid} (S5) missing planning result after RFQ.")
                elif pl.get("status") == "achievable" and (not tr or not tr.get("delivery_date")):
                    r1_errs.append(f"Lot {lid} (S5) missing transport delivery_date.")

    rule_results["rule_1_conservation_and_completeness"] = "PASS" if not r1_errs else "FAIL"
    errors.extend(r1_errs)

    # ------------------------------------------------------------------
    # Rule 2: Every date >= as_of_date & chronological ordering per lot
    # ------------------------------------------------------------------
    r2_errs: list[str] = []
    for lt in lots_eval:
        lid = str(lt.get("lot_id"))
        if lt.get("status") == "pending_planner_approval" or lt.get("failed_stage"):
            continue
        rfq = lt.get("rfq_result") or {}
        pl = lt.get("planning_result") or {}
        tr = lt.get("transport_plan") or {}

        rfq_arr = _parse_iso(rfq.get("latest_arrival_date"))
        mat_ready = _parse_iso(lt.get("material_ready_date") or rfq.get("material_ready_date"))
        p_start = _parse_iso(pl.get("planned_start_date"))
        p_finish = _parse_iso(pl.get("planned_finish_date") or pl.get("earliest_feasible_finish_date"))
        rts = _parse_iso(tr.get("ready_to_ship_date") or lt.get("ready_to_ship_date"))
        disp = _parse_iso(tr.get("dispatch_date"))
        deliv = _parse_iso(tr.get("delivery_date"))

        for name, dval in [
            ("rfq_arrival", rfq_arr),
            ("material_ready", mat_ready),
            ("planned_start", p_start),
            ("planned_finish", p_finish),
            ("ready_to_ship", rts),
            ("dispatch", disp),
            ("delivery", deliv),
        ]:
            if dval is not None and dval < as_of_date:
                r2_errs.append(f"Lot {lid}: {name}={dval.isoformat()} is before as_of={as_of_date.isoformat()}.")

        seq = [(n, d) for n, d in [
            ("rfq_arrival", rfq_arr),
            ("material_ready", mat_ready),
            ("planned_start", p_start),
            ("planned_finish", p_finish),
            ("ready_to_ship", rts),
            ("dispatch", disp),
            ("delivery", deliv),
        ] if d is not None]
        for idx in range(len(seq) - 1):
            n1, d1 = seq[idx]
            n2, d2 = seq[idx + 1]
            if d1 > d2:
                r2_errs.append(f"Lot {lid}: chronology violation {n1}={d1.isoformat()} > {n2}={d2.isoformat()}.")

    rule_results["rule_2_chronology_and_horizon"] = "PASS" if not r2_errs else "FAIL"
    errors.extend(r2_errs)

    # ------------------------------------------------------------------
    # Rule 3: Cross-stage date & shortfall handoff consistency
    # ------------------------------------------------------------------
    r3_errs: list[str] = []
    for lt in lots_eval:
        lid = str(lt.get("lot_id"))
        src = str(lt.get("source"))
        if lt.get("status") == "pending_planner_approval" or lt.get("failed_stage"):
            continue
        rfq = lt.get("rfq_result") or {}
        pl = lt.get("planning_result") or {}
        tr = lt.get("transport_plan") or {}

        if src == "S5_purchase" and rfq.get("status") == "proposed":
            sf_mats = {str(s.get("material_id")) for s in (lt.get("shortfalls") or [])}
            rec_mats = {str(m.get("material_id")): m for m in (rfq.get("materials") or [])}
            if not sf_mats.issubset(rec_mats.keys()):
                r3_errs.append(f"Lot {lid}: RFQ missing shortfall materials {sorted(sf_mats - rec_mats.keys())}.")
            for sf in lt.get("shortfalls") or []:
                mid = str(sf.get("material_id"))
                need_q = float(sf.get("qty") or sf.get("short_qty") or 0)
                rm = rec_mats.get(mid) or {}
                if not rm.get("supplier_id") or float(rm.get("order_qty") or 0) < need_q:
                    r3_errs.append(f"Lot {lid}: supplier order_qty does not cover shortfall {need_q} for {mid}.")
            arr_d = _parse_iso(rfq.get("latest_arrival_date"))
            mr_d = _parse_iso(rfq.get("material_ready_date"))
            if arr_d and mr_d:
                exp_mr = add_working_days(arr_d, inbound_qc_days)
                if mr_d != exp_mr:
                    r3_errs.append(f"Lot {lid}: RFQ material_ready_date={mr_d} != latest_arrival + {inbound_qc_days} QC days ({exp_mr}).")
            if lt.get("planning_material_ready_date") and rfq.get("material_ready_date"):
                if str(lt["planning_material_ready_date"]) != str(rfq["material_ready_date"]):
                    r3_errs.append(f"Lot {lid}: planning used material_ready={lt['planning_material_ready_date']} != RFQ {rfq['material_ready_date']}.")

        if src in ("S3_free_rm", "S4_rm_reallocation", "S5_purchase") and pl:
            fin_d = _parse_iso(pl.get("planned_finish_date") or pl.get("earliest_feasible_finish_date"))
            tr_rts = _parse_iso(tr.get("ready_to_ship_date"))
            if fin_d and tr_rts:
                exp_rts = add_working_days(fin_d, post_prod_days)
                if tr_rts != exp_rts:
                    r3_errs.append(f"Lot {lid}: transport ready_to_ship={tr_rts} != planning finish + {post_prod_days} days ({exp_rts}).")

    rule_results["rule_3_cross_stage_consistency"] = "PASS" if not r3_errs else "FAIL"
    errors.extend(r3_errs)

    # ------------------------------------------------------------------
    # Rule 4: Working days fall on Mon-Sat (CAL-STD)
    # ------------------------------------------------------------------
    r4_errs: list[str] = []
    for lt in lots_eval:
        lid = str(lt.get("lot_id"))
        if lt.get("status") == "pending_planner_approval" or lt.get("failed_stage"):
            continue
        pl = lt.get("planning_result") or {}
        for sl in pl.get("schedule") or []:
            sd = _parse_iso(sl.get("date"))
            if sd and not is_working_day(sd):
                r4_errs.append(f"Lot {lid}: planned schedule date {sd.isoformat()} is Sunday (non-working).")
        tr = lt.get("transport_plan") or {}
        dd = _parse_iso(tr.get("dispatch_date"))
        if dd and not is_working_day(dd):
            r4_errs.append(f"Lot {lid}: transport dispatch_date {dd.isoformat()} is Sunday (non-working).")

    rule_results["rule_4_working_days_mon_sat"] = "PASS" if not r4_errs else "FAIL"
    errors.extend(r4_errs)

    # ------------------------------------------------------------------
    # Rule 5: Reallocated lots carry approved proposal_id & donor audit
    # ------------------------------------------------------------------
    r5_errs: list[str] = []
    realloc_lots = [l for l in lots_eval if l.get("source") in ("S2_fg_reallocation", "S4_rm_reallocation")]
    for lt in realloc_lots:
        lid = str(lt.get("lot_id"))
        if not lt.get("proposal_id"):
            r5_errs.append(f"Lot {lid} ({lt.get('source')}) missing allocation proposal_id.")
        if lt.get("donor_orders") and donor_audit is not None:
            audited_donors = {str(d.get("donor_order_id")) for d in donor_audit}
            for doid in lt["donor_orders"]:
                if str(doid) not in audited_donors:
                    r5_errs.append(f"Lot {lid}: displaced donor order '{doid}' missing from donor_audit.")

    rule_results["rule_5_reallocation_and_donor_audit"] = "PASS" if not r5_errs else "FAIL"
    errors.extend(r5_errs)

    # ------------------------------------------------------------------
    # Rule 6: Lowest stage confidence, S5 provisional flag, meets_request & days_late
    # ------------------------------------------------------------------
    r6_errs: list[str] = []
    rank = {"low": 0, "medium": 1, "high": 2}
    observed_confs: list[str] = []
    for lt in lots_eval:
        if lt.get("status") == "pending_planner_approval" or lt.get("failed_stage"):
            continue
        if lt.get("source") == "S5_purchase":
            flags = set(lt.get("flags") or [])
            if "provisional" not in flags and not lt.get("assumes_purchase_approval"):
                r6_errs.append(f"Lot {lt.get('lot_id')} (S5) must carry 'provisional' / assumes_purchase_approval flag.")
        rfq = lt.get("rfq_result") or {}
        for mr in rfq.get("materials") or []:
            if mr.get("confidence") in rank:
                observed_confs.append(str(mr["confidence"]))
        pl = lt.get("planning_result") or {}
        if pl.get("status") == "not_achievable":
            observed_confs.append("low")
        tr = lt.get("transport_plan") or {}
        if tr.get("confidence") in rank:
            observed_confs.append(str(tr["confidence"]))

    if observed_confs:
        expected_min_conf = min(observed_confs, key=lambda c: rank.get(c, 0))
        if rank.get(confidence, 0) > rank.get(expected_min_conf, 0):
            r6_errs.append(f"Proposal confidence '{confidence}' exceeds weakest stage confidence '{expected_min_conf}'.")
    if observed_confs and not critical_stage:
        r6_errs.append("critical_stage must be named when stage confidences exist.")

    comp_d = _parse_iso(complete_delivery_date)
    req_d = _parse_iso(requested_date)
    if comp_d and req_d:
        exp_meets = comp_d <= req_d
        exp_late = max(0, (comp_d - req_d).days)
        if meets_request is not None and bool(meets_request) != exp_meets:
            r6_errs.append(f"meets_request={meets_request} disagrees with complete_delivery={comp_d} vs requested={req_d}.")
        if int(days_late) != exp_late:
            r6_errs.append(f"days_late={days_late} != expected {exp_late}.")

    rule_results["rule_6_confidence_provisional_request_fit"] = "PASS" if not r6_errs else "FAIL"
    errors.extend(r6_errs)

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "rule_results": rule_results,
    }
