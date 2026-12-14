"""Build, validate, persist, confirm, reject, and supersede `scm.order_date_proposals`."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, date, datetime
from typing import Any

from psycopg.rows import dict_row

from src.agents.planning.provider import release_tentative_load_for_order
from src.config import get_settings
from src.db.resilience import run_with_operror_retry
from src.engine.calendar_utils import load_date_parameters
from src.engine.inventory_engine import current_plant_date, parse_date
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import get_inv_connection, reset_inv_pool
from src.orchestrator.validator import validate_order_date_proposal

logger = setup_logger("order_date_proposal")

_NUM_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def load_item_requested_dates(cur: Any, order_id: str, items: list[dict[str, Any]]) -> dict[str, str]:
    """Resolve per-item requested dates: item expected_delivery_date -> header requested_date."""
    out: dict[str, str] = {}
    cur.execute(
        """
        SELECT COALESCE(NULLIF(TRIM(item_id), ''), id::text) AS iid,
               expected_delivery_date
        FROM public.customer_order_items
        WHERE order_id = %s;
        """,
        (order_id,),
    )
    pub_items = {str(r["iid"]): r["expected_delivery_date"] for r in cur.fetchall()}

    cur.execute("SELECT requested_date FROM public.customer_orders WHERE order_id = %s ORDER BY id DESC LIMIT 1;", (order_id,))
    pub_hdr = cur.fetchone()
    hdr_date = pub_hdr["requested_date"] if pub_hdr else None
    if not hdr_date:
        cur.execute("SELECT requested_date FROM scm.customer_orders WHERE order_id = %s;", (order_id,))
        scm_hdr = cur.fetchone()
        hdr_date = scm_hdr["requested_date"] if scm_hdr else None

    for it in items:
        iid = str(it.get("order_item_id") or "")
        d = parse_date(pub_items.get(iid) or it.get("requested_date") or hdr_date)
        if d is not None:
            out[iid] = d.isoformat()
    return out


def supersede_date_proposals_for_order(cur: Any, order_id: str, reason: str = "superseded_by_rerun", release_load: bool = True) -> int:
    """Optionally release tentative planning load and supersede active date proposals."""
    if release_load:
        release_tentative_load_for_order(cur, order_id)
    cur.execute(
        """
        UPDATE scm.order_date_proposals
        SET status = 'superseded',
            decision_note = COALESCE(decision_note, %s),
            updated_at = now()
        WHERE order_id = %s
          AND status IN ('ready_for_review', 'needs_planner_attention', 'provisional');
        """,
        (reason, order_id),
    )
    return cur.rowcount or 0


def _collect_donor_audit(cur: Any, lots_eval: list[dict[str, Any]]) -> list[dict[str, Any]]:
    proposal_ids = sorted({str(l["proposal_id"]) for l in lots_eval if l.get("proposal_id")})
    if not proposal_ids:
        return []
    cur.execute(
        """
        SELECT ae.order_id AS donor_order_id, ae.event_type, ae.proposal_id, ae.payload,
               oe.status AS rerun_event_status, oe.event_id AS rerun_event_id
        FROM scm.allocation_events ae
        LEFT JOIN scm.order_events oe
          ON oe.dedupe_key = ('donor_reallocated:' || ae.proposal_id || ':' || ae.order_id)
        WHERE ae.proposal_id = ANY(%s)
          AND ae.event_type IN ('reallocated_out', 'promise_at_risk')
        ORDER BY ae.order_id, ae.event_type;
        """,
        (proposal_ids,),
    )
    by_donor: dict[str, dict[str, Any]] = {}
    for r in cur.fetchall():
        doid = str(r["donor_order_id"])
        rec = by_donor.setdefault(
            doid,
            {
                "donor_order_id": doid,
                "allocation_proposal_id": str(r["proposal_id"]),
                "promise_at_risk": False,
                "rerun_event_status": r.get("rerun_event_status") or "not_enqueued",
                "rerun_event_id": r.get("rerun_event_id"),
            },
        )
        if r["event_type"] == "promise_at_risk":
            rec["promise_at_risk"] = True
        if r.get("rerun_event_status"):
            rec["rerun_event_status"] = str(r["rerun_event_status"])
    # Also ensure every donor listed on a lot appears in audit even if pre-approval/mocked
    for lt in lots_eval:
        for doid in lt.get("donor_orders") or []:
            if str(doid) not in by_donor:
                by_donor[str(doid)] = {
                    "donor_order_id": str(doid),
                    "allocation_proposal_id": lt.get("proposal_id"),
                    "promise_at_risk": False,
                    "rerun_event_status": "pending_approval",
                }
    return list(by_donor.values())


def _safe_llm_explanation(
    *,
    proposal_summary: dict[str, Any],
    base_explanation: str,
    no_llm: bool,
) -> str:
    settings = get_settings()
    if no_llm or not (settings.get_domo_token_value().strip() and settings.domo_instance.strip()):
        return base_explanation

    try:
        from langchain_core.messages import HumanMessage

        from src.agent.domo_llm import DomoChatModel

        client = DomoChatModel(
            domo_instance=settings.domo_instance,
            domo_developer_token=settings.domo_developer_token,
            domo_model_id=settings.domo_model_id,
            temperature=0.0,
        )
        prompt = (
            "Write at most 6 plain factual sentences explaining this delivery-date proposal. "
            "Every date and number MUST appear verbatim in the JSON below. "
            f"JSON: {json.dumps(proposal_summary, default=str)}"
        )
        reply = client.invoke([HumanMessage(content=prompt)])
        txt = str(getattr(reply, "content", reply) or "").strip()
        if not txt:
            return base_explanation
        sentences = [s for s in re.split(r"[.!?]+(?:\s+|$)", txt) if s.strip()]
        if len(sentences) > 6:
            return base_explanation

        allowed_str = json.dumps(proposal_summary, default=str)
        allowed_tokens = set(_DATE_RE.findall(allowed_str)) | set(_NUM_RE.findall(allowed_str))
        allowed_tokens.update(["0", "1", "2", "3", "4", "5", "6"])
        for dt_t in _DATE_RE.findall(txt):
            if dt_t not in allowed_tokens:
                return base_explanation
        cleaned = re.sub(r"\b[A-Z]{2,}-\w+\b", " ", _DATE_RE.sub(" ", txt))
        for n_t in _NUM_RE.findall(cleaned):
            if n_t.replace(",", "") not in allowed_tokens:
                return base_explanation
        return txt
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"Optional proposal explanation LLM skipped ({exc}); using deterministic summary.")
        return base_explanation


def build_and_persist_order_date_proposal(
    *,
    run_id: str,
    order_id: str,
    plant_id: str,
    inv_result: dict[str, Any],
    lots_eval: list[dict[str, Any]],
    as_of_date: date | None = None,
    no_llm: bool = True,
) -> dict[str, Any]:
    """Assemble, validate, and persist `scm.order_date_proposals` for an orchestrated run."""
    settings = get_settings()
    if settings.auto_commit_promise:
        raise RuntimeError("Configuration violation: AUTO_COMMIT_PROMISE must remain false.")

    eval_date = as_of_date or parse_date(inv_result.get("as_of")) or current_plant_date(plant_id)
    items = list(inv_result.get("items") or [])

    # Phase 1: short read-only lookup (check idempotency + load parameters, requested dates, donor audit)
    def _read_inputs() -> tuple[dict[str, Any] | None, dict[str, Any], dict[str, str], list[dict[str, Any]]]:
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT * FROM scm.order_date_proposals
                WHERE run_id = %s AND status <> 'superseded'
                ORDER BY updated_at DESC, created_at DESC LIMIT 1;
                """,
                (run_id,),
            )
            existing_dp = cur.fetchone()
            if existing_dp:
                return dict(existing_dp), {}, {}, []
            return (
                None,
                load_date_parameters(cur),
                load_item_requested_dates(cur, order_id, items),
                _collect_donor_audit(cur, lots_eval),
            )

    existing_dp, params, req_dates_map, donor_audit = run_with_operror_retry(
        _read_inputs, op_name=f"dp_read:{order_id}", reset_fn=reset_inv_pool
    )
    if existing_dp is not None:
        return {
            "proposal_id": str(existing_dp["proposal_id"]),
            "order_id": order_id,
            "run_id": run_id,
            "status": str(existing_dp["status"]),
            "first_delivery_date": existing_dp["first_delivery_date"].isoformat() if existing_dp.get("first_delivery_date") else None,
            "complete_delivery_date": existing_dp["complete_delivery_date"].isoformat() if existing_dp.get("complete_delivery_date") else None,
            "requested_date": (existing_dp.get("requested_dates") or {}).get("order_requested_date"),
            "meets_request": existing_dp.get("meets_request"),
            "days_late": int(existing_dp.get("days_late") or 0),
            "confidence": str(existing_dp["confidence"]),
            "critical_stage": existing_dp.get("critical_stage"),
            "flags": list(existing_dp.get("flags") or []),
            "validation_report": dict(existing_dp.get("validation_report") or {}),
            "items": list(existing_dp.get("items") or []),
            "lots": list(existing_dp.get("lots") or []),
            "explanation": str(existing_dp.get("explanation") or ""),
            "donor_audit": list((existing_dp.get("requested_dates") or {}).get("donor_audit") or []),
        }

    # Phase 2: pure computation, validation, and optional Domo LLM explanation OUTSIDE any DB transaction
    inbound_qc_days = int(params.get("INBOUND_QC_DAYS", settings.inbound_qc_days))
    post_prod_days = int(params.get("POST_PROD_DAYS", settings.post_prod_days))

    lots_by_item: dict[str, list[dict[str, Any]]] = {}
    for lt in lots_eval:
        lots_by_item.setdefault(str(lt.get("order_item_id") or ""), []).append(lt)

    items_summary: list[dict[str, Any]] = []
    all_deliv_dates: list[date] = []
    all_req_dates: list[date] = [d for v in req_dates_map.values() if (d := parse_date(v)) is not None]
    stage_confs: list[tuple[str, str]] = []
    global_flags: set[str] = set()
    global_assumps: list[str] = [
        "Calendar CAL-STD (Mon-Sat, proposed_default_pending_owner_confirmation).",
        f"SHIP_PARTIAL_ALLOWED={settings.ship_partial_allowed} (split vs single delivery options reported).",
        "AUTO_COMMIT_PROMISE=false (delivery date is a proposal requiring human confirmation).",
    ]
    has_not_achievable = False
    has_provisional = False
    has_failed = False
    overbuy_warnings: list[dict[str, Any]] = []

    for it in items:
        iid = str(it.get("order_item_id") or "")
        it_lots = lots_by_item.get(iid, [])
        it_req = req_dates_map.get(iid) or it.get("requested_date")
        it_req_d = parse_date(it_req)
        if it_req_d and it_req_d not in all_req_dates:
            all_req_dates.append(it_req_d)

        it_delivs: list[date] = []
        it_not_ach = False
        split_schedule: list[dict[str, Any]] = []
        for lt in it_lots:
            if lt.get("failed_stage"):
                has_failed = True
                global_flags.add(f"failed_stage:{lt['failed_stage']}")
                continue
            rfq = lt.get("rfq_result") or {}
            pl = lt.get("planning_result") or {}
            tr = lt.get("transport_plan") or {}
            if rfq:
                for mrec in rfq.get("materials") or []:
                    if mrec.get("confidence"):
                        stage_confs.append((f"rfq:{mrec['material_id']}", str(mrec["confidence"])))
                    if mrec.get("overbuy_details"):
                        overbuy_warnings.append({
                            "lot_id": lt["lot_id"],
                            "material_id": mrec.get("material_id"),
                            "supplier_id": mrec.get("supplier_id"),
                            **dict(mrec["overbuy_details"]),
                        })
                        global_flags.add("OVERBUY_MOQ")
                if rfq.get("status") in ("no_supplier", "needs_information", "failed"):
                    it_not_ach = True
                    has_not_achievable = True
                    global_flags.add(f"rfq:{rfq.get('status')}")
                for rfl in rfq.get("flags") or []:
                    global_flags.add(str(rfl))
            if pl:
                if pl.get("status") == "not_achievable":
                    it_not_ach = True
                    has_not_achievable = True
                    stage_confs.append(("planning", "low"))
                    for fl in pl.get("flags") or []:
                        global_flags.add(str(fl.get("code") or fl))
            if tr:
                if tr.get("confidence"):
                    stage_confs.append(("transport", str(tr["confidence"])))
                for fl in tr.get("flags") or []:
                    global_flags.add(str(fl))
                d_del = parse_date(tr.get("delivery_date"))
                if d_del:
                    it_delivs.append(d_del)
                    all_deliv_dates.append(d_del)
                    split_schedule.append({
                        "lot_id": lt["lot_id"],
                        "source": lt["source"],
                        "qty": lt["qty"],
                        "delivery_date": d_del.isoformat(),
                        "achievable": lt.get("achievable", True),
                        "provisional": bool(lt.get("assumes_purchase_approval", False)),
                    })
            if lt.get("source") == "S5_purchase":
                has_provisional = True
                global_flags.add("provisional")
                global_flags.add("assumes_purchase_approval")
            for fl in lt.get("flags") or []:
                global_flags.add(str(fl))

        first_d = min(it_delivs).isoformat() if it_delivs else None
        comp_d_obj = max(it_delivs) if it_delivs else None
        comp_d = comp_d_obj.isoformat() if comp_d_obj else None
        it_meets = (comp_d_obj <= it_req_d) if (comp_d_obj and it_req_d) else None
        it_late = max(0, (comp_d_obj - it_req_d).days) if (comp_d_obj and it_req_d) else 0
        items_summary.append({
            "order_item_id": iid,
            "product_id": it.get("product_id"),
            "ordered_qty": it.get("ordered_qty"),
            "requested_date": it_req_d.isoformat() if it_req_d else None,
            "first_delivery_date": first_d,
            "complete_delivery_date": comp_d,
            "meets_request": it_meets,
            "days_late": it_late,
            "not_achievable": it_not_ach,
            "split_delivery": split_schedule,
            "single_delivery_date": comp_d,
        })

    order_first = min(all_deliv_dates).isoformat() if all_deliv_dates else None
    order_comp_dt = max(all_deliv_dates) if all_deliv_dates else None
    order_comp = order_comp_dt.isoformat() if order_comp_dt else None
    order_req_dt = max(all_req_dates) if all_req_dates else None
    order_req = order_req_dt.isoformat() if order_req_dt else None
    order_meets = (order_comp_dt <= order_req_dt) if (order_comp_dt and order_req_dt) else None
    order_late = max(0, (order_comp_dt - order_req_dt).days) if (order_comp_dt and order_req_dt) else 0

    conf_rank = {"low": 0, "medium": 1, "high": 2}
    if stage_confs:
        weakest_stage, weakest_conf = min(stage_confs, key=lambda pair: conf_rank.get(pair[1], 0))
    else:
        weakest_stage, weakest_conf = ("inventory", "low" if has_not_achievable or has_failed else "medium")

    val_report = validate_order_date_proposal(
        as_of_date=eval_date,
        items=items,
        lots_eval=lots_eval,
        complete_delivery_date=order_comp,
        requested_date=order_req,
        meets_request=order_meets,
        days_late=order_late,
        confidence=weakest_conf,
        critical_stage=weakest_stage,
        inbound_qc_days=inbound_qc_days,
        post_prod_days=post_prod_days,
        donor_audit=donor_audit,
    )

    if has_failed or has_not_achievable or not val_report["valid"]:
        prop_status = "needs_planner_attention"
    elif has_provisional:
        prop_status = "provisional"
    else:
        prop_status = "ready_for_review"

    prop_id = f"DP-{uuid.uuid4().hex[:10].upper()}"
    base_exp = (
        f"Order {order_id} proposal {prop_id} at plant {plant_id}: "
        f"first_delivery={order_first}, complete_delivery={order_comp}, "
        f"requested={order_req}, meets_request={order_meets}, days_late={order_late}, "
        f"status={prop_status}, confidence={weakest_conf} (weakest={weakest_stage})."
    )
    summary_for_llm = {
        "order_id": order_id,
        "proposal_id": prop_id,
        "plant_id": plant_id,
        "status": prop_status,
        "first_delivery_date": order_first,
        "complete_delivery_date": order_comp,
        "requested_date": order_req,
        "meets_request": order_meets,
        "days_late": order_late,
        "confidence": weakest_conf,
        "critical_stage": weakest_stage,
        "flags": sorted(global_flags),
    }
    explanation = _safe_llm_explanation(
        proposal_summary=summary_for_llm,
        base_explanation=base_exp,
        no_llm=no_llm,
    )

    req_payload_json = {
        "order_requested_date": order_req,
        "items": req_dates_map,
        "delivery_options": {
            "ship_partial_allowed": settings.ship_partial_allowed,
            "split_delivery": [s for it in items_summary for s in it["split_delivery"]],
            "single_delivery_date": order_comp,
        },
        "donor_audit": donor_audit,
        "overbuy_warnings": overbuy_warnings,
    }

    # Phase 3: short atomic write transaction with idempotent run_id guard
    def _write_proposal() -> dict[str, Any] | None:
        with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT proposal_id, status FROM scm.order_date_proposals WHERE run_id = %s AND status <> 'superseded' LIMIT 1;",
                (run_id,),
            )
            already = cur.fetchone()
            if already:
                return dict(already)
            supersede_date_proposals_for_order(cur, order_id, reason="superseded_by_new_proposal", release_load=False)
            cur.execute(
                """
                INSERT INTO scm.order_date_proposals (
                    proposal_id, order_id, run_id, status, lots, items,
                    first_delivery_date, complete_delivery_date, requested_dates,
                    meets_request, days_late, confidence, critical_stage,
                    flags, validation_report, assumptions, explanation,
                    created_at, updated_at
                )
                VALUES (
                    %s, %s, %s, %s, %s::jsonb, %s::jsonb,
                    %s, %s, %s::jsonb,
                    %s, %s, %s, %s,
                    %s::jsonb, %s::jsonb, %s::jsonb, %s,
                    clock_timestamp(), clock_timestamp()
                )
                ON CONFLICT (run_id) WHERE run_id IS NOT NULL AND status <> 'superseded' DO NOTHING;
                """,
                (
                    prop_id,
                    order_id,
                    run_id,
                    prop_status,
                    json.dumps(lots_eval, default=str),
                    json.dumps(items_summary, default=str),
                    order_first,
                    order_comp,
                    json.dumps(req_payload_json, default=str),
                    order_meets,
                    order_late,
                    weakest_conf,
                    weakest_stage,
                    json.dumps(sorted(global_flags)),
                    json.dumps(val_report),
                    json.dumps(global_assumps),
                    explanation,
                ),
            )
            cur.execute(
                """
                UPDATE scm.order_orchestration_runs
                SET date_proposal_id = %s,
                    updated_at = now()
                WHERE run_id = %s;
                """,
                (prop_id, run_id),
            )
            return None

    dup = run_with_operror_retry(_write_proposal, op_name=f"dp_write:{order_id}", reset_fn=reset_inv_pool)
    if dup is not None:
        prop_id = str(dup["proposal_id"])
        prop_status = str(dup["status"])

    return {
        "proposal_id": prop_id,
        "order_id": order_id,
        "run_id": run_id,
        "status": prop_status,
        "first_delivery_date": order_first,
        "complete_delivery_date": order_comp,
        "requested_date": order_req,
        "meets_request": order_meets,
        "days_late": order_late,
        "confidence": weakest_conf,
        "critical_stage": weakest_stage,
        "flags": sorted(global_flags),
        "overbuy_warnings": overbuy_warnings,
        "validation_report": val_report,
        "items": items_summary,
        "lots": lots_eval,
        "explanation": explanation,
        "donor_audit": donor_audit,
    }


def get_latest_order_date_proposal(order_id: str) -> dict[str, Any]:
    clean_oid = order_id.strip()

    def _op() -> Any:
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT * FROM scm.order_date_proposals
                WHERE order_id = %s
                ORDER BY CASE WHEN status = 'superseded' THEN 1 ELSE 0 END ASC, updated_at DESC, created_at DESC
                LIMIT 1;
                """,
                (clean_oid,),
            )
            return cur.fetchone()

    row = run_with_operror_retry(_op, op_name=f"dp_get:{clean_oid}", reset_fn=reset_inv_pool)
    if not row:
        raise ValueError(f"No delivery date proposal found for order '{clean_oid}'.")
    out = dict(row)
    for k in ("first_delivery_date", "complete_delivery_date", "created_at", "updated_at", "decided_at"):
        if out.get(k) is not None and not isinstance(out[k], str):
            out[k] = out[k].isoformat()
    return out


def confirm_order_date_proposal(order_id: str, decided_by: str, note: str = "") -> dict[str, Any]:
    """Confirm latest delivery date proposal (NEVER modifies customer_orders.promised_date)."""
    clean_oid = order_id.strip()
    now_utc = datetime.now(UTC)

    def _op() -> dict[str, Any]:
        with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT * FROM scm.order_date_proposals
                WHERE order_id = %s AND status IN ('ready_for_review', 'provisional', 'needs_planner_attention')
                ORDER BY created_at DESC
                LIMIT 1
                FOR UPDATE;
                """,
                (clean_oid,),
            )
            row = cur.fetchone()
            if not row:
                raise ValueError(f"No active confirmable date proposal found for order '{clean_oid}'.")
            pid = str(row["proposal_id"])
            cur.execute(
                """
                UPDATE scm.order_date_proposals
                SET status = 'confirmed',
                    decided_by = %s,
                    decided_at = %s,
                    decision_note = %s,
                    updated_at = %s
                WHERE proposal_id = %s;
                """,
                (decided_by.strip(), now_utc, note, now_utc, pid),
            )
            if row.get("run_id"):
                cur.execute(
                    "UPDATE scm.order_orchestration_runs SET state = 'confirmed', updated_at = %s WHERE run_id = %s;",
                    (now_utc, row["run_id"]),
                )
        return {
            "proposal_id": pid,
            "order_id": clean_oid,
            "status": "confirmed",
            "decided_by": decided_by.strip(),
            "decided_at": now_utc.isoformat(),
        }

    return run_with_operror_retry(_op, op_name=f"dp_confirm:{clean_oid}", reset_fn=reset_inv_pool)


def reject_order_date_proposal(order_id: str, decided_by: str, note: str = "") -> dict[str, Any]:
    """Reject latest delivery date proposal, release tentative planning load, and enqueue re-run event."""
    clean_oid = order_id.strip()
    now_utc = datetime.now(UTC)

    def _op() -> dict[str, Any]:
        with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT * FROM scm.order_date_proposals
                WHERE order_id = %s AND status IN ('ready_for_review', 'provisional', 'needs_planner_attention')
                ORDER BY created_at DESC
                LIMIT 1
                FOR UPDATE;
                """,
                (clean_oid,),
            )
            row = cur.fetchone()
            if not row:
                raise ValueError(f"No active rejectable date proposal found for order '{clean_oid}'.")
            pid = str(row["proposal_id"])
            cur.execute(
                """
                UPDATE scm.order_date_proposals
                SET status = 'rejected',
                    decided_by = %s,
                    decided_at = %s,
                    decision_note = %s,
                    updated_at = %s
                WHERE proposal_id = %s;
                """,
                (decided_by.strip(), now_utc, note, now_utc, pid),
            )
            release_tentative_load_for_order(cur, clean_oid)

            cur.execute("SELECT 1 FROM public.customer_orders WHERE order_id = %s LIMIT 1;", (clean_oid,))
            src = "intake" if cur.fetchone() else "dataset"
            cur.execute("SELECT plant_id FROM scm.order_orchestration_runs WHERE run_id = %s;", (row.get("run_id"),))
            pr = cur.fetchone()
            plant_id = pr["plant_id"] if pr and pr.get("plant_id") else "P01"
            dedupe_key = f"date_proposal_rejected:{pid}"
            cur.execute(
                """
                INSERT INTO scm.order_events (event_type, order_id, source, plant_id, dedupe_key, payload)
                VALUES ('date_proposal_rejected', %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (dedupe_key) DO NOTHING
                RETURNING event_id;
                """,
                (
                    clean_oid,
                    src,
                    plant_id,
                    dedupe_key,
                    json.dumps({"rejected_proposal_id": pid, "decided_by": decided_by.strip(), "note": note}),
                ),
            )
            ev = cur.fetchone()
            if ev:
                cur.execute("SELECT pg_notify('order_events', %s), pg_notify('inventory_events', %s);", (str(ev["event_id"]), str(ev["event_id"])))
            if row.get("run_id"):
                cur.execute(
                    "UPDATE scm.order_orchestration_runs SET state = 'rejected', updated_at = %s WHERE run_id = %s;",
                    (now_utc, row["run_id"]),
                )
        return {
            "proposal_id": pid,
            "order_id": clean_oid,
            "status": "rejected",
            "decided_by": decided_by.strip(),
            "rerun_event_enqueued": bool(ev),
        }

    return run_with_operror_retry(_op, op_name=f"dp_reject:{clean_oid}", reset_fn=reset_inv_pool)
