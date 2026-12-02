from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from auth0_server_python.auth_types import StateData
from fastapi.testclient import TestClient

from app.auth.auth0_client import Auth0IdentityVerifier, FastApiCookieStore, build_auth0_client
from app.auth.identity_mapper import InMemoryExternalIdentityStore
from app.data.data_store import RelationalDataStore
from app.main import create_app


def test_auth0_routes_unconfigured_do_not_disrupt_app(tmp_path: Path, monkeypatch) -> None:
    for key in ("AUTH0_DOMAIN", "AUTH0_CLIENT_ID", "AUTH0_CLIENT_SECRET", "AUTH0_SECRET", "DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)

    data_store = RelationalDataStore(db_path=tmp_path / "auth0_unconfigured.sqlite")
    data_store.load_all()
    app = create_app(store=data_store)
    with TestClient(app) as client:
        me_resp = client.get("/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json() == {
            "ok": True,
            "configured": False,
            "authenticated": False,
            "user": None,
        }

        login_resp = client.get("/auth/login", follow_redirects=False)
        assert login_resp.status_code == 503
        assert login_resp.json()["error"]["code"] == "AUTH0_NOT_CONFIGURED"


def test_auth0_client_build_and_login_redirect(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("AUTH0_DOMAIN", "dev-05y1ktkscibsumbc.us.auth0.com")
    monkeypatch.setenv("AUTH0_CLIENT_ID", "6SeSa40jUBS8dhAe90b1D6bdt0Y0fC2E")
    monkeypatch.setenv("AUTH0_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("AUTH0_SECRET", "0" * 64)
    monkeypatch.setenv("APP_BASE_URL", "http://localhost:8000")

    sdk_client = build_auth0_client()
    assert sdk_client is not None

    data_store = RelationalDataStore(db_path=tmp_path / "auth0_login.sqlite")
    data_store.load_all()
    app = create_app(store=data_store)
    with patch.object(
        sdk_client,
        "start_interactive_login",
        new=AsyncMock(return_value="https://dev-05y1ktkscibsumbc.us.auth0.com/authorize?state=abc"),
    ), patch("app.routers.auth_routes.build_auth0_client", return_value=sdk_client):
        with TestClient(app) as client:
            resp = client.get("/auth/login", follow_redirects=False)
            assert resp.status_code == 302
            assert resp.headers["location"] == "https://dev-05y1ktkscibsumbc.us.auth0.com/authorize?state=abc"


def test_auth0_session_cookie_resolves_provisioned_scm_user_in_production(tmp_path: Path, monkeypatch) -> None:
    secret = "a" * 64
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH0_DOMAIN", "dev-05y1ktkscibsumbc.us.auth0.com")
    monkeypatch.setenv("AUTH0_CLIENT_ID", "6SeSa40jUBS8dhAe90b1D6bdt0Y0fC2E")
    monkeypatch.setenv("AUTH0_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("AUTH0_SECRET", secret)
    monkeypatch.setenv("APP_BASE_URL", "http://localhost:8000")
    monkeypatch.delenv("DATABASE_URL", raising=False)

    data_store = RelationalDataStore(db_path=tmp_path / "auth0_e2e.sqlite")
    data_store.load_all()
    ext_store = InMemoryExternalIdentityStore()
    ext_store.link(
        "https://dev-05y1ktkscibsumbc.us.auth0.com/",
        "google-oauth2|104293109147595630818",
        "USR-001",
    )
    verifier = Auth0IdentityVerifier(ext_store, data_store)

    cookie_store = FastApiCookieStore(
        secret=secret,
        cookie_name="_a0_session",
        max_age=28800,
        model=StateData,
        secure=False,
    )
    provisioned_cookie = cookie_store.encrypt(
        "_a0_session",
        StateData(
            user={
                "iss": "https://dev-05y1ktkscibsumbc.us.auth0.com/",
                "sub": "google-oauth2|104293109147595630818",
                "email": "nyuvanbharathi@gmail.com",
            },
            internal={"sid": "test-sid", "created_at": 1},
        ).model_dump(),
    )
    unprovisioned_cookie = cookie_store.encrypt(
        "_a0_session",
        StateData(
            user={
                "iss": "https://dev-05y1ktkscibsumbc.us.auth0.com/",
                "sub": "google-oauth2|unprovisioned-user",
                "email": "unknown@example.com",
            },
            internal={"sid": "test-sid-2", "created_at": 1},
        ).model_dump(),
    )

    app = create_app(store=data_store, identity_verifier=verifier)
    with TestClient(app) as client:
        # Unauthenticated request in production is rejected with 401
        unauth = client.get("/api/v1/me")
        assert unauth.status_code == 401

        # Provisioned Auth0 session resolves USR-001 and Supply Chain Manager role
        client.cookies.set("_a0_session", provisioned_cookie)
        ctx_resp = client.get("/api/v1/me")
        assert ctx_resp.status_code == 200
        assert ctx_resp.json()["data"]["userId"] == "USR-001"
        assert ctx_resp.json()["data"]["role"] == "Supply Chain Manager"

        # Unprovisioned Auth0 session is rejected with 403
        client.cookies.set("_a0_session", unprovisioned_cookie)
        denied = client.get("/api/v1/me")
        assert denied.status_code == 403

