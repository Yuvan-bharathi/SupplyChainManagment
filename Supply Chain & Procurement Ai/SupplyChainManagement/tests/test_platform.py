"""Offline unit tests for the production platform layer (no database, no LLM)."""

from __future__ import annotations

import time
from datetime import date
from decimal import Decimal

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from src.config import Settings
from src.platform import idempotency
from src.platform.auth import (
    Principal,
    Role,
    approval_limit_for,
    assert_auth_config_safe,
    enforce_approval_limit,
    issue_hs256_token,
    require_roles,
    verify_token,
)
from src.platform.db import Page, to_jsonable
from src.platform.errors import AppError, ErrorCode, classify_legacy_value_error, envelope, install_exception_handlers
from src.platform.events import matches
from src.platform.llm import CircuitBreaker, LLMUnavailableError, extract_json_object, parse_usage
from src.platform.webhooks import backoff_seconds, sign, verify_signature
from src.services.read_models import build_date_explanation

SECRET = "x" * 40


@pytest.fixture
def hs256(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "hs256")
    monkeypatch.setenv("AUTH_JWT_SECRET", SECRET)
    monkeypatch.setenv("AUTH_AUDIENCE", "scm-agent-api")
    monkeypatch.setenv("AUTH_ISSUER", "")
    monkeypatch.setenv("APPROVAL_LIMIT_PLANNER", "1000")
    monkeypatch.setenv("APPROVAL_LIMIT_SENIOR_PLANNER", "10000")
    return Settings()


# ---------------------------------------------------------------- auth


def test_token_roundtrip_and_roles(hs256):
    tok = issue_hs256_token("u1", ["planner"], name="Asha", settings=hs256)
    p = verify_token(tok, hs256)
    assert p.subject == "u1" and p.name == "Asha"
    assert p.has_any(Role.PLANNER) and p.has_any(Role.VIEWER)
    assert not p.has_any(Role.ADMIN)
    assert p.audit_name == "Asha <u1>"


def test_entra_style_roles_are_parsed(hs256):
    tok = issue_hs256_token("u2", ["SCM.Senior-Planner", "unknown.role"], settings=hs256)
    p = verify_token(tok, hs256)
    assert Role.SENIOR_PLANNER in p.roles and Role.PLANNER in p.effective_roles


def test_expired_and_tampered_tokens_rejected(hs256):
    expired = jwt.encode(
        {"sub": "u", "roles": ["viewer"], "aud": "scm-agent-api", "exp": int(time.time()) - 3600},
        SECRET, algorithm="HS256",
    )
    with pytest.raises(AppError) as e1:
        verify_token(expired, hs256)
    assert e1.value.code == ErrorCode.UNAUTHENTICATED
    forged = jwt.encode({"sub": "u", "roles": ["admin"], "aud": "scm-agent-api", "exp": int(time.time()) + 60},
                        "y" * 40, algorithm="HS256")
    with pytest.raises(AppError) as e2:
        verify_token(forged, hs256)
    assert e2.value.code == ErrorCode.UNAUTHENTICATED


def test_token_without_roles_is_forbidden(hs256):
    tok = issue_hs256_token("u3", [], settings=hs256)
    with pytest.raises(AppError) as e:
        verify_token(tok, hs256)
    assert e.value.code == ErrorCode.FORBIDDEN


def test_short_secret_refused(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "hs256")
    monkeypatch.setenv("AUTH_JWT_SECRET", "short")
    with pytest.raises(AppError) as e:
        verify_token("a.b.c", Settings())
    assert e.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE


def test_disabled_auth_forbidden_in_production(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError):
        assert_auth_config_safe(Settings())
    monkeypatch.setenv("APP_ENV", "local")
    assert_auth_config_safe(Settings())


def test_approval_limits(hs256, monkeypatch):
    planner = Principal("p", "P", frozenset({Role.PLANNER}))
    senior = Principal("s", "S", frozenset({Role.SENIOR_PLANNER}))
    admin = Principal("a", "A", frozenset({Role.ADMIN}))
    assert approval_limit_for(planner) == Decimal("1000")
    assert approval_limit_for(senior) == Decimal("10000")
    assert approval_limit_for(admin) is None
    enforce_approval_limit(planner, 999)
    with pytest.raises(AppError) as e:
        enforce_approval_limit(planner, 1000.01)
    assert e.value.code == ErrorCode.APPROVAL_LIMIT_EXCEEDED
    enforce_approval_limit(senior, 5000)
    enforce_approval_limit(admin, 10**12)
    enforce_approval_limit(planner, None)


def _mini_app() -> FastAPI:
    app = FastAPI()
    install_exception_handlers(app)

    @app.get("/plan")
    def plan(p: Principal = Depends(require_roles(Role.PLANNER))):
        return envelope({"who": p.subject})

    @app.get("/boom")
    def boom():
        raise RuntimeError("secret dsn postgresql://user:pw@host")

    return app


def test_rbac_and_envelope_over_http(hs256):
    client = TestClient(_mini_app(), raise_server_exceptions=False)
    r = client.get("/plan")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
    viewer = issue_hs256_token("v", ["viewer"], settings=hs256)
    r = client.get("/plan", headers={"Authorization": f"Bearer {viewer}"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    planner = issue_hs256_token("p", ["planner"], settings=hs256)
    r = client.get("/plan", headers={"Authorization": f"Bearer {planner}"})
    assert r.status_code == 200 and r.json()["data"] == {"who": "p"} and r.json()["error"] is None
    r = client.get("/boom")
    assert r.status_code == 500
    body = r.json()
    assert body["error"]["code"] == "INTERNAL_ERROR" and "postgresql" not in r.text


def test_legacy_value_error_classification():
    assert classify_legacy_value_error(ValueError("Proposal X not found")) == ErrorCode.NOT_FOUND
    assert classify_legacy_value_error(ValueError("proposal expired at ...")) == ErrorCode.PROPOSAL_EXPIRED
    assert classify_legacy_value_error(ValueError("bad option")) == ErrorCode.VALIDATION_ERROR


# ---------------------------------------------------------------- idempotency


def test_idempotency_replays_and_detects_reuse():
    idempotency.set_store(idempotency.InMemoryIdempotencyStore())
    calls = []

    def action():
        calls.append(1)
        return {"n": len(calls)}

    kw = dict(key="key-12345678", principal_subject="u", route="approve:P1")
    assert idempotency.run_idempotent(payload={"a": 1}, action=action, **kw) == {"n": 1}
    assert idempotency.run_idempotent(payload={"a": 1}, action=action, **kw) == {"n": 1}
    assert len(calls) == 1
    with pytest.raises(AppError) as e:
        idempotency.run_idempotent(payload={"a": 2}, action=action, **kw)
    assert e.value.code == ErrorCode.IDEMPOTENCY_KEY_REUSED
    # Different principal => independent scope.
    assert idempotency.run_idempotent(payload={"a": 1}, action=action, key="key-12345678",
                                      principal_subject="other", route="approve:P1") == {"n": 2}
    idempotency.set_store(None)


def test_idempotency_failed_action_can_be_retried():
    idempotency.set_store(idempotency.InMemoryIdempotencyStore())
    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("transient")
        return "ok"

    kw = dict(key="retry-key-0001", principal_subject="u", route="r", payload={})
    with pytest.raises(RuntimeError):
        idempotency.run_idempotent(action=flaky, **kw)
    assert idempotency.run_idempotent(action=flaky, **kw) == "ok"
    idempotency.set_store(None)


def test_idempotency_without_key_always_runs_and_validates_length():
    calls = []
    idempotency.run_idempotent(key=None, principal_subject="u", route="r", payload={}, action=lambda: calls.append(1))
    idempotency.run_idempotent(key=None, principal_subject="u", route="r", payload={}, action=lambda: calls.append(1))
    assert len(calls) == 2
    with pytest.raises(AppError):
        idempotency.run_idempotent(key="short", principal_subject="u", route="r", payload={}, action=lambda: 1)


# ---------------------------------------------------------------- LLM platform


def test_circuit_breaker_opens_and_half_opens():
    now = {"t": 0.0}
    br = CircuitBreaker(failure_threshold=2, reset_seconds=10, clock=lambda: now["t"])
    br.before_call()
    br.record_failure()
    assert br.state == "closed"
    br.record_failure()
    assert br.state == "open"
    with pytest.raises(LLMUnavailableError):
        br.before_call()
    now["t"] = 11
    assert br.state == "half_open"
    br.before_call()  # probe allowed
    with pytest.raises(LLMUnavailableError):
        br.before_call()  # only one probe at a time
    br.record_success()
    assert br.state == "closed"


def test_failed_probe_reopens_breaker():
    now = {"t": 0.0}
    br = CircuitBreaker(1, 5, clock=lambda: now["t"])
    br.record_failure()
    now["t"] = 6
    br.before_call()
    br.record_failure()
    assert br.state == "open"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ({"inputTokens": 10, "outputTokens": 5}, (10, 5)),
        ({"usage": {"prompt_tokens": 7, "completion_tokens": 3}}, (7, 3)),
        ([{"input_tokens": 1, "output_tokens": 2}, {"input_tokens": 3, "output_tokens": 4}], (4, 6)),
        (None, (0, 0)),
        ({"inputTokens": "bad"}, (0, 0)),
    ],
)
def test_parse_usage(raw, expected):
    assert parse_usage(raw) == expected


def test_extract_json_object_tolerates_prose():
    assert extract_json_object('Sure! ```json\n{"a": {"b": "}"}, "c": 1}\n``` done') == {"a": {"b": "}"}, "c": 1}
    with pytest.raises(ValueError):
        extract_json_object("no json here")


# ---------------------------------------------------------------- events / webhooks / misc


def test_event_pattern_matching():
    assert matches("order.confirmed", ["order.*"])
    assert matches("order.confirmed", ["*"])
    assert matches("date.proposed", ["proposal.created", "date.proposed"])
    assert not matches("orderly.x", ["order.*"])
    assert matches("anything", [])


def test_webhook_signature_and_backoff():
    ts = str(int(time.time()))
    body = b'{"event_id":1}'
    sig = sign("s3cret", ts, body)
    assert verify_signature("s3cret", ts, body, sig)
    assert not verify_signature("other", ts, body, sig)
    assert not verify_signature("s3cret", str(int(time.time()) - 3600), body, sign("s3cret", str(int(time.time()) - 3600), body))
    assert [backoff_seconds(n) for n in (1, 2, 3)] == [30, 60, 120]
    assert backoff_seconds(20) == 3600


def test_page_cursor_roundtrip_and_validation():
    p = Page.from_cursor(None, 10)
    assert p.offset == 0 and p.next_cursor(5) is None
    nxt = p.next_cursor(10)
    assert Page.from_cursor(nxt, 10).offset == 10
    with pytest.raises(AppError):
        Page.from_cursor("!!!notbase64", 10)


def test_to_jsonable_handles_db_types():
    out = to_jsonable({"a": Decimal("2.50"), "b": Decimal("3"), "c": date(2026, 1, 2), "d": [Decimal("1.1")]})
    assert out == {"a": 2.5, "b": 3, "c": "2026-01-02", "d": [1.1]}


def test_date_explanation_contract():
    dp = {
        "proposal_id": "DP-1", "run_id": "R-1", "status": "provisional", "first_delivery_date": "2026-12-10",
        "complete_delivery_date": "2026-12-18", "meets_request": False, "days_late": 3, "confidence": "medium",
        "critical_stage": "procurement", "flags": ["provisional"], "assumptions": [],
        "validation_report": {"valid": True, "rule_results": {"rule_1": "PASS"}},
        "lots": [{"lot_id": "L1", "source": "S5_purchase", "qty": 10,
                  "rfq": {"recommendations": [{"material_id": "M1", "supplier_id": "S1", "material_available_date": "2026-12-12"}]},
                  "transport": {"dispatch_date": "2026-12-16", "delivery_date": "2026-12-18"}}],
        "explanation": "text",
    }
    exp = build_date_explanation(dp, planning_is_indicative=True)
    assert set(exp) >= {"decision", "reasons", "evidence", "confidence", "alternatives", "assumptions", "lots"}
    assert exp["is_indicative"] is True
    assert any("3 day" in r for r in exp["reasons"])
    stages = [s["stage"] for s in exp["lots"][0]["stages"]]
    assert stages == ["inventory", "procurement", "transport"]
    assert any("indicative" in a for a in exp["assumptions"])
