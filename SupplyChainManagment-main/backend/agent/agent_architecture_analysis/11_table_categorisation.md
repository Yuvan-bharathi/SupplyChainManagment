# 11 - Table Categorisation for the manufacturing360 migration (analysis only)

Method: every `FROM / JOIN / INSERT INTO / UPDATE / DELETE FROM` against `scm.*` or `public.*` in `src/**/*.py` was extracted
(86 distinct logical tables; `public.X` and `scm.X` duplicates counted once; `scm.fn_record_supplier_eta` is a function, excluded).
Each table was assigned to exactly one category and cross-checked against the `manufacturing360` structure
(31 tables, 8 schemas, read-only inspection). Limits: SQL built dynamically or only in migrations/triggers is not seen by this scan.

| Category | Count | Meaning | Where it lives |
|---|---|---|---|
| 1. Use-case, **present** in manufacturing360 | 13 | business/master data the agents read | manufacturing360 (Postgres) |
| 2. Use-case, **NOT present** in manufacturing360 | 36 | business data the agents need but the team DB lacks | gap - decision needed |
| 3. Agent-related | 37 | state, events, proposals, telemetry, config written/owned by agents | **Redis** |

## Category 1 - use case, present in manufacturing360 (13)

All are partial fits unless marked Good; "gap" = what is missing vs the current agent table.

| Agent table | manufacturing360 table | Fit | Gap |
|---|---|---|---|
| products | engineering.product | Good | no aliases / UoM / family |
| materials | supply_chain.material | Good | fewer columns (has reorder_point, safety_stock, UoM) |
| bill_of_materials | engineering.bill_of_materials | Good | - |
| bom_items | engineering.bom_item | Good | no scrap %, validity |
| plants | production.plant | Partial | only name, location, type |
| suppliers | supply_chain.supplier | Partial | has region, rating, lead_time_days, is_approved; no risk/contact fields |
| purchase_orders | supply_chain.purchase_order | Partial | single material per PO, no currency |
| purchase_order_lines | supply_chain.purchase_order | Partial | no header/lines split (lines merged into PO) |
| goods_receipt_notes | supply_chain.goods_receipt | Partial | no accept/reject detail |
| grn_lines | supply_chain.goods_receipt | Partial | no lines |
| inventory_stock | supply_chain.inventory_level | Partial | on_hand/reserved per material+plant only; no lot, location, UoM |
| production_work_orders | production.production_order | Partial | no work centre link |
| work_centers | production.production_line | Partial | capacity_per_hour, oee_target only |

## Category 2 - use case, NOT present in manufacturing360 (36)

| Domain | Tables |
|---|---|
| Customer orders | customer_orders, customer_order_items, enquiries, customers, customer_commercial_terms, customer_account_controls |
| Finished goods and reservations | finished_goods_stock, fg_reservations, stock_reservations, inventory_lots, material_lots |
| Product reference | product_aliases, product_routings, uom_conversions, approved_substitutes |
| Supplier and procurement | supplier_materials, supplier_quotes, supplier_scorecards, supplier_risk_assessments, supplier_delay_events, rfqs, rfq_suppliers |
| Logistics | carriers, shipments, tracking_events, proof_of_delivery, asns, asn_lines |
| Planning calendars and rules | capacity_calendar, plant_assignment_rules, date_parameters, currencies |
| Legacy | legacy_test_orders |
| Derived views (join Cat 2 + Cat 3 data) | v_order_overview, v_orders_unified, v_order_audit_timeline |

Note: the customer-order tables (customer_orders, customer_order_items, enquiries) are written by the agents, but they are
business records, not agent state, so they are classified here. Their destination (Redis vs a new table in manufacturing360)
is an open decision. The 3 views cannot be recreated in Redis and must be rebuilt in application code.

## Category 3 - agent-related, to move to Redis (37)

| Group | Tables | Suggested Redis structure |
|---|---|---|
| Orchestration and events | order_orchestration_runs, order_events, domain_events, service_heartbeats, worker_cursors | Streams + consumer groups (events); hash per run; `SET EX` heartbeats |
| Allocation | allocation_proposals, allocation_events, allocation_conflicts, allocation_cost_params, inventory_review_queue, inventory_check_plans, inventory_check_runs | hash/string-JSON per proposal; sorted-set queues; stream for events |
| Date proposals and changes | order_date_proposals, order_change_requests, order_notes | JSON string keyed by order id |
| Planning, transport, risk | planning_results, planning_tentative_load, transport_plans, transport_stats, risk_alerts, shortage_alerts, simulation_runs, replenishment_proposals, unmapped_product_queue | JSON per key + index sets |
| RFQ and quotes | quotes, rfq_recommendations, supplier_updates, supplier_lead_time_stats | JSON per key + index sets |
| Comms, docs, copilot | communication_drafts, documents, copilot_queries | JSON / streams; large files outside Redis |
| Telemetry and learning | agent_calls, agent_feedback | Streams (append-only); feedback similarity needs a scan or index |
| API platform | api_idempotency, webhook_subscriptions, webhook_deliveries, processed_emails | `SET NX EX` (idempotency/email dedupe), hashes, streams |

## Cross-checks and caveats

- 13 + 36 + 37 = 86 logical tables, matching the scan.
- Tables in the Neon DB that the scanned code does not reference (e.g. business_calendars, inventory_movements, storage_locations,
  warehouses, customer_terms) are not categorised here; they may be used through migrations or dynamic SQL (not verified).
- Several Category 1 tables are written by agents too (inventory_stock via reservations/receipts): see doc 10 section 4.
