"""Client for the supply-chain agent backend (v1 API).

The browser never talks to the agent directly. This app checks the user's session and role, then calls the
agent API server-side with a short-lived HS256 token minted for that user (``AUTH_MODE=hs256`` on the agent).

Configuration (backend ``.env``):
  AGENT_API_BASE_URL         e.g. http://127.0.0.1:8100 (no trailing /api/v1)
  AGENT_API_JWT_SECRET       same value as the agent's AUTH_JWT_SECRET (>= 32 characters)
  AGENT_API_AUDIENCE         default "scm-agent-api" (the agent's AUTH_AUDIENCE)
  AGENT_API_ISSUER           optional; must match the agent's AUTH_ISSUER when that is set
  AGENT_API_TIMEOUT_SECONDS  default 20
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx
import jwt

from app.middleware.context import HttpError, RequestContext

TOKEN_TTL_SECONDS = 300

# Platform role -> agent API roles. Anything not listed reads only ("viewer").
# Platform Administrator deliberately stays a viewer: business approvals are not granted by system.all.
AGENT_ROLES_BY_PLATFORM_ROLE: Dict[str, List[str]] = {
    "Supply Chain Manager": ["planner"],
    "Order Commitment Approver": ["planner"],
    "Inventory Manager": ["planner"],
    "Buyer / Procurement User": ["buyer"],
}

PLANNER_PLATFORM_ROLES = frozenset(
    role for role, agent_roles in AGENT_ROLES_BY_PLATFORM_ROLE.items() if "planner" in agent_roles
)


@dataclass(frozen=True)
class AgentApiConfig:
    base_url: str
    jwt_secret: str
    audience: str = "scm-agent-api"
    issuer: str = ""
    timeout_seconds: float = 20.0
    allowed_tenants: Tuple[str, ...] = ("T001",)


def load_agent_config() -> Optional[AgentApiConfig]:
    """Returns the agent API configuration, or None when the integration is not configured."""
    base_url = os.environ.get("AGENT_API_BASE_URL", "").strip().rstrip("/")
    secret = os.environ.get("AGENT_API_JWT_SECRET", "").strip()
    if not base_url or not secret:
        return None
    if len(secret) < 32:
        raise HttpError(503, "AGENT_MISCONFIGURED", "AGENT_API_JWT_SECRET must be at least 32 characters.")
    try:
        timeout = float(os.environ.get("AGENT_API_TIMEOUT_SECONDS", "20"))
    except ValueError:
        timeout = 20.0
    raw_tenants = os.environ.get("AGENT_ALLOWED_TENANTS", "T001").strip()
    allowed = tuple(t.strip() for t in raw_tenants.split(",") if t.strip()) or ("T001",)
    return AgentApiConfig(
        base_url=base_url,
        jwt_secret=secret,
        audience=os.environ.get("AGENT_API_AUDIENCE", "scm-agent-api").strip(),
        issuer=os.environ.get("AGENT_API_ISSUER", "").strip(),
        timeout_seconds=max(1.0, timeout),
        allowed_tenants=allowed,
    )


def agent_roles_for(ctx: RequestContext) -> List[str]:
    return list(AGENT_ROLES_BY_PLATFORM_ROLE.get(ctx.role, ["viewer"]))


def can_decide(ctx: RequestContext) -> bool:
    """True when the user may confirm/reject dates and decide allocation proposals through the agent."""
    return ctx.role in PLANNER_PLATFORM_ROLES


def mint_agent_token(cfg: AgentApiConfig, ctx: RequestContext, now: Optional[int] = None) -> str:
    if not ctx.tenant_id:
        raise HttpError(403, "TENANT_REQUIRED", "Authenticated tenant context is required for agent calls.")
    issued = int(now if now is not None else time.time())
    payload: Dict[str, Any] = {
        "sub": ctx.user_id,
        "name": f"{ctx.user_id} ({ctx.role})",
        "roles": agent_roles_for(ctx),
        "tenant_id": ctx.tenant_id,
        "iat": issued,
        "exp": issued + TOKEN_TTL_SECONDS,
    }
    if cfg.audience:
        payload["aud"] = cfg.audience
    if cfg.issuer:
        payload["iss"] = cfg.issuer
    return jwt.encode(payload, cfg.jwt_secret, algorithm="HS256")


def _agent_error(response: httpx.Response) -> HttpError:
    """Maps an agent error envelope to this app's error shape, keeping the agent's stable error code."""
    code = "AGENT_ERROR"
    message = f"Agent API returned HTTP {response.status_code}."
    details: Dict[str, Any] = {"agentStatus": response.status_code}
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        err = body.get("error") or {}
        if isinstance(err, dict):
            code = str(err.get("code") or code)
            message = str(err.get("message") or message)
            if err.get("details") is not None:
                details["agentDetails"] = err.get("details")
        meta = body.get("meta") or {}
        if isinstance(meta, dict) and meta.get("request_id"):
            details["agentRequestId"] = meta.get("request_id")
    status = response.status_code if 400 <= response.status_code < 600 else 502
    if status in (401,):
        # Our token was refused: that is a configuration problem between the two services, not a user re-login.
        return HttpError(502, "AGENT_AUTH_REJECTED", "The agent API rejected this app's credentials.", details)
    return HttpError(status, code, message, details)


class AgentClient:
    def __init__(self, cfg: AgentApiConfig, transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.cfg = cfg
        self._transport = transport

    def _client(self, timeout: Optional[httpx.Timeout] = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.cfg.base_url,
            timeout=timeout or httpx.Timeout(self.cfg.timeout_seconds),
            transport=self._transport,
        )

    def _headers(self, ctx: RequestContext, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        if ctx.tenant_id not in self.cfg.allowed_tenants:
            raise HttpError(
                403,
                "AGENT_TENANT_RESTRICTED",
                f'Live agent integration is restricted to isolated tenant(s) {", ".join(self.cfg.allowed_tenants)}.',
            )
        headers = {
            "Authorization": f"Bearer {mint_agent_token(self.cfg, ctx)}",
            "Accept": "application/json",
            "X-Tenant-Id": ctx.tenant_id,
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def call(
        self,
        method: str,
        path: str,
        ctx: RequestContext,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
        api_prefix: str = "/api/v1",
    ) -> Tuple[Any, Dict[str, Any]]:
        """Calls ``{api_prefix}{path}`` and returns ``(data, meta)`` from the agent envelope."""
        clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        try:
            async with self._client() as client:
                response = await client.request(
                    method,
                    f"{api_prefix}{path}",
                    params=clean_params,
                    json=json_body,
                    headers=self._headers(ctx, idempotency_key),
                )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise HttpError(503, "AGENT_UNAVAILABLE", "The agent API is not reachable.", {"reason": type(exc).__name__}) from exc
        except httpx.TimeoutException as exc:
            raise HttpError(504, "AGENT_TIMEOUT", "The agent API did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise HttpError(502, "AGENT_UNAVAILABLE", "The agent API call failed.", {"reason": type(exc).__name__}) from exc
        if response.status_code >= 400:
            raise _agent_error(response)
        try:
            body = response.json()
        except ValueError as exc:
            raise HttpError(502, "AGENT_BAD_RESPONSE", "The agent API returned a non-JSON response.") from exc
        if not isinstance(body, dict):
            raise HttpError(502, "AGENT_BAD_RESPONSE", "The agent API returned an unexpected response shape.")
        meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
        if "data" in body:
            return body.get("data"), meta
        return body, meta

    async def health(self) -> Dict[str, Any]:
        """Unauthenticated deep health check (/healthz): orchestrator heartbeat age and outbox backlog."""
        try:
            async with self._client(httpx.Timeout(min(self.cfg.timeout_seconds, 10.0))) as client:
                response = await client.get("/healthz")
        except httpx.HTTPError as exc:
            raise HttpError(503, "AGENT_UNAVAILABLE", "The agent API is not reachable.", {"reason": type(exc).__name__}) from exc
        if response.status_code >= 400:
            raise _agent_error(response)
        data = response.json()
        return data if isinstance(data, dict) else {}

    async def open_event_stream(
        self,
        ctx: RequestContext,
        *,
        params: Dict[str, Any],
        last_event_id: Optional[str],
    ) -> Tuple[AsyncIterator[bytes], Any]:
        """Opens the agent's SSE stream and returns ``(chunks, close)``.

        The upstream status is checked before anything is returned, so a refused stream becomes a normal
        error response instead of a broken event stream. Bytes are relayed unchanged: event ids are kept,
        so the browser's automatic Last-Event-ID resume works through this proxy.
        """
        headers = self._headers(ctx)
        headers["Accept"] = "text/event-stream"
        if last_event_id:
            headers["Last-Event-ID"] = last_event_id
        clean_params = {k: v for k, v in params.items() if v}
        # No read timeout: an idle stream is normal; the agent sends keep-alive comments.
        timeout = httpx.Timeout(connect=self.cfg.timeout_seconds, read=None, write=self.cfg.timeout_seconds, pool=self.cfg.timeout_seconds)
        client = self._client(timeout)
        try:
            request = client.build_request("GET", "/api/v1/events/stream", params=clean_params, headers=headers)
            response = await client.send(request, stream=True)
        except httpx.HTTPError as exc:
            await client.aclose()
            raise HttpError(503, "AGENT_UNAVAILABLE", "The agent API is not reachable.", {"reason": type(exc).__name__}) from exc
        if response.status_code >= 400:
            await response.aread()
            await response.aclose()
            await client.aclose()
            raise _agent_error(response)

        async def _close() -> None:
            await response.aclose()
            await client.aclose()

        return response.aiter_raw(), _close
