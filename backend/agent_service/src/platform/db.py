"""Thin DB access helpers for the API/agent layer: JSON-safe rows, pagination, and the shared pool."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row

from src.platform.errors import AppError, ErrorCode


@contextmanager
def connection() -> Iterator[psycopg.Connection[Any]]:
    """Borrow a pooled connection (least-privilege inventory_agent_service role)."""
    # Imported lazily so importing the API layer never opens a pool (tests, OpenAPI export).
    from src.mcp_servers.inventory_server import get_inv_connection

    with get_inv_connection() as conn:
        yield conn


def to_jsonable(value: Any) -> Any:
    """Recursively convert DB values (Decimal, date, datetime, bytes) into JSON-safe primitives."""
    if isinstance(value, Decimal):
        # Integral decimals become ints; others keep full precision as float for UI display.
        return int(value) if value == value.to_integral_value() and abs(value) < Decimal(2**53) else float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_jsonable(v) for v in value]
    return value


def fetch_all(sql: str, params: tuple | list | dict | None = None) -> list[dict[str, Any]]:
    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return [to_jsonable(dict(r)) for r in cur.fetchall()]


def fetch_one(sql: str, params: tuple | list | dict | None = None) -> dict[str, Any] | None:
    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return to_jsonable(dict(row)) if row else None


def execute(sql: str, params: tuple | list | dict | None = None) -> int:
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount


def dumps(value: Any) -> str:
    return json.dumps(to_jsonable(value), default=str)


@dataclass(frozen=True)
class Page:
    """Opaque offset cursor pagination (stable ordering is the caller's responsibility)."""

    limit: int
    offset: int

    @staticmethod
    def from_cursor(cursor: str | None, limit: int) -> Page:
        if not cursor:
            return Page(limit=limit, offset=0)
        try:
            offset = int(base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii").removeprefix("o:"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Invalid pagination cursor.") from exc
        if offset < 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Invalid pagination cursor.")
        return Page(limit=limit, offset=offset)

    def next_cursor(self, returned: int) -> str | None:
        """Return the cursor for the next page, or None when the page was not full."""
        if returned < self.limit:
            return None
        return base64.urlsafe_b64encode(f"o:{self.offset + self.limit}".encode("ascii")).decode("ascii")

    def meta(self, returned: int) -> dict[str, Any]:
        return {"page": {"limit": self.limit, "next_cursor": self.next_cursor(returned)}}


def paginate(sql: str, params: list[Any], page: Page) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run ``sql`` (without LIMIT/OFFSET) for one page and return (rows, meta)."""
    rows = fetch_all(f"{sql} LIMIT %s OFFSET %s", [*params, page.limit, page.offset])
    return rows, page.meta(len(rows))
