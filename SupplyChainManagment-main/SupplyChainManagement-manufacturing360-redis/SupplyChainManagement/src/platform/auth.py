"""Authentication (OIDC / HS256 JWT), role-based authorization, and value-based approval limits.

Identity always comes from the verified token -- never from request bodies. The legacy
``decided_by`` body field is ignored by the v1 API; the authenticated principal is recorded instead.

Roles
-----
- ``viewer``          read-only access to all agent data
- ``planner``         approve/reject proposals and date promises up to ``APPROVAL_LIMIT_PLANNER``
- ``senior_planner``  as planner, up to ``APPROVAL_LIMIT_SENIOR_PLANNER``
- ``buyer``           RFQ / supplier follow-up actions
- ``sales``           quotes, customer communications, simulations
- ``admin``           everything, including ops recovery (dead-letter retry, webhooks)
- ``service``         machine-to-machine callers (UI backend, ERP connectors)
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

import jwt
from fastapi import Depends, Request

from src.config import Settings, get_settings
from src.platform.errors import AppError, ErrorCode


class Role(StrEnum):
    VIEWER = "viewer"
    PLANNER = "planner"
    SENIOR_PLANNER = "senior_planner"
    BUYER = "buyer"
    SALES = "sales"
    ADMIN = "admin"
    SERVICE = "service"


# Roles that implicitly include others (admin can do anything a planner can, etc.).
_IMPLIES: dict[Role, set[Role]] = {
    Role.ADMIN: set(Role),
    Role.SENIOR_PLANNER: {Role.PLANNER, Role.VIEWER},
    Role.PLANNER: {Role.VIEWER},
    Role.BUYER: {Role.VIEWER},
    Role.SALES: {Role.VIEWER},
    Role.SERVICE: {Role.VIEWER},
}


@dataclass(frozen=True)
class Principal:
    subject: str
    name: str
    roles: frozenset[Role]
    tenant_id: str | None = None
    claims: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    @property
    def effective_roles(self) -> set[Role]:
        out: set[Role] = set(self.roles)
        for r in self.roles:
            out |= _IMPLIES.get(r, set())
        return out

    def has_any(self, *roles: Role) -> bool:
        eff = self.effective_roles
        return any(r in eff for r in roles)

    @property
    def audit_name(self) -> str:
        """Value persisted into decided_by / audit columns."""
        return f"{self.name} <{self.subject}>" if self.name and self.name != self.subject else self.subject


ANONYMOUS_LOCAL = Principal(subject="local-dev", name="Local Developer", roles=frozenset({Role.ADMIN}))


def _parse_roles(raw: Any) -> frozenset[Role]:
    if isinstance(raw, str):
        raw = [p for p in raw.replace(",", " ").split() if p]
    roles: set[Role] = set()
    for item in raw or []:
        val = str(item).strip().lower().replace("-", "_")
        # Accept app-role style values such as "SCM.Planner" from Entra ID.
        val = val.split(".")[-1]
        try:
            roles.add(Role(val))
        except ValueError:
            continue
    return frozenset(roles)


class _JWKSCache:
    """Thread-safe JWKS client cache (keys rotate; PyJWKClient caches per kid)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: dict[str, jwt.PyJWKClient] = {}

    def get(self, url: str) -> jwt.PyJWKClient:
        with self._lock:
            client = self._clients.get(url)
            if client is None:
                client = jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)
                self._clients[url] = client
            return client


_jwks_cache = _JWKSCache()


def verify_token(token: str, settings: Settings | None = None) -> Principal:
    """Verify a bearer token per AUTH_MODE and return the principal. Raises AppError(UNAUTHENTICATED)."""
    s = settings or get_settings()
    options = {"require": ["exp", "sub"]}
    try:
        if s.auth_mode == "oidc":
            if not s.auth_jwks_url:
                raise AppError(ErrorCode.DEPENDENCY_UNAVAILABLE, "AUTH_JWKS_URL is not configured for OIDC mode.")
            signing_key = _jwks_cache.get(s.auth_jwks_url).get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "ES256"],
                audience=s.auth_audience or None,
                issuer=s.auth_issuer or None,
                leeway=s.auth_clock_skew_seconds,
                options=options,
            )
        elif s.auth_mode == "hs256":
            secret = s.auth_jwt_secret.get_secret_value()
            if len(secret) < 32:
                raise AppError(
                    ErrorCode.DEPENDENCY_UNAVAILABLE,
                    "AUTH_JWT_SECRET must be at least 32 characters for HS256 mode.",
                )
            claims = jwt.decode(
                token,
                secret,
                algorithms=["HS256"],
                audience=s.auth_audience or None,
                issuer=s.auth_issuer or None,
                leeway=s.auth_clock_skew_seconds,
                options=options,
            )
        else:  # pragma: no cover - disabled mode never verifies
            raise AppError(ErrorCode.UNAUTHENTICATED, "Token verification is disabled.")
    except AppError:
        raise
    except jwt.ExpiredSignatureError as exc:
        raise AppError(ErrorCode.UNAUTHENTICATED, "Token has expired.") from exc
    except jwt.PyJWTError as exc:
        raise AppError(ErrorCode.UNAUTHENTICATED, f"Invalid token: {type(exc).__name__}.") from exc

    roles = _parse_roles(claims.get(s.auth_roles_claim))
    if not roles:
        raise AppError(ErrorCode.FORBIDDEN, "Token carries no recognised application role.")
    return Principal(
        subject=str(claims["sub"]),
        name=str(claims.get(s.auth_name_claim) or claims.get("preferred_username") or claims["sub"]),
        roles=roles,
        tenant_id=(str(claims[s.auth_tenant_claim]) if claims.get(s.auth_tenant_claim) else None),
        claims=claims,
    )


def issue_hs256_token(
    subject: str,
    roles: list[str],
    *,
    name: str | None = None,
    ttl_seconds: int = 3600,
    settings: Settings | None = None,
) -> str:
    """Mint a service/dev token (HS256 mode only). Used by tests, scripts, and service-to-service callers."""
    s = settings or get_settings()
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": subject,
        "name": name or subject,
        s.auth_roles_claim: roles,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    if s.auth_audience:
        payload["aud"] = s.auth_audience
    if s.auth_issuer:
        payload["iss"] = s.auth_issuer
    return jwt.encode(payload, s.auth_jwt_secret.get_secret_value(), algorithm="HS256")


def assert_auth_config_safe(settings: Settings | None = None) -> None:
    """Fail startup if authentication is disabled in a production-like environment."""
    s = settings or get_settings()
    if s.auth_mode == "disabled" and s.is_production_like:
        raise RuntimeError("AUTH_MODE=disabled is forbidden when APP_ENV is staging or production.")


async def get_principal(request: Request) -> Principal:
    """FastAPI dependency: authenticate the caller from the Authorization header."""
    s = get_settings()
    if s.auth_mode == "disabled":
        principal = ANONYMOUS_LOCAL
    else:
        header = request.headers.get("authorization") or ""
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise AppError(ErrorCode.UNAUTHENTICATED, "Missing bearer token.")
        principal = verify_token(token.strip(), s)
    request.state.principal = principal
    return principal


def require_roles(*roles: Role):
    """FastAPI dependency factory enforcing that the caller holds at least one of ``roles``."""

    async def _dep(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.has_any(*roles):
            raise AppError(
                ErrorCode.FORBIDDEN,
                "Insufficient role for this action.",
                details={"required_any_of": [r.value for r in roles]},
            )
        return principal

    return _dep


def approval_limit_for(principal: Principal, settings: Settings | None = None) -> Decimal | None:
    """Return the max order value the principal may approve; None means unlimited."""
    s = settings or get_settings()
    eff = principal.effective_roles
    if Role.ADMIN in principal.roles:
        return None
    if Role.SENIOR_PLANNER in eff:
        return Decimal(str(s.approval_limit_senior_planner))
    if Role.PLANNER in eff:
        return Decimal(str(s.approval_limit_planner))
    return Decimal("0")


def enforce_approval_limit(principal: Principal, value_at_stake: Decimal | float | None) -> None:
    """Raise APPROVAL_LIMIT_EXCEEDED when the decision's value exceeds the principal's limit."""
    if value_at_stake is None:
        return
    limit = approval_limit_for(principal)
    if limit is None:
        return
    value = Decimal(str(value_at_stake))
    if value > limit:
        raise AppError(
            ErrorCode.APPROVAL_LIMIT_EXCEEDED,
            "Decision value exceeds your approval limit; escalate to a senior planner.",
            details={"value_at_stake": str(value), "approval_limit": str(limit)},
        )
