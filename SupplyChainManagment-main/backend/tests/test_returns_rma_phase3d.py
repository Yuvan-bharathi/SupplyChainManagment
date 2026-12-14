from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Tuple

from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore, StoreTransaction
from app.main import create_app
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


def _setup(tmp_path: Path) -> Tuple[RelationalDataStore, PlatformService]:
    store = RelationalDataStore(db_path=tmp_path / "returns_phase3d.sqlite")
    store.load_all()
    return store, PlatformService(store)


def _ctx(
    *,
    tenant_id: str = "T001",
    plant_id: str = "P01",
    user_id: str = "USR-005",
    role: str = "Supply Chain Manager",
    permissions: list[str] | None = None,
) -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role=role,
        permissions=permissions
        or [
            "system.all",
            "grn.record",
            "rma.view",
            "rma.create",
            "rma.authorize",
            "rma.dispatch",
            "debit_note.view",
            "debit_note.create",
            "debit_note.submit",
            "debit_note.handoff",
            "approval.decide",
        ],
        allowed_plants=["P01", "P02"],
    )


def _seed_po_and_debit_note_policy(
    store: RelationalDataStore,
    svc: PlatformService,
    ctx: RequestContext,
    po_id: str,
    pol_id: str,
    *,
    add_policy: bool = True,
) -> None:
    def _tx(tx: StoreTransaction) -> None:
        tx.upsert(
            "purchase_orders",
            {
                "po_id": po_id,
                "supplier_id": "SUP-001",
                "total_cost": "5000",
                "currency_code": "INR",
                "status": "approved",
                "tenant_id": ctx.tenant_id,
                "plant_id": ctx.plant_id or "P01",
                "created_at": "2026-12-01T00:00:00Z",
                "updated_at": "2026-12-01T00:00:00Z",
            },
            None,
        )
        tx.upsert(
            "purchase_order_lines",
            {
                "po_line_id": pol_id,
                "po_id": po_id,
                "material_id": "MAT-0001",
                "quantity": "50",
                "unit_price": "100",
                "tenant_id": ctx.tenant_id,
                "plant_id": ctx.plant_id or "P01",
                "created_at": "2026-12-01T00:00:00Z",
                "updated_at": "2026-12-01T00:00:00Z",
            },
            None,
        )
        if add_policy:
            tx.upsert(
                "policy_rules",
                {
                    "rule_id": "POL-DN-001",
                    "action": "debit_note",
                    "limit_amount": "100000",
                    "approver_role": "Finance Approver / User",
                    "active": "True",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": ctx.plant_id or "P01",
                    "created_at": "2026-12-01T00:00:00Z",
                    "updated_at": "2026-12-01T00:00:00Z",
                },
                None,
            )

    store.run_transaction(svc._actor(ctx), "TEST_SEED_DN", _tx)
    store._build_indexes()


def test_debit_note_lifecycle_doa_maker_checker_handoff_and_rollback(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx_maker = _ctx(user_id="USR-005")
        ctx_approver = _ctx(
            user_id="USR-017",
            role="Finance Approver / User",
            permissions=["approval.decide", "approval.assigned.view", "debit_note.view", "debit_note.handoff"],
        )

        # Seed open PO without debit_note DoA policy first
        _seed_po_and_debit_note_policy(store, svc, ctx_maker, "PO-DN-1", "POL-DN-1", add_policy=False)

        # 1. Passing GRN (no rejected qty / failed QC) cannot be used for a debit note
        grn_pass = svc.record_receipt(
            {"poId": "PO-DN-1", "poLineId": "POL-DN-1", "receivedQty": 2, "qcResult": "pass", "plantId": "P01"},
            ctx_maker,
        )
        gl_pass = store.grn_lines_by_grn_id[grn_pass["id"]][0]["grn_line_id"]
        rma_pass = svc.create_return(
            {
                "returnType": "supplier_return",
                "grnId": grn_pass["id"],
                "poId": "PO-DN-1",
                "reasonCode": "EXCESS_QTY",
                "items": [{"grnLineId": gl_pass, "requestedQty": 2}],
            },
            ctx_maker,
        )
        svc.authorize_return(rma_pass["rmaId"], ctx_maker)
        try:
            svc.create_debit_note(
                {"rmaId": rma_pass["rmaId"], "subtotalAmount": 200, "totalAmount": 200},
                ctx_maker,
            )
            raise AssertionError("Expected GRN_NOT_REJECTED")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "GRN_NOT_REJECTED"

        # 2. Failed GRN -> Supplier RMA -> Create Debit Note with adjustments
        grn_fail = svc.record_receipt(
            {"poId": "PO-DN-1", "poLineId": "POL-DN-1", "receivedQty": 5, "qcResult": "fail", "plantId": "P01"},
            ctx_maker,
        )
        gl_fail = store.grn_lines_by_grn_id[grn_fail["id"]][0]["grn_line_id"]
        rma = svc.create_return(
            {
                "returnType": "supplier_return",
                "grnId": grn_fail["id"],
                "poId": "PO-DN-1",
                "reasonCode": "QUALITY_FAIL",
                "items": [{"grnLineId": gl_fail, "requestedQty": 5}],
            },
            ctx_maker,
        )
        svc.authorize_return(rma["rmaId"], ctx_maker)

        # Negative amount rejected
        try:
            svc.create_debit_note(
                {"rmaId": rma["rmaId"], "subtotalAmount": -10, "totalAmount": 100},
                ctx_maker,
            )
            raise AssertionError("Expected INVALID_AMOUNT")
        except HttpError as exc:
            assert exc.status_code == 400
            assert exc.code == "INVALID_AMOUNT"

        dn = svc.create_debit_note(
            {
                "rmaId": rma["rmaId"],
                "subtotalAmount": 500,
                "taxAmount": 90,
                "freightAmount": 50,
                "deductionsAmount": 20,
                "totalAmount": 620,
                "taxBreakdown": {"gstPct": 18, "gstAmount": 90},
                "adjustments": [
                    {"adjustmentType": "tax", "description": "GST 18%", "ratePct": 18, "amount": 90},
                    {"adjustmentType": "freight", "description": "Return freight", "amount": 50},
                    {"adjustmentType": "deduction", "description": "Handling deduction", "amount": 20},
                ],
            },
            ctx_maker,
            idempotency_key="dn-create-1",
        )
        assert dn["status"] == "draft"
        assert dn["totalAmount"] == 620.0
        assert len(dn["adjustments"]) == 3
        dn_id = dn["debitNoteId"]

        # Idempotent replay returns same debit note
        dn_replay = svc.create_debit_note(
            {
                "rmaId": rma["rmaId"],
                "subtotalAmount": 500,
                "taxAmount": 90,
                "freightAmount": 50,
                "deductionsAmount": 20,
                "totalAmount": 620,
                "adjustments": [
                    {"adjustmentType": "tax", "description": "GST 18%", "ratePct": 18, "amount": 90},
                    {"adjustmentType": "freight", "description": "Return freight", "amount": 50},
                    {"adjustmentType": "deduction", "description": "Handling deduction", "amount": 20},
                ],
            },
            ctx_maker,
            idempotency_key="dn-create-1",
        )
        assert dn_replay["debitNoteId"] == dn_id

        # Duplicate active debit note for same RMA rejected
        try:
            svc.create_debit_note(
                {"rmaId": rma["rmaId"], "subtotalAmount": 500, "totalAmount": 500},
                ctx_maker,
            )
            raise AssertionError("Expected DEBIT_NOTE_ALREADY_EXISTS")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "DEBIT_NOTE_ALREADY_EXISTS"

        # 3. Missing debit_note DoA policy fails closed with 409 DOA_POLICY_NOT_FOUND
        try:
            svc.submit_debit_note(dn_id, {"expectedVersion": 1}, ctx_maker)
            raise AssertionError("Expected DOA_POLICY_NOT_FOUND")
        except HttpError as exc:
            assert exc.status_code == 409
            assert exc.code == "DOA_POLICY_NOT_FOUND"

        # Add debit_note DoA policy and submit
        _seed_po_and_debit_note_policy(store, svc, ctx_maker, "PO-DN-1B", "POL-DN-1B", add_policy=True)
        submitted = svc.submit_debit_note(dn_id, {"expectedVersion": 1}, ctx_maker, idempotency_key="dn-sub-1")
        assert submitted["status"] == "pending_approval"
        assert submitted["approvalId"]
        assert submitted["version"] == 2
        apr_id = submitted["approvalId"]

        # Idempotent submit replay
        sub_replay = svc.submit_debit_note(dn_id, {"expectedVersion": 1}, ctx_maker, idempotency_key="dn-sub-1")
        assert sub_replay["approvalId"] == apr_id

        # 4. Maker-checker enforcement: requester USR-005 cannot approve own debit note
        try:
            svc.decide_approval(apr_id, {"decision": "APPROVE", "reason": "Self", "expectedVersion": 1}, ctx_maker)
            raise AssertionError("Expected MAKER_CHECKER_FORBIDDEN")
        except HttpError as exc:
            assert exc.status_code == 403

        # Distinct approver approves -> debit note transitions to 'approved'
        dec = svc.decide_approval(apr_id, {"decision": "APPROVE", "reason": "Verified", "expectedVersion": 1}, ctx_approver)
        assert dec["status"] == "APPROVED"
        assert store.get_tenant_row("debit_notes", dn_id, "T001")["status"] == "approved"  # type: ignore[index]

        # 5. Rollback check on Finance handoff
        orig_commit = store.persistence.commit_transaction

        def _failing_commit(batch: Any) -> None:
            raise RuntimeError("Simulated DB failure")

        store.persistence.commit_transaction = _failing_commit  # type: ignore[method-assign]
        try:
            try:
                svc.handoff_debit_note_to_finance(dn_id, {"financeRef": "FIN-TEST"}, ctx_approver)
                raise AssertionError("Expected RuntimeError")
            except RuntimeError:
                pass
        finally:
            store.persistence.commit_transaction = orig_commit  # type: ignore[method-assign]
        assert store.get_tenant_row("debit_notes", dn_id, "T001")["status"] == "approved"  # type: ignore[index]

        # 6. Finance handoff persists finance_requests row and marks 'handed_off' (not 'settled')
        ho = svc.handoff_debit_note_to_finance(dn_id, {"financeRef": "FIN-VOUCHER-99"}, ctx_approver)
        assert ho["status"] == "handed_off"
        assert ho["financeHandoffStatus"] == "pending_settlement"
        assert ho["financeRequestId"]
        assert ho["financeHandoffRef"] == "FIN-VOUCHER-99"
        assert ho["settledAt"] is None
    finally:
        store.close()


def test_debit_note_api_rejection_tenant_isolation_and_concurrent_submit(tmp_path: Path) -> None:
    store, svc = _setup(tmp_path)
    try:
        ctx_maker = _ctx(user_id="USR-005")
        ctx_approver = _ctx(
            user_id="USR-017",
            role="Finance Approver / User",
            permissions=["approval.decide", "approval.assigned.view", "debit_note.view"],
        )
        _seed_po_and_debit_note_policy(store, svc, ctx_maker, "PO-DN-2", "POL-DN-2", add_policy=True)
        grn_fail = svc.record_receipt(
            {"poId": "PO-DN-2", "poLineId": "POL-DN-2", "receivedQty": 3, "qcResult": "fail", "plantId": "P01"},
            ctx_maker,
        )
        gl_fail = store.grn_lines_by_grn_id[grn_fail["id"]][0]["grn_line_id"]
        rma = svc.create_return(
            {
                "returnType": "supplier_return",
                "grnId": grn_fail["id"],
                "poId": "PO-DN-2",
                "reasonCode": "QUALITY_FAIL",
                "items": [{"grnLineId": gl_fail, "requestedQty": 3}],
            },
            ctx_maker,
        )
        svc.authorize_return(rma["rmaId"], ctx_maker)

        app = create_app(store)
        with TestClient(app) as client:
            # Create via HTTP
            r_create = client.post(
                "/api/v1/debit-notes",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
                json={"rmaId": rma["rmaId"], "subtotalAmount": 300, "totalAmount": 300},
            )
            assert r_create.status_code == 201
            dn_id = r_create.json()["data"]["debitNoteId"]

            # List & detail via HTTP
            r_list = client.get(
                "/api/v1/debit-notes",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
            )
            assert r_list.status_code == 200
            assert any(x["debitNoteId"] == dn_id for x in r_list.json()["data"]["items"])

            # Cross-tenant T002 cannot read or submit T001 debit note
            r_xt_get = client.get(
                f"/api/v1/debit-notes/{dn_id}",
                headers={"X-Dev-Role": "Supply Chain Manager", "X-Dev-User-Id": "USR-005", "X-Tenant-Id": "T002", "X-Plant-Id": "P01"},
            )
            assert r_xt_get.status_code in (403, 404)

            # Concurrent submissions: 1 succeeds, 1 gets 409 INVALID_DEBIT_NOTE_STATE
            def _race_submit() -> str:
                try:
                    svc.submit_debit_note(dn_id, {"expectedVersion": 1}, ctx_maker)
                    return "SUBMITTED"
                except HttpError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(_race_submit)
                f2 = pool.submit(_race_submit)
                outcomes = sorted([f1.result(), f2.result()])
            assert "SUBMITTED" in outcomes and len([o for o in outcomes if o == "SUBMITTED"]) == 1

            # Rejection path updates debit note to 'rejected'
            dn_live = store.get_tenant_row("debit_notes", dn_id, "T001")
            assert dn_live is not None
            svc.decide_approval(
                dn_live["approval_id"],
                {"decision": "REJECT", "reason": "Insufficient evidence", "expectedVersion": 1},
                ctx_approver,
            )
            assert store.get_tenant_row("debit_notes", dn_id, "T001")["status"] == "rejected"  # type: ignore[index]
    finally:
        store.close()
