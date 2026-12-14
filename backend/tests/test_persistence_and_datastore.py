from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from app.data.data_store import RelationalDataStore, TransactionActor
from app.data.persistence_store import PersistenceStore, build_scoped_idempotency_key
from app.domain.availability import (
    AvailabilityPolicyOptions,
    InventoryBucketsInput,
    calculate_current_net_available,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
LIVE_SQLITE_PATH = REPO_ROOT / "backend" / "data" / "scm_runtime.sqlite"


def test_ingests_all_94_csv_tables_without_modifying_source(tmp_path: Path) -> None:
    db_file = tmp_path / "seed.sqlite"
    store = RelationalDataStore(db_path=db_file)
    orders_csv = Path(store.dataset_dir) / "customer_orders.csv"
    before_stat = orders_csv.stat()

    try:
        store.load_all()
        assert len(store.table_meta) == 98
        total_rows = sum(m.row_count for m in store.table_meta.values())
        assert total_rows > 180_000
        assert "SO-000001" in store.orders_by_id
        assert "APR-000181" in store.approvals_by_id
        assert store.get_user_plants("USR-001", "T001") == ["P01"]
        assert store.get_user_plants("USR-006", "T001") == ["P01", "P02"]
        assert store.get_material_policy("T001", "P01", "MAT-0001") is not None
    finally:
        store.close()

    after_stat = orders_csv.stat()
    assert after_stat.st_mtime_ns == before_stat.st_mtime_ns
    assert after_stat.st_size == before_stat.st_size


def test_decision_11_net_available_calculation() -> None:
    buckets = InventoryBucketsInput(
        gross_physical_on_hand=1000,
        allocated=200,
        reserved=150,
        overlapping_alloc_reserved=50,
        blocked=40,
        quality_held=30,
        damaged_or_rejected=20,
        safety_stock=100,
    )
    # Effective committed = 200 + 150 - 50 = 300; quality exclusions = 90; safety = 100 -> 510
    assert calculate_current_net_available(buckets) == 510
    assert (
        calculate_current_net_available(
            buckets,
            AvailabilityPolicyOptions(deduct_safety_stock=False, is_pre_cleaned_source=False),
        )
        == 610
    )
    assert (
        calculate_current_net_available(
            buckets,
            AvailabilityPolicyOptions(deduct_safety_stock=True, is_pre_cleaned_source=True),
        )
        == 600
    )


def test_opens_existing_scm_runtime_sqlite_non_destructively(tmp_path: Path) -> None:
    if not LIVE_SQLITE_PATH.exists():
        pytest.skip("backend/data/scm_runtime.sqlite not present")

    copy_db = tmp_path / "scm_runtime_copy.sqlite"
    for suffix in ("", "-wal", "-shm"):
        src_part = Path(f"{LIVE_SQLITE_PATH}{suffix}")
        if src_part.exists():
            shutil.copy2(src_part, Path(f"{copy_db}{suffix}"))

    src_conn = sqlite3.connect(f"file:{LIVE_SQLITE_PATH}?mode=ro", uri=True)
    expected_orders_count = src_conn.execute(
        "SELECT COUNT(*) FROM runtime_rows WHERE table_name = 'customer_orders'"
    ).fetchone()[0]
    expected_audit_count = src_conn.execute("SELECT COUNT(*) FROM mutation_audit_log").fetchone()[0]
    src_conn.close()

    store = RelationalDataStore(db_path=copy_db)
    try:
        assert store.persistence.is_seeded() is True
        store.load_all()
        assert len(store.table_meta) in (94, 98)
        assert len(store.get_table("customer_orders")) == expected_orders_count
        assert len(store.persistence.get_audit_entries(limit=10_000)) == expected_audit_count
        assert store.get_user_plants("USR-001", "T001") == ["P01"]
    finally:
        store.close()


def test_persists_mutations_versions_idempotency_and_audit_across_restart(tmp_path: Path) -> None:
    db_file = tmp_path / "persist.sqlite"
    actor = TransactionActor(
        tenant_id="T001",
        plant_id="P01",
        user_id="USR-001",
        role="Order Manager",
    )

    store_a = RelationalDataStore(db_path=db_file)
    store_a.load_all()
    try:
        def _mutate(tx) -> None:
            new_order = {
                "order_id": "SO-PY-999001",
                "customer_id": "CUS-0001",
                "customer_po_no": "PY/PO/999001",
                "source_document_id": "DOC-PY-1",
                "requested_date": "2026-12-28",
                "promised_date": "",
                "feasibility_status": "pending",
                "total_amount": "150000",
                "currency_code": "INR",
                "status": "received",
                "ship_to": "Chennai, TN",
                "priority": "normal",
                "payment_terms": "Net 30",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": "2026-12-01 00:00:00",
                "updated_at": "2026-12-01 00:00:00",
            }
            tx.upsert("customer_orders", new_order, None)
            tx.set_version("order:SO-PY-999001", 1)

            apr = store_a.approvals_by_id["APR-000181"]
            next_apr = {**apr, "status": "approved", "decision_reason": "Python persistence test"}
            tx.upsert("approval_requests", next_apr, apr)
            next_ver = tx.bump_version("approval:APR-000181")
            tx.save_idempotency(
                raw_key="py-idem-1",
                operation="POST:/approvals/decisions",
                target_id="APR-000181",
                request_hash="hash-1",
                status_code=200,
                response={"id": "APR-000181", "status": "APPROVED", "version": next_ver},
            )

        store_a.run_transaction(actor, "PY_PERSIST_TEST", _mutate)
    finally:
        store_a.close()

    # Boot fresh Python store against the exact same SQLite database
    store_b = RelationalDataStore(db_path=db_file)
    store_b.load_all()
    try:
        reloaded_order = store_b.orders_by_id.get("SO-PY-999001")
        assert reloaded_order is not None
        assert reloaded_order["customer_po_no"] == "PY/PO/999001"
        assert store_b.get_version("order:SO-PY-999001") == 1
        assert store_b.approvals_by_id["APR-000181"]["status"] == "approved"
        assert store_b.get_version("approval:APR-000181") == 2

        scoped_key = build_scoped_idempotency_key(
            "T001", "USR-001", "POST:/approvals/decisions", "APR-000181", "py-idem-1"
        )
        assert scoped_key in store_b.idempotency_store
        assert store_b.idempotency_store[scoped_key].response_value["version"] == 2

        audits = store_b.persistence.get_audit_entries(limit=10)
        assert any(a["action"] == "PY_PERSIST_TEST" and a["pk_id"] == "SO-PY-999001" for a in audits)
    finally:
        store_b.close()


def test_rollback_leaves_no_partial_sqlite_or_memory_changes(tmp_path: Path) -> None:
    db_file = tmp_path / "rollback.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()
    actor = TransactionActor(tenant_id="T001", plant_id="P01", user_id="USR-001", role="Order Manager")

    try:
        initial_order_count = len(store.get_table("customer_orders"))
        initial_audit_count = len(store.persistence.get_audit_entries(limit=100))

        # 1. Callback exception before SQLite commit
        with pytest.raises(RuntimeError, match="Simulated failure"):
            def _failing_tx(tx) -> None:
                tx.upsert(
                    "customer_orders",
                    {
                        "order_id": "SO-ROLLBACK-1",
                        "customer_id": "CUS-0001",
                        "customer_po_no": "RB-1",
                        "tenant_id": "T001",
                        "plant_id": "P01",
                    },
                    None,
                )
                tx.bump_version("approval:APR-000181")
                raise RuntimeError("Simulated failure")

            store.run_transaction(actor, "FAILING_TX", _failing_tx)

        assert "SO-ROLLBACK-1" not in store.orders_by_id
        assert len(store.get_table("customer_orders")) == initial_order_count
        assert store.get_version("approval:APR-000181") == 1
        assert len(store.persistence.get_audit_entries(limit=100)) == initial_audit_count

        # 2. SQLite commit failure (foreign key violation on unknown table_meta) rolls back DB & leaves memory clean
        with pytest.raises(sqlite3.IntegrityError):
            def _fk_fail(tx) -> None:
                tx.upsert("non_existent_table", {"id": "X-1", "tenant_id": "T001"}, None)
                tx.bump_version("approval:APR-000181")

            store.run_transaction(actor, "FK_FAIL_TX", _fk_fail)

        assert store.get_version("approval:APR-000181") == 1
        assert len(store.persistence.get_audit_entries(limit=100)) == initial_audit_count
    finally:
        store.close()


def test_composite_user_plants_pk_preserves_same_plant_across_tenants(tmp_path: Path) -> None:
    db_file = tmp_path / "mt_user_plants.sqlite"
    actor = TransactionActor(tenant_id="T002", plant_id="P01", user_id="SYSTEM", role="system_seed")

    store_a = RelationalDataStore(db_path=db_file)
    store_a.load_all()
    try:
        def _seed_mt(tx) -> None:
            tx.upsert(
                "user_plants",
                {
                    "user_id": "USR-MULTI",
                    "tenant_id": "T001",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            )
            tx.upsert(
                "user_plants",
                {
                    "user_id": "USR-MULTI",
                    "tenant_id": "T002",
                    "plant_id": "P01",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            )
            tx.upsert(
                "material_policies",
                {
                    "policy_id": "MP-T002-P01-MAT1",
                    "plant_id": "P01",
                    "material_id": "MAT-0001",
                    "safety_stock": "999",
                    "reorder_point": "1500",
                    "tenant_id": "T002",
                    "created_at": "2026-12-01 00:00:00",
                    "updated_at": "2026-12-01 00:00:00",
                },
                None,
            )

        store_a.run_transaction(actor, "SEED_MT_GRANTS", _seed_mt)
    finally:
        store_a.close()

    store_b = RelationalDataStore(db_path=db_file)
    store_b.load_all()
    try:
        assert store_b.get_user_plants("USR-MULTI", "T001") == ["P01"]
        assert store_b.get_user_plants("USR-MULTI", "T002") == ["P01"]
        t1_pol = store_b.get_material_policy("T001", "P01", "MAT-0001")
        t2_pol = store_b.get_material_policy("T002", "P01", "MAT-0001")
        assert t1_pol is not None and t1_pol["tenant_id"] == "T001"
        assert t2_pol is not None and t2_pol["safety_stock"] == "999"
    finally:
        store_b.close()


def test_migrates_legacy_2part_user_plants_and_legacy_idempotency_non_destructively(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy_mig.sqlite"
    setup_store = RelationalDataStore(db_path=db_file)
    setup_store.load_all()
    setup_store.run_transaction(
        TransactionActor(tenant_id="T001", plant_id="P02", user_id="USR-006", role="Order Commitment Approver"),
        "DECIDE_APPROVAL",
        lambda tx: (
            tx.upsert(
                "approval_requests",
                {**setup_store.approvals_by_id["APR-000181"], "status": "approved"},
                setup_store.approvals_by_id["APR-000181"],
            ),
            tx.bump_version("approval:APR-000181"),
        ),
    )
    setup_store.close()

    # Downgrade SQLite file to pre-remediation idempotency_records schema and 2-part user_plants PK
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        DROP TABLE idempotency_records;
        CREATE TABLE idempotency_records (
          idempotency_key TEXT PRIMARY KEY,
          request_hash TEXT NOT NULL,
          status_code INTEGER NOT NULL,
          response_json TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO idempotency_records VALUES (?, ?, ?, ?, ?)",
        (
            "legacy-k-apr",
            "",
            200,
            json.dumps({"id": "APR-000181", "status": "APPROVED", "version": 2}),
            "2026-12-01T00:00:00Z",
        ),
    )
    conn.execute(
        "INSERT INTO idempotency_records VALUES (?, ?, ?, ?, ?)",
        (
            "legacy-k-orphan",
            "",
            200,
            json.dumps({"id": "SO-UNKNOWN", "status": "RECEIVED"}),
            "2026-12-01T00:00:00Z",
        ),
    )
    conn.execute(
        "UPDATE runtime_rows SET pk_id = 'USR-001:P01' "
        "WHERE table_name = 'user_plants' AND pk_id = 'USR-001:T001:P01'"
    )
    conn.commit()
    conn.close()

    migrated_store = PersistenceStore(db_file)
    try:
        assert migrated_store.is_seeded() is True
        state = migrated_store.load_all_state()
        assert state.versions["approval:APR-000181"] == 2

        expected_scoped = build_scoped_idempotency_key(
            "T001", "USR-006", "POST:/approvals/decisions", "APR-000181", "legacy-k-apr"
        )
        assert expected_scoped in state.idempotency
        assert state.idempotency[expected_scoped].request_hash == "__LEGACY_UNHASHED__"
    finally:
        migrated_store.close()

    # Verify DB-level upgraded 3-part pk_id and archived orphan key
    verify_conn = sqlite3.connect(db_file)
    upgraded_pk = verify_conn.execute(
        "SELECT pk_id FROM runtime_rows WHERE table_name = 'user_plants' AND pk_id = 'USR-001:T001:P01'"
    ).fetchone()
    archived_orphan = verify_conn.execute(
        "SELECT raw_key FROM legacy_idempotency_archive WHERE raw_key = 'legacy-k-orphan'"
    ).fetchone()
    verify_conn.close()
    assert upgraded_pk is not None
    assert archived_orphan is not None


def test_local_qa_db_isolation_and_fail_closed_guard(monkeypatch, tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from app.data.data_store import PersistenceStore
    from app.main import create_app

    # 1. LOCAL_QA_MODE=true without DB_BACKEND=sqlite fails closed without leaking DSN
    monkeypatch.setenv("LOCAL_QA_MODE", "true")
    monkeypatch.delenv("DB_BACKEND", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret_user:secret_pass@cloud.example.com/db")
    with pytest.raises(RuntimeError, match="LOCAL_QA_MODE requires DB_BACKEND=sqlite"):
        RelationalDataStore()

    # 2. DB_BACKEND=sqlite + LOCAL_QA_MODE=true forces local SQLite even when DATABASE_URL is present
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    store = RelationalDataStore()
    assert isinstance(store.persistence, PersistenceStore)
    store.close()

    # 3. Production mode forbids DB_BACKEND=sqlite
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("LOCAL_QA_MODE", raising=False)
    app = create_app()
    with pytest.raises(RuntimeError, match="DB_BACKEND=sqlite is forbidden"):
        with TestClient(app):
            pass
