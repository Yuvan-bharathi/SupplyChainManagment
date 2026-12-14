from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Request

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth.auth0_client import Auth0IdentityVerifier, is_auth0_configured
from app.auth.postgres_stores import PostgresExternalIdentityStore
from app.cache import TenantTTLCache
from app.data.data_store import RelationalDataStore
from app.messaging import InMemoryMessagePublisher
from app.middleware.context import HttpError, IdentityVerifier
from app.routers.agent_live_routes import router as agent_live_router
from app.routers.auth_routes import router as auth_router
from app.routers.mutation_routes import router as mutation_router
from app.routers.po_intake_routes import router as po_intake_router
from app.routers.read_routes import router as read_router
from app.services.inprocess_agent import load_inprocess_agent
from app.services.platform_service import PlatformService
from app.services.po_intake_service import PoIntakeService
from app.storage import LocalFilesystemDocumentStorage


def create_app(
    store: Optional[RelationalDataStore] = None,
    identity_verifier: Optional[IdentityVerifier] = None,
) -> FastAPI:
    owns_store = store is None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        active_verifier = identity_verifier
        is_prod = (
            os.environ.get("NODE_ENV") == "production"
            or os.environ.get("APP_ENV") == "production"
            or os.environ.get("SCM_ENV") == "production"
        )
        database_url = os.environ.get("DATABASE_URL", "").strip()
        db_backend = os.environ.get("DB_BACKEND", "").strip().lower()
        local_qa_mode = os.environ.get("LOCAL_QA_MODE", "").strip().lower() in {"1", "true", "yes"}
        if is_prod and db_backend == "sqlite":
            raise RuntimeError("DB_BACKEND=sqlite is forbidden when running in production.")
        if local_qa_mode and db_backend != "sqlite":
            raise RuntimeError("LOCAL_QA_MODE requires DB_BACKEND=sqlite to prevent accidental cloud database connections.")
        if owns_store and is_prod:
            if not database_url:
                raise RuntimeError("DATABASE_URL is required when running in production.")
            if active_verifier is None and not is_auth0_configured():
                raise RuntimeError("Auth0 configuration is required when running in production.")

        active_store = store if store is not None else RelationalDataStore()
        if owns_store or not active_store.table_meta:
            active_store.load_all()
        app.state.store = active_store
        cache_max = int(os.environ.get("CACHE_MAX_ENTRIES", "512"))
        cache_ttl = float(os.environ.get("CACHE_TTL_SECONDS", "30"))
        app.state.cache = TenantTTLCache(max_entries=cache_max, default_ttl_seconds=cache_ttl)
        app.state.service = PlatformService(active_store, cache=app.state.cache)
        doc_storage_dir = os.environ.get("LOCAL_DOCUMENT_STORAGE_DIR", "").strip() or str(
            Path(__file__).resolve().parents[1] / "data" / "po_documents"
        )
        app.state.document_storage = LocalFilesystemDocumentStorage(doc_storage_dir)
        po_db_path = os.environ.get("PO_INTAKE_DB_PATH", "").strip() or str(
            Path(doc_storage_dir) / "po_intake_state.sqlite"
        )
        app.state.po_intake_service = PoIntakeService(
            storage=app.state.document_storage,
            publisher=InMemoryMessagePublisher(),
            db_path=po_db_path,
        )
        external_store: Optional[PostgresExternalIdentityStore] = None
        if database_url and db_backend != "sqlite":
            external_store = PostgresExternalIdentityStore(dsn=database_url)
            app.state.external_identity_store = external_store
            if active_verifier is None and is_auth0_configured():
                active_verifier = Auth0IdentityVerifier(external_store, active_store)
        app.state.identity_verifier = active_verifier
        try:
            poll_seconds = float(os.environ.get("PO_OUTBOX_POLL_SECONDS", "5.0"))
        except ValueError:
            poll_seconds = 5.0
        outbox_stop = asyncio.Event()

        async def _po_outbox_recovery_loop() -> None:
            while not outbox_stop.is_set():
                try:
                    await asyncio.to_thread(
                        app.state.po_intake_service.process_pending_outbox,
                        worker_id="bg-outbox-worker",
                        max_jobs=1,
                        max_concurrency=1,
                    )
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(outbox_stop.wait(), timeout=poll_seconds)
                except asyncio.TimeoutError:
                    continue

        async with AsyncExitStack() as stack:
            if getattr(app.state, "agent_transport", None) is None and (
                owns_store or os.environ.get("AGENT_INPROCESS", "").strip().lower() in {"1", "true", "yes"}
            ):
                loaded_agent = load_inprocess_agent(local_qa_mode)
                if loaded_agent is not None:
                    agent_app, agent_transport = loaded_agent
                    app.state.agent_app = agent_app
                    app.state.agent_transport = agent_transport
                    await stack.enter_async_context(agent_app.router.lifespan_context(agent_app))

            outbox_task: Optional[asyncio.Task[None]] = None
            if poll_seconds > 0:
                outbox_task = asyncio.create_task(_po_outbox_recovery_loop())
            try:
                yield
            finally:
                outbox_stop.set()
                if outbox_task is not None:
                    outbox_task.cancel()
                    try:
                        await outbox_task
                    except asyncio.CancelledError:
                        pass
                if external_store is not None and hasattr(external_store, "close"):
                    external_store.close()
                if owns_store:
                    active_store.close()

    app = FastAPI(
        title="Supply Chain Management API (Python/FastAPI)",
        version="1.2.1",
        lifespan=lifespan,
    )

    is_prod_env = (
        os.environ.get("NODE_ENV") == "production"
        or os.environ.get("APP_ENV") == "production"
        or os.environ.get("SCM_ENV") == "production"
    )
    allowed_origins: List[str] = (
        []
        if is_prod_env
        else [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
    )
    frontend_url = os.environ.get("FRONTEND_APP_URL", "").strip().rstrip("/")
    if frontend_url and frontend_url not in allowed_origins:
        allowed_origins.append(frontend_url)
    app_base_url = os.environ.get("APP_BASE_URL", "").strip().rstrip("/")
    if app_base_url and app_base_url not in allowed_origins:
        allowed_origins.append(app_base_url)

    allow_headers = [
        "Content-Type",
        "Authorization",
        "X-Tenant-Id",
        "X-Plant-Id",
        "Idempotency-Key",
    ]
    if not is_prod_env:
        allow_headers.extend(["X-Dev-User-Id", "X-Dev-Role"])

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=allow_headers,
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

    @app.get("/", include_in_schema=False)
    async def root_redirect() -> RedirectResponse:
        target = os.environ.get("FRONTEND_APP_URL", "").strip() or "http://localhost:5173"
        return RedirectResponse(url=target, status_code=302)

    app.include_router(auth_router)
    app.include_router(read_router)
    app.include_router(mutation_router)
    app.include_router(po_intake_router)
    app.include_router(agent_live_router)
    return app


app = create_app()
