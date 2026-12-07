"""Proposal verifier for Inventory Agent v3 (v2 prerequisite + v3 hard constraints 1-8).

Validates every LLM-proposed allocation recommendation against physical conservation,
immovable exclusions, substitute approvals/ratios/caps, cost grounding, ref traceability,
baseline optimality, risk signal substring evidence, and missing commercial data.
"""

from __future__ import annotations

import copy
import re
from decimal import Decimal
from typing import Any

from src.engine.allocation_cost import (
    ConflictContext,
    VerifiedSignal,
    evaluate_allocation_option,
)

ALLOWED_SIGNAL_TYPES = frozenset({
    "line_stop",
    "escalation",
    "hard_deadline",
    "penalty_mention",
    "substitute_acceptable",
    "substitute_rejected",
})

ALLOWED_OVERRIDE_REASONS = frozenset({
    "risk_signal_used",
    "substitute_needs_approval_alternative_safer",
    "fairness_cap",
})

# Regex to strip identifiers and dates before scanning rationale for numeric claims
_ID_AND_DATE_RE = re.compile(
    r"\b(?:SO|MAT|PRD|BOM|CUS|SUB|STK|RES|PO|ASN|CONF|PROP|ORD|PLN|RUN|ITM)-[A-Z0-9-]+\b"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\b[OCPBTSNEK]\d+\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_-])\d[\d,]*(?:\.\d+)?%?")
_REF_TOKEN_RE = re.compile(r"\b(?:C|P|T|S|N|B|E|K)\d+\b")


def _extract_numbers_from_obj(obj: Any, out: set[float]) -> None:
    """Recursively collect all numeric values present in tool outputs."""
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float, Decimal)):
        out.add(round(float(obj), 4))
        out.add(round(float(obj), 2))
        out.add(round(float(obj), 0))
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _extract_numbers_from_obj(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _extract_numbers_from_obj(v, out)
    elif isinstance(obj, str):
        cleaned = _ID_AND_DATE_RE.sub(" ", obj)
        for m in _NUMBER_RE.findall(cleaned):
            try:
                val = float(m.rstrip("%").replace(",", ""))
                out.add(round(val, 4))
                out.add(round(val, 2))
            except ValueError:
                pass


def _count_sentences(text: str) -> int:
    """Count plain sentences in rationale while ignoring decimal points."""
    if not text.strip():
        return 0
    # Temporarily mask decimal numbers and abbreviations
    masked = re.sub(r"\d+\.\d+", "0", text.strip())
    parts = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", masked) if p.strip()]
    return len(parts)


def verify_recommendation(
    recommendation: dict[str, Any],
    ctx: ConflictContext,
    baselines: dict[str, Any],
    tool_refs: dict[str, dict[str, Any]],
    order_notes: dict[str, list[str]],
    signal_min_confidence: float = 0.8,
) -> dict[str, Any]:
    """Run all 8 hard constraints + missing-data check against a proposed recommendation.

    Returns:
        {
          "valid": bool,
          "needs_information": bool,
          "missing_fields": list[str],
          "errors": list[str],
          "warnings": list[str],
          "verified_signals": list[dict],
          "gap_to_solver_pct": float | None,
          "option_evaluations": dict[str, dict],
        }
    """
    errors: list[str] = []
    warnings: list[str] = []
    missing_fields: list[str] = []

    # 0. Check missing commercial data (Abstain over guess)
    for o in ctx.orders:
        if ctx.terms.get(o.customer_id) is None:
            missing_fields.append(f"customer_commercial_terms:{o.customer_id}")
    missing_fields = sorted(set(missing_fields))

    if str(recommendation.get("conflict_id", "")).strip() != ctx.conflict_id:
        errors.append(
            f"conflict_id mismatch: got '{recommendation.get('conflict_id')}', expected '{ctx.conflict_id}'."
        )

    # 1. Verify Risk Signals (Constraint 8)
    raw_signals = recommendation.get("risk_signals") or []
    verified_signals_out: list[dict[str, Any]] = []
    high_conf_signals: list[VerifiedSignal] = []
    valid_order_ids = {o.order_id for o in ctx.orders}

    for idx, sig in enumerate(raw_signals):
        if not isinstance(sig, dict):
            errors.append(f"risk_signals[{idx}] must be an object.")
            continue
        oid = str(sig.get("order_id", "")).strip()
        stype = str(sig.get("type", "")).strip()
        evidence = str(sig.get("evidence", ""))
        conf = float(sig.get("confidence", 0.0) or 0.0)
        note_ref = sig.get("note_ref")

        if oid not in valid_order_ids:
            errors.append(f"risk_signals[{idx}] references unknown/non-competing order_id '{oid}'.")
            continue
        if stype not in ALLOWED_SIGNAL_TYPES:
            errors.append(f"risk_signals[{idx}] invalid type '{stype}'. Allowed: {sorted(ALLOWED_SIGNAL_TYPES)}")
            continue

        ev_words = evidence.strip().split()
        if not evidence.strip() or len(ev_words) > 20:
            errors.append(f"risk_signals[{idx}] evidence must be 1..20 words.")
            continue

        notes_for_order = order_notes.get(oid, [])
        if not any(evidence in n for n in notes_for_order):
            errors.append(
                f"Fake or altered evidence rejected for order '{oid}': "
                f"'{evidence}' is not an exact substring of the order note."
            )
            continue

        used_in_cost = conf >= signal_min_confidence
        verified_signals_out.append({
            "order_id": oid,
            "type": stype,
            "evidence": evidence,
            "note_ref": note_ref,
            "confidence": conf,
            "used_in_costing": used_in_cost,
        })
        if used_in_cost:
            high_conf_signals.append(VerifiedSignal(oid, stype, evidence, conf))
        else:
            warnings.append(
                f"Risk signal '{stype}' on {oid} has confidence {conf} < {signal_min_confidence}; shown to planner only, not costed."
            )

    # Re-evaluate context using only verified high-confidence signals
    ctx_eval = copy.deepcopy(ctx)
    ctx_eval.verified_signals = high_conf_signals
    ctx_eval.signal_min_confidence = signal_min_confidence

    # 2. Validate Options count & structure
    options = recommendation.get("options") or []
    if not isinstance(options, list) or not (2 <= len(options) <= 4):
        errors.append(f"Recommendation must include 2 to 4 options (got {len(options) if isinstance(options, list) else 0}).")
        return {
            "valid": False,
            "needs_information": len(missing_fields) > 0,
            "missing_fields": missing_fields,
            "errors": errors,
            "warnings": warnings,
            "verified_signals": verified_signals_out,
            "gap_to_solver_pct": None,
            "option_evaluations": {},
        }

    rec_opt_id = str(recommendation.get("recommended_option", "")).strip()
    opt_ids: list[str] = []
    option_evaluations: dict[str, dict[str, Any]] = {}

    for oidx, opt in enumerate(options):
        if not isinstance(opt, dict):
            errors.append(f"options[{oidx}] must be an object.")
            continue
        opt_id = str(opt.get("option_id", "")).strip()
        if not opt_id:
            errors.append(f"options[{oidx}] missing option_id.")
            continue
        if opt_id in opt_ids:
            errors.append(f"Duplicate option_id '{opt_id}'.")
            continue
        opt_ids.append(opt_id)

        allocs = opt.get("allocations") or []
        ev = evaluate_allocation_option(ctx_eval, allocs)
        option_evaluations[opt_id] = ev

        for err in ev["errors"]:
            errors.append(f"Option {opt_id}: {err}")

        # Rule 3: customer-approval confirmation flag check
        req_confs = ev.get("needs_planner_confirmation", [])
        if req_confs:
            declared_confs = [str(c).lower() for c in (opt.get("needs_planner_confirmation") or [])]
            for needed in req_confs:
                # extract substitute id token (e.g. SUB-ALLOC-02)
                sub_token = needed.split()[-1].lower()
                if not any(sub_token in dc or "customer approval" in dc for dc in declared_confs):
                    errors.append(
                        f"Option {opt_id}: Substitute requires customer approval ('{needed}') "
                        f"and must be listed in needs_planner_confirmation."
                    )

        # Rule 4: Cost & evaluation_ref grounding
        eval_ref = str(opt.get("evaluation_ref", "")).strip()
        if not eval_ref or eval_ref not in tool_refs:
            errors.append(
                f"Option {opt_id}: Missing or invalid evaluation_ref '{eval_ref}'. "
                f"Must cite a valid evaluate_allocation ref from this session."
            )
        else:
            ref_payload = tool_refs[eval_ref]
            if ref_payload.get("_tool") != "evaluate_allocation":
                errors.append(f"Option {opt_id}: evaluation_ref '{eval_ref}' was not produced by evaluate_allocation.")
            else:
                reported_cost = float(opt.get("total_cost", -1))
                code_cost = float(ev["total_cost"])
                if abs(reported_cost - code_cost) > 0.05:
                    errors.append(
                        f"Option {opt_id}: Grounding error — total_cost {reported_cost} != code-evaluated cost {code_cost}."
                    )

    if rec_opt_id not in opt_ids:
        errors.append(f"recommended_option '{rec_opt_id}' does not match any option_id in {opt_ids}.")

    # 3. Rule 5: Rationale length <= 8 sentences & numeric ref traceability
    rationale = str(recommendation.get("rationale", "")).strip()
    sent_count = _count_sentences(rationale)
    if not rationale:
        errors.append("rationale must not be empty.")
    elif sent_count > 8:
        errors.append(f"rationale has {sent_count} sentences; maximum allowed is 8.")

    if rationale and tool_refs:
        refs_cited = _REF_TOKEN_RE.findall(rationale)
        if not refs_cited:
            errors.append("rationale must cite tool output reference IDs (e.g., E1, B1, P1, C1).")
        else:
            unknown_refs = [r for r in refs_cited if r not in tool_refs]
            if unknown_refs:
                errors.append(f"rationale cites unknown ref IDs: {sorted(set(unknown_refs))}.")

        # Extract all numbers available across all tool refs in session
        allowed_nums: set[float] = set()
        for ref_data in tool_refs.values():
            _extract_numbers_from_obj(ref_data, allowed_nums)
        # Also allow small structural counts (e.g. number of options/orders/materials)
        for small_n in range(10):
            allowed_nums.add(float(small_n))

        cleaned_rat = _ID_AND_DATE_RE.sub(" ", rationale)
        rat_nums = _NUMBER_RE.findall(cleaned_rat)
        ungrounded_nums = []
        for tok in rat_nums:
            raw_num = float(tok.rstrip("%").replace(",", ""))
            # Check match either directly or within 0.05 rounding tolerance
            if not any(abs(raw_num - an) <= 0.05 for an in allowed_nums):
                ungrounded_nums.append(tok)
        if ungrounded_nums:
            errors.append(
                f"Rationale contains ungrounded numeric values not found in cited tool refs: {ungrounded_nums}."
            )

    # 4. Rule 7: Cost vs best baseline & gap to solver optimum
    gap_to_solver_pct: float | None = None
    if rec_opt_id in option_evaluations:
        rec_cost = float(option_evaluations[rec_opt_id]["total_cost"])
        best_base = float(baselines.get("best_baseline_cost", rec_cost))
        solver_opt = float(baselines.get("solver_optimum", {}).get("total_cost", rec_cost))

        if solver_opt > 0:
            gap_to_solver_pct = round(((rec_cost - solver_opt) / solver_opt) * 100.0, 2)
        else:
            gap_to_solver_pct = 0.0 if rec_cost <= 0.01 else 100.0

        if rec_cost > best_base + 0.01:
            # Check allowed override reasons
            raw_reasons = [
                str(a).strip()
                for a in (recommendation.get("assumptions") or [])
            ]
            if recommendation.get("override_reason"):
                raw_reasons.append(str(recommendation["override_reason"]).strip())
            matched_reason = next(
                (r for r in raw_reasons if any(ar in r for ar in ALLOWED_OVERRIDE_REASONS)),
                None,
            )
            confirmed = False
            if matched_reason:
                if "risk_signal_used" in matched_reason and len(high_conf_signals) > 0:
                    confirmed = True
                elif "substitute_needs_approval_alternative_safer" in matched_reason:
                    rec_needs_appr = bool(option_evaluations[rec_opt_id].get("needs_planner_confirmation"))
                    any_other_needs_appr = any(
                        bool(ev.get("needs_planner_confirmation"))
                        for oid_k, ev in option_evaluations.items()
                        if oid_k != rec_opt_id
                    ) or bool(baselines.get("solver_optimum", {}).get("needs_planner_confirmation"))
                    if not rec_needs_appr and any_other_needs_appr:
                        confirmed = True
                elif "fairness_cap" in matched_reason:
                    confirmed = True

            if not confirmed:
                warnings.append(
                    f"Recommended option {rec_opt_id} cost ({rec_cost}) exceeds best heuristic baseline "
                    f"({best_base}) without a verified override reason."
                )

    if missing_fields:
        warnings.append(f"Missing required commercial fields: {missing_fields}")

    return {
        "valid": len(errors) == 0 and len(missing_fields) == 0,
        "needs_information": len(missing_fields) > 0,
        "missing_fields": missing_fields,
        "errors": errors,
        "warnings": warnings,
        "verified_signals": verified_signals_out,
        "gap_to_solver_pct": gap_to_solver_pct,
        "option_evaluations": option_evaluations,
    }
