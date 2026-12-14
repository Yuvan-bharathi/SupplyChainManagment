from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Tuple

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app
from app.middleware.context import HttpError, RequestContext
from app.services.platform_service import PlatformService


def _admin_ctx(tenant_id: str = "T001", plant_id: str = "P01") -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id="USR-ADMIN-01",
        role="Platform Administrator",
        permissions=["system.all"],
        allowed_plants=["P01", "P02"],
        auth_kind="dev",
    )


def _setup_store_and_po(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    material_id: str = "MAT-0001",
    plant_id: str = "P01",
    po_qty: float = 500.0,
) -> Tuple[RelationalDataStore, PlatformService, str, str]:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_1.sqlite")
    store.load_all()
    service = PlatformService(store)
    ctx = _admin_ctx("T001", plant_id)

    rfq = service.create_rfq(
        {
            "materialId": material_id,
            "quantity": po_qty,
            "deadline": "2026-12-31",
            "plantId": plant_id,
            "quotes": [{"supplierId": "SUP-0001", "unitPrice": 585, "leadTimeDays": 5, "freight": 3.5}],
        },
        ctx,
    )
    quotes = store.quotes_by_rfq_id[rfq["id"]]
    award = service.create_award_decision(
        {
            "rfqId": rfq["id"],
            "quoteId": quotes[0]["quote_id"],
            "reason": "Phase 3.1 test award",
        },
        ctx,
    )
    po_id = award["poId"]
    approver_ctx = RequestContext(
        tenant_id="T001",
        allowed_tenants=["T001"],
        plant_id=plant_id,
        user_id="USR-ADMIN-02",
        role="Platform Administrator",
        permissions=["system.all"],
        allowed_plants=["P01", "P02"],
        auth_kind="dev",
    )
    service.approve_purchase_order(po_id, approver_ctx)
    po_line_id = store.po_lines_by_po_id[po_id][0]["po_line_id"]
    return store, service, po_id, po_line_id


def _stock_buckets(service: PlatformService, plant_id: str, material_id: str, ctx: RequestContext) -> dict:
    items = service.get_inventory_summary(plant_id, True, ctx)
    for item in items:
        if item["materialId"] == material_id:
            return item
    raise AssertionError(f"Material {material_id} not found in inventory summary for {plant_id}")


def test_grn_pass_conditional_fail_and_mixed_buckets_and_po_refs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service, po_id, po_line_id = _setup_store_and_po(
        tmp_path, monkeypatch, material_id="MAT-0002", plant_id="P01", po_qty=1000.0
    )
    ctx = _admin_ctx("T001", "P01")
    before = _stock_buckets(service, "P01", "MAT-0002", ctx)["buckets"]

    # 1. Fully passed GRN -> on_hand += 100
    r_pass = service.record_receipt(
        {"poId": po_id, "receivedQty": 100, "qcResult": "pass", "plantId": "P01"},
        ctx,
    )
    assert r_pass["poLineId"] == po_line_id
    assert r_pass["materialId"] == "MAT-0002"
    after_pass = _stock_buckets(service, "P01", "MAT-0002", ctx)["buckets"]
    assert after_pass["grossPhysicalOnHand"] == before["grossPhysicalOnHand"] + 100
    assert after_pass["qualityHeld"] == before["qualityHeld"]
    assert after_pass["damagedOrRejected"] == before["damagedOrRejected"]

    # 2. Conditional GRN -> qc_hold += 150 (on_hand unchanged)
    r_cond = service.record_receipt(
        {"poId": po_id, "receivedQty": 150, "qcResult": "conditional", "plantId": "P01"},
        ctx,
    )
    after_cond = _stock_buckets(service, "P01", "MAT-0002", ctx)["buckets"]
    assert after_cond["grossPhysicalOnHand"] == after_pass["grossPhysicalOnHand"]
    assert after_cond["qualityHeld"] == after_pass["qualityHeld"] + 150
    assert after_cond["damagedOrRejected"] == after_pass["damagedOrRejected"]

    # 3. Failed GRN -> damaged_rejected += 50 (on_hand and qc_hold unchanged)
    r_fail = service.record_receipt(
        {"poId": po_id, "receivedQty": 50, "qcResult": "fail", "plantId": "P01"},
        ctx,
    )
    after_fail = _stock_buckets(service, "P01", "MAT-0002", ctx)["buckets"]
    assert after_fail["grossPhysicalOnHand"] == after_cond["grossPhysicalOnHand"]
    assert after_fail["qualityHeld"] == after_cond["qualityHeld"]
    assert after_fail["damagedOrRejected"] == after_cond["damagedOrRejected"] + 50

    # 4. Mixed QC quantities -> split across on_hand, qc_hold, damaged_rejected
    r_mix = service.record_receipt(
        {
            "poId": po_id,
            "receivedQty": 120,
            "passedQty": 70,
            "conditionalQty": 35,
            "failedQty": 15,
            "plantId": "P01",
        },
        ctx,
    )
    assert r_mix["status"] == "partially_accepted"
    after_mix = _stock_buckets(service, "P01", "MAT-0002", ctx)["buckets"]
    assert after_mix["grossPhysicalOnHand"] == after_fail["grossPhysicalOnHand"] + 70
    assert after_mix["qualityHeld"] == after_fail["qualityHeld"] + 35
    assert after_mix["damagedOrRejected"] == after_fail["damagedOrRejected"] + 15

    # 5. Verify persisted PO line, material refs, and ledger entries
    grn_line = store.grn_lines_by_grn_id[r_mix["id"]][0]
    assert grn_line["po_line_id"] == po_line_id
    assert grn_line["po_line_id"] != "POL-NEW"
    ledger = service.get_inventory_ledger(plant_id="P01", material_id="MAT-0002", limit=10, ctx=ctx)["items"]
    mix_movs = {m["movement_type"]: m for m in ledger if m.get("reference") == r_mix["id"]}
    assert mix_movs["GRN_RECEIPT_USABLE"]["quantity"] == "70"
    assert mix_movs["GRN_RECEIPT_QUARANTINE"]["quantity"] == "35"
    assert mix_movs["GRN_RECEIPT_REJECTED"]["quantity"] == "15"
    assert all(m["material_id"] == "MAT-0002" for m in mix_movs.values())
    assert r_cond["id"] and r_fail["id"]


def test_quality_release_partial_full_overrelease_duplicate_and_reporting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service, po_id, _ = _setup_store_and_po(
        tmp_path, monkeypatch, material_id="MAT-0003", plant_id="P01", po_qty=400.0
    )
    ctx = _admin_ctx("T001", "P01")
    before = _stock_buckets(service, "P01", "MAT-0003", ctx)["buckets"]

    grn = service.record_receipt(
        {"poId": po_id, "receivedQty": 200, "qcResult": "conditional", "plantId": "P01"},
        ctx,
    )
    grn_id = grn["id"]
    after_grn = _stock_buckets(service, "P01", "MAT-0003", ctx)["buckets"]
    assert after_grn["qualityHeld"] == before["qualityHeld"] + 200
    assert after_grn["grossPhysicalOnHand"] == before["grossPhysicalOnHand"]

    # Partial release (80 of 200)
    rel_1 = service.release_quarantine(grn_id, ctx, released_qty=80)
    assert rel_1["releasedQty"] == 80
    assert rel_1["remainingHeldQty"] == 120
    assert rel_1["status"] == "partially_accepted"
    after_rel_1 = _stock_buckets(service, "P01", "MAT-0003", ctx)["buckets"]
    assert after_rel_1["qualityHeld"] == after_grn["qualityHeld"] - 80
    assert after_rel_1["grossPhysicalOnHand"] == after_grn["grossPhysicalOnHand"] + 80

    # Release exceeding remaining held (150 > 120) -> 409
    with pytest.raises(HttpError) as exc_over:
        service.release_quarantine(grn_id, ctx, released_qty=150)
    assert exc_over.value.status_code == 409
    assert exc_over.value.code == "RELEASE_EXCEEDS_HELD_QTY"

    # Full remaining release (120)
    rel_2 = service.release_quarantine(grn_id, ctx)
    assert rel_2["releasedQty"] == 120
    assert rel_2["remainingHeldQty"] == 0
    assert rel_2["status"] == "accepted"
    after_rel_2 = _stock_buckets(service, "P01", "MAT-0003", ctx)["buckets"]
    assert after_rel_2["qualityHeld"] == before["qualityHeld"]
    assert after_rel_2["grossPhysicalOnHand"] == before["grossPhysicalOnHand"] + 200

    # Duplicate release does not double-count
    dup = service.release_quarantine(grn_id, ctx)
    assert dup["alreadyReleased"] is True
    assert dup["releasedQty"] == 0
    after_dup = _stock_buckets(service, "P01", "MAT-0003", ctx)["buckets"]
    assert after_dup["grossPhysicalOnHand"] == after_rel_2["grossPhysicalOnHand"]

    # Inbound receipt reporting keeps quarantineReleased=True after QC result becomes pass
    grn_line = store.grn_lines_by_grn_id[grn_id][0]
    assert store.qc_by_grn_line_id[grn_line["grn_line_id"]]["result"] == "pass"
    receipts = service.get_inbound_receipts(plant_id="P01", limit=100, ctx=ctx)["items"]
    matching = next(item for item in receipts if item["id"] == grn_id)
    assert matching["quarantineReleased"] is True

    # Ledger recorded actual material_id MAT-0003
    ledger = service.get_inventory_ledger(plant_id="P01", material_id="MAT-0003", limit=10, ctx=ctx)["items"]
    qms_movs = [m for m in ledger if m.get("reference") == grn_id and m.get("movement_type") == "QMS_RELEASE_TO_USABLE"]
    assert len(qms_movs) == 2
    assert sum(float(m["quantity"]) for m in qms_movs) == 200.0


def test_concurrent_quality_release_releases_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service, po_id, _ = _setup_store_and_po(
        tmp_path, monkeypatch, material_id="MAT-0004", plant_id="P01", po_qty=300.0
    )
    ctx = _admin_ctx("T001", "P01")
    before = _stock_buckets(service, "P01", "MAT-0004", ctx)["buckets"]

    grn_id = service.record_receipt(
        {"poId": po_id, "receivedQty": 100, "qcResult": "conditional", "plantId": "P01"},
        ctx,
    )["id"]

    app = create_app(store=store)
    with TestClient(app) as client:
        headers = {"X-Tenant-Id": "T001", "X-Plant-Id": "P01", "X-Dev-Role": "Platform Administrator"}

        def _post_release(_idx: int):
            return client.post(f"/api/v1/inbound/receipts/{grn_id}/qms-release", headers=headers)

        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(_post_release, range(4)))

    assert all(r.status_code == 200 for r in responses)
    released_total = sum(r.json()["data"]["releasedQty"] for r in responses)
    assert released_total == 100
    after = _stock_buckets(service, "P01", "MAT-0004", ctx)["buckets"]
    assert after["grossPhysicalOnHand"] == before["grossPhysicalOnHand"] + 100
    assert after["qualityHeld"] == before["qualityHeld"]


def test_failed_transaction_rollback_and_cross_tenant_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, service, po_id, _ = _setup_store_and_po(
        tmp_path, monkeypatch, material_id="MAT-0005", plant_id="P01", po_qty=300.0
    )
    ctx = _admin_ctx("T001", "P01")
    before_stock = _stock_buckets(service, "P01", "MAT-0005", ctx)["buckets"]
    grn_count_before = len(store.get_table("goods_receipt_notes"))
    mov_count_before = len(store.get_table("inventory_movements"))

    # Simulate DB transaction failure mid-GRN -> nothing commits
    orig_run_tx = store.run_transaction

    def _failing_tx(actor, action, fn):
        def _wrapped(tx):
            fn(tx)
            raise RuntimeError("Simulated DB failure")

        return orig_run_tx(actor, action, _wrapped)

    monkeypatch.setattr(store, "run_transaction", _failing_tx)
    with pytest.raises(RuntimeError, match="Simulated DB failure"):
        service.record_receipt(
            {"poId": po_id, "receivedQty": 50, "qcResult": "pass", "plantId": "P01"},
            ctx,
        )
    monkeypatch.undo()

    after_fail_stock = _stock_buckets(service, "P01", "MAT-0005", ctx)["buckets"]
    assert after_fail_stock == before_stock
    assert len(store.get_table("goods_receipt_notes")) == grn_count_before
    assert len(store.get_table("inventory_movements")) == mov_count_before

    # Cross-tenant GRN receipt and QMS release are rejected with 403
    grn_id = service.record_receipt(
        {"poId": po_id, "receivedQty": 40, "qcResult": "conditional", "plantId": "P01"},
        ctx,
    )["id"]
    other_tenant_ctx = _admin_ctx("T999", "P01")
    with pytest.raises(HttpError) as exc_grn:
        service.record_receipt(
            {"poId": po_id, "receivedQty": 10, "qcResult": "pass", "plantId": "P01"},
            other_tenant_ctx,
        )
    assert exc_grn.value.status_code == 403

    with pytest.raises(HttpError) as exc_rel:
        service.release_quarantine(grn_id, other_tenant_ctx)
    assert exc_rel.value.status_code == 403
