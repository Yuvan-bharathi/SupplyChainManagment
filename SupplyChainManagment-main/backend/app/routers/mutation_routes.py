from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import threading
from typing import Any, Dict, Iterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.middleware.context import HttpError, assert_permission
from app.routers.read_routes import ScopedDeps, get_scoped_deps


router = APIRouter(prefix="/api/v1")


@dataclass
class _RefCountedLock:
    lock: threading.Lock = field(default_factory=threading.Lock)
    waiters: int = 0


_locks_guard = threading.Lock()
_entity_locks: Dict[str, _RefCountedLock] = {}


@contextmanager
def _acquire_entity_lock(lock_key: str) -> Iterator[None]:
    with _locks_guard:
        entry = _entity_locks.get(lock_key)
        if entry is None:
            entry = _RefCountedLock()
            _entity_locks[lock_key] = entry
        entry.waiters += 1
    entry.lock.acquire()
    try:
        yield
    finally:
        entry.lock.release()
        with _locks_guard:
            entry.waiters -= 1
            if entry.waiters == 0 and _entity_locks.get(lock_key) is entry:
                _entity_locks.pop(lock_key, None)


async def _read_json_body(request: Request) -> Dict[str, Any]:
    raw = (await request.body()).decode("utf-8").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise HttpError(400, "INVALID_JSON", "Request body must be a JSON object.")
        return parsed
    except HttpError:
        raise
    except Exception:
        raise HttpError(400, "INVALID_JSON", "Request body must be valid JSON.")


# Orders
@router.post("/orders", status_code=201)
async def create_order(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "order.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    payload = {**body, "idempotencyKey": idem_key}
    if idem_key:
        lock_key = f"order:{deps.ctx.tenant_id}:{deps.ctx.user_id}:{idem_key}"
        with _acquire_entity_lock(lock_key):
            created = deps.service.create_order(payload, deps.ctx)
    else:
        created = deps.service.create_order(payload, deps.ctx)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/orders/{order_id}/validate")
def validate_order(order_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "order.validate")
    updated = deps.service.validate_order(order_id, deps.ctx)
    return {"ok": True, "data": updated}


@router.post("/orders/{order_id}/fulfilment-proposals", status_code=201)
async def create_fulfilment_proposal(
    order_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "order.fulfilment.propose")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.create_fulfilment_proposal(order_id, body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/orders/{order_id}/fulfilment-proposals/{proposal_id}/customer-acceptance")
async def record_fulfilment_customer_acceptance(
    order_id: str,
    proposal_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "order.fulfilment.acceptance.record")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    updated = deps.service.record_fulfilment_customer_acceptance(
        order_id,
        proposal_id,
        body,
        deps.ctx,
        idempotency_key=idem_key,
    )
    return {"ok": True, "data": updated}


# Inventory Transfers
@router.post("/inventory/transfers", status_code=201)
async def create_transfer(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "inventory.transfer.propose")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.create_transfer_proposal(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/inventory/transfers/{transfer_id}/request-execution")
def request_transfer_execution(
    transfer_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "inventory.transfer.execution.request")
    idem_key = request.headers.get("idempotency-key")
    updated = deps.service.request_transfer_execution(transfer_id, deps.ctx, idempotency_key=idem_key)
    return {"ok": True, "data": updated}


@router.post("/inventory/transfers/{transfer_id}/approve")
async def approve_transfer(
    transfer_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "approval.decide")
    raw = await request.body()
    reason = ""
    if raw.strip():
        body = await _read_json_body(request)
        reason = str(body.get("reason") or "")
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.approve_transfer(transfer_id, reason, deps.ctx, idempotency_key=idem_key)}


@router.post("/inventory/transfers/{transfer_id}/reject")
async def reject_transfer(
    transfer_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "approval.decide")
    body = await _read_json_body(request)
    reason = str(body.get("reason") or "")
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.reject_transfer(transfer_id, reason, deps.ctx, idempotency_key=idem_key)}


@router.post("/inventory/transfers/{transfer_id}/dispatch")
def dispatch_transfer(
    transfer_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "inventory.transfer.execution.request")
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.dispatch_transfer(transfer_id, deps.ctx, idempotency_key=idem_key)}


@router.post("/inventory/transfers/{transfer_id}/receive")
async def receive_transfer(
    transfer_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "grn.record")
    raw = await request.body()
    body = await _read_json_body(request) if raw.strip() else {}
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.receive_transfer(transfer_id, body, deps.ctx, idempotency_key=idem_key)}


@router.post("/inventory/transfers/{transfer_id}/cancel")
async def cancel_transfer(
    transfer_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "inventory.transfer.propose")
    raw = await request.body()
    reason = ""
    if raw.strip():
        body = await _read_json_body(request)
        reason = str(body.get("reason") or "")
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.cancel_transfer(transfer_id, reason, deps.ctx, idempotency_key=idem_key)}


# Procurement
@router.post("/procurement/requisitions", status_code=201)
async def create_requisition(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.create_requisition(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.patch("/procurement/requisitions/{pr_id}")
async def update_requisition(pr_id: str, request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.update_requisition(pr_id, body, deps.ctx, idempotency_key=idem_key)}


@router.post("/procurement/requisitions/{pr_id}/convert-to-rfq", status_code=201)
async def convert_requisition_to_rfq(pr_id: str, request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.convert_requisition_to_rfq(pr_id, body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/procurement/replenishment-proposals/{proposal_id}/convert-to-pr", status_code=201)
async def convert_proposal_to_pr(proposal_id: str, request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.convert_proposal_to_pr(proposal_id, body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/warehouse/material-issues", status_code=201)
async def issue_material_to_production(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "grn.record")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.issue_material_to_production(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/warehouse/cycle-counts", status_code=201)
async def record_cycle_count(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "grn.record")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.record_cycle_count(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/warehouse/finished-goods/receive", status_code=201)
async def receive_finished_goods_from_production(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "grn.record")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.receive_finished_goods_from_production(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/warehouse/scrap", status_code=201)
async def record_scrap(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "grn.record")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.record_scrap(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/procurement/rfqs", status_code=201)
async def create_rfq(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.create_rfq(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/procurement/rfqs/{rfq_id}/quotes", status_code=201)
async def submit_rfq_quote(rfq_id: str, request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.submit_rfq_quote(rfq_id, body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/procurement/awards", status_code=201)
async def create_award(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "supplier.award.approve")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    rfq_id = str(body.get("rfqId") or "")
    with _acquire_entity_lock(f"award:{deps.ctx.tenant_id}:{rfq_id}"):
        created = deps.service.create_award_decision({**body, "idempotencyKey": idem_key}, deps.ctx)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/procurement/purchase-orders/{po_id}/approve")
def approve_purchase_order(po_id: str, request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "purchase_order.draft.approve")
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.approve_purchase_order(po_id, deps.ctx, idempotency_key=idem_key)}


# Approvals & Delegations
@router.post("/approvals/{approval_id}/decisions")
async def decide_approval(
    approval_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "approval.decide")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key") or body.get("idempotencyKey")
    raw_ver = body.get("expectedVersion")
    expected_version = int(raw_ver) if isinstance(raw_ver, (int, float)) or (isinstance(raw_ver, str) and raw_ver.isdigit()) else -1

    with _acquire_entity_lock(f"approval:{deps.ctx.tenant_id}:{approval_id}"):
        result = deps.service.decide_approval(
            approval_id,
            {
                "decision": body.get("decision"),
                "reason": body.get("reason") or "",
                "expectedVersion": expected_version,
                "idempotencyKey": idem_key,
            },
            deps.ctx,
        )
    return {"ok": True, "data": result}


@router.post("/approvals/{approval_id}/escalate")
def escalate_approval(
    approval_id: str,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "approval.decide")
    with _acquire_entity_lock(f"approval:{deps.ctx.tenant_id}:{approval_id}"):
        result = deps.service.escalate_overdue_approval(approval_id, deps.ctx)
    return {"ok": True, "data": result}


@router.post("/approvals/delegations", status_code=201)
async def create_delegation(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "approval.delegate")
    body = await _read_json_body(request)
    created = deps.service.create_delegation(body, deps.ctx)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.delete("/approvals/delegations/{delegation_id}")
def revoke_delegation(delegation_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "approval.delegate")
    return {"ok": True, "data": deps.service.revoke_delegation(delegation_id, deps.ctx)}


# Inbound
@router.post("/inbound/receipts", status_code=201)
async def record_receipt(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "grn.record")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.record_receipt(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/inbound/receipts/{grn_id}/qms-release")
async def release_quarantine(
    grn_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "quality_handoff.request")
    idem_key = request.headers.get("idempotency-key")
    raw_body = await request.body()
    released_qty = None
    if raw_body.strip():
        body = await _read_json_body(request)
        if "releasedQty" in body and body["releasedQty"] is not None:
            released_qty = body["releasedQty"]
    with _acquire_entity_lock(f"qms:{deps.ctx.tenant_id}:{grn_id}"):
        result = deps.service.release_quarantine(grn_id, deps.ctx, idem_key, released_qty=released_qty)
    return {"ok": True, "data": result}


# Logistics
@router.post("/logistics/shipments")
async def create_shipment(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "shipment.create.request")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.create_shipment(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/logistics/shipments/{shipment_id}/approve-booking")
def approve_shipment_booking(shipment_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "shipment.booking.approve")
    return {"ok": True, "data": deps.service.approve_shipment_booking(shipment_id, deps.ctx)}


@router.post("/logistics/shipments/{shipment_id}/dispatch")
async def dispatch_shipment(
    shipment_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "shipment.track")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.dispatch_shipment(shipment_id, body, deps.ctx, idempotency_key=idem_key)}


@router.post("/logistics/shipments/{shipment_id}/tracking-events")
async def record_tracking_event(
    shipment_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "shipment.track")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    result = deps.service.record_tracking_event(shipment_id, body, deps.ctx, idempotency_key=idem_key)
    status_code = 200 if result.get("deduplicated") else 201
    return JSONResponse(status_code=status_code, content={"ok": True, "data": result})


@router.post("/logistics/shipments/{shipment_id}/fail-delivery")
async def mark_delivery_failed(
    shipment_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "shipment.track")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.mark_delivery_failed(shipment_id, body, deps.ctx, idempotency_key=idem_key)}


@router.post("/logistics/shipments/{shipment_id}/cancel")
async def cancel_shipment(
    shipment_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "shipment.create.request")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.cancel_shipment(shipment_id, body, deps.ctx, idempotency_key=idem_key)}


@router.post("/logistics/shipments/{shipment_id}/pod")
async def submit_pod(
    shipment_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "pod.review")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.submit_pod(shipment_id, body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/logistics/pod/{pod_id}/resolve-dispute")
async def resolve_pod_dispute(
    pod_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    if "pod.review" not in deps.ctx.permissions and "exception.resolve" not in deps.ctx.permissions:
        assert_permission(deps.ctx, "pod.review")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    return {"ok": True, "data": deps.service.resolve_pod_dispute(pod_id, body, deps.ctx, idempotency_key=idem_key)}


# Exceptions & Agent Operations
@router.post("/exceptions/{exception_id}/resolve")
async def resolve_exception(
    exception_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "exception.resolve")
    body = await _read_json_body(request)
    reason = str(body.get("reason") or "")
    return {"ok": True, "data": deps.service.resolve_exception(exception_id, reason, deps.ctx)}


@router.post("/agent-operations/runs/{task_id}/retry")
def retry_agent_task(task_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "agent.retry.technical")
    return {"ok": True, "data": deps.service.retry_agent_task(task_id, deps.ctx)}


# Admin
@router.post("/admin/users", status_code=201)
async def invite_user(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "user.invite")
    body = await _read_json_body(request)
    created = deps.service.invite_user(body, deps.ctx)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/admin/roles/assign")
async def assign_user_role(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "role.assign")
    body = await _read_json_body(request)
    return {
        "ok": True,
        "data": deps.service.assign_user_role(
            str(body.get("userId") or ""),
            str(body.get("role") or ""),
            deps.ctx,
        ),
    }


@router.patch("/admin/policies/{rule_id}")
async def update_policy_rule(
    rule_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "policy.manage")
    body = await _read_json_body(request)
    return {"ok": True, "data": deps.service.update_policy_rule(rule_id, body, deps.ctx)}


# Returns / RMA
@router.post("/returns", status_code=201)
async def create_return(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rma.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.create_return(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/returns/{rma_id}/authorize")
async def authorize_return(
    rma_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "rma.authorize")
    raw_body = await request.body()
    expected_version = None
    if raw_body.strip():
        body = await _read_json_body(request)
        if "expectedVersion" in body and body["expectedVersion"] is not None:
            expected_version = int(body["expectedVersion"])
    return {
        "ok": True,
        "data": deps.service.authorize_return(rma_id, deps.ctx, expected_version=expected_version),
    }


@router.post("/returns/{rma_id}/receive")
async def receive_customer_return(
    rma_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "rma.receive")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    return {
        "ok": True,
        "data": deps.service.receive_customer_return(rma_id, body, deps.ctx, idempotency_key=idem_key),
    }


@router.post("/returns/{rma_id}/dispatch")
async def dispatch_supplier_return(
    rma_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "rma.dispatch")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    return {
        "ok": True,
        "data": deps.service.dispatch_supplier_return(rma_id, body, deps.ctx, idempotency_key=idem_key),
    }


# Debit Notes
@router.post("/debit-notes", status_code=201)
async def create_debit_note(request: Request, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "debit_note.create")
    body = await _read_json_body(request)
    idem_key = request.headers.get("idempotency-key")
    created = deps.service.create_debit_note(body, deps.ctx, idempotency_key=idem_key)
    return JSONResponse(status_code=201, content={"ok": True, "data": created})


@router.post("/debit-notes/{debit_note_id}/submit")
async def submit_debit_note(
    debit_note_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "debit_note.submit")
    raw_body = await request.body()
    body = await _read_json_body(request) if raw_body.strip() else {}
    idem_key = request.headers.get("idempotency-key")
    return {
        "ok": True,
        "data": deps.service.submit_debit_note(debit_note_id, body, deps.ctx, idempotency_key=idem_key),
    }


@router.post("/debit-notes/{debit_note_id}/finance-handoff")
async def handoff_debit_note_to_finance(
    debit_note_id: str,
    request: Request,
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "debit_note.handoff")
    raw_body = await request.body()
    body = await _read_json_body(request) if raw_body.strip() else {}
    idem_key = request.headers.get("idempotency-key")
    return {
        "ok": True,
        "data": deps.service.handoff_debit_note_to_finance(debit_note_id, body, deps.ctx, idempotency_key=idem_key),
    }
