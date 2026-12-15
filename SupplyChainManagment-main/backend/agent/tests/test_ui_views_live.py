"""UI screen endpoints against the real database (read-only). Run with DATABASE_URL / INVENTORY_DATABASE_URL set."""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.platform.auth import Principal, Role
from src.platform.db import Page, fetch_all, fetch_one
from src.services import ui_views

ADMIN = Principal(subject="t", name="Test", roles=frozenset({Role.ADMIN}))


def test_dashboard_stages_add_up_to_open_orders():
    s = ui_views.dashboard_summary(ADMIN)
    assert s["open_orders"] == sum(x["orders"] for x in s["orders_by_stage"])
    assert s["awaiting_my_approval"] == sum(s["approvals_by_type"].values())
    assert s["shipments_in_transit"] >= 0 and s["material_shortages"]["open_alerts"] >= 0


def test_every_order_gets_a_stage_except_declined_or_cancelled():
    row = fetch_one(
        f"SELECT COUNT(*) FILTER (WHERE stage IS NULL AND status NOT IN ('declined', 'cancelled')) AS missing, "
        f"COUNT(*) FILTER (WHERE stage IS NOT NULL AND status IN ('declined', 'cancelled')) AS wrong "
        f"FROM ({ui_views.ORDERS_WITH_STAGE_SQL}) s;"
    )
    assert row == {"missing": 0, "wrong": 0}


def test_quote_landed_cost_matches_its_parts():
    rfq = fetch_one("SELECT rfq_id FROM scm.rfqs ORDER BY rfq_id LIMIT 1;")
    if not rfq:
        pytest.skip("no RFQs")
    for q in ui_views.get_rfq(rfq["rfq_id"])["quotes"]:
        parts = Decimal(str(q["unit_price_inr"])) + Decimal(str(q["freight_inr"])) + Decimal(str(q["duty_tax_inr"]))
        assert abs(parts - Decimal(str(q["landed_cost_inr"]))) <= Decimal("0.02"), q


def test_po_mismatch_flag_matches_the_database():
    rows, _ = ui_views.list_purchase_orders(page=Page(limit=200, offset=0))
    flagged = {r["po_id"] for r in rows if r["total_mismatch"]}
    expected = {r["po_id"] for r in fetch_all(
        "SELECT po.po_id FROM scm.purchase_orders po JOIN (SELECT po_id, SUM(quantity * unit_price) t "
        "FROM scm.purchase_order_lines GROUP BY 1) l USING (po_id) "
        "WHERE ABS(po.total_cost - l.t) > 0.005 * GREATEST(l.t, 1);")}
    assert flagged <= expected


def test_unknown_ids_are_404():
    from src.platform.errors import AppError

    for fn, arg in ((ui_views.stock_check, "NOPE"), (ui_views.fulfilment, "NOPE"), (ui_views.get_purchase_order, "NOPE"),
                    (ui_views.get_rfq, "NOPE"), (ui_views.get_goods_receipt, "NOPE")):
        with pytest.raises(AppError) as e:
            fn(arg)
        assert e.value.code == "NOT_FOUND"
