# 10 - Schema Migration Mapping (analysis only, nothing implemented)

Goal: move the agents from the Neon `supply_chain_management` DB (`scm` / `public` schemas) to the team DB `manufacturing360`
(PostgreSQL 19 on `192.168.81.97`), using a **hybrid**: reference/master data is read from `manufacturing360`;
**agent-owned tables move to Redis**.

Evidence: `manufacturing360` was inspected read-only (session set to `default_transaction_read_only`); the code was scanned for
`FROM/JOIN/INSERT/UPDATE/DELETE` against `scm.*` / `public.*` (89 distinct tables referenced in `src/`).
No Redis usage exists today in `requirements.txt`, `docker-compose.yml` or `src/`.

## 1. What manufacturing360 contains

8 schemas, 31 base tables, **50 rows each** (sample-sized), no views, all IDs are `varchar`, names are singular.

| Schema | Tables |
|---|---|
| supply_chain | supplier, material, purchase_order, inventory_level, goods_receipt |
| engineering | product, bill_of_materials, bom_item, process_specification, engineering_change_order |
| production | plant, production_line, production_order, production_batch |
| maintenance | asset, failure_mode, sensor_reading, work_order, work_order_spare_part |
| quality | inspection_record, defect, non_conformance_report, spc_control_chart |
| workforce | employee, training_record, safety_incident, environmental_metric |
| cost_digital_twin | cost_center, cost_record, digital_twin_model, decision_scenario |
| public | (empty) |

It has **no** customers, customer orders, enquiries, quotes, RFQs, allocation, transport, carriers, calendars, UoM conversions,
lots, warehouses, or any agent/event table.

## 2. Reference tables the agents only READ - mapping

| Agent table (scm) | manufacturing360 candidate | Fit | Differences to handle |
|---|---|---|---|
| products | engineering.product | Good | `product_name, sku, version, lifecycle_stage`; no aliases/UoM/family; `bom_id` on product AND `product_id` on BOM (circular FK) |
| materials | supply_chain.material | Good | has `reorder_point, safety_stock, unit_of_measure`; fewer columns (scm has 14) |
| bill_of_materials / bom_items | engineering.bill_of_materials / bom_item | Good | `quantity_per_unit`, `unit_of_measure`; no scrap %/validity dates beyond `effective_date` |
| plants | production.plant | Partial | `plant_name, location, plant_type` only |
| suppliers | supply_chain.supplier | Partial | `region, rating, lead_time_days, is_approved`; scm has richer risk/contact fields |
| purchase_orders / purchase_order_lines | supply_chain.purchase_order | Partial | team table is single-material per PO (no header/lines split); no currency |
| goods_receipt_notes / grn_lines | supply_chain.goods_receipt | Partial | no lines, no per-line accept/reject |
| production_work_orders | production.production_order (+ production_batch) | Partial | status/priority/qty/schedule present; no work centre |
| work_centers | production.production_line | Partial | `capacity_per_hour, oee_target` |

## 3. Read-only reference tables with NO equivalent (features lose their data source)

customers, customer_commercial_terms, customer_account_controls, supplier_materials (supplier-to-material price/MOQ/lead time),
supplier_quotes, supplier_scorecards, supplier_risk_assessments, supplier_delay_events, approved_substitutes, carriers,
shipments, tracking_events, proof_of_delivery, asns/asn_lines, uom_conversions, currencies, product_routings,
capacity_calendar, business_calendars, plant_assignment_rules, date_parameters, material_lots, storage_locations, warehouses.

Impact (code-verified read paths): Intake customer resolution, RFQ supplier ranking/lead-time model, Transport planning,
Planning (routings, finite capacity), Allocation (substitutes, UoM, plant rules), Risk (delay events/scorecards).
Each needs either a new table added to manufacturing360 by the team, a Redis-held reference dataset, or a feature cut.

## 4. Stateful stock tables (read AND written) - needs a decision

inventory_stock, finished_goods_stock, stock_reservations, fg_reservations, inventory_lots, inventory_movements (all written by
inventory_server, state_machine, order_changes, allocation_approval).

- manufacturing360 has only `supply_chain.inventory_level` (`material_id, plant_id, qty_on_hand, qty_reserved`): no lots, no
  warehouse/location, no finished-goods (product-level) stock, no reservation rows, no movements.
- If reservations live in Redis but stock stays in Postgres, `qty_reserved` and Redis diverge unless one is declared the source of truth.
- Since the DB user is not allowed to write, treat `inventory_level` as a read-only snapshot and compute availability as
  `qty_on_hand - qty_reserved(Postgres) - reservations(Redis)`. This must be agreed with the team.

## 5. Agent-owned tables -> Redis (written by the agents)

| Group | Tables | Natural Redis structure | Concern |
|---|---|---|---|
| Orders (system of record) | public/scm.customer_orders, customer_order_items, enquiries, processed_emails | JSON docs + secondary index sets; `SET NX` for dedupe | Orders are the business record; needs AOF persistence + backups. List/filter endpoints need index keys |
| Orchestration | order_orchestration_runs, order_events (outbox), domain_events, service_heartbeats, worker_cursors | Streams + consumer groups, hash per run, `SET EX` heartbeats | Replaces Postgres triggers, LISTEN/NOTIFY, lease, dedupe_key, dead-letter (`XAUTOCLAIM`, DLQ stream) |
| Allocation | allocation_proposals, allocation_events, allocation_conflicts, inventory_review_queue, allocation_cost_params | Hash/JSON per proposal, sorted sets for queues | Verifier needs consistent read-modify-write (Lua / WATCH) |
| Date/changes | order_date_proposals, order_change_requests, order_notes | JSON docs by order id | Approval state machine needs atomic transitions |
| Comms/docs | communication_drafts, documents, copilot_queries | JSON / streams | Document bodies may be large (PDF bytes: keep in object storage, not Redis) |
| Agent telemetry | agent_calls, agent_feedback | Streams (append-only); feedback needs lexical similarity | Today it is SQL-queried; will need scan/index or RediSearch |
| Planning/transport/RFQ outputs | planning_results, planning_tentative_load, transport_plans, transport_stats, quotes, rfq_recommendations, supplier_updates, supplier_lead_time_stats, replenishment_proposals, shortage_alerts, risk_alerts, simulation_runs | JSON docs / hashes | Aggregate-style reads (stats) lose SQL |
| API platform | api_idempotency, webhook_subscriptions, webhook_deliveries | `SET NX EX` (best fit), hashes, streams | - |
| Views | v_order_overview, v_orders_unified, v_order_audit_timeline | none: joins must be rebuilt in Python | Several API list endpoints depend on these |

## 6. Structural risks of the Redis choice (facts from the code)

1. Postgres triggers + LISTEN/NOTIFY drive the order hand-off (migration 030). Redis has no triggers: producers must XADD explicitly.
2. `save_order` and the allocation approval path rely on multi-table transactions; Redis offers only single-shard atomicity (MULTI/Lua).
3. Many API endpoints (79 in `api_v1`) assume SQL filtering/pagination/joins; each needs a Redis index design.
4. Durability: Redis defaults are not durable; AOF (or managed Redis with persistence) is required for orders and events.
5. Data from Redis and Postgres cannot be joined, so cross-source views must be assembled in application code.
6. `psycopg` and raw SQL are used in ~40 modules (`src/agents`, `src/mcp_servers`, `src/orchestrator`, `src/engine`, `src/api_v1`), so the data-access layer is spread rather than centralised: a repository/adapter layer would be needed.

## 7. Cannot verify yet

- Whether `m360_developer` has write privileges, and whether Redis exists (host/port/version/persistence).
- Whether the team plans to add customer/quote/transport tables to manufacturing360 later (you confirmed: "this is everything").
- Sample data content (row values were not read; only structure and counts).
