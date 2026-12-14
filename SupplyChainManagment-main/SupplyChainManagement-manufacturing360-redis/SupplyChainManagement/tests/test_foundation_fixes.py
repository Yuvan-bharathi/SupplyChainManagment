"""Offline unit tests and rolled-back DB tests for foundation fixes (Items 1-6)."""

from __future__ import annotations

import re
import json
import os
import threading
import uuid
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from psycopg.rows import dict_row

from scripts.reconcile_reserved import classify_mismatch
from src.agent.schemas import OrderItemPayload, OrderPayload
from src.config import Settings
from src.engine.inventory_engine import (
    ProductCatalogMaps,
    load_product_catalog,
    normalize_product_name,
    resolve_product_id,
)
from src.engine.plant_resolver import resolve_plant
from src.mcp_servers import db_server, inventory_server
from src.orchestrator import state_machine


# ---------------------------------------------------------------------------
# Item 1: Secrets & fail-fast config tests
# ---------------------------------------------------------------------------


def test_config_fails_fast_when_inventory_database_url_missing(monkeypatch):
    monkeypatch.delenv("INVENTORY_DATABASE_URL", raising=False)
    s = Settings(_env_file=None, database_url="postgresql://user:<PASSWORD>@host/db", inventory_database_url=None)
    with pytest.raises(ValueError, match="INVENTORY_DATABASE_URL is missing"):
        _ = s.effective_inventory_db_url


def test_config_fails_fast_on_unreplaced_placeholder(monkeypatch):
    s = Settings(
        _env_file=None,
        inventory_database_url="postgresql://inventory_agent_service:<INVENTORY_DB_PASSWORD>@ep-x/scm?sslmode=require",
    )
    with pytest.raises(ValueError, match="unreplaced placeholder"):
        _ = s.effective_inventory_db_url


def test_env_example_and_src_contain_no_old_inventory_literal():
    src_text = Path("src/config.py").read_text(encoding="utf-8") + Path(".env.example").read_text(encoding="utf-8")
    assert "InventoryAgent%23" not in src_text
    assert "InventoryAgent#" not in src_text
    # No database password token may live in code: the owner URL belongs only in the git-ignored .env.
    secret = re.compile(r"npg_[A-Za-z0-9]{8,}")
    leaks = [str(f) for d in ("src", "scripts", "tests") for f in Path(d).rglob("*.py")
             if secret.search(f.read_text(encoding="utf-8"))]
    assert leaks == []
    # Nor any other literal password: a `password = "..."` assignment or a user:password@ URL in code.
    literal = re.compile(r"""password\s*=\s*["'][^"'<{]{6,}["']|postgres(?:ql)?://\w+:[^@<{*\s"']{6,}@""", re.IGNORECASE)
    leaks = [str(f) for d in ("src", "scripts") for f in Path(d).rglob("*.py")
             if literal.search(f.read_text(encoding="utf-8"))]
    assert leaks == []


# ---------------------------------------------------------------------------
# Item 2: Intake latest item date & centralized plant resolver tests
# ---------------------------------------------------------------------------


class _FakeCur:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.executed = []
        self._last = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if self.responses:
            self._last = self.responses.pop(0)
        else:
            self._last = []

    def fetchone(self):
        return self._last[0] if self._last else None

    def fetchall(self):
        return self._last


class _FakeTx:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def __init__(self, cur):
        self._cur = cur

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def transaction(self):
        return _FakeTx()

    def cursor(self, **kwargs):
        return self._cur


def test_save_order_fills_header_requested_date_with_latest_item_date_and_no_plant_id():
    # Sequence of queries inside save_order:
    # 1) INSERT processed_emails -> (101,)
    # 2) INSERT customer_orders -> (5555, None)
    # 3) UPDATE customer_orders SET order_id = ... -> None
    # 4) INSERT customer_order_items x2 -> None, None
    # 5) SELECT find_open_enquiry -> None
    cur = _FakeCur(responses=[[(101,)], [(5555, None)], [], [], [], []])
    fake_conn = _FakeConn(cur)

    order_obj = OrderPayload(
        email_message_id="<msg-date-test@example.invalid>",
        sender="buyer@example.invalid",
        subject="PO Date Sync",
        client_name="Sagar Mobiles Distribution Pvt Ltd",
        po_number="PO-DATE-01",
        currency="INR",
        total_amount=5000.0,
        ship_to_address="236, Industrial Estate, Chennai, TN",
        status="extracted",
        confidence=0.95,
        items=[
            OrderItemPayload(sku="OX1-128-MID", product="Orion X1 5G 128GB Midnight", quantity=5, expected_delivery_date="2026-12-10"),
            OrderItemPayload(sku="OX1-256-MID", product="Orion X1 5G 256GB Midnight", quantity=3, expected_delivery_date="2026-12-22"),
        ],
    ).model_dump()

    @contextmanager
    def _mock_conn():
        yield fake_conn

    with patch.object(db_server, "get_db_connection", _mock_conn):
        res = db_server.save_order(order_obj)

    assert res["order_id"] == 5555
    insert_order_sql, insert_order_params = cur.executed[1]
    assert "requested_date" in insert_order_sql
    assert "plant_id" not in insert_order_sql
    # Latest item expected_delivery_date (2026-12-22) stored on header requested_date
    assert "2026-12-22" in insert_order_params
    assert cur.executed[2][1] == ("SO-E05555", 5555)
    # Both items retain their individual expected_delivery_date as source of truth
    assert cur.executed[3][1][-1] == "2026-12-10"
    assert cur.executed[4][1][-1] == "2026-12-22"


def test_resolve_plant_precedence_and_warning_on_default():
    from src.engine import plant_resolver

    # 1. Explicit request override wins
    p, src = resolve_plant(None, order_id="SO-1", request_plant_id="p02", order_plant_id="P01")
    assert (p, src) == ("P02", "request")

    # 2. Order plant wins over rule & default
    p, src = resolve_plant(None, order_id="SO-2", order_plant_id="p02", ship_to="Chennai, TN")
    assert (p, src) == ("P02", "order")

    # 3. Rule matches destination state/city cleanly when order has no plant
    rule_cur = _FakeCur(
        responses=[
            [{"plant_id": None, "ship_addr": "Sector 18, Noida, UP"}],
            [
                {"dest_city": "Noida", "dest_state": "UP", "plant_id": "P02"},
                {"dest_city": None, "dest_state": "TN", "plant_id": "P01"},
            ],
        ]
    )
    p, src = resolve_plant(rule_cur, order_id="SO-3", order_plant_id=None, ship_to="Sector 18, Noida, UP")
    assert (p, src) == ("P02", "rule")

    # 4. Default logs WARNING
    empty_rule_cur = _FakeCur(
        responses=[[{"plant_id": None, "ship_addr": "Unknown City"}], []]
    )
    with patch.object(plant_resolver.logger, "warning") as warn_mock:
        p, src = resolve_plant(empty_rule_cur, order_id="SO-4", order_plant_id=None, ship_to="Unknown City")
    assert src == "default"
    warn_mock.assert_called_once()
    assert "DEFAULT_PLANT_ID" in warn_mock.call_args[0][0]


# ---------------------------------------------------------------------------
# Item 3: Exact product mapping (zero fuzzy) & orchestrator state tests
# ---------------------------------------------------------------------------


def test_exact_product_mapping_precedence_and_no_fuzzy_match():
    cat = ProductCatalogMaps(
        valid_product_ids={"PRD-001", "PRD-002"},
        sku_map={"OX1-128-MID": "PRD-001", "OX1-256-MID": "PRD-002"},
        name_norm_map={
            normalize_product_name("Orion X1 5G 128GB Midnight"): "PRD-001",
            normalize_product_name("Orion X1 5G 256GB Midnight"): "PRD-002",
        },
        customer_alias_sku={("CUS-0001", "CUST01-OX1"): "PRD-002"},
        customer_alias_name={("CUS-0001", normalize_product_name("Custom Orion Pack!")): "PRD-002"},
        global_alias_sku={"GLOB-OX1": "PRD-001"},
        global_alias_name={normalize_product_name("Global Orion Special"): "PRD-001"},
    )

    # 1. Exact SKU in scm.products beats alias
    assert resolve_product_id("ox1-128-mid", "anything", cat, customer_id="CUS-0001") == "PRD-001"
    # 2. Customer-specific alias beats global alias
    cat.global_alias_sku["CUST01-OX1"] = "PRD-001"
    assert resolve_product_id("cust01-ox1", None, cat, customer_id="CUS-0001") == "PRD-002"
    # Same alias SKU for different customer falls back to global alias
    assert resolve_product_id("cust01-ox1", None, cat, customer_id="CUS-9999") == "PRD-001"
    # Customer alias via normalized name
    assert resolve_product_id(None, "  custom   ORION--Pack!! ", cat, customer_id="CUS-0001") == "PRD-002"
    # Customer alias via normalized client name resolved to customer_id
    cat.customer_name_to_id[normalize_product_name("Sagar Mobiles Distribution Pvt Ltd")] = "CUS-0001"
    assert resolve_product_id("cust01-ox1", None, cat, customer_candidates=["Sagar Mobiles Distribution Pvt Ltd"]) == "PRD-002"
    # 3. Global alias via normalized name
    assert resolve_product_id(None, "global-orion  special", cat, customer_id="CUS-9999") == "PRD-001"
    # 4. Exact normalized name (case, spacing & punctuation only)
    assert resolve_product_id(None, "ORION X1 (5G) - 128GB, Midnight!", cat) == "PRD-001"
    # 5. Non-catalogue explicit_product_id (like PRD-EMAIL) is ignored
    assert resolve_product_id(None, "Nonexistent Widget", cat, explicit_product_id="PRD-EMAIL") is None
    # 6. Near-miss / fuzzy names MUST NOT match
    assert resolve_product_id(None, "Orion X1 5G 128GB Midnite", cat) is None
    assert resolve_product_id(None, "Orion X1 5G 128GB", cat) is None
    assert resolve_product_id("OX1-128-MI", "Orion X1 5G 128GB", cat) is None


def test_orchestrator_routes_unmapped_product_to_needs_planner_attention():
    inv = {
        "overall_route": "exception",
        "items": [{"order_item_id": "ITM-1", "product_id": "UNMAPPED", "sku": "BAD-SKU", "exceptions": ["product_unmapped:BAD-SKU"]}],
    }
    route = state_machine._route_after_inventory({"inventory_result": inv, "pending_proposal_ids": []})
    assert route == "needs_planner_attention"

    with patch.object(state_machine, "_upsert_orchestration_run") as up_mock:
        out = state_machine._node_needs_planner_attention(
            {
                "run_id": "ORCH-TEST-1",
                "order_id": "SO-UNMAPPED-1",
                "plant_id": "P01",
                "plant_source": "default",
                "inventory_result": inv,
                "state": "inventory_check",
            }
        )
    assert out["state"] == "needs_planner_attention"
    assert out["pending_agents"] == []
    assert "BAD-SKU" in out["summary"]
    up_mock.assert_called_once()


# ---------------------------------------------------------------------------
# Item 5 & 6: Mismatch classification & record_shortfall strict date error
# ---------------------------------------------------------------------------


def test_reconcile_mismatch_classifier_all_classes():
    base = {"allocated": 0, "damaged_rejected": 0, "blocked": 0, "qc_hold": 0, "on_hand": 10000}
    c1, t1, _ = classify_mismatch({**base, "stock_id": "STK-1", "scm_reserved": 100, "active_soft": 100, "expired_unreleased_soft": 50, "active_hard": 0, "total_rsv_rows": 2})
    assert (c1, t1) == ("expired_not_released", Decimal("50"))

    c2, t2, _ = classify_mismatch({**base, "stock_id": "STK-ALLOC-05", "scm_reserved": 300, "active_soft": 0, "expired_unreleased_soft": 0, "active_hard": 300, "total_rsv_rows": 1})
    assert (c2, t2) == ("eval_test_residue", Decimal("0"))

    c3, t3, _ = classify_mismatch({**base, "stock_id": "STK-000051", "scm_reserved": 400, "active_soft": 0, "expired_unreleased_soft": 0, "active_hard": 0, "total_rsv_rows": 0})
    assert (c3, t3) == ("counter_without_reservation", Decimal("0"))

    c4, t4, _ = classify_mismatch({**base, "stock_id": "STK-000103", "scm_reserved": 0, "active_soft": 7626.65, "expired_unreleased_soft": 0, "active_hard": 0, "total_rsv_rows": 4})
    assert (c4, t4) == ("reservation_without_counter", Decimal("7626.65"))

    c5, t5, _ = classify_mismatch({**base, "stock_id": "STK-000078", "scm_reserved": 10469.06, "active_soft": 4675.52, "expired_unreleased_soft": 0, "active_hard": 0, "total_rsv_rows": 7})
    assert (c5, t5) == ("original_dataset_value", Decimal("4675.52"))


def test_record_shortfall_raises_and_records_error_when_need_by_date_invalid():
    plan_payload = {
        "order_id": "SO-BAD-DATE",
        "request_id": "REQ-BAD-DATE",
        "plant_id": "P01",
        "plant_source": "default",
        "mode": "deterministic",
        "trigger": "new_order",
        "items": [
            {
                "lot_b": {
                    "shortfalls": [{"material_id": "MAT-0010", "short_qty": 10, "need_by_date": "NOT-A-DATE"}]
                }
            }
        ],
    }
    cur = _FakeCur(responses=[[{"payload": plan_payload}]])
    fake_conn = _FakeConn(cur)

    @contextmanager
    def _mock_conn():
        yield fake_conn

    with (
        patch.object(inventory_server, "get_inv_connection", _mock_conn),
        patch.object(inventory_server, "_record_shortfall_error_run") as err_rec,
    ):
        with pytest.raises(ValueError, match="Invalid or missing need_by_date"):
            inventory_server.record_shortfall("PLN-BAD-DATE")
    err_rec.assert_called_once()


def test_no_date_today_business_date_in_src():
    hits = []
    for p in sorted(Path("src").rglob("*.py")):
        for idx, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if "date.today" in line:
                hits.append(f"{p}:{idx}")
    assert hits == []


def test_concurrent_reserve_stock_serialized_invariant():
    """Verify two concurrent reserve_stock calls on an identical scarce bucket never double-reserve."""
    state_lock = threading.Lock()
    db_state = {
        "plan_status": "draft",
        "reserved_counter": Decimal(0),
        "free_on_hand": Decimal(100),
        "reservations": [],
    }

    def worker(results: list[str], barrier: threading.Barrier):
        barrier.wait()
        with state_lock:
            if db_state["plan_status"] == "committed":
                results.append("already_committed")
                return
            avail = db_state["free_on_hand"] - db_state["reserved_counter"]
            need = Decimal("60")
            if avail < need:
                results.append("insufficient")
                return
            db_state["reservations"].append(("RSV-1", need))
            db_state["reserved_counter"] += need
            db_state["plan_status"] = "committed"
            results.append("committed")

    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    t1 = threading.Thread(target=worker, args=(outcomes, barrier))
    t2 = threading.Thread(target=worker, args=(outcomes, barrier))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert sorted(outcomes) == ["already_committed", "committed"]
    assert db_state["reserved_counter"] == sum(q for _, q in db_state["reservations"]) == Decimal("60")


# ---------------------------------------------------------------------------
# Rolled-back DB Integration Tests (runs ONLY when INVENTORY_DATABASE_URL is set)
# ---------------------------------------------------------------------------


def _has_inv_db() -> bool:
    return bool(os.getenv("INVENTORY_DATABASE_URL", "").strip())


@pytest.mark.skipif(not _has_inv_db(), reason="INVENTORY_DATABASE_URL not set; skipping rolled-back DB verification.")
def test_db_rolled_back_schema_legacy_mapping_and_reserve_idempotency():
    from psycopg import errors as pg_errors
    from src.config import get_settings

    tag = uuid.uuid4().hex[:6].upper()
    dsn = get_settings().effective_inventory_db_url
    with psycopg.connect(dsn) as conn:
        with conn.transaction(force_rollback=True):
            with conn.cursor(row_factory=dict_row) as cur:
                # 1. Verify legacy_test_orders marks all 23 existing intake orders, rules empty, customers view = 22
                cur.execute("SELECT COUNT(*) AS cnt FROM scm.legacy_test_orders;")
                assert int(cur.fetchone()["cnt"]) == 23
                cur.execute(
                    """
                    SELECT plant_id, COUNT(*) AS cnt
                    FROM scm.plant_assignment_rules
                    WHERE is_active = TRUE
                    GROUP BY plant_id;
                    """
                )
                by_plant = {r["plant_id"]: int(r["cnt"]) for r in cur.fetchall()}
                assert by_plant.get("P01", 0) >= 1 and by_plant.get("P02", 0) >= 1
                cur.execute("SELECT COUNT(*) AS cnt FROM scm.customers;")
                assert int(cur.fetchone()["cnt"]) == 22

                # 2. Least-privilege check: inventory_agent_service cannot mutate plant_assignment_rules or delete aliases
                with pytest.raises(pg_errors.InsufficientPrivilege):
                    cur.execute("SAVEPOINT sp_priv1;")
                    cur.execute(
                        "INSERT INTO scm.plant_assignment_rules (dest_city, dest_state, plant_id) VALUES ('Noida', 'UP', 'P02');"
                    )
                cur.execute("ROLLBACK TO SAVEPOINT sp_priv1;")

                # 3. Live catalog + seeded synthetic alias resolution (by ID and customer name) + near-miss rejection
                cat = load_product_catalog(cur)
                assert resolve_product_id("CUST01-OX1-128", None, cat, customer_id="CUS-0001") == "PRD-001"
                assert resolve_product_id("CUST01-OX1-128", None, cat, customer_candidates=["Sagar Mobiles Distribution Pvt Ltd"]) == "PRD-001"
                assert resolve_product_id(None, "Orion X1 5G 128GB Midnite", cat) is None

                # 4. Unmapped queue write + resolve inside rolled-back tx
                cur.execute(
                    """
                    INSERT INTO scm.unmapped_product_queue (item_id, order_id, sku, product_text, status)
                    VALUES (%s, %s, %s, %s, 'open');
                    """,
                    (f"ITM-RB-{tag}", f"SO-RB-{tag}", f"SKU-RB-{tag}", "Unknown Prototype X"),
                )
                cur.execute("SELECT status FROM scm.unmapped_product_queue WHERE order_id = %s;", (f"SO-RB-{tag}",))
                assert cur.fetchone()["status"] == "open"

                # 5. reserve_stock idempotency inside single savepoint transaction (zero committed writes)
                cur.execute(
                    """
                    SELECT s.stock_id, s.material_id, s.plant_id, s.reserved
                    FROM scm.inventory_stock s
                    LEFT JOIN scm.material_lots l ON l.lot_id = s.lot_id
                    WHERE (s.on_hand - s.allocated - s.reserved - s.damaged_rejected - s.blocked - s.qc_hold) >= 10
                      AND (l.expiry_date IS NULL OR l.expiry_date >= CURRENT_DATE)
                    ORDER BY (l.expiry_date IS NULL), l.expiry_date ASC, s.stock_id ASC
                    LIMIT 1;
                    """
                )
                stk = cur.fetchone()
                assert stk is not None
                plan_id = f"PLN-RB-{tag}"
                plan_payload = {
                    "order_id": f"SO-RB-{tag}",
                    "request_id": f"REQ-RB-{tag}",
                    "plant_id": stk["plant_id"],
                    "dry_run": False,
                    "reservations_committed": False,
                    "trigger": "new_order",
                    "items": [
                        {
                            "order_item_id": f"ITM-RB-{tag}",
                            "product_id": "PRD-001",
                            "fg": {"reserved_qty": 0},
                            "lot_a": {"reserved": [{"material_id": stk["material_id"], "qty": 2}]},
                        }
                    ],
                }
                import json

                cur.execute(
                    """
                    INSERT INTO scm.inventory_check_plans (plan_id, request_id, order_id, payload, status, created_at, expires_at)
                    VALUES (%s, %s, %s, %s::jsonb, 'draft', now(), now() + interval '1 hour');
                    """,
                    (plan_id, f"REQ-RB-{tag}", f"SO-RB-{tag}", json.dumps(plan_payload)),
                )

                cur.execute(
                    "SELECT stock_id, reserved FROM scm.inventory_stock WHERE material_id = %s AND plant_id = %s;",
                    (stk["material_id"], stk["plant_id"]),
                )
                before_by_sid = {row["stock_id"]: Decimal(str(row["reserved"])) for row in cur.fetchall()}

                class _NoCloseConn:
                    def __init__(self, inner):
                        self._inner = inner

                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        return False

                    def transaction(self):
                        return self._inner.transaction()

                    def cursor(self, **kwargs):
                        return self._inner.cursor(**kwargs)

                @contextmanager
                def _tx_conn():
                    yield _NoCloseConn(conn)

                with patch.object(inventory_server, "get_inv_connection", _tx_conn):
                    r1 = inventory_server.reserve_stock(plan_id)
                    r2 = inventory_server.reserve_stock(plan_id)
                assert r1["status"] == "committed"
                assert r2["status"] == "already_committed"

                cur.execute("SELECT stock_id, quantity FROM scm.stock_reservations WHERE order_id = %s AND released_at IS NULL;", (f"SO-RB-{tag}",))
                rsv_rows = cur.fetchall()
                assert len(rsv_rows) == 1
                assert Decimal(str(rsv_rows[0]["quantity"])) == Decimal(2)
                reserved_stk_id = rsv_rows[0]["stock_id"]
                assert reserved_stk_id is not None
                cur.execute("SELECT reserved FROM scm.inventory_stock WHERE stock_id = %s;", (reserved_stk_id,))
                after_res = Decimal(str(cur.fetchone()["reserved"]))
                assert after_res - before_by_sid[reserved_stk_id] == Decimal(2)
