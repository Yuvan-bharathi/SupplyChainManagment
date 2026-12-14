from __future__ import annotations

from contextlib import contextmanager
import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, TypeVar

from app.data.csv_parser import CsvRow, parse_csv_text
from app.data.persistence_store import (
    PersistenceStore,
    ScopedIdempotencyRecord,
    SeedRowItem,
    SeedTablePayload,
    StagedAuditEntry,
    StagedIdempotencySave,
    StagedRowMutation,
    TableMetaRecord,
    TransactionBatch,
    build_scoped_idempotency_key,
)
from app.data.postgres_store import PostgresPersistenceStore


T = TypeVar("T")


@dataclass(frozen=True)
class TransactionActor:
    tenant_id: str
    plant_id: Optional[str]
    user_id: str
    role: str


class StoreTransaction:
    """Transaction staging API passed into RelationalDataStore.run_transaction callbacks."""

    def __init__(
        self,
        store: "RelationalDataStore",
        actor: TransactionActor,
        action: str,
        now_iso: str,
    ) -> None:
        self._store = store
        self._actor = actor
        self._action = action
        self._now_iso = now_iso
        self.staged_mutations: List[StagedRowMutation] = []
        self.staged_mutation_map: Dict[str, StagedRowMutation] = {}
        self.staged_versions: Dict[str, int] = {}
        self.staged_idempotency: List[StagedIdempotencySave] = []
        self.staged_audit: List[StagedAuditEntry] = []
        self.after_commit_hooks: List[Callable[[], None]] = []
        self._seq_alloc: Dict[str, int] = {}

    def upsert(
        self,
        table_name: str,
        next_row: CsvRow,
        before_row: Optional[CsvRow] = None,
        *,
        use_live_lookup: bool = True,
    ) -> None:
        cloned_next: CsvRow = dict(next_row)
        next_seq = self._seq_alloc.get(
            table_name,
            self._store._next_seq_by_table.get(table_name, len(self._store.get_table(table_name))),
        )
        pk_id = self._store._resolve_primary_key(table_name, cloned_next, next_seq)
        key = f"{table_name}:{pk_id}"

        if before_row is not None:
            existing_row = before_row
        elif use_live_lookup:
            row_tid = str(cloned_next.get("tenant_id") or "").strip()
            if row_tid and hasattr(self._store, "_tenant_row_ref_by_key"):
                existing_row = self._store._tenant_row_ref_by_key.get(f"{row_tid}:{table_name}:{pk_id}")
            else:
                existing_row = self._store._row_ref_by_key.get(key)
        else:
            existing_row = None

        existing_seq = self._store._row_seq_by_key.get(key)
        is_insert = existing_row is None and key not in self.staged_mutation_map

        if existing_seq is not None:
            seq_order = existing_seq
        elif key in self.staged_mutation_map:
            seq_order = self.staged_mutation_map[key].seq_order
        else:
            seq_order = next_seq
            self._seq_alloc[table_name] = next_seq + 1

        before_copy = dict(existing_row) if existing_row is not None else None
        mutation = StagedRowMutation(
            table_name=table_name,
            pk_id=pk_id,
            seq_order=seq_order,
            is_insert=is_insert,
            before_row=before_copy,
            after_row=cloned_next,
        )
        self.staged_mutation_map[key] = mutation
        self.staged_mutations.append(mutation)
        self.staged_audit.append(
            StagedAuditEntry(
                tenant_id=self._actor.tenant_id,
                plant_id=cloned_next.get("plant_id") or self._actor.plant_id,
                actor_user_id=self._actor.user_id,
                actor_role=self._actor.role,
                action=self._action,
                table_name=table_name,
                pk_id=pk_id,
                before_row=before_copy,
                after_row=cloned_next,
                created_at=self._now_iso,
            )
        )

    def set_version(self, entity_key: str, version: int) -> int:
        self.staged_versions[entity_key] = version
        return version

    def bump_version(self, entity_key: str) -> int:
        cur = self.staged_versions.get(entity_key, self._store.versions.get(entity_key, 1))
        nxt = cur + 1
        self.staged_versions[entity_key] = nxt
        return nxt

    def save_idempotency(
        self,
        *,
        raw_key: str,
        operation: str,
        target_id: str,
        request_hash: str,
        status_code: int,
        response: Any,
    ) -> None:
        scoped_key = build_scoped_idempotency_key(
            self._actor.tenant_id,
            self._actor.user_id,
            operation,
            target_id,
            raw_key,
        )
        self.staged_idempotency.append(
            StagedIdempotencySave(
                scoped_key=scoped_key,
                raw_key=raw_key,
                tenant_id=self._actor.tenant_id,
                user_id=self._actor.user_id,
                operation=operation,
                target_id=target_id,
                request_hash=request_hash,
                status_code=status_code,
                response_value=response,
                response_json=json.dumps(response),
                created_at=self._now_iso,
            )
        )

    def on_after_commit(self, hook: Callable[[], None]) -> None:
        self.after_commit_hooks.append(hook)


class RelationalDataStore:
    """
    In-memory indexed view backed by durable SQLite WAL PersistenceStore.
    Source CSV files are read only once for initial seeding and never mutated.
    """

    def __init__(
        self,
        dataset_dir: Optional[str | Path] = None,
        db_path: Optional[str | Path] = None,
        database_url: Optional[str] = None,
    ) -> None:
        default_dataset = (
            Path(__file__).resolve().parents[3]
            / "supply_chain_agent_data_v1_2_1_aligned"
            / "supply_chain_agent_data_v1_2_1"
        )
        resolved_dataset = dataset_dir if dataset_dir is not None else (os.environ.get("DATASET_DIR") or str(default_dataset))
        self.dataset_dir = str(resolved_dataset)
        resolved_dsn = (database_url if database_url is not None else (os.environ.get("DATABASE_URL") or "")).strip()
        db_backend = (os.environ.get("DB_BACKEND") or "").strip().lower()
        local_qa_mode = (os.environ.get("LOCAL_QA_MODE") or "").strip().lower() in {"1", "true", "yes"}
        if local_qa_mode and db_backend != "sqlite":
            raise RuntimeError("LOCAL_QA_MODE requires DB_BACKEND=sqlite to prevent accidental cloud database connections.")
        if db_path is not None:
            self.persistence: Any = PersistenceStore(db_path)
        elif db_backend == "sqlite":
            self.persistence = PersistenceStore(None)
        elif resolved_dsn:
            self.persistence = PostgresPersistenceStore(resolved_dsn)
        else:
            self.persistence = PersistenceStore(None)
        self._write_lock = threading.RLock()

        self.tables: Dict[str, List[CsvRow]] = {}
        self.table_meta: Dict[str, TableMetaRecord] = {}
        self._pk_columns: Dict[str, str] = {}
        self._row_seq_by_key: Dict[str, int] = {}
        self._row_ref_by_key: Dict[str, CsvRow] = {}
        self._next_seq_by_table: Dict[str, int] = {}

        # Primary-key and foreign-key indexes
        self.customers_by_id: Dict[str, CsvRow] = {}
        self.customer_terms_by_customer_id: Dict[str, CsvRow] = {}
        self.products_by_id: Dict[str, CsvRow] = {}
        self.materials_by_id: Dict[str, CsvRow] = {}
        self.suppliers_by_id: Dict[str, CsvRow] = {}
        self.carriers_by_id: Dict[str, CsvRow] = {}
        self.users_by_id: Dict[str, CsvRow] = {}
        self.user_plants_by_user_id: Dict[str, List[str]] = {}
        self.user_plants_by_user_tenant: Dict[str, List[str]] = {}
        self.agents_by_id: Dict[str, CsvRow] = {}
        self.plants_by_id: Dict[str, CsvRow] = {}
        self.plants_by_tenant_plant: Dict[str, CsvRow] = {}
        self.work_centers_by_id: Dict[str, CsvRow] = {}
        self.boms_by_id: Dict[str, CsvRow] = {}
        self.boms_by_product_id: Dict[str, List[CsvRow]] = {}
        self.bom_items_by_bom_id: Dict[str, List[CsvRow]] = {}

        # Order domain indexes
        self.orders_by_id: Dict[str, CsvRow] = {}
        self.order_items_by_order_id: Dict[str, List[CsvRow]] = {}
        self.finance_checks_by_order_id: Dict[str, CsvRow] = {}
        self.finance_requests_by_order_id: Dict[str, List[CsvRow]] = {}
        self.feasibility_plans_by_order_id: Dict[str, List[CsvRow]] = {}
        self.plan_steps_by_plan_id: Dict[str, List[CsvRow]] = {}
        self.promise_checks_by_order_id: Dict[str, List[CsvRow]] = {}
        self.fulfilment_schedules_by_order_id: Dict[str, List[CsvRow]] = {}
        self.order_status_history_by_order_id: Dict[str, List[CsvRow]] = {}
        self.order_changes_by_order_id: Dict[str, List[CsvRow]] = {}
        self.production_orders_by_order_id: Dict[str, List[CsvRow]] = {}

        # Workflow & telemetry indexes
        self.workflows_by_id: Dict[str, CsvRow] = {}
        self.workflows_by_order_id: Dict[str, List[CsvRow]] = {}
        self.workflow_tasks_by_workflow_id: Dict[str, List[CsvRow]] = {}
        self.workflow_events_by_workflow_id: Dict[str, List[CsvRow]] = {}
        self.workflow_exceptions_by_workflow_id: Dict[str, List[CsvRow]] = {}
        self.workflow_exceptions_by_id: Dict[str, CsvRow] = {}
        self.tool_executions_by_task_id: Dict[str, List[CsvRow]] = {}
        self.llm_calls_by_task_id: Dict[str, List[CsvRow]] = {}
        self.grounding_checks_by_task_id: Dict[str, CsvRow] = {}
        self.inbound_messages_by_workflow_id: Dict[str, List[CsvRow]] = {}
        self.outbound_messages_by_workflow_id: Dict[str, List[CsvRow]] = {}
        self.reservations_by_order_id: Dict[str, List[CsvRow]] = {}

        # Inventory indexes
        self.material_policies_by_key: Dict[str, CsvRow] = {}
        self.material_lots_by_material_id: Dict[str, List[CsvRow]] = {}
        self.shortages_by_id: Dict[str, CsvRow] = {}
        self.shortage_impacts_by_alert_id: Dict[str, List[CsvRow]] = {}
        self.shortage_impacts_by_order_id: Dict[str, List[CsvRow]] = {}
        self.transfers_by_id: Dict[str, CsvRow] = {}

        # Procurement indexes
        self.rfqs_by_id: Dict[str, CsvRow] = {}
        self.rfq_suppliers_by_rfq_id: Dict[str, List[CsvRow]] = {}
        self.quotes_by_rfq_id: Dict[str, List[CsvRow]] = {}
        self.awards_by_rfq_id: Dict[str, List[CsvRow]] = {}
        self.po_by_id: Dict[str, CsvRow] = {}
        self.po_lines_by_po_id: Dict[str, List[CsvRow]] = {}
        self.scorecards_by_supplier_id: Dict[str, List[CsvRow]] = {}
        self.risks_by_supplier_id: Dict[str, List[CsvRow]] = {}

        # Approvals indexes
        self.approvals_by_id: Dict[str, CsvRow] = {}
        self.approval_steps_by_approval_id: Dict[str, List[CsvRow]] = {}
        self.approvals_by_subject_id: Dict[str, List[CsvRow]] = {}

        # Inbound & Logistics indexes
        self.asns_by_id: Dict[str, CsvRow] = {}
        self.asn_lines_by_asn_id: Dict[str, List[CsvRow]] = {}
        self.grns_by_id: Dict[str, CsvRow] = {}
        self.grn_lines_by_grn_id: Dict[str, List[CsvRow]] = {}
        self.qc_by_grn_line_id: Dict[str, CsvRow] = {}
        self.shipments_by_id: Dict[str, CsvRow] = {}
        self.shipments_by_order_id: Dict[str, List[CsvRow]] = {}
        self.packages_by_shipment_id: Dict[str, List[CsvRow]] = {}
        self.tracking_by_shipment_id: Dict[str, List[CsvRow]] = {}
        self.eway_by_shipment_id: Dict[str, CsvRow] = {}
        self.pod_by_shipment_id: Dict[str, CsvRow] = {}
        self.pod_by_id: Dict[str, CsvRow] = {}

        # Returns / RMA & Debit Notes indexes
        self.rmas_by_id: Dict[str, CsvRow] = {}
        self.return_items_by_rma_id: Dict[str, List[CsvRow]] = {}
        self.debit_notes_by_id: Dict[str, CsvRow] = {}
        self.debit_notes_by_rma_id: Dict[str, List[CsvRow]] = {}
        self.debit_note_adjustments_by_dn_id: Dict[str, List[CsvRow]] = {}

        # Concurrency versions & scoped idempotency
        self.versions: Dict[str, int] = {}
        self.idempotency_store: Dict[str, ScopedIdempotencyRecord] = {}
        self.load_duration_ms: int = 0
        self._loaded_tenants: set[str] = set()
        self._loaded_tenant_tables: Dict[str, set[str]] = {}
        self._loaded_order_details: Dict[str, set[str]] = {}
        self._loaded_users: set[str] = set()
        self._tenant_row_ref_by_key: Dict[str, CsvRow] = {}

    @staticmethod
    def push_group(target_map: Dict[str, List[CsvRow]], key: str, row: CsvRow) -> None:
        if not key:
            return
        bucket = target_map.get(key)
        if bucket is None:
            bucket = []
            target_map[key] = bucket
        bucket.append(row)

    def _resolve_primary_key(self, table_name: str, row: CsvRow, seq_order: int) -> str:
        if table_name == "user_plants":
            return f"{row.get('user_id', '')}:{row.get('tenant_id', '')}:{row.get('plant_id', '')}"
        if table_name == "plants":
            return row.get("plant_id") or row.get("name") or str(seq_order)
        pk_col = self._pk_columns.get(table_name)
        if pk_col and row.get(pk_col):
            return row[pk_col]
        return str(seq_order)

    def load_all(self) -> None:
        start = time.perf_counter()

        if not self.persistence.is_seeded():
            dataset_path = Path(self.dataset_dir)
            if not dataset_path.exists():
                raise FileNotFoundError(f"Dataset directory not found: {self.dataset_dir}")

            files = sorted(f for f in dataset_path.iterdir() if f.is_file() and f.name.endswith(".csv"))
            seed_payload: List[SeedTablePayload] = []
            initial_versions: List[tuple[str, int, str]] = []
            now = datetime.now(timezone.utc).isoformat()

            for file_path in files:
                table_name = file_path.stem
                raw = file_path.read_text(encoding="utf-8")
                parsed = parse_csv_text(raw)
                pk_col = parsed.columns[0] if parsed.columns else "id"
                self._pk_columns[table_name] = pk_col

                seed_rows: List[SeedRowItem] = []
                for idx, row in enumerate(parsed.rows):
                    pk_id = self._resolve_primary_key(table_name, row, idx)
                    if table_name == "customer_orders" and row.get("order_id"):
                        initial_versions.append((f"order:{row['order_id']}", 1, now))
                    elif table_name == "approval_requests" and row.get("approval_id"):
                        initial_versions.append((f"approval:{row['approval_id']}", 1, now))
                    elif table_name == "transfer_proposals" and row.get("transfer_id"):
                        initial_versions.append((f"transfer:{row['transfer_id']}", 1, now))
                    seed_rows.append(SeedRowItem(pk_id=pk_id, seq_order=idx, row=row))

                seed_payload.append(
                    SeedTablePayload(
                        table_name=table_name,
                        pk_column=pk_col,
                        columns=parsed.columns,
                        rows=seed_rows,
                    )
                )

            ext_schemas = {
                "return_authorizations": ("rma_id", ["rma_id", "return_type", "order_id", "shipment_id", "po_id", "grn_id", "customer_id", "supplier_id", "reason_code", "reason_notes", "status", "requested_by", "authorized_by", "tenant_id", "plant_id", "created_at", "updated_at"]),
                "return_items": ("return_item_id", ["return_item_id", "rma_id", "order_item_id", "po_line_id", "grn_line_id", "product_id", "material_id", "lot_id", "requested_qty", "received_qty", "unit_price", "currency_code", "disposition", "qc_inspection_id", "dispatch_ref", "dispatched_at", "tenant_id", "plant_id", "created_at", "updated_at"]),
                "debit_notes": ("debit_note_id", ["debit_note_id", "rma_id", "po_id", "grn_id", "supplier_id", "currency_code", "subtotal_amount", "tax_amount", "tax_breakdown_json", "freight_amount", "deductions_amount", "total_amount", "approval_id", "finance_request_id", "finance_handoff_ref", "status", "issued_at", "settled_at", "tenant_id", "plant_id", "created_at", "updated_at"]),
                "debit_note_adjustments": ("adjustment_id", ["adjustment_id", "debit_note_id", "adjustment_type", "description", "rate_pct", "amount", "tenant_id", "plant_id", "created_at", "updated_at"]),
            }
            existing_names = {p.table_name for p in seed_payload}
            for tbl_name, (pk_col_name, cols_list) in ext_schemas.items():
                if tbl_name not in existing_names:
                    self._pk_columns[tbl_name] = pk_col_name
                    seed_payload.append(
                        SeedTablePayload(
                            table_name=tbl_name,
                            pk_column=pk_col_name,
                            columns=cols_list,
                            rows=[],
                        )
                    )

            self.persistence.seed_initial_dataset(seed_payload, initial_versions)

        loaded = self.persistence.load_all_state()
        self.tables = loaded.tables
        self.table_meta = loaded.table_meta
        self._pk_columns = loaded.pk_columns
        for tbl_name, pk_col_name in (
            ("return_authorizations", "rma_id"),
            ("return_items", "return_item_id"),
            ("debit_notes", "debit_note_id"),
            ("debit_note_adjustments", "adjustment_id"),
        ):
            self._pk_columns.setdefault(tbl_name, pk_col_name)
            self.tables.setdefault(tbl_name, [])
        self.versions = loaded.versions
        self.idempotency_store = loaded.idempotency
        self._loaded_tenants.clear()
        self._loaded_tenant_tables.clear()
        self._loaded_order_details.clear()
        self._loaded_users.clear()

        self._build_indexes()
        self.load_duration_ms = round((time.perf_counter() - start) * 1000)

    def get_table(self, name: str) -> List[CsvRow]:
        rows = self.tables.get(name)
        if rows is None:
            rows = []
            self.tables[name] = rows
        return rows

    def get_tenant_table(
        self,
        table_name: str,
        tenant_id: str,
        *,
        include_global: bool = False,
    ) -> List[CsvRow]:
        """Returns only rows belonging to tenant_id (and optionally GLOBAL reference rows)."""
        if not tenant_id:
            raise PermissionError(f'Tenant context is required to read "{table_name}".')
        allowed = (tenant_id, "GLOBAL") if include_global else (tenant_id,)
        return [
            r for r in self.get_table(table_name)
            if "tenant_id" not in r or r.get("tenant_id") in allowed
        ]

    def get_tenant_row(
        self,
        table_name: str,
        pk_id: str,
        tenant_id: str,
        *,
        include_global: bool = False,
    ) -> Optional[CsvRow]:
        """Tenant-keyed row lookup safe against cross-tenant primary-key collisions."""
        if not tenant_id:
            raise PermissionError(f'Tenant context is required to read "{table_name}:{pk_id}".')
        row = self._tenant_row_ref_by_key.get(f"{tenant_id}:{table_name}:{pk_id}")
        if row is not None:
            return row
        if include_global:
            return self._tenant_row_ref_by_key.get(f"GLOBAL:{table_name}:{pk_id}")
        return None

    def get_version(self, entity_key: str) -> int:
        return self.versions.get(entity_key, 1)

    def ensure_user_scope_loaded(self, user_id: str) -> None:
        """
        Loads only the requesting user's users_and_roles, user_plants, and authorized
        tenants rows from PostgreSQL if not yet cached. No-op for SQLite persistence.
        """
        loader = getattr(self.persistence, "load_user_scope", None)
        if loader is None or not user_id:
            return
        with self._write_lock:
            if user_id in self._loaded_users:
                return
            scoped = loader(user_id)
            for tbl, rows in scoped.items():
                existing = self.tables.get(tbl, [])
                existing_keys = {
                    self._resolve_primary_key(tbl, r, idx)
                    for idx, r in enumerate(existing)
                }
                merged = list(existing)
                for idx, r in enumerate(rows):
                    pk = self._resolve_primary_key(tbl, r, len(merged) + idx)
                    if pk not in existing_keys:
                        merged.append(r)
                        existing_keys.add(pk)
                self.tables[tbl] = merged
                meta = self.table_meta.get(tbl)
                if meta is not None:
                    self.table_meta[tbl] = TableMetaRecord(
                        name=meta.name,
                        row_count=len(merged),
                        columns=meta.columns,
                    )
            self._loaded_users.add(user_id)
            self._build_indexes()

    def ensure_tenant_tables_loaded(self, tenant_id: str, table_names: Sequence[str]) -> None:
        """
        Lazily loads only the requested subset of tables for tenant_id (plus GLOBAL
        reference rows) when using PostgreSQL persistence, preventing duplicate loads
        across concurrent requests. No-op for SQLite persistence.
        """
        if not tenant_id or tenant_id == "GLOBAL":
            raise PermissionError(
                f'Tenant context is required before loading tenant state (got "{tenant_id or "UNSET"}").'
            )
        if getattr(self.persistence, "load_tables_state", None) is None:
            return
        with self._write_lock:
            loaded = self._loaded_tenant_tables.setdefault(tenant_id, set())
            missing: List[str] = []
            seen: set[str] = set()
            for t in table_names:
                if t in seen:
                    continue
                seen.add(t)
                if (not self.table_meta or t in self.table_meta) and t not in loaded:
                    missing.append(t)
            if not missing:
                return
            self.refresh_tables(missing, tenant_id=tenant_id)
            loaded.update(missing)
            if self.table_meta and loaded.issuperset(self.table_meta.keys()):
                self._loaded_tenants.add(tenant_id)

    def ensure_order_detail_loaded(self, tenant_id: str, order_id: str) -> None:
        """
        Loads small master tables (cached per tenant) plus targeted single-order rows
        for the 15 heavy order-detail history/workflow tables without marking those
        partial history tables as fully loaded for the tenant.
        """
        if not tenant_id or tenant_id == "GLOBAL":
            raise PermissionError(
                f'Tenant context is required before loading order detail (got "{tenant_id or "UNSET"}").'
            )
        loader = getattr(self.persistence, "load_order_detail_state", None)
        if loader is None or not order_id:
            return
        master_tables = (
            "customers",
            "customer_terms",
            "products",
            "boms",
            "bom_items",
            "materials",
            "agents",
            "carriers",
            "shortage_alerts",
            "shortage_impacts",
            "order_items",
            "finance_checks",
        )
        self.ensure_tenant_tables_loaded(tenant_id, master_tables)
        with self._write_lock:
            loaded_orders = self._loaded_order_details.setdefault(tenant_id, set())
            if order_id in loaded_orders:
                return
            already_full = list(self._loaded_tenant_tables.get(tenant_id, set()))
            targeted_rows, versions = loader(tenant_id, order_id, skip_tables=already_full)
            for tbl, rows in targeted_rows.items():
                existing = self.tables.setdefault(tbl, [])
                for idx, row in enumerate(rows):
                    pk_id = self._resolve_primary_key(tbl, row, len(existing) + idx)
                    tkey = f"{tenant_id}:{tbl}:{pk_id}"
                    live_ref = self._tenant_row_ref_by_key.get(tkey)
                    if live_ref is not None:
                        live_ref.clear()
                        live_ref.update(row)
                    else:
                        existing.append(row)
                meta = self.table_meta.get(tbl)
                if meta is not None:
                    self.table_meta[tbl] = TableMetaRecord(
                        name=meta.name,
                        row_count=len(existing),
                        columns=meta.columns,
                    )
            self.versions.update(versions)
            self._build_indexes()
            loaded_orders.add(order_id)

    def ensure_tenant_loaded(self, tenant_id: str) -> None:
        """
        Loads all tenant-scoped tables for the given tenant_id on demand (plus GLOBAL
        reference rows) when using PostgreSQL persistence. No-op for SQLite persistence.
        """
        if not tenant_id or tenant_id == "GLOBAL":
            raise PermissionError(
                f'Tenant context is required before loading tenant state (got "{tenant_id or "UNSET"}").'
            )
        if getattr(self.persistence, "load_tables_state", None) is None:
            return
        with self._write_lock:
            if tenant_id in self._loaded_tenants:
                return
            self.ensure_tenant_tables_loaded(tenant_id, list(self.table_meta.keys()))
            self._loaded_tenants.add(tenant_id)

    def run_with_tenant_context(
        self,
        tenant_id: str,
        fn: Callable[[], T],
        *,
        tables: Optional[Sequence[str]] = None,
    ) -> T:
        """
        Executes a background worker or scheduled job under an explicit, validated
        tenant context, ensuring required tenant tables and app.tenant_id are established.
        """
        if not tenant_id or tenant_id == "GLOBAL":
            raise PermissionError(
                f'Background task requires an explicit tenant_id (got "{tenant_id or "UNSET"}").'
            )
        if tables is not None:
            self.ensure_tenant_tables_loaded(tenant_id, tables)
        else:
            self.ensure_tenant_loaded(tenant_id)
        with self.distributed_transaction([], tenant_id=tenant_id):
            return fn()

    def refresh_tables(
        self,
        table_names: Sequence[str],
        *,
        tenant_id: Optional[str] = None,
    ) -> None:
        """
        Refreshes specified tables and governance state from PostgreSQL persistence
        inside an active locked transaction so multi-worker reads see committed writes.
        When tenant_id is provided, loads only that tenant's rows (plus GLOBAL reference
        rows) and merges them cleanly. No-op for single-process SQLite persistence.
        """
        loader = getattr(self.persistence, "load_tables_state", None)
        if loader is None:
            return
        with self._write_lock:
            try:
                refreshed, versions, idempotency = loader(table_names, tenant_id=tenant_id)
            except TypeError:
                refreshed, versions, idempotency = loader(table_names)
            for tbl, rows in refreshed.items():
                meta_cols = self.table_meta[tbl].columns if tbl in self.table_meta else []
                has_tenant_col = (
                    "tenant_id" in meta_cols
                    or any("tenant_id" in r for r in rows)
                    or any("tenant_id" in r for r in (self.tables.get(tbl) or []))
                )
                if tenant_id and self.tables.get(tbl) is not None and has_tenant_col:
                    kept = [
                        r for r in self.tables[tbl]
                        if r.get("tenant_id") not in (tenant_id, "GLOBAL")
                    ]
                    self.tables[tbl] = kept + rows
                else:
                    self.tables[tbl] = rows
                meta = self.table_meta.get(tbl)
                if meta is not None:
                    self.table_meta[tbl] = TableMetaRecord(
                        name=meta.name,
                        row_count=len(self.tables[tbl]),
                        columns=meta.columns,
                    )
            self.versions.update(versions)
            self.idempotency_store.update(idempotency)
            self._build_indexes()

    @contextmanager
    def distributed_transaction(
        self,
        lock_keys: Sequence[str],
        *,
        refresh_tables: Sequence[str] = (),
        row_locks: Sequence[Tuple[str, str]] = (),
        tenant_id: Optional[str] = None,
    ) -> Iterator[None]:
        """
        For PostgreSQL persistence, opens a database transaction holding deterministic
        advisory locks, SELECT ... FOR UPDATE row locks, and transaction-scoped
        app.tenant_id GUC, then refreshes the target tables before yielding.
        No-op wrapper for SQLite persistence.
        """
        dist_fn = getattr(self.persistence, "distributed_transaction", None)
        if dist_fn is None:
            yield
            return
        with self._write_lock:
            with dist_fn(lock_keys, row_locks=row_locks, tenant_id=tenant_id):
                if refresh_tables:
                    self.refresh_tables(refresh_tables, tenant_id=tenant_id)
                yield

    def run_transaction(
        self,
        actor: TransactionActor,
        action: str,
        fn: Callable[[StoreTransaction], T],
    ) -> T:
        """
        Executes a multi-table mutation atomically inside SQLite WAL (BEGIN IMMEDIATE ... COMMIT)
        under a datastore-level RLock so sequence allocation, commit, and in-memory index
        updates are serialized without deadlocking nested calls.
        """
        with self._write_lock:
            now_iso = datetime.now(timezone.utc).isoformat()
            tx = StoreTransaction(self, actor, action, now_iso)
            result = fn(tx)

            version_updates = [(k, v, now_iso) for k, v in tx.staged_versions.items()]
            if tx.staged_mutations or version_updates or tx.staged_idempotency:
                self.persistence.commit_transaction(
                    TransactionBatch(
                        row_mutations=tx.staged_mutations,
                        version_updates=version_updates,
                        idempotency_saves=tx.staged_idempotency,
                        audit_entries=tx.staged_audit,
                        tenant_id=actor.tenant_id,
                    )
                )

            # Apply committed state into memory & indexes strictly AFTER SQLite COMMIT succeeded
            for mut in tx.staged_mutations:
                key = f"{mut.table_name}:{mut.pk_id}"
                row_tid = str(mut.after_row.get("tenant_id") or "").strip()
                tkey = f"{row_tid}:{key}" if row_tid else ""
                existing_ref = (
                    self._tenant_row_ref_by_key.get(tkey)
                    if tkey
                    else self._row_ref_by_key.get(key)
                )
                if existing_ref is not None:
                    existing_ref.clear()
                    existing_ref.update(mut.after_row)
                else:
                    live_row = dict(mut.after_row)
                    arr = self.get_table(mut.table_name)
                    arr.append(live_row)
                    self._row_ref_by_key[key] = live_row
                    if tkey:
                        self._tenant_row_ref_by_key[tkey] = live_row
                    self._row_seq_by_key[key] = mut.seq_order
                    self._next_seq_by_table[mut.table_name] = max(
                        self._next_seq_by_table.get(mut.table_name, 0),
                        mut.seq_order + 1,
                    )
                    meta = self.table_meta.get(mut.table_name)
                    if meta is not None:
                        self.table_meta[mut.table_name] = TableMetaRecord(
                            name=meta.name,
                            row_count=len(arr),
                            columns=meta.columns,
                        )

            for k, v in tx.staged_versions.items():
                self.versions[k] = v

            for idem in tx.staged_idempotency:
                self.idempotency_store[idem.scoped_key] = ScopedIdempotencyRecord(
                    scoped_key=idem.scoped_key,
                    raw_key=idem.raw_key,
                    tenant_id=idem.tenant_id,
                    user_id=idem.user_id,
                    operation=idem.operation,
                    target_id=idem.target_id,
                    request_hash=idem.request_hash,
                    status_code=idem.status_code,
                    response_value=idem.response_value,
                    created_at=idem.created_at,
                )

            for hook in tx.after_commit_hooks:
                hook()

            return result

    def get_user_plants(self, user_id: str, tenant_id: str) -> List[str]:
        return list(self.user_plants_by_user_tenant.get(f"{user_id}:{tenant_id}", []))

    def get_material_policy(self, tenant_id: str, plant_id: str, material_id: str) -> Optional[CsvRow]:
        return self.material_policies_by_key.get(f"{tenant_id}:{plant_id}:{material_id}")

    def get_plant(self, plant_id: str, tenant_id: Optional[str] = None) -> Optional[CsvRow]:
        if tenant_id is not None:
            return self.plants_by_tenant_plant.get(f"{tenant_id}:{plant_id}")
        return self.plants_by_id.get(plant_id)

    def get_live_row(self, table_name: str, pk_id: str) -> Optional[CsvRow]:
        return self._row_ref_by_key.get(f"{table_name}:{pk_id}")

    def exists_for_other_tenant(self, table_name: str, pk_id: str, tenant_id: str) -> bool:
        """
        Presence-only check indicating whether a primary key exists under a different
        or missing tenant_id, without exposing any record fields.
        """
        row = self._row_ref_by_key.get(f"{table_name}:{pk_id}")
        if row is None:
            return False
        row_tid = str(row.get("tenant_id") or "").strip()
        return row_tid != tenant_id

    def close(self) -> None:
        self.persistence.close()

    def _clear_indexes(self) -> None:
        self._row_seq_by_key.clear()
        self._row_ref_by_key.clear()
        self._tenant_row_ref_by_key.clear()
        self._next_seq_by_table.clear()
        self.customers_by_id.clear()
        self.customer_terms_by_customer_id.clear()
        self.products_by_id.clear()
        self.materials_by_id.clear()
        self.suppliers_by_id.clear()
        self.carriers_by_id.clear()
        self.users_by_id.clear()
        self.user_plants_by_user_id.clear()
        self.user_plants_by_user_tenant.clear()
        self.agents_by_id.clear()
        self.plants_by_id.clear()
        self.plants_by_tenant_plant.clear()
        self.work_centers_by_id.clear()
        self.boms_by_id.clear()
        self.boms_by_product_id.clear()
        self.bom_items_by_bom_id.clear()
        self.orders_by_id.clear()
        self.order_items_by_order_id.clear()
        self.finance_checks_by_order_id.clear()
        self.finance_requests_by_order_id.clear()
        self.feasibility_plans_by_order_id.clear()
        self.plan_steps_by_plan_id.clear()
        self.promise_checks_by_order_id.clear()
        self.fulfilment_schedules_by_order_id.clear()
        self.order_status_history_by_order_id.clear()
        self.order_changes_by_order_id.clear()
        self.production_orders_by_order_id.clear()
        self.workflows_by_id.clear()
        self.workflows_by_order_id.clear()
        self.workflow_tasks_by_workflow_id.clear()
        self.workflow_events_by_workflow_id.clear()
        self.workflow_exceptions_by_workflow_id.clear()
        self.workflow_exceptions_by_id.clear()
        self.tool_executions_by_task_id.clear()
        self.llm_calls_by_task_id.clear()
        self.grounding_checks_by_task_id.clear()
        self.inbound_messages_by_workflow_id.clear()
        self.outbound_messages_by_workflow_id.clear()
        self.reservations_by_order_id.clear()
        self.material_policies_by_key.clear()
        self.material_lots_by_material_id.clear()
        self.shortages_by_id.clear()
        self.shortage_impacts_by_alert_id.clear()
        self.shortage_impacts_by_order_id.clear()
        self.transfers_by_id.clear()
        self.rfqs_by_id.clear()
        self.rfq_suppliers_by_rfq_id.clear()
        self.quotes_by_rfq_id.clear()
        self.awards_by_rfq_id.clear()
        self.po_by_id.clear()
        self.po_lines_by_po_id.clear()
        self.scorecards_by_supplier_id.clear()
        self.risks_by_supplier_id.clear()
        self.approvals_by_id.clear()
        self.approval_steps_by_approval_id.clear()
        self.approvals_by_subject_id.clear()
        self.asns_by_id.clear()
        self.asn_lines_by_asn_id.clear()
        self.grns_by_id.clear()
        self.grn_lines_by_grn_id.clear()
        self.qc_by_grn_line_id.clear()
        self.shipments_by_id.clear()
        self.shipments_by_order_id.clear()
        self.packages_by_shipment_id.clear()
        self.tracking_by_shipment_id.clear()
        self.eway_by_shipment_id.clear()
        self.pod_by_shipment_id.clear()
        self.pod_by_id.clear()
        self.rmas_by_id.clear()
        self.return_items_by_rma_id.clear()
        self.debit_notes_by_id.clear()
        self.debit_notes_by_rma_id.clear()
        self.debit_note_adjustments_by_dn_id.clear()
        self.shipments_by_id.clear()
        self.shipments_by_order_id.clear()
        self.packages_by_shipment_id.clear()
        self.tracking_by_shipment_id.clear()
        self.eway_by_shipment_id.clear()
        self.pod_by_shipment_id.clear()
        self.pod_by_id.clear()

    def _build_indexes(self) -> None:
        self._clear_indexes()

        for table_name, rows in self.tables.items():
            for idx, row in enumerate(rows):
                pk_id = self._resolve_primary_key(table_name, row, idx)
                key = f"{table_name}:{pk_id}"
                self._row_seq_by_key[key] = idx
                self._row_ref_by_key[key] = row
                row_tid = row.get("tenant_id")
                if row_tid:
                    self._tenant_row_ref_by_key[f"{row_tid}:{table_name}:{pk_id}"] = row
            self._next_seq_by_table[table_name] = len(rows)

        for r in self.get_table("customers"):
            self.customers_by_id[r["customer_id"]] = r
        for r in self.get_table("customer_terms"):
            self.customer_terms_by_customer_id[r["customer_id"]] = r
        for r in self.get_table("products"):
            self.products_by_id[r["product_id"]] = r
        for r in self.get_table("materials"):
            self.materials_by_id[r["material_id"]] = r
        for r in self.get_table("suppliers"):
            self.suppliers_by_id[r["supplier_id"]] = r
        for r in self.get_table("carriers"):
            self.carriers_by_id[r["carrier_id"]] = r
        for r in self.get_table("users_and_roles"):
            self.users_by_id[r["user_id"]] = r

        for r in self.get_table("user_plants"):
            uid = r.get("user_id", "")
            pid = r.get("plant_id", "")
            tid = r.get("tenant_id", "")
            u_list = self.user_plants_by_user_id.setdefault(uid, [])
            if pid and pid not in u_list:
                u_list.append(pid)
            ut_list = self.user_plants_by_user_tenant.setdefault(f"{uid}:{tid}", [])
            if pid and pid not in ut_list:
                ut_list.append(pid)

        for r in self.get_table("agents"):
            self.agents_by_id[r["agent_id"]] = r
        for r in self.get_table("plants"):
            self.plants_by_id[r["plant_id"]] = r
            self.plants_by_tenant_plant[f"{r.get('tenant_id', '')}:{r['plant_id']}"] = r
        for r in self.get_table("work_centers"):
            self.work_centers_by_id[r["work_center_id"]] = r
        for r in self.get_table("bill_of_materials"):
            self.boms_by_id[r["bom_id"]] = r
            self.push_group(self.boms_by_product_id, r["product_id"], r)
        for r in self.get_table("bom_items"):
            self.push_group(self.bom_items_by_bom_id, r["bom_id"], r)

        # Orders
        for r in self.get_table("customer_orders"):
            oid = r["order_id"]
            self.orders_by_id[oid] = r
            self.versions.setdefault(f"order:{oid}", 1)
        for r in self.get_table("customer_order_items"):
            self.push_group(self.order_items_by_order_id, r["order_id"], r)
        for r in self.get_table("finance_checks"):
            self.finance_checks_by_order_id[r["order_id"]] = r
        for r in self.get_table("finance_requests"):
            self.push_group(self.finance_requests_by_order_id, r["order_id"], r)
        for r in self.get_table("feasibility_plans"):
            self.push_group(self.feasibility_plans_by_order_id, r["order_id"], r)
        for r in self.get_table("plan_steps"):
            self.push_group(self.plan_steps_by_plan_id, r["plan_id"], r)
        for r in self.get_table("promise_checks"):
            self.push_group(self.promise_checks_by_order_id, r["order_id"], r)
        for r in self.get_table("order_fulfilment_schedules"):
            self.push_group(self.fulfilment_schedules_by_order_id, r["order_id"], r)
        for r in self.get_table("order_status_history"):
            self.push_group(self.order_status_history_by_order_id, r["order_id"], r)
        for r in self.get_table("order_changes"):
            self.push_group(self.order_changes_by_order_id, r["order_id"], r)
        for r in self.get_table("production_work_orders"):
            self.push_group(self.production_orders_by_order_id, r["order_id"], r)

        # Workflows & Telemetry
        for r in self.get_table("workflows"):
            self.workflows_by_id[r["workflow_id"]] = r
            self.push_group(self.workflows_by_order_id, r["order_id"], r)
        for r in self.get_table("workflow_tasks"):
            self.push_group(self.workflow_tasks_by_workflow_id, r["workflow_id"], r)
        for r in self.get_table("workflow_events"):
            self.push_group(self.workflow_events_by_workflow_id, r["workflow_id"], r)
        for r in self.get_table("workflow_exceptions"):
            self.workflow_exceptions_by_id[r["exception_id"]] = r
            self.push_group(self.workflow_exceptions_by_workflow_id, r["workflow_id"], r)
        for r in self.get_table("agent_tool_executions"):
            self.push_group(self.tool_executions_by_task_id, r["task_id"], r)
        for r in self.get_table("llm_calls"):
            self.push_group(self.llm_calls_by_task_id, r["task_id"], r)
        for r in self.get_table("grounding_checks"):
            self.grounding_checks_by_task_id[r["task_id"]] = r
        for r in self.get_table("inbound_messages"):
            self.push_group(self.inbound_messages_by_workflow_id, r["workflow_id"], r)
        for r in self.get_table("outbound_messages"):
            self.push_group(self.outbound_messages_by_workflow_id, r["workflow_id"], r)
        for r in self.get_table("stock_reservations"):
            self.push_group(self.reservations_by_order_id, r["order_id"], r)

        # Inventory
        for r in self.get_table("material_policies"):
            self.material_policies_by_key[f"{r.get('tenant_id', '')}:{r['plant_id']}:{r['material_id']}"] = r
        for r in self.get_table("material_lots"):
            self.push_group(self.material_lots_by_material_id, r["material_id"], r)
        for r in self.get_table("shortage_alerts"):
            self.shortages_by_id[r["alert_id"]] = r
        for r in self.get_table("shortage_impacts"):
            self.push_group(self.shortage_impacts_by_alert_id, r["alert_id"], r)
            self.push_group(self.shortage_impacts_by_order_id, r["customer_order_id"], r)
        for r in self.get_table("transfer_proposals"):
            tid = r["transfer_id"]
            self.transfers_by_id[tid] = r
            self.versions.setdefault(f"transfer:{tid}", 1)

        # Procurement
        for r in self.get_table("rfqs"):
            self.rfqs_by_id[r["rfq_id"]] = r
        for r in self.get_table("rfq_suppliers"):
            self.push_group(self.rfq_suppliers_by_rfq_id, r["rfq_id"], r)
        for r in self.get_table("supplier_quotes"):
            self.push_group(self.quotes_by_rfq_id, r["rfq_id"], r)
        for r in self.get_table("award_decisions"):
            self.push_group(self.awards_by_rfq_id, r["rfq_id"], r)
        for r in self.get_table("purchase_orders"):
            self.po_by_id[r["po_id"]] = r
        for r in self.get_table("purchase_order_lines"):
            self.push_group(self.po_lines_by_po_id, r["po_id"], r)
        for r in self.get_table("supplier_scorecards"):
            self.push_group(self.scorecards_by_supplier_id, r["supplier_id"], r)
        for r in self.get_table("supplier_risk_assessments"):
            self.push_group(self.risks_by_supplier_id, r["supplier_id"], r)

        # Approvals
        for r in self.get_table("approval_requests"):
            aid = r["approval_id"]
            self.approvals_by_id[aid] = r
            self.versions.setdefault(f"approval:{aid}", 1)
            self.push_group(self.approvals_by_subject_id, r["subject_id"], r)
        for r in self.get_table("approval_steps"):
            self.push_group(self.approval_steps_by_approval_id, r["approval_id"], r)

        # Inbound & Logistics
        for r in self.get_table("asns"):
            self.asns_by_id[r["asn_id"]] = r
        for r in self.get_table("asn_lines"):
            self.push_group(self.asn_lines_by_asn_id, r["asn_id"], r)
        for r in self.get_table("goods_receipt_notes"):
            self.grns_by_id[r["grn_id"]] = r
        for r in self.get_table("grn_lines"):
            self.push_group(self.grn_lines_by_grn_id, r["grn_id"], r)
        for r in self.get_table("qc_inspections"):
            self.qc_by_grn_line_id[r["grn_line_id"]] = r
        for r in self.get_table("shipments"):
            self.shipments_by_id[r["shipment_id"]] = r
            self.push_group(self.shipments_by_order_id, r["order_id"], r)
        for r in self.get_table("shipment_packages"):
            self.push_group(self.packages_by_shipment_id, r["shipment_id"], r)
        for r in self.get_table("tracking_events"):
            self.push_group(self.tracking_by_shipment_id, r["shipment_id"], r)
        for r in self.get_table("eway_bills"):
            self.eway_by_shipment_id[r["shipment_id"]] = r
        for r in self.get_table("proof_of_delivery"):
            self.pod_by_shipment_id[r["shipment_id"]] = r
            self.pod_by_id[r["pod_id"]] = r

        # Returns / RMA & Debit Notes
        for r in self.get_table("return_authorizations"):
            rid = r["rma_id"]
            self.rmas_by_id[rid] = r
            self.versions.setdefault(f"rma:{rid}", 1)
        for r in self.get_table("return_items"):
            self.push_group(self.return_items_by_rma_id, r["rma_id"], r)
        for r in self.get_table("debit_notes"):
            dnid = r["debit_note_id"]
            self.debit_notes_by_id[dnid] = r
            self.versions.setdefault(f"debit_note:{dnid}", 1)
            self.push_group(self.debit_notes_by_rma_id, r["rma_id"], r)
        for r in self.get_table("debit_note_adjustments"):
            self.push_group(self.debit_note_adjustments_by_dn_id, r["debit_note_id"], r)
