"""Unit and rolled-back DB tests for Items 1-6 (Lot model, per-lot chains, Tier A/B donors, donor re-run, expiry/supersede, startup env guard)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import psycopg
import pytest
from psycopg.rows import dict_row

from src.agent.schemas import InventoryResult
from src.engine.allocation_cost import CommercialTerms, CostParams
from src.engine.inventory_engine import (
    BOMDef,
    BOMItemDef,
    EvaluationSnapshot,
    FGStockBucket,
    OrderLineInput,
    StockBucket,
)
from src.engine.ladder import (
    DonorReservation,
    LadderItemContext,
    OrderProfile,
    evaluate_item_ladder,
)
from src.engine.plant_resolver import resolve_plant
from src.orchestrator import consumer, state_machine
from src.services.ladder_service import build_item_lots

AS_OF = date(2026, 12, 1)


def _cost_params() -> CostParams:
    return CostParams(
        delay_cost_pct_of_order_value_per_day=Decimal("0.0005"),
        line_stop_cost_per_day=Decimal(500000),
        unknown_eta_penalty_days=14,
        expedite_cost_pct=Decimal("0.02"),
        strategic_weight=Decimal("1.5"),
        key_weight=Decimal("1.2"),
        standard_weight=Decimal("1.0"),
        high_priority_weight=Decimal("1.3"),
    )


def _snap(free_fg: Decimal, free_mat_a: Decimal, free_mat_b: Decimal) -> EvaluationSnapshot:
    return EvaluationSnapshot(
        plant_id="P01",
        as_of=AS_OF,
        fg_stock=[
            FGStockBucket(
                fg_stock_id=1,
                product_id="PRD-001",
                location_id="W01",
                plant_id="P01",
                on_hand=free_fg,
                allocated=Decimal(0),
                reserved=Decimal(0),
                damaged_rejected=Decimal(0),
                blocked=Decimal(0),
                qc_hold=Decimal(0),
                in_transit=Decimal(0),
            )
        ],
        rm_stock=[
            StockBucket(
                stock_id="STK-A",
                location_id="W01",
                material_id="MAT-A",
                lot_id="LOT-A",
                on_hand=free_mat_a,
                allocated=Decimal(0),
                reserved=Decimal(0),
                damaged_rejected=Decimal(0),
                blocked=Decimal(0),
                qc_hold=Decimal(0),
                in_transit=Decimal(0),
                plant_id="P01",
                expiry_date=date(2027, 6, 1),
            ),
            StockBucket(
                stock_id="STK-B",
                location_id="W01",
                material_id="MAT-B",
                lot_id="LOT-B",
                on_hand=free_mat_b,
                allocated=Decimal(0),
                reserved=Decimal(0),
                damaged_rejected=Decimal(0),
                blocked=Decimal(0),
                qc_hold=Decimal(0),
                in_transit=Decimal(0),
                plant_id="P01",
                expiry_date=date(2027, 6, 1),
            ),
        ],
        boms={
            "PRD-001": [
                BOMDef(
                    bom_id="BOM-001",
                    product_id="PRD-001",
                    version="1.0",
                    is_active=True,
                    valid_from=date(2026, 1, 1),
                    valid_to=None,
                    items=[
                        BOMItemDef("MAT-A", Decimal(1), Decimal(0)),
                        BOMItemDef("MAT-B", Decimal(1), Decimal(0)),
                    ],
                )
            ]
        },
        material_names={"MAT-A": "Panel", "MAT-B": "Battery"},
        material_uoms={"MAT-A": "pcs", "MAT-B": "pcs"},
    )


# ---------------------------------------------------------------------------
# Item 1: Lot Model Conservation & Schema Validation
# ---------------------------------------------------------------------------


def test_lot_conservation_and_next_agents_chains():
    lots_line1 = build_item_lots(
        order_id="SO-LOT-1",
        order_item_id="ITM-1",
        product_id="PRD-001",
        origin_wh="W02",
        bom_id="BOM-001",
        l1_qty=Decimal(10),
        l2_qty=Decimal(15),
        l3_qty=Decimal(20),
        l4_qty=Decimal(5),
        l5_qty=Decimal(50),
        l2_moves=[],
        l4_moves=[],
        l2_proposal_id="PROP-L2-1",
        l4_proposal_id="PROP-L4-1",
        shortfalls=[{"material_id": "MAT-B", "short_qty": 50.0, "uom": "pcs", "need_by_date": "2026-12-10"}],
    )
    assert sum(l["qty"] for l in lots_line1) == 100.0
    by_src = {l["source"]: l for l in lots_line1}
    assert by_src["S1_free_fg"]["next_agents"] == ["transport"]
    assert by_src["S1_free_fg"]["fg_origin_warehouse_id"] == "W02"
    assert by_src["S1_free_fg"]["bom_id"] is None

    assert by_src["S2_fg_reallocation"]["next_agents"] == ["transport"]
    assert by_src["S2_fg_reallocation"]["status"] == "pending_planner_approval"
    assert by_src["S2_fg_reallocation"]["proposal_id"] == "PROP-L2-1"

    assert by_src["S3_free_rm"]["next_agents"] == ["production_planning", "transport"]
    assert by_src["S3_free_rm"]["bom_id"] == "BOM-001"
    assert by_src["S3_free_rm"]["fg_origin_warehouse_id"] is None

    assert by_src["S4_rm_reallocation"]["next_agents"] == ["production_planning", "transport"]
    assert by_src["S4_rm_reallocation"]["status"] == "pending_planner_approval"

    assert by_src["S5_purchase"]["next_agents"] == ["rfq", "production_planning", "transport"]
    assert by_src["S5_purchase"]["status"] == "shortfall"
    assert by_src["S5_purchase"]["shortfalls"] == [
        {"material_id": "MAT-B", "qty": 50.0, "uom": "pcs", "need_by_date": "2026-12-10"}
    ]

    model = InventoryResult.model_validate({
        "request_id": "REQ-1",
        "order_id": "SO-LOT-1",
        "plant_id": "P01",
        "plant_source": "rule",
        "as_of": "2026-12-01",
        "overall_route": "allocated_pending_approval",
        "plan_id": "PLN-TEST-1",
        "items": [],
        "lots": lots_line1,
        "handoffs": {"logistics": ["ITM-1:W02"], "production_planning": ["ITM-1"], "rfq": ["ITM-1"]},
    })
    assert model.schema_version == "2.0"
    assert len(model.lots) == 5


# ---------------------------------------------------------------------------
# Item 2: Per-Lot Sequential Chaining & FG == 0 Transport Fix
# ---------------------------------------------------------------------------


def test_derive_pending_agents_includes_transport_when_fg_zero():
    lots_rm_only = build_item_lots(
        order_id="SO-RM-ONLY",
        order_item_id="ITM-1",
        product_id="PRD-001",
        origin_wh="W02",
        bom_id="BOM-001",
        l1_qty=Decimal(0),
        l3_qty=Decimal(25),
    )
    agents = state_machine._derive_pending_agents({"lots": lots_rm_only})
    assert agents == ["production_planning", "transport"]

    # Even legacy handoffs fallback without lots must include transport when FG == 0
    legacy_agents = state_machine._derive_pending_agents(
        {"handoffs": {"logistics": [], "production_planning": ["ITM-1"], "rfq": []}}
    )
    assert legacy_agents == ["production_planning", "transport"]


def test_per_lot_sequential_chaining_and_waiting_skip():
    lots = build_item_lots(
        order_id="SO-CHAIN-1",
        order_item_id="ITM-1",
        product_id="PRD-001",
        origin_wh="W02",
        bom_id="BOM-001",
        l1_qty=Decimal(5),
        l2_qty=Decimal(10),
        l5_qty=Decimal(15),
        l2_proposal_id="PROP-WAIT-1",
        shortfalls=[{"material_id": "MAT-B", "short_qty": 15.0, "uom": "pcs", "need_by_date": "2026-12-12"}],
    )
    recorded: list[tuple[str, str | None, dict, dict]] = []

    def _fake_invoke(ag_name: str, req_p: dict):
        if ag_name == "rfq":
            return {"status": "proposed", "material_ready_date": "2026-12-05", "latest_arrival_date": "2026-12-04", "materials": []}
        if ag_name == "production_planning":
            return {"plan_id": "PLN-MOCK", "results": [{"lot_id": req_p["lots"][0]["lot_id"], "status": "achievable", "planned_start_date": "2026-12-05", "planned_finish_date": "2026-12-07"}]}
        if ag_name == "transport" and req_p.get("mode") == "estimate":
            return {"status": "ok", "mode": "road", "transit_days_used": 2, "confidence": "high"}
        return {"status": "ok", "mode": "road", "dispatch_date": "2026-12-08", "delivery_date": "2026-12-10", "confidence": "high"}

    def _fake_upsert(_st):
        return None

    def _fake_rec(run_id, agent, req, resp, status, dur, error=None, lot_id=None):
        recorded.append((agent, lot_id, req, resp or {}))

    with (
        patch.object(state_machine, "_upsert_orchestration_run", _fake_upsert),
        patch.object(state_machine, "_load_prior_lot_calls", return_value={}),
        patch.object(state_machine, "_record_agent_call", _fake_rec),
        patch.object(state_machine, "_load_chain_context", return_value=({"FG_HANDLING_DAYS": 1, "POST_PROD_DAYS": 1}, {"ITM-1": "2026-12-15"}, "Chennai, TN")),
        patch.object(state_machine, "invoke_registered_agent", side_effect=_fake_invoke),
        patch.object(state_machine, "build_and_persist_order_date_proposal", side_effect=RuntimeError("mocked_no_db")),
    ):
        out = state_machine._node_pending_other_agents({
            "run_id": "ORCH-CHAIN-1",
            "order_id": "SO-CHAIN-1",
            "plant_id": "P01",
            "dedupe_key": "order_created:SO-CHAIN-1",
            "as_of": "2026-12-01",
            "inventory_result": {"lots": lots, "items": [{"order_item_id": "ITM-1", "ordered_qty": 30}], "overall_route": "partial_material"},
            "no_llm": True,
        })

    assert out["state"] == "pending_other_agents"
    # pending_planner_approval (S2) skipped; S1 -> transport(plan); S5 -> rfq -> transport(estimate) -> planning -> transport(plan)
    call_seq = [(ag, lid, req.get("mode")) for ag, lid, req, _ in recorded]
    assert call_seq == [
        ("transport", "LOT-SO-CHAIN-1-ITM-1-S1", "plan"),
        ("rfq", "LOT-SO-CHAIN-1-ITM-1-S5", None),
        ("transport", "LOT-SO-CHAIN-1-ITM-1-S5", "estimate"),
        ("production_planning", "LOT-SO-CHAIN-1-ITM-1-S5", None),
        ("transport", "LOT-SO-CHAIN-1-ITM-1-S5", "plan"),
    ]
    rfq_resp = recorded[1][3]
    plan_req = recorded[3][2]
    assert plan_req["lots"][0]["material_ready_date"] == rfq_resp["material_ready_date"]
    assert plan_req["lots"][0]["target_finish_date"] == "2026-12-11"  # 2026-12-15 minus (2 + 1) working days skipping Sun 12-13
    trans_req = recorded[4][2]
    assert trans_req["ready_to_ship_date"] == "2026-12-08"  # planned_finish 2026-12-07 + 1 working day POST_PROD_DAYS


# ---------------------------------------------------------------------------
# Item 3: Donor Tier A vs Tier B Selection (3 Branches)
# ---------------------------------------------------------------------------


def test_donor_tier_a_preferred_over_lower_urgency_tier_b():
    cp = _cost_params()
    new_ord = OrderProfile("SO-URG", "CUST-U", "P01", "high", Decimal(1000000), date(2026, 12, 3), Decimal(10))
    new_terms = CommercialTerms("CUST-U", "strategic", Decimal("1.0"), Decimal(20), 0, True)
    d_terms = {"C": CommercialTerms("C", "standard", Decimal("0.2"), Decimal(5), 0, False)}

    # Tier B donor has LOWER urgency (50) than Tier A donor (100), but refill=2026-12-10 > due=2026-12-05 (impact=5d -> Tier B)
    # Tier A donor has refill=2026-12-10 <= due=2026-12-20 (impact=0d -> Tier A), so Tier A MUST be chosen first!
    donors = [
        DonorReservation(
            "R-TIERB", "fg", "PRD-001", "1", "P01", "SO-DONOR-B", "C",
            "confirmed", "normal", Decimal(50000), date(2026, 12, 5), Decimal(10),
            "soft", Decimal(10), urgency_daily=Decimal(50),
        ),
        DonorReservation(
            "R-TIERA", "fg", "PRD-001", "1", "P01", "SO-DONOR-A", "C",
            "confirmed", "normal", Decimal(80000), date(2026, 12, 20), Decimal(10),
            "soft", Decimal(10), urgency_daily=Decimal(100),
        ),
    ]
    ctx = LadderItemContext(
        line=OrderLineInput("ITM-1", "PRD-001", "OX1", Decimal(10), date(2026, 12, 3)),
        snapshot=_snap(Decimal(0), Decimal(0), Decimal(0)),
        fg_donors=donors,
        donor_terms=d_terms,
        fg_replenish_eta=date(2026, 12, 10),
    )
    res = evaluate_item_ladder(ctx, new_ord, new_terms, cp, AS_OF)
    moves = res["l2_result"]["moves"]
    assert len(moves) == 1
    assert moves[0].donor_order_id == "SO-DONOR-A"
    assert moves[0].tier == "A"
    assert moves[0].donor_impact_days == 0


def test_donor_tier_b_gating_on_min_saving_and_unknown_refill():
    cp = _cost_params()
    new_ord = OrderProfile("SO-URG2", "CU", "P01", "normal", Decimal(100000), date(2026, 12, 4), Decimal(10))
    new_terms = CommercialTerms("CU", "standard", Decimal("0.2"), Decimal(10), 0, False)
    # Donor with UNKNOWN refill (no ETA, no free RM rebuild) -> treated as Tier B (14 impact days)
    # High donor urgency (0 grace days, 98k value) relative to new_ord -> net saving < 5% -> rejected
    high_cost_donor = DonorReservation(
        "R-UNK", "fg", "PRD-001", "1", "P01", "SO-UNK", "CD",
        "confirmed", "normal", Decimal(98000), date(2026, 12, 25), Decimal(10),
        "soft", Decimal(10), urgency_daily=Decimal(245),
    )
    ctx_fail = LadderItemContext(
        line=OrderLineInput("ITM-1", "PRD-001", "OX1", Decimal(10), date(2026, 12, 4)),
        snapshot=_snap(Decimal(0), Decimal(0), Decimal(0)),
        fg_donors=[high_cost_donor],
        donor_terms={"CD": CommercialTerms("CD", "standard", Decimal("0.2"), Decimal(10), 0, False)},
        fg_replenish_eta=None,
    )
    u_new = evaluate_item_ladder(ctx_fail, new_ord, new_terms, cp, AS_OF, preempt_min_saving_pct=Decimal("5.0"))
    assert u_new["l2_qty"] == Decimal(0)
    assert any(r["reason"] == "below_min_saving_pct" for r in u_new["l2_result"]["rejected_reasons"])

    # Tier B with strong net saving >= 5% SHOULD succeed and record tier='B' & donor_impact_days > 0
    urg_ord = OrderProfile("SO-LS", "CLS", "P01", "high", Decimal(500000), date(2026, 12, 3), Decimal(10))
    ls_terms = CommercialTerms("CLS", "strategic", Decimal("1.0"), Decimal(50), 0, True)
    tier_b_ok = DonorReservation(
        "R-TB", "fg", "PRD-001", "1", "P01", "SO-TB", "CD",
        "confirmed", "normal", Decimal(50000), date(2026, 12, 5), Decimal(10),
        "soft", Decimal(10), urgency_daily=Decimal(50),
    )
    ctx_pass = LadderItemContext(
        line=OrderLineInput("ITM-1", "PRD-001", "OX1", Decimal(10), date(2026, 12, 3)),
        snapshot=_snap(Decimal(0), Decimal(0), Decimal(0)),
        fg_donors=[tier_b_ok],
        donor_terms={"CD": CommercialTerms("CD", "standard", Decimal(0), Decimal(0), 0, False)},
        fg_replenish_eta=date(2026, 12, 10),
    )
    res_pass = evaluate_item_ladder(ctx_pass, urg_ord, ls_terms, cp, AS_OF, preempt_min_saving_pct=Decimal("5.0"))
    assert res_pass["l2_qty"] == Decimal(10)
    assert res_pass["l2_result"]["moves"][0].tier == "B"
    assert res_pass["l2_result"]["moves"][0].donor_impact_days == 5


# ---------------------------------------------------------------------------
# Item 4: Ping-Pong Cooldown Guard
# ---------------------------------------------------------------------------


def test_ping_pong_cooldown_blocks_former_recipient_as_donor():
    cp = _cost_params()
    # Order A previously lost stock to Order B; even if A later runs with higher urgency, B cannot be preempted by A
    ord_a = OrderProfile("SO-ORDER-A", "CA", "P01", "high", Decimal(900000), date(2026, 12, 2), Decimal(10))
    terms_a = CommercialTerms("CA", "strategic", Decimal("1.0"), Decimal(50), 0, True)
    donor_b = DonorReservation(
        "R-B", "fg", "PRD-001", "1", "P01", "SO-ORDER-B", "CB",
        "confirmed", "normal", Decimal(50000), date(2026, 12, 25), Decimal(10),
        "soft", Decimal(10), urgency_daily=Decimal(20),
    )
    ctx = LadderItemContext(
        line=OrderLineInput("ITM-1", "PRD-001", "OX1", Decimal(10), date(2026, 12, 2)),
        snapshot=_snap(Decimal(0), Decimal(0), Decimal(0)),
        fg_donors=[donor_b],
        donor_terms={"CB": CommercialTerms("CB", "standard", Decimal(0), Decimal(0), 0, False)},
        fg_replenish_eta=date(2026, 12, 10),
        blocked_donor_orders={"SO-ORDER-B"},
    )
    res = evaluate_item_ladder(ctx, ord_a, terms_a, cp, AS_OF)
    assert res["l2_qty"] == Decimal(0)
    assert any(r["order_id"] == "SO-ORDER-B" and r["reason"] == "ping_pong_cooldown" for r in res["l2_result"]["rejected_reasons"])


# ---------------------------------------------------------------------------
# Item 5: Paused Run Expiry Sync (Unit Mock)
# ---------------------------------------------------------------------------


def test_sync_paused_runs_updates_or_resumes():
    fake_run = {
        "run_id": "ORCH-PAUSED-1",
        "order_id": "SO-P-1",
        "event_id": 10,
        "plant_id": "P01",
        "plant_source": "rule",
        "state": "awaiting_planner_approval",
        "pending_proposal_ids": ["PROP-OLD-1"],
        "skipped_steps": [],
        "inventory_result": {
            "lots": [{"lot_id": "L1", "proposal_id": "PROP-OLD-1", "status": "pending_planner_approval", "next_agents": ["transport"], "qty": 5}],
            "pending_reallocations": [{"proposal_id": "PROP-OLD-1", "status": "pending_approval"}],
        },
    }

    class _FakeCur:
        def __init__(self, runs):
            self._runs = runs
            self._step = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=None):
            if "FROM scm.order_orchestration_runs" in sql:
                self._res = self._runs
            elif "FROM scm.allocation_proposals" in sql:
                self._res = [("PROP-NEW-1",)]
            elif "SELECT request->>'source'" in sql:
                self._res = [{"req_source": "intake"}]
            else:
                self._res = []

        def fetchall(self):
            return self._res

        def fetchone(self):
            return self._res[0] if self._res else None

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self, **_kw):
            return _FakeCur([fake_run])

    # Case 1: replacement proposal -> stays awaiting_planner_approval with replacement ID
    with (
        patch.object(state_machine, "get_inv_connection", return_value=_FakeConn()),
        patch.object(state_machine, "_record_agent_call"),
        patch.object(state_machine, "_node_awaiting_approval", side_effect=lambda st: st) as mock_wait,
    ):
        out1 = state_machine.sync_paused_runs_after_expiry(["PROP-OLD-1"], replacement_proposal_id="PROP-NEW-1", no_llm=True)
        assert mock_wait.called
        assert out1[0]["pending_proposal_ids"] == ["PROP-NEW-1"]
        assert out1[0]["inventory_result"]["lots"][0]["proposal_id"] == "PROP-NEW-1"

    # Case 2: no conflict remains -> resumes via _RECHECK_GRAPH
    with (
        patch.object(state_machine, "get_inv_connection", return_value=_FakeConn()),
        patch.object(state_machine, "_record_agent_call"),
        patch.object(state_machine, "_RECHECK_GRAPH") as mock_recheck,
    ):
        mock_recheck.invoke.return_value = {"run_id": "ORCH-PAUSED-1", "state": "pending_other_agents"}
        out2 = state_machine.sync_paused_runs_after_expiry(["PROP-OLD-1"], replacement_proposal_id=None, no_llm=True)
        assert mock_recheck.invoke.called
        assert out2[0]["state"] == "pending_other_agents"


# ---------------------------------------------------------------------------
# Item 6: Clear Startup Error When INVENTORY_DATABASE_URL Is Missing
# ---------------------------------------------------------------------------


def test_cli_prints_clear_startup_error_when_inventory_db_url_missing():
    env = dict(os.environ)
    env["INVENTORY_DATABASE_URL"] = ""
    proc = subprocess.run(
        [sys.executable, "-m", "src.main", "orchestrate", "--once", "--no-llm"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 2
    assert "STARTUP ERROR" in proc.stderr
    assert "INVENTORY_DATABASE_URL" in proc.stderr
    assert ".env.example" in proc.stderr


# ---------------------------------------------------------------------------
# Rolled-Back DB Integration Tests (runs when ADMIN_DATABASE_URL or INVENTORY_DATABASE_URL set)
# ---------------------------------------------------------------------------


def _admin_or_inv_dsn() -> tuple[str | None, bool]:
    adm = (os.getenv("ADMIN_DATABASE_URL") or os.getenv("OWNER_DATABASE_URL") or "").strip()
    if adm:
        return adm, True
    inv = (os.getenv("INVENTORY_DATABASE_URL") or "").strip()
    return (inv, False) if inv else (None, False)


@pytest.mark.skipif(_admin_or_inv_dsn()[0] is None, reason="No DB URL set; skipping rolled-back DB test.")
def test_db_rolled_back_plant_rules_and_donor_rerun_idempotency():
    from src.services import allocation_approval

    dsn, is_admin = _admin_or_inv_dsn()
    assert dsn is not None
    tag = uuid.uuid4().hex[:6].upper()

    with psycopg.connect(dsn) as conn:
        with conn.transaction(force_rollback=True):
            with conn.cursor(row_factory=dict_row) as cur:
                # 1. Verify synthetic plant rules route South/East -> P01 and North/West -> P02
                p1, s1 = resolve_plant(cur, order_id=f"SO-R1-{tag}", source="intake", ship_to="Guindy, Chennai, TN")
                p2, s2 = resolve_plant(cur, order_id=f"SO-R2-{tag}", source="intake", ship_to="MIDC, Mumbai, MH")
                assert (p1, s1) == ("P01", "rule")
                assert (p2, s2) == ("P02", "rule")

                # 2. Verify scm.inventory_lots upsert & supplier_delay superseding inside rolled-back tx
                run_id = f"ORCH-RB-{tag}"
                cur.execute(
                    """
                    INSERT INTO scm.order_orchestration_runs (run_id, order_id, plant_id, state)
                    VALUES (%s, %s, 'P01', 'inventory_resolved');
                    """,
                    (run_id, f"SO-RB-{tag}"),
                )
                lot = build_item_lots(
                    order_id=f"SO-RB-{tag}",
                    order_item_id="1",
                    product_id="PRD-001",
                    origin_wh="W02",
                    bom_id="BOM-001",
                    l1_qty=Decimal(10),
                )[0]
                cur.execute(
                    """
                    INSERT INTO scm.inventory_lots (
                        lot_id, run_id, order_id, order_item_id, product_id, qty, source, status, fg_origin_warehouse_id, next_agents
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb);
                    """,
                    (
                        lot["lot_id"], run_id, f"SO-RB-{tag}", lot["order_item_id"], lot["product_id"],
                        lot["qty"], lot["source"], lot["status"], lot["fg_origin_warehouse_id"], json.dumps(lot["next_agents"]),
                    ),
                )
                cur.execute("SELECT qty, status, next_agents FROM scm.inventory_lots WHERE lot_id = %s;", (lot["lot_id"],))
                lrow = cur.fetchone()
                assert float(lrow["qty"]) == 10.0
                assert lrow["status"] == "allocated"
                assert lrow["next_agents"] == ["transport"]

                if is_admin:
                    # Also test donor_reallocated dedupe constraint + ping-pong cooldown query inside rolled-back tx
                    dk = f"donor_reallocated:PROP-{tag}:SO-DON-{tag}"
                    cur.execute(
                        """
                        INSERT INTO scm.order_events (event_type, order_id, source, plant_id, dedupe_key, payload)
                        VALUES ('donor_reallocated', %s, 'dataset', 'P01', %s, '{}'::jsonb)
                        ON CONFLICT (dedupe_key) DO NOTHING;
                        """,
                        (f"SO-DON-{tag}", dk),
                    )
                    cur.execute(
                        """
                        INSERT INTO scm.order_events (event_type, order_id, source, plant_id, dedupe_key, payload)
                        VALUES ('donor_reallocated', %s, 'dataset', 'P01', %s, '{}'::jsonb)
                        ON CONFLICT (dedupe_key) DO NOTHING;
                        """,
                        (f"SO-DON-{tag}", dk),
                    )
                    cur.execute("SELECT COUNT(*) AS cnt FROM scm.order_events WHERE dedupe_key = %s;", (dk,))
                    assert int(cur.fetchone()["cnt"]) == 1

                # 3. Verify consumer supplier_delay handler supersedes pending_approval proposals cleanly
                class _NoClose:
                    def __init__(self, inner):
                        self._inner = inner

                    def __enter__(self):
                        return self

                    def __exit__(self, *a):
                        return False

                    def transaction(self):
                        return self._inner.transaction()

                    def cursor(self, **kw):
                        return self._inner.cursor(**kw)

                @contextmanager
                def _tx():
                    yield _NoClose(conn)

                cid = f"CONF-SUP-{tag}"
                pid = f"PROP-SUP-{tag}"
                cur.execute(
                    """
                    INSERT INTO scm.allocation_conflicts (conflict_id, plant_id, material_ids, order_ids, orderset_hash, trigger, status)
                    VALUES (%s, 'P01', ARRAY['MAT-0001'], ARRAY[%s], %s, 'test', 'proposal_ready');
                    """,
                    (cid, f"SO-RB-{tag}", f"hash-{tag}"),
                )
                cur.execute(
                    """
                    INSERT INTO scm.allocation_proposals (
                        proposal_id, conflict_id, status, options, recommended_option,
                        baselines, risk_signals, verifier_report, rationale, mode, expires_at
                    )
                    VALUES (
                        %s, %s, 'pending_approval', '[]'::jsonb, 'O0',
                        '{}'::jsonb, '[]'::jsonb, '{"verified": true}'::jsonb, 'test', 'deterministic', now() + interval '4 hours'
                    );
                    """,
                    (pid, cid),
                )
                with (
                    patch.object(consumer, "get_inv_connection", _tx),
                    patch.object(state_machine, "get_inv_connection", _tx),
                    patch.object(consumer, "detect_conflicts", return_value=[]),
                    patch.object(allocation_approval, "get_inv_connection", _tx),
                ):
                    res = consumer.process_claimed_event(
                        {
                            "event_id": 999999,
                            "event_type": "supplier_delay",
                            "plant_id": "P01",
                            "material_id": "MAT-0001",
                            "dedupe_key": f"sup:{tag}",
                        },
                        no_llm=True,
                    )
                assert pid in res["superseded_proposals"]
                cur.execute("SELECT status FROM scm.allocation_proposals WHERE proposal_id = %s;", (pid,))
                assert cur.fetchone()["status"] == "superseded"


@pytest.mark.skipif(not _admin_or_inv_dsn()[1], reason="ADMIN_DATABASE_URL not set; skipping full rolled-back approval E2E test.")
def test_db_rolled_back_approve_donor_rerun_idempotency_and_pingpong():
    """Verify inside force_rollback=True:
    1) approve_proposal enqueues exactly ONE donor_reallocated event per displaced donor.
    2) Repeated approve_proposal returns idempotent=True and adds zero extra donor_reallocated rows.
    3) consumer.process_claimed_event handles donor_reallocated by re-running the donor order cleanly.
    4) Ping-pong cooldown prevents the recipient from acting as donor for the displaced donor.
    """
    from src.agent import allocation_agent, inventory_agent
    from src.agents.planning import provider as planning_mod
    from src.agents.rfq import agent as rfq_agent_mod
    from src.agents.rfq import lead_time_model as rfq_lt_mod
    from src.agents.transport import agent as tr_agent_mod
    from src.agents.transport import stats_model as tr_stats_mod
    from src.engine import conflict_detector
    from src.engine.inventory_engine import current_plant_date
    from src.mcp_servers import allocation_server, inventory_server, rfq_server
    from src.orchestrator import batching, date_proposal
    from src.services import allocation_approval, ladder_service

    admin_dsn, _ = _admin_or_inv_dsn()
    assert admin_dsn is not None
    tag = uuid.uuid4().hex[:6].upper()
    today = current_plant_date("P01")
    donor_oid = f"SO-PPDON-{tag}"
    recip_oid = f"SO-PPREC-{tag}"

    with psycopg.connect(admin_dsn, keepalives=1, keepalives_idle=15, keepalives_interval=5, keepalives_count=5) as conn:
        with conn.transaction(force_rollback=True):

            class _NoClose:
                def __init__(self, inner):
                    self._inner = inner

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def transaction(self):
                    return self._inner.transaction()

                def cursor(self, **kw):
                    return self._inner.cursor(**kw)

            @contextmanager
            def _tx():
                yield _NoClose(conn)

            with conn.cursor(row_factory=dict_row) as cur:
                # Seed FG stock bucket on PRD-001 (0 free FG before adding donor's 20 soft-reserved inside rolled-back tx)
                cur.execute("SELECT fg_stock_id FROM scm.finished_goods_stock WHERE product_id = 'PRD-001' AND plant_id = 'P01' LIMIT 1;")
                fg_sid = int(cur.fetchone()["fg_stock_id"])
                cur.execute(
                    "UPDATE scm.finished_goods_stock SET on_hand = allocated + reserved + blocked + qc_hold + 20, reserved = reserved + 20 WHERE fg_stock_id = %s;",
                    (fg_sid,),
                )
                cur.execute(
                    """
                    INSERT INTO scm.customer_orders (
                        order_id, customer_id, requested_date, total_amount,
                        status, priority, plant_id, tenant_id, is_synthetic, created_at, updated_at
                    )
                    VALUES
                        (%s, 'CUS-0001', %s, 50000, 'confirmed', 'low', 'P01', 'T001', TRUE, now(), now()),
                        (%s, 'CUS-0003', %s, 2000000, 'confirmed', 'high', 'P01', 'T001', TRUE, now(), now());
                    """,
                    (donor_oid, today + timedelta(days=28), recip_oid, today + timedelta(days=2)),
                )
                cur.execute(
                    """
                    INSERT INTO scm.customer_order_items (
                        item_id, order_id, product_id, quantity, unit_price, uom, line_status, tenant_id, plant_id, created_at, updated_at
                    )
                    VALUES
                        (%s, %s, 'PRD-001', 20, 2500, 'PC', 'open', 'T001', 'P01', now(), now()),
                        (%s, %s, 'PRD-001', 20, 100000, 'PC', 'open', 'T001', 'P01', now(), now());
                    """,
                    (f"ITM-{donor_oid}", donor_oid, f"ITM-{recip_oid}", recip_oid),
                )
                cur.execute(
                    """
                    INSERT INTO scm.fg_reservations (
                        reservation_id, order_id, order_item_id, fg_stock_id, quantity,
                        reservation_type, expires_at, plant_id, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, 20, 'soft', now() + interval '7 days', 'P01', now(), now());
                    """,
                    (f"FGR-PP-{tag}", donor_oid, f"ITM-{donor_oid}", fg_sid),
                )
                cur.execute(
                    """
                    INSERT INTO scm.order_events (
                        event_type, order_id, source, plant_id, dedupe_key, payload
                    )
                    VALUES ('order_created', %s, 'dataset', 'P01', %s, '{}'::jsonb)
                    RETURNING *;
                    """,
                    (recip_oid, f"order_created:{recip_oid}"),
                )
                recip_ev = dict(cur.fetchone())

            with (
                patch.object(inventory_server, "get_inv_connection", _tx),
                patch.object(inventory_agent, "get_inv_connection", _tx),
                patch.object(conflict_detector, "get_inv_connection", _tx),
                patch.object(batching, "get_inv_connection", _tx),
                patch.object(allocation_approval, "get_inv_connection", _tx),
                patch.object(allocation_agent, "get_inv_connection", _tx),
                patch.object(allocation_server, "get_inv_connection", _tx),
                patch.object(state_machine, "get_inv_connection", _tx),
                patch.object(consumer, "get_inv_connection", _tx),
                patch.object(tr_agent_mod, "get_inv_connection", _tx),
                patch.object(tr_stats_mod, "get_inv_connection", _tx),
                patch.object(planning_mod, "get_inv_connection", _tx),
                patch.object(rfq_server, "get_inv_connection", _tx),
                patch.object(rfq_agent_mod, "get_inv_connection", _tx),
                patch.object(rfq_lt_mod, "get_inv_connection", _tx),
                patch.object(date_proposal, "get_inv_connection", _tx),
            ):
                # 1. Run orchestrator on recipient -> produces L2 proposal PROP-L2-*
                res_rec = consumer.process_claimed_event(
                    recip_ev,
                    no_llm=True,
                    as_of_date=today,
                )
                assert res_rec["orchestration_state"] == "awaiting_planner_approval"
                rec_detail = state_machine.get_orchestration_run_detail(recip_oid)
                prop_id = rec_detail["pending_proposal_ids"][0]

                # 2. Approve proposal -> enqueues donor_reallocated once; repeat approve is idempotent
                ap1 = allocation_approval.approve_proposal(prop_id, "O1", "planner-qa", "Approved Tier", as_of_date=today)
                assert ap1["status"] == "approved"
                assert len(ap1["donor_rerun_events"]) == 1
                assert ap1["donor_rerun_events"][0]["order_id"] == donor_oid

                ap2 = allocation_approval.approve_proposal(prop_id, "O1", "planner-qa", "Duplicate click", as_of_date=today)
                assert ap2["idempotent"] is True

                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute(
                        "SELECT * FROM scm.order_events WHERE dedupe_key = %s;",
                        (f"donor_reallocated:{prop_id}:{donor_oid}",),
                    )
                    ev_rows = cur.fetchall()
                    assert len(ev_rows) == 1
                    donor_ev = dict(ev_rows[0])

                    # 3. Ping-pong check inside DB: donor_oid sees recip_oid in _load_cooldown_blocked_donors
                    blocked = ladder_service._load_cooldown_blocked_donors(cur, donor_oid, 24)
                    assert recip_oid in blocked

                # 4. Consume donor_reallocated -> donor order re-runs cleanly through ladder + lots
                d_rerun = consumer.process_claimed_event(donor_ev, no_llm=True, as_of_date=today)
                assert d_rerun["event_type"] == "donor_reallocated"
                assert d_rerun["order_id"] == donor_oid
                # Donor re-runs PRD-001 qty=20 against S3 free RM -> capacity achievable -> transport(plan) -> ready_for_review
                assert d_rerun["orchestration_state"] == "ready_for_review"

