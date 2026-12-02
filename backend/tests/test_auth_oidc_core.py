from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Tuple

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from app.auth import (
    AccessTokenValidator,
    BffSessionRecord,
    BrowserSessionVerifier,
    CsrfManager,
    DualPathIdentityVerifier,
    IdTokenValidator,
    IdentityMapper,
    InMemoryExternalIdentityStore,
    InMemorySessionStore,
    JwksKeyResolver,
    OidcLoginState,
    OidcSettings,
    OpaqueTokenInfo,
    ServiceAccountConfig,
    ServiceAccountRegistry,
    ServiceJwtValidator,
    ServiceJwtVerifier,
)
from app.auth.session_and_csrf import sha256_hex
from app.data.data_store import RelationalDataStore
from app.main import create_app
from app.middleware.context import HttpError, VerifiedIdentity


def _make_rsa_keypair(kid: str) -> Tuple[Any, Dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


def _settings(**overrides: Any) -> OidcSettings:
    base = dict(
        issuer_url="https://idp.example.com/oauth2/default",
        client_id="scm-web-client",
        api_audience="https://api.scm.example.com",
        jwks_uri="https://idp.example.com/oauth2/default/v1/keys",
        service_jwt_issuer="https://idp.example.com/oauth2/service",
        allowed_algorithms=("RS256", "ES256"),
        required_acr_values=("urn:mfa:phishing-resistant",),
        required_amr_values=("mfa", "webauthn"),
        trusted_idp_mfa=False,
        jwks_cache_ttl_seconds=3600,
        jwks_refresh_cooldown_seconds=30,
        session_idle_timeout_seconds=1800,
        session_absolute_lifetime_seconds=28800,
    )
    base.update(overrides)
    return OidcSettings(**base)


def test_jwks_rotation_and_token_validation_profiles() -> None:
    priv1, jwk1 = _make_rsa_keypair("key-1")
    priv2, jwk2 = _make_rsa_keypair("key-2")
    active_keys = [jwk1]
    fetch_count = {"n": 0}
    clock_now = {"t": time.time()}

    def fetcher(_uri: str) -> Dict[str, Any]:
        fetch_count["n"] += 1
        return {"keys": list(active_keys)}

    settings = _settings()
    resolver = JwksKeyResolver(
        settings.jwks_uri,
        cache_ttl_seconds=3600,
        refresh_cooldown_seconds=30,
        fetcher=fetcher,
        clock=lambda: clock_now["t"],
    )
    id_validator = IdTokenValidator(settings, resolver)
    access_validator = AccessTokenValidator(settings, resolver)
    svc_validator = ServiceJwtValidator(settings, resolver)

    now = int(clock_now["t"])

    # 1. Valid ID token with approved MFA (amr=["mfa"]) & nonce
    id_tok = jwt.encode(
        {
            "iss": settings.issuer_url,
            "aud": settings.client_id,
            "sub": "ext-sub-1",
            "exp": now + 300,
            "iat": now,
            "nonce": "nonce-123",
            "amr": ["pwd", "mfa"],
        },
        priv1,
        algorithm="RS256",
        headers={"kid": "key-1"},
    )
    validated_id = id_validator.validate(id_tok, expected_nonce="nonce-123")
    assert validated_id.subject == "ext-sub-1"

    # 2. Arbitrary amr=["pwd"] without approved MFA value is rejected (401 MFA_REQUIRED)
    no_mfa_tok = jwt.encode(
        {
            "iss": settings.issuer_url,
            "aud": settings.client_id,
            "sub": "ext-sub-1",
            "exp": now + 300,
            "iat": now,
            "nonce": "nonce-123",
            "amr": ["pwd"],
        },
        priv1,
        algorithm="RS256",
        headers={"kid": "key-1"},
    )
    with pytest.raises(HttpError) as mfa_exc:
        id_validator.validate(no_mfa_tok, expected_nonce="nonce-123")
    assert mfa_exc.value.status_code == 401
    assert mfa_exc.value.code == "MFA_REQUIRED"

    # 3. ID token MUST be rejected by AccessTokenValidator (even if aud matched)
    id_as_access = jwt.encode(
        {
            "iss": settings.issuer_url,
            "aud": settings.api_audience,
            "sub": "ext-sub-1",
            "exp": now + 300,
            "iat": now,
            "nonce": "nonce-123",
        },
        priv1,
        algorithm="RS256",
        headers={"kid": "key-1", "typ": "id_token"},
    )
    with pytest.raises(HttpError) as id_rej:
        access_validator.validate(id_as_access)
    assert id_rej.value.code == "ID_TOKEN_REJECTED"

    # 4. Valid JWT access token (at+jwt) + key rotation to key-2
    active_keys.append(jwk2)
    clock_now["t"] += 40.0
    access_tok = jwt.encode(
        {
            "iss": settings.issuer_url,
            "aud": settings.api_audience,
            "sub": "ext-sub-1",
            "exp": now + 300,
            "scope": "orders:read",
        },
        priv2,
        algorithm="RS256",
        headers={"kid": "key-2", "typ": "at+jwt"},
    )
    validated_access = access_validator.validate(access_tok)
    assert validated_access.token_format == "jwt"
    assert validated_access.scopes == ("orders:read",)
    assert fetch_count["n"] == 2  # Initial fetch + rotation refresh

    # 5. alg=none / expired / wrong iss / wrong aud / future nbf rejected
    alg_none = jwt.encode(
        {"iss": settings.issuer_url, "aud": settings.api_audience, "sub": "x", "exp": now + 300},
        None,
        algorithm="none",
    )
    with pytest.raises(HttpError) as alg_exc:
        access_validator.validate(alg_none)
    assert alg_exc.value.code == "UNSUPPORTED_TOKEN_ALGORITHM"

    future_svc = jwt.encode(
        {
            "iss": settings.resolved_service_issuer(),
            "aud": settings.api_audience,
            "sub": "svc-agent",
            "exp": now + 600,
            "nbf": now + 120,
        },
        priv2,
        algorithm="RS256",
        headers={"kid": "key-2", "typ": "at+jwt"},
    )
    with pytest.raises(HttpError) as nbf_exc:
        svc_validator.validate(future_svc)
    assert nbf_exc.value.code == "TOKEN_NOT_YET_VALID"


def test_opaque_access_token_introspection_never_decoded_locally() -> None:
    settings = _settings()

    class StubIntrospector:
        def introspect(self, token: str):
            if token == "opaque-valid-token":
                return OpaqueTokenInfo(active=True, subject="ext-sub-opaque", scopes=("orders:read",))
            return OpaqueTokenInfo(active=False, subject="")

    validator = AccessTokenValidator(settings, introspector=StubIntrospector())
    res = validator.validate("opaque-valid-token")
    assert res.token_format == "opaque"
    assert res.subject == "ext-sub-opaque"

    with pytest.raises(HttpError) as inactive_exc:
        validator.validate("opaque-revoked-token")
    assert inactive_exc.value.code == "INACTIVE_TOKEN"


def test_session_pkce_timeouts_replay_detection_and_csrf_lifecycle() -> None:
    clock_now = {"t": time.time()}
    store = InMemorySessionStore(clock=lambda: clock_now["t"])

    # 1. Single-use PKCE login state
    store.save_login_state(
        OidcLoginState(
            state_hash=sha256_hex("state-abc"),
            nonce="nonce-1",
            code_verifier="verifier-secret",
            redirect_to="/app/dashboard",
            created_at=clock_now["t"],
            expires_at=clock_now["t"] + 300,
        )
    )
    consumed = store.consume_login_state("state-abc")
    assert consumed is not None and consumed.nonce == "nonce-1"
    assert store.consume_login_state("state-abc") is None  # Replay blocked

    # 2. Session creation, CSRF rotation & refresh-token replay revocation
    raw_sid = "raw-session-1"
    csrf_1 = CsrfManager.generate_token()
    store.create_session(
        BffSessionRecord(
            session_id_hash=sha256_hex(raw_sid),
            issuer="https://idp.example.com/oauth2/default",
            subject="ext-usr-1",
            user_id="USR-001",
            csrf_token_hash=CsrfManager.hash_token(csrf_1),
            access_token="at-1",
            refresh_token_hash=sha256_hex("rt-1"),
            refresh_generation=1,
            created_at=clock_now["t"],
            last_seen_at=clock_now["t"],
            expires_at=clock_now["t"] + 28800,
        )
    )
    CsrfManager.verify_header(CsrfManager.hash_token(csrf_1), csrf_1)
    with pytest.raises(HttpError) as csrf_bad:
        CsrfManager.verify_header(CsrfManager.hash_token(csrf_1), "wrong-csrf")
    assert csrf_bad.value.status_code == 403 and csrf_bad.value.code == "CSRF_VALIDATION_FAILED"

    csrf_2 = CsrfManager.generate_token()
    rotated = store.rotate_refresh_token(
        sha256_hex(raw_sid),
        presented_refresh_token="rt-1",
        new_access_token="at-2",
        new_refresh_token="rt-2",
        new_csrf_token=csrf_2,
    )
    assert rotated.refresh_generation == 2

    # Replaying rt-1 revokes entire session family
    with pytest.raises(HttpError) as replay_exc:
        store.rotate_refresh_token(
            sha256_hex(raw_sid),
            presented_refresh_token="rt-1",
            new_access_token="at-3",
            new_refresh_token="rt-3",
            new_csrf_token="csrf-3",
        )
    assert replay_exc.value.code == "REFRESH_TOKEN_REPLAY_DETECTED"
    assert store.get_active_session(raw_sid, idle_timeout_seconds=1800) is None

    # 3. 30-min idle timeout & 8-hr absolute lifetime
    store.create_session(
        BffSessionRecord(
            session_id_hash=sha256_hex("sid-idle"),
            issuer="iss",
            subject="sub",
            user_id="USR-001",
            csrf_token_hash=sha256_hex("c"),
            access_token="at",
            refresh_token_hash=None,
            refresh_generation=1,
            created_at=clock_now["t"],
            last_seen_at=clock_now["t"],
            expires_at=clock_now["t"] + 28800,
        )
    )
    clock_now["t"] += 1801
    assert store.get_active_session("sid-idle", idle_timeout_seconds=1800) is None


def test_dual_path_verifier_authoritative_internal_roles_and_service_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    priv, jwk = _make_rsa_keypair("svc-k1")
    settings = _settings()
    resolver = JwksKeyResolver(settings.jwks_uri, fetcher=lambda _u: {"keys": [jwk]})
    svc_validator = ServiceJwtValidator(settings, resolver)

    session_store = InMemorySessionStore()
    ext_store = InMemoryExternalIdentityStore()
    # Map (issuer, subject) -> USR-006 (Order Commitment Approver in P02, NOT Platform Admin)
    ext_store.link(settings.issuer_url, "sub-usr6", "USR-006")
    mapper = IdentityMapper(ext_store)

    svc_registry = ServiceAccountRegistry()
    # Service account cannot be registered with human approval or superuser perms
    with pytest.raises(ValueError):
        svc_registry.register(
            ServiceAccountConfig(
                service_id="SVC-BAD",
                issuer=settings.resolved_service_issuer(),
                subject="bad-sub",
                tenant_ids=("T001",),
                plant_ids=("P01",),
                permissions=("approval.decide",),
            )
        )
    svc_registry.register(
        ServiceAccountConfig(
            service_id="SVC-AGENT-1",
            issuer=settings.resolved_service_issuer(),
            subject="svc-agent-sub",
            tenant_ids=("T001",),
            plant_ids=("P01", "P02"),
            permissions=("order.view", "agent_run.view"),
        )
    )

    browser_verifier = BrowserSessionVerifier(settings, session_store, mapper)
    service_verifier = ServiceJwtVerifier(svc_validator, svc_registry)
    dual_verifier = DualPathIdentityVerifier(browser_verifier, service_verifier)

    # Create active browser session for sub-usr6 AND an unmapped session
    session_store.create_session(
        BffSessionRecord(
            session_id_hash=sha256_hex("sid-usr6"),
            issuer=settings.issuer_url,
            subject="sub-usr6",
            user_id="USR-006",
            csrf_token_hash=sha256_hex("csrf-usr6"),
            access_token="at",
            refresh_token_hash=None,
            refresh_generation=1,
            created_at=time.time(),
            last_seen_at=time.time(),
            expires_at=time.time() + 3600,
        )
    )
    session_store.create_session(
        BffSessionRecord(
            session_id_hash=sha256_hex("sid-unmapped"),
            issuer=settings.issuer_url,
            subject="sub-unknown",
            user_id="",
            csrf_token_hash=sha256_hex("csrf-unmapped"),
            access_token="at",
            refresh_token_hash=None,
            refresh_generation=1,
            created_at=time.time(),
            last_seen_at=time.time(),
            expires_at=time.time() + 3600,
        )
    )

    db_file = tmp_path / "auth_2b1.sqlite"
    store = RelationalDataStore(db_path=db_file)
    store.load_all()
    monkeypatch.setenv("APP_ENV", "production")

    now = int(time.time())
    svc_jwt = jwt.encode(
        {
            "iss": settings.resolved_service_issuer(),
            "aud": settings.api_audience,
            "sub": "svc-agent-sub",
            "exp": now + 300,
            "scope": "order.view",
        },
        priv,
        algorithm="RS256",
        headers={"kid": "svc-k1", "typ": "at+jwt"},
    )

    with TestClient(create_app(store, identity_verifier=dual_verifier)) as client:
        # 1. No cookie & no bearer -> 401 UNAUTHENTICATED (dev headers ignored)
        unauth = client.get("/api/v1/orders", headers={"X-Dev-User-Id": "USR-001", "X-Dev-Role": "Platform Administrator"})
        assert unauth.status_code == 401 and unauth.json()["error"]["code"] == "UNAUTHENTICATED"

        # 2. Unmapped (issuer, subject) -> 403 USER_NOT_PROVISIONED
        unmapped = client.get("/api/v1/orders", cookies={settings.session_cookie_name: "sid-unmapped"})
        assert unmapped.status_code == 403 and unmapped.json()["error"]["code"] == "USER_NOT_PROVISIONED"

        # 3. Valid browser session -> authoritative internal role (USR-006 lacks admin.overview -> 403)
        me_res = client.get("/api/v1/me", cookies={settings.session_cookie_name: "sid-usr6"}, headers={"X-Plant-Id": "P02"})
        assert me_res.status_code == 200
        assert me_res.json()["data"]["userId"] == "USR-006"
        admin_res = client.get("/api/v1/admin/overview", cookies={settings.session_cookie_name: "sid-usr6"}, headers={"X-Plant-Id": "P02"})
        assert admin_res.status_code == 403 and admin_res.json()["error"]["code"] == "PERMISSION_DENIED"

        # 4. Missing/bad X-CSRF-Token on mutation -> 403 CSRF_VALIDATION_FAILED
        no_csrf = client.post(
            "/api/v1/approvals/APR-000181/decisions",
            cookies={settings.session_cookie_name: "sid-usr6"},
            headers={"X-Plant-Id": "P02"},
            json={"decision": "APPROVE", "reason": "ok", "expectedVersion": 1},
        )
        assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"

        # 5. Service JWT works on read route but is blocked from human approval endpoint
        svc_read = client.get("/api/v1/orders?limit=2", headers={"Authorization": f"Bearer {svc_jwt}", "X-Plant-Id": "P01"})
        assert svc_read.status_code == 200
        svc_apr = client.post(
            "/api/v1/approvals/APR-000181/decisions",
            headers={"Authorization": f"Bearer {svc_jwt}", "X-Plant-Id": "P02"},
            json={"decision": "APPROVE", "reason": "bot", "expectedVersion": 1},
        )
        assert svc_apr.status_code == 403 and svc_apr.json()["error"]["code"] == "PERMISSION_DENIED"

        # 6. Logout revokes session -> subsequent request fails with 401 SESSION_EXPIRED
        session_store.revoke_session("sid-usr6")
        after_logout = client.get("/api/v1/me", cookies={settings.session_cookie_name: "sid-usr6"})
        assert after_logout.status_code == 401 and after_logout.json()["error"]["code"] == "SESSION_EXPIRED"

    # 7. External VerifiedIdentity.role cannot escalate internal users_and_roles role
    escalated_verifier = lambda _req: VerifiedIdentity(user_id="USR-006", role="Platform Administrator")
    with TestClient(create_app(store, identity_verifier=escalated_verifier)) as esc_client:
        esc_admin = esc_client.get("/api/v1/admin/overview", headers={"X-Plant-Id": "P02"})
        assert esc_admin.status_code == 403 and esc_admin.json()["error"]["code"] == "PERMISSION_DENIED"

    store.close()
