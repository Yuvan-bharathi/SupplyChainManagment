from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


def _headers(
    tenant_id: str = "T001",
    user_id: str = "USR-03",
    role: str = "Order Commitment Approver",
) -> dict[str, str]:
    return {
        "X-Tenant-Id": tenant_id,
        "X-Plant-Id": "P01",
        "X-Dev-User-Id": user_id,
        "X-Dev-Role": role,
    }


@pytest.fixture(scope="module")
def client():
    app = create_app()
    with TestClient(app) as tc:
        yield tc


def test_plugin_skills_catalog(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SCM_ENABLE_MFG_PLUGIN_ENDPOINTS", "true")
    res = client.get("/api/v1/manufacturing/skills", headers=_headers())
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["plugin"]["name"] == "claude-for-manufacturing"
    assert data["totalSkills"] == 17


def test_quote_buildup_unconfigured_margin(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SCM_ENABLE_MFG_PLUGIN_ENDPOINTS", "true")
    monkeypatch.delenv("SCM_FINANCE_QUOTE_MARGIN_RULES", raising=False)
    res = client.post("/api/v1/manufacturing/quote-buildup", json={"quantity": 200}, headers=_headers())
    assert res.status_code == 200, res.text
    qt_data = res.json()["data"]
    assert "bidDecision" not in qt_data
    assert "Recommendation" in qt_data["bidRecommendation"]
    assert qt_data["costBuildup"]["marginStatus"] == "margin rule not configured"
    assert qt_data["costBuildup"]["estimatedMargin"] is None
    assert qt_data["costBuildup"]["recommendedQuoteTotal"] is None


def test_quote_buildup_configured_finance_margin_per_tenant(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SCM_ENABLE_MFG_PLUGIN_ENDPOINTS", "true")
    monkeypatch.setenv("SCM_FINANCE_QUOTE_MARGIN_RULES", '{"T001": 12.5}')

    # Fail closed when SCM_ENV is unset (only active when SCM_ENV == "development")
    monkeypatch.delenv("SCM_ENV", raising=False)
    res_unset = client.post("/api/v1/manufacturing/quote-buildup", json={"quantity": 200}, headers=_headers("T001"))
    assert res_unset.status_code == 200, res_unset.text
    assert res_unset.json()["data"]["costBuildup"]["marginStatus"] == "margin rule not configured"
    assert res_unset.json()["data"]["costBuildup"]["recommendedQuoteTotal"] is None

    monkeypatch.setenv("SCM_ENV", "development")
    res_t1 = client.post("/api/v1/manufacturing/quote-buildup", json={"quantity": 200}, headers=_headers("T001"))
    assert res_t1.status_code == 200, res_t1.text
    assert res_t1.json()["data"]["costBuildup"]["marginPct"] == 12.5
    assert res_t1.json()["data"]["costBuildup"]["recommendedQuoteTotal"] is not None

    # Another tenant without a configured rule remains unconfigured
    from app.middleware.context import RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    t2_ctx = RequestContext(
        tenant_id="T002",
        user_id="USR-T002",
        role="Order Manager",
        plant_id="P01",
        permissions={"platform.dashboard.view"},
        allowed_plants={"P01"},
        allowed_tenants={"T002"},
    )
    res_t2 = mfg_svc.build_quote_estimate(None, t2_ctx, quantity=200)
    assert res_t2["costBuildup"]["marginStatus"] == "margin rule not configured"
    assert res_t2["costBuildup"]["recommendedQuoteTotal"] is None

    # Non-development SCM_ENV (e.g. production) ignores dev env var SCM_FINANCE_QUOTE_MARGIN_RULES
    monkeypatch.setenv("SCM_ENV", "production")
    monkeypatch.setenv("NODE_ENV", "production")
    t1_ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-03",
        role="Order Commitment Approver",
        plant_id="P01",
        permissions={"platform.dashboard.view"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    res_prod = mfg_svc.build_quote_estimate(None, t1_ctx, quantity=200)
    assert res_prod["costBuildup"]["marginStatus"] == "margin rule not configured"
    assert res_prod["costBuildup"]["recommendedQuoteTotal"] is None
    monkeypatch.delenv("NODE_ENV", raising=False)


def test_ncr_stays_draft_assigned_to_quality_with_empty_d6_d8(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SCM_ENABLE_MFG_PLUGIN_ENDPOINTS", "true")
    res = client.post("/api/v1/manufacturing/ncr-capa", json={"plantId": "P01"}, headers=_headers())
    assert res.status_code == 200, res.text
    ncr_data = res.json()["data"]
    d6 = next(s for s in ncr_data["eightDSummary"] if s["step"].startswith("D6"))
    d8 = next(s for s in ncr_data["eightDSummary"] if s["step"].startswith("D8"))
    assert d6["detail"] == ""
    assert d8["detail"] == ""
    for item in ncr_data["ncrs"]:
        assert item["status"] == "DRAFT"
        assert item["approved_by"] is None
        assert item["assignedRole"] == "Quality User"
        assert item["supplierNotified"] is False


def _find_receivable_po_id(client: TestClient) -> str:
    store = client.app.state.store
    pos_by_id = {str(p.get("po_id") or ""): p for p in store.get_table("purchase_orders")}
    for line in store.get_table("purchase_order_lines"):
        pid = str(line.get("po_id") or "")
        po = pos_by_id.get(pid) or {}
        if str(po.get("tenant_id") or "") == "T001" and str(po.get("plant_id") or "") == "P01":
            if str(po.get("status") or "").lower() in ("approved", "sent", "partially_received", "open"):
                ordered = float(line.get("ordered_qty") or line.get("quantity") or 0)
                received = float(line.get("received_qty") or 0)
                if ordered - received >= 5:
                    return pid
    raise AssertionError("No receivable PO line found in T001/P01")


def test_record_receipt_rejected_qty_creates_idempotent_grn_linked_ncr(client: TestClient):
    po_id = _find_receivable_po_id(client)
    rec = client.post(
        "/api/v1/inbound/receipts",
        json={"poId": po_id, "plantId": "P01", "receivedQty": 3, "rejectedQty": 2, "qcResult": "fail"},
        headers={**_headers("T001", "USR-06", "Warehouse / Receiving User"), "Idempotency-Key": f"mfg-grn-ncr-{uuid.uuid4().hex[:8]}"},
    )
    assert rec.status_code == 201, rec.text
    data = rec.json()["data"]
    grn_id = data["grnNumber"]
    assert "ncrCapa" in data
    ncrs = data["ncrCapa"]["ncrs"]
    assert len(ncrs) == 1
    ncr = ncrs[0]
    assert ncr["grnId"] == grn_id
    assert ncr["poId"] == po_id
    assert len(ncr["lines"]) == 1
    assert ncr["status"] == "DRAFT"
    assert ncr["approved_by"] is None
    assert ncr["assignedRole"] == "Quality User"
    assert ncr["supplierNotified"] is False

    # Second call for the same GRN returns the exact same draft (idempotent, no duplicate)
    from app.middleware.context import RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-06",
        role="Warehouse / Receiving User",
        plant_id="P01",
        permissions={"grn.record"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    replay = mfg_svc.generate_ncr_and_capa(client.app.state.store, ctx, "P01", grn_id=grn_id)
    assert replay["ncrs"][0]["ncrId"] == ncr["ncrId"]


def test_forced_ncr_failure_returns_success_with_warning_and_workflow_exception(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    from app.services import manufacturing_plugin_service as mfg_svc

    def _boom(*args, **kwargs):
        raise RuntimeError("forced NCR failure")

    monkeypatch.setattr(mfg_svc, "generate_ncr_and_capa", _boom)
    po_id = _find_receivable_po_id(client)
    before_count = len(client.app.state.store.get_table("workflow_exceptions"))
    rec = client.post(
        "/api/v1/inbound/receipts",
        json={"poId": po_id, "plantId": "P01", "receivedQty": 2, "rejectedQty": 1, "qcResult": "fail"},
        headers={**_headers("T001", "USR-06", "Warehouse / Receiving User"), "Idempotency-Key": f"mfg-grn-boom-{uuid.uuid4().hex[:8]}"},
    )
    assert rec.status_code == 201, rec.text
    data = rec.json()["data"]
    assert data["grnNumber"]
    warnings = data.get("postReceiptWarnings") or []
    assert len(warnings) == 1
    assert warnings[0]["code"] == "POST_RECEIPT_DOCUMENT_OR_NCR_FAILED"
    assert warnings[0]["exceptionId"]
    after_excs = client.app.state.store.get_table("workflow_exceptions")
    assert len(after_excs) == before_count + 1
    assert after_excs[-1]["exception_type"] == "POST_RECEIPT_DOCUMENT_OR_NCR_FAILED"


def test_empty_grn_id_rejected():
    from app.middleware.context import HttpError, RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-06",
        role="Warehouse / Receiving User",
        plant_id="P01",
        permissions={"grn.record"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    for bad_grn_id in ("", "   "):
        with pytest.raises(HttpError) as exc_info:
            mfg_svc.generate_ncr_and_capa(None, ctx, "P01", grn_id=bad_grn_id)
        assert exc_info.value.status_code == 400
        assert exc_info.value.code == "INVALID_GRN_ID"


def test_later_rejection_appends_lines_to_existing_draft_ncr(client: TestClient):
    from app.middleware.context import RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-06",
        role="Warehouse / Receiving User",
        plant_id="P01",
        permissions={"grn.record"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    grn_id = f"GRN-MERGE-{uuid.uuid4().hex[:8]}"
    first = mfg_svc.generate_ncr_and_capa(
        client.app.state.store,
        ctx,
        "P01",
        grn_id=grn_id,
        po_id="PO-MERGE-1",
        rejected_lines=[{"grn_line_id": "L1", "material_id": "MAT-1", "rejected_qty": 2}],
    )
    assert len(first["ncrs"]) == 1
    assert len(first["ncrs"][0]["lines"]) == 1
    assert first["ncrs"][0]["rejectedQty"] == 2.0

    second = mfg_svc.generate_ncr_and_capa(
        client.app.state.store,
        ctx,
        "P01",
        grn_id=grn_id,
        po_id="PO-MERGE-1",
        rejected_lines=[{"grn_line_id": "L2", "material_id": "MAT-2", "rejected_qty": 3}],
    )
    assert len(second["ncrs"]) == 1
    assert second["ncrs"][0]["ncrId"] == first["ncrs"][0]["ncrId"]
    assert len(second["ncrs"][0]["lines"]) == 2
    assert second["ncrs"][0]["rejectedQty"] == 5.0


def test_ncr_draft_survives_store_reload_and_replay_returns_same_ncr_id(tmp_path):
    from app.data.persistence_store import PersistenceStore
    from app.middleware.context import RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    class _MiniStore:
        def __init__(self, persistence):
            self.persistence = persistence

        def get_table(self, _name: str):
            return []

    db_file = tmp_path / "ncr_reload.sqlite"
    ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-06",
        role="Warehouse / Receiving User",
        plant_id="P01",
        permissions={"grn.record"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    grn_id = f"GRN-RELOAD-{uuid.uuid4().hex[:8]}"

    p1 = PersistenceStore(db_file)
    try:
        first = mfg_svc.generate_ncr_and_capa(
            _MiniStore(p1),
            ctx,
            "P01",
            grn_id=grn_id,
            po_id="PO-REL-1",
            rejected_lines=[{"grn_line_id": "L1", "material_id": "MAT-1", "rejected_qty": 4}],
        )
    finally:
        p1.close()

    # Reopen from disk (simulates backend restart / store reload)
    p2 = PersistenceStore(db_file)
    try:
        replay = mfg_svc.generate_ncr_and_capa(
            _MiniStore(p2),
            ctx,
            "P01",
            grn_id=grn_id,
            po_id="PO-REL-1",
            rejected_lines=[],
        )
        assert replay["ncrs"][0]["ncrId"] == first["ncrs"][0]["ncrId"]
        assert replay["ncrs"][0]["rejectedQty"] == 4.0
        assert len(replay["ncrs"][0]["lines"]) == 1
    finally:
        p2.close()


def test_ncr_draft_concurrent_requests_no_duplicate(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from app.data.persistence_store import PersistenceStore
    from app.middleware.context import RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    class _MiniStore:
        def __init__(self, persistence):
            self.persistence = persistence

        def get_table(self, _name: str):
            return []

    db_file = tmp_path / "ncr_concurrent.sqlite"
    p = PersistenceStore(db_file)
    store = _MiniStore(p)
    ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-06",
        role="Warehouse / Receiving User",
        plant_id="P01",
        permissions={"grn.record"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    grn_id = f"GRN-CONC-{uuid.uuid4().hex[:8]}"

    def _run(line_id: str):
        return mfg_svc.generate_ncr_and_capa(
            store,
            ctx,
            "P01",
            grn_id=grn_id,
            po_id="PO-CONC-1",
            rejected_lines=[{"grn_line_id": line_id, "material_id": "MAT-1", "rejected_qty": 2}],
        )

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_run, "L1")
            f2 = pool.submit(_run, "L2")
            r1 = f1.result()
            r2 = f2.result()
        assert r1["ncrs"][0]["ncrId"] == r2["ncrs"][0]["ncrId"]
        count = p.db.execute(
            "SELECT COUNT(*) AS cnt FROM ncr_drafts WHERE tenant_id = ? AND grn_id = ?",
            ("T001", grn_id),
        ).fetchone()["cnt"]
        assert count == 1
    finally:
        p.close()


def test_ncr_non_draft_creates_new_revision(tmp_path):
    from app.data.persistence_store import PersistenceStore
    from app.middleware.context import RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    class _MiniStore:
        def __init__(self, persistence):
            self.persistence = persistence

        def get_table(self, _name: str):
            return []

    db_file = tmp_path / "ncr_rev.sqlite"
    p = PersistenceStore(db_file)
    store = _MiniStore(p)
    ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-06",
        role="Warehouse / Receiving User",
        plant_id="P01",
        permissions={"grn.record"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    grn_id = f"GRN-REV-{uuid.uuid4().hex[:8]}"
    try:
        rev1 = mfg_svc.generate_ncr_and_capa(
            store,
            ctx,
            "P01",
            grn_id=grn_id,
            po_id="PO-REV-1",
            rejected_lines=[{"grn_line_id": "L1", "material_id": "MAT-1", "rejected_qty": 2}],
        )
        ncr1_id = rev1["ncrs"][0]["ncrId"]
        assert rev1["ncrs"][0]["revision"] == 1

        p.update_ncr_draft_status("T001", ncr1_id, "IN_REVIEW", approved_by="USR-QUAL")

        rev2 = mfg_svc.generate_ncr_and_capa(
            store,
            ctx,
            "P01",
            grn_id=grn_id,
            po_id="PO-REV-1",
            rejected_lines=[{"grn_line_id": "L2", "material_id": "MAT-2", "rejected_qty": 3}],
        )
        assert rev2["ncrs"][0]["revision"] == 2
        assert rev2["ncrs"][0]["ncrId"] == f"{ncr1_id}-R2"
        assert rev2["ncrs"][0]["status"] == "DRAFT"
        assert rev2["ncrs"][0]["rejectedQty"] == 3.0
    finally:
        p.close()


def test_record_receipt_idempotency_key_prevents_duplicate_grn(client: TestClient):
    po_id = _find_receivable_po_id(client)
    idem_key = f"mfg-grn-idem-{uuid.uuid4().hex[:8]}"
    headers = {**_headers("T001", "USR-06", "Warehouse / Receiving User"), "Idempotency-Key": idem_key}
    payload = {"poId": po_id, "plantId": "P01", "receivedQty": 1, "rejectedQty": 0, "qcResult": "pass"}

    first = client.post("/api/v1/inbound/receipts", json=payload, headers=headers)
    assert first.status_code == 201, first.text
    grn_count_after_first = len(client.app.state.store.get_table("goods_receipts"))

    replay = client.post("/api/v1/inbound/receipts", json=payload, headers=headers)
    assert replay.status_code == 201, replay.text
    assert replay.json()["data"]["grnNumber"] == first.json()["data"]["grnNumber"]
    assert len(client.app.state.store.get_table("goods_receipts")) == grn_count_after_first


def test_t002_margin_api_with_authorized_t002_user(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    store = client.app.state.store
    uid = f"USR-T002-{uuid.uuid4().hex[:6]}"
    tenants_tbl = store.get_table("tenants")
    added_t002_tenant = not any(str(t.get("tenant_id") or "") == "T002" for t in tenants_tbl)
    if added_t002_tenant:
        tenants_tbl.append({"tenant_id": "T002", "tenant_name": "Test Tenant 2", "status": "active"})
    store.users_by_id[uid] = {
        "user_id": uid,
        "tenant_id": "T002",
        "role": "Order Commitment Approver",
        "name": "T002 Approver",
    }
    store.user_plants_by_user_id[uid] = ["P01"]
    store.user_plants_by_user_tenant[f"{uid}:T002"] = ["P01"]
    try:
        monkeypatch.setenv("SCM_ENABLE_MFG_PLUGIN_ENDPOINTS", "true")
        monkeypatch.setenv("SCM_ENV", "development")
        monkeypatch.setenv("SCM_FINANCE_QUOTE_MARGIN_RULES", '{"T001": 12.5}')
        res_unconfigured = client.post(
            "/api/v1/manufacturing/quote-buildup",
            json={"quantity": 200},
            headers=_headers("T002", uid, "Order Commitment Approver"),
        )
        assert res_unconfigured.status_code == 200, res_unconfigured.text
        assert res_unconfigured.json()["data"]["costBuildup"]["marginStatus"] == "margin rule not configured"
        assert res_unconfigured.json()["data"]["costBuildup"]["recommendedQuoteTotal"] is None

        monkeypatch.setenv("SCM_FINANCE_QUOTE_MARGIN_RULES", '{"T001": 12.5, "T002": 15.0}')
        res_configured = client.post(
            "/api/v1/manufacturing/quote-buildup",
            json={"quantity": 200},
            headers=_headers("T002", uid, "Order Commitment Approver"),
        )
        assert res_configured.status_code == 200, res_configured.text
        cb = res_configured.json()["data"]["costBuildup"]
        assert cb["marginPct"] == 15.0
        assert cb["recommendedQuoteTotal"] is not None
    finally:
        store.users_by_id.pop(uid, None)
        store.user_plants_by_user_id.pop(uid, None)
        store.user_plants_by_user_tenant.pop(f"{uid}:T002", None)
        if added_t002_tenant:
            tenants_tbl[:] = [t for t in tenants_tbl if str(t.get("tenant_id") or "") != "T002"]


def test_no_breakdown_alert_on_scrap(client: TestClient):
    inv_res = client.get(
        "/api/v1/inventory/summary?plant_id=P01",
        headers=_headers("T001", "USR-06", "Warehouse / Receiving User"),
    )
    assert inv_res.status_code == 200
    mat = next(i for i in inv_res.json()["data"] if i["buckets"]["grossPhysicalOnHand"] >= 5)
    scrap = client.post(
        "/api/v1/warehouse/scrap",
        json={"materialId": mat["materialId"], "quantity": 1, "sourceBucket": "on_hand", "reason": "Handling dent", "plantId": "P01"},
        headers={**_headers("T001", "USR-06", "Warehouse / Receiving User"), "Idempotency-Key": f"mfg-scrap-{uuid.uuid4().hex[:8]}"},
    )
    assert scrap.status_code == 201, scrap.text
    assert "breakdownAlert" not in scrap.json()["data"]


def test_no_breakdown_alert_on_conditional_fg_receipt(client: TestClient):
    inv_res = client.get(
        "/api/v1/inventory/summary?plant_id=P01",
        headers=_headers("T001", "USR-06", "Warehouse / Receiving User"),
    )
    assert inv_res.status_code == 200
    mat = next(i for i in inv_res.json()["data"] if i["buckets"]["grossPhysicalOnHand"] >= 5)
    fg_cond = client.post(
        "/api/v1/warehouse/finished-goods/receive",
        json={"materialId": mat["materialId"], "quantity": 2, "qcResult": "conditional", "plantId": "P01"},
        headers={**_headers("T001", "USR-06", "Warehouse / Receiving User"), "Idempotency-Key": f"mfg-fg-{uuid.uuid4().hex[:8]}"},
    )
    assert fg_cond.status_code == 201, fg_cond.text
    assert "breakdownAlert" not in fg_cond.json()["data"]


def test_postgres_ncr_disables_sqlite_governance_fallback():
    import threading
    from app.data.postgres_store import PostgresPersistenceStore
    from app.middleware.context import HttpError, RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    pg = PostgresPersistenceStore.__new__(PostgresPersistenceStore)
    pg._db_lock = threading.RLock()
    pg._gov_db = object()

    class _MiniStore:
        def __init__(self, persistence):
            self.persistence = persistence

        def get_table(self, _name: str):
            return []

    ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-06",
        role="Warehouse / Receiving User",
        plant_id="P01",
        permissions={"grn.record"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    with pytest.raises(HttpError) as exc_info:
        mfg_svc.generate_ncr_and_capa(
            _MiniStore(pg),
            ctx,
            "P01",
            grn_id="GRN-PG-FALLBACK-1",
            rejected_lines=[{"grn_line_id": "L1", "material_id": "MAT-1", "rejected_qty": 1}],
        )
    assert exc_info.value.status_code == 500
    assert exc_info.value.code == "NCR_PERSISTENCE_UNAVAILABLE"


def test_postgres_ncr_unique_violation_retries_and_merges():
    import json
    import threading
    from contextlib import nullcontext
    import psycopg
    from app.data.postgres_store import PostgresPersistenceStore

    pg = PostgresPersistenceStore.__new__(PostgresPersistenceStore)
    pg._db_lock = threading.RLock()
    pg._gov_db = None

    state = {"select_calls": 0, "insert_calls": 0, "updated_lines": None}

    class _FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql: str, params=None):
            if "SELECT * FROM public.scm_ncr_drafts" in sql:
                state["select_calls"] += 1
            elif "INSERT INTO public.scm_ncr_drafts" in sql:
                state["insert_calls"] += 1
                raise psycopg.errors.UniqueViolation("duplicate key value violates unique constraint")
            elif "UPDATE public.scm_ncr_drafts" in sql:
                state["updated_lines"] = json.loads(params[0])

        def fetchone(self):
            if state["select_calls"] == 1:
                return None
            return {
                "ncr_id": "NCR-GRN-RACE-1",
                "tenant_id": "T001",
                "grn_id": "GRN-RACE-1",
                "revision": 1,
                "plant_id": "P01",
                "po_id": "PO-1",
                "supplier_id": "SUP-1",
                "lot_id": "LOT-1",
                "status": "DRAFT",
                "approved_by": None,
                "assigned_role": "Quality User",
                "supplier_notified": 0,
                "lines_json": json.dumps([{"grn_line_id": "L1", "material_id": "MAT-1", "rejected_qty": 2}]),
                "created_at": "2026-12-16T00:00:00Z",
                "updated_at": "2026-12-16T00:00:00Z",
            }

    class _FakeConn:
        def transaction(self):
            return nullcontext()

        def cursor(self, row_factory=None):
            return _FakeCursor()

    pg._get_conn = lambda: _FakeConn()

    res = pg.upsert_ncr_draft(
        tenant_id="T001",
        grn_id="GRN-RACE-1",
        plant_id="P01",
        po_id="PO-1",
        rejected_lines=[{"grn_line_id": "L2", "material_id": "MAT-2", "rejected_qty": 3}],
    )
    assert state["insert_calls"] == 1
    assert state["select_calls"] == 2
    assert res["ncr_id"] == "NCR-GRN-RACE-1"
    assert len(state["updated_lines"]) == 2


def test_phase_b_agent_prompts_embed_mfg_guardrails():
    import sys
    from pathlib import Path

    agent_root = str(Path(__file__).resolve().parents[1] / "agent")
    if agent_root not in sys.path:
        sys.path.insert(0, agent_root)

    from src.agent import prompts, prompts_allocation
    from src.agent.mfg_guardrails import MFG_SHARED_GUARDRAILS

    # Verify core prompts embed the shared manufacturing guardrails
    for prompt_text in (
        prompts.SYSTEM_PROMPT,
        prompts.INVENTORY_SYSTEM_PROMPT,
        prompts_allocation.ALLOCATION_SYSTEM_PROMPT,
    ):
        assert MFG_SHARED_GUARDRAILS in prompt_text
        assert "Absent is not zero" in prompt_text
        assert "Computed figures only" in prompt_text
        assert "Approval gates" in prompt_text

    # Verify all 5 specialist agent modules import and embed MFG_SHARED_GUARDRAILS
    backend_agent_src = Path(__file__).resolve().parents[1] / "agent" / "src" / "agents"
    for rel in (
        "rfq/agent.py",
        "copilot/agent.py",
        "communications/agent.py",
        "order_changes/service.py",
        "suppliers/agent.py",
    ):
        text = (backend_agent_src / rel).read_text(encoding="utf-8")
        assert "from src.agent.mfg_guardrails import MFG_SHARED_GUARDRAILS" in text, f"Import missing in {rel}"
        assert "MFG_SHARED_GUARDRAILS" in text, f"MFG_SHARED_GUARDRAILS missing in {rel}"


def test_mfg_guardrails_attribution_and_size():
    import sys
    from pathlib import Path

    agent_root = str(Path(__file__).resolve().parents[1] / "agent")
    if agent_root not in sys.path:
        sys.path.insert(0, agent_root)

    from src.agent.mfg_guardrails import MFG_ATTRIBUTION, MFG_SHARED_GUARDRAILS

    assert "Derived from Claude for Manufacturing v1.0.1, Anthropic, Apache License 2.0" in MFG_ATTRIBUTION
    assert "LICENSE" in MFG_ATTRIBUTION
    assert len(MFG_SHARED_GUARDRAILS) <= 1500


def test_contract_mappers_supplier_bid_supplier_caused_and_intake_form():
    import sys
    from pathlib import Path

    agent_root = str(Path(__file__).resolve().parents[1] / "agent")
    if agent_root not in sys.path:
        sys.path.insert(0, agent_root)

    from src.agent.mfg_guardrails import (
        map_intake_form_to_extracted_fields,
        map_supplier_bid_to_quote,
        validate_supplier_caused_flag,
    )

    # 1. supplier-bid -> supplier_quotes (missing fields stay None, never 0)
    mapped_bid = map_supplier_bid_to_quote(
        {
            "event_ref": "RFQ-100",
            "bid_ref": "RFQ-100/SUP-1/1",
            "supplier_id": "SUP-1",
            "supplier_name": "Acme Metals",
            "currency": "INR",
            "breaks": [{"quantity": 100, "uom": "ea", "unit_price": None, "lead_time_production": "10d", "source_ref": "bid.pdf#p1"}],
        }
    )
    assert mapped_bid["rfq_id"] == "RFQ-100"
    assert mapped_bid["unit_price"] is None
    assert "unit_price" in mapped_bid["fields_missing"]
    assert "moq" in mapped_bid["fields_missing"]
    assert mapped_bid["source_ref"] == "bid.pdf#p1"

    # 2. supplier-caused-flag requires named approved_by before sourcing action
    blocked = validate_supplier_caused_flag(
        {
            "ncr_ref": "NCR-1",
            "part_number": "PN-100",
            "supplier_id": "SUP-1",
            "determination": "supplier_caused",
            "evidence_for": ["lot cert mismatch"],
            "evidence_against": [],
            "approved_by": None,
        }
    )
    assert blocked["sourcingAllowed"] is False
    assert blocked["reason"] == "SUPPLIER_CAUSED_APPROVAL_REQUIRED"

    allowed = validate_supplier_caused_flag(
        {
            "ncr_ref": "NCR-1",
            "part_number": "PN-100",
            "supplier_id": "SUP-1",
            "determination": "supplier_caused",
            "evidence_for": ["lot cert mismatch"],
            "evidence_against": [],
            "approved_by": "Priya Nair (Quality Lead)",
        }
    )
    assert allowed["sourcingAllowed"] is True
    assert allowed["approved_by"] == "Priya Nair (Quality Lead)"

    # 3. intake-form -> extracted_fields with source_ref per field
    intake_mapped = map_intake_form_to_extracted_fields(
        {
            "site": "P01",
            "customer": "Apex Auto",
            "received_at": "2026-12-16T09:00:00Z",
            "payment": None,
            "field_sources": {"site": "email#body", "customer": "rfq.pdf#p1"},
            "ambiguous_fields": [{"field": "response_deadline", "values": ["2026-12-20", "2026-12-22"]}],
        }
    )
    assert intake_mapped["extracted_fields"]["customer"] == {"value": "Apex Auto", "source_ref": "rfq.pdf#p1"}
    assert "payment" in intake_mapped["missing_fields"]
    assert intake_mapped["extracted_fields"]["payment"]["value"] is None
    assert "received_at" in intake_mapped["untraced_fields"]
    assert len(intake_mapped["ambiguous_fields"]) == 1


def test_rfq_guardrails_fixed_bid_drawing_mismatch_single_source_and_recommend_only():
    import sys
    from pathlib import Path

    agent_root = str(Path(__file__).resolve().parents[1] / "agent")
    if agent_root not in sys.path:
        sys.path.insert(0, agent_root)

    from src.agent.mfg_guardrails import evaluate_rfq_bid_guardrails

    # Single-source + fixed format + recommend-only
    single = evaluate_rfq_bid_guardrails(
        [{"quoteId": "Q-1", "supplierId": "SUP-1", "unitPrice": 120.0, "landedCost": 125.0, "leadTimeDays": 7, "partRevision": "Rev C", "sourceRef": "q1.pdf#p1"}],
        expected_drawing_revision="Rev C",
    )
    assert single["bidResponseFormat"] == "fixed-v1"
    assert single["singleSourceFlag"] is True
    assert single["recommendationOnly"] is True
    assert single["requiresHumanApproval"] is True
    assert single["stopped"] is False

    # Drawing-revision mismatch stops recommendation
    mismatch = evaluate_rfq_bid_guardrails(
        [{"quoteId": "Q-1", "supplierId": "SUP-1", "unitPrice": 120.0, "landedCost": 125.0, "leadTimeDays": 7, "partRevision": "Rev B", "sourceRef": "q1.pdf#p1"}],
        expected_drawing_revision="Rev C",
    )
    assert mismatch["stopped"] is True
    assert mismatch["drawingRevisionMismatch"] is True
    assert mismatch["stopReason"] == "DRAWING_REVISION_MISMATCH"


def test_communications_grounding_rejects_untraced_numbers():
    import sys
    from pathlib import Path

    agent_root = str(Path(__file__).resolve().parents[1] / "agent")
    if agent_root not in sys.path:
        sys.path.insert(0, agent_root)

    from src.agents.communications.grounding import check_grounding

    facts = {"order_id": "SO-100", "po_number": "PO-999", "items": [{"product": "Bolt", "quantity": 500}]}
    assert check_grounding("Order SO-100 (PO-999) for 500 units is ready.", facts) == []
    problems = check_grounding("Order SO-100 (PO-999) for 9999 units is ready.", facts)
    assert problems, "Untraced number 9999 must be rejected by grounding check"


def test_missing_or_stale_input_yields_warning_never_zero():
    from app.middleware.context import RequestContext
    from app.services import manufacturing_plugin_service as mfg_svc

    ctx = RequestContext(
        tenant_id="T001",
        user_id="USR-03",
        role="Order Commitment Approver",
        plant_id="P01",
        permissions={"platform.dashboard.view"},
        allowed_plants={"P01"},
        allowed_tenants={"T001"},
    )
    pulse = mfg_svc.compute_morning_plant_pulse(None, ctx, "P01")
    assert pulse["kpis"]["oeePct"] is None
    assert pulse["kpis"]["availabilityPct"] is None
    assert pulse["kpis"]["performancePct"] is None
    assert pulse["kpis"]["qualityPct"] is None
    assert any("absent-is-not-zero" in n.lower() or "missing" in n.lower() for n in pulse["notes"])


def test_record_receipt_returns_201_with_warning_when_ncr_persistence_unavailable(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    from app.middleware.context import HttpError
    from app.services import manufacturing_plugin_service as mfg_svc

    def _unavailable(*args, **kwargs):
        raise HttpError(500, "NCR_PERSISTENCE_UNAVAILABLE", "PostgreSQL NCR persistence is unavailable.")

    monkeypatch.setattr(mfg_svc, "generate_ncr_and_capa", _unavailable)
    po_id = _find_receivable_po_id(client)
    before_count = len(client.app.state.store.get_table("workflow_exceptions"))
    rec = client.post(
        "/api/v1/inbound/receipts",
        json={"poId": po_id, "plantId": "P01", "receivedQty": 2, "rejectedQty": 1, "qcResult": "fail"},
        headers={**_headers("T001", "USR-06", "Warehouse / Receiving User"), "Idempotency-Key": f"mfg-grn-ncr-unavail-{uuid.uuid4().hex[:8]}"},
    )
    assert rec.status_code == 201, rec.text
    data = rec.json()["data"]
    assert data["grnNumber"]
    warnings = data.get("postReceiptWarnings") or []
    assert len(warnings) == 1
    assert warnings[0]["code"] == "POST_RECEIPT_DOCUMENT_OR_NCR_FAILED"
    after_excs = client.app.state.store.get_table("workflow_exceptions")
    assert len(after_excs) == before_count + 1


def test_manufacturing_endpoints_return_404_when_flag_off_and_receipt_ncr_still_active(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("SCM_ENABLE_MFG_PLUGIN_ENDPOINTS", raising=False)
    assert client.get("/api/v1/manufacturing/skills", headers=_headers()).status_code == 404
    assert client.post("/api/v1/manufacturing/morning-pulse", json={"plantId": "P01"}, headers=_headers()).status_code == 404
    assert client.post("/api/v1/manufacturing/breakdown-diagnosis", json={"plantId": "P01"}, headers=_headers()).status_code == 404
    assert client.post("/api/v1/manufacturing/ncr-capa", json={"plantId": "P01"}, headers=_headers()).status_code == 404
    assert client.post("/api/v1/manufacturing/quote-buildup", json={"quantity": 200}, headers=_headers()).status_code == 404

    # Receipt NCR draft must still be created when the standalone flag is off
    po_id = _find_receivable_po_id(client)
    rec = client.post(
        "/api/v1/inbound/receipts",
        json={"poId": po_id, "plantId": "P01", "receivedQty": 2, "rejectedQty": 1, "qcResult": "fail"},
        headers={**_headers("T001", "USR-06", "Warehouse / Receiving User"), "Idempotency-Key": f"mfg-flag-off-grn-{uuid.uuid4().hex[:8]}"},
    )
    assert rec.status_code == 201, rec.text
    data = rec.json()["data"]
    assert "ncrCapa" in data
    assert data["ncrCapa"]["ncrs"][0]["status"] == "DRAFT"
    grn_id = data["grnNumber"]

    # Non-flagged read endpoints must surface the DRAFT NCR even when SCM_ENABLE_MFG_PLUGIN_ENDPOINTS is off
    list_res = client.get(
        "/api/v1/inbound/ncr-drafts?plant_id=P01",
        headers=_headers("T001", "USR-06", "Warehouse / Receiving User"),
    )
    assert list_res.status_code == 200, list_res.text
    drafts = list_res.json()["data"]["ncrs"]
    assert any(d["grnId"] == grn_id and d["status"] == "DRAFT" for d in drafts)

    detail_res = client.get(
        f"/api/v1/inbound/receipts/{grn_id}/ncr-draft",
        headers=_headers("T001", "USR-06", "Warehouse / Receiving User"),
    )
    assert detail_res.status_code == 200, detail_res.text
    detail = detail_res.json()["data"]
    assert detail["grnId"] == grn_id
    assert detail["status"] == "DRAFT"
    assert detail["assignedRole"] == "Quality User"

    # Quality User must also be able to read the DRAFT NCRs (holds grn.view)
    store = client.app.state.store
    qual_uid = f"USR-QUAL-{uuid.uuid4().hex[:6]}"
    store.users_by_id[qual_uid] = {
        "user_id": qual_uid,
        "tenant_id": "T001",
        "role": "Quality User",
        "name": "Quality Reviewer",
    }
    store.user_plants_by_user_id[qual_uid] = ["P01"]
    store.user_plants_by_user_tenant[f"{qual_uid}:T001"] = ["P01"]
    try:
        qual_list = client.get(
            "/api/v1/inbound/ncr-drafts?plant_id=P01",
            headers=_headers("T001", qual_uid, "Quality User"),
        )
        assert qual_list.status_code == 200, qual_list.text
        assert any(d["grnId"] == grn_id and d["status"] == "DRAFT" for d in qual_list.json()["data"]["ncrs"])

        qual_detail = client.get(
            f"/api/v1/inbound/receipts/{grn_id}/ncr-draft",
            headers=_headers("T001", qual_uid, "Quality User"),
        )
        assert qual_detail.status_code == 200, qual_detail.text
        assert qual_detail.json()["data"]["grnId"] == grn_id
    finally:
        store.users_by_id.pop(qual_uid, None)
        store.user_plants_by_user_id.pop(qual_uid, None)
        store.user_plants_by_user_tenant.pop(f"{qual_uid}:T001", None)
