from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

import pytest
from cryptography.fernet import Fernet

from app.auth import (
    BffSessionRecord,
    CsrfManager,
    FernetTokenCipher,
    OidcLoginState,
    PostgresExternalIdentityStore,
    PostgresSessionStore,
)
from app.auth.session_and_csrf import sha256_hex
from app.middleware.context import HttpError


class _SqliteRowCursorShim:
    def __init__(self, conn: sqlite3.Connection, row_factory: Any, lock: threading.Lock, queries_log: List[str]) -> None:
        self._conn = conn
        self._dict_rows = row_factory is not None
        self._lock = lock
        self._queries_log = queries_log
        self._cur: Optional[sqlite3.Cursor] = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._cur is not None:
            self._cur.close()

    def execute(self, sql: str, params: Any = ()) -> None:
        self._queries_log.append(sql)
        sqlite_sql = sql.replace("%s", "?")
        sqlite_sql = re.sub(r"\bFOR UPDATE\b", "", sqlite_sql, flags=re.IGNORECASE)
        sqlite_sql = sqlite_sql.replace("NOW()", "CURRENT_TIMESTAMP")
        self._cur = self._conn.execute(sqlite_sql, tuple(params))

    def fetchone(self) -> Any:
        if self._cur is None:
            return None
        row = self._cur.fetchone()
        if row is None:
            return None
        if self._dict_rows:
            return dict(row)
        return tuple(row)


class _IsolatedAuthDbConnection:
    """
    Isolated SQLite `:memory:` connection shim with attached `auth` schema
    for testing PostgresSessionStore & PostgresExternalIdentityStore SQL logic
    without touching Neon.
    """

    def __init__(self, sqlite_conn: sqlite3.Connection, lock: threading.Lock, queries_log: List[str]) -> None:
        self._conn = sqlite_conn
        self._lock = lock
        self._queries_log = queries_log

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    @contextmanager
    def transaction(self):
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._conn.execute("COMMIT")
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def cursor(self, row_factory: Any = None):
        return _SqliteRowCursorShim(self._conn, row_factory, self._lock, self._queries_log)

    def commit(self) -> None:
        if self._conn.in_transaction:
            self._conn.execute("COMMIT")


def _make_isolated_auth_db():
    raw = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    raw.row_factory = sqlite3.Row
    raw.execute("ATTACH DATABASE ':memory:' AS auth")
    raw.executescript(
        """
        CREATE TABLE auth.user_external_identities (
            issuer TEXT NOT NULL,
            subject TEXT NOT NULL,
            user_id TEXT NOT NULL,
            linked_by TEXT NOT NULL,
            linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (issuer, subject)
        );
        CREATE TABLE auth.oauth_login_states (
            state_hash TEXT PRIMARY KEY,
            nonce TEXT NOT NULL,
            code_verifier_enc TEXT NOT NULL,
            redirect_to TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL
        );
        CREATE TABLE auth.bff_sessions (
            session_id_hash TEXT PRIMARY KEY,
            issuer TEXT NOT NULL,
            subject TEXT NOT NULL,
            user_id TEXT NOT NULL,
            csrf_token_hash TEXT NOT NULL,
            access_token_enc TEXT NOT NULL,
            refresh_token_enc TEXT,
            refresh_token_hash TEXT,
            refresh_generation INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL,
            last_seen_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            revoked_at REAL
        );
        """
    )
    lock = threading.Lock()
    queries_log: List[str] = []
    return raw, lambda: _IsolatedAuthDbConnection(raw, lock, queries_log), queries_log


def test_fernet_token_cipher_requires_valid_key_and_detects_tampering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SESSION_ENCRYPTION_KEY", raising=False)
    with pytest.raises(ValueError):
        FernetTokenCipher()

    with pytest.raises(ValueError):
        FernetTokenCipher("not-a-valid-fernet-key")

    key = Fernet.generate_key().decode("utf-8")
    cipher = FernetTokenCipher(key)
    ct = cipher.encrypt("super-secret-refresh-token")
    assert ct != "super-secret-refresh-token"
    assert cipher.decrypt(ct) == "super-secret-refresh-token"

    tampered = ct[:-4] + ("A" if ct[-4] != "A" else "B") + ct[-3:]
    with pytest.raises(HttpError) as bad:
        cipher.decrypt(tampered)
    assert bad.value.status_code == 500
    assert bad.value.code == "TOKEN_DECRYPTION_FAILED"


def test_postgres_session_store_encryption_pkce_timeouts_rotation_and_revocation() -> None:
    raw_db, conn_factory, queries_log = _make_isolated_auth_db()
    key = Fernet.generate_key().decode("utf-8")
    cipher = FernetTokenCipher(key)
    clock_now = {"t": 1_800_000_000.0}

    store = PostgresSessionStore(cipher=cipher, conn_factory=conn_factory, clock=lambda: clock_now["t"])

    # 1. PKCE login state is encrypted at rest and consumed atomically once
    store.save_login_state(
        OidcLoginState(
            state_hash=sha256_hex("raw-state-1"),
            nonce="nonce-abc",
            code_verifier="plain-pkce-verifier",
            redirect_to="/app/dashboard",
            created_at=clock_now["t"],
            expires_at=clock_now["t"] + 300,
        )
    )
    stored_pkce = raw_db.execute("SELECT code_verifier_enc FROM auth.oauth_login_states").fetchone()
    assert stored_pkce["code_verifier_enc"] != "plain-pkce-verifier"

    consumed = store.consume_login_state("raw-state-1")
    assert consumed is not None and consumed.code_verifier == "plain-pkce-verifier"
    assert store.consume_login_state("raw-state-1") is None

    # 2. Create session -> tokens encrypted at rest
    raw_sid = "pg-sid-1"
    csrf_1 = CsrfManager.generate_token()
    store.create_session(
        BffSessionRecord(
            session_id_hash=sha256_hex(raw_sid),
            issuer="https://idp.example.com",
            subject="ext-sub-42",
            user_id="USR-006",
            csrf_token_hash=CsrfManager.hash_token(csrf_1),
            access_token="secret-access-1",
            refresh_token_hash=sha256_hex("secret-refresh-1"),
            refresh_generation=1,
            created_at=clock_now["t"],
            last_seen_at=clock_now["t"],
            expires_at=clock_now["t"] + 28800,
        ),
        raw_refresh_token="secret-refresh-1",
    )
    row_raw = raw_db.execute("SELECT access_token_enc, refresh_token_enc FROM auth.bff_sessions").fetchone()
    assert row_raw["access_token_enc"] != "secret-access-1"
    assert row_raw["refresh_token_enc"] != "secret-refresh-1"

    active = store.get_active_session(raw_sid, idle_timeout_seconds=1800)
    assert active is not None and active.access_token == "secret-access-1"

    # 3. Refresh rotation uses FOR UPDATE and rotates CSRF + generation
    csrf_2 = CsrfManager.generate_token()
    rotated = store.rotate_refresh_token(
        sha256_hex(raw_sid),
        presented_refresh_token="secret-refresh-1",
        new_access_token="secret-access-2",
        new_refresh_token="secret-refresh-2",
        new_csrf_token=csrf_2,
    )
    assert rotated.refresh_generation == 2
    assert rotated.csrf_token_hash == CsrfManager.hash_token(csrf_2)
    assert any("FOR UPDATE" in q for q in queries_log)

    # 4. Replay of old refresh token revokes the entire session family
    with pytest.raises(HttpError) as replay_exc:
        store.rotate_refresh_token(
            sha256_hex(raw_sid),
            presented_refresh_token="secret-refresh-1",
            new_access_token="secret-access-3",
            new_refresh_token="secret-refresh-3",
            new_csrf_token="csrf-3",
        )
    assert replay_exc.value.code == "REFRESH_TOKEN_REPLAY_DETECTED"
    assert store.get_active_session(raw_sid, idle_timeout_seconds=1800) is None

    # 5. Idle timeout (30 min) and explicit logout revocation
    store.create_session(
        BffSessionRecord(
            session_id_hash=sha256_hex("pg-sid-2"),
            issuer="https://idp.example.com",
            subject="ext-sub-42",
            user_id="USR-006",
            csrf_token_hash=sha256_hex("c2"),
            access_token="at-2",
            refresh_token_hash=None,
            refresh_generation=1,
            created_at=clock_now["t"],
            last_seen_at=clock_now["t"],
            expires_at=clock_now["t"] + 28800,
        )
    )
    clock_now["t"] += 1801
    assert store.get_active_session("pg-sid-2", idle_timeout_seconds=1800) is None

    store.create_session(
        BffSessionRecord(
            session_id_hash=sha256_hex("pg-sid-3"),
            issuer="https://idp.example.com",
            subject="ext-sub-42",
            user_id="USR-006",
            csrf_token_hash=sha256_hex("c3"),
            access_token="at-3",
            refresh_token_hash=None,
            refresh_generation=1,
            created_at=clock_now["t"],
            last_seen_at=clock_now["t"],
            expires_at=clock_now["t"] + 28800,
        )
    )
    store.revoke_session("pg-sid-3")
    assert store.get_active_session("pg-sid-3", idle_timeout_seconds=1800) is None
    raw_db.close()


def test_postgres_external_identity_store_uses_issuer_subject_only() -> None:
    raw_db, conn_factory, _ = _make_isolated_auth_db()
    ext_store = PostgresExternalIdentityStore(conn_factory=conn_factory)
    ext_store.link("https://idp.example.com", "sub-123", "USR-006", "USR-001")

    assert ext_store.resolve_user_id("https://idp.example.com", "sub-123") == "USR-006"
    assert ext_store.resolve_user_id("https://other-idp.example.com", "sub-123") is None
    assert ext_store.resolve_user_id("https://idp.example.com", "sub-999") is None
    raw_db.close()
