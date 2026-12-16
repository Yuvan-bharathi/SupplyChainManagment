from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


StoredRow = Dict[str, str]


@dataclass(frozen=True)
class SeedRowItem:
    pk_id: str
    seq_order: int
    row: StoredRow


@dataclass(frozen=True)
class SeedTablePayload:
    table_name: str
    pk_column: str
    columns: List[str]
    rows: List[SeedRowItem]


@dataclass(frozen=True)
class StagedRowMutation:
    table_name: str
    pk_id: str
    seq_order: int
    is_insert: bool
    before_row: Optional[StoredRow]
    after_row: StoredRow


@dataclass(frozen=True)
class StagedAuditEntry:
    tenant_id: str
    plant_id: Optional[str]
    actor_user_id: str
    actor_role: str
    action: str
    table_name: str
    pk_id: str
    before_row: Optional[StoredRow]
    after_row: StoredRow
    created_at: str


@dataclass(frozen=True)
class ScopedIdempotencyRecord:
    scoped_key: str
    raw_key: str
    tenant_id: str
    user_id: str
    operation: str
    target_id: str
    request_hash: str
    status_code: int
    response_value: Any
    created_at: str


@dataclass(frozen=True)
class StagedIdempotencySave:
    scoped_key: str
    raw_key: str
    tenant_id: str
    user_id: str
    operation: str
    target_id: str
    request_hash: str
    status_code: int
    response_value: Any
    response_json: str
    created_at: str


@dataclass(frozen=True)
class TransactionBatch:
    row_mutations: List[StagedRowMutation]
    version_updates: List[tuple[str, int, str]]
    idempotency_saves: List[StagedIdempotencySave]
    audit_entries: List[StagedAuditEntry]
    tenant_id: Optional[str] = None


@dataclass(frozen=True)
class TableMetaRecord:
    name: str
    row_count: int
    columns: List[str]


@dataclass
class LoadedRuntimeState:
    tables: Dict[str, List[StoredRow]]
    table_meta: Dict[str, TableMetaRecord]
    pk_columns: Dict[str, str]
    versions: Dict[str, int]
    idempotency: Dict[str, ScopedIdempotencyRecord]


def build_scoped_idempotency_key(
    tenant_id: str,
    user_id: str,
    operation: str,
    target_id: str,
    raw_key: str,
) -> str:
    return f"{tenant_id}::{user_id}::{operation}::{target_id}::{raw_key}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def merge_ncr_lines(
    existing_lines: List[Dict[str, Any]],
    new_lines: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Deduplicate and append new rejected lines onto existing NCR draft lines."""
    merged = list(existing_lines or [])
    seen = {
        (
            str(l.get("grn_line_id") or ""),
            str(l.get("material_id") or ""),
            str(l.get("lot_id") or ""),
            float(l.get("rejected_qty") or 0.0),
        )
        for l in merged
    }
    for nl in new_lines or []:
        sig = (
            str(nl.get("grn_line_id") or ""),
            str(nl.get("material_id") or ""),
            str(nl.get("lot_id") or ""),
            float(nl.get("rejected_qty") or 0.0),
        )
        if sig not in seen:
            merged.append(dict(nl))
            seen.add(sig)
    return merged


class PersistenceStore:
    """
    Durable runtime persistence adapter backed by Python's built-in sqlite3 (WAL mode).
    Uses explicit BEGIN IMMEDIATE / COMMIT / ROLLBACK transactions and preserves source CSVs.
    """

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        default_db = Path(__file__).resolve().parents[3] / "backend" / "data" / "scm_runtime.sqlite"
        resolved = db_path if db_path is not None else (os.environ.get("SCM_DB_PATH") or str(default_db))
        self.db_path = str(resolved)

        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        # isolation_level=None disables sqlite3 implicit transactions so BEGIN IMMEDIATE / COMMIT / ROLLBACK are explicit.
        self._db_lock = threading.RLock()
        self.db = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._configure_database()

    def _configure_database(self) -> None:
        try:
            self.db.execute("PRAGMA journal_mode = WAL;")
        except sqlite3.OperationalError:
            self.db.execute("PRAGMA journal_mode = DELETE;")
        self.db.execute("PRAGMA synchronous = NORMAL;")
        self.db.execute("PRAGMA foreign_keys = ON;")
        self.db.execute("PRAGMA busy_timeout = 5000;")

        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS runtime_meta (
              meta_key TEXT PRIMARY KEY,
              meta_value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS table_meta (
              table_name TEXT PRIMARY KEY,
              pk_column TEXT NOT NULL,
              columns_json TEXT NOT NULL,
              row_count INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runtime_rows (
              table_name TEXT NOT NULL,
              pk_id TEXT NOT NULL,
              seq_order INTEGER NOT NULL,
              tenant_id TEXT,
              plant_id TEXT,
              row_json TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (table_name, pk_id),
              FOREIGN KEY (table_name) REFERENCES table_meta(table_name) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_runtime_rows_table_seq
              ON runtime_rows(table_name, seq_order);

            CREATE TABLE IF NOT EXISTS entity_versions (
              entity_key TEXT PRIMARY KEY,
              version INTEGER NOT NULL,
              updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS mutation_audit_log (
              seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
              tenant_id TEXT NOT NULL,
              plant_id TEXT,
              actor_user_id TEXT NOT NULL,
              actor_role TEXT NOT NULL,
              action TEXT NOT NULL,
              table_name TEXT NOT NULL,
              pk_id TEXT NOT NULL,
              before_json TEXT,
              after_json TEXT NOT NULL,
              created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ncr_drafts (
              ncr_id TEXT PRIMARY KEY,
              tenant_id TEXT NOT NULL,
              grn_id TEXT NOT NULL,
              revision INTEGER NOT NULL DEFAULT 1,
              plant_id TEXT NOT NULL,
              po_id TEXT NOT NULL DEFAULT '',
              supplier_id TEXT NOT NULL DEFAULT '',
              lot_id TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'DRAFT',
              approved_by TEXT,
              assigned_role TEXT NOT NULL DEFAULT 'Quality User',
              supplier_notified INTEGER NOT NULL DEFAULT 0,
              lines_json TEXT NOT NULL DEFAULT '[]',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(tenant_id, grn_id, revision)
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_ncr_drafts_active_draft
              ON ncr_drafts(tenant_id, grn_id)
              WHERE status = 'DRAFT';
            """
        )

        self._migrate_legacy_idempotency_if_needed()
        self._create_scoped_idempotency_tables()
        self._migrate_legacy_user_plants_if_needed()

    def _create_scoped_idempotency_tables(self) -> None:
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS idempotency_records (
              scoped_key TEXT PRIMARY KEY,
              raw_key TEXT NOT NULL,
              tenant_id TEXT NOT NULL,
              user_id TEXT NOT NULL,
              operation TEXT NOT NULL,
              target_id TEXT NOT NULL,
              request_hash TEXT NOT NULL,
              status_code INTEGER NOT NULL,
              response_json TEXT NOT NULL,
              created_at TEXT NOT NULL
            )
            """
        )
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS legacy_idempotency_archive (
              raw_key TEXT PRIMARY KEY,
              request_hash TEXT NOT NULL,
              status_code INTEGER NOT NULL,
              response_json TEXT NOT NULL,
              migrated_at TEXT NOT NULL
            )
            """
        )

    def _migrate_legacy_idempotency_if_needed(self) -> None:
        cols = [row["name"] for row in self.db.execute("PRAGMA table_info('idempotency_records')").fetchall()]
        if not cols or "scoped_key" in cols:
            return

        legacy_rows = self.db.execute(
            "SELECT idempotency_key, request_hash, status_code, response_json, created_at FROM idempotency_records"
        ).fetchall()

        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("DROP TABLE idempotency_records;")
            self._create_scoped_idempotency_tables()
            migrated_at = _utc_now_iso()

            for lr in legacy_rows:
                target_id = ""
                try:
                    parsed = json.loads(lr["response_json"])
                    if isinstance(parsed, dict):
                        target_id = str(parsed.get("id") or parsed.get("approvalId") or "")
                except Exception:
                    target_id = ""

                audit = (
                    self.db.execute(
                        "SELECT tenant_id, actor_user_id, action, pk_id FROM mutation_audit_log "
                        "WHERE pk_id = ? AND action = 'DECIDE_APPROVAL' ORDER BY seq_id DESC LIMIT 1",
                        (target_id,),
                    ).fetchone()
                    if target_id
                    else None
                )

                if audit and audit["tenant_id"] and audit["actor_user_id"] and target_id:
                    operation = "POST:/approvals/decisions"
                    scoped_key = build_scoped_idempotency_key(
                        audit["tenant_id"],
                        audit["actor_user_id"],
                        operation,
                        target_id,
                        lr["idempotency_key"],
                    )
                    self.db.execute(
                        "INSERT OR IGNORE INTO idempotency_records "
                        "(scoped_key, raw_key, tenant_id, user_id, operation, target_id, request_hash, status_code, response_json, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            scoped_key,
                            lr["idempotency_key"],
                            audit["tenant_id"],
                            audit["actor_user_id"],
                            operation,
                            target_id,
                            lr["request_hash"] or "__LEGACY_UNHASHED__",
                            lr["status_code"],
                            lr["response_json"],
                            lr["created_at"],
                        ),
                    )
                else:
                    self.db.execute(
                        "INSERT OR REPLACE INTO legacy_idempotency_archive "
                        "(raw_key, request_hash, status_code, response_json, migrated_at) VALUES (?, ?, ?, ?, ?)",
                        (
                            lr["idempotency_key"],
                            lr["request_hash"] or "",
                            lr["status_code"],
                            lr["response_json"],
                            migrated_at,
                        ),
                    )

            self.db.execute("COMMIT")
        except Exception:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def _migrate_legacy_user_plants_if_needed(self) -> None:
        rows = self.db.execute(
            "SELECT pk_id, seq_order, tenant_id, plant_id, row_json, updated_at "
            "FROM runtime_rows WHERE table_name = 'user_plants'"
        ).fetchall()
        legacy_rows = [r for r in rows if len(str(r["pk_id"]).split(":")) < 3]
        if not legacy_rows:
            return

        self.db.execute("BEGIN IMMEDIATE")
        try:
            for r in legacy_rows:
                parsed = json.loads(r["row_json"])
                resolved_tenant = parsed.get("tenant_id") or r["tenant_id"] or "T001"
                resolved_plant = parsed.get("plant_id") or r["plant_id"] or ""
                new_pk = f"{parsed.get('user_id', '')}:{resolved_tenant}:{resolved_plant}"
                self.db.execute(
                    "DELETE FROM runtime_rows WHERE table_name = 'user_plants' AND pk_id = ?",
                    (r["pk_id"],),
                )
                self.db.execute(
                    "INSERT OR REPLACE INTO runtime_rows "
                    "(table_name, pk_id, seq_order, tenant_id, plant_id, row_json, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        "user_plants",
                        new_pk,
                        r["seq_order"],
                        resolved_tenant,
                        resolved_plant or None,
                        r["row_json"],
                        r["updated_at"],
                    ),
                )
            self.db.execute("COMMIT")
        except Exception:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def is_seeded(self) -> bool:
        row = self.db.execute(
            "SELECT meta_value FROM runtime_meta WHERE meta_key = ?",
            ("csv_seeded_v1",),
        ).fetchone()
        return bool(row and row["meta_value"] == "true")

    def seed_initial_dataset(
        self,
        seed_tables: List[SeedTablePayload],
        initial_versions: List[tuple[str, int, str]],
    ) -> None:
        now = _utc_now_iso()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for tbl in seed_tables:
                self.db.execute(
                    "INSERT OR REPLACE INTO table_meta (table_name, pk_column, columns_json, row_count) VALUES (?, ?, ?, ?)",
                    (tbl.table_name, tbl.pk_column, json.dumps(tbl.columns), len(tbl.rows)),
                )
                row_params = [
                    (
                        tbl.table_name,
                        item.pk_id,
                        item.seq_order,
                        item.row.get("tenant_id") or "T001",
                        item.row.get("plant_id") or None,
                        json.dumps(item.row),
                        item.row.get("updated_at") or item.row.get("created_at") or now,
                    )
                    for item in tbl.rows
                ]
                self.db.executemany(
                    "INSERT OR REPLACE INTO runtime_rows "
                    "(table_name, pk_id, seq_order, tenant_id, plant_id, row_json, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    row_params,
                )

            if initial_versions:
                self.db.executemany(
                    "INSERT OR REPLACE INTO entity_versions (entity_key, version, updated_at) VALUES (?, ?, ?)",
                    initial_versions,
                )

            self.db.execute(
                "INSERT OR REPLACE INTO runtime_meta (meta_key, meta_value) VALUES (?, ?)",
                ("csv_seeded_v1", "true"),
            )
            self.db.execute(
                "INSERT OR REPLACE INTO runtime_meta (meta_key, meta_value) VALUES (?, ?)",
                ("seeded_at", now),
            )
            self.db.execute("COMMIT")
        except Exception:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def load_all_state(self) -> LoadedRuntimeState:
        tables: Dict[str, List[StoredRow]] = {}
        table_meta: Dict[str, TableMetaRecord] = {}
        pk_columns: Dict[str, str] = {}
        versions: Dict[str, int] = {}
        idempotency: Dict[str, ScopedIdempotencyRecord] = {}

        for m in self.db.execute(
            "SELECT table_name, pk_column, columns_json, row_count FROM table_meta"
        ).fetchall():
            name = str(m["table_name"])
            tables[name] = []
            pk_columns[name] = str(m["pk_column"])
            table_meta[name] = TableMetaRecord(
                name=name,
                row_count=int(m["row_count"]),
                columns=json.loads(m["columns_json"]),
            )

        for r in self.db.execute(
            "SELECT table_name, row_json FROM runtime_rows ORDER BY table_name ASC, seq_order ASC"
        ).fetchall():
            tbl_rows = tables.get(str(r["table_name"]))
            if tbl_rows is not None:
                tbl_rows.append(json.loads(r["row_json"]))

        for v in self.db.execute("SELECT entity_key, version FROM entity_versions").fetchall():
            versions[str(v["entity_key"])] = int(v["version"])

        for id_row in self.db.execute(
            "SELECT scoped_key, raw_key, tenant_id, user_id, operation, target_id, request_hash, status_code, response_json, created_at "
            "FROM idempotency_records"
        ).fetchall():
            scoped_key = str(id_row["scoped_key"])
            idempotency[scoped_key] = ScopedIdempotencyRecord(
                scoped_key=scoped_key,
                raw_key=str(id_row["raw_key"]),
                tenant_id=str(id_row["tenant_id"]),
                user_id=str(id_row["user_id"]),
                operation=str(id_row["operation"]),
                target_id=str(id_row["target_id"]),
                request_hash=str(id_row["request_hash"]),
                status_code=int(id_row["status_code"]),
                response_value=json.loads(id_row["response_json"]),
                created_at=str(id_row["created_at"]),
            )

        return LoadedRuntimeState(
            tables=tables,
            table_meta=table_meta,
            pk_columns=pk_columns,
            versions=versions,
            idempotency=idempotency,
        )

    def commit_transaction(self, batch: TransactionBatch) -> None:
        now = _utc_now_iso()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            affected_tables: set[str] = set()
            for m in batch.row_mutations:
                if m.table_name == "supplier_quote_lines":
                    cols = [
                        "quote_line_id", "quote_id", "rfq_id", "material_id", "quantity",
                        "unit_price", "freight", "duty_tax", "landed_cost",
                        "tenant_id", "plant_id", "created_at", "updated_at",
                    ]
                    self.db.execute(
                        "INSERT OR IGNORE INTO table_meta (table_name, pk_column, columns_json, row_count) "
                        "VALUES (?, ?, ?, 0)",
                        (m.table_name, "quote_line_id", json.dumps(cols)),
                    )
                self.db.execute(
                    "INSERT OR REPLACE INTO runtime_rows "
                    "(table_name, pk_id, seq_order, tenant_id, plant_id, row_json, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        m.table_name,
                        m.pk_id,
                        m.seq_order,
                        m.after_row.get("tenant_id") or "T001",
                        m.after_row.get("plant_id") or None,
                        json.dumps(m.after_row),
                        m.after_row.get("updated_at") or m.after_row.get("created_at") or now,
                    ),
                )
                affected_tables.add(m.table_name)

            for tbl in affected_tables:
                self.db.execute(
                    "UPDATE table_meta SET row_count = (SELECT COUNT(*) FROM runtime_rows WHERE table_name = ?) "
                    "WHERE table_name = ?",
                    (tbl, tbl),
                )

            if batch.version_updates:
                self.db.executemany(
                    "INSERT OR REPLACE INTO entity_versions (entity_key, version, updated_at) VALUES (?, ?, ?)",
                    batch.version_updates,
                )

            if batch.idempotency_saves:
                self.db.executemany(
                    "INSERT OR IGNORE INTO idempotency_records "
                    "(scoped_key, raw_key, tenant_id, user_id, operation, target_id, request_hash, status_code, response_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            item.scoped_key,
                            item.raw_key,
                            item.tenant_id,
                            item.user_id,
                            item.operation,
                            item.target_id,
                            item.request_hash,
                            item.status_code,
                            item.response_json,
                            item.created_at,
                        )
                        for item in batch.idempotency_saves
                    ],
                )

            if batch.audit_entries:
                self.db.executemany(
                    "INSERT INTO mutation_audit_log "
                    "(tenant_id, plant_id, actor_user_id, actor_role, action, table_name, pk_id, before_json, after_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            a.tenant_id,
                            a.plant_id,
                            a.actor_user_id,
                            a.actor_role,
                            a.action,
                            a.table_name,
                            a.pk_id,
                            json.dumps(a.before_row) if a.before_row is not None else None,
                            json.dumps(a.after_row),
                            a.created_at,
                        )
                        for a in batch.audit_entries
                    ],
                )

            self.db.execute("COMMIT")
        except Exception:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def get_audit_entries(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM mutation_audit_log ORDER BY seq_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def upsert_ncr_draft(
        self,
        tenant_id: str,
        grn_id: str,
        plant_id: str,
        po_id: str = "",
        supplier_id: str = "",
        lot_id: str = "",
        rejected_lines: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Atomically create an NCR draft, append lines to an active DRAFT, or start a new revision if no longer DRAFT."""
        now = _utc_now_iso()
        new_lines = list(rejected_lines or [])
        with self._db_lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute(
                    "SELECT * FROM ncr_drafts WHERE tenant_id = ? AND grn_id = ? ORDER BY revision DESC LIMIT 1",
                    (tenant_id, grn_id),
                ).fetchone()
                if row is not None and str(row["status"]) == "DRAFT":
                    existing_lines = json.loads(row["lines_json"] or "[]")
                    merged_lines = merge_ncr_lines(existing_lines, new_lines)
                    next_lot = str(row["lot_id"] or lot_id or (merged_lines[0].get("lot_id") if merged_lines else "") or "")
                    self.db.execute(
                        "UPDATE ncr_drafts SET lines_json = ?, lot_id = ?, updated_at = ? WHERE ncr_id = ?",
                        (json.dumps(merged_lines), next_lot, now, row["ncr_id"]),
                    )
                    self.db.execute("COMMIT")
                    out = dict(row)
                    out["lines_json"] = json.dumps(merged_lines)
                    out["lot_id"] = next_lot
                    out["updated_at"] = now
                    return out

                next_rev = (int(row["revision"]) + 1) if row is not None else 1
                ncr_id = f"NCR-{grn_id}" if next_rev == 1 else f"NCR-{grn_id}-R{next_rev}"
                primary_lot = str(lot_id or (new_lines[0].get("lot_id") if new_lines else "") or "")
                self.db.execute(
                    """
                    INSERT INTO ncr_drafts (
                        ncr_id, tenant_id, grn_id, revision, plant_id, po_id, supplier_id,
                        lot_id, status, approved_by, assigned_role, supplier_notified,
                        lines_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'DRAFT', NULL, 'Quality User', 0, ?, ?, ?)
                    """,
                    (
                        ncr_id,
                        tenant_id,
                        grn_id,
                        next_rev,
                        plant_id,
                        po_id,
                        supplier_id,
                        primary_lot,
                        json.dumps(new_lines),
                        now,
                        now,
                    ),
                )
                self.db.execute("COMMIT")
                return {
                    "ncr_id": ncr_id,
                    "tenant_id": tenant_id,
                    "grn_id": grn_id,
                    "revision": next_rev,
                    "plant_id": plant_id,
                    "po_id": po_id,
                    "supplier_id": supplier_id,
                    "lot_id": primary_lot,
                    "status": "DRAFT",
                    "approved_by": None,
                    "assigned_role": "Quality User",
                    "supplier_notified": 0,
                    "lines_json": json.dumps(new_lines),
                    "created_at": now,
                    "updated_at": now,
                }
            except Exception:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def update_ncr_draft_status(
        self,
        tenant_id: str,
        ncr_id: str,
        status: str,
        approved_by: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        now = _utc_now_iso()
        with self._db_lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute(
                    "UPDATE ncr_drafts SET status = ?, approved_by = ?, updated_at = ? WHERE tenant_id = ? AND ncr_id = ?",
                    (status, approved_by, now, tenant_id, ncr_id),
                )
                row = self.db.execute(
                    "SELECT * FROM ncr_drafts WHERE tenant_id = ? AND ncr_id = ?",
                    (tenant_id, ncr_id),
                ).fetchone()
                self.db.execute("COMMIT")
                return dict(row) if row is not None else None
            except Exception:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def list_ncr_drafts(
        self,
        tenant_id: str,
        plant_id: Optional[str] = None,
        grn_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses = ["tenant_id = ?"]
        params: List[Any] = [tenant_id]
        if plant_id and plant_id.upper() != "ALL":
            clauses.append("plant_id = ?")
            params.append(plant_id)
        if grn_id:
            clauses.append("grn_id = ?")
            params.append(grn_id)
        sql = f"SELECT * FROM ncr_drafts WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, revision DESC"
        with self._db_lock:
            rows = self.db.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self.db.close()
