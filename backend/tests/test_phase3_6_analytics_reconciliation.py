from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore, TransactionActor
from app.main import create_app
from app.middleware.context import ROLE_PERMISSION_MAP, RequestContext
from app.services.platform_service import PlatformService


def _ctx(user_id: str, role: str, *, tenant_id: str = "T36", plant_id: str = "P36") -> RequestContext:
    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=[tenant_id],
        plant_id=plant_id,
        user_id=user_id,
        role=role,
        permissions=list(ROLE_PERMISSION_MAP.get(role, [])),
        allowed_plants=[plant_id],
        auth_kind="dev",
    )


def test_phase3_6_analytics_truthfulness_reconciliation_and_rbac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_6.sqlite")
    store.load_all()
    service = PlatformService(store)
    now = service._now_str()
    actor = TransactionActor(tenant_id="T36", plant_id="P36", user_id="SEED", role="System")

    def _seed(tx):
        # Currency for T36 (USD -> 85.0 to verify table lookup, not hardcoded 84.0)
        tx.upsert(
            "currencies",
            {
                "currency_code": "USD",
                "name": "US Dollar",
                "rate_to_inr": "85.0",
                "tenant_id": "T36",
                "plant_id": "",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        # Order + item + shortage alert (total_amount 250000 -> NOT 1 * 1450000)
        ord_row = {
            "order_id": "SO-36-001",
            "customer_id": "CUS-0006",
            "customer_po_no": "PO-36-1",
            "source_document_id": "",
            "requested_date": "2026-03-01",
            "promised_date": "2026-03-01",
            "feasibility_status": "feasible",
            "total_amount": "250000",
            "currency_code": "INR",
            "status": "confirmed",
            "ship_to": "Chennai",
            "priority": "normal",
            "payment_terms": "Net 30",
            "tenant_id": "T36",
            "plant_id": "P36",
            "created_at": now,
            "updated_at": now,
        }
        itm_row = {
            "item_id": "ITM-36-001",
            "order_id": "SO-36-001",
            "product_id": "PRD-007",
            "quantity": "10",
            "unit_price": "25000",
            "uom": "PC",
            "line_status": "confirmed",
            "bom_id": "BOM-0009",
            "tenant_id": "T36",
            "plant_id": "P36",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("customer_orders", ord_row, None)
        tx.upsert("customer_order_items", itm_row, None)
        tx.upsert(
            "shortage_alerts",
            {
                "alert_id": "ALR-36-001",
                "material_id": "MAT-0001",
                "order_id": "SO-36-001",
                "shortage_date": "2026-03-01",
                "qty_short": "5",
                "alert_type": "shortage",
                "status": "open",
                "run_id": "TSK-36",
                "tenant_id": "T36",
                "plant_id": "P36",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        # LLM call ($2.0 * 85.0 = 170.0 INR)
        tx.upsert(
            "llm_calls",
            {
                "call_id": "LLM-36-001",
                "task_id": "TSK-36",
                "agent_id": "A-ORD",
                "model": "gemini",
                "input_tokens": "100",
                "output_tokens": "50",
                "cost_usd": "2.0",
                "latency_ms": "120",
                "tenant_id": "T36",
                "plant_id": "P36",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        # Inventory stock vs ledger mismatch (stock on_hand=100, ledger opening=80 -> variance +20)
        # Reservation mismatch (stock reserved=30, reservation qty=10 -> variance +20)
        tx.upsert(
            "inventory_stock",
            {
                "stock_id": "STK-36-001",
                "location_id": "LOC-36",
                "material_id": "MAT-36",
                "lot_id": "",
                "on_hand": "100",
                "allocated": "0",
                "reserved": "30",
                "damaged_rejected": "0",
                "blocked": "0",
                "qc_hold": "0",
                "in_transit": "0",
                "tenant_id": "T36",
                "plant_id": "P36",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        tx.upsert(
            "inventory_movements",
            {
                "movement_id": "MOV-36-001",
                "material_id": "MAT-36",
                "location_id": "LOC-36",
                "lot_id": "",
                "movement_type": "opening",
                "quantity": "80",
                "reference": "OPEN",
                "tenant_id": "T36",
                "plant_id": "P36",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        tx.upsert(
            "stock_reservations",
            {
                "reservation_id": "RSV-36-001",
                "order_id": "SO-36-001",
                "stock_id": "STK-36-001",
                "quantity": "10",
                "expires_at": "2026-04-01",
                "order_item_id": "ITM-36-001",
                "bom_id": "BOM-0009",
                "reservation_type": "hard",
                "tenant_id": "T36",
                "plant_id": "P36",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        # PO over-received (ordered 50, GRN received 65 -> over-received +15)
        po_row = {
            "po_id": "PO-36-001",
            "rfq_id": "",
            "supplier_id": "SUP-0001",
            "budget_id": "BUD-36-001",
            "approval_id": "",
            "total_cost": "1000",
            "currency_code": "USD",
            "status": "approved",
            "tenant_id": "T36",
            "plant_id": "P36",
            "created_at": now,
            "updated_at": now,
        }
        pol_row = {
            "po_line_id": "POL-36-001",
            "po_id": "PO-36-001",
            "material_id": "MAT-36",
            "quantity": "50",
            "unit_price": "20",
            "promised_date": "2026-03-05",
            "tenant_id": "T36",
            "plant_id": "P36",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("purchase_orders", po_row, None)
        tx.upsert("purchase_order_lines", pol_row, None)
        tx.upsert(
            "grn_lines",
            {
                "grn_line_id": "GL-36-001",
                "grn_id": "GRN-36-001",
                "po_line_id": "POL-36-001",
                "lot_id": "",
                "qty_received": "65",
                "qty_accepted": "65",
                "qty_rejected": "0",
                "tenant_id": "T36",
                "plant_id": "P36",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        # Shipment delivered without POD + over-shipped (12 vs 10)
        shp_row = {
            "shipment_id": "SHP-36-001",
            "order_id": "SO-36-001",
            "carrier_id": "CAR-001",
            "tracking_number": "TRK-36",
            "dispatch_date": "2026-03-02",
            "eta": "2026-03-04",
            "lr_number": "LR-36",
            "vehicle_no": "TN01AA0036",
            "status": "delivered",
            "tenant_id": "T36",
            "plant_id": "P36",
            "created_at": now,
            "updated_at": now,
        }
        pkg_row = {
            "package_id": "PKG-36-001",
            "shipment_id": "SHP-36-001",
            "product_id": "PRD-007",
            "quantity": "12",
            "weight": "5",
            "order_item_id": "ITM-36-001",
            "schedule_id": "",
            "tenant_id": "T36",
            "plant_id": "P36",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("shipments", shp_row, None)
        tx.upsert("shipment_packages", pkg_row, None)
        # Unadjusted cycle count & budget balance mismatch
        tx.upsert(
            "cycle_counts",
            {
                "count_id": "CNT-36-001",
                "material_id": "MAT-36",
                "location_id": "LOC-36",
                "lot_id": "",
                "system_qty": "100",
                "counted_qty": "95",
                "variance_qty": "-5",
                "adjustment_movement_id": "",
                "counted_by": "USR-007",
                "count_date": now,
                "tenant_id": "T36",
                "plant_id": "P36",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        tx.upsert(
            "financial_budgets",
            {
                "budget_id": "BUD-36-001",
                "department": "Procurement",
                "period": "FY26Q4",
                "amount": "1000",
                "spent": "400",
                "balance": "500",
                "tenant_id": "T36",
                "plant_id": "P36",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )

        def _after():
            store.orders_by_id["SO-36-001"] = ord_row
            store.push_group(store.order_items_by_order_id, "SO-36-001", itm_row)
            store.po_by_id["PO-36-001"] = po_row
            store.push_group(store.po_lines_by_po_id, "PO-36-001", pol_row)
            store.shipments_by_id["SHP-36-001"] = shp_row
            store.push_group(store.shipments_by_order_id, "SO-36-001", shp_row)
            store.push_group(store.packages_by_shipment_id, "SHP-36-001", pkg_row)

        tx.on_after_commit(_after)

    store.run_transaction(actor, "SEED_PHASE3_6", _seed)

    scm_ctx = _ctx("USR-001", "Supply Chain Manager", tenant_id="T36", plant_id="P36")

    # 1. Dashboard zero-data truthfulness (no hardcoded 98.4 / 82 / 64)
    dash = service.get_dashboard("P36", scm_ctx)
    assert dash["kpis"]["onTimeDeliveryPct"] is None  # no proof of delivery, so nothing to measure
    assert dash["plantCapacity"] == []

    # 2. Analytics overview uses real shortage exposure, currency table, and Phase 3.5 logistics states
    overview = service.get_analytics_overview("P36", scm_ctx)
    assert overview["inventory"]["openShortages"] == 1
    assert overview["inventory"]["estimatedRiskInr"] == 250000.0
    assert overview["agents"]["totalCostInr"] == 170.0
    assert overview["procurement"]["totalPoValueInr"] == 85000.0
    assert overview["logistics"]["delivered"] == 1
    assert overview["logistics"]["podsPending"] == 1
    assert overview["cycleCounts"]["unadjustedVarianceCount"] == 1

    # 3. Reconciliation detects all cross-domain discrepancies without mutating state
    rec = service.get_reconciliation_report("P36", scm_ctx)
    assert rec["healthy"] is False
    assert rec["summary"]["inventoryLedgerVariances"] == 1
    assert rec["inventoryLedger"]["variances"][0]["varianceQty"] == 20.0
    assert rec["summary"]["reservationMismatches"] == 1
    assert rec["reservations"]["mismatches"][0]["varianceQty"] == 20.0
    assert rec["summary"]["poOverReceivedLines"] == 1
    assert rec["inboundPoGrn"]["overReceived"][0]["varianceQty"] == 15.0
    assert rec["summary"]["orderOverShippedItems"] == 1
    assert rec["outboundOrderShipment"]["overShipped"][0]["varianceQty"] == 2.0
    assert rec["outboundOrderShipment"]["deliveredWithoutVerifiedPod"] == ["SHP-36-001"]
    assert rec["summary"]["unadjustedCycleCounts"] == 1
    assert rec["summary"]["budgetBalanceMismatches"] == 1

    # Verify read-only guarantee: stock and order untouched
    live_stk = store.get_live_row("inventory_stock", "STK-36-001")
    assert live_stk is not None and live_stk["on_hand"] == "100"
    assert store.orders_by_id["SO-36-001"]["status"] == "confirmed"

    # 4. API route & RBAC check
    app = create_app(store)
    with TestClient(app) as client:
        r_forbidden = client.get(
            "/api/v1/analytics/reconciliation?plant_id=P01",
            headers={"X-Dev-Role": "Order Manager", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
        )
        assert r_forbidden.status_code == 403

        r_ok = client.get(
            "/api/v1/analytics/reconciliation?plant_id=P01",
            headers={"X-Dev-Role": "Supply Chain Manager", "X-Tenant-Id": "T001", "X-Plant-Id": "P01"},
        )
        assert r_ok.status_code == 200
        assert "summary" in r_ok.json()["data"]


def test_phase3_6_remediation_edge_cases_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = RelationalDataStore(db_path=tmp_path / "phase3_6_remed.sqlite")
    store.load_all()
    service = PlatformService(store)
    now = service._now_str()
    actor = TransactionActor(tenant_id="T36R", plant_id="P36A", user_id="SEED", role="System")

    def _seed(tx):
        # 1. QMS release + GRN + Transfer lifecycle in T36R (P36A -> P36B)
        # P36A: opening 100, transfer_out 40, transfer_cancel_return 10 -> physical = 70
        # Also GRN receipt 20 (10 usable, 6 quarantine, 4 rejected), then QMS release 6 -> physical = 90
        tx.upsert(
            "inventory_stock",
            {
                "stock_id": "STK-36R-A",
                "location_id": "LOC-A",
                "material_id": "MAT-R1",
                "lot_id": "",
                "on_hand": "86",
                "allocated": "0",
                "reserved": "10",
                "damaged_rejected": "4",
                "blocked": "0",
                "qc_hold": "0",
                "in_transit": "0",
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        for mid, mtype, qty, loc, plant, ref in (
            ("MOV-36R-1", "opening", "100", "LOC-A", "P36A", "OPEN"),
            ("MOV-36R-2", "transfer_out", "40", "LOC-A", "P36A", "TR-36R-1"),
            ("MOV-36R-3", "transfer_cancel_return", "10", "LOC-A", "P36A", "TR-36R-2"),
            ("MOV-36R-4", "GRN_RECEIPT_USABLE", "10", "LOC-A", "P36A", "GRN-36R-1"),
            ("MOV-36R-5", "GRN_RECEIPT_QUARANTINE", "6", "LOC-A", "P36A", "GRN-36R-1"),
            ("MOV-36R-6", "GRN_RECEIPT_REJECTED", "4", "LOC-A", "P36A", "GRN-36R-1"),
            ("MOV-36R-7", "QMS_RELEASE_TO_USABLE", "6", "LOC-A", "P36A", "GRN-36R-1"),
        ):
            tx.upsert(
                "inventory_movements",
                {
                    "movement_id": mid,
                    "material_id": "MAT-R1",
                    "location_id": loc,
                    "lot_id": "",
                    "movement_type": mtype,
                    "quantity": qty,
                    "reference": ref,
                    "tenant_id": "T36R",
                    "plant_id": plant,
                    "created_at": now,
                    "updated_at": now,
                },
                None,
            )

        # Cancelled & released hard reservations excluded from STK-36R-A (active=10 matches reserved=10)
        # Soft reservation (40) is tracked separately and must not create a hard-reservation mismatch
        for rid, rqty, rst, rtype in (
            ("RSV-36R-1", "10", "active", "hard"),
            ("RSV-36R-2", "25", "cancelled", "hard"),
            ("RSV-36R-3", "15", "released", "hard"),
            ("RSV-36R-SOFT", "40", "active", "soft"),
        ):
            tx.upsert(
                "stock_reservations",
                {
                    "reservation_id": rid,
                    "order_id": "SO-36R-1",
                    "stock_id": "STK-36R-A",
                    "quantity": rqty,
                    "expires_at": "2026-04-01",
                    "order_item_id": "ITM-36R-1",
                    "bom_id": "BOM-0009",
                    "reservation_type": rtype,
                    "status": rst,
                    "tenant_id": "T36R",
                    "plant_id": "P36A",
                    "created_at": now,
                    "updated_at": now,
                },
                None,
            )

        # P36B recipient: transfer_in 25 + transfer_damaged 5 + remaining in_transit 10 (from TR-36R-1 qty 40)
        # Plus TR-36R-2 cancelled with transfer_cancel_out 10 (must NOT inflate P36B physical stock!)
        tx.upsert(
            "inventory_stock",
            {
                "stock_id": "STK-36R-B",
                "location_id": "LOC-B",
                "material_id": "MAT-R1",
                "lot_id": "",
                "on_hand": "25",
                "allocated": "0",
                "reserved": "0",
                "damaged_rejected": "5",
                "blocked": "0",
                "qc_hold": "0",
                "in_transit": "10",
                "tenant_id": "T36R",
                "plant_id": "P36B",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        for mid, mtype, qty, ref in (
            ("MOV-36R-8", "transfer_in", "25", "TR-36R-1"),
            ("MOV-36R-9", "transfer_damaged", "5", "TR-36R-1"),
            ("MOV-36R-10", "transfer_cancel_out", "10", "TR-36R-2"),
        ):
            tx.upsert(
                "inventory_movements",
                {
                    "movement_id": mid,
                    "material_id": "MAT-R1",
                    "location_id": "LOC-B",
                    "lot_id": "",
                    "movement_type": mtype,
                    "quantity": qty,
                    "reference": ref,
                    "tenant_id": "T36R",
                    "plant_id": "P36B",
                    "created_at": now,
                    "updated_at": now,
                },
                None,
            )
        tx.upsert(
            "transfer_proposals",
            {
                "transfer_id": "TR-36R-1",
                "from_plant": "P36A",
                "to_plant": "P36B",
                "material_id": "MAT-R1",
                "quantity": "40",
                "status": "partially_received",
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        tx.upsert(
            "transfer_proposals",
            {
                "transfer_id": "TR-36R-2",
                "from_plant": "P36A",
                "to_plant": "P36B",
                "material_id": "MAT-R1",
                "quantity": "10",
                "status": "cancelled",
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )

        # Unsupported movement type at LOC-UNSUP in P36A -> must report unverifiable
        tx.upsert(
            "inventory_movements",
            {
                "movement_id": "MOV-36R-11",
                "material_id": "MAT-UNSUP",
                "location_id": "LOC-UNSUP",
                "lot_id": "",
                "movement_type": "legacy_mystery_type",
                "quantity": "15",
                "reference": "LEG-1",
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )

        # Multiple GRNs on PO-36R-1 (ordered 100): GRN1 recv 60 (acc 40, rej 5, quar 15), GRN2 recv 40 (acc 30, rej 0, quar 10)
        po_row = {
            "po_id": "PO-36R-1",
            "rfq_id": "",
            "supplier_id": "SUP-0001",
            "budget_id": "",
            "approval_id": "",
            "total_cost": "10000",
            "currency_code": "INR",
            "status": "approved",
            "tenant_id": "T36R",
            "plant_id": "P36A",
            "created_at": now,
            "updated_at": now,
        }
        pol_row = {
            "po_line_id": "POL-36R-1",
            "po_id": "PO-36R-1",
            "material_id": "MAT-R1",
            "quantity": "100",
            "unit_price": "100",
            "promised_date": "2026-03-10",
            "tenant_id": "T36R",
            "plant_id": "P36A",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("purchase_orders", po_row, None)
        tx.upsert("purchase_order_lines", pol_row, None)
        tx.upsert(
            "grn_lines",
            {
                "grn_line_id": "GL-36R-1",
                "grn_id": "GRN-36R-1",
                "po_line_id": "POL-36R-1",
                "lot_id": "",
                "qty_received": "60",
                "qty_accepted": "40",
                "qty_rejected": "5",
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        tx.upsert(
            "grn_lines",
            {
                "grn_line_id": "GL-36R-2",
                "grn_id": "GRN-36R-2",
                "po_line_id": "POL-36R-1",
                "lot_id": "",
                "qty_received": "40",
                "qty_accepted": "30",
                "qty_rejected": "0",
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )

        # Order SO-36R-1 (ordered 100): SHP-1 delivered+verified (40), SHP-2 in_transit+GPS arrived (30),
        # SHP-3 pod_disputed (10), SHP-4 cancelled (50, excluded!) -> shipped=80 (under-shipped 20, partial delivery 40)
        ord_row = {
            "order_id": "SO-36R-1",
            "customer_id": "CUS-0006",
            "customer_po_no": "PO-36R-1",
            "source_document_id": "",
            "requested_date": "2026-03-10",
            "promised_date": "2026-03-10",
            "feasibility_status": "feasible",
            "total_amount": "100000",
            "currency_code": "INR",
            "status": "confirmed",
            "ship_to": "Chennai",
            "priority": "normal",
            "payment_terms": "Net 30",
            "tenant_id": "T36R",
            "plant_id": "P36A",
            "created_at": now,
            "updated_at": now,
        }
        itm_row = {
            "item_id": "ITM-36R-1",
            "order_id": "SO-36R-1",
            "product_id": "PRD-007",
            "quantity": "100",
            "unit_price": "1000",
            "uom": "PC",
            "line_status": "confirmed",
            "bom_id": "BOM-0009",
            "tenant_id": "T36R",
            "plant_id": "P36A",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("customer_orders", ord_row, None)
        tx.upsert("customer_order_items", itm_row, None)

        shps = [
            ("SHP-36R-1", "delivered", "40"),
            ("SHP-36R-2", "in_transit", "30"),
            ("SHP-36R-3", "pod_disputed", "10"),
            ("SHP-36R-4", "cancelled", "50"),
        ]
        shp_rows = []
        pkg_rows = []
        for idx, (sid, st, q) in enumerate(shps, start=1):
            sr = {
                "shipment_id": sid,
                "order_id": "SO-36R-1",
                "carrier_id": "CAR-001",
                "tracking_number": f"T-{idx}",
                "dispatch_date": "2026-03-02",
                "eta": "2026-03-04",
                "lr_number": f"LR-{idx}",
                "vehicle_no": "TN01AA0001",
                "status": st,
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            }
            pr = {
                "package_id": f"PKG-36R-{idx}",
                "shipment_id": sid,
                "product_id": "PRD-007",
                "quantity": q,
                "weight": "10",
                "order_item_id": "ITM-36R-1",
                "schedule_id": "",
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("shipments", sr, None)
            tx.upsert("shipment_packages", pr, None)
            shp_rows.append(sr)
            pkg_rows.append(pr)

        # GPS arrival on SHP-36R-2 must NOT count as delivery
        tx.upsert(
            "tracking_events",
            {
                "event_id": "TRK-36R-GPS",
                "shipment_id": "SHP-36R-2",
                "location": "Customer Gate",
                "status": "arrived",
                "event_time": now,
                "source": "gps",
                "provider": "FleetGPS",
                "received_at": now,
                "dedupe_key": "gps-36r-2",
                "eta_type": "actual",
                "tenant_id": "T36R",
                "plant_id": "P36A",
                "created_at": now,
                "updated_at": now,
            },
            None,
        )
        pod_ok = {
            "pod_id": "POD-36R-1",
            "shipment_id": "SHP-36R-1",
            "document_id": "DOC-1",
            "delivered_at": now,
            "signed_by": "Receiver",
            "receiver_designation": "Lead",
            "receiver_organisation": "Org",
            "discrepancy_status": "none",
            "tenant_id": "T36R",
            "plant_id": "P36A",
            "created_at": now,
            "updated_at": now,
        }
        pod_disp = {
            "pod_id": "POD-36R-3",
            "shipment_id": "SHP-36R-3",
            "document_id": "DOC-3",
            "delivered_at": now,
            "signed_by": "Receiver",
            "receiver_designation": "Lead",
            "receiver_organisation": "Org",
            "discrepancy_status": "damaged",
            "tenant_id": "T36R",
            "plant_id": "P36A",
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("proof_of_delivery", pod_ok, None)
        tx.upsert("proof_of_delivery", pod_disp, None)

        def _after():
            store.orders_by_id["SO-36R-1"] = ord_row
            store.push_group(store.order_items_by_order_id, "SO-36R-1", itm_row)
            store.po_by_id["PO-36R-1"] = po_row
            store.push_group(store.po_lines_by_po_id, "PO-36R-1", pol_row)
            for sr, pr in zip(shp_rows, pkg_rows):
                store.shipments_by_id[sr["shipment_id"]] = sr
                store.push_group(store.shipments_by_order_id, "SO-36R-1", sr)
                store.push_group(store.packages_by_shipment_id, sr["shipment_id"], pr)
            store.pod_by_id["POD-36R-1"] = pod_ok
            store.pod_by_shipment_id["SHP-36R-1"] = pod_ok
            store.pod_by_id["POD-36R-3"] = pod_disp
            store.pod_by_shipment_id["SHP-36R-3"] = pod_disp

        tx.on_after_commit(_after)

    store.run_transaction(actor, "SEED_PHASE3_6_REMED", _seed)

    ctx_all = RequestContext(
        tenant_id="T36R",
        allowed_tenants=["T36R"],
        plant_id=None,
        user_id="USR-001",
        role="Supply Chain Manager",
        permissions=list(ROLE_PERMISSION_MAP["Supply Chain Manager"]),
        allowed_plants=["P36A", "P36B"],
        auth_kind="dev",
    )

    # 1. Analytics: cancelled SHP-36R-4 excluded from podsPending (only SHP-36R-2 is pending POD)
    ov = service.get_analytics_overview("P36A", ctx_all)
    assert ov["logistics"]["cancelled"] == 1
    assert ov["logistics"]["podsVerified"] == 1
    assert ov["logistics"]["podsDisputed"] == 1
    assert ov["logistics"]["podsPending"] == 1

    # 2. Reconciliation across T36R
    rec = service.get_reconciliation_report(None, ctx_all)
    # P36A (physical=90) and P36B (physical=30) both reconcile cleanly; LOC-UNSUP is unverifiable
    assert rec["inventoryLedger"]["reconciledCount"] == 2
    assert rec["inventoryLedger"]["varianceCount"] == 0
    assert rec["inventoryLedger"]["unverifiableCount"] == 1
    assert rec["inventoryLedger"]["unverifiable"][0]["status"] == "unverifiable"
    assert rec["healthy"] is False  # unverifiable must never be marked healthy

    # In-transit reconciliation: P36B in_transit=10 matches TR-36R-1 (40 - 30 = 10)
    assert rec["inTransit"]["reconciledCount"] == 2
    assert rec["inTransit"]["varianceCount"] == 0
    assert rec["inTransit"]["totalStockInTransitQty"] == 10.0
    assert rec["inTransit"]["totalExpectedTransferInTransitQty"] == 10.0

    # Cancelled/released hard reservations excluded, soft reservation separated -> 0 mismatches
    assert rec["reservations"]["mismatchCount"] == 0
    assert rec["reservations"]["totalHardReservedQty"] == 10.0
    assert rec["reservations"]["totalSoftReservedQty"] == 40.0
    assert rec["reservations"]["softReservationCount"] == 1

    # PO vs GRN: multiple GRNs summed; received=100, accepted=70, rejected=5, quarantined=25
    totals = rec["inboundPoGrn"]["totals"]
    assert totals["orderedQty"] == 100.0
    assert totals["receivedQty"] == 100.0
    assert totals["acceptedQty"] == 70.0
    assert totals["rejectedQty"] == 5.0
    assert totals["quarantinedQty"] == 25.0
    assert rec["inboundPoGrn"]["fullyReceivedLines"] == 1
    assert rec["inboundPoGrn"]["fullyAcceptedLines"] == 0

    # Order vs Shipment vs POD: under-shipped 20, partial delivery (40 delivered of 100), cancelled=1, disputed=1
    out = rec["outboundOrderShipment"]
    assert out["cancelledShipmentsCount"] == 1
    assert out["underShippedCount"] == 1
    assert out["underShipped"][0]["shippedQty"] == 80.0
    assert out["underShipped"][0]["deliveredQty"] == 40.0
    assert out["underShipped"][0]["shortQty"] == 20.0
    assert out["partiallyShippedItemsCount"] == 1
    assert out["partialDeliveriesCount"] == 1
    assert out["disputedPodsCount"] == 1
    assert out["deliveredWithoutVerifiedPod"] == []

    # 3. Plant isolation: P36B only sees P36B stock (no P36A order/PO/unverifiable)
    rec_b = service.get_reconciliation_report("P36B", ctx_all)
    assert rec_b["healthy"] is True
    assert rec_b["inventoryLedger"]["reconciledCount"] == 1
    assert rec_b["inboundPoGrn"]["totalPoLines"] == 0

    # 4. Cross-tenant isolation: T001 never sees T36R records
    ctx_t001 = _ctx("USR-001", "Supply Chain Manager", tenant_id="T001", plant_id="P01")
    rec_t001 = service.get_reconciliation_report("P01", ctx_t001)
    assert all(v.get("materialId") != "MAT-UNSUP" for v in rec_t001["inventoryLedger"]["unverifiable"])

    # 5. Read-only preservation
    assert store.get_live_row("inventory_stock", "STK-36R-A")["on_hand"] == "86"
    assert store.get_live_row("inventory_stock", "STK-36R-B")["in_transit"] == "10"
