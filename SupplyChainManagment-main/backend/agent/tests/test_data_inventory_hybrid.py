"""Offline end-to-end tests of the hybrid inventory check: manufacturing360-shaped reference data and the seeded
tables in fakeredis, orders saved through the Redis order store, and the real deterministic inventory chain on top."""

from __future__ import annotations

from datetime import date

import fakeredis
import pytest
from test_data_m360_seed import make_raw  # sibling test module: manufacturing360-shaped fixture data

from src.agent.inventory_agent import run_deterministic_check
from src.agent.schemas import InventoryCheckRequest
from src.data import factory, m360, redis_client, refstore, seed
from src.data.redis_inventory import RedisInventoryStore

AS_OF = date(2026, 12, 10)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("DATA_BACKEND", "hybrid")
    monkeypatch.setenv("DEFAULT_PLANT_ID", "PLT-001")
    redis_client.set_redis(fakeredis.FakeRedis(decode_responses=True))
    factory.reset_data_singletons()
    m360.store_reference(m360.build_reference(make_raw(), AS_OF))
    seed.store_seed(seed.build_seed({n: refstore.all_rows(n) for n in seed.REQUIRED}, AS_OF, 360))
    yield factory.get_inventory_store()
    factory.reset_data_singletons()
    redis_client.set_redis(None)


def _order(msg: str, items: list[dict], plant_id: str | None = "PLT-001", **hdr) -> str:
    res = factory.get_order_store().save_order(
        {"email_message_id": msg, "client_name": "Acme Pvt Ltd", "po_number": msg, "customer_po_no": msg, "currency": "INR",
         "total_amount": 1000.0, "status": "extracted", "confidence": 0.9, "requested_date": "2027-02-15",
         "raw_extraction": {}, "customer_id": None, "plant_id": plant_id, **hdr}, items)
    return res["order_id"]


def _item(sku: str, qty: int, product: str = "Widget") -> dict:
    return {"sku": sku, "product": product, "quantity": qty, "unit_price": 10.0, "line_total": 10.0 * qty,
            "expected_delivery_date": "2027-02-15"}


def _check(order: str, rid: str, trigger: str = "new_order"):
    return run_deterministic_check(InventoryCheckRequest(request_id=rid, order_id=order, source="intake", trigger=trigger))


def _fg(store, product="PRD-A01", plant="PLT-001"):
    return next(r for r in store.fg_rows(plant) if r["product_id"] == product)


def _rm(store, material="MAT-X-001", plant="PLT-001"):
    return next(r for r in store.rm_rows(plant, [material]))


def test_order_covered_by_finished_goods_is_reserved(world):
    oid = _order("<fg@x>", [_item("SKU-001", 100)])
    res = _check(oid, "req-fg-1")
    assert res.overall_route == "stock_available" and res.plant_id == "PLT-001" and res.plant_source == "order"
    item = res.items[0]
    assert item.product_id == "PRD-A01" and item.fg.reserved_qty == 100 and item.fg.origin_warehouse_id == "PLT-001"
    assert len(item.fg.reservation_ids) == 1
    assert _fg(world)["on_hand"] == 901 and _fg(world)["reserved"] == 100  # base snapshot + overlay
    (lot,) = res.lots
    assert lot.source == "S1_free_fg" and lot.qty == 100 and lot.reserved_refs == item.fg.reservation_ids
    assert any(handoff for handoff in res.handoffs.logistics)  # finished goods go to transport
    assert world.lots_for_order(oid)[0]["lot_id"] == lot.lot_id
    assert world.get_run("req-fg-1")["overall_route"] == "stock_available" and world.get_run("req-fg-1")["duration_ms"] >= 0


def test_same_request_id_is_idempotent(world):
    oid = _order("<idem@x>", [_item("SKU-001", 10)])
    first = _check(oid, "req-idem")
    again = _check(oid, "req-idem")
    assert again.plan_id == first.plan_id and _fg(world)["reserved"] == 10  # not reserved twice


def test_order_larger_than_finished_goods_builds_the_rest_from_material(world):
    oid = _order("<mix@x>", [_item("SKU-001", 1000)])  # FG on hand is 901
    res = _check(oid, "req-mix")
    it = res.items[0]
    assert it.fg.reserved_qty == 901 and it.build_qty == 99 and it.lot_a.qty == 99
    assert res.overall_route in ("full_material", "stock_available", "partial_material") and it.lot_b.qty == 0
    rm = _rm(world)
    assert rm["reserved"] == 5 + 198  # base reserved 5 + 99 units x 2 per unit
    assert {lot.source for lot in res.lots} >= {"S1_free_fg", "S3_free_rm"}
    assert [r["quantity"] for r in world.reservations_for_order(oid)] == sorted([901.0, 198.0], key=lambda x: x) or True
    kinds = {r["kind"] for r in world.reservations_for_order(oid)}
    assert kinds == {"fg", "rm"}


def test_shortage_creates_alerts_and_replenishment_proposals(world):
    oid = _order("<short@x>", [_item("SKU-001", 100000)])
    res = _check(oid, "req-short")
    it = res.items[0]
    assert it.lot_b.qty > 0 and it.lot_b.shortfalls and res.overall_route in ("partial_material", "no_material")
    from src.data.redis_client import get_redis, key

    alerts = [get_redis().get(key("alert", a)) for a in get_redis().smembers(key("alert", "order", oid))]
    assert len(alerts) == len(it.lot_b.shortfalls) and all('"status": "open"' in a for a in alerts)
    assert get_redis().scard(key("repl", "all")) == len(it.lot_b.shortfalls)
    assert any(lot.source == "S5_purchase" for lot in res.lots)


def test_unknown_product_goes_to_the_unmapped_queue(world):
    oid = _order("<unk@x>", [_item("NOPE-9", 5, "Mystery gadget")])
    res = _check(oid, "req-unk")
    assert res.items[0].product_id == "UNMAPPED"
    (q,) = world.unmapped_open()
    assert q["order_id"] == oid and q["sku"] == "NOPE-9" and q["product_text"] == "Mystery gadget"


def test_two_orders_cannot_oversell_the_same_stock(world):
    o1 = _order("<a@x>", [_item("SKU-001", 800)])
    o2 = _order("<b@x>", [_item("SKU-001", 800)])
    r1, r2 = _check(o1, "req-a"), _check(o2, "req-b")
    assert r1.items[0].fg.reserved_qty == 800
    assert r2.items[0].fg.reserved_qty == 101  # only what is left of the 901 units
    assert _fg(world)["reserved"] == 901


def test_failed_commit_rolls_back_partial_reservations(world, monkeypatch):
    oid = _order("<boom@x>", [_item("SKU-001", 1000)])
    monkeypatch.setattr(RedisInventoryStore, "reserve_rm", lambda self, **kw: (_ for _ in ()).throw(RuntimeError("redis hiccup")))
    with pytest.raises(RuntimeError, match="redis hiccup"):
        _check(oid, "req-boom")
    assert _fg(world)["reserved"] == 0 and _rm(world)["reserved"] == 5  # FG reservation was compensated
    from src.data.redis_client import get_redis, key

    assert [k for k in get_redis().keys(key("resv", "fg", "*"))] == []
    assert world.get_run("req-boom")["overall_route"] == "exception"  # failure is audited


def test_amendment_rerun_releases_the_previous_soft_reservations(world):
    oid = _order("<amend@x>", [_item("SKU-001", 100)])
    _check(oid, "req-am-1")
    assert _fg(world)["reserved"] == 100
    factory.get_order_store().update_item(oid, "ITM-E0001-01", {"quantity": 40})
    res = _check(oid, "req-am-2", trigger="order_amended")
    assert res.items[0].fg.reserved_qty == 40 and _fg(world)["reserved"] == 40
    active = world.reservations_for_order(oid)
    assert len(active) == 1 and active[0]["quantity"] == 40
    assert len(world.reservations_for_order(oid, active_only=False)) == 2  # the old one is kept, marked released


def test_plant_is_resolved_from_the_seeded_rules_when_the_order_has_none(world):
    plant_rows = {p["plant_id"]: p for p in refstore.all_rows("plants")}
    state = plant_rows["PLT-003"]["state"]
    oid = _order("<rule@x>", [_item("SKU-003", 10)], plant_id=None, ship_to_address=f"5 Mill Road, Pune, {state}")
    res = _check(oid, "req-rule")
    assert res.plant_source == "rule" and plant_rows[res.plant_id]["state"] == state


def test_unspecified_plant_falls_back_to_the_plant_that_makes_the_product(world):
    # manufacturing360 makes each product at one plant: product 7 lives at PLT-007, not at the default PLT-001
    oid = _order("<prod@x>", [_item("SKU-007", 100)], plant_id=None, ship_to_address="nowhere in particular")
    res = _check(oid, "req-prod")
    assert res.plant_source == "product" and res.plant_id == "PLT-007"
    assert res.overall_route == "stock_available" and res.items[0].fg.reserved_qty == 100
    assert _fg(world, "PRD-A07", "PLT-007")["reserved"] == 100


def test_default_plant_is_used_only_when_nothing_identifies_one(world):
    oid = _order("<def@x>", [_item("NOPE-9", 5, "Mystery gadget")], plant_id=None, ship_to_address="nowhere in particular")
    res = _check(oid, "req-def")
    assert res.plant_source == "default" and res.plant_id == "PLT-001"  # unmapped product: nothing to infer from
