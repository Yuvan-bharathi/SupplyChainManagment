from __future__ import annotations

import logging
import os
from typing import Any, Callable, Dict, List, Optional, Type

from auth0_server_python.auth_server.server_client import ServerClient
from auth0_server_python.auth_types import StateData, TransactionData
from auth0_server_python.store.abstract import AbstractDataStore
from fastapi import Request, Response

from app.auth.identity_mapper import ExternalIdentityStore, IdentityMapper
from app.data.data_store import RelationalDataStore
from app.middleware.context import HttpError, VerifiedIdentity

logger = logging.getLogger(__name__)

CookieOp = Callable[[Response], None]


class FastApiCookieStore(AbstractDataStore):
    """Encrypted cookie store backed by Auth0's AbstractDataStore for FastAPI."""

    def __init__(
        self,
        secret: str,
        cookie_name: str,
        max_age: int,
        model: Type[Any],
        secure: bool,
    ) -> None:
        super().__init__({"secret": secret})
        self.cookie_name = cookie_name
        self.max_age = max_age
        self.model = model
        self.secure = secure

    async def set(
        self,
        identifier: str,
        state: Any,
        remove_if_expires: bool = False,
        options: Optional[Dict[str, Any]] = None,
    ) -> None:
        data = state.model_dump() if hasattr(state, "model_dump") else state
        encrypted = self.encrypt(identifier, data)

        def _apply(response: Response) -> None:
            response.set_cookie(
                key=self.cookie_name,
                value=encrypted,
                httponly=True,
                samesite="lax",
                secure=self.secure,
                max_age=self.max_age,
                path="/",
            )

        if options is not None and isinstance(options.get("cookie_ops"), list):
            options["cookie_ops"].append(_apply)

    async def get(
        self,
        identifier: str,
        options: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        if not options or "request" not in options:
            return None
        request: Request = options["request"]
        encrypted = request.cookies.get(self.cookie_name)
        if not encrypted:
            return None
        try:
            decrypted = self.decrypt(identifier, encrypted)
            return self.model.model_validate(decrypted)
        except Exception:
            logger.warning("Failed to decrypt Auth0 cookie %s", self.cookie_name, exc_info=True)
            return None

    async def delete(
        self,
        identifier: str,
        options: Optional[Dict[str, Any]] = None,
    ) -> None:
        def _apply(response: Response) -> None:
            response.delete_cookie(key=self.cookie_name, path="/")

        if options is not None and isinstance(options.get("cookie_ops"), list):
            options["cookie_ops"].append(_apply)


def apply_cookie_ops(response: Response, cookie_ops: List[CookieOp]) -> Response:
    for op in cookie_ops:
        op(response)
    return response


def get_app_base_url() -> str:
    return os.environ.get("APP_BASE_URL", "http://localhost:8000").rstrip("/")


def is_auth0_configured() -> bool:
    required = ("AUTH0_DOMAIN", "AUTH0_CLIENT_ID", "AUTH0_CLIENT_SECRET", "AUTH0_SECRET")
    return all(bool(os.environ.get(name, "").strip()) for name in required)


def build_auth0_client() -> ServerClient:
    domain = os.environ.get("AUTH0_DOMAIN", "").strip()
    client_id = os.environ.get("AUTH0_CLIENT_ID", "").strip()
    client_secret = os.environ.get("AUTH0_CLIENT_SECRET", "").strip()
    session_secret = os.environ.get("AUTH0_SECRET", "").strip()

    if not all((domain, client_id, client_secret, session_secret)):
        raise HttpError(
            503,
            "AUTH0_NOT_CONFIGURED",
            "Auth0 SDK environment variables are not configured.",
        )

    app_base_url = get_app_base_url()
    redirect_uri = os.environ.get("AUTH0_REDIRECT_URI", "").strip() or f"{app_base_url}/auth/callback"
    secure_cookies = not app_base_url.startswith("http://")

    authorization_params: Dict[str, Any] = {
        "scope": os.environ.get("AUTH0_SCOPE", "openid profile email").strip() or "openid profile email",
    }
    audience = os.environ.get("AUTH0_AUDIENCE", "").strip()
    if audience:
        authorization_params["audience"] = audience

    return ServerClient(
        domain=domain,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        authorization_params=authorization_params,
        secret=session_secret,
        state_store=FastApiCookieStore(
            secret=session_secret,
            cookie_name="_a0_session",
            max_age=28800,
            model=StateData,
            secure=secure_cookies,
        ),
        transaction_store=FastApiCookieStore(
            secret=session_secret,
            cookie_name="_a0_tx",
            max_age=300,
            model=TransactionData,
            secure=secure_cookies,
        ),
    )


def read_auth0_session_user_sync(request: Request) -> Optional[Dict[str, Any]]:
    """Synchronously decrypt the Auth0 _a0_session cookie if present and valid."""
    if not is_auth0_configured():
        return None
    encrypted = request.cookies.get("_a0_session")
    if not encrypted:
        return None
    session_secret = os.environ.get("AUTH0_SECRET", "").strip()
    app_base_url = get_app_base_url()
    store = FastApiCookieStore(
        secret=session_secret,
        cookie_name="_a0_session",
        max_age=28800,
        model=StateData,
        secure=not app_base_url.startswith("http://"),
    )
    try:
        decrypted = store.decrypt("_a0_session", encrypted)
        state = StateData.model_validate(decrypted)
        return dict(state.user) if state.user else None
    except Exception:
        logger.warning("Failed to decrypt _a0_session cookie", exc_info=True)
        return None


class Auth0IdentityVerifier:
    """Maps an authenticated Auth0 cookie session to an internal SCM VerifiedIdentity."""

    def __init__(
        self,
        external_identity_store: ExternalIdentityStore,
        _data_store: Optional[RelationalDataStore] = None,
    ) -> None:
        self._mapper = IdentityMapper(external_identity_store)

    def __call__(self, request: Request) -> Optional[VerifiedIdentity]:
        user = read_auth0_session_user_sync(request)
        if not user:
            return None
        issuer = str(user.get("iss") or "").strip()
        subject = str(user.get("sub") or "").strip()
        if not issuer or not subject:
            return None
        user_id = self._mapper.resolve_browser_user(issuer, subject)
        email = str(user.get("email") or "").strip() or None
        return VerifiedIdentity(
            user_id=user_id,
            email=email,
            auth_kind="browser_session",
            issuer=issuer,
            subject=subject,
        )

