# 12 - Migration Decisions and Plan (manufacturing360 + Redis)

Status: DESIGN ONLY. No application code has been changed. Facts below were checked against the code and by read-only queries
(2026-12-10). Items marked UNVERIFIED have not been tested.

## 1. Decisions made by the project owner

| # | Decision |
|---|---|
| D1 | Neon data (`scm`/`public`) is discarded. The new workflow relies only on `manufacturing360` data. |
| D2 | `manufacturing360` is **read-only**: no writes, DDL or data changes from the app or from me. |
| D3 | Agent-owned tables go to **Redis** (local Memurai 4.1.2, Redis 7.2.5-compatible, `127.0.0.1:6379`). |
| D4 | Tables with no data source get **synthetic data, exactly 50 rows**, stored in Redis (never in manufacturing360). |
| D5 | Customer orders (`customer_orders`, `customer_order_items`, `enquiries`) **start empty**; Intake creates them. |
| D6 | Small config tables use their **natural size** (not padded to 50). |
| D7 | Redis persistence: **AOF enabled** (done 2026-12-10, `appendfsync everysec`, rewritten to the config file) plus a deterministic seed script. |
| D8 | Merge level: **clear-cut merges only** (about 59 collections; see section 5). |
| D9 | Finished goods (FG) stock = output of **completed production** (owner's business rule). |

### 1.1 Hard rule: nothing is ever written to manufacturing360 (owner, 2026-12-10)

Enforced in code, in layers (tests: `tests/test_manufacturing360_never_written.py`):
1. `src/data/m360_guard.py` defines "protected" (database name `manufacturing360`, or the configured MANUFACTURING_DATABASE_URL host/port/db).
2. `Settings` disables a legacy `DATABASE_URL` / `INVENTORY_DATABASE_URL` that points at it (a `.env` mistake cannot reach legacy write paths); the URL is kept only as `MANUFACTURING_DATABASE_URL` for the read-only sync.
3. Every connection point refuses a protected database: the inventory and intake pools, the consumer LISTEN connection, the intake backfill, and the owner/admin helper used by migrations and scripts.
4. The only allowed path, `m360.fetch_raw`, opens a read-only session, verifies `SHOW transaction_read_only = on` before sending anything (fail closed), and sends only single plain SELECT statements.
5. A source scan fails the test suite if any file contains write SQL against a manufacturing360 schema.
Not enforceable from code: the database account itself should also be read-only (ask the team).

## 2. Where each table gets its data (Category 2 = 33 tables, after reclassifying 3)

| Bucket | Tables | Source |
|---|---|---|
| A. Derived from manufacturing360 (6) | supplier_materials, supplier_scorecards, supplier_risk_assessments, capacity_calendar, finished_goods_stock, uom_conversions | Computed from real rows and cached in Redis |
| B. Created at runtime, start empty (4) | customer_orders, customer_order_items, enquiries, product_aliases | Intake / agents |
| C. Synthetic seed (8) | customers, customer_commercial_terms, customer_account_controls, approved_substitutes, product_routings, plant_assignment_rules, date_parameters, currencies | Seed script; entity tables 50 rows, config natural size |
| D. Synthetic seed (11) | material_lots, rfqs, rfq_suppliers, supplier_quotes, supplier_delay_events, carriers, shipments, tracking_events, proof_of_delivery, asns, asn_lines | Seed script; 50 rows each except carriers (see open item O3) |
| E. Dropped or rebuilt in code (4) | legacy_test_orders (becomes an order flag), v_order_overview, v_orders_unified, v_order_audit_timeline | - |

Category 1 (13 tables) is read live from manufacturing360 through an adapter (products, materials, BOM, plants, suppliers, POs,
goods receipts, stock, production orders, lines). Category 3 (40 agent tables) starts empty in Redis.

### 2.1 Derivations (from verified data)

| Derived table | Rule | Verified basis |
|---|---|---|
| finished_goods_stock (per product, plant) | sum of `actual_qty` of production orders with status Completed | 50 Completed orders, actual_qty 824-959 (avg 887), all below planned 960; one order per product-plant |
| inventory_stock (material, plant) | `supply_chain.inventory_level` (on_hand, reserved) | 50 rows, 9,041-9,176 on hand |
| supplier_materials | PO `unit_price`, supplier `lead_time_days`, `is_approved` | 50 POs, 1 supplier per material |
| supplier_scorecards | on-time = goods receipt date vs PO `delivery_date`; quality from non_conformance_report by supplier | receipts are 0-1 day early, 50 samples |
| capacity_calendar | production_line `capacity_per_hour` (120) x available hours | uniform 120/hour |

Limits (verified): no warehouse/location in manufacturing360, so stock is plant-level only; defects have no quantity, so rejected
or QC-hold units cannot be sized; nothing is ever deducted (no shipments), so deductions must live in Redis reservations.

## 3. Synthetic-data rules

1. Every synthetic row carries `is_synthetic = true` and is generated from a fixed random seed (re-runnable, identical output).
2. All foreign references must use real manufacturing360 IDs (products PRD-Axx, materials MAT-xxx-nnn, suppliers SUP-nnn,
   plants PLT-xxx-nnn). Neon IDs (PRD-001, P01...) are not used anywhere.
3. Rows must be internally consistent (e.g. a tracking event belongs to an existing shipment; a POD to a delivered shipment).
4. Outputs derived from synthetic rows are demo-grade and must be labelled as such. They are not real shipment or supplier history.
5. Statistical limit: 50 shipments across 50 plants gives about 1 sample per lane. Transport's lane-level (plant, city, mode)
   estimate will rarely have enough samples, so it will use the plant+mode or global fallback level that the code already has.
   The seed should concentrate shipments on fewer lanes if lane-level estimates matter (see O4).

## 4. Data flow after migration

```
 manufacturing360 (Postgres, READ-ONLY)  --adapter-->  Agents  <--repository-->  Redis (state + seeded data)
   products, materials, BOM, plants,                    Intake, Inventory,         agent tables (40),
   suppliers, PO, GRN, inventory_level,                 Allocation, Planning,      synthetic tables (19),
   production orders/batches/lines                      Transport, RFQ, ...        derived caches (6), orders
```

## 5. Collections plan (clear-cut merges only)

73 tables (33 + 40) minus these merges = about 59 collections:

| Merge | Removes |
|---|---|
| stock_reservations + fg_reservations -> reservations | 1 |
| domain_events + allocation_events -> event_log | 1 |
| transport_stats + supplier_lead_time_stats -> stats | 1 |
| allocation_cost_params + date_parameters + currencies + uom_conversions + plant_assignment_rules -> config | 4 |
| service_heartbeats + worker_cursors -> worker_state | 1 |
| customer_order_items embedded in the order record | 1 |
| order_notes embedded in the order record | 1 |
| legacy_test_orders -> order flag | 1 |
| 3 views rebuilt in code | 3 |

73 - 14 = 59. Not merged (higher risk): the 8 proposal-type tables, results tables, supplier/logistics tables.

## 6. Agent-by-agent outlook on this data (UNVERIFIED until built)

| Agent | Outlook |
|---|---|
| Intake | Works; product matching against manufacturing360 SKUs/names; customers come from the synthetic seed |
| Inventory | Works; raw material (about 9,000 each) and FG stock (about 887 per product-plant) both real |
| Allocation | Triggers only on conflicts; orders above FG stock give real shortfalls |
| Planning | Works; real capacity (120/h) and batch durations (8 h); yield (89-99.7%) could size scrap buffers |
| Date proposal | Ready-to-ship part is grounded in real data; the delivery date adds a transit estimate from synthetic history and is labelled as such |
| Transport | Runs on synthetic history (demo-grade), no real data exists |
| RFQ | 1 supplier per material in real data; synthetic quotes/offers needed to compare suppliers |
| Risk | Existing signals come from synthetic tables; real NCR/maintenance data is an unused option |

## 7. Staged plan (each stage needs the owner's go-ahead)

0. Config: add `REDIS_URL`, a backend switch and a seed-version setting. Work on a copy/branch.
1. Data-access layer: repositories wrapping the existing SQL, no behaviour change, existing tests green.
2. manufacturing360 adapter: Category 1 + derived tables (read-only).
3. Redis repositories: idempotency/heartbeats first, then telemetry, proposals, and the order-event outbox last (Streams + consumer groups, replacing triggers and LISTEN/NOTIFY).
4. Seed script: Category 2 buckets C and D (50 rows each, natural-size config), deterministic.
5. Rebuild the three views in code; keep the Date proposal's delivery date, and label the transit part as "estimate from synthetic history" in drafts and API responses (owner decision O2; the earlier idea of switching to a ready-to-ship date was dropped).
6. Verification: tests, golden-set eval, and one email-to-drafts run end to end.

## 8. Open items (resolved 2026-12-10, except O6)

| # | Question | Answer |
|---|---|---|
| O1 | Extra synthetic supplier offers so RFQ has competing suppliers? | **Yes.** Seed additional supplier_materials rows (more suppliers per material) on top of the derived real row, flagged is_synthetic. |
| O2 | Label Transport output built on synthetic history? | **Yes.** Drafts and API responses must say "estimate from synthetic history". |
| O3 | carriers natural size instead of 50? | **Yes.** About 6 carriers (natural size), not 50. |
| O4 | Concentrate shipments on a few lanes? | **Yes.** 50 synthetic shipments concentrated on a few plant-to-city lanes so lane-level statistics have usable samples. |
| O5 | Real customer names/domains available? | **No.** Customers are fully synthetic (50 rows, is_synthetic); test emails must be written to match the seeded customers. |
| O6 | Redis is single-instance, no password, local. | Development only. A shared or production Redis needs backups and auth. |

## 9. Verified facts and limits

- Redis: PING ok, Streams available, JSON/Search modules NOT available, AOF now enabled.
- Not verified: write privileges of `m360_developer` (irrelevant now; D2), Memurai behaviour across a Windows restart, performance.
- No code has been modified; no database other than the local Redis config was changed.
