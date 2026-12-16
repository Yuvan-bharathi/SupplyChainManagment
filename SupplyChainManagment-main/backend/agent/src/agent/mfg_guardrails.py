"""Shared Claude for Manufacturing guardrails and contract mappers.

Derived from Claude for Manufacturing v1.0.1, Anthropic, Apache License 2.0
(see plugins/claude-for-manufacturing/LICENSE).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

MFG_GUARDRAILS_VERSION = "1.0.1"
MFG_ATTRIBUTION = (
    "Derived from Claude for Manufacturing v1.0.1, Anthropic, Apache License 2.0 "
    "(plugins/claude-for-manufacturing/LICENSE)."
)

MFG_SHARED_GUARDRAILS = """
## Manufacturing Guardrails (Derived from Claude for Manufacturing v1.0.1, Apache 2.0)
1. Absent is not zero, stale is not current: A missing, null, empty, or unjoined field means UNKNOWN, never 0. Report partial data as partial and flag stale or missing sources instead of guessing.
2. Computed figures only: Every count, total, ratio, percentage, price, or date in output must come verbatim from tool or code results. Never retype, round, or calculate numbers from memory.
3. Approval gates (recommend, never decide): Never send, award, release, or commit a write without an explicit human approval naming a person on the exact shown item; generic continuation ("go ahead", "carry on") is not approval.
""".strip()


def map_supplier_bid_to_quote(bid: Dict[str, Any]) -> Dict[str, Any]:
    """Map a Claude for Manufacturing supplier-bid contract payload to supplier_quotes fields."""
    breaks = list(bid.get("breaks") or [])
    primary_break = breaks[0] if breaks and isinstance(breaks[0], dict) else {}
    unit_price = primary_break.get("unit_price")
    lead_time = primary_break.get("lead_time_production")
    source_ref = str(primary_break.get("source_ref") or bid.get("source_ref") or "").strip() or None

    fields_missing: List[str] = list(bid.get("fields_missing") or [])
    for key, val in (
        ("unit_price", unit_price),
        ("currency", bid.get("currency")),
        ("lead_time_production", lead_time),
        ("moq", bid.get("moq")),
        ("source_ref", source_ref),
    ):
        if val is None and key not in fields_missing:
            fields_missing.append(key)

    return {
        "rfq_id": bid.get("event_ref"),
        "bid_ref": bid.get("bid_ref"),
        "supplier_id": bid.get("supplier_id"),
        "supplier_name": bid.get("supplier_name"),
        "approval_status": bid.get("approval_status") or "not_confirmed_approved",
        "currency": bid.get("currency"),
        "unit_price": unit_price,
        "lead_time_production": lead_time,
        "moq": bid.get("moq"),
        "validity_until": bid.get("validity_until"),
        "freight_basis": bid.get("freight_basis"),
        "part_revision": bid.get("part_revision"),
        "source_ref": source_ref,
        "fields_missing": fields_missing,
    }


def validate_supplier_caused_flag(flag: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a Quality-owned supplier-caused-flag contract; sourcing requires named approved_by."""
    determination = str(flag.get("determination") or "").strip()
    if determination not in ("supplier_caused", "supplier_contributing", "not_supplier_caused"):
        raise ValueError(f"Invalid determination: {determination!r}")

    approved_by = str(flag.get("approved_by") or "").strip() or None
    evidence_for = list(flag.get("evidence_for") or [])
    has_evidence_against = "evidence_against" in flag and isinstance(flag.get("evidence_against"), list)
    sourcing_requested = determination in ("supplier_caused", "supplier_contributing")

    if sourcing_requested and not approved_by:
        return {
            "ncr_ref": flag.get("ncr_ref"),
            "determination": determination,
            "approved_by": None,
            "sourcingAllowed": False,
            "reason": "SUPPLIER_CAUSED_APPROVAL_REQUIRED",
            "evidenceComplete": bool(evidence_for) and has_evidence_against,
        }

    return {
        "ncr_ref": flag.get("ncr_ref"),
        "determination": determination,
        "approved_by": approved_by,
        "sourcingAllowed": sourcing_requested and bool(approved_by),
        "reason": None if (not sourcing_requested or approved_by) else "SUPPLIER_CAUSED_APPROVAL_REQUIRED",
        "evidenceComplete": bool(evidence_for) and has_evidence_against,
    }


def map_intake_form_to_extracted_fields(intake: Dict[str, Any]) -> Dict[str, Any]:
    """Map an intake-form contract into extracted_fields with per-field source_ref and missing/ambiguous registers."""
    field_sources: Dict[str, Any] = dict(intake.get("field_sources") or {})
    extracted_fields: Dict[str, Dict[str, Any]] = {}
    missing_fields: List[str] = list(intake.get("missing_fields") or [])
    ambiguous_fields: List[Dict[str, Any]] = list(intake.get("ambiguous_fields") or [])
    untraced_fields: List[str] = []

    for key in ("site", "customer", "rfq_reference", "received_at", "response_deadline", "payment", "freight", "packaging", "liability"):
        val = intake.get(key)
        src = str(field_sources.get(key) or "").strip() or None
        if val is None or val == "":
            if key not in missing_fields:
                missing_fields.append(key)
            extracted_fields[key] = {"value": None, "source_ref": src}
        else:
            if src is None:
                untraced_fields.append(key)
            extracted_fields[key] = {"value": val, "source_ref": src}

    line_items_out: List[Dict[str, Any]] = []
    for line in intake.get("line_items") or []:
        line_sources = dict(line.get("field_sources") or {})
        line_items_out.append(
            {
                "line_no": line.get("line_no"),
                "part_number": {"value": line.get("part_number"), "source_ref": line_sources.get("part_number")},
                "revision": {"value": line.get("revision"), "source_ref": line_sources.get("revision")},
                "material": {"value": line.get("material"), "source_ref": line_sources.get("material")},
                "quantities": {"value": line.get("quantities"), "source_ref": line_sources.get("quantities")},
            }
        )

    return {
        "extracted_fields": extracted_fields,
        "line_items": line_items_out,
        "missing_fields": missing_fields,
        "ambiguous_fields": ambiguous_fields,
        "untraced_fields": untraced_fields,
    }


def evaluate_rfq_bid_guardrails(
    quotes: List[Dict[str, Any]],
    expected_drawing_revision: Optional[str] = None,
) -> Dict[str, Any]:
    """Enforce fixed bid format, drawing-revision mismatch stop, single-source flagging, and recommend-only."""
    expected_rev = str(expected_drawing_revision or "").strip() or None
    mismatches: List[Dict[str, Any]] = []
    formatted_bids: List[Dict[str, Any]] = []
    distinct_suppliers = {str(q.get("supplierId") or q.get("supplier_id") or "").strip() for q in quotes if (q.get("supplierId") or q.get("supplier_id"))}

    for q in quotes:
        qid = str(q.get("quoteId") or q.get("quote_id") or "")
        sid = str(q.get("supplierId") or q.get("supplier_id") or "")
        q_rev = str(q.get("partRevision") or q.get("part_revision") or q.get("drawingRevision") or q.get("drawing_revision") or "").strip() or None
        if expected_rev and q_rev and q_rev != expected_rev:
            mismatches.append({"quoteId": qid, "supplierId": sid, "expectedRevision": expected_rev, "quotedRevision": q_rev})
        formatted_bids.append(
            {
                "quoteId": qid,
                "supplierId": sid,
                "unitPrice": q.get("unitPrice") if q.get("unitPrice") is not None else q.get("unit_price"),
                "landedCost": q.get("landedCost") if q.get("landedCost") is not None else q.get("landed_cost"),
                "leadTimeDays": q.get("leadTimeDays") if q.get("leadTimeDays") is not None else q.get("lead_time_days"),
                "partRevision": q_rev,
                "sourceRef": q.get("sourceRef") or q.get("source_ref"),
            }
        )

    single_source = len(distinct_suppliers) == 1
    return {
        "bidResponseFormat": "fixed-v1",
        "recommendationOnly": True,
        "requiresHumanApproval": True,
        "singleSourceFlag": single_source,
        "drawingRevisionMismatch": bool(mismatches),
        "mismatches": mismatches,
        "stopped": bool(mismatches),
        "stopReason": "DRAWING_REVISION_MISMATCH" if mismatches else None,
        "formattedBids": formatted_bids,
    }
