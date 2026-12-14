from __future__ import annotations

import logging
import os
from typing import Any, Dict, List

from auth0_server_python.auth_types import LogoutOptions, StartInteractiveLoginOptions
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.auth.auth0_client import (
    CookieOp,
    apply_cookie_ops,
    build_auth0_client,
    get_app_base_url,
    is_auth0_configured,
)
from app.middleware.context import HttpError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _resolve_frontend_url() -> str:
    explicit = os.environ.get("FRONTEND_APP_URL", "").strip().rstrip("/")
    if explicit:
        return explicit
    base = get_app_base_url()
    if base in ("http://localhost:8000", "http://127.0.0.1:8000"):
        return "http://localhost:5173"
    return base


def _allowed_logout_return_to(candidate: str | None) -> str:
    default_url = _resolve_frontend_url()
    if not candidate:
        return default_url
    cleaned = candidate.strip().rstrip("/")
    allowed = {
        default_url,
        get_app_base_url(),
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    }
    return cleaned if cleaned in allowed else default_url


def _store_options(request: Request) -> Dict[str, Any]:
    return {
        "request": request,
        "cookie_ops": [],
    }


@router.get("/login")
async def auth_login(request: Request) -> RedirectResponse:
    client = build_auth0_client()
    options = _store_options(request)
    auth_params = dict(request.query_params)
    url = await client.start_interactive_login(
        options=StartInteractiveLoginOptions(authorization_params=auth_params),
        store_options=options,
    )
    response = RedirectResponse(url=url, status_code=302)
    cookie_ops: List[CookieOp] = options["cookie_ops"]
    apply_cookie_ops(response, cookie_ops)
    return response


@router.get("/callback")
async def auth_callback(request: Request) -> RedirectResponse:
    client = build_auth0_client()
    options = _store_options(request)
    try:
        await client.complete_interactive_login(
            url=str(request.url),
            store_options=options,
        )
    except Exception as exc:
        logger.exception("Auth0 callback error")
        raise HttpError(400, "AUTH0_CALLBACK_FAILED", "Authentication callback failed.") from exc

    post_login_url = f"{_resolve_frontend_url()}/app/dashboard"
    response = RedirectResponse(url=post_login_url, status_code=302)
    cookie_ops: List[CookieOp] = options["cookie_ops"]
    apply_cookie_ops(response, cookie_ops)
    return response


@router.get("/logout")
async def auth_logout(request: Request) -> RedirectResponse:
    client = build_auth0_client()
    options = _store_options(request)
    return_to = _allowed_logout_return_to(request.query_params.get("return_to"))
    url = await client.logout(
        options=LogoutOptions(return_to=return_to),
        store_options=options,
    )
    response = RedirectResponse(url=url, status_code=302)
    cookie_ops: List[CookieOp] = options["cookie_ops"]
    apply_cookie_ops(response, cookie_ops)
    return response


@router.get("/me")
async def auth_me(request: Request) -> JSONResponse:
    if not is_auth0_configured():
        return JSONResponse(
            status_code=200,
            content={"ok": True, "configured": False, "authenticated": False, "user": None},
        )
    client = build_auth0_client()
    options = _store_options(request)
    user = await client.get_user(store_options=options)
    scm_user: Dict[str, Any] | None = None
    if user is not None:
        verifier = getattr(request.app.state, "identity_verifier", None)
        data_store = getattr(request.app.state, "store", None)
        if verifier is not None and data_store is not None:
            try:
                verified = verifier(request)
                if verified is not None:
                    from app.middleware.context import ROLE_PERMISSION_MAP, STORED_ROLE_MAP

                    stored = data_store.users_by_id.get(verified.user_id, {})
                    raw_role = str(stored.get("role") or "").strip()
                    mapped_role = STORED_ROLE_MAP.get(raw_role, raw_role)
                    permissions = ROLE_PERMISSION_MAP.get(
                        mapped_role, ["platform.dashboard.view", "order.view", "inventory.view"]
                    )
                    allowed_tenants = list(verified.tenant_ids or [])
                    tenant_id = allowed_tenants[0] if allowed_tenants else str(stored.get("tenant_id") or "T001")
                    allowed_plants = list(data_store.get_user_plants(verified.user_id, tenant_id))
                    if not allowed_plants and "system.all" in permissions:
                        allowed_plants = [
                            p["plant_id"]
                            for p in data_store.get_table("plants")
                            if p.get("tenant_id") == tenant_id and p.get("plant_id")
                        ]
                    scm_user = {
                        "provisioned": True,
                        "userId": verified.user_id,
                        "role": mapped_role,
                        "tenantId": tenant_id,
                        "allowedTenants": allowed_tenants,
                        "allowedPlants": allowed_plants,
                        "permissions": permissions,
                    }
            except HttpError as exc:
                scm_user = {
                    "provisioned": False,
                    "errorCode": exc.code,
                    "message": exc.message,
                }
    response = JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "configured": True,
            "authenticated": user is not None,
            "user": user,
            "scmUser": scm_user,
        },
    )
    cookie_ops: List[CookieOp] = options["cookie_ops"]
    apply_cookie_ops(response, cookie_ops)
    return response
