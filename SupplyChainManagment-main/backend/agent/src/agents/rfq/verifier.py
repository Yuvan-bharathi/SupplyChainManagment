"""Deterministic verifier for RFQ supplier recommendations (with strict code-computed date & number grounding)."""

from __future__ import annotations

import re
from typing import Any

from src.agents.rfq.schemas import ShortfallInput, SupplierCandidate

VALID_REASON_CODES = frozenset({
    "meets_need_by_only_option",
    "reliability_over_cost",
    "risk_avoidance",
    "split_for_date",
})

_NUM_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _build_allowed_numbers(cands_by_mat: dict[str, list[SupplierCandidate]], sfs: list[ShortfallInput]) -> set[str]:
    allowed: set[str] = set()
    for sf in sfs:
        allowed.add(str(int(sf.short_qty)) if float(sf.short_qty).is_integer() else str(sf.short_qty))
        allowed.add(f"{float(sf.short_qty):.2f}")
        allowed.add(str(sf.need_by_date))
    for lst in cands_by_mat.values():
        for c in lst:
            nums = [
                c.order_qty,
                c.adjusted_raw_qty,
                c.moq,
                c.order_multiple,
                c.excess_qty,
                c.unit_price_inr,
                c.raw_unit_price,
                c.est_freight_inr,
                c.est_duty_inr,
                c.est_landed_cost_inr,
                c.procurement_cycle_days,
                c.lead_time_days_p50,
                c.lead_time_days_p80,
                c.days_late_vs_need_by,
                c.baseline_rank,
                c.baseline_score,
                c.basis.get("n", 0),
                round(c.on_time_rate * 100.0, 2),
                round(c.fill_rate * 100.0, 2),
                round(c.reject_rate * 100.0, 2),
                c.on_time_rate,
                c.fill_rate,
                c.reject_rate,
            ]
            for v in nums:
                if v is None:
                    continue
                fv = float(v)
                allowed.add(str(v))
                allowed.add(str(int(fv)) if fv.is_integer() else f"{fv:.2f}")
                allowed.add(f"{fv:.1f}")
                allowed.add(f"{fv:.2f}")
                allowed.add(f"{fv:.4f}")
            allowed.add(c.expected_arrival_p50)
            allowed.add(c.expected_arrival_p80)
            allowed.update(["0", "1", "2", "3", "5", "6", "15", "50", "80", "90"])
    return allowed


def verify_rfq_submission(
    *,
    submission: dict[str, Any],
    shortfalls: list[ShortfallInput],
    candidates_by_mat: dict[str, list[SupplierCandidate]],
    excluded_by_mat: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Validate an RFQ submission against approved candidate records; returns `{valid, errors}`."""
    errors: list[str] = []
    recs = submission.get("recommendations")
    if not isinstance(recs, list):
        return {"valid": False, "errors": ["Submission must include a 'recommendations' list."]}

    sf_by_mat = {sf.material_id: sf for sf in shortfalls}
    rec_by_mat = {str(r.get("material_id")): r for r in recs if isinstance(r, dict)}

    for mat_id, _sf in sf_by_mat.items():
        cands = candidates_by_mat.get(mat_id, [])
        rec = rec_by_mat.get(mat_id)
        if not cands:
            # Must recognize no_supplier cleanly
            if rec and rec.get("supplier_id"):
                errors.append(f"Material '{mat_id}' has no eligible approved suppliers (excluded={excluded_by_mat.get(mat_id, [])}); cannot recommend supplier '{rec.get('supplier_id')}'.")
            continue

        if rec is None:
            errors.append(f"Missing recommendation for shortfall material '{mat_id}'.")
            continue

        sup_id = str(rec.get("supplier_id") or "").strip()
        cand_map = {c.supplier_id: c for c in cands}
        if sup_id not in cand_map:
            errors.append(f"Supplier '{sup_id}' is not an eligible approved non-high-risk candidate for material '{mat_id}'.")
            continue

        chosen = cand_map[sup_id]
        # Verify quantity if supplied
        if rec.get("order_qty") is not None:
            try:
                sub_q = float(rec["order_qty"])
            except (TypeError, ValueError):
                errors.append(f"Invalid order_qty for {mat_id}.")
                continue
            if abs(sub_q - chosen.order_qty) > 0.01:
                errors.append(
                    f"Order qty {sub_q} for ({mat_id}, {sup_id}) does not match code-computed MOQ/reject qty {chosen.order_qty}."
                )

        # LLM cannot alter/invent arrival dates, landed costs, or meets_need_by
        if rec.get("expected_arrival_p80") and str(rec["expected_arrival_p80"]) != chosen.expected_arrival_p80:
            errors.append(
                f"LLM cannot alter arrival date for ({mat_id}, {sup_id}): got {rec['expected_arrival_p80']}, code P80 is {chosen.expected_arrival_p80}."
            )
        if rec.get("expected_arrival_p50") and str(rec["expected_arrival_p50"]) != chosen.expected_arrival_p50:
            errors.append(
                f"LLM cannot alter P50 arrival date for ({mat_id}, {sup_id}): got {rec['expected_arrival_p50']}, code P50 is {chosen.expected_arrival_p50}."
            )
        if rec.get("meets_need_by") is not None and bool(rec["meets_need_by"]) != chosen.meets_need_by:
            errors.append(f"meets_need_by mismatch for ({mat_id}, {sup_id}): expected {chosen.meets_need_by}.")

        reason_code = str(rec.get("reason_code") or "").strip()
        # Deviating from baseline rank requires a valid reason code
        if chosen.baseline_rank != 1:
            if reason_code not in VALID_REASON_CODES:
                errors.append(
                    f"Deviated from baseline_rank=1 supplier for {mat_id} (picked {sup_id}, rank={chosen.baseline_rank}) "
                    f"without valid reason_code in {sorted(VALID_REASON_CODES)}."
                )

        # Recommending a late supplier while another candidate meets need_by_date is invalid without valid reason_code
        any_on_time = any(c.meets_need_by for c in cands)
        if any_on_time and not chosen.meets_need_by:
            if reason_code not in VALID_REASON_CODES:
                errors.append(
                    f"Selected late supplier '{sup_id}' for {mat_id} even though another supplier meets need_by_date; "
                    f"requires explicit reason_code in {sorted(VALID_REASON_CODES)}."
                )

    # Check rationale sentence count <= 6 and number/date grounding
    rationale = str(submission.get("rationale") or "").strip()
    if rationale:
        sentences = [s for s in re.split(r"[.!?]+(?:\s+|$)", rationale) if s.strip()]
        if len(sentences) > 6:
            errors.append(f"Rationale has {len(sentences)} sentences (max 6 allowed).")

        allowed_nums = _build_allowed_numbers(candidates_by_mat, shortfalls)
        for dt_tok in _DATE_RE.findall(rationale):
            if dt_tok not in allowed_nums:
                errors.append(f"Rationale cites ungrounded date '{dt_tok}' not found in candidate tool results.")
        cleaned_no_dates = _DATE_RE.sub(" ", rationale)
        # Remove alphanumeric identifiers like MAT-0005, SUP-0001, PO-0012, W02, P01 before numeric scan
        cleaned_no_ids = re.sub(r"\b[A-Z]{2,}-\d+(?:-\d+)?\b", " ", cleaned_no_dates)
        # general identifiers with any number of segments, e.g. MAT-PCB-001, PLT-HOS-001, PRD-A01
        cleaned_no_ids = re.sub(r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+\b", " ", cleaned_no_ids)
        cleaned_no_ids = re.sub(r"\b(?:P|W|CAR-|MAT-|SUP-|SO-|LOT-|ITM-)\w+\b", " ", cleaned_no_ids)
        for num_tok in _NUM_RE.findall(cleaned_no_ids):
            norm = num_tok.replace(",", "")
            try:
                fval = float(norm)
            except ValueError:
                continue
            variants = {norm, str(int(fval)) if fval.is_integer() else norm, f"{fval:.1f}", f"{fval:.2f}"}
            if not (variants & allowed_nums):
                errors.append(f"Rationale cites ungrounded number '{num_tok}' not traceable to candidate tool results.")

    return {"valid": len(errors) == 0, "errors": errors}
