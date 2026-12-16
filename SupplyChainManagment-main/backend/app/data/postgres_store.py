from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import psycopg
from psycopg.rows import dict_row

from app.data.persistence_store import (
    LoadedRuntimeState,
    ScopedIdempotencyRecord,
    SeedTablePayload,
    StoredRow,
    TableMetaRecord,
    TransactionBatch,
    _utc_now_iso,
    merge_ncr_lines,
)


_GOVERNANCE_TABLES = {
    "scm_entity_versions",
    "scm_idempotency_records",
    "scm_mutation_audit_log",
    "scm_approval_escalations",
    "scm_approval_metadata",
}

_NUMERIC_TYPES = {
    "smallint",
    "integer",
    "bigint",
    "decimal",
    "numeric",
    "real",
    "double precision",
}


class PostgresPersistenceStore:
    """
    PostgreSQL (Neon) persistence backend for RelationalDataStore.
    Reads directly from existing `public.*` tables without overwriting or re-seeding
    existing data, stores governance metadata in `scm_*` tables, and persists mutations
    atomically inside PostgreSQL transactions.
    """

    def __init__(self, dsn: str, governance_db_path: Optional[str | Path] = None) -> None:
        self.dsn = dsn
        self.db_path = "postgresql://neon"
        self._db_lock = threading.RLock()
        self._in_distributed_tx = False
        self._health_check_interval_s: float = 30.0
        self._last_activity_at: float = 0.0
        self._conn = self._connect()
        self._table_col_types: Dict[str, Dict[str, str]] = {}
        self._table_columns: Dict[str, List[str]] = {}
        self._pk_columns: Dict[str, str] = {}
        self._gov_db: Optional[sqlite3.Connection] = None
        default_gov = Path(__file__).resolve().parents[2] / "data" / "scm_governance.sqlite"
        self._governance_db_path = str(
            governance_db_path if governance_db_path is not None else (os.environ.get("SCM_GOVERNANCE_DB_PATH") or default_gov)
        )
        self._ensure_governance_tables()

    def _connect(self) -> psycopg.Connection[Any]:
        conn = psycopg.connect(
            self.dsn,
            autocommit=False,
            connect_timeout=10,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=3,
        )
        self._last_activity_at = time.monotonic()
        return conn

    def _discard_and_reconnect(self) -> psycopg.Connection[Any]:
        try:
            if not self._conn.closed:
                self._conn.close()
        except Exception:
            pass
        self._conn = self._connect()
        return self._conn

    def _get_conn(self) -> psycopg.Connection[Any]:
        with self._db_lock:
            if self._in_distributed_tx:
                return self._conn
            if self._conn.closed:
                return self._discard_and_reconnect()

            tx_status = getattr(getattr(self._conn, "info", None), "transaction_status", None)
            if tx_status == psycopg.pq.TransactionStatus.INERROR:
                try:
                    self._conn.rollback()
                except (psycopg.OperationalError, psycopg.InterfaceError):
                    return self._discard_and_reconnect()

            last_activity = getattr(self, "_last_activity_at", None)
            interval_s = getattr(self, "_health_check_interval_s", 30.0)
            if last_activity is not None and (time.monotonic() - last_activity) >= interval_s:
                try:
                    with self._conn.cursor() as cur:
                        cur.execute("SELECT 1;")
                    self._conn.commit()
                    self._last_activity_at = time.monotonic()
                except (psycopg.OperationalError, psycopg.InterfaceError):
                    return self._discard_and_reconnect()

            return self._conn

    @contextmanager
    def _read_session(self) -> Iterator[psycopg.Connection[Any]]:
        """Acquires a healthy connection for read operations and prevents aborted tx leaks."""
        conn = self._get_conn()
        try:
            yield conn
            if not self._in_distributed_tx:
                conn.commit()
            self._last_activity_at = time.monotonic()
        except (psycopg.OperationalError, psycopg.InterfaceError):
            if not self._in_distributed_tx:
                try:
                    if not conn.closed:
                        conn.close()
                except Exception:
                    pass
            raise
        except Exception:
            if not self._in_distributed_tx and not conn.closed:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise

    def _init_sqlite_governance(self) -> None:
        if self._governance_db_path != ":memory:":
            Path(self._governance_db_path).parent.mkdir(parents=True, exist_ok=True)
        self._gov_db = sqlite3.connect(self._governance_db_path, isolation_level=None, check_same_thread=False)
        self._gov_db.row_factory = sqlite3.Row
        self._gov_db.execute("PRAGMA journal_mode = WAL;")
        self._gov_db.execute("PRAGMA synchronous = NORMAL;")
        self._gov_db.executescript(
            """
            CREATE TABLE IF NOT EXISTS entity_versions (
                entity_key TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );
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
            CREATE TABLE IF NOT EXISTS approval_escalations (
                approval_id TEXT NOT NULL,
                escalated_level TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                escalated_at TEXT NOT NULL,
                PRIMARY KEY (approval_id, escalated_level)
            );
            CREATE TABLE IF NOT EXISTS approval_metadata (
                approval_id TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL,
                requester_user_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )

    def _ensure_governance_tables(self) -> None:
        conn = self._get_conn()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS public.scm_entity_versions (
                            entity_key TEXT PRIMARY KEY,
                            version INTEGER NOT NULL,
                            updated_at TEXT NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS public.scm_idempotency_records (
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
                        );

                        CREATE TABLE IF NOT EXISTS public.scm_mutation_audit_log (
                            seq_id BIGSERIAL PRIMARY KEY,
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

                        CREATE TABLE IF NOT EXISTS public.scm_approval_escalations (
                            approval_id TEXT NOT NULL,
                            escalated_level TEXT NOT NULL,
                            tenant_id TEXT NOT NULL,
                            escalated_at TEXT NOT NULL,
                            PRIMARY KEY (approval_id, escalated_level)
                        );

                        CREATE TABLE IF NOT EXISTS public.scm_approval_metadata (
                            approval_id TEXT PRIMARY KEY,
                            tenant_id TEXT NOT NULL,
                            requester_user_id TEXT NOT NULL,
                            created_at TEXT NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS public.scm_ncr_drafts (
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

                        CREATE UNIQUE INDEX IF NOT EXISTS idx_scm_ncr_drafts_active_draft
                            ON public.scm_ncr_drafts(tenant_id, grn_id)
                            WHERE status = 'DRAFT';
                        """
                    )
        except psycopg.errors.InsufficientPrivilege as exc:
            conn.rollback()
            is_prod = (
                os.environ.get("NODE_ENV") == "production"
                or os.environ.get("APP_ENV") == "production"
                or os.environ.get("SCM_ENV") == "production"
                or os.environ.get("REQUIRE_POSTGRES_GOVERNANCE", "").strip().lower() == "true"
            )
            if is_prod:
                raise RuntimeError(
                    "PostgreSQL governance tables could not be ensured (InsufficientPrivilege); "
                    "SQLite governance fallback is disabled in production."
                ) from exc
            self._init_sqlite_governance()

        if self._gov_db is None:
            try:
                with conn.transaction():
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            ALTER TABLE IF EXISTS public.approval_requests
                                ADD COLUMN IF NOT EXISTS requester_user_id TEXT;
                            ALTER TABLE IF EXISTS public.approval_requests
                                ADD COLUMN IF NOT EXISTS escalated_level TEXT;
                            """
                        )
            except psycopg.errors.InsufficientPrivilege:
                conn.rollback()

    def is_seeded(self) -> bool:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_type = 'BASE TABLE'
                  AND table_name NOT IN ('scm_entity_versions', 'scm_idempotency_records', 'scm_mutation_audit_log', 'scm_approval_escalations', 'scm_approval_metadata');
                """
            )
            row = cur.fetchone()
            return bool(row and int(row[0]) > 0)

    def seed_initial_dataset(
        self,
        tables_payload: List[SeedTablePayload],
        initial_versions: List[Tuple[str, int, str]],
    ) -> None:
        # Neon DB is already populated externally; never overwrite existing public tables.
        return None

    @staticmethod
    def _cell_to_str(val: Any) -> str:
        if val is None:
            return ""
        if isinstance(val, bool):
            return "True" if val else "False"
        if isinstance(val, (dict, list)):
            return json.dumps(val)
        if isinstance(val, Decimal):
            normalized = val.normalize()
            s = format(normalized, "f")
            return s[:-2] if s.endswith(".0") else s
        if isinstance(val, float):
            return str(int(val)) if val.is_integer() else str(val)
        return str(val)

    @staticmethod
    def _coerce_param(val: Optional[str], data_type: str) -> Any:
        if val is None or val == "":
            if data_type in _NUMERIC_TYPES or data_type in ("boolean", "json", "jsonb") or "timestamp" in data_type or data_type == "date":
                return None
            return ""
        if data_type in ("smallint", "integer", "bigint"):
            try:
                return int(float(val))
            except (ValueError, TypeError):
                return None
        if data_type in ("decimal", "numeric", "real", "double precision"):
            try:
                return float(val)
            except (ValueError, TypeError):
                return None
        if data_type == "boolean":
            return str(val).strip().lower() in ("true", "1", "yes")
        if data_type in ("json", "jsonb"):
            try:
                json.loads(val)
                return val
            except Exception:
                return json.dumps(val)
        return str(val)

    def load_all_state(self) -> LoadedRuntimeState:
        conn = self._get_conn()
        tables: Dict[str, List[StoredRow]] = {}
        table_meta: Dict[str, TableMetaRecord] = {}
        pk_columns: Dict[str, str] = {}
        col_types: Dict[str, Dict[str, str]] = {}
        col_lists: Dict[str, List[str]] = {}

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.table_name, c.column_name, c.data_type
                FROM information_schema.columns c
                JOIN information_schema.tables t
                  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                WHERE c.table_schema = 'public'
                  AND t.table_type = 'BASE TABLE'
                  AND c.table_name NOT IN ('scm_entity_versions', 'scm_idempotency_records', 'scm_mutation_audit_log', 'scm_approval_escalations', 'scm_approval_metadata')
                ORDER BY c.table_name, c.ordinal_position;
                """
            )
            for tbl, col_name, dtype in cur.fetchall():
                col_lists.setdefault(tbl, []).append(col_name)
                col_types.setdefault(tbl, {})[col_name] = dtype

        self._table_columns = col_lists
        self._table_col_types = col_types
        self._has_version_tenant_col = False

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'scm_entity_versions'
                  AND column_name = 'tenant_id';
                """
            )
            self._has_version_tenant_col = cur.fetchone() is not None

        with conn.cursor(row_factory=dict_row) as dict_cur:
            for tbl, cols in col_lists.items():
                pk_col = cols[0] if cols else "id"
                pk_columns[tbl] = pk_col
                if tbl in ("currencies", "uom_conversions") and "tenant_id" in col_types.get(tbl, {}):
                    dict_cur.execute(
                        f'SELECT * FROM "public"."{tbl}" WHERE "tenant_id" = %s;',
                        ("GLOBAL",),
                    )
                    raw_rows = dict_cur.fetchall()
                    converted: List[StoredRow] = [
                        {k: self._cell_to_str(v) for k, v in r.items()}
                        for r in raw_rows
                    ]
                else:
                    # Do not preload tenant-owned tables across all tenants at startup.
                    converted = []
                tables[tbl] = converted
                table_meta[tbl] = TableMetaRecord(
                    name=tbl,
                    row_count=len(converted),
                    columns=list(cols),
                )

            self._pk_columns = pk_columns

            # Governance state (versions and idempotency) is loaded per-tenant on demand
            # via load_tables_state(..., tenant_id=...) rather than preloading all tenants.
            versions: Dict[str, int] = {}
            idempotency: Dict[str, ScopedIdempotencyRecord] = {}

        # Hydrate approval metadata/escalations onto approval_requests rows if columns are absent
        self._hydrate_approval_tables(tables)

        # End implicit read transaction cleanly
        if not self._in_distributed_tx:
            conn.commit()

        return LoadedRuntimeState(
            tables=tables,
            table_meta=table_meta,
            pk_columns=pk_columns,
            versions=versions,
            idempotency=idempotency,
        )

    @staticmethod
    def _advisory_lock_key(key: str) -> int:
        digest = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big", signed=True)

    def _load_governance_maps(
        self,
        *,
        tenant_id: Optional[str] = None,
    ) -> Tuple[Dict[str, int], Dict[str, ScopedIdempotencyRecord]]:
        versions: Dict[str, int] = {}
        idempotency: Dict[str, ScopedIdempotencyRecord] = {}
        if self._gov_db is not None:
            for vr in self._gov_db.execute("SELECT entity_key, version FROM entity_versions").fetchall():
                versions[str(vr["entity_key"])] = int(vr["version"])
            idem_rows = (
                self._gov_db.execute("SELECT * FROM idempotency_records WHERE tenant_id = ?", (tenant_id,)).fetchall()
                if tenant_id
                else self._gov_db.execute("SELECT * FROM idempotency_records").fetchall()
            )
            for ir in idem_rows:
                idempotency[str(ir["scoped_key"])] = ScopedIdempotencyRecord(
                    scoped_key=str(ir["scoped_key"]),
                    raw_key=str(ir["raw_key"]),
                    tenant_id=str(ir["tenant_id"]),
                    user_id=str(ir["user_id"]),
                    operation=str(ir["operation"]),
                    target_id=str(ir["target_id"]),
                    request_hash=str(ir["request_hash"]),
                    status_code=int(ir["status_code"]),
                    response_value=json.loads(ir["response_json"]),
                    created_at=str(ir["created_at"]),
                )
            return versions, idempotency

        conn = self._get_conn()
        with conn.cursor(row_factory=dict_row) as dict_cur:
            if tenant_id and getattr(self, "_has_version_tenant_col", False):
                dict_cur.execute(
                    "SELECT entity_key, version FROM public.scm_entity_versions WHERE tenant_id = %s OR tenant_id IS NULL;",
                    (tenant_id,),
                )
            else:
                dict_cur.execute("SELECT entity_key, version FROM public.scm_entity_versions;")
            for vr in dict_cur.fetchall():
                versions[str(vr["entity_key"])] = int(vr["version"])
            if tenant_id:
                dict_cur.execute("SELECT * FROM public.scm_idempotency_records WHERE tenant_id = %s;", (tenant_id,))
            else:
                dict_cur.execute("SELECT * FROM public.scm_idempotency_records;")
            for ir in dict_cur.fetchall():
                idempotency[str(ir["scoped_key"])] = ScopedIdempotencyRecord(
                    scoped_key=str(ir["scoped_key"]),
                    raw_key=str(ir["raw_key"]),
                    tenant_id=str(ir["tenant_id"]),
                    user_id=str(ir["user_id"]),
                    operation=str(ir["operation"]),
                    target_id=str(ir["target_id"]),
                    request_hash=str(ir["request_hash"]),
                    status_code=int(ir["status_code"]),
                    response_value=json.loads(ir["response_json"]),
                    created_at=str(ir["created_at"]),
                )
        return versions, idempotency

    def _hydrate_approval_tables(self, tables: Dict[str, List[StoredRow]]) -> None:
        approvals = tables.get("approval_requests")
        if not approvals:
            return
        meta_by_id: Dict[str, str] = {}
        esc_by_id: Dict[str, str] = {}
        if self._gov_db is not None:
            for r in self._gov_db.execute("SELECT approval_id, requester_user_id FROM approval_metadata").fetchall():
                meta_by_id[str(r["approval_id"])] = str(r["requester_user_id"])
            for r in self._gov_db.execute(
                "SELECT approval_id, escalated_level FROM approval_escalations ORDER BY escalated_at ASC"
            ).fetchall():
                esc_by_id[str(r["approval_id"])] = str(r["escalated_level"])
        else:
            conn = self._get_conn()
            with conn.cursor(row_factory=dict_row) as dict_cur:
                dict_cur.execute("SELECT approval_id, requester_user_id FROM public.scm_approval_metadata;")
                for r in dict_cur.fetchall():
                    meta_by_id[str(r["approval_id"])] = str(r["requester_user_id"])
                dict_cur.execute(
                    "SELECT approval_id, escalated_level FROM public.scm_approval_escalations ORDER BY escalated_at ASC;"
                )
                for r in dict_cur.fetchall():
                    esc_by_id[str(r["approval_id"])] = str(r["escalated_level"])

        for row in approvals:
            aid = row.get("approval_id", "")
            if not row.get("requester_user_id") and aid in meta_by_id:
                row["requester_user_id"] = meta_by_id[aid]
            if not row.get("escalated_level") and aid in esc_by_id:
                row["escalated_level"] = esc_by_id[aid]

    @contextmanager
    def distributed_transaction(
        self,
        lock_keys: Sequence[str],
        row_locks: Sequence[Tuple[str, str]] = (),
        *,
        tenant_id: Optional[str] = None,
    ) -> Iterator[None]:
        """
        Acquires deterministic PostgreSQL transaction-scoped advisory locks,
        SELECT ... FOR UPDATE row locks, and transaction-scoped app.tenant_id GUC
        inside a single PostgreSQL transaction. Reentrant within the same worker thread.
        """
        with self._db_lock:
            conn = self._get_conn()
            if self._in_distributed_tx:
                with conn.cursor() as cur:
                    if tenant_id:
                        cur.execute("SELECT set_config('app.tenant_id', %s, true);", (tenant_id,))
                    for key in sorted(set(lock_keys)):
                        cur.execute("SELECT pg_advisory_xact_lock(%s);", (self._advisory_lock_key(key),))
                    for tbl, pk_id in sorted(set(row_locks)):
                        if tbl in self._table_col_types and pk_id:
                            pk_col = self._pk_columns.get(tbl, "id")
                            pk_val = self._coerce_param(pk_id, self._table_col_types[tbl].get(pk_col, "text"))
                            if tenant_id and "tenant_id" in self._table_col_types[tbl]:
                                cur.execute(
                                    f'SELECT 1 FROM "public"."{tbl}" WHERE "{pk_col}" = %s AND "tenant_id" = %s FOR UPDATE;',
                                    (pk_val, tenant_id),
                                )
                            else:
                                cur.execute(
                                    f'SELECT 1 FROM "public"."{tbl}" WHERE "{pk_col}" = %s FOR UPDATE;',
                                    (pk_val,),
                                )
                yield
                return

            with conn.transaction():
                self._in_distributed_tx = True
                try:
                    with conn.cursor() as cur:
                        if tenant_id:
                            cur.execute("SELECT set_config('app.tenant_id', %s, true);", (tenant_id,))
                        for key in sorted(set(lock_keys)):
                            cur.execute("SELECT pg_advisory_xact_lock(%s);", (self._advisory_lock_key(key),))
                        for tbl, pk_id in sorted(set(row_locks)):
                            if tbl in self._table_col_types and pk_id:
                                pk_col = self._pk_columns.get(tbl, "id")
                                pk_val = self._coerce_param(pk_id, self._table_col_types[tbl].get(pk_col, "text"))
                                if tenant_id and "tenant_id" in self._table_col_types[tbl]:
                                    cur.execute(
                                        f'SELECT 1 FROM "public"."{tbl}" WHERE "{pk_col}" = %s AND "tenant_id" = %s FOR UPDATE;',
                                        (pk_val, tenant_id),
                                    )
                                else:
                                    cur.execute(
                                        f'SELECT 1 FROM "public"."{tbl}" WHERE "{pk_col}" = %s FOR UPDATE;',
                                        (pk_val,),
                                    )
                    yield
                    self._last_activity_at = time.monotonic()
                finally:
                    self._in_distributed_tx = False

    def load_user_scope(self, user_id: str) -> Dict[str, List[StoredRow]]:
        """Loads only the requesting user's identity/tenant-grant rows without preloading other tenants."""
        clean_uid = (user_id or "").strip()
        if not clean_uid:
            return {}
        with self._db_lock:
            with self._read_session() as conn:
                scoped: Dict[str, List[StoredRow]] = {}
                tenant_ids: List[str] = []
                with conn.cursor(row_factory=dict_row) as dict_cur:
                    dict_cur.execute("SELECT set_config('app.lookup_user_id', %s, true);", (clean_uid,))
                    if "users_and_roles" in self._table_columns:
                        dict_cur.execute(
                            'SELECT * FROM "public"."users_and_roles" WHERE "user_id" = %s;',
                            (clean_uid,),
                        )
                        rows = [{k: self._cell_to_str(v) for k, v in r.items()} for r in dict_cur.fetchall()]
                        scoped["users_and_roles"] = rows
                        for r in rows:
                            tid = str(r.get("tenant_id") or "").strip()
                            if tid and tid not in tenant_ids:
                                tenant_ids.append(tid)
                    if "user_plants" in self._table_columns:
                        dict_cur.execute(
                            'SELECT * FROM "public"."user_plants" WHERE "user_id" = %s;',
                            (clean_uid,),
                        )
                        rows = [{k: self._cell_to_str(v) for k, v in r.items()} for r in dict_cur.fetchall()]
                        scoped["user_plants"] = rows
                        for r in rows:
                            tid = str(r.get("tenant_id") or "").strip()
                            if tid and tid not in tenant_ids:
                                tenant_ids.append(tid)
                    if tenant_ids and "tenants" in self._table_columns:
                        dict_cur.execute(
                            'SELECT * FROM "public"."tenants" WHERE "tenant_id" = ANY(%s);',
                            (tenant_ids,),
                        )
                        scoped["tenants"] = [
                            {k: self._cell_to_str(v) for k, v in r.items()}
                            for r in dict_cur.fetchall()
                        ]
                    dict_cur.execute("SELECT set_config('app.lookup_user_id', %s, true);", ("",))
                return scoped

    def load_tables_state(
        self,
        table_names: Sequence[str],
        *,
        tenant_id: Optional[str] = None,
    ) -> Tuple[Dict[str, List[StoredRow]], Dict[str, int], Dict[str, ScopedIdempotencyRecord]]:
        valid_tables = [tbl for tbl in table_names if tbl in self._table_columns]
        for tbl in valid_tables:
            col_types = self._table_col_types.get(tbl, {})
            if "tenant_id" in col_types and not tenant_id and tbl not in ("currencies", "uom_conversions"):
                raise PermissionError(
                    f'Tenant context is required to load tenant-scoped table "{tbl}".'
                )

        with self._db_lock, self._read_session() as conn:
            refreshed: Dict[str, List[StoredRow]] = {}
            if len(valid_tables) > 8 and hasattr(conn, "pipeline"):
                with conn.pipeline():
                    cur_init = conn.cursor()
                    if tenant_id:
                        cur_init.execute("SELECT set_config('app.tenant_id', %s, true);", (tenant_id,))
                    cur_init.close()
                    pipelined: List[Tuple[str, Any]] = []
                    for tbl in valid_tables:
                        col_types = self._table_col_types.get(tbl, {})
                        c = conn.cursor(row_factory=dict_row)
                        if "tenant_id" in col_types:
                            if not tenant_id:
                                c.execute(
                                    f'SELECT * FROM "public"."{tbl}" WHERE "tenant_id" = %s;',
                                    ("GLOBAL",),
                                )
                            elif tbl in ("currencies", "uom_conversions"):
                                c.execute(
                                    f'SELECT * FROM "public"."{tbl}" WHERE "tenant_id" IN (%s, %s);',
                                    (tenant_id, "GLOBAL"),
                                )
                            else:
                                c.execute(
                                    f'SELECT * FROM "public"."{tbl}" WHERE "tenant_id" = %s;',
                                    (tenant_id,),
                                )
                        else:
                            c.execute(f'SELECT * FROM "public"."{tbl}";')
                        pipelined.append((tbl, c))
                    for tbl, c in pipelined:
                        raw_rows = c.fetchall()
                        refreshed[tbl] = [
                            {k: self._cell_to_str(v) for k, v in r.items()}
                            for r in raw_rows
                        ]
                        c.close()
            else:
                with conn.cursor(row_factory=dict_row) as dict_cur:
                    if tenant_id:
                        dict_cur.execute("SELECT set_config('app.tenant_id', %s, true);", (tenant_id,))
                    for tbl in valid_tables:
                        col_types = self._table_col_types.get(tbl, {})
                        if "tenant_id" in col_types:
                            if not tenant_id:
                                dict_cur.execute(
                                    f'SELECT * FROM "public"."{tbl}" WHERE "tenant_id" = %s;',
                                    ("GLOBAL",),
                                )
                            elif tbl in ("currencies", "uom_conversions"):
                                dict_cur.execute(
                                    f'SELECT * FROM "public"."{tbl}" WHERE "tenant_id" IN (%s, %s);',
                                    (tenant_id, "GLOBAL"),
                                )
                            else:
                                dict_cur.execute(
                                    f'SELECT * FROM "public"."{tbl}" WHERE "tenant_id" = %s;',
                                    (tenant_id,),
                                )
                        else:
                            dict_cur.execute(f'SELECT * FROM "public"."{tbl}";')
                        raw_rows = dict_cur.fetchall()
                        refreshed[tbl] = [
                            {k: self._cell_to_str(v) for k, v in r.items()}
                            for r in raw_rows
                        ]
            if "approval_requests" in refreshed:
                self._hydrate_approval_tables(refreshed)
            versions, idempotency = self._load_governance_maps(tenant_id=tenant_id)
            return refreshed, versions, idempotency

    def load_order_detail_state(
        self,
        tenant_id: str,
        order_id: str,
        *,
        skip_tables: Sequence[str] = (),
    ) -> Tuple[Dict[str, List[StoredRow]], Dict[str, int]]:
        """
        Loads only rows related to a single order_id (and its derived workflow_id,
        plan_id, shipment_id, task_id relationships) under transaction-local app.tenant_id.
        """
        if not tenant_id or tenant_id == "GLOBAL":
            raise PermissionError(
                f'Tenant context is required to load order detail (got "{tenant_id or "UNSET"}").'
            )
        if not order_id:
            return {}, {}

        skip_set = set(skip_tables)
        out: Dict[str, List[StoredRow]] = {}

        def _exec_batch(conn: Any, batch: List[Tuple[str, str, Tuple[Any, ...]]]) -> None:
            active = [(tbl, sql, params) for (tbl, sql, params) in batch if tbl in self._table_columns and tbl not in skip_set]
            if not active:
                return
            if len(active) > 1 and hasattr(conn, "pipeline"):
                with conn.pipeline():
                    cursors: List[Tuple[str, Any]] = []
                    for tbl, sql, params in active:
                        c = conn.cursor(row_factory=dict_row)
                        c.execute(sql, params)
                        cursors.append((tbl, c))
                    for tbl, c in cursors:
                        out[tbl] = [{k: self._cell_to_str(v) for k, v in r.items()} for r in c.fetchall()]
                        c.close()
            else:
                with conn.cursor(row_factory=dict_row) as dict_cur:
                    for tbl, sql, params in active:
                        dict_cur.execute(sql, params)
                        out[tbl] = [{k: self._cell_to_str(v) for k, v in r.items()} for r in dict_cur.fetchall()]

        with self._db_lock, self._read_session() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.tenant_id', %s, true);", (tenant_id,))

            # Stage A: direct order_id / subject_id tables
            _exec_batch(
                conn,
                [
                    ("customer_orders", 'SELECT * FROM "public"."customer_orders" WHERE "order_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                    ("order_status_history", 'SELECT * FROM "public"."order_status_history" WHERE "order_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                    ("workflows", 'SELECT * FROM "public"."workflows" WHERE "order_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                    ("feasibility_plans", 'SELECT * FROM "public"."feasibility_plans" WHERE "order_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                    ("promise_checks", 'SELECT * FROM "public"."promise_checks" WHERE "order_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                    ("order_fulfilment_schedules", 'SELECT * FROM "public"."order_fulfilment_schedules" WHERE "order_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                    ("finance_requests", 'SELECT * FROM "public"."finance_requests" WHERE "order_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                    ("shipments", 'SELECT * FROM "public"."shipments" WHERE "order_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                    ("approval_requests", 'SELECT * FROM "public"."approval_requests" WHERE "subject_id" = %s AND "tenant_id" = %s;', (order_id, tenant_id)),
                ],
            )

            workflow_ids = [r["workflow_id"] for r in out.get("workflows", []) if r.get("workflow_id")]
            plan_ids = [r["plan_id"] for r in out.get("feasibility_plans", []) if r.get("plan_id")]
            shipment_ids = [r["shipment_id"] for r in out.get("shipments", []) if r.get("shipment_id")]

            # Stage B: derived workflow_id, plan_id, shipment_id tables
            stage_b: List[Tuple[str, str, Tuple[Any, ...]]] = []
            if workflow_ids:
                stage_b.extend([
                    ("workflow_tasks", 'SELECT * FROM "public"."workflow_tasks" WHERE "workflow_id" = ANY(%s) AND "tenant_id" = %s;', (workflow_ids, tenant_id)),
                    ("workflow_events", 'SELECT * FROM "public"."workflow_events" WHERE "workflow_id" = ANY(%s) AND "tenant_id" = %s;', (workflow_ids, tenant_id)),
                    ("workflow_exceptions", 'SELECT * FROM "public"."workflow_exceptions" WHERE "workflow_id" = ANY(%s) AND "tenant_id" = %s;', (workflow_ids, tenant_id)),
                ])
            if plan_ids:
                stage_b.append(
                    ("plan_steps", 'SELECT * FROM "public"."plan_steps" WHERE "plan_id" = ANY(%s) AND "tenant_id" = %s;', (plan_ids, tenant_id))
                )
            if shipment_ids:
                stage_b.extend([
                    ("proof_of_delivery", 'SELECT * FROM "public"."proof_of_delivery" WHERE "shipment_id" = ANY(%s) AND "tenant_id" = %s;', (shipment_ids, tenant_id)),
                    ("eway_bills", 'SELECT * FROM "public"."eway_bills" WHERE "shipment_id" = ANY(%s) AND "tenant_id" = %s;', (shipment_ids, tenant_id)),
                ])
            _exec_batch(conn, stage_b)

            # Stage C: derived task_id table
            task_ids = [r["task_id"] for r in out.get("workflow_tasks", []) if r.get("task_id")]
            if task_ids:
                _exec_batch(
                    conn,
                    [("grounding_checks", 'SELECT * FROM "public"."grounding_checks" WHERE "task_id" = ANY(%s) AND "tenant_id" = %s;', (task_ids, tenant_id))],
                )

            if "approval_requests" in out:
                self._hydrate_approval_tables(out)

            entity_keys = [f"order:{order_id}"] + [
                f"approval:{r['approval_id']}" for r in out.get("approval_requests", []) if r.get("approval_id")
            ]
            versions: Dict[str, int] = {}
            if self._gov_db is not None:
                placeholders = ", ".join(["?"] * len(entity_keys))
                for vr in self._gov_db.execute(
                    f"SELECT entity_key, version FROM entity_versions WHERE entity_key IN ({placeholders})",
                    entity_keys,
                ).fetchall():
                    versions[str(vr["entity_key"])] = int(vr["version"])
            else:
                with conn.cursor(row_factory=dict_row) as dict_cur:
                    if getattr(self, "_has_version_tenant_col", False):
                        dict_cur.execute(
                            "SELECT entity_key, version FROM public.scm_entity_versions WHERE entity_key = ANY(%s) AND (tenant_id = %s OR tenant_id IS NULL);",
                            (entity_keys, tenant_id),
                        )
                    else:
                        dict_cur.execute(
                            "SELECT entity_key, version FROM public.scm_entity_versions WHERE entity_key = ANY(%s);",
                            (entity_keys,),
                        )
                    for vr in dict_cur.fetchall():
                        versions[str(vr["entity_key"])] = int(vr["version"])

            return out, versions

    def record_approval_escalation(
        self,
        approval_id: str,
        escalated_level: str,
        tenant_id: str,
        escalated_at: str,
    ) -> bool:
        """
        Atomically records an approval escalation level in PostgreSQL.
        Returns True if inserted (first escalation for this level), False if already recorded.
        """
        if self._gov_db is not None:
            cur = self._gov_db.execute(
                "INSERT OR IGNORE INTO approval_escalations (approval_id, escalated_level, tenant_id, escalated_at) VALUES (?, ?, ?, ?)",
                (approval_id, escalated_level, tenant_id, escalated_at),
            )
            return cur.rowcount > 0
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.scm_approval_escalations (approval_id, escalated_level, tenant_id, escalated_at)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (approval_id, escalated_level) DO NOTHING;
                """,
                (approval_id, escalated_level, tenant_id, escalated_at),
            )
            return cur.rowcount > 0

    def record_approval_metadata(
        self,
        approval_id: str,
        tenant_id: str,
        requester_user_id: str,
        created_at: str,
    ) -> None:
        if not requester_user_id:
            return
        if self._gov_db is not None:
            self._gov_db.execute(
                "INSERT OR IGNORE INTO approval_metadata (approval_id, tenant_id, requester_user_id, created_at) VALUES (?, ?, ?, ?)",
                (approval_id, tenant_id, requester_user_id, created_at),
            )
            return
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.scm_approval_metadata (approval_id, tenant_id, requester_user_id, created_at)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (approval_id) DO NOTHING;
                """,
                (approval_id, tenant_id, requester_user_id, created_at),
            )

    def commit_transaction(self, batch: TransactionBatch) -> None:
        with self._db_lock:
            conn = self._get_conn()
            now = datetime.now(timezone.utc).isoformat()

            with conn.transaction():
                with conn.cursor() as cur:
                    if batch.tenant_id:
                        cur.execute("SELECT set_config('app.tenant_id', %s, true);", (batch.tenant_id,))
                    for m in batch.row_mutations:
                        tbl = m.table_name
                        valid_types = self._table_col_types.get(tbl, {})
                        if not valid_types:
                            continue

                        if "tenant_id" in valid_types:
                            row_tid = str(m.after_row.get("tenant_id") or "")
                            if row_tid == "GLOBAL":
                                raise PermissionError(
                                    f'Tenant isolation violation: cannot write GLOBAL reference record in {tbl}.'
                                )
                            if batch.tenant_id and row_tid != batch.tenant_id:
                                raise PermissionError(
                                    f'Tenant isolation violation: cannot write {tbl} row for tenant "{row_tid}" under active tenant "{batch.tenant_id}".'
                                )

                        if m.is_insert:
                            cols_to_write = [
                                c for c in m.after_row.keys()
                                if c in valid_types and not (c == "id" and (m.after_row.get(c) in (None, "")))
                            ]
                            if not cols_to_write:
                                continue
                            col_sql = ", ".join(f'"{c}"' for c in cols_to_write)
                            ph_sql = ", ".join(["%s"] * len(cols_to_write))
                            params = [self._coerce_param(m.after_row.get(c), valid_types[c]) for c in cols_to_write]
                            cur.execute(
                                f'INSERT INTO "public"."{tbl}" ({col_sql}) VALUES ({ph_sql});',
                                params,
                            )
                        else:
                            cols_to_write = [
                                c for c in m.after_row.keys()
                                if c in valid_types and not (c == "id" and (m.after_row.get(c) in (None, "")))
                            ]
                            if not cols_to_write:
                                continue
                            set_sql = ", ".join(f'"{c}" = %s' for c in cols_to_write)
                            params = [self._coerce_param(m.after_row.get(c), valid_types[c]) for c in cols_to_write]
                            if tbl == "user_plants":
                                cur.execute(
                                    f'UPDATE "public"."{tbl}" SET {set_sql} '
                                    f'WHERE "user_id" = %s AND "tenant_id" = %s AND "plant_id" = %s;',
                                    params + [
                                        m.after_row.get("user_id", ""),
                                        batch.tenant_id or m.after_row.get("tenant_id", ""),
                                        m.after_row.get("plant_id", ""),
                                    ],
                                )
                            else:
                                pk_col = self._pk_columns.get(tbl, "id")
                                pk_val = self._coerce_param(m.pk_id, valid_types.get(pk_col, "text"))
                                if batch.tenant_id and "tenant_id" in valid_types:
                                    cur.execute(
                                        f'UPDATE "public"."{tbl}" SET {set_sql} WHERE "{pk_col}" = %s AND "tenant_id" = %s;',
                                        params + [pk_val, batch.tenant_id],
                                    )
                                    if m.before_row is not None and cur.rowcount == 0:
                                        raise RuntimeError(
                                            f'Tenant-guarded UPDATE affected 0 rows for {tbl} ({pk_col}={m.pk_id}, tenant={batch.tenant_id}).'
                                        )
                                else:
                                    cur.execute(
                                        f'UPDATE "public"."{tbl}" SET {set_sql} WHERE "{pk_col}" = %s;',
                                        params + [pk_val],
                                    )

                        if tbl == "approval_requests":
                            req_uid = str(m.after_row.get("requester_user_id") or "").strip()
                            if req_uid:
                                self.record_approval_metadata(
                                    m.pk_id,
                                    str(m.after_row.get("tenant_id") or ""),
                                    req_uid,
                                    str(m.after_row.get("created_at") or now),
                                )
                            esc_lvl = str(m.after_row.get("escalated_level") or "").strip()
                            if esc_lvl:
                                self.record_approval_escalation(
                                    m.pk_id,
                                    esc_lvl,
                                    str(m.after_row.get("tenant_id") or ""),
                                    str(m.after_row.get("escalated_at") or now),
                                )

                    if self._gov_db is None:
                        if batch.version_updates:
                            if getattr(self, "_has_version_tenant_col", False):
                                for entity_key, version, updated_at in batch.version_updates:
                                    cur.execute(
                                        """
                                        INSERT INTO public.scm_entity_versions (entity_key, version, updated_at, tenant_id)
                                        VALUES (%s, %s, %s, %s)
                                        ON CONFLICT (entity_key) DO UPDATE
                                        SET version = EXCLUDED.version,
                                            updated_at = EXCLUDED.updated_at,
                                            tenant_id = COALESCE(public.scm_entity_versions.tenant_id, EXCLUDED.tenant_id)
                                        WHERE public.scm_entity_versions.tenant_id IS NULL
                                           OR public.scm_entity_versions.tenant_id = EXCLUDED.tenant_id;
                                        """,
                                        (entity_key, version, updated_at, batch.tenant_id),
                                    )
                                    if batch.tenant_id and cur.rowcount == 0:
                                        raise PermissionError(
                                            f'Cross-tenant entity version conflict for "{entity_key}" under tenant "{batch.tenant_id}".'
                                        )
                            else:
                                cur.executemany(
                                    """
                                    INSERT INTO public.scm_entity_versions (entity_key, version, updated_at)
                                    VALUES (%s, %s, %s)
                                    ON CONFLICT (entity_key) DO UPDATE
                                    SET version = EXCLUDED.version, updated_at = EXCLUDED.updated_at;
                                    """,
                                    batch.version_updates,
                                )

                        if batch.idempotency_saves:
                            cur.executemany(
                                """
                                INSERT INTO public.scm_idempotency_records
                                (scoped_key, raw_key, tenant_id, user_id, operation, target_id, request_hash, status_code, response_json, created_at)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                                ON CONFLICT (scoped_key) DO NOTHING;
                                """,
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
                                        item.created_at or now,
                                    )
                                    for item in batch.idempotency_saves
                                ],
                            )

                        if batch.audit_entries:
                            cur.executemany(
                                """
                                INSERT INTO public.scm_mutation_audit_log
                                (tenant_id, plant_id, actor_user_id, actor_role, action, table_name, pk_id, before_json, after_json, created_at)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
                                """,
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

            if self._gov_db is not None and (batch.version_updates or batch.idempotency_saves or batch.audit_entries):
                self._gov_db.execute("BEGIN IMMEDIATE")
                try:
                    if batch.version_updates:
                        self._gov_db.executemany(
                            "INSERT OR REPLACE INTO entity_versions (entity_key, version, updated_at) VALUES (?, ?, ?)",
                            batch.version_updates,
                        )
                    if batch.idempotency_saves:
                        self._gov_db.executemany(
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
                                    item.created_at or now,
                                )
                                for item in batch.idempotency_saves
                            ],
                        )
                    if batch.audit_entries:
                        self._gov_db.executemany(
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
                    self._gov_db.execute("COMMIT")
                except Exception:
                    if self._gov_db.in_transaction:
                        self._gov_db.execute("ROLLBACK")
                    raise

    def delete_tenant_row(self, table_name: str, pk_id: str, *, tenant_id: str) -> int:
        """Executes a tenant-scoped DELETE with transaction-scoped app.tenant_id context."""
        if not tenant_id or tenant_id == "GLOBAL":
            raise PermissionError(
                f'Tenant isolation violation: invalid tenant context "{tenant_id or "UNSET"}" for DELETE on {table_name}.'
            )
        valid_types = self._table_col_types.get(table_name, {})
        if "tenant_id" not in valid_types:
            raise PermissionError(
                f'Tenant isolation violation: table "{table_name}" does not support tenant-scoped DELETE.'
            )
        pk_col = self._pk_columns.get(table_name, "id")
        pk_val = self._coerce_param(pk_id, valid_types.get(pk_col, "text"))
        with self._db_lock:
            conn = self._get_conn()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.tenant_id', %s, true);", (tenant_id,))
                    cur.execute(
                        f'DELETE FROM "public"."{table_name}" WHERE "{pk_col}" = %s AND "tenant_id" = %s;',
                        (pk_val, tenant_id),
                    )
                    if cur.rowcount == 0:
                        raise PermissionError(
                            f'Tenant-guarded DELETE affected 0 rows for {table_name} ({pk_col}={pk_id}, tenant={tenant_id}).'
                        )
                    return cur.rowcount

    def get_audit_entries(self, limit: int = 50) -> List[Dict[str, Any]]:
        if self._gov_db is not None:
            rows = self._gov_db.execute(
                "SELECT * FROM mutation_audit_log ORDER BY seq_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        with self._db_lock:
            with self._read_session() as conn:
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        "SELECT * FROM public.scm_mutation_audit_log ORDER BY seq_id DESC LIMIT %s;",
                        (limit,),
                    )
                    rows = [dict(r) for r in cur.fetchall()]
                return rows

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
        if self._gov_db is not None:
            raise RuntimeError(
                "NCR_PERSISTENCE_UNAVAILABLE: PostgreSQL NCR persistence is unavailable (SQLite fallback disabled for NCR drafts)."
            )
        now = _utc_now_iso()
        new_lines = list(rejected_lines or [])
        with self._db_lock:
            conn = self._get_conn()
            with conn.transaction():
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", (f"ncr_draft:{tenant_id}:{grn_id}",))
                    for attempt in range(3):
                        cur.execute(
                            "SELECT * FROM public.scm_ncr_drafts WHERE tenant_id = %s AND grn_id = %s ORDER BY revision DESC LIMIT 1 FOR UPDATE",
                            (tenant_id, grn_id),
                        )
                        row = cur.fetchone()
                        if row is not None and str(row["status"]) == "DRAFT":
                            merged_lines = merge_ncr_lines(json.loads(row["lines_json"] or "[]"), new_lines)
                            next_lot = str(row["lot_id"] or lot_id or (merged_lines[0].get("lot_id") if merged_lines else "") or "")
                            cur.execute(
                                "UPDATE public.scm_ncr_drafts SET lines_json = %s, lot_id = %s, updated_at = %s WHERE ncr_id = %s",
                                (json.dumps(merged_lines), next_lot, now, row["ncr_id"]),
                            )
                            out = dict(row)
                            out["lines_json"] = json.dumps(merged_lines)
                            out["lot_id"] = next_lot
                            out["updated_at"] = now
                            return out
                        next_rev = (int(row["revision"]) + 1) if row is not None else 1
                        ncr_id = f"NCR-{grn_id}" if next_rev == 1 else f"NCR-{grn_id}-R{next_rev}"
                        primary_lot = str(lot_id or (new_lines[0].get("lot_id") if new_lines else "") or "")
                        try:
                            with conn.transaction():
                                cur.execute(
                                    """
                                    INSERT INTO public.scm_ncr_drafts (
                                        ncr_id, tenant_id, grn_id, revision, plant_id, po_id, supplier_id,
                                        lot_id, status, approved_by, assigned_role, supplier_notified,
                                        lines_json, created_at, updated_at
                                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'DRAFT', NULL, 'Quality User', 0, %s, %s, %s)
                                    """,
                                    (ncr_id, tenant_id, grn_id, next_rev, plant_id, po_id, supplier_id, primary_lot, json.dumps(new_lines), now, now),
                                )
                            return {
                                "ncr_id": ncr_id, "tenant_id": tenant_id, "grn_id": grn_id, "revision": next_rev,
                                "plant_id": plant_id, "po_id": po_id, "supplier_id": supplier_id, "lot_id": primary_lot,
                                "status": "DRAFT", "approved_by": None, "assigned_role": "Quality User",
                                "supplier_notified": 0, "lines_json": json.dumps(new_lines), "created_at": now, "updated_at": now,
                            }
                        except psycopg.errors.UniqueViolation:
                            if attempt == 2:
                                raise

    def update_ncr_draft_status(
        self,
        tenant_id: str,
        ncr_id: str,
        status: str,
        approved_by: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if self._gov_db is not None:
            raise RuntimeError(
                "NCR_PERSISTENCE_UNAVAILABLE: PostgreSQL NCR persistence is unavailable (SQLite fallback disabled for NCR drafts)."
            )
        now = _utc_now_iso()
        with self._db_lock:
            conn = self._get_conn()
            with conn.transaction():
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        "UPDATE public.scm_ncr_drafts SET status = %s, approved_by = %s, updated_at = %s WHERE tenant_id = %s AND ncr_id = %s RETURNING *",
                        (status, approved_by, now, tenant_id, ncr_id),
                    )
                    row = cur.fetchone()
                    return dict(row) if row is not None else None

    def list_ncr_drafts(
        self,
        tenant_id: str,
        plant_id: Optional[str] = None,
        grn_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if self._gov_db is not None:
            raise RuntimeError(
                "NCR_PERSISTENCE_UNAVAILABLE: PostgreSQL NCR persistence is unavailable (SQLite fallback disabled for NCR drafts)."
            )
        clauses = ["tenant_id = %s"]
        params: List[Any] = [tenant_id]
        if plant_id and plant_id.upper() != "ALL":
            clauses.append("plant_id = %s")
            params.append(plant_id)
        if grn_id:
            clauses.append("grn_id = %s")
            params.append(grn_id)
        sql = f"SELECT * FROM public.scm_ncr_drafts WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, revision DESC"
        with self._db_lock:
            with self._read_session() as conn:
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(sql, tuple(params))
                    return [dict(r) for r in cur.fetchall()]

    def close(self) -> None:
        if self._gov_db is not None:
            self._gov_db.close()
        if not self._conn.closed:
            self._conn.close()
