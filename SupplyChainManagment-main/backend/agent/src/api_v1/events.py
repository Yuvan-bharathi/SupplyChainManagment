"""Event feed (poll + SSE) and webhook subscription management."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, HttpUrl, field_validator

from src.api_v1.deps import ADMIN, READ
from src.data.backend import is_hybrid
from src.platform.auth import Principal
from src.platform.db import dumps, execute, fetch_all
from src.platform.errors import AppError, ErrorCode, envelope
from src.platform.events import EVENT_CATALOGUE, list_events, max_event_id, stream_events

router = APIRouter(tags=["events"])


def _types(types: str | None) -> list[str] | None:
    return [t.strip() for t in types.split(",") if t.strip()] if types else None


@router.get("/events", summary="Poll domain events after a cursor (event_id)")
def poll_events(
    after: int = Query(default=0, ge=0, description="Return events with event_id > after"),
    order_id: str | None = None,
    types: str | None = Query(default=None, description="Comma list; supports wildcards like order.*"),
    limit: int = Query(default=100, ge=1, le=500),
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, next_after = list_events(after_id=after, order_id=order_id, types=_types(types), limit=limit)
    return envelope(rows, meta={"next_after": next_after})


@router.get("/events/stream", summary="Server-Sent Events stream (resumable with Last-Event-ID)")
async def sse_events(
    order_id: str | None = None,
    types: str | None = Query(default=None, description="Comma list; supports wildcards like order.*"),
    after: int | None = Query(default=None, ge=0, description="Start cursor; defaults to Last-Event-ID or 'now'"),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    _p: Principal = Depends(READ),
) -> StreamingResponse:
    if last_event_id and last_event_id.isdigit():
        start = int(last_event_id)
    elif after is not None:
        start = after
    else:
        start = max_event_id()
    return StreamingResponse(
        stream_events(last_event_id=start, order_id=order_id, types=_types(types)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.get("/meta/event-types", summary="Documented event type catalogue")
def event_types(_p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope([{"event_type": k, "description": v} for k, v in EVENT_CATALOGUE.items()])


class WebhookCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=100)
    target_url: HttpUrl
    event_types: list[str] = Field(default_factory=lambda: ["*"])

    @field_validator("target_url")
    @classmethod
    def _https_only(cls, v: HttpUrl) -> HttpUrl:
        if v.scheme != "https":
            raise ValueError("target_url must use https")
        return v


@router.get("/webhooks", summary="List webhook subscriptions")
def list_webhooks(_p: Principal = Depends(ADMIN)) -> dict[str, Any]:
    if is_hybrid():
        from src.data import webhooks_hybrid

        return envelope([{k: s.get(k) for k in ("subscription_id", "name", "target_url", "event_types", "is_active",
                                                 "last_event_id", "created_by", "created_at")}
                         for s in webhooks_hybrid.list_subscriptions()])
    return envelope(fetch_all(
        "SELECT subscription_id, name, target_url, event_types, is_active, last_event_id, created_by, created_at "
        "FROM scm.webhook_subscriptions ORDER BY created_at;"
    ))


@router.post("/webhooks", summary="Create a webhook subscription (deliveries start from now)")
def create_webhook(body: WebhookCreate, principal: Principal = Depends(ADMIN)) -> dict[str, Any]:
    sub_id = f"WH-{uuid.uuid4().hex[:10].upper()}"
    cur_max_id = max_event_id()
    if is_hybrid():
        from src.data import webhooks_hybrid

        webhooks_hybrid.create_subscription(sub_id, body.name, str(body.target_url), body.event_types, cur_max_id,
                                            principal.audit_name)
        return envelope({"subscription_id": sub_id, "signing": "HMAC-SHA256 over '{timestamp}.{body}' in X-SCM-Signature"})
    execute(
        "INSERT INTO scm.webhook_subscriptions (subscription_id, name, target_url, event_types, last_event_id, created_by) "
        "VALUES (%s, %s, %s, %s::jsonb, %s, %s);",
        (sub_id, body.name, str(body.target_url), dumps(body.event_types), cur_max_id,
         principal.audit_name),
    )
    return envelope({"subscription_id": sub_id, "signing": "HMAC-SHA256 over '{timestamp}.{body}' in X-SCM-Signature"})


@router.delete("/webhooks/{subscription_id}", summary="Deactivate a webhook subscription")
def deactivate_webhook(subscription_id: str, _p: Principal = Depends(ADMIN)) -> dict[str, Any]:
    if is_hybrid():
        from src.data import webhooks_hybrid

        if not webhooks_hybrid.deactivate_subscription(subscription_id):
            raise AppError(ErrorCode.NOT_FOUND, f"Webhook '{subscription_id}' not found.")
        return envelope({"subscription_id": subscription_id, "is_active": False})
    n = execute(
        "UPDATE scm.webhook_subscriptions SET is_active = FALSE, updated_at = now() WHERE subscription_id = %s;",
        (subscription_id,),
    )
    if n == 0:
        raise AppError(ErrorCode.NOT_FOUND, f"Webhook '{subscription_id}' not found.")
    return envelope({"subscription_id": subscription_id, "is_active": False})
