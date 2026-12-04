"""
Read access to supplier quote attachments.

File contents are never loaded into the in-memory RelationalDataStore; they are
queried on demand, always filtered by tenant.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import psycopg

TABLE = "supplier_quote_attachments"

META_COLUMNS = (
    "attachment_id",
    "tenant_id",
    "plant_id",
    "rfq_id",
    "quote_id",
    "supplier_id",
    "file_name",
    "content_type",
    "size_bytes",
    "source_message_id",
    "received_at",
    "created_at",
)

# Local SQLite runtime only. PostgreSQL uses migrations/005_supplier_quote_attachments.sql.
SQLITE_DDL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  attachment_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL,
  plant_id TEXT,
  rfq_id TEXT NOT NULL,
  quote_id TEXT NOT NULL,
  supplier_id TEXT NOT NULL,
  file_name TEXT NOT NULL,
  content_type TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  content BLOB NOT NULL,
  source_message_id TEXT,
  received_at TEXT,
  created_at TEXT NOT NULL
)
"""


class AttachmentStorageUnavailable(Exception):
    """The attachment table has not been created in the connected database."""


def _select(persistence: Any, columns: Sequence[str], where: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    """`where` uses `?` placeholders and is only ever built from constants in this module."""
    cols = ", ".join(columns)
    sqlite_db = getattr(persistence, "db", None)
    if sqlite_db is not None:
        cur = sqlite_db.execute(f"SELECT {cols} FROM {TABLE} WHERE {where}", tuple(params))
        return [dict(zip(columns, row)) for row in cur.fetchall()]

    sql = f"SELECT {cols} FROM public.{TABLE} WHERE {where.replace('?', '%s')}"
    with persistence._db_lock:
        conn = persistence._get_conn()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(sql, tuple(params))
                    rows = cur.fetchall()
        except psycopg.errors.UndefinedTable as exc:
            raise AttachmentStorageUnavailable() from exc
    return [dict(zip(columns, row)) for row in rows]


def list_for_quotes(persistence: Any, tenant_id: str, quote_ids: Sequence[str]) -> List[Dict[str, Any]]:
    if not tenant_id or not quote_ids:
        return []
    marks = ", ".join("?" for _ in quote_ids)
    rows = _select(persistence, META_COLUMNS, f"tenant_id = ? AND quote_id IN ({marks})", [tenant_id, *quote_ids])
    return sorted(rows, key=lambda r: (r.get("received_at") or r.get("created_at") or "", r["attachment_id"]))


def get_with_content(persistence: Any, tenant_id: str, attachment_id: str) -> Optional[Dict[str, Any]]:
    if not tenant_id or not attachment_id:
        return None
    rows = _select(
        persistence,
        (*META_COLUMNS, "content"),
        "tenant_id = ? AND attachment_id = ?",
        [tenant_id, attachment_id],
    )
    if not rows:
        return None
    row = rows[0]
    row["content"] = bytes(row["content"])
    return row
