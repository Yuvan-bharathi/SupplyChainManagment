"""Offline tests for Phase-3: risk rules, simulator, copilot, finite-capacity solver, intake enrichment, insights API."""

from __future__ import annotations

import contextlib
import json
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from src.agents.risk import rules
from src.platform import llm as llm_mod

TODAY = date(2026, 12, 3)  # Thursday

# ----------------------------------------------------------------------------- risk rules


def test_promise_breach_severity_and_dedupe():
    rows = [
        {"order_id": "SO-1", "promised_date": "2026-12-01", "delivered": False},
        {"order_id": "SO-2", "promised_date": "2026-11-20", "delivered": False},
        {"order_id": "SO-3", "promised_date": "2026-11-20", "delivered": True},
        {"order_id": "SO-4", "promised_date": "2026-12-10", "delivered": False},
    ]
    out = {c.order_id: c for c in rules.promise_breach(rows, TODAY)}
    assert set(out) == {"SO-1", "SO-2"}
    assert out["SO-1"].severity == "high" and out["SO-2"].severity == "critical"
    assert out["SO-1"].dedupe_key == "promise_breach:SO-1:2026-12-01"


def test_eta_slippage_is_critical_when_slip_exceeds_slack():
    base = {"order_id": "SO-9", "material_id": "M-1", "supplier_id": "S-1", "planned_material_date": "2026-12-07"}
    tight = rules.eta_slippage([{**base, "new_eta": "2026-12-14", "promised_date": "2026-12-08"}], TODAY, 3)
    loose = rules.eta_slippage([{**base, "new_eta": "2026-12-08", "promised_date": "2027-02-01"}], TODAY, 3)
    earlier = rules.eta_slippage([{**base, "new_eta": "2026-12-05", "promised_date": "2027-02-01"}], TODAY, 3)
    assert tight[0].severity == "critical" and tight[0].evidence["slip_working_days"] > 0
    assert loose[0].severity == "medium"
    assert earlier == []


def test_stuck_shortage_supplier_rules():
    stuck = rules.stuck_runs([{"run_id": "R1", "order_id": "SO-1", "state": "awaiting_planner_approval", "age_hours": 30},
                              {"run_id": "R2", "order_id": "SO-2", "state": "received", "age_hours": 2}])
    assert len(stuck) == 1 and stuck[0].severity == "high" and "pending decision" in stuck[0].suggested_actions[0]
    short = rules.material_shortages([{"material_id": "M-1", "plant_id": "P01", "qty_short": 50, "orders": 2,
                                       "first_shortage_date": TODAY + timedelta(days=5)},
                                      {"material_id": "M-2", "qty_short": 1, "orders": 1,
                                       "first_shortage_date": TODAY + timedelta(days=200)}], TODAY, 60)
    assert [c.material_id for c in short] == ["M-1"] and short[0].severity == "high"
    sup = rules.supplier_degradation([{"supplier_id": "S-1", "on_time_rate": 0.6, "mean_slip_days": 1, "open_po_lines": 2},
                                      {"supplier_id": "S-2", "on_time_rate": 0.6, "mean_slip_days": 9, "open_po_lines": 0},
                                      {"supplier_id": "S-3", "on_time_rate": 0.95, "mean_slip_days": 1, "open_po_lines": 3}])
    assert [c.supplier_id for c in sup] == ["S-1"]


# ----------------------------------------------------------------------------- simulator helpers


LOT = {
    "source": "S4",
    "rfq": {"recommendations": [{"material_id": "M-1", "supplier_id": "S-1", "material_available_date": "2026-12-07"}]},
    "transport": {"delivery_date": "2026-12-15"},
}


def test_shift_for_delay_only_hits_lots_using_material():
    from src.agents.simulation.simulator import shift_for_delay

    shift, new = shift_for_delay(LOT, "M-1", None, 3)
    assert shift == 3 and new == date(2026, 12, 18)
    assert shift_for_delay(LOT, "M-2", None, 3) == (0, None)
    assert shift_for_delay(LOT, "M-1", "S-OTHER", 3) == (0, None)


def test_rank_donors_prefers_slack_then_low_priority():
    from src.agents.simulation.simulator import rank_donors

    donors = [
        {"order_id": "A", "quantity": 40, "priority": "high", "need_date": "2027-01-29"},
        {"order_id": "B", "quantity": 40, "priority": "low", "need_date": "2027-01-29"},
        {"order_id": "C", "quantity": 100, "priority": "low", "need_date": "2026-12-05"},
    ]
    chosen, covered = rank_donors(donors, Decimal(60), TODAY)
    assert [c["order_id"] for c in chosen] == ["B", "A"] and covered == Decimal(60)
    assert chosen[1]["take_qty"] == Decimal(20)


# ----------------------------------------------------------------------------- finite-capacity solver


def _days(n, start=date(2026, 12, 7)):
    return [start + timedelta(days=i) for i in range(n)]


def test_solver_prioritises_tight_lot_over_listed_first():
    from src.agents.planning.finite_capacity import LotSpec, solve_schedule

    days = _days(6)
    cap = {d: 100.0 for d in days}
    lots = [LotSpec("LOOSE", 200, days[0], None), LotSpec("TIGHT", 100, days[0], days[0])]
    plans = solve_schedule(lots, days, cap, time_limit_s=10)
    assert plans["TIGHT"].finish == days[0] and plans["TIGHT"].remaining == 0
    assert plans["LOOSE"].finish == days[2]
    for d in days:  # capacity respected every day
        assert sum(u for p in plans.values() for sd, u in p.slots if sd == d) <= 100.0 + 1e-6


def test_solver_respects_release_and_reports_shortfall():
    from src.agents.planning.finite_capacity import LotSpec, solve_schedule

    days = _days(3)
    cap = {d: 10.0 for d in days}
    plans = solve_schedule([LotSpec("L1", 50, days[1], None), LotSpec("Z", 0, days[0], None)], days, cap)
    assert all(sd >= days[1] for sd, _ in plans["L1"].slots)
    assert plans["L1"].finish is None and plans["L1"].remaining == pytest.approx(30.0)
    assert plans["Z"].finish == days[0]


def test_planning_factory_selects_provider(monkeypatch):
    from src.agents.planning import provider
    from src.agents.planning.finite_capacity import FiniteCapacityPlanningProvider
    monkeypatch.setenv("PLANNING_PROVIDER", "finite_capacity")
    assert isinstance(provider.get_planning_provider(), FiniteCapacityPlanningProvider)
    monkeypatch.setenv("PLANNING_PROVIDER", "dummy")
    assert isinstance(provider.get_planning_provider(), provider.DummyCapacityPlanningProvider)


# ----------------------------------------------------------------------------- copilot


@contextlib.contextmanager
def _fake_conn(sink):
    class Cur:
        def execute(self, sql, params=None):
            sink.append((sql, params))

    class Conn:
        def transaction(self):
            return contextlib.nullcontext()

        def cursor(self, **kw):
            return contextlib.nullcontext(Cur())

    yield Conn()


def test_copilot_citations_collects_entity_ids():
    from src.agents.copilot.agent import citations_from

    cites = citations_from([{"order_id": "SO-1", "items": [{"material_id": "M-1"}]}, [{"alert_id": "RA-1"}, {"order_id": "SO-1"}]])
    assert {"type": "order", "id": "SO-1"} in cites and {"type": "material", "id": "M-1"} in cites
    assert len([c for c in cites if c["id"] == "SO-1"]) == 1


def test_copilot_rejects_unknown_tool():
    from src.agents.copilot.agent import call_tool

    with pytest.raises(ValueError):
        call_tool("drop_table", {})


def test_copilot_falls_back_when_llm_down(monkeypatch):
    from src.agents.copilot import agent

    class Down:
        name = "down"

        def complete(self, s, p):
            raise llm_mod.LLMUnavailableError("open")

    sink: list = []
    monkeypatch.setattr(agent, "connection", lambda: _fake_conn(sink))
    monkeypatch.setattr(agent, "call_tool", lambda name, args: {
        "decision": {"complete_delivery_date": "2026-12-18", "status": "confirmed"},
        "confidence": "medium", "reasons": ["Material M-1 arrives 2026-12-10."], "order_id": args["order_id"]})
    llm_mod.set_providers([Down()])
    try:
        out = agent.ask("Why is SO-E00042 late?", asked_by="Tester <u1>")
    finally:
        llm_mod.set_providers(None)
    assert out["mode"] == "deterministic" and "2026-12-18" in out["answer"]
    assert {"type": "order", "id": "SO-E00042"} in out["citations"]
    assert sink and "copilot_queries" in sink[0][0]


def test_copilot_llm_loop_uses_tools_and_refuses_without_evidence(monkeypatch):
    from src.agents.copilot import agent

    class Scripted:
        name = "scripted"

        def __init__(self, steps):
            self.steps = list(steps)

        def complete(self, s, p):
            return json.dumps(self.steps.pop(0))

    sink: list = []
    monkeypatch.setattr(agent, "connection", lambda: _fake_conn(sink))
    monkeypatch.setattr(agent, "call_tool", lambda name, args: [{"order_id": "SO-7", "days_late": 4}])
    llm_mod.set_providers([Scripted([{"action": "call_tool", "tool": "search_orders", "args": {"at_risk": True}},
                                     {"action": "final_answer", "answer": "SO-7 is 4 days late."}])])
    try:
        out = agent.ask("Which orders are late?", asked_by="t")
        assert out["mode"] == "llm" and out["answer"] == "SO-7 is 4 days late."
        assert out["tool_trace"][0]["tool"] == "search_orders" and out["citations"] == [{"type": "order", "id": "SO-7"}]
        llm_mod.set_providers([Scripted([{"action": "final_answer", "answer": "Everything is fine."}])])
        out2 = agent.ask("Is everything fine?", asked_by="t")
        assert "won't guess" in out2["answer"]
    finally:
        llm_mod.set_providers(None)


# ----------------------------------------------------------------------------- intake enrichment


CUSTOMERS = [{"customer_id": "CUS-001", "name": "Acme Industries Pvt Ltd"},
             {"customer_id": "CUS-002", "name": "Apex Motors Limited"},
             {"customer_id": "CUS-003", "name": "Apex Motor Works"},
             {"customer_id": "CUS-010", "name": "Zenith Steel Pvt Ltd"},
             {"customer_id": "CUS-011", "name": "Zenith Steels Limited"}]


def test_customer_matching():
    from src.services.customer_intake import match_customer, name_similarity

    assert name_similarity("ACME Industries Private Limited", "Acme Industries Pvt Ltd") == 1.0
    m = match_customer("Acme Industries", CUSTOMERS, 0.86)
    assert m["status"] == "matched" and m["customer_id"] == "CUS-001"
    assert match_customer("Globex Corp", CUSTOMERS, 0.86)["status"] == "unmatched"
    assert match_customer("Apex Motor", CUSTOMERS, 0.86)["customer_id"] == "CUS-002"  # plural-insensitive
    amb = match_customer("Zenith Steel", CUSTOMERS, 0.8)
    assert amb["status"] == "ambiguous" and amb["customer_id"] is None


def test_field_confidence_and_review_reasons():
    from src.services.customer_intake import field_confidence, low_confidence_fields, review_reasons

    item = SimpleNamespace(product="Widget", sku=None, quantity=10, unit_price=2.0, line_total=30.0,
                           expected_delivery_date="2026-12-20")
    order = SimpleNamespace(client_name="Acme", po_number=None, ship_to_address="Pune", currency="INR", items=[item])
    fc = field_confidence(order, ["delivery date inferred from relative phrase"])
    low = low_confidence_fields(fc, 0.75)
    assert "header.po_number" in low and "items[1].price" in low and "items[1].sku" in low
    assert "items[1].expected_delivery_date" not in low  # 0.75 is not below threshold
    assert review_reasons({"account_flags": ["credit_hold"], "account_reason": "overdue"}) == [
        "Customer account control: credit_hold (overdue)"]
    assert review_reasons({"customer_match": {"status": "unmatched"}}) == []


def test_xlsx_extraction(tmp_path):
    from openpyxl import Workbook

    from src.services.document_extract import xlsx_to_text

    wb = Workbook()
    ws = wb.active
    ws.title = "PO"
    ws.append(["PO Number", "PO-2026-0842"])
    ws.append([])
    ws.append(["SKU", "Qty", "Unit Price", "Delivery"])
    ws.append(["WID-1", 500.0, 12.5, date(2026, 12, 20)])
    wb.create_sheet("Empty")
    p = tmp_path / "po.xlsx"
    wb.save(p)
    out = xlsx_to_text(p)
    assert out["sheet_count"] == 1
    assert "PO Number | PO-2026-0842" in out["text"] and "WID-1 | 500 | 12.5 | 2026-12-20" in out["text"]


# ----------------------------------------------------------------------------- insights API


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from src.platform import idempotency

    monkeypatch.setenv("AUTH_MODE", "hs256")
    monkeypatch.setenv("AUTH_JWT_SECRET", "k" * 40)
    monkeypatch.setenv("AUTH_AUDIENCE", "scm-agent-api")
    idempotency.set_store(idempotency.InMemoryIdempotencyStore())
    from src.api import app

    yield TestClient(app, raise_server_exceptions=False)
    idempotency.set_store(None)


def _auth(roles):
    from src.platform.auth import issue_hs256_token

    return {"Authorization": f"Bearer {issue_hs256_token('u1', roles, name='Tester')}"}


def test_simulation_validation_and_dispatch(client, monkeypatch):
    from src.agents.simulation import simulator

    seen = {}
    monkeypatch.setattr(simulator, "run_simulation", lambda sc, by: seen.update(sc=sc, by=by) or {"simulation_id": "SIM-1"})
    bad = client.post("/api/v1/simulations", json={"scenario": {"type": "supplier_delay", "material_id": "M-1",
                                                                "delay_working_days": 0}}, headers=_auth(["viewer"]))
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    ok = client.post("/api/v1/simulations", json={"scenario": {"type": "rush_order", "product_id": "P1", "quantity": 5,
                                                               "need_by": "2026-12-20"}}, headers=_auth(["viewer"]))
    assert ok.status_code == 200 and ok.json()["data"]["simulation_id"] == "SIM-1"
    assert seen["sc"]["need_by"] == "2026-12-20" and seen["by"] == "Tester <u1>"


def test_alert_action_requires_planner_and_note_for_dismiss(client, monkeypatch):
    from src.api_v1 import insights

    assert client.post("/api/v1/risk/alerts/RA-1/action", json={"action": "acknowledge"},
                       headers=_auth(["viewer"])).status_code == 403
    r = client.post("/api/v1/risk/alerts/RA-1/action", json={"action": "dismiss"}, headers=_auth(["planner"]))
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    monkeypatch.setattr(insights, "_act_on_alert", lambda aid, body, actor: {"alert_id": aid, "status": "acknowledged"})
    r2 = client.post("/api/v1/risk/alerts/RA-1/action", json={"action": "acknowledge"}, headers=_auth(["planner"]))
    assert r2.status_code == 200 and r2.json()["data"]["status"] == "acknowledged"


def test_risk_scan_is_ops_only(client):
    assert client.post("/api/v1/risk/scan", headers=_auth(["planner"])).status_code == 403


def test_enrichment_has_hard_deadline_and_fails_open(monkeypatch):
    import time as _t

    from src.platform import db as pdb
    from src.services import customer_intake as ci

    monkeypatch.setattr(ci, "ENRICH_TIMEOUT_S", 0.2)
    monkeypatch.setattr(pdb, "fetch_all", lambda *a, **k: _t.sleep(2) or [])
    order = SimpleNamespace(client_name="Acme", po_number="PO-1", ship_to_address="x", currency="INR", items=[])
    t0 = _t.perf_counter()
    out = ci.enrich_order(order, [])
    assert _t.perf_counter() - t0 < 1.0
    assert out["enrichment_error"] == "timeout" and "field_confidence" in out
    assert ci.review_reasons(out) == []


# ----------------------------------------------------------------------------- routing-aware planning


def test_routed_schedule_respects_sequence_lag_and_wc_capacity():
    from src.agents.planning.finite_capacity import LotSpec, Step, solve_routed_schedule

    days = _days(8)
    cap = {(wc, d): c for d in days for wc, c in (("SMT", 100.0), ("ASM", 50.0))}
    steps = (Step({"SMT": 1.0}, lag_days=1, label="smt"), Step({"ASM": 2.0}, label="assembly"))  # ASM: 2 units/unit
    plans = solve_routed_schedule([LotSpec("L1", 50, days[0], None, steps)], days, cap)
    p = plans["L1"]
    assert p.remaining == 0
    smt, asm = p.step_slots
    assert asm[0][0] > smt[0][0]  # lag: assembly can only start the working day after SMT output
    assert all(u * 2.0 <= 50.0 + 1e-6 for _, u in asm)  # 25 units/day max on ASM
    assert p.finish == days[2]  # SMT day0 (50) -> ASM day1 (25) + day2 (25)


def test_steps_for_uses_routing_or_all_wc_default():
    from src.agents.planning.finite_capacity import steps_for

    routings = {"P1": [{"seq": 2, "work_center_id": "WC-2", "load_factor": 1.5, "lag_days": 0},
                       {"seq": 1, "work_center_id": "WC-1", "load_factor": 1, "lag_days": 1},
                       {"seq": 3, "work_center_id": "WC-OTHER-PLANT", "load_factor": 1, "lag_days": 0}]}
    steps, routed = steps_for("P1", routings, ["WC-1", "WC-2"])
    assert routed and [s.primary_wc for s in steps] == ["WC-1", "WC-2"] and steps[0].lag_days == 1
    default, routed2 = steps_for("P2", routings, ["WC-1", "WC-2"])
    assert not routed2 and default[0].loads == {"WC-1": 1.0, "WC-2": 1.0}


# ----------------------------------------------------------------------------- domo native tools parsing


def test_extract_native_tool_calls_shapes():
    from src.agent.domo_llm import extract_native_tool_calls

    assert extract_native_tool_calls({"output": "text only <tool_call>{}</tool_call>"}) == []
    assert extract_native_tool_calls({"toolCalls": [{"name": "a", "arguments": '{"x": 1}'}]}) == [{"name": "a", "args": {"x": 1}}]
    oai = {"choices": [{"message": {"tool_calls": [{"function": {"name": "b", "arguments": "{}"}}]}}]}
    assert extract_native_tool_calls(oai) == [{"name": "b", "args": {}}]
    assert extract_native_tool_calls({"tool_calls": [{"function": {"name": "c", "arguments": "{bad"}}]}) == []


def test_native_tool_message_enforces_allowlist(monkeypatch):
    from src.agent import domo_llm

    model = domo_llm.DomoChatModel(bound_tools=[{"name": "get_email", "description": "", "parameters": {}}])
    monkeypatch.setattr(domo_llm, "native_tools_enabled", lambda: False)
    assert model._native_tool_message({"toolCalls": [{"name": "get_email", "args": {}}]}) is None
    monkeypatch.setattr(domo_llm, "native_tools_enabled", lambda: True)
    msg = model._native_tool_message({"toolCalls": [{"name": "get_email", "args": {"uid": "1"}}]})
    assert msg.tool_calls[0]["name"] == "get_email" and msg.tool_calls[0]["args"] == {"uid": "1"}
    with pytest.raises(ValueError):
        model._native_tool_message({"toolCalls": [{"name": "drop_db", "args": {}}]})


# ----------------------------------------------------------------------------- supplier ETA writeback


class _WbCursor:
    def __init__(self, result=None, error_state=None):
        self.result, self.error_state, self.sql = result, error_state, []
        self.connection = SimpleNamespace(transaction=contextlib.nullcontext)

    def execute(self, sql, params=None):
        self.sql.append((sql, params))
        if self.error_state:
            import psycopg

            raise psycopg.errors.lookup(self.error_state)("boom")

    def fetchone(self):
        return self.result


WB_UPDATE = {"po_number": "PO-000242", "supplier_id": "SUP-0008", "new_eta": date(2026, 12, 22),
             "email_message_id": "<m1@sup>", "material_id": "M-1"}


def test_writeback_records_on_po_and_relies_on_trigger():
    from src.agents.suppliers.agent import _write_back_eta

    cur = _WbCursor({"event_id": "SDE-AABC", "old_date": "2026-12-15", "outcome": "recorded"})
    out = _write_back_eta(cur, WB_UPDATE)
    assert out == {"ref": "SDE-AABC", "note": "recorded", "recheck": "trigger"}
    assert "fn_record_supplier_eta" in cur.sql[0][0] and cur.sql[0][1][0] == "PO-000242"


def test_writeback_fallbacks_and_conflicts():
    from src.agents.suppliers.agent import _write_back_eta
    from src.platform.errors import AppError, ErrorCode

    assert _write_back_eta(_WbCursor(), {**WB_UPDATE, "po_number": None})["note"] == "no_po_reference"
    assert _write_back_eta(_WbCursor(error_state="P0002"), WB_UPDATE) == {"ref": None, "note": "po_not_found",
                                                                         "recheck": "material"}
    assert _write_back_eta(_WbCursor(error_state="42883"), WB_UPDATE)["note"].startswith("writeback_unavailable")
    with pytest.raises(AppError) as closed:
        _write_back_eta(_WbCursor(error_state="55000"), WB_UPDATE)
    assert closed.value.code == ErrorCode.INVALID_STATE
    with pytest.raises(AppError) as other:
        _write_back_eta(_WbCursor(error_state="42501"), WB_UPDATE)
    assert other.value.code == ErrorCode.CONFLICT


# ----------------------------------------------------------------------------- routing loader


def test_routing_loader_parses_aliases_and_validates():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("load_routings", Path("scripts/load_routings.py"))
    lr = importlib.util.module_from_spec(spec)
    import sys

    sys.modules["load_routings"] = lr  # dataclasses need the module registered
    spec.loader.exec_module(lr)
    table = [["Product", "Plant", "Step", "Work Center", "Units per day", "Lag"],
             ["prd-001", "p01", "1", "wc-001", "2000", "1"],
             ["PRD-001", "P01", "2", "WC-002", "1,300", ""],
             ["PRD-001", "P01", "2", "WC-003", "", ""],
             ["PRD-002", "P01", "x", "WC-001", "", ""]]
    rows, errors = lr.parse_rows(table)
    assert [r.product_id for r in rows][:2] == ["PRD-001", "PRD-001"] and rows[0].lag_days == 1
    assert any("line 5" in e for e in errors) and any("duplicate seq 2" in e for e in errors)
    errs = lr.resolve_load_factors(rows, {("P01", "WC-001"): 2860.0, ("P01", "WC-002"): 2600.0})
    assert rows[0].load_factor == 1.43 and rows[1].load_factor == 2.0
    assert any("WC-003 not found" in e for e in errs)
    template = lr.read_table(Path("docs/templates/routing_template.csv"))
    ok_rows, ok_errors = lr.parse_rows(template)
    assert len(ok_rows) == 3 and ok_errors == []
