from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Dict, Optional

import httpx
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from app.middleware.context import HttpError


JwksFetcher = Callable[[str], Dict[str, Any]]


def _default_jwks_fetcher(jwks_uri: str) -> Dict[str, Any]:
    resp = httpx.get(jwks_uri, timeout=10.0)
    resp.raise_for_status()
    return resp.json()


class JwksKeyResolver:
    """
    Thread-safe JWKS cache with TTL expiry and bounded refresh on unknown kid.
    """

    def __init__(
        self,
        jwks_uri: str,
        *,
        cache_ttl_seconds: int = 3600,
        refresh_cooldown_seconds: int = 30,
        fetcher: Optional[JwksFetcher] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.jwks_uri = jwks_uri
        self.cache_ttl_seconds = cache_ttl_seconds
        self.refresh_cooldown_seconds = refresh_cooldown_seconds
        self._fetcher = fetcher or _default_jwks_fetcher
        self._clock = clock
        self._lock = threading.Lock()
        self._keys_by_kid: Dict[str, Any] = {}
        self._fetched_at: float = 0.0
        self._last_miss_refresh_at: float = 0.0

    @staticmethod
    def _jwk_to_public_key(jwk: Dict[str, Any]) -> Any:
        kty = str(jwk.get("kty") or "").upper()
        jwk_json = json.dumps(jwk)
        if kty == "RSA":
            return RSAAlgorithm.from_jwk(jwk_json)
        if kty == "EC":
            return ECAlgorithm.from_jwk(jwk_json)
        raise HttpError(401, "UNSUPPORTED_JWK_KEY_TYPE", f"Unsupported JWK kty: {kty or 'UNKNOWN'}")

    def _refresh_locked(self) -> None:
        if not self.jwks_uri:
            raise HttpError(401, "JWKS_NOT_CONFIGURED", "JWKS URI is not configured.")
        payload = self._fetcher(self.jwks_uri)
        keys = payload.get("keys") if isinstance(payload, dict) else None
        if not isinstance(keys, list):
            raise HttpError(401, "INVALID_JWKS", "JWKS response does not contain a keys list.")
        parsed: Dict[str, Any] = {}
        for jwk in keys:
            if not isinstance(jwk, dict):
                continue
            kid = str(jwk.get("kid") or "").strip()
            if not kid:
                continue
            use = str(jwk.get("use") or "sig")
            if use != "sig":
                continue
            parsed[kid] = self._jwk_to_public_key(jwk)
        self._keys_by_kid = parsed
        self._fetched_at = self._clock()

    def get_signing_key(self, kid: str) -> Any:
        if not kid or not kid.strip():
            raise HttpError(401, "MISSING_KEY_ID", "JWT header must include a key id (kid).")
        now = self._clock()
        with self._lock:
            is_expired = (now - self._fetched_at) >= self.cache_ttl_seconds
            if not self._keys_by_kid or is_expired:
                self._refresh_locked()

            key = self._keys_by_kid.get(kid)
            if key is not None:
                return key

            # Bounded refresh on kid miss for signing-key rotation
            if (now - self._last_miss_refresh_at) >= self.refresh_cooldown_seconds:
                self._last_miss_refresh_at = now
                self._refresh_locked()
                key = self._keys_by_kid.get(kid)
                if key is not None:
                    return key

        raise HttpError(401, "UNKNOWN_KEY_ID", f'Signing key "{kid}" was not found in JWKS.')
