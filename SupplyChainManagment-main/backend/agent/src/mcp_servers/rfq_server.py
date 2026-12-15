"""MCP server & session tools for the RFQ / Supplier Selection Agent (read-only queries + verifier-gated submit)."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

from mcp.server.fastmcp import FastMCP
from psycopg.rows import dict_row

from src.agent.guardrails import sanitize_untrusted_text
from src.agents.rfq.candidates import build_candidates_for_material
from src.agents.rfq.schemas import (
    RFQAlternative,
    RFQMaterialRecommendation,
    RFQRequest,
    RFQResponse,
    ShortfallInput,
    SupplierCandidate,
)
from src.agents.rfq.verifier import verify_rfq_submission
from src.config import get_settings
from src.data.backend import is_hybrid
from src.db.resilience import run_with_operror_retry
from src.engine.calculator import evaluate_expression
from src.engine.calendar_utils import add_working_days, load_date_parameters, resolve_percentile_value
from src.engine.inventory_engine import current_plant_date, parse_date
from src.mcp_servers.inventory_server import get_inv_connection, reset_inv_pool

mcp = FastMCP("rfq-mcp")


class RFQToolSession:
    """Per-request session holding code-computed candidates, read-only history lookups, and verified submission."""

    def __init__(self, req: RFQRequest, as_of_date: date | None = None) -> None:
        self.req = req
        self.plant_id = req.plant_id.strip().upper()
        self.as_of_date = as_of_date or parse_date(req.as_of) or current_plant_date(self.plant_id)
        self.candidates_by_mat: dict[str, list[SupplierCandidate]] = {}
        self.excluded_by_mat: dict[str, list[dict[str, Any]]] = {}
        self.split_by_mat: dict[str, dict[str, Any] | None] = {}
        self.params: dict[str, Any] = {}
        self.pct_label: str = "P80"
        self.last_verifier_report: dict[str, Any] | None = None
        self.repair_count: int = 0
        self._load_all_candidates()

    def _load_all_candidates(self) -> None:
        if is_hybrid():
            self.params = load_date_parameters(None)
            self.pct_label, _ = resolve_percentile_value(None)
            for sf in self.req.shortfalls:
                built = build_candidates_for_material(
                    None, shortfall=sf, plant_id=self.plant_id, as_of_date=self.as_of_date)
                self.candidates_by_mat[sf.material_id] = built["candidates"]
                self.excluded_by_mat[sf.material_id] = built["excluded"]
                self.split_by_mat[sf.material_id] = built["split_option"]
            return

        def _op() -> None:
            with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
                self.params = load_date_parameters(cur)
                self.pct_label, _ = resolve_percentile_value(cur)
                for sf in self.req.shortfalls:
                    built = build_candidates_for_material(
                        cur,
                        shortfall=sf,
                        plant_id=self.plant_id,
                        as_of_date=self.as_of_date,
                    )
                    self.candidates_by_mat[sf.material_id] = built["candidates"]
                    self.excluded_by_mat[sf.material_id] = built["excluded"]
                    self.split_by_mat[sf.material_id] = built["split_option"]

        run_with_operror_retry(_op, op_name=f"rfq_load:{self.req.request_id}", reset_fn=reset_inv_pool)

    def get_shortfalls(self) -> dict[str, Any]:
        return {
            "order_id": self.req.order_id,
            "lot_id": self.req.lot_id,
            "plant_id": self.plant_id,
            "as_of": self.as_of_date.isoformat(),
            "percentile": self.pct_label,
            "shortfalls": [sf.model_dump() for sf in self.req.shortfalls],
        }

    def get_supplier_candidates(self, material_id: str) -> dict[str, Any]:
        cands = self.candidates_by_mat.get(material_id, [])
        sanitized = []
        for c in cands:
            d = c.model_dump()
            d["supplier_name"] = sanitize_untrusted_text(d["supplier_name"])
            sanitized.append(d)
        return {
            "material_id": material_id,
            "candidates": sanitized,
            "excluded": [
                {**e, "supplier_name": sanitize_untrusted_text(str(e.get("supplier_name") or ""))}
                for e in self.excluded_by_mat.get(material_id, [])
            ],
            "split_option": self.split_by_mat.get(material_id),
        }

    def get_supplier_history(self, supplier_id: str, material_id: str | None = None) -> dict[str, Any]:
        if is_hybrid():
            from src.data import rfq_hybrid, stats_hybrid

            h = rfq_hybrid.supplier_history(supplier_id, material_id)
            return {
                "supplier_id": supplier_id, "plant_id": self.plant_id,
                "stats": json.loads(json.dumps(stats_hybrid.lead_time_stats(
                    plant_id=self.plant_id, supplier_id=supplier_id, material_id=material_id), default=str)),
                "recent_scorecards": json.loads(json.dumps([
                    {k: r.get(k) for k in ("period", "on_time_pct", "fill_rate", "reject_rate")} for r in h["scorecards"]],
                    default=str)),
                "risk_assessments": [{"risk_level": r["risk_level"],
                                      "reason": sanitize_untrusted_text(str(r.get("reason") or "")),
                                      "updated_at": str(r.get("updated_at") or "")} for r in h["risk"]],
            }
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT stat_key, plant_id, supplier_id, material_id, sample_n,
                       lead_p50, lead_p80, mean_slip_days, on_time_rate, fill_rate, reject_rate,
                       proc_cycle_p50, proc_cycle_p80, master_avg_lead_time, confidence, basis_level
                FROM scm.supplier_lead_time_stats
                WHERE supplier_id = %s AND plant_id = %s
                  AND (%s::text IS NULL OR material_id = %s)
                ORDER BY material_id ASC;
                """,
                (supplier_id, self.plant_id, material_id, material_id),
            )
            stats_rows = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT period, on_time_pct, fill_rate, reject_rate
                FROM scm.supplier_scorecards
                WHERE supplier_id = %s
                ORDER BY period DESC LIMIT 6;
                """,
                (supplier_id,),
            )
            sc_rows = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT risk_level, reason, updated_at
                FROM scm.supplier_risk_assessments
                WHERE supplier_id = %s
                ORDER BY updated_at DESC LIMIT 3;
                """,
                (supplier_id,),
            )
            risk_rows = [
                {
                    "risk_level": r["risk_level"],
                    "reason": sanitize_untrusted_text(str(r.get("reason") or "")),
                    "updated_at": str(r.get("updated_at") or ""),
                }
                for r in cur.fetchall()
            ]
        return {
            "supplier_id": supplier_id,
            "plant_id": self.plant_id,
            "stats": json.loads(json.dumps(stats_rows, default=str)),
            "recent_scorecards": json.loads(json.dumps(sc_rows, default=str)),
            "risk_assessments": risk_rows,
        }

    def get_past_quotes(self, material_id: str, supplier_id: str | None = None) -> dict[str, Any]:
        if is_hybrid():
            from src.data import rfq_hybrid

            keep = ("quote_id", "rfq_id", "supplier_id", "price", "currency_code", "lead_time", "freight", "duty_tax",
                    "landed_cost", "is_selected", "valid_until")
            return {"material_id": material_id,
                    "quotes": [{k: q.get(k) for k in keep} for q in rfq_hybrid.past_quotes(material_id, supplier_id)]}
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT sq.quote_id, sq.rfq_id, sq.supplier_id, sq.price, sq.currency_code,
                       sq.lead_time, sq.freight, sq.duty_tax, sq.landed_cost, sq.is_selected, sq.valid_until
                FROM scm.supplier_quotes sq
                JOIN scm.rfqs r ON r.rfq_id = sq.rfq_id
                JOIN scm.replenishment_proposals rp ON rp.proposal_id = r.proposal_id
                WHERE rp.material_id = %s
                  AND (%s::text IS NULL OR sq.supplier_id = %s)
                ORDER BY sq.created_at DESC
                LIMIT 10;
                """,
                (material_id, supplier_id, supplier_id),
            )
            return {"material_id": material_id, "quotes": [dict(r) for r in cur.fetchall()]}

    def get_open_po_signals(self, material_id: str) -> dict[str, Any]:
        if is_hybrid():
            from src.data import refstore

            delays: dict[str, dict[str, Any]] = {}
            for d in refstore.all_rows("supplier_delay_events"):
                delays[d["po_id"]] = d
            pos = {p["po_id"]: p for p in refstore.all_rows("purchase_orders")}
            rows = []
            for ln in refstore.all_rows("purchase_order_lines"):
                p = pos.get(ln["po_id"])
                if ln["material_id"] != material_id or not p or str(p.get("status") or "").lower() in ("closed", "cancelled", "received"):
                    continue
                d = delays.get(ln["po_id"]) or {}
                rows.append({"po_id": ln["po_id"], "supplier_id": p["supplier_id"], "status": p.get("status"),
                             "material_id": material_id, "quantity": ln.get("quantity"),
                             "promised_date": ln.get("promised_date"), "old_date": d.get("old_date"),
                             "new_date": d.get("new_date"), "delay_logged_at": d.get("created_at")})
            return {"material_id": material_id, "open_pos": rows[:20]}
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT po.po_id, po.supplier_id, po.status, pol.material_id, pol.quantity,
                       pol.promised_date, sde.old_date, sde.new_date, sde.created_at AS delay_logged_at
                FROM scm.purchase_orders po
                JOIN scm.purchase_order_lines pol ON pol.po_id = po.po_id
                LEFT JOIN scm.supplier_delay_events sde ON sde.po_id = po.po_id
                WHERE pol.material_id = %s
                  AND po.status NOT IN ('closed', 'cancelled', 'received')
                ORDER BY po.created_at DESC
                LIMIT 20;
                """,
                (material_id,),
            )
            return {"material_id": material_id, "open_pos": [dict(r) for r in cur.fetchall()]}

    def calculator(self, expression: str) -> dict[str, Any]:
        val = evaluate_expression(expression)
        return {"expression": expression, "result": str(val), "float_result": float(val)}

    def materialize_response(
        self,
        *,
        submission: dict[str, Any],
        mode: str,
        llm_calls: int = 0,
    ) -> RFQResponse:
        """Build final code-authoritative RFQResponse from a verified submission."""
        rec_by_mat = {
            str(r.get("material_id")): r
            for r in (submission.get("recommendations") or [])
            if isinstance(r, dict)
        }
        qc_days = int(self.params.get("INBOUND_QC_DAYS", get_settings().inbound_qc_days))
        eff_pct = self.pct_label
        overbuy_ratio_thresh = float(self.params.get("OVERBUY_WARN_RATIO", 2.0))

        mats_out: list[RFQMaterialRecommendation] = []
        overall_flags: list[str] = []
        no_supplier_mats: list[str] = []
        crit_mat: str | None = None
        latest_arr_dt: date | None = None

        for sf in self.req.shortfalls:
            mat_id = sf.material_id
            cands = self.candidates_by_mat.get(mat_id, [])
            if not cands:
                no_supplier_mats.append(mat_id)
                overall_flags.append(f"no_supplier:{mat_id}")
                mats_out.append(
                    RFQMaterialRecommendation(
                        material_id=mat_id,
                        flags=["no_approved_non_high_risk_supplier"],
                        assumptions=[
                            f"Excluded high-risk suppliers: {len(self.excluded_by_mat.get(mat_id, []))}."
                        ],
                    )
                )
                continue

            sub_r = rec_by_mat.get(mat_id) or {}
            cand_map = {c.supplier_id: c for c in cands}
            chosen = cand_map.get(str(sub_r.get("supplier_id") or "")) or cands[0]
            alts = [
                RFQAlternative(
                    supplier_id=c.supplier_id,
                    supplier_name=c.supplier_name,
                    moq=c.moq,
                    order_qty=c.order_qty,
                    est_landed_cost_inr=c.est_landed_cost_inr,
                    expected_arrival_p80=c.expected_arrival_p80,
                    meets_need_by=c.meets_need_by,
                    baseline_rank=c.baseline_rank,
                )
                for c in cands
                if c.supplier_id != chosen.supplier_id
            ][:3]

            use_split = bool(sub_r.get("is_split")) and (self.split_by_mat.get(mat_id) is not None)
            split_allocs = list((self.split_by_mat.get(mat_id) or {}).get("legs") or []) if use_split else []

            arr_str = chosen.expected_arrival_p50 if eff_pct == "P50" else chosen.expected_arrival_p80
            arr_dt = parse_date(arr_str) or self.as_of_date
            if latest_arr_dt is None or arr_dt > latest_arr_dt:
                latest_arr_dt = arr_dt
                crit_mat = mat_id

            mat_assumps = [
                f"Rounded up to MOQ={chosen.moq}, multiple={chosen.order_multiple}, reject_rate={chosen.reject_rate:.2%}.",
                f"Estimate percentile={eff_pct}, basis={chosen.basis.get('level')} (n={chosen.basis.get('n')}).",
            ]
            mat_flags = list(chosen.flags)
            overbuy_details: dict[str, Any] | None = None
            short_q = float(sf.short_qty)
            overbuy_ratio = float(chosen.order_qty) / max(1e-9, short_q)
            if chosen.order_qty > short_q and overbuy_ratio > overbuy_ratio_thresh:
                extra_cost_inr = round(
                    float(chosen.est_landed_cost_inr) * (float(chosen.excess_qty) / max(1, chosen.order_qty)),
                    2,
                )
                lower_moq_cands = [
                    c for c in cands
                    if c.supplier_id != chosen.supplier_id and c.moq < chosen.moq
                ]
                cheapest_low_moq: dict[str, Any] | None = None
                if lower_moq_cands:
                    best_lm = min(lower_moq_cands, key=lambda c: (c.est_landed_cost_inr, c.moq, c.supplier_id))
                    cheapest_low_moq = {
                        "supplier_id": best_lm.supplier_id,
                        "supplier_name": best_lm.supplier_name,
                        "moq": best_lm.moq,
                        "order_qty": best_lm.order_qty,
                        "est_landed_cost_inr": best_lm.est_landed_cost_inr,
                        "expected_arrival_p80": best_lm.expected_arrival_p80,
                        "meets_need_by": best_lm.meets_need_by,
                    }
                    if best_lm.supplier_id not in {a.supplier_id for a in alts}:
                        alts.append(
                            RFQAlternative(
                                supplier_id=best_lm.supplier_id,
                                supplier_name=best_lm.supplier_name,
                                moq=best_lm.moq,
                                order_qty=best_lm.order_qty,
                                est_landed_cost_inr=best_lm.est_landed_cost_inr,
                                expected_arrival_p80=best_lm.expected_arrival_p80,
                                meets_need_by=best_lm.meets_need_by,
                                baseline_rank=best_lm.baseline_rank,
                            )
                        )
                overbuy_details = {
                    "shortfall": short_q,
                    "order_qty": chosen.order_qty,
                    "excess_qty": chosen.excess_qty,
                    "overbuy_ratio": round(overbuy_ratio, 3),
                    "threshold_ratio": overbuy_ratio_thresh,
                    "extra_cost_inr": extra_cost_inr,
                    "cheapest_lower_moq_alternative": cheapest_low_moq,
                }
                if "OVERBUY_MOQ" not in mat_flags:
                    mat_flags.append("OVERBUY_MOQ")
                overall_flags.append("OVERBUY_MOQ")
                mat_assumps.append(
                    f"OVERBUY_MOQ: order_qty={chosen.order_qty} > {overbuy_ratio_thresh}x shortfall={short_q} "
                    f"(excess={chosen.excess_qty}, extra_cost_inr={extra_cost_inr})."
                )

            if mat_flags:
                overall_flags.extend(f"{mat_id}:{fl}" for fl in mat_flags)

            mats_out.append(
                RFQMaterialRecommendation(
                    material_id=mat_id,
                    supplier_id=chosen.supplier_id,
                    supplier_name=chosen.supplier_name,
                    is_split=use_split,
                    split_allocations=split_allocs,
                    order_qty=chosen.order_qty,
                    moq_applied=chosen.moq_applied,
                    excess_qty=chosen.excess_qty,
                    unit_price=chosen.unit_price_inr,
                    est_landed_cost=chosen.est_landed_cost_inr,
                    expected_arrival_p50=chosen.expected_arrival_p50,
                    expected_arrival_p80=chosen.expected_arrival_p80,
                    procurement_cycle_days=chosen.procurement_cycle_days,
                    lead_time_days_p80=chosen.lead_time_days_p80,
                    confidence=chosen.confidence,
                    basis=chosen.basis,
                    meets_need_by=chosen.meets_need_by,
                    days_late_vs_need_by=chosen.days_late_vs_need_by,
                    baseline_rank=chosen.baseline_rank,
                    reason_code=sub_r.get("reason_code"),
                    alternatives=alts,
                    overbuy_details=overbuy_details,
                    assumptions=mat_assumps,
                    flags=mat_flags,
                )
            )

        if no_supplier_mats or not mats_out:
            status_val = "no_supplier"
            mat_ready_str = None
            latest_str = None
        else:
            status_val = "proposed"
            assert latest_arr_dt is not None
            latest_str = latest_arr_dt.isoformat()
            mat_ready_str = add_working_days(latest_arr_dt, qc_days).isoformat()

        assumptions = [
            f"INBOUND_QC_DAYS={qc_days} (CAL-STD Mon-Sat) added to latest_arrival_date for material_ready_date.",
            f"Conservative lead time percentile={eff_pct}; weights cost={self.params.get('RFQ_WEIGHT_COST', 0.35)}, lt={self.params.get('RFQ_WEIGHT_LEAD_TIME', 0.30)}, rel={self.params.get('RFQ_WEIGHT_RELIABILITY', 0.25)}, risk={self.params.get('RFQ_WEIGHT_RISK', 0.10)}.",
        ]

        return RFQResponse(
            recommendation_id=f"RFQREC-{uuid.uuid4().hex[:10].upper()}",
            request_id=self.req.request_id.strip(),
            order_id=self.req.order_id,
            lot_id=self.req.lot_id,
            plant_id=self.plant_id,
            status=status_val,
            critical_material_id=crit_mat,
            latest_arrival_date=latest_str,
            material_ready_date=mat_ready_str,
            materials=mats_out,
            rationale=str(submission.get("rationale") or ""),
            mode=mode,  # type: ignore[arg-type]
            verifier_report=self.last_verifier_report,
            llm_calls=llm_calls,
            repair_count=self.repair_count,
            flags=sorted(set(overall_flags)),
            assumptions=assumptions,
        )

    def submit_recommendation(self, submission: dict[str, Any]) -> dict[str, Any]:
        report = verify_rfq_submission(
            submission=submission,
            shortfalls=self.req.shortfalls,
            candidates_by_mat=self.candidates_by_mat,
            excluded_by_mat=self.excluded_by_mat,
        )
        self.last_verifier_report = report
        if not report["valid"]:
            self.repair_count += 1
            return {"valid": False, "errors": report["errors"], "repair_count": self.repair_count}
        return {"valid": True, "errors": [], "repair_count": self.repair_count}


@mcp.tool()
def rfq_calculator(expression: str) -> dict[str, Any]:
    """Safely evaluate arithmetic expressions for RFQ cost/quantity verification."""
    val = evaluate_expression(expression)
    return {"expression": expression, "result": str(val)}


@mcp.tool()
def get_rfq_candidates_preview(plant_id: str, material_id: str, short_qty: float, need_by_date: str) -> dict[str, Any]:
    """Read-only lookup of ranked supplier candidates for a single material shortfall."""
    req = RFQRequest(
        request_id=f"PREVIEW-{uuid.uuid4().hex[:8].upper()}",
        order_id="PREVIEW",
        lot_id="PREVIEW",
        plant_id=plant_id,
        shortfalls=[ShortfallInput(material_id=material_id, short_qty=short_qty, uom="PC", need_by_date=need_by_date)],
    )
    sess = RFQToolSession(req)
    return sess.get_supplier_candidates(material_id)
