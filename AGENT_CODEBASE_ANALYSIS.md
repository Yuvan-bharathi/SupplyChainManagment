# Agent Codebase Analysis (`Supply Chain & Procurement Ai/SupplyChainManagement`)

**Branch:** `feature/UIAlignment/yuvan`  
**Inspection Basis:** Direct code inspection of `src/api.py`, `src/api_v1/*`, `src/main.py`, `src/workers.py`, `src/dispatcher.py`, `src/agent/*`, `src/orchestrator/*`, `src/agents/*`, `src/mcp_servers/*`, `src/platform/*`, `src/services/*`, and `tests/*`.

---

## 1. Architecture & Execution Model

- **HTTP Service (`src/api.py`, `src/api_v1/router.py`):** FastAPI service exposing `/health`, `/healthz`, `/v1/*` legacy routes, and `/api/v1/*` (`orders.py`, `proposals.py`, `intake.py`, `workflows.py`, `insights.py`, `events.py`, `ops.py`).
- **Auth & Tenant Context (`src/platform/auth.py`, `src/api_v1/deps.py`):** Supports `AUTH_MODE=oidc|hs256|disabled` (`disabled` blocked in staging/production). Parses `sub`, `name`, `roles` (`viewer`, `planner`, `senior_planner`, `buyer`, `sales`, `admin`, `service`), and `tenant_id` (`AUTH_TENANT_CLAIM="tid"`). *Critical Gap:* `tenant_id` is parsed onto `Principal.tenant_id` but is **not** propagated into `api_v1` or `orchestrator` SQL queries.
- **LLM Gateway (`src/agent/domo_llm.py`, `src/platform/llm.py`):** `DomoChatModel` (`POST https://{DOMO_INSTANCE}.domo.com/api/ai/v1/text/generation`) with `CircuitBreaker` (`LLM_CIRCUIT_FAILURE_THRESHOLD=5`, `LLM_CIRCUIT_RESET_SECONDS=120`), token/usage tracking (`UsageTotals`), and deterministic fallbacks in most agents.
- **Database & Resilience (`src/platform/db.py`, `src/mcp_servers/inventory_server.py`, `src/db/resilience.py`):** Requires `INVENTORY_DATABASE_URL` (`psycopg_pool.ConnectionPool`, `run_with_operror_retry` 3 attempts).
- **No LangGraph Checkpointer:** Durable state lives in PostgreSQL (`scm.order_orchestration_runs`, `scm.inventory_lots`, `scm.agent_calls`, `scm.order_date_proposals`, `scm.communication_drafts`, `scm.risk_alerts`, `scm.simulation_runs`, `scm.copilot_queries`).
- **Event Outbox Consumer (`src/orchestrator/consumer.py`):** Uses `LISTEN order_events` / `LISTEN inventory_events` + polling (`ORCH_POLL_SECONDS=10`), atomic `FOR UPDATE SKIP LOCKED` with lease (`ORCH_CLAIM_LEASE_SECONDS=900`), micro-batching (`BATCH_WINDOW_SECONDS=10.0`), and exponential backoff up to `ORCH_MAX_ATTEMPTS=5`.
- **Background Workers (`src/main.py`, `src/workers.py`):** `APScheduler` polls IMAP mailbox and runs `webhooks` (15s), `comms_drafter` (60s), `risk_scan`, and `supplier_followups` (24h).

---

## 2. Verified Agent & Orchestrator Inventory (14 Components)

| # | Component | File Path | Framework / Model | Trigger | Tools / DB / MCP | Outputs & Persistence | Status |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- | :---: |
| **1** | **Order Intake Agent** | `src/agent/graph.py`, `pre_router.py` | LangGraph `create_react_agent` + `DomoChatModel` (+ regex fallback) | `main.py` IMAP poller (`process_email_message(uid)`) | `MultiServerMCPClient` stdio (`db_server`, `mail_server`, `document_server`) | `customer_orders`, `customer_order_items`, `enquiries`, `processed_emails` | **Implemented** |
| **2** | **Order Orchestrator** | `src/orchestrator/state_machine.py`, `registry.py` | LangGraph `StateGraph` (`_INITIAL_GRAPH`, `_RESUME_GRAPH`, `_RECHECK_GRAPH`) | `scm.order_events` outbox (`order_created`, `order_approved`, `allocation_approved`, etc.) | Dispatches `inventory`, `rfq`, `transport`, `planning` via `AGENT_REGISTRY` | `scm.order_orchestration_runs`, `scm.inventory_lots`, `scm.order_date_proposals` | **Implemented** |
| **3** | **Inventory Agent** | `src/agent/inventory_agent.py` | LangGraph `create_react_agent` + `ToolOrderGuard` (+ deterministic `no_llm`) | `orchestrator/registry.py`, `POST /v1/inventory/check`, CLI `check` | `src/mcp_servers/inventory_server.py` (L1–L5 ladder) | `InventoryResult`, `scm.inventory_check_runs`, `fg_reservations`, `stock_reservations`, `shortage_alerts` | **Implemented** |
| **4** | **Allocation Agent** | `src/agent/allocation_agent.py`, `allocation_verifier.py` | LangGraph ReAct + PuLP MILP + 8-constraint verifier (+ deterministic `no_llm`) | `orchestrator/consumer.py`, `batching.py`, `POST /v1/allocation/scan` | `AllocationToolSession` (`allocation_server.py`), `allocation_cost.py` | `scm.allocation_proposals`, `scm.allocation_conflicts`, `scm.inventory_review_queue` | **Implemented** |
| **5** | **RFQ / Supplier Selection Agent** | `src/agents/rfq/agent.py`, `candidates.py`, `verifier.py` | LangGraph ReAct + P50/P80 shrinkage + grounding verifier (+ deterministic mode) | `orchestrator/registry.py`, `POST /v1/rfq/recommend`, CLI `rfq-recommend` | `RFQToolSession` (`rfq_server.py`) | `RFQResponse`, `scm.rfq_recommendations`, `scm.supplier_lead_time_stats` | **Implemented** |
| **6** | **Transport Agent** | `src/agents/transport/agent.py`, `stats_model.py` | Deterministic hierarchical shrinkage (no LLM) | `orchestrator/registry.py`, `POST /v1/transport/estimate`, CLI | `get_inv_connection()`, `carriers`, `shipments`, `proof_of_delivery` | `TransportResponse`, `scm.transport_plans`, `scm.transport_stats` | **Implemented** |
| **7** | **Production Planning Agent** | `src/agents/planning/finite_capacity.py`, `provider.py` | `FiniteCapacityPlanningProvider` (PuLP MILP) & `DummyCapacityPlanningProvider` | `orchestrator/registry.py` (`get_planning_provider()`) | `get_inv_connection()` (`pg_advisory_xact_lock`), `work_centers`, `capacity_calendar`, `product_routings` | `PlanningResponse`, `scm.planning_results`, `scm.planning_tentative_load` | **Implemented** |
| **8** | **Communications Agent** | `src/agents/communications/agent.py`, `grounding.py` | Deterministic templates + optional `generate_json` polish + grounding check | Worker `comms_drafter`, `api_v1/workflows.py` (`/drafts/*`), `quotes`, `risk`, `suppliers` | `platform.db` (`scm.communication_drafts`), `smtplib.SMTP` | Draft rows (`pending_review`), human-approved email send | **Implemented** |
| **9** | **Order Changes Agent** | `src/agents/order_changes/detector.py`, `service.py` | Regex detector + `generate_json` (+ regex fallback) | `pre_router.py`, `api_v1/workflows.py` (`/order-changes`, `/orders/{id}/changes`) | `platform.db`, `release_tentative_load_for_order`, `fn_enqueue_order_event` | `scm.order_change_requests` (`pending_review` -> human `decide_change`) | **Implemented** |
| **10** | **Quotes Agent** | `src/agents/quotes/engine.py`, `service.py` | Deterministic availability/pricing engine (no LLM) | `api_v1/workflows.py` (`POST /enquiries/{id}/quote`, `POST /quotes/{id}/approve`) | `platform.db` (`enquiries`, `quotes`, `bom_items`), `comms.create_draft` | `scm.quotes` + comms draft on human approval | **Implemented** |
| **11** | **Risk Monitor Agent** | `src/agents/risk/monitor.py`, `rules.py` | 5 deterministic risk rules (no LLM) | Worker `risk_scan`, `api_v1/insights.py` (`/risk/briefing`, `/risk/scan`, `/risk/alerts`) | `platform.db` (`scm.risk_alerts`), `draft_delay_alert` | `scm.risk_alerts`, auto-resolved alerts, delay alert drafts | **Implemented** |
| **12** | **Simulation Agent** | `src/agents/simulation/simulator.py` | Deterministic read-only what-if engine (no LLM) | `api_v1/insights.py` (`POST /simulations`, `GET /simulations/{id}`) | `platform.db` reads (`order_date_proposals`, `fg_reservations`, `quotes.service`) | `scm.simulation_runs` (audit only; never mutates operational state) | **Implemented** |
| **13** | **Suppliers Agent** | `src/agents/suppliers/agent.py` | `generate_json` (+ regex fallback) | `pre_router.py`, `api_v1/workflows.py` (`/supplier-updates`, `/supplier-followups`), worker | `platform.db` (`scm.supplier_updates`, `fn_record_supplier_eta`), `comms.create_draft` | `scm.supplier_updates`, buyer-approved ETA writeback | **Implemented** |
| **14** | **Copilot Agent** | `src/agents/copilot/agent.py` | Bounded 5-step `generate_json` loop + 7 read-only tools (+ regex fallback) | `api_v1/insights.py` (`POST /copilot/ask`, `POST /copilot/queries/{id}/rating`) | `read_models`, `platform.db` (`scm.copilot_queries`) | `answer`, `citations`, `mode` (`llm`\|`deterministic`), `tool_trace` | **Implemented** |

---

## 3. Execution Verification Notes (Phase 0.4)
- **Offline Agent Unit Tests (`Supply Chain & Procurement Ai/SupplyChainManagement/tests/`):**
  - `test_agents_phase2.py`: `18` change-detection, grounding, template, and quote-pricing tests passed before `test_pre_router_routes_change` (which attempts DB/settings lookup).
  - `test_agents_phase3.py`: `15` risk-rule, simulation-donor, PuLP planning-solver, and copilot citation/fallback tests passed.
- **Live Agent HTTP API (`src/api.py` + `src/api_v1/*`):** Requires `INVENTORY_DATABASE_URL` (PostgreSQL with `scm.*` schema) and `AUTH_JWT_SECRET` (>= 32 chars) to start; LLM-powered paths additionally require `DOMO_INSTANCE`, `DOMO_DEVELOPER_TOKEN`, and `DOMO_MODEL_ID` (falling back deterministically where supported).
