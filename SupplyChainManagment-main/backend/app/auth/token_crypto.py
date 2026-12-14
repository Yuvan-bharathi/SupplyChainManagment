from __future__ import annotations

import os
from typing import Optional, Protocol

from cryptography.fernet import Fernet, InvalidToken

from app.middleware.context import HttpError


class TokenCipher(Protocol):
    def encrypt(self, plaintext: str) -> str: ...
    def decrypt(self, ciphertext: str) -> str: ...


class FernetTokenCipher:
    """
    Authenticated symmetric encryption (AES-128-CBC + HMAC-SHA256 via Fernet)
    for server-side OIDC tokens and PKCE verifiers at rest.
    """

    def __init__(self, encryption_key: Optional[str] = None) -> None:
        raw_key = (encryption_key if encryption_key is not None else os.environ.get("SESSION_ENCRYPTION_KEY", "")).strip()
        if not raw_key:
            raise ValueError("SESSION_ENCRYPTION_KEY must be configured; no hardcoded default key is permitted.")
        try:
            self._fernet = Fernet(raw_key.encode("utf-8"))
        except Exception as exc:
            raise ValueError("SESSION_ENCRYPTION_KEY must be a valid URL-safe base64-encoded 32-byte Fernet key.") from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise HttpError(500, "TOKEN_DECRYPTION_FAILED", "Stored session token could not be decrypted.") from exc
