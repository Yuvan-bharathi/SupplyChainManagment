"""Offline tests: RFQ supplier selection on Redis (manufacturing360 snapshot, derived history, seeded competing offers)."""

from __future__ import annotations

import pytest
from hybrid_world import AS_OF, build_world, tear_down_world

from src.agents.rfq.agent import run_rfq_agent
from src.agents.rfq.candidates import build_candidates_for_material
from src.agents.rfq.lead_time_model import load_po_observations
from src.agents.rfq.schemas import RFQRequest, ShortfallInput
from src.data import factory, refstore, rfq_hybrid
from src.mcp_servers.rfq_server import RFQToolSession


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    yield
    tear_down_world()


def _sf(material="MAT-X-001", qty=500.0, need_by="2027-03-01") -> ShortfallInput:
    return ShortfallInput(material_id=material, short_qty=qty, need_by_date=need_by, name="Material", uom="PC")


def _req(request_id="rfq-1", shortfalls=None, mode="deterministic") -> RFQRequest:
    return RFQRequest(request_id=request_id, order_id="SO-1", lot_id="LOT-1", plant_id="PLT-001",
                      shortfalls=shortfalls or [_sf()], as_of="2026-12-10", mode=mode)


def test_purchase_history_derives_order_dates_from_the_supplier_lead_time(world):
    obs = load_po_observations(None, AS_OF, 18)
    assert len(obs) == 50
    o = next(x for x in obs if x.material_id == "MAT-X-001")
    sup = next(s for s in refstore.all_rows("suppliers") if s["supplier_id"] == o.supplier_id)
    assert o.order_date == o.promised_date.replace() - __import__("datetime").timedelta(days=int(sup["lead_time_days"]))
    assert o.lead_days == (o.arrival_date - o.order_date).days and o.plant_id == "PLT-001"
    assert o.on_time in (0.0, 1.0) and o.fill_rate > 0


def test_candidates_compare_the_real_and_the_seeded_competing_supplier(world):
    out = build_candidates_for_material(None, shortfall=_sf(), plant_id="PLT-001", as_of_date=AS_OF)
    cands = out["candidates"]
    assert len(cands) == 2 and [c.baseline_rank for c in cands] == [1, 2]  # real offer + one synthetic competitor
    assert {c.supplier_id for c in cands} == {s["supplier_id"] for s in rfq_hybrid.approved_supplier_rows("MAT-X-001")}
    best = cands[0]
    assert best.order_qty >= 500 and best.expected_arrival_p80 > AS_OF.isoformat() and best.est_landed_cost_inr > 0
    assert 0 < best.baseline_score <= 1 and best.confidence in ("low", "medium", "high")


def test_a_material_without_an_approved_supplier_has_no_candidates(world):
    assert build_candidates_for_material(None, shortfall=_sf("MAT-NOPE"), plant_id="PLT-001", as_of_date=AS_OF)["candidates"] == []


def test_high_risk_suppliers_are_excluded_unless_allowed(world):
    sup = rfq_hybrid.approved_supplier_rows("MAT-X-001")[0]["supplier_id"]
    rows = [r for r in refstore.all_rows("supplier_risk_assessments") if r["supplier_id"] != sup]
    rows.append({"risk_id": "SR-X", "supplier_id": sup, "risk_level": "high", "reason": "test", "updated_at": "2026-12-10"})
    refstore.replace_collection("supplier_risk_assessments", rows, "risk_id", source="t")
    out = build_candidates_for_material(None, shortfall=_sf(), plant_id="PLT-001", as_of_date=AS_OF)
    assert [e["supplier_id"] for e in out["excluded"]] == [sup] and sup not in {c.supplier_id for c in out["candidates"]}
    allowed = build_candidates_for_material(None, shortfall=_sf(), plant_id="PLT-001", as_of_date=AS_OF, allow_high_risk=True)
    assert sup in {c.supplier_id for c in allowed["candidates"]}


def test_deterministic_rfq_picks_a_supplier_and_is_idempotent(world):
    resp = run_rfq_agent(_req())
    assert resp.status in ("ok", "recommended", "partial") or resp.materials  # a recommendation was produced
    m = resp.materials[0]
    assert m.material_id == "MAT-X-001" and m.supplier_id and m.order_qty >= 500
    assert resp.latest_arrival_date and resp.material_ready_date
    again = run_rfq_agent(_req())
    assert again.recommendation_id == resp.recommendation_id  # stored once per request id
    assert factory.get_doc_store("rfq_recommendations").get("rfq-1")["order_id"] == "SO-1"


def test_rfq_without_any_shortfall_or_supplier_short_circuits_cleanly(world):
    resp = run_rfq_agent(_req("rfq-none", [_sf("MAT-NOPE")]))
    assert resp.status in ("no_supplier", "needs_information", "failed") and resp.materials[0].supplier_id is None


def test_tool_session_reads_history_quotes_and_open_pos_from_redis(world):
    session = RFQToolSession(_req("rfq-tools"))
    assert session.get_shortfalls()["shortfalls"][0]["material_id"] == "MAT-X-001"
    sup = session.get_supplier_candidates("MAT-X-001")["candidates"][0]["supplier_id"]
    hist = session.get_supplier_history(sup, "MAT-X-001")
    assert hist["supplier_id"] == sup and hist["recent_scorecards"] and hist["risk_assessments"]
    quotes = session.get_past_quotes("MAT-X-001")["quotes"]
    assert quotes and all(q["quote_id"].startswith("QT-") for q in quotes)
    assert session.get_open_po_signals("MAT-X-001")["open_pos"] == []  # every manufacturing360 PO is already received
