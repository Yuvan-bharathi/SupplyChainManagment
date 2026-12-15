"""Deterministic synthetic data for the tables manufacturing360 has no source for (owner decisions D4-D6, O1-O5).

Rules: a fixed RNG seed gives identical output on every run; entity tables get exactly 50 rows, configuration tables
their natural size (carriers about 6); every row carries ``is_synthetic = True``; all foreign references use real
manufacturing360 ids taken from the reference collections built by ``src.data.m360``. Shipments are concentrated on a few
lanes so lane-level transit statistics have usable samples. Output built on these rows is demo-grade, not real history.
"""

from __future__ import annotations

import random
import zlib
from datetime import date, datetime, timedelta
from typing import Any

from src.data import refstore

N = 50  # exactly 50 rows for entity tables

SEED_ID_FIELDS: dict[str, str] = {
    "customers": "customer_id",
    "customer_commercial_terms": "customer_id",
    "customer_account_controls": "customer_id",
    "approved_substitutes": "substitute_id",
    "product_routings": "routing_id",
    "plant_assignment_rules": "rule_id",
    "date_parameters": "param_key",
    "allocation_cost_params": "param",
    "currencies": "currency_code",
    "carriers": "carrier_id",
    "shipments": "shipment_id",
    "tracking_events": "event_id",
    "proof_of_delivery": "pod_id",
    "asns": "asn_id",
    "asn_lines": "asn_line_id",
    "material_lots": "lot_id",
    "rfqs": "rfq_id",
    "rfq_suppliers": "rfq_supplier_id",
    "supplier_quotes": "quote_id",
    "supplier_delay_events": "event_id",
    "supplier_materials": "sm_id",
}

REQUIRED = ("products", "materials", "plants", "suppliers", "purchase_orders", "purchase_order_lines",
            "work_centers", "supplier_materials", "finished_goods_stock")

_DATE_PARAMS = [  # business assumptions carried over from the previous deployment's date_parameters
    ("INBOUND_QC_DAYS", "1", 1), ("POST_PROD_DAYS", "1", 1), ("FG_HANDLING_DAYS", "1", 1),
    ("DATE_PERCENTILE", "P80", 80), ("MIN_SAMPLES", "5", 5), ("HISTORY_MONTHS", "18", 18),
    ("PLANNING_HORIZON_DAYS", "120", 120), ("RFQ_WEIGHT_COST", "0.35", 0.35), ("RFQ_WEIGHT_LEAD_TIME", "0.30", 0.30),
    ("RFQ_WEIGHT_RELIABILITY", "0.25", 0.25), ("RFQ_WEIGHT_RISK", "0.10", 0.10), ("CALENDAR_ID", "CAL-STD", None),
    ("OVERBUY_WARN_RATIO", "2.0", 2.0),
]
_COST_PARAMS = [
    ("delay_cost_pct_of_order_value_per_day", 0.0005), ("line_stop_cost_per_day", 500000.0),
    ("unknown_eta_penalty_days", 14.0), ("expedite_cost_pct", 0.02), ("strategic_weight", 1.5), ("key_weight", 1.2),
    ("standard_weight", 1.0), ("high_priority_weight", 1.3),
]
_CURRENCIES = [("INR", "Indian Rupee", 1.0), ("USD", "US Dollar", 84.6), ("EUR", "Euro", 91.4), ("CNY", "Chinese Yuan", 11.7)]
_CARRIERS = [("Apex Roadways", "road", 4.4), ("Southern Freightways", "road", 4.1), ("Bharat Cargo Movers", "road", 3.9),
             ("AirBridge Express", "air", 4.6), ("Coastal Rail Cargo", "rail", 3.8), ("Metro Courier Express", "road", 4.2)]
_FIRST = ["Sagar", "Bharat", "Apex", "Nova", "Orion", "Vertex", "Zenith", "Pioneer", "Metro", "Delta", "Prime", "Unity"]
_LAST = ["Mobiles", "Digital", "Electronics", "Components", "Systems", "Traders", "Devices", "Tech"]
_PAY_TERMS = ["Net 30", "Net 45", "50% advance", "Net 15"]
_BASE_TRANSIT = {"road": (2, 6), "air": (1, 2), "rail": (4, 8)}


def _city_state(plant: dict[str, Any]) -> tuple[str, str]:
    loc = str(plant.get("location") or plant.get("name") or plant["plant_id"])
    parts = [p.strip() for p in loc.split(",") if p.strip()]
    return parts[0], (plant.get("state") or parts[-1])


def build_seed(ref: dict[str, list[dict[str, Any]]], as_of: date, rng_seed: int = 360) -> dict[str, list[dict[str, Any]]]:
    missing = [c for c in REQUIRED if not ref.get(c)]
    if missing:
        raise ValueError(f"reference collections missing (run the manufacturing360 sync first): {', '.join(missing)}")
    rng = random.Random(rng_seed)
    stamp = as_of.isoformat()
    base = {"is_synthetic": True, "tenant_id": None}
    products, materials = ref["products"], ref["materials"]
    plants, suppliers = ref["plants"], ref["suppliers"]
    pos, centers = ref["purchase_orders"], ref["work_centers"]
    sup_by_id = {s["supplier_id"]: s for s in suppliers}
    out: dict[str, list[dict[str, Any]]] = {}

    # ---- customers (fully synthetic, owner decision O5) ----
    names = [f"{a} {b} Pvt Ltd" for a in _FIRST for b in _LAST]
    rng.shuffle(names)
    customers = []
    for n in range(1, N + 1):
        nm = names[n - 1]
        slug = nm.split(" Pvt")[0].replace(" ", "").lower()[:16]
        plant = plants[(n - 1) % len(plants)]
        city, _state = _city_state(plant)
        customers.append(
            {"customer_id": f"CUS-{n:04d}", "name": nm, "email": f"purchase@{slug}.example",
             "gstin": f"{rng.randint(10, 37)}{''.join(rng.choice('ABCDEFGHJKLMNPRSTUVWXYZ') for _ in range(5))}"
                      f"{rng.randint(1000, 9999)}{rng.choice('ABCDEFGH')}1Z{rng.choice('ABCDEFGH')}",
             "billing_address": f"{rng.randint(1, 250)} Industrial Estate, {city}", "plant_id": None,
             "created_at": stamp, "updated_at": stamp, **base}
        )
    out["customers"] = customers
    tiers = [("standard", 0.2, 5.0, 5, False)] * 7 + [("key", 0.5, 7.5, 3, False)] * 2 + [("strategic", 1.0, 10.0, 2, True)]
    out["customer_commercial_terms"] = [
        {"customer_id": c["customer_id"], "customer_tier": t[0], "late_penalty_pct_per_day": t[1],
         "penalty_cap_pct": t[2], "grace_days": t[3], "line_stop_clause": t[4], "created_at": stamp, **base}
        for c in customers for t in [rng.choice(tiers)]
    ]
    held = set(rng.sample(range(N), 2))  # two accounts on credit hold so that guard is exercised
    out["customer_account_controls"] = [
        {"customer_id": c["customer_id"], "credit_hold": i in held, "blocked": False,
         "credit_limit": float(rng.choice([1_000_000, 2_500_000, 5_000_000, 10_000_000])),
         "reason": "synthetic: overdue invoices" if i in held else None, "updated_by": "seed", "updated_at": stamp, **base}
        for i, c in enumerate(customers)
    ]

    # ---- product / material reference ----
    out["product_routings"] = []
    plant_of_product = {f["product_id"]: f["plant_id"] for f in ref["finished_goods_stock"]}
    for n in range(N):
        prod = products[n % len(products)]
        plant_id = plant_of_product.get(prod["product_id"], plants[n % len(plants)]["plant_id"])
        wc = next((w for w in centers if w["plant_id"] == plant_id), centers[n % len(centers)])
        out["product_routings"].append(
            {"routing_id": f"{prod['product_id']}|{plant_id}|1", "product_id": prod["product_id"],
             "plant_id": plant_id, "seq": 1, "work_center_id": wc["work_center_id"], "load_factor": 1.0,
             "lag_days": 0, "operation_name": "Assembly", "source": "synthetic", "loaded_by": "seed",
             "loaded_at": stamp, **base}
        )
    subs = []
    for n in range(N):
        mat = materials[n % len(materials)]
        alt = rng.choice([m for m in materials if m["material_id"] != mat["material_id"]])
        subs.append(
            {"substitute_id": f"SUB-{n + 1:04d}", "material_id": mat["material_id"],
             "substitute_material_id": alt["material_id"], "product_id": None, "conversion_ratio": 1.0,
             "max_substitution_pct": float(rng.choice([50, 100])), "cost_delta_per_unit": round(rng.uniform(2, 30), 2),
             "requires_customer_approval": rng.random() < 0.5, "valid_from": (as_of - timedelta(days=365)).isoformat(),
             "valid_to": (as_of + timedelta(days=365)).isoformat(), "created_at": stamp, **base}
        )
    out["approved_substitutes"] = subs
    out["material_lots"] = [
        {"lot_id": f"LOT-{n + 1:06d}", "material_id": materials[n % len(materials)]["material_id"],
         "supplier_lot_no": f"SL-{rng.randint(100000, 999999)}",
         "mfg_date": (as_of - timedelta(days=rng.randint(10, 120))).isoformat(),
         "expiry_date": (as_of + timedelta(days=rng.randint(120, 400))).isoformat(), "plant_id": None,
         "created_at": stamp, "updated_at": stamp, **base}
        for n in range(N)
    ]

    # ---- configuration tables (natural size) ----
    out["plant_assignment_rules"] = [
        {"rule_id": n, "dest_state": _city_state(p)[1], "dest_city": None, "plant_id": p["plant_id"], "priority": 50,
         "is_active": True, "notes": "synthetic: serve the plant's own state", "created_at": stamp, "updated_at": stamp}
        for n, p in enumerate(plants, start=1)
    ]
    out["date_parameters"] = [
        {"param_key": k, "value_text": t, "value_num": v, "description": "business assumption carried over",
         "is_assumption": True, "updated_at": stamp} for k, t, v in _DATE_PARAMS
    ]
    out["allocation_cost_params"] = [
        {"param": k, "value": v, "note": "policy constant carried over", "is_synthetic": True, "updated_at": stamp}
        for k, v in _COST_PARAMS
    ]
    out["currencies"] = [
        {"currency_code": c, "name": nm, "rate_to_inr": rate, "tenant_id": None, "plant_id": None,
         "created_at": stamp, "updated_at": stamp, "is_synthetic": True} for c, nm, rate in _CURRENCIES
    ]
    out["carriers"] = [
        {"carrier_id": f"CAR-{n:03d}", "name": nm, "mode": mode, "rating": rating, "plant_id": None,
         "created_at": stamp, "updated_at": stamp, **base} for n, (nm, mode, rating) in enumerate(_CARRIERS, start=1)
    ]

    # ---- shipments concentrated on a few lanes (owner decision O4) ----
    origins = plants[:3]
    dests = {p["plant_id"]: [c for c in (plants[(i + k) % len(plants)] for k in (1, 2, 3))] for i, p in enumerate(origins)}
    lanes = [(o, d) for o in origins for d in dests[o["plant_id"]]]
    road = [c for c in out["carriers"] if c["mode"] == "road"]
    shipments, pods, events = [], [], []
    for n in range(1, N + 1):
        o, d = lanes[(n - 1) % len(lanes)]
        carrier = rng.choice(road) if rng.random() < 0.8 else rng.choice([c for c in out["carriers"] if c["mode"] != "road"])
        lo, hi = _BASE_TRANSIT[carrier["mode"]]
        # stable per-lane base transit (zlib.crc32, not hash(): str hashes change between runs)
        planned = max(1, lo + zlib.crc32(f"{o['plant_id']}|{d['plant_id']}|{carrier['mode']}".encode()) % (hi - lo + 1))
        actual = max(1, planned + rng.choice([-1, 0, 0, 0, 1, 1, 2]))
        dispatch = as_of - timedelta(days=rng.randint(15, 400))
        city, state = _city_state(d)
        sid = f"SHP-{n:06d}"
        delivered = datetime.combine(dispatch + timedelta(days=actual), datetime.min.time()) + timedelta(hours=rng.randint(9, 18))
        shipments.append(
            {"shipment_id": sid, "order_id": f"HIST-{n:04d}", "carrier_id": carrier["carrier_id"],
             "mode": carrier["mode"], "tracking_number": 700000 + n, "dispatch_date": dispatch.isoformat(),
             "eta": (dispatch + timedelta(days=planned)).isoformat(), "lr_number": f"LR{rng.randint(10000, 99999)}",
             "vehicle_no": f"TN{rng.randint(10, 99)}AB{rng.randint(1000, 9999)}", "status": "delivered",
             "origin_plant": o["plant_id"], "dest_city": city, "dest_state": state, "plant_id": o["plant_id"],
             "created_at": stamp, "updated_at": stamp, **base}
        )
        pods.append(
            {"pod_id": f"POD-{n:06d}", "shipment_id": sid, "document_id": None,
             "delivered_at": delivered.strftime("%Y-%m-%d %H:%M:%S"), "signed_by": "Receiver", "receiver_designation": "Stores",
             "receiver_organisation": None, "discrepancy_status": "none", "plant_id": o["plant_id"],
             "created_at": stamp, "updated_at": stamp, **base}
        )
        events.append(
            {"event_id": f"TRK-{n:06d}", "shipment_id": sid, "location": city, "status": "delivered",
             "event_time": delivered.strftime("%Y-%m-%d %H:%M:%S"), "source": "synthetic", "provider": "seed",
             "received_at": stamp, "dedupe_key": f"{sid}:delivered", "eta_type": "predicted", "plant_id": o["plant_id"],
             "created_at": stamp, "updated_at": stamp, **base}
        )
    out["shipments"], out["proof_of_delivery"], out["tracking_events"] = shipments, pods, events

    # ---- inbound logistics, RFQ history, supplier delays ----
    asns, lines = [], []
    for n, po in enumerate(pos[:N], start=1):
        lead = int(float(sup_by_id.get(po["supplier_id"], {}).get("lead_time_days") or 5))
        promised = date.fromisoformat(po["created_at"]) if po.get("created_at") else as_of
        aid = f"ASN-{n:06d}"
        asns.append({"asn_id": aid, "po_id": po["po_id"], "supplier_id": po["supplier_id"],
                     "ship_date": (promised - timedelta(days=lead)).isoformat(), "eta": promised.isoformat(),
                     "eway_bill_no": 3_000_000_000 + n, "plant_id": None, "created_at": stamp, "updated_at": stamp, **base})
        line = next((x for x in ref["purchase_order_lines"] if x["po_id"] == po["po_id"]), None)
        lines.append({"asn_line_id": f"ASL-{n:06d}", "asn_id": aid, "po_line_id": (line or {}).get("po_line_id"),
                      "quantity": (line or {}).get("quantity", 0), "lot_no": f"LOT-{n:06d}", "plant_id": None,
                      "created_at": stamp, "updated_at": stamp, **base})
    out["asns"], out["asn_lines"] = asns, lines
    rfqs, rfq_sup, quotes = [], [], []
    for n in range(1, N + 1):
        po_line = ref["purchase_order_lines"][(n - 1) % len(ref["purchase_order_lines"])]
        po = next(p for p in pos if p["po_id"] == po_line["po_id"])
        sup_id = po["supplier_id"]
        price = round(float(po_line["unit_price"]) * rng.uniform(0.93, 1.15), 2)
        lead = max(1, int(float(sup_by_id[sup_id].get("lead_time_days") or 5) + rng.randint(-1, 3)))
        freight = round(price * rng.uniform(0.005, 0.03), 2)
        rid = f"RFQ-{n:06d}"
        rfqs.append({"rfq_id": rid, "proposal_id": f"PRP-{n:06d}", "material_id": po_line["material_id"], "status": "awarded",
                     "deadline": (as_of - timedelta(days=rng.randint(20, 300))).isoformat(), "plant_id": None,
                     "created_at": stamp, "updated_at": stamp, **base})
        rfq_sup.append({"rfq_supplier_id": f"RFS-{n:06d}", "rfq_id": rid, "supplier_id": sup_id, "sent_at": stamp,
                        "response_status": "quoted", "plant_id": None, "created_at": stamp, "updated_at": stamp, **base})
        quotes.append({"quote_id": f"QT-{n:06d}", "rfq_id": rid, "material_id": po_line["material_id"],
                       "supplier_id": sup_id, "price": price,
                       "currency_code": "INR", "lead_time": lead, "freight": freight, "duty_tax": 0.0,
                       "landed_cost": round(price + freight, 2), "payment_terms": rng.choice(_PAY_TERMS),
                       "valid_until": (as_of + timedelta(days=30)).isoformat(), "is_selected": True, "plant_id": None,
                       "created_at": stamp, "updated_at": stamp, **base})
    out["rfqs"], out["rfq_suppliers"], out["supplier_quotes"] = rfqs, rfq_sup, quotes
    delays = []
    for n in range(1, N + 1):
        po = pos[(n - 1) % len(pos)]
        old = date.fromisoformat(po["created_at"]) if po.get("created_at") else as_of
        delays.append({"event_id": f"SDE-{n:06d}", "po_id": po["po_id"], "old_date": old.isoformat(),
                       "new_date": (old + timedelta(days=rng.randint(1, 6))).isoformat(), "source_message_id": None,
                       "plant_id": None, "created_at": stamp, "updated_at": stamp, **base})
    out["supplier_delay_events"] = delays

    # ---- competing supplier offers (owner decision O1): merged with the real derived offers ----
    real = [r for r in ref["supplier_materials"] if not r.get("is_synthetic")]
    extras = []
    for n in range(N):
        mat = materials[n % len(materials)]["material_id"]
        have = {r["supplier_id"] for r in real if r["material_id"] == mat}
        sup = rng.choice([s for s in suppliers if s["supplier_id"] not in have] or suppliers)
        ref_row = next((r for r in real if r["material_id"] == mat), None)
        base_price = float(ref_row["current_price"]) if ref_row else 100.0
        extras.append(
            {"sm_id": f"SM-{sup['supplier_id']}-{mat}-X", "supplier_id": sup["supplier_id"], "material_id": mat,
             "current_price": round(base_price * rng.uniform(0.92, 1.18), 4), "currency_code": "INR",
             "avg_lead_time": round(float(sup.get("lead_time_days") or 5) * rng.uniform(0.9, 1.4), 1),
             "moq": float(round(float(ref_row["moq"]) * rng.uniform(0.5, 2))) if ref_row else 100.0,
             "approved": n % 10 != 9, "order_multiple": 1.0, "plant_id": None,  # every tenth offer is unapproved
             "created_at": stamp, "updated_at": stamp, **base}
        )
    out["supplier_materials"] = real + extras
    return out


def store_seed(seed: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    return {
        name: refstore.replace_collection(name, rows, SEED_ID_FIELDS[name], source="synthetic-seed")
        for name, rows in seed.items()
    }
