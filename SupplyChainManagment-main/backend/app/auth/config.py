from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Tuple


@dataclass(frozen=True)
class OidcSettings:
    issuer_url: str
    client_id: str
    api_audience: str
    jwks_uri: str = ""
    client_secret: str = ""
    service_jwt_issuer: str = ""
    allowed_algorithms: Tuple[str, ...] = ("RS256", "ES256")
    required_scopes: Tuple[str, ...] = ("openid", "profile", "email")
    required_acr_values: Tuple[str, ...] = ()
    required_amr_values: Tuple[str, ...] = ("mfa", "otp", "hwk", "swk", "fido", "webauthn")
    trusted_idp_mfa: bool = False
    jwks_cache_ttl_seconds: int = 3600
    jwks_refresh_cooldown_seconds: int = 30
    session_idle_timeout_seconds: int = 1800
    session_absolute_lifetime_seconds: int = 28800
    session_cookie_name: str = "__Host-scm_session"
    csrf_cookie_name: str = "__Host-scm_csrf"
    redirect_uri: str = ""

    def resolved_service_issuer(self) -> str:
        return self.service_jwt_issuer or self.issuer_url


def _split_csv_env(name: str, default: Tuple[str, ...]) -> Tuple[str, ...]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def load_oidc_settings_from_env() -> OidcSettings:
    return OidcSettings(
        issuer_url=os.environ.get("OIDC_ISSUER_URL", "").strip(),
        client_id=os.environ.get("OIDC_CLIENT_ID", "").strip(),
        api_audience=os.environ.get("OIDC_API_AUDIENCE", "").strip(),
        jwks_uri=os.environ.get("OIDC_JWKS_URI", "").strip(),
        client_secret=os.environ.get("OIDC_CLIENT_SECRET", "").strip(),
        service_jwt_issuer=os.environ.get("SERVICE_JWT_ISSUER", "").strip(),
        allowed_algorithms=_split_csv_env("OIDC_ALLOWED_ALGORITHMS", ("RS256", "ES256")),
        required_scopes=_split_csv_env("OIDC_REQUIRED_SCOPES", ("openid", "profile", "email")),
        required_acr_values=_split_csv_env("OIDC_REQUIRED_ACR_VALUES", ()),
        required_amr_values=_split_csv_env(
            "OIDC_REQUIRED_AMR_VALUES",
            ("mfa", "otp", "hwk", "swk", "fido", "webauthn"),
        ),
        trusted_idp_mfa=os.environ.get("OIDC_TRUSTED_IDP_MFA", "false").strip().lower() == "true",
        jwks_cache_ttl_seconds=int(os.environ.get("OIDC_JWKS_CACHE_TTL_SECONDS", "3600")),
        jwks_refresh_cooldown_seconds=int(os.environ.get("OIDC_JWKS_REFRESH_COOLDOWN_SECONDS", "30")),
        session_idle_timeout_seconds=int(os.environ.get("SESSION_IDLE_TIMEOUT_SECONDS", "1800")),
        session_absolute_lifetime_seconds=int(os.environ.get("SESSION_ABSOLUTE_LIFETIME_SECONDS", "28800")),
        redirect_uri=os.environ.get("OIDC_REDIRECT_URI", "").strip(),
    )
