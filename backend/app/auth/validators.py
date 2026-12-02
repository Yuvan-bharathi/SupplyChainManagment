from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Protocol, Tuple

import jwt

from app.auth.config import OidcSettings
from app.auth.jwks import JwksKeyResolver
from app.middleware.context import HttpError


@dataclass(frozen=True)
class ValidatedIdToken:
    issuer: str
    subject: str
    email: Optional[str]
    acr: Optional[str]
    amr: Tuple[str, ...]
    claims: Dict[str, Any]


@dataclass(frozen=True)
class ValidatedAccessToken:
    issuer: str
    subject: str
    scopes: Tuple[str, ...]
    token_format: str  # "jwt" | "opaque"
    claims: Dict[str, Any]


@dataclass(frozen=True)
class ValidatedServiceToken:
    issuer: str
    subject: str
    scopes: Tuple[str, ...]
    claims: Dict[str, Any]


@dataclass(frozen=True)
class OpaqueTokenInfo:
    active: bool
    subject: str
    scopes: Tuple[str, ...] = ()
    issuer: Optional[str] = None
    exp: Optional[int] = None


class OpaqueTokenIntrospector(Protocol):
    def introspect(self, token: str) -> Optional[OpaqueTokenInfo]: ...


def _parse_scopes(claims: Dict[str, Any]) -> Tuple[str, ...]:
    raw_scope = claims.get("scope")
    if isinstance(raw_scope, str):
        return tuple(s for s in raw_scope.split() if s)
    raw_scp = claims.get("scp")
    if isinstance(raw_scp, list):
        return tuple(str(s) for s in raw_scp if s)
    return ()


def _decode_jwt_with_profile(
    token: str,
    *,
    key_resolver: JwksKeyResolver,
    allowed_algorithms: Tuple[str, ...],
    expected_issuer: str,
    expected_audience: str,
    require_claims: Tuple[str, ...],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if not token or token.count(".") != 2:
        raise HttpError(401, "INVALID_TOKEN", "Token is not a well-formed JWT.")
    if not expected_issuer:
        raise HttpError(401, "OIDC_NOT_CONFIGURED", "Expected token issuer is not configured.")
    if not expected_audience:
        raise HttpError(401, "OIDC_NOT_CONFIGURED", "Expected token audience is not configured.")

    try:
        unverified_header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise HttpError(401, "INVALID_TOKEN", f"Malformed JWT header: {exc}") from exc

    alg = str(unverified_header.get("alg") or "")
    if not alg or alg.lower() == "none" or alg not in allowed_algorithms:
        raise HttpError(401, "UNSUPPORTED_TOKEN_ALGORITHM", f'Algorithm "{alg or "none"}" is not permitted.')

    kid = str(unverified_header.get("kid") or "")
    signing_key = key_resolver.get_signing_key(kid)

    try:
        claims = jwt.decode(
            token,
            key=signing_key,
            algorithms=list(allowed_algorithms),
            issuer=expected_issuer,
            audience=expected_audience,
            options={
                "require": list(require_claims),
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iss": True,
                "verify_aud": True,
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise HttpError(401, "TOKEN_EXPIRED", "Token has expired.") from exc
    except jwt.ImmatureSignatureError as exc:
        raise HttpError(401, "TOKEN_NOT_YET_VALID", "Token is not valid yet (nbf).") from exc
    except jwt.InvalidIssuerError as exc:
        raise HttpError(401, "INVALID_ISSUER", "Token issuer mismatch.") from exc
    except jwt.InvalidAudienceError as exc:
        raise HttpError(401, "INVALID_AUDIENCE", "Token audience mismatch.") from exc
    except jwt.MissingRequiredClaimError as exc:
        raise HttpError(401, "MISSING_REQUIRED_CLAIM", f"Missing required token claim: {exc}") from exc
    except jwt.PyJWTError as exc:
        raise HttpError(401, "INVALID_TOKEN", f"Token signature or structure invalid: {exc}") from exc

    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise HttpError(401, "INVALID_TOKEN", "Token subject (sub) must be non-empty.")

    return unverified_header, claims


class IdTokenValidator:
    """
    Validates OIDC ID tokens during callback authentication only.
    Enforces nonce, audience=client_id, and MFA assurance.
    """

    def __init__(self, settings: OidcSettings, key_resolver: JwksKeyResolver) -> None:
        self.settings = settings
        self.key_resolver = key_resolver

    def validate(self, id_token: str, *, expected_nonce: str) -> ValidatedIdToken:
        if not expected_nonce:
            raise HttpError(401, "MISSING_NONCE", "Expected OIDC nonce is required.")
        _hdr, claims = _decode_jwt_with_profile(
            id_token,
            key_resolver=self.key_resolver,
            allowed_algorithms=self.settings.allowed_algorithms,
            expected_issuer=self.settings.issuer_url,
            expected_audience=self.settings.client_id,
            require_claims=("sub", "iss", "aud", "exp", "iat", "nonce"),
        )
        if str(claims.get("nonce") or "") != expected_nonce:
            raise HttpError(401, "INVALID_NONCE", "ID token nonce mismatch.")

        acr = str(claims["acr"]) if claims.get("acr") is not None else None
        raw_amr = claims.get("amr")
        amr: Tuple[str, ...] = tuple(str(x).lower() for x in raw_amr) if isinstance(raw_amr, list) else ()

        # Enforceable MFA check: require trusted IdP policy attestation OR approved acr/amr allowlist match.
        acr_ok = bool(acr and self.settings.required_acr_values and acr in self.settings.required_acr_values)
        amr_ok = bool(
            amr
            and self.settings.required_amr_values
            and any(a in {v.lower() for v in self.settings.required_amr_values} for a in amr)
        )
        if not (self.settings.trusted_idp_mfa or acr_ok or amr_ok):
            raise HttpError(401, "MFA_REQUIRED", "ID token does not satisfy required MFA assurance policy.")

        email = str(claims["email"]) if claims.get("email") else None
        return ValidatedIdToken(
            issuer=str(claims["iss"]),
            subject=str(claims["sub"]).strip(),
            email=email,
            acr=acr,
            amr=amr,
            claims=claims,
        )


class AccessTokenValidator:
    """
    Validates API access tokens for browser/BFF use.
    Supports both documented JWT access tokens and opaque tokens via introspection.
    Explicitly rejects OIDC ID tokens.
    """

    def __init__(
        self,
        settings: OidcSettings,
        key_resolver: Optional[JwksKeyResolver] = None,
        introspector: Optional[OpaqueTokenIntrospector] = None,
    ) -> None:
        self.settings = settings
        self.key_resolver = key_resolver
        self.introspector = introspector

    def validate(self, token: str) -> ValidatedAccessToken:
        if not token or not token.strip():
            raise HttpError(401, "MISSING_ACCESS_TOKEN", "Access token is required.")

        # Opaque token path (no JWT 3-segment structure): never decode locally.
        if token.count(".") != 2:
            if self.introspector is None:
                raise HttpError(401, "OPAQUE_TOKEN_UNSUPPORTED", "Opaque token introspector is not configured.")
            info = self.introspector.introspect(token)
            if info is None or not info.active or not (info.subject or "").strip():
                raise HttpError(401, "INACTIVE_TOKEN", "Opaque access token is inactive or invalid.")
            return ValidatedAccessToken(
                issuer=info.issuer or self.settings.issuer_url,
                subject=info.subject.strip(),
                scopes=info.scopes,
                token_format="opaque",
                claims={"sub": info.subject, "active": True},
            )

        if self.key_resolver is None:
            raise HttpError(401, "JWKS_NOT_CONFIGURED", "JWKS resolver is required for JWT access tokens.")

        hdr, claims = _decode_jwt_with_profile(
            token,
            key_resolver=self.key_resolver,
            allowed_algorithms=self.settings.allowed_algorithms,
            expected_issuer=self.settings.issuer_url,
            expected_audience=self.settings.api_audience,
            require_claims=("sub", "iss", "aud", "exp"),
        )

        # Reject ID tokens masquerading as API access tokens.
        typ = str(hdr.get("typ") or "").lower()
        if "nonce" in claims or typ in ("id_token", "application/id_token"):
            raise HttpError(401, "ID_TOKEN_REJECTED", "ID tokens cannot be used as API access tokens.")
        if typ and typ not in ("at+jwt", "application/at+jwt", "jwt"):
            raise HttpError(401, "INVALID_TOKEN_TYPE", f'Unexpected token typ "{typ}".')

        return ValidatedAccessToken(
            issuer=str(claims["iss"]),
            subject=str(claims["sub"]).strip(),
            scopes=_parse_scopes(claims),
            token_format="jwt",
            claims=claims,
        )


class ServiceJwtValidator:
    """
    Validates service-to-service OAuth Client Credentials JWTs for agent runtime & workers.
    """

    def __init__(self, settings: OidcSettings, key_resolver: JwksKeyResolver) -> None:
        self.settings = settings
        self.key_resolver = key_resolver

    def validate(self, token: str) -> ValidatedServiceToken:
        hdr, claims = _decode_jwt_with_profile(
            token,
            key_resolver=self.key_resolver,
            allowed_algorithms=self.settings.allowed_algorithms,
            expected_issuer=self.settings.resolved_service_issuer(),
            expected_audience=self.settings.api_audience,
            require_claims=("sub", "iss", "aud", "exp"),
        )
        typ = str(hdr.get("typ") or "").lower()
        if "nonce" in claims or typ in ("id_token", "application/id_token"):
            raise HttpError(401, "ID_TOKEN_REJECTED", "ID tokens cannot be used as service tokens.")
        if typ and typ not in ("at+jwt", "application/at+jwt", "jwt"):
            raise HttpError(401, "INVALID_TOKEN_TYPE", f'Unexpected service token typ "{typ}".')

        return ValidatedServiceToken(
            issuer=str(claims["iss"]),
            subject=str(claims["sub"]).strip(),
            scopes=_parse_scopes(claims),
            claims=claims,
        )
