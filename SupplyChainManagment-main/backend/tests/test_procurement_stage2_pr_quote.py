from __future__ import annotations

import sqlite3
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
    db_file = tmp_path / "stage2_proc.sqlite"
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_file))
    store = RelationalDataStore(db_path=db_file)
    store.load_all()
    return TestClient(create_app(store=store)), db_file, store


def test_pr_crud_multiline_validation_rbac_and_isolation(tmp_path: Path, monkeypatch) -> None:
    client, db_file, _ = _isolated_client(tmp_path, monkeypatch)
    with client:
        # 1. Invalid quantity & missing fields -> 400
        assert (
            client.post(
                "/api/v1/procurement/requisitions",
                headers=_headers(),
                json={"materialId": "MAT-0001", "quantity": 0, "justification": "Test", "requiredDate": "2026-12-30"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/procurement/requisitions",
                headers=_headers(),
                json={"materialId": "MAT-0001", "quantity": 100, "justification": "", "requiredDate": "2026-12-30"},
            ).status_code
            == 400
        )

        # 2. RBAC: Auditor cannot create PR -> 403
        assert (
            client.post(
                "/api/v1/procurement/requisitions",
                headers=_headers(user_id="USR-015", role="Auditor"),
                json={"materialId": "MAT-0001", "quantity": 50, "justification": "Audit test", "requiredDate": "2026-12-30"},
            ).status_code
            == 403
        )

        # 3. Multi-line PR creation with idempotency
        pr_payload = {
            "plantId": "P01",
            "justification": "BOM replenishment for EV pack",
            "requiredDate": "2026-12-28",
            "lines": [
                {"materialId": "MAT-0001", "quantity": 120},
                {"materialId": "MAT-0002", "quantity": 80},
            ],
        }
        pr_res1 = client.post(
            "/api/v1/procurement/requisitions",
            headers=_headers(idem_key="pr-create-001"),
            json=pr_payload,
        )
        assert pr_res1.status_code == 201
        pr_data = pr_res1.json()["data"]
        pr_id = pr_data["id"]
        assert pr_data["totalQuantity"] == 200
        assert len(pr_data["lines"]) == 2
        assert pr_data["status"] == "OPEN"

        # Replay with same key returns same PR ID
        pr_res2 = client.post(
            "/api/v1/procurement/requisitions",
            headers=_headers(idem_key="pr-create-001"),
            json=pr_payload,
        )
        assert pr_res2.status_code == 201
        assert pr_res2.json()["data"]["id"] == pr_id

        # Same key with different payload -> 422
        assert (
            client.post(
                "/api/v1/procurement/requisitions",
                headers=_headers(idem_key="pr-create-001"),
                json={**pr_payload, "justification": "Changed"},
            ).status_code
            == 422
        )

        # 4. List & detail retrieval
        listed = client.get("/api/v1/procurement/requisitions?plant_id=P01&limit=20", headers=_headers())
        assert listed.status_code == 200
        assert any(item["id"] == pr_id for item in listed.json()["data"]["items"])

        detail = client.get(f"/api/v1/procurement/requisitions/{pr_id}", headers=_headers())
        assert detail.status_code == 200
        assert [(l["materialId"], l["quantity"]) for l in detail.json()["data"]["lines"]] == [
            ("MAT-0001", 120),
            ("MAT-0002", 80),
        ]

        # 5. Cross-tenant isolation -> 403
        assert (
            client.get(
                f"/api/v1/procurement/requisitions/{pr_id}",
                headers=_headers(user_id="USR-001", role="Platform Administrator", tenant_id="T002"),
            ).status_code
            == 403
        )

        # 6. Status update (open -> draft -> cancelled)
        upd = client.patch(
            f"/api/v1/procurement/requisitions/{pr_id}",
            headers=_headers(idem_key="pr-upd-001"),
            json={"status": "cancelled", "justification": "No longer needed"},
        )
        assert upd.status_code == 200
        assert upd.json()["data"]["status"] == "CANCELLED"

        # Cancelled PR cannot be converted to RFQ -> 409
        assert (
            client.post(
                f"/api/v1/procurement/requisitions/{pr_id}/convert-to-rfq",
                headers=_headers(idem_key="pr-conv-cancelled"),
                json={"deadline": "2026-12-30"},
            ).status_code
            == 409
        )

    # 7. Restart persistence check
    restarted_store = RelationalDataStore(db_path=db_file)
    restarted_store.load_all()
    with TestClient(create_app(store=restarted_store)) as restarted:
        got = restarted.get(f"/api/v1/procurement/requisitions/{pr_id}", headers=_headers())
        assert got.status_code == 200
        assert got.json()["data"]["status"] == "CANCELLED"
        assert got.json()["data"]["totalQuantity"] == 200


def test_pr_to_rfq_quote_submission_and_stage1_award_e2e(tmp_path: Path, monkeypatch) -> None:
    client, db_file, _ = _isolated_client(tmp_path, monkeypatch)
    with client:
        # 1. Create open multi-line PR
        pr_res = client.post(
            "/api/v1/procurement/requisitions",
            headers=_headers(idem_key="pr-e2e-001"),
            json={
                "plantId": "P01",
                "justification": "Line shortage Q4",
                "requiredDate": "2026-12-29",
                "lines": [
                    {"materialId": "MAT-0001", "quantity": 300},
                    {"materialId": "MAT-0002", "quantity": 100},
                ],
            },
        )
        assert pr_res.status_code == 201
        pr_id = pr_res.json()["data"]["id"]

        # 2. Convert PR -> RFQ (inviting SUP-0001 and SUP-0002)
        conv_payload = {"deadline": "2026-12-30", "supplierIds": ["SUP-0001", "SUP-0002"]}
        conv1 = client.post(
            f"/api/v1/procurement/requisitions/{pr_id}/convert-to-rfq",
            headers=_headers(idem_key="conv-e2e-001"),
            json=conv_payload,
        )
        assert conv1.status_code == 201
        conv_data = conv1.json()["data"]
        rfq_id = conv_data["rfq"]["id"]
        assert conv_data["requisition"]["status"] == "CONVERTED_TO_RFQ"
        assert conv_data["requisition"]["rfqId"] == rfq_id
        assert conv_data["rfq"]["targetQuantity"] == 400
        assert conv_data["rfq"]["quotesCount"] == 0  # no fabricated quotes!

        # Idempotent replay with same key returns same RFQ
        conv_replay = client.post(
            f"/api/v1/procurement/requisitions/{pr_id}/convert-to-rfq",
            headers=_headers(idem_key="conv-e2e-001"),
            json=conv_payload,
        )
        assert conv_replay.status_code == 201
        assert conv_replay.json()["data"]["rfq"]["id"] == rfq_id

        # Duplicate conversion with a different key -> 409 PR_ALREADY_CONVERTED
        conv_dup = client.post(
            f"/api/v1/procurement/requisitions/{pr_id}/convert-to-rfq",
            headers=_headers(idem_key="conv-e2e-002"),
            json=conv_payload,
        )
        assert conv_dup.status_code == 409
        assert conv_dup.json()["error"]["code"] == "PR_ALREADY_CONVERTED"

        # 3. Uninvited supplier (SUP-0003) rejected with 403
        uninvited = client.post(
            f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
            headers=_headers(idem_key="qt-uninvited"),
            json={"supplierId": "SUP-0003", "unitPrice": 50.0, "leadTimeDays": 4, "validUntil": "2026-12-31"},
        )
        assert uninvited.status_code == 403
        assert uninvited.json()["error"]["code"] == "SUPPLIER_NOT_INVITED"

        # 4. Invalid quote price / currency rejected with 400
        assert (
            client.post(
                f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
                headers=_headers(),
                json={"supplierId": "SUP-0001", "unitPrice": -10, "leadTimeDays": 4, "validUntil": "2026-12-31"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
                headers=_headers(),
                json={"supplierId": "SUP-0001", "unitPrice": 50, "leadTimeDays": 4, "currencyCode": "ZZZ", "validUntil": "2026-12-31"},
            ).status_code
            == 400
        )

        # 5. Authorized supplier quote submission + idempotency + duplicate protection
        qt_payload = {
            "supplierId": "SUP-0001",
            "unitPrice": 110.0,
            "freight": 8.0,
            "dutyTax": 2.0,
            "leadTimeDays": 5,
            "currencyCode": "INR",
            "validUntil": "2026-12-31",
            "paymentTerms": "Net 45",
        }
        qt1 = client.post(
            f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
            headers=_headers(idem_key="qt-sub-001"),
            json=qt_payload,
        )
        assert qt1.status_code == 201
        qt_data = qt1.json()["data"]
        assert qt_data["landedCost"] == 120.0
        assert qt_data["quoteStatus"] == "SUBMITTED"

        # Replay returns exact quote
        qt_replay = client.post(
            f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
            headers=_headers(idem_key="qt-sub-001"),
            json=qt_payload,
        )
        assert qt_replay.status_code == 201
        assert qt_replay.json()["data"]["quoteId"] == qt_data["quoteId"]

        # Same key, different payload -> 422
        assert (
            client.post(
                f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
                headers=_headers(idem_key="qt-sub-001"),
                json={**qt_payload, "unitPrice": 999.0},
            ).status_code
            == 422
        )

        # Duplicate quote by same supplier with different key -> 409
        assert (
            client.post(
                f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
                headers=_headers(idem_key="qt-sub-002"),
                json=qt_payload,
            ).status_code
            == 409
        )

        # 6. Quote retrieval endpoint
        qt_list = client.get(f"/api/v1/procurement/rfqs/{rfq_id}/quotes", headers=_headers())
        assert qt_list.status_code == 200
        assert len(qt_list.json()["data"]) == 1
        assert qt_list.json()["data"][0]["quoteId"] == qt_data["quoteId"]

        # 7. Stage 1 Award + PO Approval compatibility (400 total units * 120.0 = 48000.0)
        awd = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(idem_key="awd-e2e-001"),
            json={"rfqId": rfq_id, "quoteId": qt_data["quoteId"], "reason": "Best submitted quote"},
        )
        assert awd.status_code == 201
        awd_data = awd.json()["data"]
        assert awd_data["awardedQuantity"] == 400.0
        assert awd_data["totalCost"] == 48000.0
        po_id = awd_data["poId"]

        po_app = client.post(
            f"/api/v1/procurement/purchase-orders/{po_id}/approve",
            headers=_headers(user_id="USR-001", role="Platform Administrator", idem_key="po-app-e2e-001"),
        )
        assert po_app.status_code == 200
        assert po_app.json()["data"]["status"] == "approved"

    # 8. Audit log & restart persistence verification
    with sqlite3.connect(db_file) as conn:
        actions = {r[0] for r in conn.execute("SELECT action FROM mutation_audit_log").fetchall()}
    assert {"CREATE_REQUISITION", "CONVERT_PR_TO_RFQ", "SUBMIT_SUPPLIER_QUOTE", "CREATE_AWARD_DECISION"}.issubset(actions)

    restarted_store = RelationalDataStore(db_path=db_file)
    restarted_store.load_all()
    with TestClient(create_app(store=restarted_store)) as restarted:
        pr_after = restarted.get(f"/api/v1/procurement/requisitions/{pr_id}", headers=_headers()).json()["data"]
        assert pr_after["status"] == "CONVERTED_TO_RFQ"
        assert pr_after["rfqId"] == rfq_id
        quotes_after = restarted.get(f"/api/v1/procurement/rfqs/{rfq_id}/quotes", headers=_headers()).json()["data"]
        assert quotes_after[0]["quoteStatus"] == "AWARDED"


def test_stage2_1_concurrency_cross_plant_and_atomic_rollback(tmp_path: Path, monkeypatch) -> None:
    from concurrent.futures import ThreadPoolExecutor

    client, db_file, store = _isolated_client(tmp_path, monkeypatch)
    with client:
        # 1. Cross-plant PR creation rejected for P01-only user (USR-003 has P01 only)
        cross_plant_res = client.post(
            "/api/v1/procurement/requisitions",
            headers=_headers(user_id="USR-003", role="Buyer / Procurement User", plant_id="P02"),
            json={"plantId": "P02", "materialId": "MAT-0001", "quantity": 50, "justification": "Cross plant", "requiredDate": "2026-12-30"},
        )
        assert cross_plant_res.status_code == 403

        # 2. Concurrent PR creation with same Idempotency-Key -> 1 PR created
        pr_payload = {
            "plantId": "P01",
            "justification": "Concurrent PR test",
            "requiredDate": "2026-12-30",
            "lines": [
                {"materialId": "MAT-0001", "quantity": 100},
                {"materialId": "MAT-0002", "quantity": 200},
            ],
        }
        with ThreadPoolExecutor(max_workers=4) as pool:
            pr_resps = list(
                pool.map(
                    lambda _: client.post(
                        "/api/v1/procurement/requisitions",
                        headers=_headers(idem_key="conc-pr-key-1"),
                        json=pr_payload,
                    ),
                    range(4),
                )
            )
        assert all(r.status_code == 201 for r in pr_resps)
        pr_ids = {r.json()["data"]["id"] for r in pr_resps}
        assert len(pr_ids) == 1
        pr_id = next(iter(pr_ids))

        # 3. Failed PR-to-RFQ conversion rolls back BOTH RFQ and PR status atomically
        rfqs_before = len(store.get_table("rfqs"))
        orig_commit = store.persistence.commit_transaction

        def _failing_commit(batch):
            raise RuntimeError("Simulated commit failure")

        monkeypatch.setattr(store.persistence, "commit_transaction", _failing_commit)
        try:
            import pytest

            with pytest.raises(RuntimeError, match="Simulated commit failure"):
                client.post(
                    f"/api/v1/procurement/requisitions/{pr_id}/convert-to-rfq",
                    headers=_headers(idem_key="conv-fail-1"),
                    json={"deadline": "2026-12-30", "supplierIds": ["SUP-0001"]},
                )
        finally:
            monkeypatch.setattr(store.persistence, "commit_transaction", orig_commit)

        assert len(store.get_table("rfqs")) == rfqs_before
        pr_check = client.get(f"/api/v1/procurement/requisitions/{pr_id}", headers=_headers()).json()["data"]
        assert pr_check["status"] == "OPEN"
        assert pr_check["rfqId"] is None

        # 4. Concurrent PR-to-RFQ conversion with distinct keys -> exactly 1 succeeds (201), 3 rejected (409)
        with ThreadPoolExecutor(max_workers=4) as pool:
            conv_resps = list(
                pool.map(
                    lambda idx: client.post(
                        f"/api/v1/procurement/requisitions/{pr_id}/convert-to-rfq",
                        headers=_headers(idem_key=f"conc-conv-{idx}"),
                        json={"deadline": "2026-12-30", "supplierIds": ["SUP-0001", "SUP-0002"]},
                    ),
                    range(4),
                )
            )
        ok_convs = [r for r in conv_resps if r.status_code == 201]
        dup_convs = [r for r in conv_resps if r.status_code == 409]
        assert len(ok_convs) == 1
        assert len(dup_convs) == 3
        rfq_id = ok_convs[0].json()["data"]["rfq"]["id"]

        # 5. Concurrent quote submission by same supplier with distinct keys -> 1 succeeds (201), 3 rejected (409)
        with ThreadPoolExecutor(max_workers=4) as pool:
            qt_resps = list(
                pool.map(
                    lambda idx: client.post(
                        f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
                        headers=_headers(idem_key=f"conc-qt-{idx}"),
                        json={
                            "supplierId": "SUP-0001",
                            "leadTimeDays": 4,
                            "currencyCode": "INR",
                            "validUntil": "2026-12-31",
                            "lines": [
                                {"materialId": "MAT-0001", "quantity": 100, "unitPrice": 150.0, "freight": 10.0, "dutyTax": 5.0},
                                {"materialId": "MAT-0002", "quantity": 200, "unitPrice": 400.0, "freight": 20.0, "dutyTax": 10.0},
                            ],
                        },
                    ),
                    range(4),
                )
            )
        ok_qts = [r for r in qt_resps if r.status_code == 201]
        dup_qts = [r for r in qt_resps if r.status_code == 409]
        assert len(ok_qts) == 1
        assert len(dup_qts) == 3

        # 6. Restart persistence & idempotency replay after SQLite restart
        qt_id = ok_qts[0].json()["data"]["quoteId"]

    restarted_store = RelationalDataStore(db_path=db_file)
    restarted_store.load_all()
    with TestClient(create_app(store=restarted_store)) as restarted:
        replay_pr = restarted.post(
            "/api/v1/procurement/requisitions",
            headers=_headers(idem_key="conc-pr-key-1"),
            json=pr_payload,
        )
        assert replay_pr.status_code == 201
        assert replay_pr.json()["data"]["id"] == pr_id

        quotes = restarted.get(f"/api/v1/procurement/rfqs/{rfq_id}/quotes", headers=_headers()).json()["data"]
        assert len(quotes) == 1
        assert quotes[0]["quoteId"] == qt_id
        assert len(quotes[0]["lines"]) == 2


def test_stage2_1_multiline_quote_pricing_and_po_reconciliation(tmp_path: Path, monkeypatch) -> None:
    client, _, store = _isolated_client(tmp_path, monkeypatch)
    with client:
        pr_id = client.post(
            "/api/v1/procurement/requisitions",
            headers=_headers(idem_key="ml-pr-1"),
            json={
                "plantId": "P01",
                "justification": "Multi-line distinct pricing",
                "requiredDate": "2026-12-30",
                "lines": [
                    {"materialId": "MAT-0001", "quantity": 100},
                    {"materialId": "MAT-0002", "quantity": 200},
                ],
            },
        ).json()["data"]["id"]

        rfq_id = client.post(
            f"/api/v1/procurement/requisitions/{pr_id}/convert-to-rfq",
            headers=_headers(idem_key="ml-conv-1"),
            json={"deadline": "2026-12-30", "supplierIds": ["SUP-0001", "SUP-0002"]},
        ).json()["data"]["rfq"]["id"]

        # Reject material not belonging to RFQ -> 400 INVALID_QUOTE_LINE
        assert (
            client.post(
                f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
                headers=_headers(),
                json={
                    "supplierId": "SUP-0001",
                    "leadTimeDays": 4,
                    "validUntil": "2026-12-31",
                    "lines": [{"materialId": "MAT-9999", "quantity": 10, "unitPrice": 100.0}],
                },
            ).status_code
            == 400
        )

        # Reject over-quoted quantity (> RFQ requested quantity) -> 400 INVALID_QUOTE_QUANTITY
        assert (
            client.post(
                f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
                headers=_headers(),
                json={
                    "supplierId": "SUP-0001",
                    "leadTimeDays": 4,
                    "validUntil": "2026-12-31",
                    "lines": [
                        {"materialId": "MAT-0001", "quantity": 101, "unitPrice": 150.0},
                        {"materialId": "MAT-0002", "quantity": 200, "unitPrice": 400.0},
                    ],
                },
            ).status_code
            == 400
        )

        # Submit valid multi-line quote with different prices per material:
        # Line 1: MAT-0001 qty=100, unitPrice=150, freight=10, dutyTax=5 -> landed=165 -> 16500.0
        # Line 2: MAT-0002 qty=200, unitPrice=400, freight=20, dutyTax=10 -> landed=430 -> 86000.0
        # Reconciled Total = 102500.0
        qt_res = client.post(
            f"/api/v1/procurement/rfqs/{rfq_id}/quotes",
            headers=_headers(idem_key="ml-qt-1"),
            json={
                "supplierId": "SUP-0001",
                "leadTimeDays": 5,
                "currencyCode": "INR",
                "validUntil": "2026-12-31",
                "lines": [
                    {"materialId": "MAT-0001", "quantity": 100, "unitPrice": 150.0, "freight": 10.0, "dutyTax": 5.0},
                    {"materialId": "MAT-0002", "quantity": 200, "unitPrice": 400.0, "freight": 20.0, "dutyTax": 10.0},
                ],
            },
        )
        assert qt_res.status_code == 201
        qt_data = qt_res.json()["data"]
        assert qt_data["quotedTotalAmount"] == 102500.0
        assert len(qt_data["lines"]) == 2

        # Award & verify PO lines have distinct unit prices and reconcile to 102500.0
        awd_res = client.post(
            "/api/v1/procurement/awards",
            headers=_headers(idem_key="ml-awd-1"),
            json={"rfqId": rfq_id, "quoteId": qt_data["quoteId"], "reason": "Multi-line distinct pricing"},
        )
        assert awd_res.status_code == 201
        awd = awd_res.json()["data"]
        assert awd["totalCost"] == 102500.0
        assert awd["lineCount"] == 2
        po_lines = store.po_lines_by_po_id[awd["poId"]]
        by_mat = {l["material_id"]: (float(l["quantity"]), float(l["unit_price"])) for l in po_lines}
        assert by_mat == {"MAT-0001": (100.0, 165.0), "MAT-0002": (200.0, 430.0)}
        assert sum(qty * price for qty, price in by_mat.values()) == 102500.0
