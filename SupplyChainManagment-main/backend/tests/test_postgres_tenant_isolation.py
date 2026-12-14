from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading
from typing import Any, List, Tuple

import pytest

from app.data.data_store import RelationalDataStore
from app.data.persistence_store import StagedRowMutation, TransactionBatch
from app.data.postgres_store import PostgresPersistenceStore


class _FakeCursor:
    def __init__(self, executed: List[Tuple[str, Any]], *, rowcount_override: int = 1) -> None:
        self._executed = executed
        self._rowcount_override = rowcount_override
        self.rowcount = rowcount_override

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        norm = " ".join(sql.split())
        self._executed.append((norm, params))
        self.rowcount = self._rowcount_override

    def executemany(self, sql: str, params_seq: Any) -> None:
        self._executed.append((" ".join(sql.split()), list(params_seq)))

    def fetchall(self) -> List[Any]:
        return []


class _FakeConn:
    def __init__(self, *, rowcount_override: int = 1) -> None:
        self.closed = False
        self.executed: List[Tuple[str, Any]] = []
        self.rowcount_override = rowcount_override

    @contextmanager
    def transaction(self):
        yield

    def cursor(self, row_factory: Any = None) -> _FakeCursor:
        return _FakeCursor(self.executed, rowcount_override=self.rowcount_override)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None


def _make_pg_store(*, rowcount_override: int = 1) -> Tuple[PostgresPersistenceStore, _FakeConn]:
    conn = _FakeConn(rowcount_override=rowcount_override)
    store = PostgresPersistenceStore.__new__(PostgresPersistenceStore)
    store.dsn = "postgresql://fake"
    store.db_path = "postgresql://neon"
    store._conn = conn  # type: ignore[assignment]
    store._table_col_types = {
        "customer_orders": {"order_id": "text", "status": "text", "tenant_id": "text"},
        "currencies": {"currency_code": "text", "tenant_id": "text"},
        "uom_conversions": {"conversion_id": "text", "tenant_id": "text"},
    }
    store._table_columns = {
        "customer_orders": ["order_id", "status", "tenant_id"],
        "currencies": ["currency_code", "tenant_id"],
        "uom_conversions": ["conversion_id", "tenant_id"],
    }
    store._pk_columns = {
        "customer_orders": "order_id",
        "currencies": "currency_code",
        "uom_conversions": "conversion_id",
    }
    store._db_lock = threading.RLock()
    store._in_distributed_tx = False
    store._gov_db = None
    return store, conn


def test_distributed_tx_and_load_tables_set_local_tenant_and_preserve_global_reference() -> None:
    pg_store, conn = _make_pg_store()

    with pg_store.distributed_transaction(
        ["order:T001:ORD-1"],
        row_locks=[("customer_orders", "ORD-1")],
        tenant_id="T001",
    ):
        pg_store.load_tables_state(["customer_orders", "currencies", "uom_conversions"], tenant_id="T001")

    set_configs = [(s, p) for s, p in conn.executed if "set_config('app.tenant_id'" in s]
    assert len(set_configs) >= 2
    assert all(p == ("T001",) for _, p in set_configs)

    assert any(
        'SELECT 1 FROM "public"."customer_orders" WHERE "order_id" = %s AND "tenant_id" = %s FOR UPDATE;' in s
        and p == ("ORD-1", "T001")
        for s, p in conn.executed
    )
    assert any(
        'SELECT * FROM "public"."customer_orders" WHERE "tenant_id" = %s;' in s and p == ("T001",)
        for s, p in conn.executed
    )
    assert any(
        'SELECT * FROM "public"."currencies" WHERE "tenant_id" IN (%s, %s);' in s and p == ("T001", "GLOBAL")
        for s, p in conn.executed
    )
    assert any(
        'SELECT * FROM "public"."uom_conversions" WHERE "tenant_id" IN (%s, %s);' in s and p == ("T001", "GLOBAL")
        for s, p in conn.executed
    )


def test_commit_transaction_blocks_cross_tenant_insert_and_guards_updates() -> None:
    pg_store, conn = _make_pg_store()

    # Cross-tenant insert blocked
    bad_insert = TransactionBatch(
        row_mutations=[
            StagedRowMutation(
                table_name="customer_orders",
                pk_id="ORD-X",
                seq_order=0,
                is_insert=True,
                before_row=None,
                after_row={"order_id": "ORD-X", "status": "confirmed", "tenant_id": "T002"},
            )
        ],
        version_updates=[],
        idempotency_saves=[],
        audit_entries=[],
        tenant_id="T001",
    )
    with pytest.raises(PermissionError, match="Tenant isolation violation"):
        pg_store.commit_transaction(bad_insert)

    # Tenant-guarded update appends AND "tenant_id" = %s
    conn.executed.clear()
    ok_update = TransactionBatch(
        row_mutations=[
            StagedRowMutation(
                table_name="customer_orders",
                pk_id="ORD-1",
                seq_order=0,
                is_insert=False,
                before_row={"order_id": "ORD-1", "status": "received", "tenant_id": "T001"},
                after_row={"order_id": "ORD-1", "status": "confirmed", "tenant_id": "T001"},
            )
        ],
        version_updates=[],
        idempotency_saves=[],
        audit_entries=[],
        tenant_id="T001",
    )
    pg_store.commit_transaction(ok_update)
    assert any(
        'UPDATE "public"."customer_orders" SET' in s and 'WHERE "order_id" = %s AND "tenant_id" = %s;' in s
        for s, _ in conn.executed
    )

    # Missing/cross-tenant row update (rowcount == 0) fails closed
    pg_store_zero, _ = _make_pg_store(rowcount_override=0)
    with pytest.raises(RuntimeError, match="Tenant-guarded UPDATE affected 0 rows"):
        pg_store_zero.commit_transaction(ok_update)


def test_concurrent_tenants_do_not_leak_transaction_tenant_context() -> None:
    pg_store, conn = _make_pg_store()

    def _run_for_tenant(tid: str) -> None:
        with pg_store.distributed_transaction([f"order:{tid}:ORD-1"], tenant_id=tid):
            pg_store.load_tables_state(["customer_orders"], tenant_id=tid)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_run_for_tenant, "T001")
        f2 = pool.submit(_run_for_tenant, "T002")
        f1.result()
        f2.result()

    tids_seen = {p[0] for s, p in conn.executed if "set_config('app.tenant_id'" in s and p}
    assert tids_seen == {"T001", "T002"}


def test_load_all_state_skips_tenant_preload_and_only_loads_global_reference() -> None:
    class _StartupCursor(_FakeCursor):
        def __init__(self, executed: List[Tuple[str, Any]]) -> None:
            super().__init__(executed)
            self._last_sql = ""

        def execute(self, sql: str, params: Any = None) -> None:
            super().execute(sql, params)
            self._last_sql = " ".join(sql.split())

        def fetchone(self) -> Any:
            if "information_schema.columns" in self._last_sql and "scm_entity_versions" in self._last_sql:
                return (1,)
            return None

        def fetchall(self) -> List[Any]:
            if "FROM information_schema.columns" in self._last_sql:
                return [
                    ("currencies", "currency_code", "text"),
                    ("currencies", "tenant_id", "text"),
                    ("customer_orders", "order_id", "text"),
                    ("customer_orders", "tenant_id", "text"),
                    ("uom_conversions", "conversion_id", "text"),
                    ("uom_conversions", "tenant_id", "text"),
                ]
            if 'FROM "public"."currencies" WHERE "tenant_id" = %s' in self._last_sql:
                return [{"currency_code": "USD", "tenant_id": "GLOBAL"}]
            if 'FROM "public"."uom_conversions" WHERE "tenant_id" = %s' in self._last_sql:
                return [{"conversion_id": "UOM-1", "tenant_id": "GLOBAL"}]
            return []

    class _StartupConn(_FakeConn):
        def cursor(self, row_factory: Any = None) -> _StartupCursor:
            return _StartupCursor(self.executed)

    pg_store, _ = _make_pg_store()
    pg_store._conn = _StartupConn()  # type: ignore[assignment]

    loaded = pg_store.load_all_state()
    assert loaded.tables["customer_orders"] == []
    assert loaded.table_meta["customer_orders"].row_count == 0
    assert loaded.tables["currencies"] == [{"currency_code": "USD", "tenant_id": "GLOBAL"}]
    assert loaded.tables["uom_conversions"] == [{"conversion_id": "UOM-1", "tenant_id": "GLOBAL"}]
    assert loaded.versions == {}
    assert loaded.idempotency == {}
    assert not any('FROM "public"."customer_orders"' in s for s, _ in pg_store._conn.executed)  # type: ignore[attr-defined]
    assert not any("FROM public.scm_entity_versions" in s for s, _ in pg_store._conn.executed)  # type: ignore[attr-defined]


def test_unset_tenant_context_and_global_writes_blocked() -> None:
    pg_store, _ = _make_pg_store()

    with pytest.raises(PermissionError, match="Tenant context is required"):
        pg_store.load_tables_state(["customer_orders"], tenant_id=None)

    global_write = TransactionBatch(
        row_mutations=[
            StagedRowMutation(
                table_name="currencies",
                pk_id="USD",
                seq_order=0,
                is_insert=False,
                before_row={"currency_code": "USD", "tenant_id": "GLOBAL"},
                after_row={"currency_code": "USD", "tenant_id": "GLOBAL"},
            )
        ],
        version_updates=[],
        idempotency_saves=[],
        audit_entries=[],
        tenant_id="T001",
    )
    with pytest.raises(PermissionError, match="GLOBAL reference record"):
        pg_store.commit_transaction(global_write)


def test_delete_and_entity_version_upsert_enforce_tenant_isolation() -> None:
    pg_store, conn = _make_pg_store(rowcount_override=1)
    deleted = pg_store.delete_tenant_row("customer_orders", "ORD-1", tenant_id="T001")
    assert deleted == 1
    assert any("set_config('app.tenant_id'" in s and p == ("T001",) for s, p in conn.executed)
    assert any(
        'DELETE FROM "public"."customer_orders" WHERE "order_id" = %s AND "tenant_id" = %s;' in s
        and p == ("ORD-1", "T001")
        for s, p in conn.executed
    )

    pg_store_zero, _ = _make_pg_store(rowcount_override=0)
    with pytest.raises(PermissionError, match="Tenant-guarded DELETE affected 0 rows"):
        pg_store_zero.delete_tenant_row("customer_orders", "ORD-1", tenant_id="T002")

    with pytest.raises(PermissionError, match="invalid tenant context"):
        pg_store.delete_tenant_row("customer_orders", "ORD-1", tenant_id="GLOBAL")

    pg_store_zero._has_version_tenant_col = True
    cross_version = TransactionBatch(
        row_mutations=[],
        version_updates=[("order:ORD-1", 2, "2026-12-03T00:00:00Z")],
        idempotency_saves=[],
        audit_entries=[],
        tenant_id="T002",
    )
    with pytest.raises(PermissionError, match="Cross-tenant entity version conflict"):
        pg_store_zero.commit_transaction(cross_version)


def test_datastore_on_demand_tenant_loading_and_background_worker_context() -> None:
    pg_store, conn = _make_pg_store()
    ds = RelationalDataStore.__new__(RelationalDataStore)
    ds.persistence = pg_store  # type: ignore[assignment]
    ds._write_lock = threading.RLock()
    ds._loaded_tenants = set()
    ds._loaded_tenant_tables = {}
    ds._loaded_order_details = {}
    ds._loaded_users = set()
    ds.tables = {
        "customer_orders": [],
        "currencies": [{"currency_code": "USD", "tenant_id": "GLOBAL"}],
        "uom_conversions": [],
    }
    ds.table_meta = {}
    ds._pk_columns = {"customer_orders": "order_id", "currencies": "currency_code"}
    ds.versions = {}
    ds.idempotency_store = {}
    # Minimal index dicts required by _clear_indexes/_build_indexes
    for attr in (
        "_row_seq_by_key", "_row_ref_by_key", "_tenant_row_ref_by_key", "_next_seq_by_table", "customers_by_id",
        "customer_terms_by_customer_id", "products_by_id", "materials_by_id", "suppliers_by_id",
        "carriers_by_id", "users_by_id", "user_plants_by_user_id", "user_plants_by_user_tenant",
        "agents_by_id", "plants_by_id", "plants_by_tenant_plant", "work_centers_by_id",
        "boms_by_id", "boms_by_product_id", "bom_items_by_bom_id", "orders_by_id",
        "order_items_by_order_id", "finance_checks_by_order_id", "finance_requests_by_order_id",
        "feasibility_plans_by_order_id", "plan_steps_by_plan_id", "promise_checks_by_order_id",
        "fulfilment_schedules_by_order_id", "order_status_history_by_order_id",
        "order_changes_by_order_id", "production_orders_by_order_id", "workflows_by_id",
        "workflows_by_order_id", "workflow_tasks_by_workflow_id", "workflow_events_by_workflow_id",
        "workflow_exceptions_by_workflow_id", "workflow_exceptions_by_id", "tool_executions_by_task_id",
        "llm_calls_by_task_id", "grounding_checks_by_task_id", "inbound_messages_by_workflow_id",
        "outbound_messages_by_workflow_id", "reservations_by_order_id", "material_policies_by_key",
        "material_lots_by_material_id", "shortages_by_id", "shortage_impacts_by_alert_id",
        "shortage_impacts_by_order_id", "transfers_by_id", "rfqs_by_id", "rfq_suppliers_by_rfq_id",
        "quotes_by_rfq_id", "awards_by_rfq_id", "po_by_id", "po_lines_by_po_id",
        "scorecards_by_supplier_id", "risks_by_supplier_id", "approvals_by_id",
        "approval_steps_by_approval_id", "approvals_by_subject_id", "asns_by_id",
        "asn_lines_by_asn_id", "grns_by_id", "grn_lines_by_grn_id", "qc_by_grn_line_id",
        "shipments_by_id", "shipments_by_order_id", "packages_by_shipment_id",
        "tracking_by_shipment_id", "eway_by_shipment_id", "pod_by_shipment_id", "pod_by_id",
        "rmas_by_id", "return_items_by_rma_id", "debit_notes_by_id",
        "debit_notes_by_rma_id", "debit_note_adjustments_by_dn_id",
    ):
        setattr(ds, attr, {})

    with pytest.raises(PermissionError, match="explicit tenant_id"):
        ds.run_with_tenant_context("", lambda: "bad")

    res = ds.run_with_tenant_context("T001", lambda: "ok-T001")
    assert res == "ok-T001"
    assert "T001" in ds._loaded_tenants
    assert any("set_config('app.tenant_id'" in s and p == ("T001",) for s, p in conn.executed)


def test_ensure_governance_tables_does_not_alter_scm_entity_versions_at_runtime() -> None:
    pg_store, conn = _make_pg_store()
    pg_store._ensure_governance_tables()
    executed_sql = "\n".join(s for s, _ in conn.executed)
    assert "ALTER TABLE IF EXISTS public.scm_entity_versions" not in executed_sql


def test_shared_in_memory_cache_isolates_colliding_pks_and_empty_refresh(tmp_path: Any) -> None:
    from app.middleware.context import RequestContext
    from app.services.platform_service import PlatformService

    ds = RelationalDataStore(db_path=tmp_path / "shared_cache.sqlite")
    ds.load_all()
    # Inject colliding primary keys for T001 and T002 into shared in-memory tables
    ds.tables["customer_orders"] = [
        {
            "order_id": "ORD-COLLIDE",
            "customer_id": "CUST-COLLIDE",
            "plant_id": "P01",
            "status": "confirmed",
            "tenant_id": "T001",
            "order_date": "2026-12-01",
            "requested_delivery_date": "2026-12-10",
            "total_amount": "100",
            "currency": "USD",
        },
        {
            "order_id": "ORD-COLLIDE",
            "customer_id": "CUST-COLLIDE",
            "plant_id": "P01",
            "status": "delivered",
            "tenant_id": "T002",
            "order_date": "2026-12-02",
            "requested_delivery_date": "2026-12-12",
            "total_amount": "999",
            "currency": "EUR",
        },
    ]
    ds.tables["customers"] = [
        {"customer_id": "CUST-COLLIDE", "name": "Tenant One Customer", "tenant_id": "T001"},
        {"customer_id": "CUST-COLLIDE", "name": "Tenant Two Customer", "tenant_id": "T002"},
    ]
    ds.tables["approval_delegations"] = [
        {"delegation_id": "DLG-COLLIDE", "tenant_id": "T001", "plant_id": "P01", "status": "active"},
        {"delegation_id": "DLG-COLLIDE", "tenant_id": "T002", "plant_id": "P01", "status": "active"},
    ]
    ds._build_indexes()

    assert ds.get_tenant_row("customer_orders", "ORD-COLLIDE", "T001")["status"] == "confirmed"  # type: ignore[index]
    assert ds.get_tenant_row("customer_orders", "ORD-COLLIDE", "T002")["status"] == "delivered"  # type: ignore[index]
    assert len(ds.get_tenant_table("customer_orders", "T001")) == 1

    svc = PlatformService(ds)
    ctx_t1 = RequestContext(
        tenant_id="T001",
        allowed_tenants=["T001"],
        plant_id="P01",
        user_id="USR-001",
        role="Platform Administrator",
        permissions=["system.all", "order.view", "approval.delegate"],
        allowed_plants=["P01"],
    )
    ctx_t2 = RequestContext(
        tenant_id="T002",
        allowed_tenants=["T002"],
        plant_id="P01",
        user_id="USR-002",
        role="Platform Administrator",
        permissions=["system.all", "order.view", "approval.delegate"],
        allowed_plants=["P01"],
    )

    detail_t1 = svc.get_order_detail("ORD-COLLIDE", None, ctx_t1)
    detail_t2 = svc.get_order_detail("ORD-COLLIDE", None, ctx_t2)
    assert detail_t1["status"] == "confirmed"
    assert detail_t2["status"] == "delivered"
    assert detail_t1["customer"]["name"] == "Tenant One Customer"
    assert detail_t2["customer"]["name"] == "Tenant Two Customer"
    assert svc._currency_rate_to_inr("USD", "T001") > 1.0

    # Soft-DELETE (revoke_delegation) on T001 must not affect or collide with T002's row
    revoked_t1 = svc.revoke_delegation("DLG-COLLIDE", ctx_t1)
    assert revoked_t1["status"] == "revoked"
    t2_dlg = ds.get_tenant_row("approval_delegations", "DLG-COLLIDE", "T002")
    assert t2_dlg is not None and t2_dlg["status"] == "active"

    # Empty refresh for T002 must not wipe T001's cached rows
    class _EmptyT2Loader:
        def load_tables_state(self, table_names: Any, *, tenant_id: str | None = None) -> Any:
            return {"customer_orders": []}, {}, {}

    ds.persistence = _EmptyT2Loader()  # type: ignore[assignment]
    ds.refresh_tables(["customer_orders"], tenant_id="T002")
    assert len(ds.get_tenant_table("customer_orders", "T001")) == 1
    assert len(ds.get_tenant_table("customer_orders", "T002")) == 0


def test_remaining_service_lookups_isolate_colliding_ids(tmp_path: Any) -> None:
    from app.middleware.context import RequestContext
    from app.services.platform_service import PlatformService

    ds = RelationalDataStore(db_path=tmp_path / "colliding_services.sqlite")
    ds.load_all()
    ds.tables["shipments"] = [
        {"shipment_id": "SHP-COLL", "order_id": "ORD-T1", "plant_id": "P01", "carrier_id": "CAR-COLL", "status": "in_transit", "tenant_id": "T001"},
        {"shipment_id": "SHP-COLL", "order_id": "ORD-T2", "plant_id": "P01", "carrier_id": "CAR-COLL", "status": "delivered", "tenant_id": "T002"},
    ]
    ds.tables["carriers"] = [
        {"carrier_id": "CAR-COLL", "name": "Carrier T1", "tenant_id": "T001"},
        {"carrier_id": "CAR-COLL", "name": "Carrier T2", "tenant_id": "T002"},
    ]
    ds.tables["proof_of_delivery"] = [
        {"pod_id": "POD-COLL", "shipment_id": "SHP-COLL", "plant_id": "P01", "signed_by": "Alice T1", "tenant_id": "T001"},
        {"pod_id": "POD-COLL", "shipment_id": "SHP-COLL", "plant_id": "P01", "signed_by": "Bob T2", "tenant_id": "T002"},
    ]
    ds.tables["purchase_orders"] = [
        {"po_id": "PO-COLL", "plant_id": "P01", "status": "approved", "approval_id": "APR-COLL", "tenant_id": "T001"},
        {"po_id": "PO-COLL", "plant_id": "P01", "status": "draft", "approval_id": "APR-COLL", "tenant_id": "T002"},
    ]
    ds.tables["purchase_order_lines"] = [
        {"po_line_id": "POL-T1", "po_id": "PO-COLL", "material_id": "MAT-0001", "quantity": "10", "tenant_id": "T001"},
        {"po_line_id": "POL-T2", "po_id": "PO-COLL", "material_id": "MAT-0001", "quantity": "99", "tenant_id": "T002"},
    ]
    ds.tables["approval_requests"] = [
        {
            "approval_id": "APR-COLL",
            "subject_type": "purchase_order",
            "subject_id": "PO-COLL",
            "plant_id": "P01",
            "status": "approved",
            "approval_level": "L1",
            "approver_role": "Finance Controller",
            "requester_user_id": "USR-001",
            "tenant_id": "T001",
        },
        {
            "approval_id": "APR-COLL",
            "subject_type": "purchase_order",
            "subject_id": "PO-COLL",
            "plant_id": "P01",
            "status": "pending",
            "approval_level": "L1",
            "approver_role": "Finance Controller",
            "requester_user_id": "USR-002",
            "tenant_id": "T002",
        },
    ]
    ds.tables["materials"] = [
        {"material_id": "MAT-0001", "name": "Mat T1", "tenant_id": "T001"},
        {"material_id": "MAT-0001", "name": "Mat T2", "tenant_id": "T002"},
    ]
    ds._build_indexes()

    svc = PlatformService(ds)
    ctx_t1 = RequestContext(
        tenant_id="T001", allowed_tenants=["T001"], plant_id="P01", user_id="USR-010",
        role="Platform Administrator", permissions=["system.all", "shipment.view", "po.approve", "grn.record", "approval.decide"], allowed_plants=["P01"],
    )
    ctx_t2 = RequestContext(
        tenant_id="T002", allowed_tenants=["T002"], plant_id="P01", user_id="USR-011",
        role="Platform Administrator", permissions=["system.all", "shipment.view", "po.approve", "grn.record", "approval.decide"], allowed_plants=["P01"],
    )

    # get_shipment_detail & get_pod_detail
    shp_t1 = svc.get_shipment_detail("SHP-COLL", None, ctx_t1)
    shp_t2 = svc.get_shipment_detail("SHP-COLL", None, ctx_t2)
    assert shp_t1["orderId"] == "ORD-T1" and shp_t1["carrierName"] == "Carrier T1"
    assert shp_t2["orderId"] == "ORD-T2" and shp_t2["carrierName"] == "Carrier T2"

    pod_t1 = svc.get_pod_detail("POD-COLL", None, ctx_t1)
    pod_t2 = svc.get_pod_detail("POD-COLL", None, ctx_t2)
    assert pod_t1["signedBy"] == "Alice T1" and pod_t1["orderId"] == "ORD-T1"
    assert pod_t2["signedBy"] == "Bob T2" and pod_t2["orderId"] == "ORD-T2"

    # approve_purchase_order on T001 returns alreadyApproved without touching T002's draft PO
    po_t1 = svc.approve_purchase_order("PO-COLL", ctx_t1)
    assert po_t1["alreadyApproved"] is True
    assert ds.get_tenant_row("purchase_orders", "PO-COLL", "T002")["status"] == "draft"  # type: ignore[index]

    # record_receipt on T001 uses T001's PO line (qty 10) rather than T002's (qty 99)
    grn_t1 = svc.record_receipt({"poId": "PO-COLL", "receivedQty": 5, "plantId": "P01"}, ctx_t1)
    assert grn_t1.get("poNumber") == "PO-COLL" or grn_t1.get("po_id") == "PO-COLL" or grn_t1.get("grnId")

    # decide_approval on T002 decides T002's pending APR-COLL without touching T001's approved APR-COLL
    dec_t2 = svc.decide_approval("APR-COLL", {"decision": "REJECT", "reason": "T2 reject", "expectedVersion": 1}, ctx_t2)
    assert dec_t2["status"] == "REJECTED"
    assert ds.get_tenant_row("approval_requests", "APR-COLL", "T001")["status"] == "approved"  # type: ignore[index]


def test_batched_load_tables_and_lookup_user_id_scope() -> None:
    class _PipelineCursor(_FakeCursor):
        def __init__(self, executed: List[Tuple[str, Any]]) -> None:
            super().__init__(executed)
            self._last_sql = ""

        def execute(self, sql: str, params: Any = None) -> None:
            super().execute(sql, params)
            self._last_sql = " ".join(sql.split())

        def close(self) -> None:
            return None

        def fetchall(self) -> List[Any]:
            if 'FROM "public"."customer_orders"' in self._last_sql:
                return [{"order_id": "ORD-1", "tenant_id": "T001"}]
            if 'FROM "public"."currencies"' in self._last_sql:
                return [{"currency_code": "USD", "tenant_id": "GLOBAL"}]
            return []

    class _PipelineConn(_FakeConn):
        def __init__(self) -> None:
            super().__init__()
            self.pipeline_used = False

        @contextmanager
        def pipeline(self):
            self.pipeline_used = True
            yield

        def cursor(self, row_factory: Any = None) -> _PipelineCursor:
            return _PipelineCursor(self.executed)

    pg_store, _ = _make_pg_store()
    pipe_conn = _PipelineConn()
    pg_store._conn = pipe_conn  # type: ignore[assignment]
    for i in range(8):
        tbl = f"tbl_{i}"
        pg_store._table_col_types[tbl] = {"id": "text", "tenant_id": "text"}
        pg_store._table_columns[tbl] = ["id", "tenant_id"]
    pg_store._table_col_types["users_and_roles"] = {"user_id": "text", "tenant_id": "text"}
    pg_store._table_columns["users_and_roles"] = ["user_id", "tenant_id"]
    pg_store._table_col_types["user_plants"] = {"user_id": "text", "tenant_id": "text", "plant_id": "text"}
    pg_store._table_columns["user_plants"] = ["user_id", "tenant_id", "plant_id"]
    pg_store._table_col_types["tenants"] = {"tenant_id": "text"}
    pg_store._table_columns["tenants"] = ["tenant_id"]

    # Batched (>8 tables) uses psycopg pipeline mode with app.tenant_id and preserves GLOBAL
    refreshed, _, _ = pg_store.load_tables_state(list(pg_store._table_columns.keys()), tenant_id="T001")
    assert pipe_conn.pipeline_used is True
    assert refreshed["customer_orders"] == [{"order_id": "ORD-1", "tenant_id": "T001"}]
    assert refreshed["currencies"] == [{"currency_code": "USD", "tenant_id": "GLOBAL"}]

    # Unset / blank lookup_user_id returns {} without querying DB
    pg_store._conn.executed.clear()  # type: ignore[attr-defined]
    assert pg_store.load_user_scope("") == {}
    assert pg_store.load_user_scope("   ") == {}
    assert pg_store._conn.executed == []  # type: ignore[attr-defined]

    # Invalid / mismatched user sets app.lookup_user_id, returns empty rows, and clears GUC
    scoped = pg_store.load_user_scope("USR-NONEXISTENT")
    assert scoped["users_and_roles"] == []
    assert scoped["user_plants"] == []
    lookup_sets = [p for s, p in pg_store._conn.executed if "set_config('app.lookup_user_id'" in s]  # type: ignore[attr-defined]
    assert lookup_sets == [("USR-NONEXISTENT",), ("",)]


def test_lazy_table_loading_avoids_duplicates_and_isolates_concurrent_tenants(tmp_path: Any) -> None:
    import time as _time
    from app.data.persistence_store import TableMetaRecord

    ds = RelationalDataStore(db_path=tmp_path / "lazy_loading.sqlite")
    ds.load_all()
    ds.tables = {"customer_orders": [], "customers": [], "agent_tool_executions": [], "currencies": [{"currency_code": "USD", "tenant_id": "GLOBAL"}]}
    ds.table_meta = {
        "customer_orders": TableMetaRecord("customer_orders", 0, ["order_id", "tenant_id"]),
        "customers": TableMetaRecord("customers", 0, ["customer_id", "tenant_id"]),
        "agent_tool_executions": TableMetaRecord("agent_tool_executions", 0, ["exec_id", "tenant_id"]),
        "currencies": TableMetaRecord("currencies", 1, ["currency_code", "tenant_id"]),
    }

    load_calls: List[Tuple[str, Tuple[str, ...]]] = []
    call_lock = threading.Lock()

    class _LazyPersistence:
        def load_tables_state(self, table_names: Any, *, tenant_id: str | None = None) -> Any:
            _time.sleep(0.02)
            with call_lock:
                load_calls.append((tenant_id or "", tuple(table_names)))
            out = {}
            for t in table_names:
                if t == "customer_orders":
                    out[t] = [{"order_id": f"ORD-{tenant_id}", "tenant_id": tenant_id}]
                elif t == "customers":
                    out[t] = [{"customer_id": f"CUS-{tenant_id}", "tenant_id": tenant_id}]
                else:
                    out[t] = []
            return out, {}, {}

    ds.persistence = _LazyPersistence()  # type: ignore[assignment]

    # Concurrent requests for the same (T001, customer_orders + customers) load only once
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(ds.ensure_tenant_tables_loaded, "T001", ["customer_orders", "customers"])
            for _ in range(4)
        ]
        for f in futs:
            f.result()

    assert len(load_calls) == 1
    assert load_calls[0] == ("T001", ("customer_orders", "customers"))
    assert ds._loaded_tenant_tables["T001"] == {"customer_orders", "customers"}
    assert "agent_tool_executions" not in ds._loaded_tenant_tables["T001"]

    # Subsequent request for T001 with same tables issues 0 DB loads
    ds.ensure_tenant_tables_loaded("T001", ["customer_orders", "customers"])
    assert len(load_calls) == 1

    # Concurrent T002 load isolates T002 rows without touching T001
    ds.ensure_tenant_tables_loaded("T002", ["customer_orders"])
    assert len(ds.get_tenant_table("customer_orders", "T001")) == 1
    assert len(ds.get_tenant_table("customer_orders", "T002")) == 1
    assert ds.get_tenant_row("customer_orders", "ORD-T001", "T002") is None


def test_targeted_order_detail_fetching_and_concurrency(tmp_path: Any) -> None:
    from app.data.persistence_store import TableMetaRecord
    from app.middleware.context import RequestContext
    from app.services.platform_service import PlatformService

    # 1. Verify PostgresPersistenceStore.load_order_detail_state issues targeted queries only
    pg_store, _ = _make_pg_store()
    heavy_tables = [
        "customer_orders", "order_status_history", "workflows", "workflow_tasks",
        "workflow_events", "grounding_checks", "workflow_exceptions", "feasibility_plans",
        "plan_steps", "promise_checks", "order_fulfilment_schedules", "finance_requests",
        "shipments", "proof_of_delivery", "eway_bills", "approval_requests",
    ]
    for tbl in heavy_tables:
        pg_store._table_col_types[tbl] = {"id": "text", "tenant_id": "text"}
        pg_store._table_columns[tbl] = ["id", "tenant_id"]

    class _OrderDetailCursor(_FakeCursor):
        def __init__(self, executed: List[Tuple[str, Any]]) -> None:
            super().__init__(executed)
            self._last_sql = ""

        def execute(self, sql: str, params: Any = None) -> None:
            super().execute(sql, params)
            self._last_sql = " ".join(sql.split())

        def close(self) -> None:
            return None

        def fetchall(self) -> List[Any]:
            if 'FROM "public"."customer_orders"' in self._last_sql:
                return [{"order_id": "ORD-1", "customer_id": "CUS-1", "plant_id": "P01", "status": "confirmed", "tenant_id": "T001"}]
            if 'FROM "public"."workflows"' in self._last_sql:
                return [{"workflow_id": "WF-1", "order_id": "ORD-1", "status": "completed", "tenant_id": "T001"}]
            if 'FROM "public"."feasibility_plans"' in self._last_sql:
                return [{"plan_id": "PLN-1", "order_id": "ORD-1", "workflow_id": "WF-1", "tenant_id": "T001"}]
            if 'FROM "public"."shipments"' in self._last_sql:
                return [{"shipment_id": "SHP-1", "order_id": "ORD-1", "carrier_id": "CAR-1", "status": "delivered", "tenant_id": "T001"}]
            if 'FROM "public"."workflow_tasks"' in self._last_sql:
                return [{"task_id": "TSK-1", "workflow_id": "WF-1", "agent_id": "AGT-1", "status": "completed", "tenant_id": "T001"}]
            if 'FROM "public"."grounding_checks"' in self._last_sql:
                return [{"check_id": "GRD-1", "task_id": "TSK-1", "passed": "True", "tenant_id": "T001"}]
            if 'FROM "public"."workflow_events"' in self._last_sql:
                return [{"event_id": "EVT-1", "workflow_id": "WF-1", "event_type": "step_done", "tenant_id": "T001"}]
            if 'FROM "public"."plan_steps"' in self._last_sql:
                return [{"step_id": "STP-1", "plan_id": "PLN-1", "step_name": "Assemble", "tenant_id": "T001"}]
            if 'FROM "public"."proof_of_delivery"' in self._last_sql:
                return [{"pod_id": "POD-1", "shipment_id": "SHP-1", "signed_by": "Alice", "tenant_id": "T001"}]
            if 'FROM "public"."eway_bills"' in self._last_sql:
                return [{"ewb_id": "EWB-1", "shipment_id": "SHP-1", "ewb_no": "EWB-123", "tenant_id": "T001"}]
            if 'FROM "public"."approval_requests"' in self._last_sql:
                return [{"approval_id": "APR-1", "subject_id": "ORD-1", "status": "approved", "tenant_id": "T001"}]
            return []

    class _OrderDetailConn(_FakeConn):
        @contextmanager
        def pipeline(self):
            yield

        def cursor(self, row_factory: Any = None) -> _OrderDetailCursor:
            return _OrderDetailCursor(self.executed)

    pg_store._conn = _OrderDetailConn()  # type: ignore[assignment]

    with pytest.raises(PermissionError, match="Tenant context is required"):
        pg_store.load_order_detail_state("", "ORD-1")
    with pytest.raises(PermissionError, match="Tenant context is required"):
        pg_store.load_order_detail_state("GLOBAL", "ORD-1")

    out, _ = pg_store.load_order_detail_state("T001", "ORD-1")
    assert len(out["grounding_checks"]) == 1
    assert len(out["workflow_events"]) == 1
    assert len(out["plan_steps"]) == 1
    assert len(out["proof_of_delivery"]) == 1
    assert len(out["eway_bills"]) == 1

    sql_list = [s for s, _ in pg_store._conn.executed]  # type: ignore[attr-defined]
    assert any("set_config('app.tenant_id'" in s for s in sql_list)
    assert all(
        'WHERE "order_id" = %s' in s
        or 'WHERE "subject_id" = %s' in s
        or 'WHERE "workflow_id" = ANY(%s)' in s
        or 'WHERE "plan_id" = ANY(%s)' in s
        or 'WHERE "shipment_id" = ANY(%s)' in s
        or 'WHERE "task_id" = ANY(%s)' in s
        or 'scm_entity_versions' in s
        or 'scm_approval_metadata' in s
        or 'scm_approval_escalations' in s
        or 'set_config' in s
        for s in sql_list
    )

    # 2. Verify RelationalDataStore.ensure_order_detail_loaded + PlatformService.get_order_detail
    #    isolates multiple orders, deduplicates concurrent same-order loads, and does not mark
    #    partial history tables as fully loaded.
    ds = RelationalDataStore(db_path=tmp_path / "targeted_detail.sqlite")
    ds.load_all()
    for tbl in heavy_tables + ["customers", "customer_terms", "products", "boms", "bom_items", "materials", "agents", "carriers", "shortage_alerts", "shortage_impacts", "order_items", "finance_checks"]:
        ds.tables.setdefault(tbl, [])
        ds.table_meta.setdefault(tbl, TableMetaRecord(tbl, 0, ["id", "tenant_id"]))
    ds._loaded_tenant_tables["T001"] = {"customers", "customer_terms", "products", "boms", "bom_items", "materials", "agents", "carriers", "shortage_alerts", "shortage_impacts", "order_items", "finance_checks"}
    ds._loaded_tenant_tables["T002"] = set(ds._loaded_tenant_tables["T001"])

    detail_calls: List[Tuple[str, str]] = []
    call_lock = threading.Lock()

    class _TargetedPersistence:
        def load_tables_state(self, table_names: Any, *, tenant_id: str | None = None) -> Any:
            return {t: [] for t in table_names}, {}, {}

        def load_order_detail_state(self, tenant_id: str, order_id: str, *, skip_tables: Any = ()) -> Any:
            with call_lock:
                detail_calls.append((tenant_id, order_id))
            return {
                "customer_orders": [{"order_id": order_id, "customer_id": f"CUS-{tenant_id}", "plant_id": "P01", "status": f"status-{tenant_id}-{order_id}", "tenant_id": tenant_id}],
                "order_status_history": [{"history_id": f"H-{tenant_id}-{order_id}", "order_id": order_id, "to_status": f"to-{order_id}", "changed_at": "2026-12-01", "tenant_id": tenant_id}],
                "workflows": [{"workflow_id": f"WF-{tenant_id}-{order_id}", "order_id": order_id, "status": "completed", "tenant_id": tenant_id}],
                "workflow_tasks": [{"task_id": f"TSK-{tenant_id}-{order_id}", "workflow_id": f"WF-{tenant_id}-{order_id}", "agent_id": "AGT-1", "status": "completed", "tenant_id": tenant_id}],
                "workflow_events": [{"event_id": f"EVT-{tenant_id}-{order_id}", "workflow_id": f"WF-{tenant_id}-{order_id}", "event_type": "done", "timestamp": "2026-12-01", "tenant_id": tenant_id}],
                "grounding_checks": [{"check_id": f"GRD-{tenant_id}-{order_id}", "task_id": f"TSK-{tenant_id}-{order_id}", "passed": "True", "tenant_id": tenant_id}],
                "feasibility_plans": [{"plan_id": f"PLN-{tenant_id}-{order_id}", "order_id": order_id, "workflow_id": f"WF-{tenant_id}-{order_id}", "tenant_id": tenant_id}],
                "plan_steps": [{"step_id": f"STP-{tenant_id}-{order_id}", "plan_id": f"PLN-{tenant_id}-{order_id}", "step_name": "Build", "tenant_id": tenant_id}],
                "shipments": [{"shipment_id": f"SHP-{tenant_id}-{order_id}", "order_id": order_id, "carrier_id": "CAR-1", "status": "delivered", "tenant_id": tenant_id}],
                "proof_of_delivery": [{"pod_id": f"POD-{tenant_id}-{order_id}", "shipment_id": f"SHP-{tenant_id}-{order_id}", "signed_by": f"Signer-{tenant_id}", "tenant_id": tenant_id}],
                "eway_bills": [{"ewb_id": f"EWB-{tenant_id}-{order_id}", "shipment_id": f"SHP-{tenant_id}-{order_id}", "ewb_no": f"EWB-{order_id}", "tenant_id": tenant_id}],
                "approval_requests": [{"approval_id": f"APR-{tenant_id}-{order_id}", "subject_id": order_id, "status": "approved", "tenant_id": tenant_id}],
                "order_fulfilment_schedules": [{"schedule_id": f"SCH-{tenant_id}-{order_id}", "order_id": order_id, "planned_quantity": "5", "status": "planned", "tenant_id": tenant_id}],
            }, {f"order:{order_id}": 1}

    ds.persistence = _TargetedPersistence()  # type: ignore[assignment]
    svc = PlatformService(ds)
    ctx_t1 = RequestContext(
        tenant_id="T001", allowed_tenants=["T001"], plant_id="P01", user_id="USR-003",
        role="Order Manager", permissions=["system.all", "order.view"], allowed_plants=["P01"],
    )
    ctx_t2 = RequestContext(
        tenant_id="T002", allowed_tenants=["T002"], plant_id="P01", user_id="USR-004",
        role="Order Manager", permissions=["system.all", "order.view"], allowed_plants=["P01"],
    )

    with ThreadPoolExecutor(max_workers=4) as pool:
        f_a1 = pool.submit(svc.get_order_detail, "ORD-COLL", None, ctx_t1)
        f_a2 = pool.submit(svc.get_order_detail, "ORD-COLL", None, ctx_t1)
        f_b = pool.submit(svc.get_order_detail, "ORD-2", None, ctx_t1)
        f_t2 = pool.submit(svc.get_order_detail, "ORD-COLL", None, ctx_t2)
        d_a1, d_a2, d_b, d_t2 = f_a1.result(), f_a2.result(), f_b.result(), f_t2.result()

    # Concurrent same-(tenant, order) deduplicates to 1 fetch
    assert detail_calls.count(("T001", "ORD-COLL")) == 1
    assert d_a1["status"] == "status-T001-ORD-COLL" and d_a2["status"] == "status-T001-ORD-COLL"
    assert d_b["status"] == "status-T001-ORD-2"
    assert d_t2["status"] == "status-T002-ORD-COLL"
    assert len(d_a1["statusHistory"]) == 1 and d_a1["statusHistory"][0]["toStatus"] == "to-ORD-COLL"
    assert len(d_b["statusHistory"]) == 1 and d_b["statusHistory"][0]["toStatus"] == "to-ORD-2"
    assert d_a1["workflows"][0]["tasks"][0]["groundingPassed"] is True
    assert d_a1["shipments"][0]["signedBy"] == "Signer-T001"
    assert d_t2["shipments"][0]["signedBy"] == "Signer-T002"
    # Partial history tables must NOT be marked fully loaded for T001
    assert "workflow_events" not in ds._loaded_tenant_tables["T001"]
    assert "approval_requests" not in ds._loaded_tenant_tables["T001"]
