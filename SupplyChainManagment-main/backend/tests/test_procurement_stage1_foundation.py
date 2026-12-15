from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict

from fastapi.testclient import TestClient

from app.data.data_store import RelationalDataStore
from app.main import create_app


def _headers(
    *,
    user_id: str = "USR-003",
    role: str = "Buyer / Procurement User",
    tenant_id: str = "T001",
    plant_id: str = "P01",
    idem_key: str | None = None,
) -> Dict[str, str]:
    h = {
        "X-Tenant-Id": tenant_id,
        "X-Plant-Id": plant_id,
        "X-Dev-User-Id": user_id,
        "X-Dev-Role": role,
    }
    if idem_key:
        h["Idempotency-Key"] = idem_key
    return h


def _isolated_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, Path, RelationalDataStore]:
    db_file = tmp_path / "stage1_proc.sqlite"
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_file))
    store = RelationalDataStore(db_path=db_file)
    store.load_all()
    app = create_app(store=store)
    return TestClient(app), db_file, store


def test_rfq_persistence_across_restart_and_no_fabricated_quotes(tmp_path: Path, monkeypatch) -> None:
    client, db_file, _ = _isolated_client(tmp_path, monkeypatch)
    with client:
        # Omit quotes -> must NOT fabricate fake supplier quotes.
        res = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="rfq-persist-001"),
            json={"materialId": "MAT-0002", "quantity": 275, "deadline": "2026-12-30"},
        )
        assert res.status_code == 201
        created = res.json()["data"]
        assert created["materialId"] == "MAT-0002"
        assert created["targetQuantity"] == 275
        assert created["quotesCount"] == 0

    # Reinitialize store + app from the same SQLite DB (simulating backend restart).
    store_restarted = RelationalDataStore(db_path=db_file)
    store_restarted.load_all()
    with TestClient(create_app(store=store_restarted)) as restarted_client:
        listing = restarted_client.get(
            "/api/v1/procurement/rfqs?plant_id=P01&limit=10",
            headers=_headers(),
        )
        assert listing.status_code == 200
        items = listing.json()["data"]["items"]
        match = next(r for r in items if r["id"] == created["id"])
        assert match["materialId"] == "MAT-0002"
        assert match["targetQuantity"] == 275
        assert match["quotes"] == []
        assert len(match["lines"]) == 1
        assert match["lines"][0]["materialId"] == "MAT-0002"
        assert match["lines"][0]["quantity"] == 275


def test_multiline_rfq_and_exact_award_calculation(tmp_path: Path, monkeypatch) -> None:
    client, _, store = _isolated_client(tmp_path, monkeypatch)
    with client:
        rfq_res = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="rfq-multiline-001"),
            json={
                "deadline": "2026-12-31",
                "lines": [
                    {"materialId": "MAT-0001", "quantity": 250},
                    {"materialId": "MAT-0002", "quantity": 150},
                ],
                "quotes": [
                    {"supplierId": "SUP-0001", "unitPrice": 120.0, "freight": 5.0, "dutyTax": 2.5, "leadTimeDays": 4}
                ],
            },
        )
        assert rfq_res.status_code == 201
        rfq_data = rfq_res.json()["data"]
        assert rfq_data["targetQuantity"] == 400
        assert len(rfq_data["lines"]) == 2

        rfq_list = client.get("/api/v1/procurement/rfqs?plant_id=P01&limit=10", headers=_headers()).json()["data"]["items"]
        rfq_item = next(r for r in rfq_list if r["id"] == rfq_data["id"])
        quote_id = rfq_item["quotes"][0]["quoteId"]

        awd_res = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(idem_key="awd-multiline-001"),
            json={"rfqId": rfq_data["id"], "quoteId": quote_id, "reason": "Best landed cost"},
        )
        assert awd_res.status_code == 201
        awd_data = awd_res.json()["data"]
        # unit landed cost = 120 + 5 + 2.5 = 127.5; total qty = 250 + 150 = 400 -> 51000.0 (not * 1000.0)
        assert awd_data["awardedQuantity"] == 400.0
        assert awd_data["totalCost"] == 51000.0
        assert awd_data["lineCount"] == 2
        po_lines = store.po_lines_by_po_id.get(awd_data["poId"], [])
        assert len(po_lines) == 2
        assert {l["material_id"]: float(l["quantity"]) for l in po_lines} == {"MAT-0001": 250.0, "MAT-0002": 150.0}


def test_invalid_quote_and_quantity_validation(tmp_path: Path, monkeypatch) -> None:
    client, _, _ = _isolated_client(tmp_path, monkeypatch)
    with client:
        bad_qty = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(),
            json={"materialId": "MAT-0001", "quantity": -10, "deadline": "2026-12-30"},
        )
        assert bad_qty.status_code == 400

        bad_quote = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(),
            json={
                "materialId": "MAT-0001",
                "quantity": 100,
                "deadline": "2026-12-30",
                "quotes": [{"supplierId": "SUP-0001", "unitPrice": 0, "freight": -1}],
            },
        )
        assert bad_quote.status_code == 400

        valid_rfq = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(),
            json={
                "materialId": "MAT-0001",
                "quantity": 100,
                "deadline": "2026-12-30",
                "quotes": [{"supplierId": "SUP-0001", "unitPrice": 50.0, "freight": 0.0}],
            },
        ).json()["data"]
        rfq_item = next(
            r
            for r in client.get("/api/v1/procurement/rfqs?plant_id=P01&limit=10", headers=_headers()).json()["data"]["items"]
            if r["id"] == valid_rfq["id"]
        )
        bad_awd_qty = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(),
            json={"rfqId": valid_rfq["id"], "quoteId": rfq_item["quotes"][0]["quoteId"], "awardedQuantity": 0},
        )
        assert bad_awd_qty.status_code == 400


def test_rfq_and_po_approve_idempotency_mismatch_and_concurrency(tmp_path: Path, monkeypatch) -> None:
    client, _, store = _isolated_client(tmp_path, monkeypatch)
    with client:
        # Concurrent duplicate RFQ create with same key -> exactly 1 RFQ created
        payload_rfq = {
            "materialId": "MAT-0001",
            "quantity": 125,
            "deadline": "2026-12-30",
            "quotes": [{"supplierId": "SUP-0001", "unitPrice": 80.0, "freight": 5.0}],
        }
        with ThreadPoolExecutor(max_workers=4) as pool:
            rfq_responses = list(
                pool.map(
                    lambda _: client.post(
                        "/api/v1/procurement/rfqs",
                        headers=_headers(idem_key="concurrent-rfq-key-1"),
                        json=payload_rfq,
                    ),
                    range(4),
                )
            )
        assert all(r.status_code == 201 for r in rfq_responses)
        rfq_ids = {r.json()["data"]["id"] for r in rfq_responses}
        assert len(rfq_ids) == 1
        rfq_id = next(iter(rfq_ids))

        # Same key with different payload -> 422 IDEMPOTENCY_PAYLOAD_MISMATCH
        mismatch_rfq = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="concurrent-rfq-key-1"),
            json={**payload_rfq, "quantity": 999},
        )
        assert mismatch_rfq.status_code == 422
        assert mismatch_rfq.json()["error"]["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"

        # Award to create PO (125 * 85 = 10625.0)
        rfq_item = next(
            r
            for r in client.get("/api/v1/procurement/rfqs?plant_id=P01&limit=10", headers=_headers()).json()["data"]["items"]
            if r["id"] == rfq_id
        )
        po_id = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(idem_key="awd-conc-1"),
            json={"rfqId": rfq_id, "quoteId": rfq_item["quotes"][0]["quoteId"], "reason": "Approve flow"},
        ).json()["data"]["poId"]

        # Concurrent duplicate PO approve with same key
        approver_headers = _headers(
            user_id="USR-001",
            role="Platform Administrator",
            idem_key="concurrent-po-app-1",
        )
        with ThreadPoolExecutor(max_workers=4) as pool:
            po_responses = list(
                pool.map(
                    lambda _: client.post(
                        f"/api/v1/procurement/purchase-orders/{po_id}/approve",
                        headers=approver_headers,
                    ),
                    range(4),
                )
            )
        assert all(r.status_code == 200 for r in po_responses)
        assert all(r.json()["data"]["poId"] == po_id for r in po_responses)

        # Reusing same PO approve key for a different PO -> 422 IDEMPOTENCY_PAYLOAD_MISMATCH
        other_po = next(
            p["po_id"] for p in store.get_table("purchase_orders") if p.get("tenant_id") == "T001" and p["po_id"] != po_id
        )
        mismatch_po = client.post(
            f"/api/v1/procurement/purchase-orders/{other_po}/approve",
            headers=approver_headers,
        )
        assert mismatch_po.status_code == 422
        assert mismatch_po.json()["error"]["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"


def test_rollback_audit_tenant_isolation_and_rbac(tmp_path: Path, monkeypatch) -> None:
    import sqlite3

    client, db_file, store = _isolated_client(tmp_path, monkeypatch)
    with client:
        # Unauthorized role (Auditor) cannot create RFQ or approve PO
        auditor_rfq = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(user_id="USR-015", role="Auditor"),
            json={"materialId": "MAT-0001", "quantity": 50, "deadline": "2026-12-30"},
        )
        assert auditor_rfq.status_code == 403

        # Failed award (missing quote) rolls back cleanly: no award or PO created, RFQ remains open
        rfq_id = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="rfq-rollback-1"),
            json={"materialId": "MAT-0001", "quantity": 75, "deadline": "2026-12-30"},
        ).json()["data"]["id"]
        po_count_before = len(store.get_table("purchase_orders"))
        bad_awd = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(),
            json={"rfqId": rfq_id, "quoteId": "QT-NONEXISTENT", "reason": "Should fail"},
        )
        assert bad_awd.status_code == 404
        assert len(store.get_table("purchase_orders")) == po_count_before
        assert store.rfqs_by_id[rfq_id]["status"] == "open"

        # Cross-tenant access to T001 RFQ is rejected
        cross_tenant_awd = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(user_id="USR-001", role="Platform Administrator", tenant_id="T002", plant_id="P01"),
            json={"rfqId": rfq_id, "quoteId": "QT-NONEXISTENT"},
        )
        assert cross_tenant_awd.status_code == 403

        # Audit log recorded CREATE_RFQ in durable mutation_audit_log
        with sqlite3.connect(db_file) as conn:
            actions = [r[0] for r in conn.execute("SELECT action FROM mutation_audit_log").fetchall()]
        assert "CREATE_RFQ" in actions


def test_two_rfqs_overlapping_materials_and_legacy_fallback(tmp_path: Path, monkeypatch) -> None:
    client, db_file, _ = _isolated_client(tmp_path, monkeypatch)
    with client:
        r1 = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="iso-rfq-a"),
            json={
                "deadline": "2026-12-30",
                "lines": [
                    {"materialId": "MAT-0001", "quantity": 100},
                    {"materialId": "MAT-0002", "quantity": 200},
                ],
            },
        ).json()["data"]
        r2 = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="iso-rfq-b"),
            json={
                "deadline": "2026-12-31",
                "lines": [
                    {"materialId": "MAT-0002", "quantity": 350},
                    {"materialId": "MAT-0003", "quantity": 50},
                ],
            },
        ).json()["data"]

    store_restarted = RelationalDataStore(db_path=db_file)
    store_restarted.load_all()
    with TestClient(create_app(store=store_restarted)) as restarted:
        items = restarted.get("/api/v1/procurement/rfqs?plant_id=P01&limit=50", headers=_headers()).json()["data"]["items"]
        got_a = next(i for i in items if i["id"] == r1["id"])
        got_b = next(i for i in items if i["id"] == r2["id"])
        assert [(l["materialId"], l["quantity"]) for l in got_a["lines"]] == [("MAT-0001", 100), ("MAT-0002", 200)]
        assert got_a["targetQuantity"] == 300
        assert [(l["materialId"], l["quantity"]) for l in got_b["lines"]] == [("MAT-0002", 350), ("MAT-0003", 50)]
        assert got_b["targetQuantity"] == 400
        # Legacy seeded RFQs remain retrievable without cross-contamination
        legacy = [i for i in items if i["id"] not in {r1["id"], r2["id"]}]
        assert len(legacy) >= 1


def test_award_landed_cost_no_double_counting_and_currency(tmp_path: Path, monkeypatch) -> None:
    client, _, store = _isolated_client(tmp_path, monkeypatch)
    with client:
        rfq_res = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="rfq-landed-1"),
            json={
                "materialId": "MAT-0001",
                "quantity": 200,
                "deadline": "2026-12-30",
                "quotes": [
                    {
                        "supplierId": "SUP-0001",
                        "unitPrice": 90.0,
                        "freight": 7.5,
                        "dutyTax": 2.5,
                        "currencyCode": "USD",
                        "leadTimeDays": 3,
                    }
                ],
            },
        ).json()["data"]
        rfq_item = next(
            r
            for r in client.get("/api/v1/procurement/rfqs?plant_id=P01&limit=10", headers=_headers()).json()["data"]["items"]
            if r["id"] == rfq_res["id"]
        )
        q_out = rfq_item["quotes"][0]
        # landedCostInr = 90 + 7.5 + 2.5 = 100.0 (not double counted)
        assert q_out["landedCostInr"] == 100.0

        awd = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(idem_key="awd-landed-1"),
            json={"rfqId": rfq_res["id"], "quoteId": q_out["quoteId"], "reason": "Verify landed cost"},
        ).json()["data"]
        # 200 * 100.0 = 20000.0 (freight/duty not added a second time)
        assert awd["totalCost"] == 20000.0
        assert awd["currencyCode"] == "USD"
        po_lines = store.po_lines_by_po_id[awd["poId"]]
        assert sum(float(l["quantity"]) * float(l["unit_price"]) for l in po_lines) == 20000.0


def test_idempotency_replay_after_restart_and_retry_after_failure(tmp_path: Path, monkeypatch) -> None:
    import sqlite3

    client, db_file, _ = _isolated_client(tmp_path, monkeypatch)
    with client:
        # 1. Failed request with key does NOT poison subsequent valid request with same key
        fail_res = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="retry-after-fail-key"),
            json={"materialId": "MAT-0001", "quantity": -5, "deadline": "2026-12-30"},
        )
        assert fail_res.status_code == 400

        ok_res = client.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="retry-after-fail-key"),
            json={
                "materialId": "MAT-0001",
                "quantity": 60,
                "deadline": "2026-12-30",
                "quotes": [{"supplierId": "SUP-0001", "unitPrice": 40.0, "freight": 0.0}],
            },
        )
        assert ok_res.status_code == 201
        rfq_id = ok_res.json()["data"]["id"]

        rfq_item = next(
            r
            for r in client.get("/api/v1/procurement/rfqs?plant_id=P01&limit=10", headers=_headers()).json()["data"]["items"]
            if r["id"] == rfq_id
        )
        po_id = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(idem_key="awd-restart-idem"),
            json={"rfqId": rfq_id, "quoteId": rfq_item["quotes"][0]["quoteId"]},
        ).json()["data"]["poId"]

        adm_headers = _headers(user_id="USR-001", role="Platform Administrator", idem_key="po-app-restart-key")
        po_app1 = client.post(f"/api/v1/procurement/purchase-orders/{po_id}/approve", headers=adm_headers)
        assert po_app1.status_code == 200

    with sqlite3.connect(db_file) as conn:
        audit_count_before = conn.execute("SELECT COUNT(*) FROM mutation_audit_log").fetchone()[0]

    # 2. Restart store + app and replay both keys -> original results returned, zero extra audit events
    store_restarted = RelationalDataStore(db_path=db_file)
    store_restarted.load_all()
    with TestClient(create_app(store=store_restarted)) as restarted:
        replay_rfq = restarted.post(
            "/api/v1/procurement/rfqs",
            headers=_headers(idem_key="retry-after-fail-key"),
            json={
                "materialId": "MAT-0001",
                "quantity": 60,
                "deadline": "2026-12-30",
                "quotes": [{"supplierId": "SUP-0001", "unitPrice": 40.0, "freight": 0.0}],
            },
        )
        assert replay_rfq.status_code == 201
        assert replay_rfq.json()["data"]["id"] == rfq_id

        replay_po = restarted.post(
            f"/api/v1/procurement/purchase-orders/{po_id}/approve",
            headers=_headers(user_id="USR-001", role="Platform Administrator", idem_key="po-app-restart-key"),
        )
        assert replay_po.status_code == 200
        assert replay_po.json()["data"]["poId"] == po_id

    with sqlite3.connect(db_file) as conn:
        audit_count_after = conn.execute("SELECT COUNT(*) FROM mutation_audit_log").fetchone()[0]
    assert audit_count_after == audit_count_before
