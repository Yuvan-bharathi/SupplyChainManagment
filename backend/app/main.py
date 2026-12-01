from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Request

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.data.data_store import RelationalDataStore
from app.middleware.context import HttpError, IdentityVerifier
from app.routers.mutation_routes import router as mutation_router
from app.routers.read_routes import router as read_router
from app.services.platform_service import PlatformService


def create_app(
    store: Optional[RelationalDataStore] = None,
    identity_verifier: Optional[IdentityVerifier] = None,
) -> FastAPI:
    owns_store = store is None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        active_store = store if store is not None else RelationalDataStore()
        if owns_store or not active_store.table_meta:
            active_store.load_all()
        app.state.store = active_store
        app.state.service = PlatformService(active_store)
        app.state.identity_verifier = identity_verifier
        yield
        if owns_store:
            active_store.close()

    app = FastAPI(
        title="Supply Chain Management API (Python/FastAPI)",
        version="1.2.1",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-Tenant-Id",
            "X-Plant-Id",
            "X-Dev-User-Id",
            "X-Dev-Role",
            "Idempotency-Key",
        ],
    )

    @app.exception_handler(HttpError)
    async def handle_http_error(_request: Request, exc: HttpError) -> JSONResponse:
        error_payload: Dict[str, Any] = {
            "code": exc.code,
            "message": exc.message,
        }
        if exc.details is not None:
            error_payload["details"] = exc.details
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "error": error_payload,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "ok": False,
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Invalid request parameters.",
                    "details": exc.errors(),
                },
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_starlette_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            return JSONResponse(
                status_code=404,
                content={
                    "ok": False,
                    "error": {
                        "code": "ENDPOINT_NOT_FOUND",
                        "message": f"No API route matches {request.method} {request.url.path}",
                    },
                },
            )
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "error": {
                    "code": "HTTP_ERROR",
                    "message": str(exc.detail),
                },
            },
        )

    app.include_router(read_router)
    app.include_router(mutation_router)
    return app


app = create_app()
