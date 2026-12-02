from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import hmac
import secrets
import threading
import time
from typing import Callable, Dict, Optional, Protocol

from app.middleware.context import HttpError


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class OidcLoginState:
    state_hash: str
    nonce: str
    code_verifier: str
    redirect_to: str
    created_at: float
    expires_at: float


@dataclass(frozen=True)
class BffSessionRecord:
    session_id_hash: str
    issuer: str
    subject: str
    user_id: str
    csrf_token_hash: str
    access_token: str
    refresh_token_hash: Optional[str]
    refresh_generation: int
    created_at: float
    last_seen_at: float
    expires_at: float
    revoked_at: Optional[float] = None


class CsrfManager:
    """
    Synchronizer / hashed-token CSRF protection bound to the server-side BFF session.
    """

    MUTATING_METHODS = {"POST", "PATCH", "PUT", "DELETE"}

    @staticmethod
    def generate_token() -> str:
        return secrets.token_urlsafe(32)

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return sha256_hex(raw_token)

    @staticmethod
    def verify_header(expected_csrf_hash: str, header_value: Optional[str]) -> None:
        if not header_value or not header_value.strip():
            raise HttpError(403, "CSRF_VALIDATION_FAILED", "Missing X-CSRF-Token header.")
        presented_hash = sha256_hex(header_value.strip())
        if not hmac.compare_digest(expected_csrf_hash, presented_hash):
            raise HttpError(403, "CSRF_VALIDATION_FAILED", "Invalid X-CSRF-Token header.")


class SessionStore(Protocol):
    def save_login_state(self, record: OidcLoginState) -> None: ...
    def consume_login_state(self, raw_state: str, now: Optional[float] = None) -> Optional[OidcLoginState]: ...
    def create_session(self, record: BffSessionRecord) -> None: ...
    def get_active_session(
        self,
        raw_session_id: str,
        *,
        idle_timeout_seconds: int,
        now: Optional[float] = None,
    ) -> Optional[BffSessionRecord]: ...
    def touch_session(self, session_id_hash: str, now: Optional[float] = None) -> None: ...
    def rotate_refresh_token(
        self,
        session_id_hash: str,
        *,
        presented_refresh_token: str,
        new_access_token: str,
        new_refresh_token: str,
        new_csrf_token: str,
        now: Optional[float] = None,
    ) -> BffSessionRecord: ...
    def revoke_session(self, raw_session_id_or_hash: str, *, is_hash: bool = False, now: Optional[float] = None) -> None: ...


class InMemorySessionStore:
    """
    Thread-safe in-memory SessionStore for Phase 2B.1 unit and security tests.
    Phase 2B.2 replaces this with a Neon PostgreSQL `auth` schema implementation.
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._login_states: Dict[str, OidcLoginState] = {}
        self._sessions: Dict[str, BffSessionRecord] = {}

    def save_login_state(self, record: OidcLoginState) -> None:
        with self._lock:
            self._login_states[record.state_hash] = record

    def consume_login_state(self, raw_state: str, now: Optional[float] = None) -> Optional[OidcLoginState]:
        if not raw_state:
            return None
        ts = now if now is not None else self._clock()
        key = sha256_hex(raw_state)
        with self._lock:
            rec = self._login_states.pop(key, None)
        if rec is None or rec.expires_at <= ts:
            return None
        return rec

    def create_session(self, record: BffSessionRecord) -> None:
        with self._lock:
            self._sessions[record.session_id_hash] = record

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
        with self._lock:
            rec = self._sessions.get(key)
            if rec is None:
                return None
            if rec.revoked_at is not None:
                return None
            if ts >= rec.expires_at:
                return None
            if (ts - rec.last_seen_at) > idle_timeout_seconds:
                return None
            return rec

    def touch_session(self, session_id_hash: str, now: Optional[float] = None) -> None:
        ts = now if now is not None else self._clock()
        with self._lock:
            rec = self._sessions.get(session_id_hash)
            if rec is not None and rec.revoked_at is None:
                self._sessions[session_id_hash] = replace(rec, last_seen_at=ts)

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
        with self._lock:
            rec = self._sessions.get(session_id_hash)
            if rec is None or rec.revoked_at is not None or ts >= rec.expires_at:
                raise HttpError(401, "SESSION_REVOKED", "Session is invalid or revoked.")
            if not rec.refresh_token_hash or not hmac.compare_digest(rec.refresh_token_hash, presented_hash):
                # Replay detected: revoke the entire session family immediately.
                self._sessions[session_id_hash] = replace(rec, revoked_at=ts)
                raise HttpError(401, "REFRESH_TOKEN_REPLAY_DETECTED", "Refresh token replay detected; session revoked.")
            updated = replace(
                rec,
                access_token=new_access_token,
                refresh_token_hash=sha256_hex(new_refresh_token),
                csrf_token_hash=sha256_hex(new_csrf_token),
                refresh_generation=rec.refresh_generation + 1,
                last_seen_at=ts,
            )
            self._sessions[session_id_hash] = updated
            return updated

    def revoke_session(
        self,
        raw_session_id_or_hash: str,
        *,
        is_hash: bool = False,
        now: Optional[float] = None,
    ) -> None:
        ts = now if now is not None else self._clock()
        key = raw_session_id_or_hash if is_hash else sha256_hex(raw_session_id_or_hash)
        with self._lock:
            rec = self._sessions.get(key)
            if rec is not None and rec.revoked_at is None:
                self._sessions[key] = replace(rec, revoked_at=ts)
