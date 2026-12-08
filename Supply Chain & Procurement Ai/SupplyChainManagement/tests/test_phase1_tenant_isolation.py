"""Phase 1 (Stage 3.5D.11) Tenant-Isolation & Fail-Closed Quarantine Tests."""

from __future__ import annotations

from contextlib import contextmanager
import sys
import types
from typing import Any

import pytest

try:
    import mcp.server.fastmcp  # type: ignore[import-untyped]
except Exception:  # pragma: no cover - fallback when pywin32/mcp is unavailable in test env
    _fastmcp_mod = types.ModuleType("mcp.server.fastmcp")

    class _DummyFastMCP:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def tool(self, *_a: Any, **_kw: Any):
            return lambda fn: fn

    _fastmcp_mod.FastMCP = _DummyFastMCP  # type: ignore[attr-defined]
    sys.modules.setdefault("mcp", types.ModuleType("mcp"))
    sys.modules.setdefault("mcp.server", types.ModuleType("mcp.server"))
    sys.modules["mcp.server.fastmcp"] = _fastmcp_mod

from src.agents.order_changes import service as oc_service
from src.config import Settings
from src.mcp_servers import db_server
from src.platform.errors import AppError
from src.platform.test_db_guard import require_isolated_test_db
from src.services import customer_intake, intake_actions


class _FakeCursor:
    def __init__(self, state: dict[str, Any], *, fail_on_item_insert: bool = False) -> None:
        self.state = state
        self.fail_on_item_insert = fail_on_item_insert
        self._last_rows: list[Any] = []

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self.state["executed"].append((sql, params))
        norm = " ".join(sql.split())
        if "set_config('app.tenant_id'" in norm:
            self.state["tx_app_tenant_id"] = params[0]
            self._last_rows = [(params[0],)]
        elif "INSERT INTO public.processed_emails" in norm:
            msg_id = params[0]
            self.state["processed_emails"][msg_id] = {
                "message_id": msg_id,
                "sender": params[1],
                "subject": params[2],
                "received_at": params[3],
                "classification": "unassigned_tenant" if "unassigned_tenant" in norm else params[4],
                "mailbox_user": params[4] if "unassigned_tenant" in norm else params[5],
                "quarantine_reason": "missing_verified_tenant_mapping" if "unassigned_tenant" in norm else None,
            }
            self._last_rows = [(len(self.state["processed_emails"]),)]
        elif "INSERT INTO public.customer_orders" in norm:
            self.state["next_order_pk"] += 1
            pk = self.state["next_order_pk"]
            self.state["customer_orders"][pk] = {
                "id": pk,
                "order_id": None,
                "email_message_id": params[0],
                "tenant_id": params[16],
                "tx_app_tenant_id": self.state.get("tx_app_tenant_id"),
            }
            self._last_rows = [(pk, None)]
        elif "UPDATE public.customer_orders SET order_id" in norm:
            oid, pk, tid = params
            self.state["customer_orders"][pk]["order_id"] = oid
            self.state["customer_orders"][pk]["updated_tenant_id"] = tid
            self._last_rows = []
        elif "INSERT INTO public.customer_order_items" in norm:
            if self.fail_on_item_insert:
                raise RuntimeError("Simulated line-item failure")
            self.state["customer_order_items"].append(
                {
                    "item_id": params[0],
                    "order_id": params[1],
                    "tenant_id": params[10],
                    "tx_app_tenant_id": self.state.get("tx_app_tenant_id"),
                }
            )
            self._last_rows = []
        elif "FROM scm.customers WHERE tenant_id" in norm:
            tid = params[0]
            self._last_rows = [c for c in self.state.get("customers", []) if c["tenant_id"] == tid]
        elif "FROM scm.customer_account_controls" in norm:
            self._last_rows = []
        else:
            self._last_rows = []

    def fetchone(self) -> Any:
        return self._last_rows[0] if self._last_rows else None

    def fetchall(self) -> list[Any]:
        return list(self._last_rows)


class _FakeConn:
    def __init__(self, state: dict[str, Any], *, fail_on_item_insert: bool = False) -> None:
        self.state = state
        self.fail_on_item_insert = fail_on_item_insert

    def __enter__(self) -> "_FakeConn":
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    @contextmanager
    def transaction(self):
        snapshot_orders = dict(self.state["customer_orders"])
        snapshot_items = list(self.state["customer_order_items"])
        snapshot_emails = dict(self.state["processed_emails"])
        try:
            yield
        except Exception:
            self.state["customer_orders"] = snapshot_orders
            self.state["customer_order_items"] = snapshot_items
            self.state["processed_emails"] = snapshot_emails
            self.state["rolled_back"] = True
            raise
        finally:
            self.state["tx_app_tenant_id"] = None

    def cursor(self, **_kwargs: Any) -> _FakeCursor:
        return _FakeCursor(self.state, fail_on_item_insert=self.fail_on_item_insert)


def _sample_order() -> dict[str, Any]:
    return {
        "email_message_id": "<msg-phase1-001@buyer.example>",
        "sender": "buyer@buyer.example",
        "subject": "PO-1001",
        "received_at": "2026-12-08T05:00:00Z",
        "client_name": "Acme Co",
        "po_number": "PO-1001",
        "currency": "INR",
        "status": "extracted",
        "confidence": 0.95,
        "raw_extraction": {"notes": []},
        "items": [
            {"sku": "SKU-1", "product": "Valve", "quantity": 5, "unit_price": 100.0, "line_total": 500.0}
        ],
    }


def test_mailbox_tenant_resolution_has_no_t001_default() -> None:
    s = Settings(imap_user="orders@gwc.example", intake_tenant_id="", intake_mailbox_tenants_json="")
    assert s.resolve_mailbox_tenant() is None

    s2 = Settings(
        imap_user="orders-t2@gwc.example",
        intake_mailbox_tenants_json='{"orders-t1@gwc.example": "T001", "orders-t2@gwc.example": "T002"}',
    )
    assert s2.resolve_mailbox_tenant("orders-t1@gwc.example") == "T001"
    assert s2.resolve_mailbox_tenant("orders-t2@gwc.example") == "T002"
    assert s2.resolve_mailbox_tenant("unknown@gwc.example") is None


def test_save_order_quarantines_unmapped_and_ignores_llm_tenant_id(monkeypatch: pytest.MonkeyPatch) -> None:
    state: dict[str, Any] = {
        "executed": [],
        "processed_emails": {},
        "customer_orders": {},
        "customer_order_items": [],
        "next_order_pk": 0,
    }
    monkeypatch.setattr(db_server, "get_db_connection", lambda: _FakeConn(state))
    monkeypatch.setattr(db_server.settings, "intake_tenant_id", "")
    monkeypatch.setattr(db_server.settings, "intake_mailbox_tenants_json", "")
    monkeypatch.setattr(db_server.settings, "imap_user", "unmapped@gwc.example")

    poisoned = _sample_order()
    poisoned["tenant_id"] = "T001"  # Attempted LLM tenant spoofing

    res = db_server.save_order(poisoned)
    assert res["status"] == "quarantined"
    assert res["classification"] == "unassigned_tenant"
    assert res["tenant_id"] is None
    assert len(state["customer_orders"]) == 0
    assert len(state["customer_order_items"]) == 0
    assert state["processed_emails"]["<msg-phase1-001@buyer.example>"]["classification"] == "unassigned_tenant"

    # Idempotent re-delivery on same message_id
    res2 = db_server.save_order(poisoned)
    assert res2["status"] == "quarantined"
    assert len(state["processed_emails"]) == 1


def test_save_order_sets_same_tx_tenant_context_and_rolls_back_atomically(monkeypatch: pytest.MonkeyPatch) -> None:
    state: dict[str, Any] = {
        "executed": [],
        "processed_emails": {},
        "customer_orders": {},
        "customer_order_items": [],
        "next_order_pk": 0,
        "customers": [
            {"customer_id": "CUS-T1", "name": "Acme Co", "tenant_id": "T001"},
            {"customer_id": "CUS-T2", "name": "Acme Co", "tenant_id": "T002"},
        ],
    }
    monkeypatch.setattr(db_server, "get_db_connection", lambda: _FakeConn(state))
    monkeypatch.setattr("src.platform.db.connection", lambda: _FakeConn(state))

    res = db_server.save_order(_sample_order(), verified_tenant_id="T002", mailbox_user="orders-t2@gwc.example")
    assert res["order_id"] == 1
    assert state["customer_orders"][1]["order_id"] == "SO-E00001"
    assert state["customer_orders"][1]["tenant_id"] == "T002"
    assert state["customer_orders"][1]["tx_app_tenant_id"] == "T002"
    assert state["customer_order_items"][0]["tenant_id"] == "T002"
    assert state["customer_order_items"][0]["tx_app_tenant_id"] == "T002"

    # Atomic rollback if item insert fails
    bad_state: dict[str, Any] = {
        "executed": [],
        "processed_emails": {},
        "customer_orders": {},
        "customer_order_items": [],
        "next_order_pk": 0,
    }
    monkeypatch.setattr(db_server, "get_db_connection", lambda: _FakeConn(bad_state, fail_on_item_insert=True))
    with pytest.raises(RuntimeError, match="Simulated line-item failure"):
        db_server.save_order(_sample_order(), verified_tenant_id="T002")
    assert bad_state.get("rolled_back") is True
    assert len(bad_state["customer_orders"]) == 0
    assert len(bad_state["customer_order_items"]) == 0


def test_enrich_order_fails_closed_without_tenant_id() -> None:
    class _DummyOrder:
        client_name = "Acme Co"
        po_number = "PO-1"
        ship_to_address = "Chennai"
        currency = "INR"
        items = []

    out = customer_intake.enrich_order(_DummyOrder(), [], tenant_id=None)
    assert out["enrichment_error"] == "missing_tenant_id"
    assert out["customer_match"]["customer_id"] is None


def test_update_paths_require_verified_tenant_id() -> None:
    with pytest.raises(AppError, match="tenant_id"):
        intake_actions.correct_order_fields(order_id="SO-E00001", header={"po_number": "PO-2"}, items=[], actor="USR-1")
    with pytest.raises(AppError, match="tenant_id"):
        intake_actions.approve_intake_order(order_id="SO-E00001", actor="USR-1")
    with pytest.raises(AppError, match="tenant_id"):
        oc_service.decide_change(change_id="CHG-1", approve=True, actor="USR-1")


def test_db_guard_refuses_neon_and_missing_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://u:p@ep-abc.neon.tech/db?sslmode=require")
    monkeypatch.setenv("TEST_TENANT_ID", "T001")
    with pytest.raises(RuntimeError, match="Neon"):
        require_isolated_test_db()

    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:55432/testdb")
    monkeypatch.setenv("TEST_TENANT_ID", "")
    with pytest.raises(RuntimeError, match="TEST_TENANT_ID"):
        require_isolated_test_db()

    monkeypatch.setenv("TEST_TENANT_ID", "T001")
    assert require_isolated_test_db() == ("postgresql://postgres:postgres@127.0.0.1:55432/testdb", "T001")
