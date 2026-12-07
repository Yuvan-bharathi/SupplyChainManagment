"""Stable error codes, the standard response envelope, and FastAPI exception handlers.

Every JSON response of the v1 agent API has the shape::

    {"data": <payload | null>, "error": null | {"code", "message", "details"}, "meta": {...}}

UI clients branch on ``error.code`` (a stable, documented enum), never on ``message`` text.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.logging_setup import correlation_id_ctx, setup_logger

logger = setup_logger("api_errors")


class ErrorCode(StrEnum):
    """Stable machine-readable error codes. Adding codes is non-breaking; renaming is breaking."""

    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    APPROVAL_LIMIT_EXCEEDED = "APPROVAL_LIMIT_EXCEEDED"
    CONFLICT = "CONFLICT"
    PROPOSAL_STALE = "PROPOSAL_STALE"
    PROPOSAL_EXPIRED = "PROPOSAL_EXPIRED"
    INVALID_STATE = "INVALID_STATE"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    UNMAPPED_PRODUCT = "UNMAPPED_PRODUCT"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


_STATUS_FOR_CODE: dict[ErrorCode, int] = {
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.APPROVAL_LIMIT_EXCEEDED: 403,
    ErrorCode.CONFLICT: 409,
    ErrorCode.PROPOSAL_STALE: 409,
    ErrorCode.PROPOSAL_EXPIRED: 409,
    ErrorCode.INVALID_STATE: 409,
    ErrorCode.IDEMPOTENCY_KEY_REUSED: 422,
    ErrorCode.UNMAPPED_PRODUCT: 422,
    ErrorCode.LLM_UNAVAILABLE: 503,
    ErrorCode.DEPENDENCY_UNAVAILABLE: 503,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INTERNAL_ERROR: 500,
}


class AppError(Exception):
    """Domain error carrying a stable code; converted to the envelope by the global handler."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.status_code = status_code or _STATUS_FOR_CODE.get(code, 500)


def _meta(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    meta: dict[str, Any] = {"request_id": correlation_id_ctx.get()}
    if extra:
        meta.update(extra)
    return meta


def envelope(data: Any = None, *, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Wrap a successful payload in the standard envelope."""
    return {"data": data, "error": None, "meta": _meta(meta)}


def error_body(code: ErrorCode | str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "data": None,
        "error": {"code": str(code), "message": message, "details": details or {}},
        "meta": _meta(),
    }


def classify_legacy_value_error(exc: ValueError) -> ErrorCode:
    """Map ValueErrors raised by the existing service layer to stable error codes."""
    msg = str(exc).lower()
    if (
        "not found" in msg
        or "no proposal" in msg
        or "does not exist" in msg
        or re.search(r"\bno\b[^.]*\bfound\b", msg)
    ):
        return ErrorCode.NOT_FOUND
    if "expired" in msg:
        return ErrorCode.PROPOSAL_EXPIRED
    if "stale" in msg:
        return ErrorCode.PROPOSAL_STALE
    if "unmapped" in msg:
        return ErrorCode.UNMAPPED_PRODUCT
    if "already" in msg or "status" in msg or "state" in msg:
        return ErrorCode.INVALID_STATE
    if "domo" in msg and ("token" in msg or "llm" in msg):
        return ErrorCode.LLM_UNAVAILABLE
    return ErrorCode.VALIDATION_ERROR


def install_exception_handlers(app: FastAPI) -> None:
    """Register handlers so every error leaves the API in the standard envelope."""

    @app.exception_handler(AppError)
    async def _app_error(_req: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation(_req: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=error_body(ErrorCode.VALIDATION_ERROR, "Request validation failed.", {"errors": errors}),
        )

    @app.exception_handler(HTTPException)
    async def _http(_req: Request, exc: HTTPException) -> JSONResponse:
        code = {
            401: ErrorCode.UNAUTHENTICATED,
            403: ErrorCode.FORBIDDEN,
            404: ErrorCode.NOT_FOUND,
            409: ErrorCode.CONFLICT,
            422: ErrorCode.VALIDATION_ERROR,
            429: ErrorCode.RATE_LIMITED,
        }.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
        detail = exc.detail
        details = detail if isinstance(detail, dict) else {}
        message = detail if isinstance(detail, str) else str(details.get("message") or code)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(code, message, details),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def _unhandled(_req: Request, exc: Exception) -> JSONResponse:
        # Never leak internals (SQL, stack traces, DSNs) to clients; the request_id links to the logs.
        logger.exception(f"Unhandled API error: {type(exc).__name__}")
        return JSONResponse(
            status_code=500,
            content=error_body(ErrorCode.INTERNAL_ERROR, "An internal error occurred. Quote meta.request_id to support."),
        )
