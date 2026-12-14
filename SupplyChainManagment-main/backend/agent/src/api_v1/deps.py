"""Shared FastAPI dependencies for the v1 contract."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Header, Query

from src.config import get_settings
from src.platform.auth import Principal, Role, require_roles
from src.platform.db import Page
from src.platform.idempotency import run_idempotent

# Role groups used across routers.
READ = require_roles(Role.VIEWER)
PLAN = require_roles(Role.PLANNER, Role.SENIOR_PLANNER)
BUY = require_roles(Role.BUYER, Role.PLANNER)
SELL = require_roles(Role.SALES, Role.PLANNER)
ADMIN = require_roles(Role.ADMIN)
OPS = require_roles(Role.ADMIN, Role.SERVICE)


def page_params(
    limit: int = Query(default=50, ge=1, le=200, description="Page size"),
    cursor: str | None = Query(default=None, description="Opaque cursor from meta.page.next_cursor"),
) -> Page:
    return Page.from_cursor(cursor, limit)


def idempotency_key(
    key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        description="Unique key (8-128 chars) making this action safe to retry; replays return the first result.",
    ),
) -> str | None:
    return key


def idempotent(
    *, key: str | None, principal: Principal, route: str, payload: Any, action: Callable[[], Any]
) -> Any:
    return run_idempotent(
        key=key,
        principal_subject=principal.subject,
        route=route,
        payload=payload,
        action=action,
        ttl_hours=get_settings().idempotency_ttl_hours,
    )
