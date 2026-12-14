from __future__ import annotations

import threading
from typing import Any

import pytest

from app.data.data_store import RelationalDataStore, StoreTransaction, TransactionActor
from app.data.persistence_store import StagedRowMutation, TransactionBatch
from app.data.postgres_store import PostgresPersistenceStore
from tests.test_postgres_tenant_isolation import _FakeConn


def test_sqlite_persistence_initializes_and_persists_returns_and_debit_notes(tmp_path: Any) -> None:
    db_file = tmp_path / "returns_phase2b.sqlite"
    ds = RelationalDataStore(db_path=db_file)
    ds.load_all()

    for tbl in ("return_authorizations", "return_items", "debit_notes", "debit_note_adjustments"):
        assert tbl in ds.table_meta
        assert tbl in ds.tables

    actor = TransactionActor(
        tenant_id="T001",
        plant_id="P01",
        user_id="USR-003",
        role="Order Manager",
    )

    def _create_rma_and_dn(tx: StoreTransaction) -> None:
        tx.upsert(
            "return_authorizations",
            {
                "rma_id": "RMA-000001",
                "return_type": "supplier_return",
                "po_id": "PO-0001",
                "grn_id": "GRN-0001",
                "supplier_id": "SUP-001",
                "reason_code": "QUALITY_FAIL",
                "status": "authorized",
                "requested_by": "USR-003",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": "2026-12-04T00:00:00Z",
                "updated_at": "2026-12-04T00:00:00Z",
            },
            None,
        )
        tx.set_version("rma:RMA-000001", 1)
        tx.upsert(
            "return_items",
            {
                "return_item_id": "RMAI-000001",
                "rma_id": "RMA-000001",
                "grn_line_id": "GRNL-0001",
                "material_id": "MAT-0001",
                "requested_qty": "5",
                "received_qty": "5",
                "unit_price": "100",
                "currency_code": "INR",
                "disposition": "return_to_supplier",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": "2026-12-04T00:00:00Z",
                "updated_at": "2026-12-04T00:00:00Z",
            },
            None,
        )
        tx.upsert(
            "debit_notes",
            {
                "debit_note_id": "DN-000001",
                "rma_id": "RMA-000001",
                "po_id": "PO-0001",
                "grn_id": "GRN-0001",
                "supplier_id": "SUP-001",
                "currency_code": "INR",
                "subtotal_amount": "500",
                "tax_amount": "90",
                "freight_amount": "50",
                "deductions_amount": "20",
                "total_amount": "620",
                "status": "pending_approval",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": "2026-12-04T00:00:00Z",
                "updated_at": "2026-12-04T00:00:00Z",
            },
            None,
        )
        tx.set_version("debit_note:DN-000001", 1)
        tx.upsert(
            "debit_note_adjustments",
            {
                "adjustment_id": "DNA-000001",
                "debit_note_id": "DN-000001",
                "adjustment_type": "tax",
                "description": "GST 18%",
                "rate_pct": "18",
                "amount": "90",
                "tenant_id": "T001",
                "plant_id": "P01",
                "created_at": "2026-12-04T00:00:00Z",
                "updated_at": "2026-12-04T00:00:00Z",
            },
            None,
        )

    ds.run_transaction(actor, "CREATE_RMA_AND_DN", _create_rma_and_dn)
    ds.close()

    # Reload from SQLite and verify indexes + versions + tenant-scoped row lookup
    ds2 = RelationalDataStore(db_path=db_file)
    ds2.load_all()
    assert ds2.get_tenant_row("return_authorizations", "RMA-000001", "T001")["status"] == "authorized"  # type: ignore[index]
    assert ds2.get_tenant_row("return_authorizations", "RMA-000001", "T002") is None
    assert len(ds2.return_items_by_rma_id["RMA-000001"]) == 1
    assert ds2.get_tenant_row("debit_notes", "DN-000001", "T001")["total_amount"] == "620"  # type: ignore[index]
    assert len(ds2.debit_note_adjustments_by_dn_id["DN-000001"]) == 1
    assert ds2.get_version("rma:RMA-000001") == 1
    assert ds2.get_version("debit_note:DN-000001") == 1
    ds2.close()


def test_postgres_store_enforces_tenant_isolation_on_returns_and_debit_notes() -> None:
    conn = _FakeConn()
    pg = PostgresPersistenceStore.__new__(PostgresPersistenceStore)
    pg.dsn = "postgresql://fake"
    pg.db_path = "postgresql://neon"
    pg._conn = conn  # type: ignore[assignment]
    pg._table_col_types = {
        "return_authorizations": {"rma_id": "text", "status": "text", "tenant_id": "text"},
        "debit_notes": {"debit_note_id": "text", "status": "text", "tenant_id": "text"},
    }
    pg._table_columns = {
        "return_authorizations": ["rma_id", "status", "tenant_id"],
        "debit_notes": ["debit_note_id", "status", "tenant_id"],
    }
    pg._pk_columns = {"return_authorizations": "rma_id", "debit_notes": "debit_note_id"}
    pg._db_lock = threading.RLock()
    pg._in_distributed_tx = False
    pg._gov_db = None

    bad_batch = TransactionBatch(
        row_mutations=[
            StagedRowMutation(
                table_name="debit_notes",
                pk_id="DN-X",
                seq_order=0,
                is_insert=True,
                before_row=None,
                after_row={"debit_note_id": "DN-X", "status": "draft", "tenant_id": "T002"},
            )
        ],
        version_updates=[],
        idempotency_saves=[],
        audit_entries=[],
        tenant_id="T001",
    )
    with pytest.raises(PermissionError, match="Tenant isolation violation"):
        pg.commit_transaction(bad_batch)

    ok_batch = TransactionBatch(
        row_mutations=[
            StagedRowMutation(
                table_name="return_authorizations",
                pk_id="RMA-1",
                seq_order=0,
                is_insert=True,
                before_row=None,
                after_row={"rma_id": "RMA-1", "status": "requested", "tenant_id": "T001"},
            )
        ],
        version_updates=[("rma:RMA-1", 1, "2026-12-04T00:00:00Z")],
        idempotency_saves=[],
        audit_entries=[],
        tenant_id="T001",
    )
    pg.commit_transaction(ok_batch)
    assert any('INSERT INTO "public"."return_authorizations"' in s for s, _ in conn.executed)
