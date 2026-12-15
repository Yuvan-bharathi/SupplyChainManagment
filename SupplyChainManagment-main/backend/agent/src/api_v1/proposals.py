"""Allocation proposals: list/detail/explanation and planner decisions with approval limits."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from src.api_v1.deps import PLAN, READ, idempotency_key, idempotent, page_params
from src.data.backend import is_hybrid
from src.platform.auth import Principal, enforce_approval_limit
from src.platform.db import Page, paginate
from src.platform.errors import AppError, ErrorCode, classify_legacy_value_error, envelope
from src.services import read_models
from src.services.feedback import FeedbackRecord, record_feedback

router = APIRouter(prefix="/allocation-proposals", tags=["allocation"])

ProposalStatus = Literal["pending_approval", "approved", "rejected", "stale", "expired", "superseded"]


@router.get("", summary="List allocation proposals (paginated)")
def list_proposals(
    page: Page = Depends(page_params),
    status: ProposalStatus | None = "pending_approval",
    plant_id: str | None = None,
    order_id: str | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    if is_hybrid():
        return _list_hybrid(page, status, plant_id, order_id)
    clauses, params = ["TRUE"], []
    if status:
        clauses.append("p.status = %s")
        params.append(status)
    if plant_id:
        clauses.append("c.plant_id = %s")
        params.append(plant_id.upper())
    if order_id:
        clauses.append("%s = ANY(c.order_ids)")
        params.append(order_id)
    sql = f"""
        SELECT p.proposal_id, p.conflict_id, c.plant_id, c.material_ids, c.order_ids, p.status,
               p.recommended_option, p.mode, p.model_id, p.created_at, p.expires_at,
               p.decided_by, p.decided_at, p.decision_option,
               GREATEST(0, EXTRACT(EPOCH FROM (p.expires_at - now())))::int AS seconds_to_expiry
        FROM scm.allocation_proposals p
        JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
        WHERE {' AND '.join(clauses)}
        ORDER BY p.expires_at ASC NULLS LAST, p.created_at DESC
    """
    rows, meta = paginate(sql, params, page)
    return envelope(rows, meta=meta)


def _list_hybrid(page: Page, status: str | None, plant_id: str | None, order_id: str | None) -> dict[str, Any]:
    import time

    from src.data import allocation_hybrid, views_hybrid

    rows = []
    for r in allocation_hybrid.list_proposals(status):
        if plant_id and r.get("plant_id") != plant_id.upper():
            continue
        if order_id and order_id not in (r.get("order_ids") or []):
            continue
        exp = r.get("expires_at")
        r["seconds_to_expiry"] = max(0, int(exp.timestamp() - time.time())) if exp is not None else None
        rows.append(r)
    rows.sort(key=lambda r: -r["created_at"].timestamp())
    rows.sort(key=lambda r: (r["expires_at"] is None, r["expires_at"].timestamp() if r["expires_at"] else 0))
    out, meta = views_hybrid.paginate_rows(rows, page)
    return envelope(out, meta=meta)


def _detail(proposal_id: str) -> dict[str, Any]:
    from src.services.allocation_approval import get_proposal_detail

    try:
        return get_proposal_detail(proposal_id)
    except ValueError as ve:
        raise AppError(ErrorCode.NOT_FOUND, str(ve)) from ve


@router.get("/{proposal_id}", summary="Proposal options, costs, baselines, verifier report")
def get_proposal(proposal_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    detail = _detail(proposal_id)
    detail["value_at_stake"] = read_models.proposal_value_at_stake(proposal_id)
    return envelope(detail)


@router.get("/{proposal_id}/explanation", summary="Structured explanation of the recommended option")
def explain_proposal(proposal_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    d = _detail(proposal_id)
    options = d.get("options") or []
    rec_id = d.get("recommended_option")
    rec = next((o for o in options if isinstance(o, dict) and o.get("option_id") == rec_id), None)
    alternatives = [
        {k: o.get(k) for k in ("option_id", "label", "total_cost", "description") if k in o}
        for o in options
        if isinstance(o, dict) and o.get("option_id") != rec_id
    ]
    verifier = d.get("verifier_report") or {}
    return envelope(
        {
            "decision": {"recommended_option": rec_id, "option": rec},
            "reasons": [s for s in str(d.get("rationale") or "").split(". ") if s][:8],
            "evidence": [
                {"type": "baselines", "value": d.get("baselines")},
                {"type": "risk_signals", "value": d.get("risk_signals")},
            ],
            "confidence": "verified" if verifier.get("passed") or verifier.get("valid") else "unverified",
            "verifier": verifier,
            "alternatives": alternatives,
            "assumptions": d.get("warnings") or d.get("synthetic_warnings") or [],
            "mode": d.get("mode"),
            "model_id": d.get("model_id"),
            "prompt_version": d.get("prompt_version"),
        }
    )


class Approve(BaseModel):
    option_id: str = Field(..., min_length=1)
    note: str = Field(default="", max_length=2000)
    confirmations: list[str] = Field(default_factory=list, description="Customer-approval confirmations for substitutes")
    as_of: str | None = None


class Reject(BaseModel):
    note: str = Field(..., min_length=3, max_length=2000)


class Rerun(BaseModel):
    as_of: str | None = None
    no_llm: bool = False


def _legacy(fn, **kwargs) -> Any:
    try:
        return fn(**kwargs)
    except ValueError as ve:
        raise AppError(classify_legacy_value_error(ve), str(ve)) from ve


@router.post("/{proposal_id}/approve", summary="Approve an option (re-verified on live data, then committed)")
def approve(
    proposal_id: str, body: Approve, principal: Principal = Depends(PLAN), key: str | None = Depends(idempotency_key)
) -> dict[str, Any]:
    from src.engine.inventory_engine import parse_date
    from src.services.allocation_approval import approve_proposal

    enforce_approval_limit(principal, read_models.proposal_value_at_stake(proposal_id))

    def _do() -> Any:
        res = _legacy(
            approve_proposal, proposal_id=proposal_id, option_id=body.option_id, decided_by=principal.audit_name,
            note=body.note, confirmations=body.confirmations, as_of_date=parse_date(body.as_of) if body.as_of else None,
        )
        if res.get("status") == "stale":
            raise AppError(ErrorCode.PROPOSAL_STALE, "Live stock changed; the proposal was re-generated.", details=res)
        detail = _detail(proposal_id)
        record_feedback(
            FeedbackRecord(agent="allocation", feedback_type="proposal_decision", entity_type="proposal",
                           entity_id=proposal_id, field_name="option", agent_value=detail.get("recommended_option"),
                           human_value=body.option_id, reason=body.note or None, actor=principal.audit_name)
        )
        return res

    return envelope(idempotent(key=key, principal=principal, route=f"approve:{proposal_id}", payload=body.model_dump(), action=_do))


@router.post("/{proposal_id}/reject", summary="Reject a proposal (no stock changes)")
def reject(
    proposal_id: str, body: Reject, principal: Principal = Depends(PLAN), key: str | None = Depends(idempotency_key)
) -> dict[str, Any]:
    from src.services.allocation_approval import reject_proposal

    def _do() -> Any:
        res = _legacy(reject_proposal, proposal_id=proposal_id, decided_by=principal.audit_name, note=body.note)
        record_feedback(
            FeedbackRecord(agent="allocation", feedback_type="proposal_decision", entity_type="proposal",
                           entity_id=proposal_id, field_name="decision", agent_value="recommend",
                           human_value="rejected", agreed=False, reason=body.note, actor=principal.audit_name)
        )
        return res

    return envelope(idempotent(key=key, principal=principal, route=f"reject:{proposal_id}", payload=body.model_dump(), action=_do))


@router.post("/{proposal_id}/rerun", summary="Supersede and re-run the allocation analysis")
def rerun(
    proposal_id: str, body: Rerun, principal: Principal = Depends(PLAN), key: str | None = Depends(idempotency_key)
) -> dict[str, Any]:
    from src.engine.inventory_engine import parse_date
    from src.services.allocation_approval import rerun_proposal

    return envelope(
        idempotent(
            key=key, principal=principal, route=f"rerun:{proposal_id}", payload=body.model_dump(),
            action=lambda: _legacy(rerun_proposal, proposal_id=proposal_id,
                                   as_of_date=parse_date(body.as_of) if body.as_of else None, no_llm=body.no_llm),
        )
    )
