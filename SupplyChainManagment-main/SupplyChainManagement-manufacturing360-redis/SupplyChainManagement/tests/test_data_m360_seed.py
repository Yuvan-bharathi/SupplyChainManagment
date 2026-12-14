"""Offline tests: manufacturing360 mapping, the Redis reference store and the deterministic synthetic seed."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import fakeredis
import pytest

from src.data import m360, redis_client, refstore, seed

AS_OF = date(2026, 12, 10)

# Column sets the agents' existing tables expose (taken from the previous deployment's table definitions).
AGENT_COLUMNS = {
    "products": "product_id sku name description hsn_code tenant_id plant_id created_at updated_at",
    "materials": "material_id code name unit_of_measure material_class tracking_level shelf_life_days standard_cost "
                 "currency_code hsn_code tenant_id plant_id created_at updated_at",
    "bill_of_materials": "bom_id product_id version is_active valid_from valid_to tenant_id plant_id created_at updated_at",
    "bom_items": "bom_item_id bom_id material_id quantity scrap_factor tenant_id plant_id created_at updated_at",
    "plants": "plant_id name state gstin tenant_id created_at updated_at",
    "suppliers": "supplier_id name email gstin country risk_tier tenant_id plant_id created_at updated_at",
    "purchase_orders": "po_id rfq_id supplier_id budget_id approval_id total_cost currency_code status tenant_id "
                       "plant_id created_at updated_at",
    "purchase_order_lines": "po_line_id po_id material_id quantity unit_price promised_date tenant_id plant_id "
                            "created_at updated_at",
    "goods_receipt_notes": "grn_id po_id asn_id arrival_date status tenant_id plant_id created_at updated_at",
    "grn_lines": "grn_line_id grn_id po_line_id lot_id qty_received qty_accepted qty_rejected tenant_id plant_id "
                 "created_at updated_at",
    "inventory_stock": "stock_id location_id material_id lot_id on_hand allocated reserved damaged_rejected blocked "
                       "qc_hold in_transit tenant_id plant_id created_at updated_at",
    "production_work_orders": "pwo_id order_id bom_id target_date status start_date finish_date quantity tenant_id "
                              "plant_id created_at updated_at",
    "work_centers": "work_center_id name daily_capacity tenant_id plant_id created_at updated_at",
    "finished_goods_stock": "fg_stock_id product_id location_id plant_id on_hand allocated reserved damaged_rejected "
                            "blocked qc_hold in_transit is_synthetic tenant_id created_at updated_at",
}


def make_raw(n: int = 50) -> dict[str, list[dict]]:
    """A manufacturing360-shaped dataset mirroring the verified structure (50 rows per table, 1:1 relations)."""
    cities = ["Hosur, Tamil Nadu", "Chennai, Tamil Nadu", "Bangalore, Karnataka", "Pune, Maharashtra", "Noida, Uttar Pradesh"]
    raw: dict[str, list[dict]] = {k: [] for k in m360.RAW_QUERIES}
    for i in range(1, n + 1):
        pid, mid, sid, plant, bom = f"PRD-A{i:02d}", f"MAT-X-{i:03d}", f"SUP-{i:03d}", f"PLT-{i:03d}", f"BOM-{i:03d}"
        raw["product"].append({"product_id": pid, "product_name": f"Product {i}", "sku": f"SKU-{i:03d}", "bom_id": bom,
                               "version": "1.0", "lifecycle_stage": "Active"})
        raw["bill_of_materials"].append({"bom_id": bom, "product_id": pid, "revision": "A", "effective_date": date(2026, 1, 1)})
        raw["bom_item"].append({"bom_item_id": f"BI-{i:03d}", "bom_id": bom, "material_id": mid, "quantity_per_unit": 2,
                                "unit_of_measure": "PC"})
        raw["material"].append({"material_id": mid, "material_name": f"Material {i}", "category": "Electronics",
                                "unit_of_measure": "PC", "reorder_point": 5000, "safety_stock": 1000})
        raw["supplier"].append({"supplier_id": sid, "supplier_name": f"Supplier {i}", "region": "India", "rating": 4.2,
                                "lead_time_days": 3 + i % 10, "is_approved": True})
        raw["plant"].append({"plant_id": plant, "plant_name": f"Plant {i}", "location": cities[i % len(cities)],
                             "plant_type": "Assembly"})
        raw["production_line"].append({"line_id": f"LN-{i:03d}", "plant_id": plant, "line_name": f"Line {i}",
                                       "line_type": "SMT", "capacity_per_hour": 120, "oee_target": 0.85})
        raw["production_order"].append({"order_id": f"PO-{i:03d}", "product_id": pid, "plant_id": plant, "planned_qty": 960,
                                        "actual_qty": 900 + i, "status": "Completed", "priority": "Normal",
                                        "scheduled_start": datetime(2026, 9, 1), "scheduled_end": datetime(2026, 9, 2)})
        raw["purchase_order"].append({"po_id": f"PUR-{i:03d}", "supplier_id": sid, "material_id": mid, "order_qty": 10000,
                                      "unit_price": 10.0 + i, "status": "Received", "delivery_date": date(2026, 9, 10)})
        late = i % 10 == 0  # every 10th receipt is a day late
        raw["goods_receipt"].append({"grn_id": f"GRN-{i:03d}", "po_id": f"PUR-{i:03d}", "inspection_id": None,
                                     "received_qty": 10000 if not late else 9000,
                                     "received_at": datetime(2026, 9, 11 if late else 9, 10, 0)})
        raw["inventory_level"].append({"inventory_id": f"INV-{i:03d}", "material_id": mid, "plant_id": plant,
                                       "qty_on_hand": 9000 + i, "qty_reserved": 5, "last_updated": datetime(2026, 12, 1)})
    raw["non_conformance_report"] = [{"ncr_id": "N1", "defect_id": "D1", "product_id": "PRD-A01", "supplier_id": "SUP-001",
                                      "disposition": "rework", "corrective_action": "x"}]
    return raw


@pytest.fixture(scope="module")
def ref():
    return m360.build_reference(make_raw(), AS_OF)


@pytest.fixture
def redis_fake():
    redis_client.set_redis(fakeredis.FakeRedis(decode_responses=True))
    yield redis_client.get_redis()
    redis_client.set_redis(None)


# ---------------------------------------------------------------- manufacturing360 mapping
def test_raw_queries_are_select_only():
    for name, sql in m360.RAW_QUERIES.items():
        low = sql.lower()
        assert low.startswith("select "), name
        assert not any(w in low for w in ("insert", "update", "delete", "drop", "alter", "create", "truncate")), name


@pytest.mark.parametrize("name", sorted(AGENT_COLUMNS))
def test_every_mapped_table_exposes_the_columns_agents_expect(ref, name):
    expected = set(AGENT_COLUMNS[name].split())
    assert ref[name], name
    assert expected <= set(ref[name][0]), f"{name} missing {expected - set(ref[name][0])}"


def test_ids_have_a_collection_mapping(ref):
    assert set(ref) <= set(m360.ID_FIELDS)
    for name, rows in ref.items():
        assert len({r[m360.ID_FIELDS[name]] for r in rows}) == len(rows), f"duplicate ids in {name}"


def test_finished_goods_stock_is_completed_production_output(ref):
    fg = {(r["product_id"], r["plant_id"]): r["on_hand"] for r in ref["finished_goods_stock"]}
    assert len(fg) == 50 and fg[("PRD-A01", "PLT-001")] == 901 and fg[("PRD-A50", "PLT-050")] == 950


def test_only_completed_orders_count_towards_finished_goods():
    raw = make_raw(3)
    raw["production_order"][0]["status"] = "In Progress"
    out = m360.build_reference(raw, AS_OF)
    assert {r["product_id"] for r in out["finished_goods_stock"]} == {"PRD-A02", "PRD-A03"}


def test_inventory_bom_and_prices_map_through(ref):
    inv = next(r for r in ref["inventory_stock"] if r["stock_id"] == "INV-001")
    assert inv["on_hand"] == 9001 and inv["reserved"] == 5 and inv["location_id"] == "PLT-001"
    assert next(r for r in ref["bom_items"] if r["bom_item_id"] == "BI-001")["quantity"] == 2
    assert next(r for r in ref["materials"] if r["material_id"] == "MAT-X-001")["standard_cost"] == 11.0
    assert ref["plants"][0]["state"] in {"Tamil Nadu", "Karnataka", "Maharashtra", "Uttar Pradesh"}


def test_supplier_scorecards_and_risk_are_derived_from_receipts_and_ncr(ref):
    sc = {r["supplier_id"]: r for r in ref["supplier_scorecards"]}
    assert sc["SUP-001"]["on_time_pct"] == 100.0 and sc["SUP-001"]["reject_rate"] == 100.0  # 1 NCR / 1 receipt
    assert sc["SUP-010"]["on_time_pct"] == 0.0 and sc["SUP-010"]["fill_rate"] == 90
    risk = {r["supplier_id"]: r["risk_level"] for r in ref["supplier_risk_assessments"]}
    assert set(risk.values()) == {"medium"}  # one receipt each: too little history for a high or low label
    assert "insufficient history" in ref["supplier_risk_assessments"][0]["reason"]


def test_risk_is_labelled_high_or_low_only_with_enough_receipts():
    raw = make_raw(3)
    for k in range(2):  # give SUP-001 and SUP-002 two more receipts each (3 in total)
        for sup, late in (("SUP-001", True), ("SUP-002", False)):
            po = {"po_id": f"X-{sup}-{k}", "supplier_id": sup, "material_id": f"MAT-X-{int(sup[-3:]):03d}", "order_qty": 100,
                  "unit_price": 1.0, "status": "Received", "delivery_date": date(2026, 9, 10)}
            raw["purchase_order"].append(po)
            raw["goods_receipt"].append({"grn_id": f"G-{sup}-{k}", "po_id": po["po_id"], "inspection_id": None, "received_qty": 100,
                                         "received_at": datetime(2026, 9, 12 if late else 9)})
    risk = {r["supplier_id"]: r["risk_level"] for r in m360.build_reference(raw, AS_OF)["supplier_risk_assessments"]}
    assert risk["SUP-001"] == "high" and risk["SUP-002"] == "low" and risk["SUP-003"] == "medium"


def test_capacity_calendar_skips_weekends(ref):
    cal = [r for r in ref["capacity_calendar"] if r["work_center_id"] == "LN-001"]
    assert len(cal) == m360.CAPACITY_HORIZON_DAYS
    weekdays = {r["cal_date"]: r["available_units"] for r in cal}
    assert weekdays["2026-12-10"] == 960 and weekdays["2026-12-12"] == 0  # Thu vs Sat
    assert ref["work_centers"][0]["daily_capacity"] == 960


# ---------------------------------------------------------------- Redis reference store
def test_store_replace_find_and_meta(redis_fake):
    refstore.replace_collection("products", [{"product_id": "B", "x": 1}, {"product_id": "A", "x": 2}], "product_id", source="t")
    assert [r["product_id"] for r in refstore.all_rows("products")] == ["A", "B"]
    assert refstore.get_row("products", "B")["x"] == 1 and refstore.find("products", x=2)[0]["product_id"] == "A"
    refstore.replace_collection("products", [{"product_id": "C", "x": 3}], "product_id", source="t")
    assert [r["product_id"] for r in refstore.all_rows("products")] == ["C"]  # whole-collection swap
    assert refstore.meta()["products"]["rows"] == 1
    refstore.replace_collection("products", [], "product_id", source="t")
    assert refstore.all_rows("products") == []


def test_store_reference_counts(ref, redis_fake):
    counts = m360.store_reference(ref)
    assert counts["products"] == 50 and counts["capacity_calendar"] == 50 * m360.CAPACITY_HORIZON_DAYS
    assert refstore.get_row("products", "PRD-A01")["sku"] == "SKU-001"
    assert refstore.meta()["finished_goods_stock"]["source"] == "manufacturing360"


# ---------------------------------------------------------------- synthetic seed
@pytest.fixture(scope="module")
def sd(ref):
    return seed.build_seed(ref, AS_OF, 360)


def test_entity_tables_have_exactly_50_rows_and_config_natural_size(sd):
    exact = ["customers", "customer_commercial_terms", "customer_account_controls", "approved_substitutes",
             "product_routings", "material_lots", "shipments", "tracking_events", "proof_of_delivery", "asns",
             "asn_lines", "rfqs", "rfq_suppliers", "supplier_quotes", "supplier_delay_events"]
    for name in exact:
        assert len(sd[name]) == 50, name
    assert len(sd["carriers"]) == 6 and len(sd["currencies"]) == 4 and len(sd["date_parameters"]) == 13
    assert len(sd["allocation_cost_params"]) == 8 and len(sd["plant_assignment_rules"]) == 50


def test_every_synthetic_row_is_flagged(sd):
    for name, rows in sd.items():
        extra = [r for r in rows if not r.get("is_synthetic") and not r.get("is_assumption")]
        assert not extra or name == "supplier_materials" or name == "plant_assignment_rules", name
    assert all(r["is_synthetic"] for r in sd["supplier_materials"] if r["sm_id"].endswith("-X"))


def test_seed_is_deterministic(ref):
    a, b = seed.build_seed(ref, AS_OF, 360), seed.build_seed(ref, AS_OF, 360)
    assert a == b
    assert a != seed.build_seed(ref, AS_OF, 361)


def test_references_use_real_manufacturing360_ids(ref, sd):
    ids = {k: {r[m360.ID_FIELDS[k]] for r in ref[k]} for k in ("products", "materials", "suppliers", "plants", "purchase_orders")}
    assert {r["material_id"] for r in sd["approved_substitutes"]} <= ids["materials"]
    assert {r["substitute_material_id"] for r in sd["approved_substitutes"]} <= ids["materials"]
    assert {r["product_id"] for r in sd["product_routings"]} <= ids["products"]
    assert {r["plant_id"] for r in sd["product_routings"]} <= ids["plants"]
    assert {r["po_id"] for r in sd["asns"]} <= ids["purchase_orders"]
    assert {r["supplier_id"] for r in sd["supplier_quotes"]} <= ids["suppliers"]
    assert {r["po_id"] for r in sd["supplier_delay_events"]} <= ids["purchase_orders"]
    assert {r["material_id"] for r in sd["material_lots"]} <= ids["materials"]
    carriers = {c["carrier_id"] for c in sd["carriers"]}
    assert {s["carrier_id"] for s in sd["shipments"]} <= carriers
    assert {s["origin_plant"] for s in sd["shipments"]} <= ids["plants"]


def test_logistics_rows_are_internally_consistent(sd):
    ship = {s["shipment_id"]: s for s in sd["shipments"]}
    assert {p["shipment_id"] for p in sd["proof_of_delivery"]} == set(ship) == {e["shipment_id"] for e in sd["tracking_events"]}
    assert {a["asn_id"] for a in sd["asn_lines"]} <= {a["asn_id"] for a in sd["asns"]}
    assert {q["rfq_id"] for q in sd["supplier_quotes"]} <= {r["rfq_id"] for r in sd["rfqs"]}
    for pod in sd["proof_of_delivery"]:
        s = ship[pod["shipment_id"]]
        assert datetime.fromisoformat(pod["delivered_at"]).date() > date.fromisoformat(s["dispatch_date"])
        assert date.fromisoformat(s["dispatch_date"]) < AS_OF and date.fromisoformat(s["dispatch_date"]) > AS_OF - timedelta(days=420)


def test_shipments_are_concentrated_on_few_lanes(sd):
    lanes = {(s["origin_plant"], s["dest_city"]) for s in sd["shipments"]}
    assert 3 <= len(lanes) <= 9
    from collections import Counter
    assert min(Counter((s["origin_plant"], s["dest_city"], s["mode"]) for s in sd["shipments"]).values()) >= 1
    assert Counter(s["origin_plant"] for s in sd["shipments"]).most_common(1)[0][1] >= 15


def test_credit_hold_guard_and_customer_tiers(sd):
    assert sum(1 for c in sd["customer_account_controls"] if c["credit_hold"]) == 2
    assert {t["customer_tier"] for t in sd["customer_commercial_terms"]} <= {"standard", "key", "strategic"}
    assert len({c["name"] for c in sd["customers"]}) == 50 and all(c["email"].endswith(".example") for c in sd["customers"])


def test_supplier_offers_include_real_and_competing_synthetic(ref, sd):
    offers = sd["supplier_materials"]
    real = [o for o in offers if not o["is_synthetic"]]
    extra = [o for o in offers if o["is_synthetic"]]
    assert len(real) == 50 and len(extra) == 50
    by_mat: dict[str, set[str]] = {}
    for o in offers:
        by_mat.setdefault(o["material_id"], set()).add(o["supplier_id"])
    assert all(len(v) >= 2 for v in by_mat.values())  # every material now has competing suppliers


def test_seed_requires_synced_reference_data():
    with pytest.raises(ValueError, match="sync"):
        seed.build_seed({}, AS_OF)


def test_store_seed_is_idempotent_and_reseed_keeps_real_offers(ref, redis_fake):
    m360.store_reference(ref)
    first = seed.store_seed(seed.build_seed({n: refstore.all_rows(n) for n in seed.REQUIRED}, AS_OF, 360))
    second = seed.store_seed(seed.build_seed({n: refstore.all_rows(n) for n in seed.REQUIRED}, AS_OF, 360))
    assert first == second and first["shipments"] == 50 and first["supplier_materials"] == 100
