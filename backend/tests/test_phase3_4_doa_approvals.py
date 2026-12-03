from __future__ import annotations

from pathlib import Path

import pytest

from app.data.data_store import RelationalDataStore, TransactionActor
from app.middleware.context import HttpError, ROLE_PERMISSION_MAP, RequestContext
from app.services.platform_service import PlatformService


def _ctx(
    user_id: str,
    role: str,
    *,
    tenant_id: str = "T001",
    plant_id: str = "P01",
    auth_kind: str = "dev",
) -> RequestContext:
    perms = list(ROLE_PERMISSION_MAP.get(role, ["approval.assigned.view", "approval.decide"]))
    if "approval.decide" not in perms and role != "Service Worker":
        perms.append("approval.decide")
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role=role,
        permissions=perms,
        allowed_plants=["P01", "P02"],
        auth_kind=auth_kind,
    )


def _create_po_approval(
    store: RelationalDataStore,
    service: PlatformService,
    *,
    amount: float,
    requester_ctx: RequestContext,
) -> tuple[str, str]:
    now = service._now_str()
    actor = TransactionActor(
        tenant_id=requester_ctx.tenant_id,
        plant_id=requester_ctx.plant_id or "P01",
        user_id=requester_ctx.user_id,
        role=requester_ctx.role,
    )

    def _tx(tx):
        po_id = f"PO-DOA-{service._next_seq_number('purchase_orders', 'po_id', 'PO-'):06d}"
        apr_row, step_rows = service._stage_centralized_approval(
            tx,
            subject_type="purchase_order",
            subject_id=po_id,
            amount=amount,
            plant_id=requester_ctx.plant_id or "P01",
            ctx=requester_ctx,
            task_id="TSK-DOA-TEST",
            now=now,
        )
        aid = apr_row["approval_id"]
        service._approval_requesters[aid] = requester_ctx.user_id
        po_row = {
            "po_id": po_id,
            "rfq_id": "RFQ-000001",
            "supplier_id": "SUP-0001",
            "budget_id": "BUD-0001",
            "approval_id": aid,
            "total_cost": str(amount),
            "currency_code": "INR",
            "status": "pending_approval",
            "tenant_id": requester_ctx.tenant_id,
            "plant_id": requester_ctx.plant_id or "P01",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("purchase_orders", po_row, None)
        tx.on_after_commit(
            lambda: (
                store.po_by_id.__setitem__(po_id, po_row),
                store.approvals_by_id.__setitem__(aid, apr_row),
                store.push_group(store.approvals_by_subject_id, po_id, apr_row),
                store.approval_steps_by_approval_id.__setitem__(aid, step_rows),
            )
        )
        return po_id, aid

    return store.run_transaction(actor, "SEED_PO_DOA", _tx)


def test_policy_resolution_multilevel_progression_sod_and_role_enforcement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_4_doa.sqlite")
    store.load_all()
    service = PlatformService(store)

    # 1. Policy threshold resolution: <=20M -> 1 step, 20M..50M -> 2 steps, >50M -> 3 steps
    s1 = service.resolve_doa_steps(tenant_id="T001", plant_id="P01", subject_type="purchase_order", amount=10_000_000)
    s2 = service.resolve_doa_steps(tenant_id="T001", plant_id="P01", subject_type="purchase_order", amount=35_000_000)
    s3 = service.resolve_doa_steps(tenant_id="T001", plant_id="P01", subject_type="purchase_order", amount=75_000_000)
    assert [s["approver_role"] for s in s1] == ["procurement_manager"]
    assert [s["approver_role"] for s in s2] == ["procurement_manager", "plant_head"]
    assert [s["approver_role"] for s in s3] == ["procurement_manager", "plant_head", "finance_controller"]

    # 2. Multi-step PO (> 50M): L1 procurement_manager -> L2 plant_head -> L3 finance_controller
    buyer_ctx = _ctx("USR-015", "Buyer / Procurement User")
    po_id, apr_id = _create_po_approval(store, service, amount=75_000_000, requester_ctx=buyer_ctx)

    # Separation of duties: creator (USR-015) cannot approve own PO
    with pytest.raises(HttpError) as e_sod:
        service.approve_purchase_order(po_id, buyer_ctx)
    assert e_sod.value.status_code == 403
    assert e_sod.value.code == "SEPARATION_OF_DUTIES_VIOLATION"

    # Out-of-order / wrong role: plant_head (USR-001) cannot approve L1 (requires procurement_manager)
    plant_head_ctx = _ctx("USR-001", "Supply Chain Manager")
    with pytest.raises(HttpError) as e_ooo:
        service.decide_approval(apr_id, {"decision": "APPROVE", "reason": "Skip L1", "expectedVersion": 1}, plant_head_ctx)
    assert e_ooo.value.status_code == 403
    assert e_ooo.value.code == "APPROVAL_AUTHORITY_DENIED"

    # Service JWT blocked from human approval
    svc_ctx = _ctx("SVC-AGENT-1", "Service Worker", auth_kind="service_jwt")
    with pytest.raises(HttpError) as e_svc:
        service.decide_approval(apr_id, {"decision": "APPROVE", "reason": "Bot", "expectedVersion": 1}, svc_ctx)
    assert e_svc.value.status_code == 403
    assert e_svc.value.code == "SERVICE_APPROVAL_FORBIDDEN"

    # REQUEST_INFO does NOT advance step or finalize PO
    info_res = service.decide_approval(
        apr_id, {"decision": "REQUEST_INFO", "reason": "Clarify vendor quote", "expectedVersion": 1}, buyer_ctx
    )
    assert info_res["status"] == "INFO_REQUESTED"
    assert store.po_by_id[po_id]["status"] == "pending_approval"

    # L1 approved by USR-003 (procurement_manager) -> parent remains pending at L2, PO stays pending_approval
    proc_mgr_ctx = _ctx("USR-003", "Buyer / Procurement User")
    l1_res = service.approve_purchase_order(po_id, proc_mgr_ctx)
    assert l1_res["approvalStatus"] == "PENDING"
    assert l1_res["approvalLevel"] == "L2"
    assert l1_res["status"] == "pending_approval"

    # L2 approved by USR-001 (plant_head) -> advances to L3, PO still pending_approval
    l2_res = service.approve_purchase_order(po_id, plant_head_ctx)
    assert l2_res["approvalStatus"] == "PENDING"
    assert l2_res["approvalLevel"] == "L3"
    assert l2_res["status"] == "pending_approval"

    # Version conflict check
    with pytest.raises(HttpError) as e_ver:
        service.decide_approval(apr_id, {"decision": "APPROVE", "reason": "Stale", "expectedVersion": 1}, _ctx("USR-005", "Finance Approver / User"))
    assert e_ver.value.status_code == 409
    assert e_ver.value.code == "VERSION_CONFLICT"

    # L3 final approval by USR-005 (finance_controller) -> parent APPROVED, PO status approved
    fin_ctx = _ctx("USR-005", "Finance Approver / User")
    l3_ver = store.get_version(f"approval:{apr_id}")
    l3_res = service.decide_approval(
        apr_id,
        {"decision": "APPROVE", "reason": "Final CFO signoff", "expectedVersion": l3_ver, "idempotencyKey": "l3-idem"},
        fin_ctx,
    )
    assert l3_res["status"] == "APPROVED"
    assert store.po_by_id[po_id]["status"] == "approved"

    # Idempotency replay returns same response without error
    l3_replay = service.decide_approval(
        apr_id,
        {"decision": "APPROVE", "reason": "Final CFO signoff", "expectedVersion": l3_ver, "idempotencyKey": "l3-idem"},
        fin_ctx,
    )
    assert l3_replay["status"] == "APPROVED"


def test_delegation_rejection_shipment_bypass_closed_and_sla_escalation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_4_dlg.sqlite")
    store.load_all()
    service = PlatformService(store)

    buyer_ctx = _ctx("USR-015", "Buyer / Procurement User")
    proc_mgr_ctx = _ctx("USR-003", "Buyer / Procurement User")
    plant_head_ctx = _ctx("USR-001", "Supply Chain Manager")
    delegate_ctx = _ctx("USR-011", "Quality User")

    # 1. Create 2-step PO (30M -> L1 procurement_manager, L2 plant_head)
    po_id, apr_id = _create_po_approval(store, service, amount=30_000_000, requester_ctx=buyer_ctx)
    service.approve_purchase_order(po_id, proc_mgr_ctx)

    # Without delegation, USR-011 (Quality User) cannot approve L2
    with pytest.raises(HttpError) as e_no_dlg:
        service.approve_purchase_order(po_id, delegate_ctx)
    assert e_no_dlg.value.status_code == 403

    # Out-of-scope delegation (scope="credit_hold") rejected
    dlg_bad_scope = service.create_delegation(
        {
            "delegatorUserId": "USR-001",
            "delegateUserId": "USR-011",
            "scope": "credit_hold",
            "validFrom": "2020-01-01",
            "validTo": "2099-12-31",
            "reason": "Wrong scope",
        },
        plant_head_ctx,
    )
    with pytest.raises(HttpError) as e_scope:
        service.approve_purchase_order(po_id, delegate_ctx)
    assert e_scope.value.status_code == 403
    service.revoke_delegation(dlg_bad_scope["delegationId"], plant_head_ctx)

    # Expired delegation rejected
    service.create_delegation(
        {
            "delegatorUserId": "USR-001",
            "delegateUserId": "USR-011",
            "scope": "all_assigned_approvals",
            "validFrom": "2020-01-01",
            "validTo": "2020-01-10",
            "reason": "Expired",
        },
        plant_head_ctx,
    )
    with pytest.raises(HttpError) as e_exp:
        service.approve_purchase_order(po_id, delegate_ctx)
    assert e_exp.value.status_code == 403

    # Active valid delegation allows USR-011 to approve L2 on behalf of USR-001
    dlg_ok = service.create_delegation(
        {
            "delegatorUserId": "USR-001",
            "delegateUserId": "USR-011",
            "scope": "all_assigned_approvals",
            "validFrom": "2020-01-01",
            "validTo": "2099-12-31",
            "reason": "Active PTO coverage",
        },
        plant_head_ctx,
    )
    res_dlg = service.approve_purchase_order(po_id, delegate_ctx)
    assert res_dlg["approvalStatus"] == "APPROVED"
    assert store.po_by_id[po_id]["status"] == "approved"
    service.revoke_delegation(dlg_ok["delegationId"], plant_head_ctx)

    # 2. Rejection at intermediate step immediately terminates lifecycle & updates subject
    po_rej_id, apr_rej_id = _create_po_approval(store, service, amount=30_000_000, requester_ctx=buyer_ctx)
    rej = service.decide_approval(
        apr_rej_id,
        {"decision": "REJECT", "reason": "Budget freeze", "expectedVersion": 1},
        proc_mgr_ctx,
    )
    assert rej["status"] == "REJECTED"
    assert store.po_by_id[po_rej_id]["status"] == "rejected"
    with pytest.raises(HttpError) as e_fin:
        service.decide_approval(
            apr_rej_id,
            {"decision": "APPROVE", "reason": "Try again", "expectedVersion": rej["version"]},
            plant_head_ctx,
        )
    assert e_fin.value.status_code == 409
    assert e_fin.value.code == "APPROVAL_ALREADY_DECIDED"

    # 3. Shipment booking bypass closed: non-Logistics Lead rejected with 403; Logistics Lead approves via DoA
    now = service._now_str()
    actor = TransactionActor(tenant_id="T001", plant_id="P01", user_id="USR-001", role="Supply Chain Manager")
    shp_row = {
        "shipment_id": "SHP-DOA-01",
        "order_id": "SO-000001",
        "carrier_id": "CAR-001",
        "tracking_number": "TRK-DOA-01",
        "dispatch_date": "",
        "eta": "2026-12-20",
        "lr_number": "",
        "vehicle_no": "",
        "status": "planned",
        "tenant_id": "T001",
        "plant_id": "P01",
        "created_at": now,
        "updated_at": now,
    }
    store.run_transaction(
        actor,
        "SEED_SHP_DOA",
        lambda tx: (
            tx.upsert("shipments", shp_row, None),
            tx.on_after_commit(lambda: store.shipments_by_id.__setitem__("SHP-DOA-01", shp_row)),
        ),
    )
    with pytest.raises(HttpError) as e_shp_role:
        service.approve_shipment_booking("SHP-DOA-01", buyer_ctx)
    assert e_shp_role.value.status_code == 403

    shp_ok = service.approve_shipment_booking("SHP-DOA-01", _ctx("USR-017", "Logistics Lead"))
    assert shp_ok["truckBookingApproved"] is True
    assert store.shipments_by_id["SHP-DOA-01"]["status"] == "booked"

    # 4. SLA Escalation on overdue pending approval (APR-000181 has due_at 2026-12-01 < now)
    # Escalates without auto-rejecting
    esc = service.escalate_overdue_approval("APR-000181", _ctx("USR-006", "Order Commitment Approver", plant_id="P02"))
    assert esc["escalatedAt"]
    assert esc["status"] == "ACTIONABLE"
    assert store.approvals_by_id["APR-000181"]["status"] == "pending"

    # Tenant isolation check
    with pytest.raises(HttpError) as e_ten:
        service.decide_approval("APR-000181", {"decision": "APPROVE", "reason": "x", "expectedVersion": esc["version"]}, _ctx("USR-999", "Order Commitment Approver", tenant_id="T999"))
    assert e_ten.value.status_code == 403
