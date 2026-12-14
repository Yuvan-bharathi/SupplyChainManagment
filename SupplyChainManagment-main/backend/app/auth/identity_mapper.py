from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Protocol, Tuple

from fastapi import Request

from app.auth.config import OidcSettings
from app.auth.session_and_csrf import CsrfManager, SessionStore
from app.auth.validators import ServiceJwtValidator
from app.middleware.context import HttpError, VerifiedIdentity


class ExternalIdentityStore(Protocol):
    def resolve_user_id(self, issuer: str, subject: str) -> Optional[str]: ...


class InMemoryExternalIdentityStore:
    """
    Maps (issuer, subject) -> internal user_id for Phase 2B.1 tests.
    Never links accounts automatically by email.
    """

    def __init__(self, initial_mappings: Optional[Dict[Tuple[str, str], str]] = None) -> None:
        self._mappings: Dict[Tuple[str, str], str] = dict(initial_mappings or {})

    def link(self, issuer: str, subject: str, user_id: str) -> None:
        self._mappings[(issuer.strip(), subject.strip())] = user_id.strip()

    def resolve_user_id(self, issuer: str, subject: str) -> Optional[str]:
        return self._mappings.get((issuer.strip(), subject.strip()))


_FORBIDDEN_SERVICE_PERMISSIONS = {"approval.decide", "approval.delegate", "system.all"}


@dataclass(frozen=True)
class ServiceAccountConfig:
    service_id: str
    issuer: str
    subject: str
    tenant_ids: Tuple[str, ...]
    plant_ids: Tuple[str, ...]
    permissions: Tuple[str, ...]


class ServiceAccountRegistry:
    """
    Authoritative registry for agent runtime & background worker service identities.
    Enforces that service identities never receive human approval or superuser permissions.
    """

    def __init__(self) -> None:
        self._accounts: Dict[Tuple[str, str], ServiceAccountConfig] = {}

    def register(self, account: ServiceAccountConfig) -> None:
        bad = _FORBIDDEN_SERVICE_PERMISSIONS.intersection(account.permissions)
        if bad:
            raise ValueError(f"Service account {account.service_id} cannot hold human/superuser permissions: {sorted(bad)}")
        self._accounts[(account.issuer.strip(), account.subject.strip())] = account

    def resolve(self, issuer: str, subject: str) -> Optional[ServiceAccountConfig]:
        return self._accounts.get((issuer.strip(), subject.strip()))


class IdentityMapper:
    def __init__(self, store: ExternalIdentityStore) -> None:
        self.store = store

    def resolve_browser_user(self, issuer: str, subject: str) -> str:
        user_id = self.store.resolve_user_id(issuer, subject)
        if not user_id:
            raise HttpError(
                403,
                "USER_NOT_PROVISIONED",
                "Authenticated external identity is not provisioned for this platform.",
            )
        return user_id


class BrowserSessionVerifier:
    """
    Authenticates human browser requests via __Host-scm_session cookie + CSRF token.
    Never accepts Bearer JWTs.
    """

    def __init__(
        self,
        settings: OidcSettings,
        session_store: SessionStore,
        identity_mapper: IdentityMapper,
    ) -> None:
        self.settings = settings
        self.session_store = session_store
        self.identity_mapper = identity_mapper

    def __call__(self, request: Request) -> Optional[VerifiedIdentity]:
        auth_header = request.headers.get("authorization")
        if auth_header and auth_header.lower().startswith("bearer "):
            raise HttpError(401, "INVALID_AUTH_PATH", "Browser endpoints require a BFF session cookie, not a Bearer token.")

        raw_cookie = request.cookies.get(self.settings.session_cookie_name)
        if not raw_cookie:
            return None

        session = self.session_store.get_active_session(
            raw_cookie,
            idle_timeout_seconds=self.settings.session_idle_timeout_seconds,
        )
        if session is None:
            raise HttpError(401, "SESSION_EXPIRED", "Browser session is missing, expired, or revoked.")

        if request.method.upper() in CsrfManager.MUTATING_METHODS:
            CsrfManager.verify_header(session.csrf_token_hash, request.headers.get("x-csrf-token"))

        user_id = self.identity_mapper.resolve_browser_user(session.issuer, session.subject)
        self.session_store.touch_session(session.session_id_hash)
        return VerifiedIdentity(
            user_id=user_id,
            auth_kind="browser_session",
            issuer=session.issuer,
            subject=session.subject,
        )


class ServiceJwtVerifier:
    """
    Authenticates agent runtime & background worker requests via Client Credentials Bearer JWT.
    Never accepts browser session cookies.
    """

    def __init__(
        self,
        validator: ServiceJwtValidator,
        registry: ServiceAccountRegistry,
    ) -> None:
        self.validator = validator
        self.registry = registry

    def __call__(self, request: Request) -> Optional[VerifiedIdentity]:
        auth_header = request.headers.get("authorization") or ""
        if not auth_header.lower().startswith("bearer "):
            return None

        raw_token = auth_header[7:].strip()
        validated = self.validator.validate(raw_token)
        account = self.registry.resolve(validated.issuer, validated.subject)
        if account is None:
            raise HttpError(
                403,
                "SERVICE_NOT_PROVISIONED",
                "Service identity is not registered.",
            )

        return VerifiedIdentity(
            user_id=account.service_id,
            role="Service Worker",
            tenant_ids=list(account.tenant_ids),
            auth_kind="service_jwt",
            issuer=validated.issuer,
            subject=validated.subject,
            service_permissions=account.permissions,
            service_plants=account.plant_ids,
        )


class DualPathIdentityVerifier:
    """
    Dispatches strictly to BrowserSessionVerifier OR ServiceJwtVerifier without mixing paths.
    - Authorization: Bearer -> ServiceJwtVerifier only.
    - Session cookie -> BrowserSessionVerifier only.
    """

    def __init__(
        self,
        browser_verifier: BrowserSessionVerifier,
        service_verifier: ServiceJwtVerifier,
    ) -> None:
        self.browser_verifier = browser_verifier
        self.service_verifier = service_verifier

    def __call__(self, request: Request) -> Optional[VerifiedIdentity]:
        auth_header = request.headers.get("authorization") or ""
        if auth_header.lower().startswith("bearer "):
            return self.service_verifier(request)
        return self.browser_verifier(request)
