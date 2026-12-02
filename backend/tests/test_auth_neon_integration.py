from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi import Request

from app.auth import (
    BffSessionRecord,
    BrowserSessionVerifier,
    CsrfManager,
    FernetTokenCipher,
    IdentityMapper,
    OidcLoginState,
    OidcSettings,
    PostgresExternalIdentityStore,
    PostgresSessionStore,
)
from app.auth.session_and_csrf import sha256_hex
from app.data.data_store import RelationalDataStore
from app.middleware.context import HttpError, resolve_request_context


POSTGRES_TEST_DSN = os.environ.get("POSTGRES_TEST_DSN", "").strip()

pytestmark = pytest.mark.skipif(
    not POSTGRES_TEST_DSN,
    reason="POSTGRES_TEST_DSN is not set; skipping live PostgreSQL auth integration tests.",
)


def _make_cipher() -> FernetTokenCipher:
    key = os.environ.get("SESSION_ENCRYPTION_KEY", "").strip() or Fernet.generate_key().decode("utf-8")
    return FernetTokenCipher(key)


def _cleanup_test_records(dsn: str, prefix: str) -> None:
    with psycopg.connect(dsn, autocommit=False, connect_timeout=15) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("DELETE FROM auth.bff_sessions WHERE subject LIKE %s;", (f"{prefix}%",))
                cur.execute("DELETE FROM auth.oauth_login_states WHERE nonce LIKE %s;", (f"{prefix}%",))
                cur.execute("DELETE FROM auth.user_external_identities WHERE subject LIKE %s;", (f"{prefix}%",))


def test_real_postgres_pkce_atomic_consumption_restart_and_concurrent_refresh_rotation() -> None:
    prefix = f"pgtest-{uuid.uuid4().hex[:8]}-"
    cipher = _make_cipher()
    store_a = PostgresSessionStore(dsn=POSTGRES_TEST_DSN, cipher=cipher)
    now = time.time()

    try:
        # 1. Atomic PKCE consumption across 2 concurrent threads/connections
        raw_state = f"{prefix}state"
        store_a.save_login_state(
            OidcLoginState(
                state_hash=sha256_hex(raw_state),
                nonce=f"{prefix}nonce",
                code_verifier="pkce-verifier-real-pg",
                redirect_to="/app/dashboard",
                created_at=now,
                expires_at=now + 300,
            )
        )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: store_a.consume_login_state(raw_state), range(2)))
        consumed_count = sum(1 for r in results if r is not None)
        assert consumed_count == 1
        assert next(r for r in results if r is not None).code_verifier == "pkce-verifier-real-pg"

        # 2. Encrypted session persistence & decryption across simulated app restart
        raw_sid = f"{prefix}sid"
        csrf_1 = CsrfManager.generate_token()
        store_a.create_session(
            BffSessionRecord(
                session_id_hash=sha256_hex(raw_sid),
                issuer="https://idp.example.com",
                subject=f"{prefix}sub",
                user_id="USR-006",
                csrf_token_hash=CsrfManager.hash_token(csrf_1),
                access_token="pg-access-token-1",
                refresh_token_hash=sha256_hex("pg-refresh-1"),
                refresh_generation=1,
                created_at=now,
                last_seen_at=now,
                expires_at=now + 28800,
            ),
            raw_refresh_token="pg-refresh-1",
        )

        store_b = PostgresSessionStore(dsn=POSTGRES_TEST_DSN, cipher=cipher)
        loaded = store_b.get_active_session(raw_sid, idle_timeout_seconds=1800)
        assert loaded is not None
        assert loaded.access_token == "pg-access-token-1"

        # 3. Concurrent refresh rotation using separate PostgreSQL connections (SELECT ... FOR UPDATE)
        def _attempt_rotate(idx: int):
            worker_store = PostgresSessionStore(dsn=POSTGRES_TEST_DSN, cipher=cipher)
            try:
                res = worker_store.rotate_refresh_token(
                    sha256_hex(raw_sid),
                    presented_refresh_token="pg-refresh-1",
                    new_access_token=f"pg-access-2-{idx}",
                    new_refresh_token=f"pg-refresh-2-{idx}",
                    new_csrf_token=CsrfManager.generate_token(),
                )
                return ("ok", res.refresh_generation)
            except HttpError as exc:
                return ("err", exc.code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(_attempt_rotate, [0, 1]))

        ok_outcomes = [o for o in outcomes if o[0] == "ok"]
        err_outcomes = [o for o in outcomes if o[0] == "err"]
        assert len(ok_outcomes) == 1 and ok_outcomes[0][1] == 2
        assert len(err_outcomes) == 1 and err_outcomes[0][1] == "REFRESH_TOKEN_REPLAY_DETECTED"

        # Replay revocation must have committed and invalidated the session
        assert store_b.get_active_session(raw_sid, idle_timeout_seconds=1800) is None
    finally:
        _cleanup_test_records(POSTGRES_TEST_DSN, prefix)


def test_real_postgres_identity_mapping_and_unprovisioned_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = f"pgid-{uuid.uuid4().hex[:8]}-"
    cipher = _make_cipher()
    session_store = PostgresSessionStore(dsn=POSTGRES_TEST_DSN, cipher=cipher)
    ext_store = PostgresExternalIdentityStore(dsn=POSTGRES_TEST_DSN)
    mapper = IdentityMapper(ext_store)
    settings = OidcSettings(
        issuer_url="https://idp.example.com",
        client_id="scm-web",
        api_audience="https://api.scm.example.com",
    )
    verifier = BrowserSessionVerifier(settings, session_store, mapper)

    db_file = tmp_path / "pg_id_test.sqlite"
    data_store = RelationalDataStore(db_path=db_file)
    data_store.load_all()
    monkeypatch.setenv("APP_ENV", "production")

    now = time.time()
    try:
        ext_store.link(settings.issuer_url, f"{prefix}mapped", "USR-006", "USR-001")

        # 1. Mapped user resolves via real Postgres
        assert ext_store.resolve_user_id(settings.issuer_url, f"{prefix}mapped") == "USR-006"

        # 2. Unmapped (issuer, subject) -> 403 USER_NOT_PROVISIONED
        sid_unmapped = f"{prefix}sid-unmapped"
        session_store.create_session(
            BffSessionRecord(
                session_id_hash=sha256_hex(sid_unmapped),
                issuer=settings.issuer_url,
                subject=f"{prefix}unknown",
                user_id="",
                csrf_token_hash=sha256_hex("c1"),
                access_token="at",
                refresh_token_hash=None,
                refresh_generation=1,
                created_at=now,
                last_seen_at=now,
                expires_at=now + 3600,
            )
        )
        req_unmapped = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/orders",
                "headers": [(b"cookie", f"{settings.session_cookie_name}={sid_unmapped}".encode())],
            }
        )
        with pytest.raises(HttpError) as unprov_exc:
            resolve_request_context(req_unmapped, data_store, identity_verifier=verifier)
        assert unprov_exc.value.status_code == 403
        assert unprov_exc.value.code == "USER_NOT_PROVISIONED"

        # 3. Mapped to missing internal user -> 403 USER_NOT_PROVISIONED
        ext_store.link(settings.issuer_url, f"{prefix}ghost", "USR-DOES-NOT-EXIST", "USR-001")
        sid_ghost = f"{prefix}sid-ghost"
        session_store.create_session(
            BffSessionRecord(
                session_id_hash=sha256_hex(sid_ghost),
                issuer=settings.issuer_url,
                subject=f"{prefix}ghost",
                user_id="USR-DOES-NOT-EXIST",
                csrf_token_hash=sha256_hex("c2"),
                access_token="at",
                refresh_token_hash=None,
                refresh_generation=1,
                created_at=now,
                last_seen_at=now,
                expires_at=now + 3600,
            )
        )
        req_ghost = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/orders",
                "headers": [(b"cookie", f"{settings.session_cookie_name}={sid_ghost}".encode())],
            }
        )
        with pytest.raises(HttpError) as ghost_exc:
            resolve_request_context(req_ghost, data_store, identity_verifier=verifier)
        assert ghost_exc.value.status_code == 403
        assert ghost_exc.value.code == "USER_NOT_PROVISIONED"
    finally:
        data_store.close()
        _cleanup_test_records(POSTGRES_TEST_DSN, prefix)
