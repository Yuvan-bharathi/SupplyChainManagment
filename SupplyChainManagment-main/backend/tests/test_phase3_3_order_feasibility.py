from __future__ import annotations

from pathlib import Path

import pytest

from app.data.data_store import RelationalDataStore, TransactionActor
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


def _setup_feasible_bom_stock(
    store: RelationalDataStore,
    service: PlatformService,
    bom_id: str,
    plant_id: str,
    qty_per_mat: float,
    ctx: RequestContext,
) -> None:
    actor = TransactionActor(
        tenant_id=ctx.tenant_id,
        plant_id=plant_id,
        user_id=ctx.user_id,
        role=ctx.role,
    )
    items = service.get_inventory_summary(plant_id, True, ctx)
    net_by_mat = {i["materialId"]: float(i["currentNetAvailable"]) for i in items}
    needed_mats = [bi["material_id"] for bi in store.bom_items_by_bom_id.get(bom_id, [])]

    def _tx(tx):
        for mat_id in needed_mats:
            cur_net = net_by_mat.get(mat_id, 0.0)
            if cur_net >= qty_per_mat:
                continue
            extra = (qty_per_mat - cur_net) + 50.0
            row = next(
                (
                    r for r in store.get_table("inventory_stock")
                    if r.get("tenant_id") == ctx.tenant_id
                    and r.get("plant_id") == plant_id
                    and r.get("material_id") == mat_id
                ),
                None,
            )
            if row:
                new_oh = float(row.get("on_hand") or 0) + extra
                tx.upsert("inventory_stock", {**row, "on_hand": str(new_oh)}, row)
            else:
                tx.upsert(
                    "inventory_stock",
                    {
                        "stock_id": f"STK-F-{plant_id}-{mat_id}",
                        "location_id": f"LOC-{plant_id}-MAIN",
                        "material_id": mat_id,
                        "lot_id": "",
                        "on_hand": str(qty_per_mat + 500.0),
                        "allocated": "0",
                        "reserved": "0",
                        "damaged_rejected": "0",
                        "blocked": "0",
                        "qc_hold": "0",
                        "in_transit": "0",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": "2026-12-02 00:00:00",
                        "updated_at": "2026-12-02 00:00:00",
                    },
                    None,
                )

    store.run_transaction(actor, "SEED_FEASIBLE_BOM_STOCK", _tx)


def test_active_bom_selection_scrap_explosion_and_shortage_prevents_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_3_bom.sqlite")
    store.load_all()
    service = PlatformService(store)
    ctx = _admin_ctx("T001", "P01")

    # 1. create_order selects active BOM-0002 (v1.0), NOT inactive BOM-0001 (v0.9)
    ord_res = service.create_order(
        {
            "customerPoNo": "PO-BOM-ACTIVE",
            "productId": "PRD-001",
            "quantity": 100,
            "requestedDate": "2026-12-20",
            "plantId": "P01",
        },
        ctx,
    )
    detail = service.get_order_detail(ord_res["id"], None, ctx)
    assert detail["items"][0]["bomId"] == "BOM-0002"
    assert detail["items"][0]["bomItems"][0]["scrapFactor"] > 0

    # 2. evaluate_order_feasibility applies scrap_factor
    eval_res = service.evaluate_order_feasibility(ord_res["id"], ctx)
    mat1_check = next(m for m in eval_res["materials"] if m["materialId"] == "MAT-0001")
    assert mat1_check["requiredQty"] == pytest.approx(100 * 1.0 * (1.0 + 0.0192), rel=1e-4)

    # 3. validate_order on short order persists shortages & does NOT confirm
    alr_before = len(store.get_table("shortage_alerts"))
    rsv_before = len(store.get_table("stock_reservations"))
    validated = service.validate_order(ord_res["id"], ctx)
    assert validated["feasibilityStatus"] == "shortage"
    assert validated["status"] == "received"
    assert len(store.get_table("shortage_alerts")) > alr_before
    assert len(store.get_table("stock_reservations")) == rsv_before
    assert len(validated["feasibilityPlans"]) >= 1
    assert len(validated["promiseChecks"]) >= 1
    assert validated["promiseChecks"][-1]["stockOk"] is False

    # 4. Product with no active date-valid BOM is rejected
    with pytest.raises(HttpError) as e_bom:
        service.create_order(
            {
                "customerPoNo": "PO-NO-BOM",
                "productId": "PRD-001",
                "quantity": 10,
                "requestedDate": "2024-01-01",
                "plantId": "P01",
            },
            ctx,
        )
    assert e_bom.value.status_code == 409
    assert e_bom.value.code == "NO_ACTIVE_BOM"


def test_feasible_order_reserves_stock_and_overlap_not_double_deducted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_3_feas.sqlite")
    store.load_all()
    service = PlatformService(store)
    ctx = _admin_ctx("T001", "P01")

    _setup_feasible_bom_stock(store, service, "BOM-0002", "P01", 200.0, ctx)

    ord_res = service.create_order(
        {
            "customerPoNo": "PO-FEAS-1",
            "productId": "PRD-001",
            "quantity": 50,
            "requestedDate": "2026-12-25",
            "plantId": "P01",
        },
        ctx,
    )
    rsv_before = len(store.get_table("stock_reservations"))
    validated = service.validate_order(ord_res["id"], ctx)
    assert validated["feasibilityStatus"] == "feasible"
    assert validated["status"] == "confirmed"
    assert validated["promisedDate"] == "2026-12-25"
    assert len(store.get_table("stock_reservations")) > rsv_before

    # Overlapping hard reservation check:
    # Seed a stock row with allocated=100, reserved=100, and a hard reservation of 60 -> overlap=60
    actor = TransactionActor(tenant_id="T001", plant_id="P01", user_id="USR-ADMIN-01", role="Platform Administrator")

    def _seed_overlap(tx):
        tx.upsert(
            "inventory_stock",
            {
                "stock_id": "STK-OVLP-1",
                "location_id": "LOC-P01-OVLP",
                "material_id": "MAT-OVLP-TEST",
                "lot_id": "",
                "on_hand": "200",
                "allocated": "100",
                "reserved": "100",
                "damaged_rejected": "0",
                "blocked": "0",
                "qc_hold": "0",
                "in_transit": "0",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": "2026-12-02 00:00:00",
                "updated_at": "2026-12-02 00:00:00",
            },
            None,
        )
        tx.upsert(
            "stock_reservations",
            {
                "reservation_id": "RSV-OVLP-1",
                "order_id": "SO-OTHER",
                "stock_id": "STK-OVLP-1",
                "quantity": "60",
                "expires_at": "2099-12-31 23:59:00",
                "order_item_id": "",
                "bom_id": "",
                "reservation_type": "hard",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": "2026-12-02 00:00:00",
                "updated_at": "2026-12-02 00:00:00",
            },
            None,
        )

    store.run_transaction(actor, "SEED_OVERLAP", _seed_overlap)
    avail = service._material_availability_with_overlap("T001", "P01", "MAT-OVLP-TEST")
    # 200 - (100 + 100 - 60) = 60
    assert avail["netAvailable"] == pytest.approx(60.0)


def test_inbound_supply_eta_and_readonly_capacity_constraint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_3_cap.sqlite")
    store.load_all()
    service = PlatformService(store)
    ctx = _admin_ctx("T001", "P01")

    # Make all BOM-0002 materials feasible except MAT-0019 (leave MAT-0019 short, cover via open PO)
    _setup_feasible_bom_stock(store, service, "BOM-0002", "P01", 200.0, ctx)
    actor = TransactionActor(tenant_id="T001", plant_id="P01", user_id="USR-ADMIN-01", role="Platform Administrator")

    # Zero out MAT-0019 net stock and add an approved PO + ASN arriving on time
    def _setup_inbound_and_cap(tx):
        for r in store.get_table("inventory_stock"):
            if r.get("tenant_id") == "T001" and r.get("plant_id") == "P01" and r.get("material_id") == "MAT-0019":
                tx.upsert("inventory_stock", {**r, "on_hand": "0"}, r)
        po_row = {
            "po_id": "PO-INB-3301",
            "rfq_id": "RFQ-000001",
            "supplier_id": "SUP-0001",
            "budget_id": "BUD-0001",
            "approval_id": "APR-000001",
            "total_cost": "10000",
            "currency_code": "INR",
            "status": "approved",
            "tenant_id": "T001",
            "plant_id": "P01",
            "created_at": "2026-12-01 00:00:00",
            "updated_at": "2026-12-01 00:00:00",
        }
        pol_row = {
            "po_line_id": "POL-INB-3301",
            "po_id": "PO-INB-3301",
            "material_id": "MAT-0019",
            "quantity": "500",
            "unit_price": "20",
            "promised_date": "2026-12-18",
            "tenant_id": "T001",
            "plant_id": "P01",
            "created_at": "2026-12-01 00:00:00",
            "updated_at": "2026-12-01 00:00:00",
        }
        tx.upsert("purchase_orders", po_row, None)
        tx.upsert("purchase_order_lines", pol_row, None)
        tx.on_after_commit(
            lambda: (
                store.po_by_id.__setitem__("PO-INB-3301", po_row),
                store.push_group(store.po_lines_by_po_id, "PO-INB-3301", pol_row),
            )
        )

    store.run_transaction(actor, "SETUP_INBOUND", _setup_inbound_and_cap)

    ord_inb = service.create_order(
        {
            "customerPoNo": "PO-INB-ORD",
            "productId": "PRD-001",
            "quantity": 50,
            "requestedDate": "2026-12-20",
            "plantId": "P01",
        },
        ctx,
    )
    eval_inb = service.evaluate_order_feasibility(ord_inb["id"], ctx)
    assert eval_inb["stockOk"] is True
    mat19 = next(m for m in eval_inb["materials"] if m["materialId"] == "MAT-0019")
    assert mat19["inboundOnTimeQty"] > 0
    assert mat19["shortageQty"] == 0

    # Read-only capacity constraint test: exhaust capacity_calendar up to 2026-12-20
    cal_before = [dict(c) for c in store.get_table("capacity_calendar")]

    def _exhaust_cap(tx):
        for c in store.get_table("capacity_calendar"):
            if c.get("tenant_id") == "T001" and c.get("plant_id") == "P01" and (c.get("cal_date") or "") <= "2026-12-20":
                tx.upsert("capacity_calendar", {**c, "planned_units": c.get("available_units", "0")}, c)

    store.run_transaction(actor, "EXHAUST_CAP", _exhaust_cap)
    cal_snap = [dict(c) for c in store.get_table("capacity_calendar")]
    pwo_snap = [dict(p) for p in store.get_table("production_work_orders")]

    val_cap = service.validate_order(ord_inb["id"], ctx)
    assert val_cap["feasibilityStatus"] == "constrained"
    assert val_cap["status"] == "received"
    assert val_cap["promiseChecks"][-1]["capacityOk"] is False
    # Production schedules & calendar must remain strictly read-only during validate_order
    assert store.get_table("capacity_calendar") == cal_snap
    assert store.get_table("production_work_orders") == pwo_snap
    assert len(cal_before) == len(cal_snap)

    # Cross-tenant isolation
    with pytest.raises(HttpError) as e_ten:
        service.validate_order(ord_inb["id"], _admin_ctx("T999", "P01"))
    assert e_ten.value.status_code == 403
