# 04 – Database Schema

## 1. Technology and connectivity

| Item | Finding | Evidence |
|---|---|---|
| Engine | **PostgreSQL on Neon** (serverless, SSL required) | `.env.example`, `config.py:17` |
| Database name | `supply_chain_management` (from `.env.example`) | `.env.example` |
| Schemas | `public` (legacy dataset + email-intake tables) and **`scm`** (everything the agents own) | migrations |
| Driver / ORM | **psycopg 3 + psycopg_pool**, raw SQL, `dict_row`. **No ORM** (no SQLAlchemy). | `requirements.txt` |
| Pools | `db_server.get_db_pool()` (intake MCP server, `DATABASE_URL`, min/max from `DB_POOL_*`); `inventory_server.get_inv_connection()` (everything else, `INVENTORY_DATABASE_URL`); `platform/db.connection()` wraps the latter. | `db_server.py:27`, `platform/db.py:20` |
| Roles (least privilege) | `order_intake_service` (intake tables), `inventory_agent_service` (scm.*), owner/admin only for migrations/seed (`ADMIN_DATABASE_URL`, `platform/admin_db.py`). `effective_inventory_db_url` fails fast when unset or still a placeholder. | `002_least_privilege_role.sql`, `config.py:146` |
| Resilience | keepalive kwargs + `run_with_operror_retry` + `reset_inv_pool` for Neon connection drops | `src/db/resilience.py` |
| Messaging inside the DB | `pg_notify('inventory_events'|'order_events')`, `LISTEN` in the orchestrator, advisory locks, `FOR UPDATE` row locks | `030_event_outbox.sql`, `consumer.py` |
| **Vectors / pgvector** | **Not implemented** (no `CREATE EXTENSION vector`, no vector columns) | grep of `migrations/` |
| Migrations | 001, 002, 003, 010, 020, 030, 031, 032, 033, 034, 040, 041, 050, 051, 052 – idempotent (`IF NOT EXISTS`, `DROP CONSTRAINT IF EXISTS`), applied with `scripts/apply_migration.py [--dry-run]`; `platform/schema_check.py` refuses to start staging/prod if 050/051/052 objects are missing. | `migrations/`, `README.md` |

### Important schema caveat (doc vs. code)
`migrations/001_init.sql` creates `public.orders` and `public.order_items`, **but the running code never uses them**. The agents read/write **`public.customer_orders`** and **`public.customer_order_items`**, which hold both dataset orders (≈901 rows, loaded by `scripts/load_dataset.py` / `load_supply_chain_data.py`) and email-intake orders; they were extended by `scripts/consolidate_order_tables.py` (`ADD COLUMN id, email_message_id, client_name, po_number, customer_tax_id, currency, ship_to_address, confidence, raw_extraction`). Their full DDL therefore **is not in `migrations/`**; columns below are reconstructed from the INSERT/SELECT statements and are marked *(inferred)*.

## 2. Table catalogue by role

### 2.1 Request / user data (email intake)

#### `public.processed_emails` – idempotency + classification log (001, 003, 050)
| Column | Type | PK/FK | Null | Purpose |
|---|---|---|---|---|
| id | BIGSERIAL | PK | no | surrogate |
| message_id | TEXT UNIQUE | (FK target) | no | RFC-5322 Message-ID; idempotency key |
| sender | TEXT | | no | From address |
| subject | TEXT | | yes | |
| received_at | TIMESTAMPTZ | | yes | |
| classification | TEXT CHECK | | no | `order, enquiry, not_order, needs_review, error, order_change, supplier_update` |
| processed_at | TIMESTAMPTZ | | no | default now() |

#### `public.customer_orders` *(inferred; shared by dataset + email orders)*
| Column | Type | PK/FK | Null | Purpose |
|---|---|---|---|---|
| id | BIGINT (backfilled, see consolidate script) | surrogate | – | numeric id; dataset rows numbered from 1001 |
| order_id | TEXT | PK (dataset) | yes for new email rows | business id; intake sets `SO-E{id:05d}` after insert |
| email_message_id | TEXT UNIQUE | FK-like → `processed_emails.message_id` | yes | present ⇒ email-originated |
| client_name, po_number / customer_po_no, customer_tax_id | TEXT | | yes | extracted header |
| currency / currency_code, ship_to / ship_to_address, payment_terms | TEXT | | yes | duplicated columns (dataset vs intake naming) |
| total_amount | NUMERIC | | yes | |
| requested_date | DATE | | yes | = latest item `expected_delivery_date` |
| status | TEXT CHECK | | yes | `extracted, needs_review, approved, rejected, confirmed, promised, cancelled` + dataset statuses (050 widens the check) |
| confidence | NUMERIC(3,2) | | yes | server-recomputed |
| raw_extraction | JSONB | | yes | audit: source, notes, enrichment, server_evaluated_* |
| customer_id | TEXT | | yes | fuzzy-matched master id (050) |
| plant_id | TEXT | | yes | NULL at intake; resolved later |
| created_at | **TEXT** (inserted as `NOW()::text`) | | yes | note: text, not timestamptz |

Triggers: `trg_customer_orders_after_insert`, `trg_customer_orders_after_update` (030) → outbox.

#### `public.customer_order_items` *(inferred)*
| Column | Type | PK/FK | Null | Purpose |
|---|---|---|---|---|
| id | BIGSERIAL | PK | no | |
| item_id | TEXT | | | `ITM-E{order:04d}-{n:02d}` |
| order_id | TEXT | | | business order id |
| order_fk_id | BIGINT | FK → customer_orders.id | | |
| product_id | TEXT | | | `sku` or `'PRD-EMAIL'` placeholder at intake; resolved to catalogue by Inventory agent |
| sku, product | TEXT | | | extracted |
| quantity | INT | | | |
| unit_price, line_total | NUMERIC | | yes | |
| expected_delivery_date | DATE/TEXT | | yes | |

#### `public.enquiries` (003)
| Column | Type | PK/FK | Null | Purpose |
|---|---|---|---|---|
| id | BIGSERIAL | PK | no | |
| email_message_id | TEXT UNIQUE | FK → processed_emails.message_id | no | |
| client_name, contact_phone, product | TEXT | | yes | |
| contact_email | TEXT | | no | |
| enquiry_type | TEXT CHECK | | no | `price_quote, availability, lead_time, bulk_purchase, general` |
| quantity | INT CHECK >0 | | yes | |
| target_price | NUMERIC(14,2) | | yes | |
| currency | CHAR(3) | | no | default INR |
| expected_delivery_date | DATE | | yes | |
| message_summary | TEXT | | no | LLM 1–3 sentence summary (untrusted-safe) |
| missing_information | JSONB | | no | list |
| status | TEXT CHECK | | no | `new, quoted, converted_to_order, closed` |
| converted_order_id | BIGINT | FK → `orders(id)` (legacy table!) | yes | **note:** FK still points at unused `orders`; `save_order` sets it to `customer_orders.id` – a latent FK mismatch **[cannot verify how Neon actually enforces it]** |
| confidence | NUMERIC(3,2) | | no | |
| raw_extraction | JSONB | | no | |
| created_at | TIMESTAMPTZ | | no | |

### 2.2 Agent execution, orchestration and audit

#### `scm.order_events` – transactional outbox (030, 032, 040)
| Column | Type | Key | Null | Purpose |
|---|---|---|---|---|
| event_id | BIGSERIAL | PK | no | |
| event_type | TEXT CHECK | | no | `order_created, order_approved, order_amended, supplier_delay, stock_status_changed, proposal_expired, allocation_approved, allocation_rejected, donor_reallocated, date_proposal_rejected` |
| order_id, material_id, plant_id | TEXT | | yes | |
| source | TEXT | | no | `intake` default |
| dedupe_key | TEXT UNIQUE | | no | idempotent enqueue |
| status | TEXT CHECK | | no | `pending, processing, done, failed` |
| attempts | INT | | no | |
| next_attempt_at | TIMESTAMPTZ | | no | backoff |
| last_error | TEXT | | yes | |
| created_at / processed_at | TIMESTAMPTZ | | no / yes | |
(+ a payload column added by `fn_enqueue_order_event_payload` in 032 – **[exact column not shown in the parts read]**)

#### `scm.order_orchestration_runs` – LangGraph run state (032, 033, 040)
| Column | Type | Key | Null | Purpose |
|---|---|---|---|---|
| run_id | TEXT | PK | no | `ORCH-xxxxxxxxxxxx` |
| order_id | TEXT | | no | |
| event_id | BIGINT | FK → order_events | yes | |
| plant_id, plant_source | TEXT | | yes | |
| state | TEXT CHECK | | no | `received, inventory_check, awaiting_planner_approval, inventory_resolved, pending_other_agents, ready_for_review, provisional, confirmed, rejected, needs_planner_attention, failed` |
| inventory_result | JSONB | | yes | full InventoryResult (this is the "checkpoint") |
| pending_agents / pending_proposal_ids / skipped_steps | JSONB | | no | |
| summary, last_error, failed_stage, date_proposal_id | TEXT | | yes | |
| created_at, updated_at | TIMESTAMPTZ | | no | |

#### `scm.agent_calls` – audit of every sub-agent invocation (032, 050)
| Column | Type | Key | Null | Purpose |
|---|---|---|---|---|
| call_id | BIGSERIAL | PK | no | |
| run_id | TEXT | FK → order_orchestration_runs ON DELETE CASCADE | no | |
| agent | TEXT | | no | inventory/rfq/transport/production_planning |
| request, response | JSONB | | no / yes | full payloads |
| status | TEXT | | no | ok, error, pending_approval, … |
| duration_ms | INT | | yes | |
| error | TEXT | | yes | |
| llm_calls, input_tokens, output_tokens | INT | | no | from usage scope |
| cost_usd | NUMERIC(12,6) | | no | tokens × configured per-1k price |
| model_ids | JSONB | | no | |
| policy_version | TEXT | | yes | `PROMPT_POLICY_VERSION` ("2026.12") |
| created_at | TIMESTAMPTZ | | no | |

#### `scm.inventory_check_plans` / `scm.inventory_check_runs` (010, 030)
| Table | Columns |
|---|---|
| `inventory_check_plans` | plan_id **PK**, request_id (idx), order_id, payload JSONB, status CHECK(`draft,committed,superseded,expired,failed`), created_at, expires_at |
| `inventory_check_runs` | run_id **PK**, request_id **UNIQUE**, order_id, trigger, mode CHECK(`agent,deterministic`), overall_route, result JSONB, tool_calls JSONB, llm_calls, llm_retries, duration_ms, error, plant_id, plant_source, order_to_check_ms, created_at |
The plan row is the **working memory shared between the six inventory tools** (the LLM only passes `plan_id`).

#### `scm.inventory_lots` (034) – per-lot allocation result
lot_id **PK**, run_id FK→orchestration_runs (CASCADE), order_id, order_item_id, product_id, qty NUMERIC(12,3), source CHECK(`S1_free_fg,S2_fg_reallocation,S3_free_rm,S4_rm_reallocation,S5_purchase`), status CHECK(`allocated,pending_planner_approval,shortfall`), fg_origin_warehouse_id, bom_id, reserved_refs JSONB, donor_orders JSONB, proposal_id, shortfalls JSONB, next_agents JSONB, flags JSONB, created_at, updated_at.

#### `scm.service_heartbeats` (030)
service_name **PK**, status, last_heartbeat_at, details JSONB, updated_at – drives `/healthz` and `stream-order`.

#### `scm.worker_cursors` (050)
worker **PK**, last_event_id BIGINT, updated_at – durable cursor for the comms drafter etc.

### 2.3 Allocation (020)
| Table | Key columns |
|---|---|
| `scm.allocation_conflicts` | conflict_id **PK**, plant_id, material_ids TEXT[], order_ids TEXT[], orderset_hash, trigger, status CHECK(`open,proposal_ready,approved,rejected,superseded,expired,closed`), detected_at, updated_at. **Unique partial index** `(plant_id, orderset_hash) WHERE status IN ('open','proposal_ready')`. |
| `scm.allocation_proposals` | proposal_id **PK**, conflict_id **FK**→conflicts, status CHECK(`pending_approval,approved,rejected,stale,expired,superseded,needs_information`), options JSONB, recommended_option, baselines JSONB, risk_signals JSONB, verifier_report JSONB, rationale, mode, votes, prompt_version, model_id, tool_trace JSONB, llm_calls, repair_count, duration_ms, created_at, expires_at, decided_by/at, decision_option, decision_note. **This table stores LLM trace/cost/verification evidence.** |
| `scm.allocation_events` | event_id PK, order_id, event_type CHECK(`reallocated_in,reallocated_out,promise_at_risk,awaiting_substitute_approval`), proposal_id, payload, created_at, consumed_at |
| `scm.inventory_review_queue` | review_id **PK**, conflict_id, proposal_id, order_id, reason, missing_fields JSONB, errors JSONB, status CHECK(`open,in_review,resolved,dismissed`), resolved_* – **human review queue for failed agent output** |
| `scm.approved_substitutes`, `scm.customer_commercial_terms`, `scm.allocation_cost_params`, `scm.order_notes` | reference/input data. `order_notes.note_text` is the **untrusted free text the LLM reads for risk signals**. `*_params` rows are flagged `is_synthetic` (business assumptions). |

### 2.4 Downstream agents (040, 051)
| Table | Key columns |
|---|---|
| `scm.rfq_recommendations` | recommendation_id **PK**, request_id **UNIQUE**, order_id, lot_id, plant_id, status CHECK(`proposed,needs_information,no_supplier,failed`), critical_material_id, latest_arrival_date, material_ready_date, materials JSONB, rationale, mode, verifier_report JSONB, llm_calls, repair_count, flags, assumptions |
| `scm.planning_results` | plan_result_id **PK**, request_id UNIQUE, order_id, plant_id, provider, status CHECK(`achievable,not_achievable,mixed,failed`), results JSONB, flags, assumptions |
| `scm.planning_tentative_load` | load_id PK, plan_id, request_id, order_id, lot_id, plant_id, work_center_id, load_date, units CHECK ≥0, status CHECK(`held,released`), released_at |
| `scm.transport_plans` | transport_plan_id **PK**, request_id UNIQUE, order_id, lot_id, origin, destination, request_mode CHECK(`estimate,plan`), mode, carrier_id, ready_to_ship_date, dispatch_date, transit_days_p50/p80, delivery_date, confidence CHECK(`high,medium,low`), basis JSONB, flags, assumptions |
| `scm.order_date_proposals` | proposal_id **PK**, order_id, run_id FK→orchestration_runs (CASCADE), status CHECK(`ready_for_review,needs_planner_attention,provisional,confirmed,rejected,superseded`), lots JSONB, items JSONB, first/complete_delivery_date, requested_dates JSONB, meets_request, days_late, confidence, critical_stage, flags, validation_report JSONB, assumptions, explanation, decided_by/at, decision_note, override_delivery_date, override_reason |
| `scm.date_parameters` | param_key **PK**, value_text, value_num, description, is_assumption – buffers/weights (INBOUND_QC_DAYS, RFQ_WEIGHT_*, CALENDAR_ID…) |
| `scm.supplier_lead_time_stats`, `scm.transport_stats` | learned P50/P80 stats (`stat_key` PK, `sample_n`, `confidence`, `basis_level`), refreshed daily |
| `scm.product_routings` (051) | PK `(product_id, plant_id, seq)`, work_center_id, load_factor, lag_days, operation_name, source, loaded_by/at |

### 2.5 Agent platform (050, 052)
| Table | Purpose / key columns |
|---|---|
| `scm.domain_events` | **append-only public event feed**: event_id PK, event_type (`order.received`, `proposal.created`, `date.proposed`, `draft.created`…), schema_version, entity_type/id, order_id, plant_id, payload JSONB, actor, created_at |
| `scm.webhook_subscriptions` / `scm.webhook_deliveries` | outbound fan-out: target_url must be `https://`, event_types JSONB with wildcards, delivery cursor `last_event_id`; deliveries `UNIQUE(subscription_id,event_id)`, status `pending,delivered,failed,dead`, attempts, backoff |
| `scm.api_idempotency` | scope_key PK (principal\|route\|key), fingerprint, state, status_code, body JSONB, expires_at |
| `scm.agent_feedback` | **learning loop**: feedback_id PK, agent, feedback_type CHECK(8 kinds), entity_type/id, order_id, field_name, agent_value JSONB, human_value JSONB, agreed BOOL, reason, agent_confidence, policy_version, context JSONB (input text for few-shot), actor |
| `scm.communication_drafts` | draft_id PK, kind CHECK(8), audience CHECK(`customer,supplier`), order_id, related_id, to_address, subject, body_text, **facts JSONB (grounding source)**, generator CHECK(`template,llm`), status CHECK(`pending_review,approved,sent,rejected,failed,superseded`), in_reply_to, dedupe_key UNIQUE, review/sent metadata |
| `scm.quotes` | quote_id PK, enquiry_id, customer_id, contact_email, plant_id, lines JSONB, total_amount, earliest_delivery, confidence, assumptions, flags, valid_until, status CHECK(7), converted_order_id |
| `scm.order_change_requests` | change_id PK, order_id, source, email_message_id UNIQUE, change_type CHECK(7), po_number, requested_changes JSONB, impact JSONB, match_confidence, status CHECK(`pending_review,approved,applied,rejected,unmatched,failed`) |
| `scm.risk_alerts` | alert_id PK, alert_type CHECK(5), severity CHECK(4), order/material/supplier/plant, causes, suggested_actions, evidence, dedupe_key (**partial unique while open**), status, ack/resolved metadata |
| `scm.supplier_updates` | update_id PK, email_message_id UNIQUE, supplier_id, po_number, material_id, update_type CHECK(5), quoted_unit_price, new_eta, previous_eta, extracted JSONB, confidence, status CHECK(`pending_review,applied,rejected`) (+`erp_writeback_ref/note` from 051) |
| `scm.simulation_runs` | simulation_id PK, scenario JSONB, result JSONB, requested_by, duration_ms |
| `scm.copilot_queries` | query_id PK, asked_by, question, answer, citations JSONB, tool_trace JSONB, mode (`llm|deterministic`), rating SMALLINT(-1..1) – **this is the only conversation log, one row per question, no multi-turn context** |
| `scm.customer_account_controls` | customer_id PK, credit_hold, blocked, credit_limit, reason |
| `scm.documents` (052) | document_id PK, doc_type CHECK(10), entity_type/id, order_id, version, status CHECK(`draft,approved,issued,rejected,superseded`), title, file_name, mime_type, **content BYTEA**, content_sha256, facts JSONB, facts_sha256, checks JSONB, blocking_issues, template_version; `UNIQUE(doc_type, entity_id, version)` |
| Views | `scm.v_order_audit_timeline`, `scm.v_orders_unified`, `scm.v_order_overview` (050) join dataset + intake orders with workflow state; thin `scm.*` views over `public.*` tables (POs, ASNs, RFQs, shipments, suppliers' scorecards, capacity calendar…, 020/040) |

### 2.6 Master / operational data (010, 033, 034) – agent *inputs*
`scm.plants`, `warehouses`, `storage_locations`, `products` (PK product_id, UNIQUE sku), `materials`, `uom_conversions`, `bill_of_materials`, `bom_items` (UNIQUE(bom_id,material_id)), `material_policies`, `material_lots`, `business_calendars`, `suppliers`, `supplier_materials` (UNIQUE(supplier_id,material_id), MOQ, order_multiple), `inventory_stock` (CHECK allocated+reserved+damaged+blocked+qc_hold ≤ on_hand), `inventory_movements`, `stock_reservations` (type `soft|hard`, `released_at`), `inventory_projections`, `shortage_alerts`, `shortage_impacts`, `replenishment_proposals`, `transfer_proposals`, `finished_goods_stock` (UNIQUE(product_id,location_id)), `fg_reservations`, `plant_assignment_rules`, `product_aliases` (exact SKU/name → product; partial unique indexes), `unmapped_product_queue` (PK(order_id,item_id)), `legacy_test_orders`. Every row carries `tenant_id` (default `T001`) and many `is_synthetic` flags – a lot of reference data is **synthetic seed data**, not real master data (see `scripts/seed_*.py`).

## 3. Relationships (high level)

```
processed_emails 1─1 customer_orders (email_message_id) 1─* customer_order_items (order_fk_id)
processed_emails 1─1 enquiries (email_message_id)
customer_orders ──trigger──► order_events ──consumer──► order_orchestration_runs 1─* agent_calls
order_orchestration_runs 1─* inventory_lots · 1─* order_date_proposals
allocation_conflicts 1─* allocation_proposals ─(approve)─► stock_reservations / fg_reservations ─► order_events
inventory_check_plans ─(plan_id)─► inventory_check_runs
domain_events ◄─ triggers/emit_event ─► webhook_deliveries, comms drafter (worker_cursors)
products 1─* bill_of_materials 1─* bom_items *─1 materials ; suppliers *─* materials (supplier_materials)
```
Most cross-table links between order data and `scm` are **soft (TEXT business ids, no FK)** because `public.customer_orders` is a shared dataset table – integrity is enforced in code and by the verifiers rather than by the database.

## 4. How data is inserted / updated / retrieved / deleted

| Operation | Who | How |
|---|---|---|
| Insert intake | `db_server.save_order/save_enquiry/record_non_order_email` | one transaction, `ON CONFLICT` upsert for idempotency |
| Insert outbox | DB triggers | `fn_enqueue_order_event` with `ON CONFLICT (dedupe_key) DO NOTHING` |
| Claim event | `consumer.claim_next_event` | `pending→processing` with lease; `mark_event_done`; failure ⇒ backoff or `failed` |
| Agent persistence | each agent | `INSERT … ON CONFLICT (request_id) DO NOTHING` (RFQ, planning, transport) ⇒ replays are no-ops |
| Reservations | Inventory tools / approval | soft reservations with `expires_at` (`RESERVATION_TTL_DAYS`=14); released by `reservation_cleaner` hourly or on rejection/cancel |
| Updates by humans | API services | status transitions guarded by `FOR UPDATE` + state checks; idempotency keys (`api_idempotency`) |
| Deletes | **Almost none.** Records are superseded/expired/released, not deleted. Hard deletes only in explicitly destructive scripts (`purge_test_orders.py`, `run_evals_allocation.py`; guarded by `ALLOW_DESTRUCTIVE_TESTS=1`). The intake role has `REVOKE DELETE, TRUNCATE` on enquiries. |

## 5. Which agent touches which tables (matrix)

| Agent | Reads | Writes |
|---|---|---|
| Intake | processed_emails, customer_orders, enquiries, customers master, agent_feedback | processed_emails, customer_orders, customer_order_items, enquiries |
| Pre-router → Supplier | suppliers, purchase_order_lines | supplier_updates, processed_emails, domain_events |
| Pre-router → Order change | v_orders_unified, customer_orders, reservations, planning_tentative_load, runs | order_change_requests, domain_events |
| Orchestrator | order_events, runs, agent_calls, inventory_lots | order_orchestration_runs, agent_calls, order_date_proposals |
| Inventory | master data, stock, reservations, orders | plans, runs, reservations, shortage_*, replenishment_proposals, inventory_lots, allocation_proposals/conflicts (ladder), unmapped_product_queue |
| Allocation | conflicts, stock, terms, substitutes, order_notes | allocation_conflicts/proposals, inventory_review_queue |
| RFQ | suppliers, supplier_materials, lead-time stats, scorecards, risk, quotes, POs | rfq_recommendations |
| Transport | transport_stats, shipments, POD | transport_plans |
| Planning | capacity_calendar, product_routings, work_centers | planning_results, planning_tentative_load |
| Comms | v_orders_unified, order_date_proposals, processed_emails, domain_events | communication_drafts, worker_cursors, domain_events |
| Risk | proposals, runs, shortage_alerts, supplier stats | risk_alerts, communication_drafts |
| Copilot | read_models + whitelisted queries | copilot_queries |
| Documents | POs, GRNs, suppliers, plants, quotes | documents, domain_events |

## 6. Memory / vector / conversation tables – explicit status
| Category | Status |
|---|---|
| Conversation history | **Not implemented** (copilot logs single Q&A rows only) |
| Short-term agent memory | **Not implemented** as persistence; ReAct message list lives in process memory for one invocation |
| Long-term memory | **Partial**: `scm.agent_feedback` (human corrections) reused as few-shot examples by lexical similarity |
| Tool results | Stored in `scm.agent_calls.response`, `allocation_proposals.tool_trace`, `copilot_queries.tool_trace`, `inventory_check_runs.tool_calls` |
| Intermediate state | `inventory_check_plans`, `order_orchestration_runs.inventory_result`, `inventory_lots`, `planning_tentative_load` |
| Final outputs | `order_date_proposals`, `allocation_proposals`, `rfq_recommendations`, `communication_drafts`, `quotes`, `documents` |
| Vector embeddings / pgvector | **Not implemented** |
