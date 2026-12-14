from __future__ import annotations

import hmac
import threading
import time
from typing import Any, Callable, Optional

import psycopg
from psycopg.rows import dict_row

from app.auth.session_and_csrf import BffSessionRecord, OidcLoginState, sha256_hex
from app.auth.token_crypto import TokenCipher
from app.middleware.context import HttpError


ConnFactory = Callable[[], Any]


class _ThreadLocalConnProxy:
    """Keeps a persistent psycopg connection per thread without closing on context exit."""

    def __init__(self, get_conn: Callable[[], psycopg.Connection[Any]]) -> None:
        self._get_conn = get_conn
        self._conn: Optional[psycopg.Connection[Any]] = None

    def __enter__(self) -> psycopg.Connection[Any]:
        self._conn = self._get_conn()
        return self._conn

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if self._conn is not None and not self._conn.closed:
            if exc_type is not None:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
            elif self._conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                try:
                    self._conn.commit()
                except Exception:
                    pass
        return False


def _make_psycopg_factory(dsn: str) -> ConnFactory:
    tls = threading.local()

    def _get_conn() -> psycopg.Connection[Any]:
        conn: Optional[psycopg.Connection[Any]] = getattr(tls, "conn", None)
        if conn is None or conn.closed:
            conn = psycopg.connect(dsn, autocommit=False, connect_timeout=30)
            tls.conn = conn
        return conn

    def _factory() -> _ThreadLocalConnProxy:
        return _ThreadLocalConnProxy(_get_conn)

    return _factory


class PostgresExternalIdentityStore:
    """
    Reads/writes administrator-provisioned (issuer, subject) -> user_id mappings
    from Neon PostgreSQL `auth.user_external_identities`.
    Never performs automatic email-based account linking.
    """

    def __init__(
        self,
        *,
        dsn: Optional[str] = None,
        conn_factory: Optional[ConnFactory] = None,
    ) -> None:
        if conn_factory is not None:
            self._conn_factory = conn_factory
        elif dsn:
            self._conn_factory = _make_psycopg_factory(dsn)
        else:
            raise ValueError("Either dsn or conn_factory must be provided.")

    def link(self, issuer: str, subject: str, user_id: str, linked_by: str) -> None:
        with self._conn_factory() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO auth.user_external_identities (issuer, subject, user_id, linked_by)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (issuer, subject) DO UPDATE
                        SET user_id = EXCLUDED.user_id, linked_by = EXCLUDED.linked_by, linked_at = NOW();
                        """,
                        (issuer.strip(), subject.strip(), user_id.strip(), linked_by.strip()),
                    )

    def resolve_user_id(self, issuer: str, subject: str) -> Optional[str]:
        with self._conn_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT user_id
                    FROM auth.user_external_identities
                    WHERE issuer = %s AND subject = %s;
                    """,
                    (issuer.strip(), subject.strip()),
                )
                row = cur.fetchone()
            conn.commit()
        return str(row[0]) if row and row[0] else None


class PostgresSessionStore:
    """
    Neon PostgreSQL (`auth` schema) implementation of SessionStore.
    Encrypts PKCE code_verifier, access_token, and refresh_token via TokenCipher.
    Uses SELECT ... FOR UPDATE for concurrent refresh serialization and replay detection.
    """

    def __init__(
        self,
        *,
        cipher: TokenCipher,
        dsn: Optional[str] = None,
        conn_factory: Optional[ConnFactory] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._cipher = cipher
        self._clock = clock
        if conn_factory is not None:
            self._conn_factory = conn_factory
        elif dsn:
            self._conn_factory = _make_psycopg_factory(dsn)
        else:
            raise ValueError("Either dsn or conn_factory must be provided.")

    def save_login_state(self, record: OidcLoginState) -> None:
        enc_verifier = self._cipher.encrypt(record.code_verifier)
        with self._conn_factory() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO auth.oauth_login_states
                            (state_hash, nonce, code_verifier_enc, redirect_to, created_at, expires_at)
                        VALUES (%s, %s, %s, %s, %s, %s);
                        """,
                        (
                            record.state_hash,
                            record.nonce,
                            enc_verifier,
                            record.redirect_to,
                            record.created_at,
                            record.expires_at,
                        ),
                    )

    def consume_login_state(self, raw_state: str, now: Optional[float] = None) -> Optional[OidcLoginState]:
        if not raw_state:
            return None
        ts = now if now is not None else self._clock()
        state_hash = sha256_hex(raw_state)
        with self._conn_factory() as conn:
            with conn.transaction():
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        """
                        DELETE FROM auth.oauth_login_states
                        WHERE state_hash = %s
                        RETURNING state_hash, nonce, code_verifier_enc, redirect_to, created_at, expires_at;
                        """,
                        (state_hash,),
                    )
                    row = cur.fetchone()
        if not row or float(row["expires_at"]) <= ts:
            return None
        return OidcLoginState(
            state_hash=str(row["state_hash"]),
            nonce=str(row["nonce"]),
            code_verifier=self._cipher.decrypt(str(row["code_verifier_enc"])),
            redirect_to=str(row["redirect_to"]),
            created_at=float(row["created_at"]),
            expires_at=float(row["expires_at"]),
        )

    def create_session(self, record: BffSessionRecord, *, raw_refresh_token: Optional[str] = None) -> None:
        enc_access = self._cipher.encrypt(record.access_token)
        enc_refresh = self._cipher.encrypt(raw_refresh_token) if raw_refresh_token else None
        with self._conn_factory() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO auth.bff_sessions (
                            session_id_hash, issuer, subject, user_id, csrf_token_hash,
                            access_token_enc, refresh_token_enc, refresh_token_hash,
                            refresh_generation, created_at, last_seen_at, expires_at, revoked_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
                        """,
                        (
                            record.session_id_hash,
                            record.issuer,
                            record.subject,
                            record.user_id,
                            record.csrf_token_hash,
                            enc_access,
                            enc_refresh,
                            record.refresh_token_hash,
                            record.refresh_generation,
                            record.created_at,
                            record.last_seen_at,
                            record.expires_at,
                            record.revoked_at,
                        ),
                    )

    def get_active_session(
        self,
        raw_session_id: str,
        *,
        idle_timeout_seconds: int,
        now: Optional[float] = None,
    ) -> Optional[BffSessionRecord]:
        if not raw_session_id:
            return None
        ts = now if now is not None else self._clock()
        key = sha256_hex(raw_session_id)
        with self._conn_factory() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT session_id_hash, issuer, subject, user_id, csrf_token_hash,
                           access_token_enc, refresh_token_hash, refresh_generation,
                           created_at, last_seen_at, expires_at, revoked_at
                    FROM auth.bff_sessions
                    WHERE session_id_hash = %s;
                    """,
                    (key,),
                )
                row = cur.fetchone()
            conn.commit()
        if not row:
            return None
        if row["revoked_at"] is not None:
            return None
        if ts >= float(row["expires_at"]):
            return None
        if (ts - float(row["last_seen_at"])) > idle_timeout_seconds:
            return None
        return BffSessionRecord(
            session_id_hash=str(row["session_id_hash"]),
            issuer=str(row["issuer"]),
            subject=str(row["subject"]),
            user_id=str(row["user_id"]),
            csrf_token_hash=str(row["csrf_token_hash"]),
            access_token=self._cipher.decrypt(str(row["access_token_enc"])),
            refresh_token_hash=str(row["refresh_token_hash"]) if row["refresh_token_hash"] else None,
            refresh_generation=int(row["refresh_generation"]),
            created_at=float(row["created_at"]),
            last_seen_at=float(row["last_seen_at"]),
            expires_at=float(row["expires_at"]),
            revoked_at=None,
        )

    def touch_session(self, session_id_hash: str, now: Optional[float] = None) -> None:
        ts = now if now is not None else self._clock()
        with self._conn_factory() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE auth.bff_sessions
                        SET last_seen_at = %s
                        WHERE session_id_hash = %s AND revoked_at IS NULL;
                        """,
                        (ts, session_id_hash),
                    )

    def rotate_refresh_token(
        self,
        session_id_hash: str,
        *,
        presented_refresh_token: str,
        new_access_token: str,
        new_refresh_token: str,
        new_csrf_token: str,
        now: Optional[float] = None,
    ) -> BffSessionRecord:
        ts = now if now is not None else self._clock()
        presented_hash = sha256_hex(presented_refresh_token)
        new_refresh_hash = sha256_hex(new_refresh_token)
        new_csrf_hash = sha256_hex(new_csrf_token)
        enc_access = self._cipher.encrypt(new_access_token)
        enc_refresh = self._cipher.encrypt(new_refresh_token)

        replay_detected = False
        with self._conn_factory() as conn:
            with conn.transaction():
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        """
                        SELECT session_id_hash, issuer, subject, user_id, csrf_token_hash,
                               refresh_token_hash, refresh_generation, created_at,
                               last_seen_at, expires_at, revoked_at
                        FROM auth.bff_sessions
                        WHERE session_id_hash = %s
                        FOR UPDATE;
                        """,
                        (session_id_hash,),
                    )
                    row = cur.fetchone()
                    if not row or row["revoked_at"] is not None or ts >= float(row["expires_at"]):
                        raise HttpError(401, "SESSION_REVOKED", "Session is invalid or revoked.")

                    current_hash = row["refresh_token_hash"]
                    if not current_hash or not hmac.compare_digest(str(current_hash), presented_hash):
                        cur.execute(
                            """
                            UPDATE auth.bff_sessions
                            SET revoked_at = %s
                            WHERE session_id_hash = %s AND revoked_at IS NULL;
                            """,
                            (ts, session_id_hash),
                        )
                        replay_detected = True
                    else:
                        next_gen = int(row["refresh_generation"]) + 1
                        cur.execute(
                            """
                            UPDATE auth.bff_sessions
                            SET access_token_enc = %s,
                                refresh_token_enc = %s,
                                refresh_token_hash = %s,
                                csrf_token_hash = %s,
                                refresh_generation = %s,
                                last_seen_at = %s
                            WHERE session_id_hash = %s;
                            """,
                            (
                                enc_access,
                                enc_refresh,
                                new_refresh_hash,
                                new_csrf_hash,
                                next_gen,
                                ts,
                                session_id_hash,
                            ),
                        )

        if replay_detected:
            raise HttpError(
                401,
                "REFRESH_TOKEN_REPLAY_DETECTED",
                "Refresh token replay detected; session revoked.",
            )

        return BffSessionRecord(
            session_id_hash=str(row["session_id_hash"]),
            issuer=str(row["issuer"]),
            subject=str(row["subject"]),
            user_id=str(row["user_id"]),
            csrf_token_hash=new_csrf_hash,
            access_token=new_access_token,
            refresh_token_hash=new_refresh_hash,
            refresh_generation=next_gen,
            created_at=float(row["created_at"]),
            last_seen_at=ts,
            expires_at=float(row["expires_at"]),
            revoked_at=None,
        )

    def revoke_session(
        self,
        raw_session_id_or_hash: str,
        *,
        is_hash: bool = False,
        now: Optional[float] = None,
    ) -> None:
        ts = now if now is not None else self._clock()
        key = raw_session_id_or_hash if is_hash else sha256_hex(raw_session_id_or_hash)
        with self._conn_factory() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE auth.bff_sessions
                        SET revoked_at = %s
                        WHERE session_id_hash = %s AND revoked_at IS NULL;
                        """,
                        (ts, key),
                    )
