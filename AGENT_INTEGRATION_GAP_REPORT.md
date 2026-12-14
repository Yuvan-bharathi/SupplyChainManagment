# Agent Integration Gap Report (`feature/UIAlignment/yuvan`)

**Branch:** `feature/UIAlignment/yuvan` (`be82658`)  
**Scope:** Gap between the 14 existing implemented agents (`Supply Chain & Procurement Ai/SupplyChainManagement/`) and the current application (`backend/app/` + `frontend/src/`).

---

## 1. Current Integration State on `feature/UIAlignment/yuvan`

### Already Implemented (Reusable)
- `backend/app/services/agent_client.py` & `backend/app/routers/agent_live_routes.py` proxy **12 endpoints** (`/status`, `/inbox`, `/orders`, `/orders/{id}`, `/orders/{id}/audit`, `/orders/{id}/explanation`, `/proposals/{id}`, `/events`, `/events/stream` SSE, `/orders/{id}/date-proposal/{action}`, `/orders/{id}/intake-approve`, `/proposals/{id}/{action}`).
- `frontend/src/services/api/agentLiveApi.ts` & `frontend/src/domain/agent-flow/` (`AgentFlowView`, `LivePanel`, `useAgentLive`) consume those 12 endpoints.
- `backend/app/services/platform_service.py` (`/agent-operations/pipeline`, `/runs`, `/integrations`, `/runs/{id}/retry`) & `frontend/src/domain/agent-ops/AgentOpsView.tsx` show local CSV/SQLite telemetry.

### Critical Integration Gaps
1. **Unwired Agent Capabilities in `agent_live_routes.py` & `agentLiveApi.ts`:**
   - **No manual triggers** exposed for:
     - `POST /v1/inventory/check` (Inventory Agent check)
     - `POST /v1/allocation/scan` (Allocation conflict scan)
     - `POST /v1/rfq/recommend` (RFQ Supplier Selection Agent)
     - `POST /v1/transport/estimate` (Transport Carrier/Transit Agent)
     - `POST /api/v1/risk/scan`, `GET /api/v1/risk/briefing`, `GET /api/v1/risk/alerts`, `POST /api/v1/risk/alerts/{id}/action` (Risk Monitor Agent)
     - `POST /api/v1/simulations` (Simulation Agent)
     - `POST /api/v1/copilot/ask` (Copilot Agent)
     - `GET/POST /api/v1/order-changes/*`, `GET/POST /api/v1/supplier-updates/*`, `GET/POST /api/v1/drafts/*` (Order Changes, Suppliers, Communications Agents)
     - `POST /api/v1/orders/{id}/reprocess` (Orchestrator reprocess)
2. **Domain Pages Lack Live Agent Panels & Triggers:**
   - `OrderDetailView.tsx`: Shows only static CSV `order.workflows` tasks; missing `agentLiveApi` `DateExplanation`, live audit, pending proposals, and manual planner/reprocess triggers.
   - `InventoryView.tsx`: Zero Inventory/Allocation agent insights or manual check/scan trigger.
   - `ProcurementView.tsx`: Zero RFQ Agent recommendation panel (`POST /rfq/recommend`) or supplier update visibility.
   - `LogisticsView.tsx`: Shows a static `"AGT-12 Active"` badge instead of real Transport Agent carrier/P50-P80 transit estimates.
   - `ExceptionsView.tsx` & `CommandCentreView.tsx`: Do not surface live Risk Monitor briefing/alerts or Simulation/Copilot panels.
   - `ApprovalsView.tsx`: Does not surface live Agent Allocation Proposals alongside DoA approvals.
3. **Resilient Fallback & Self-Hosted Execution Mode:**
   - When the external Agent API (`AGENT_API_BASE_URL`) is not running in local/QA environments, `agent_live_routes.py` returns `503 AGENT_NOT_CONFIGURED` / `AGENT_UNAVAILABLE`. While the proxy must remain faithful when `AGENT_API_BASE_URL` is configured, domain pages must gracefully degrade (never break core Phase 3/4 workflows) and clearly display agent availability/status.
4. **Tenant Isolation Gap in External Agent API (`SupplyChainManagement`):**
   - `agent_client.py` sends `tenant_id` in the signed JWT, and `src/platform/auth.py` parses `Principal.tenant_id`, **but** `api_v1` / `orchestrator` SQL queries do not filter by `tenant_id`. *Mitigation on app side:* `agent_live_routes.py` must enforce app-side `RequestContext` tenant/plant checks and RBAC (`can_decide`, `buyer`, `planner`, `viewer`) on every proxy endpoint before forwarding.
5. **Missing Self-Hosted Infrastructure & Phase 4 Features on `feature/UIAlignment/yuvan`:**
   - Missing `backend/app/storage/` (persistent local filesystem `DocumentStorage`), `backend/app/cache/` (bounded TTL tenant-aware cache), `backend/app/extraction/`, `backend/app/messaging/`, `po_intake_service.py`, `po_intake_routes.py`, `006_po_documents_extraction_DRAFT.sql`.
   - Missing Phase 4 features from `main`: Cycle Counts, Hybrid Demand Forecasts, RFQ Quote Submission, Production Shortage Impacts, cross-tenant `403` fix, TanStack Query caching, and Playwright E2E.

---

## 2. Hardening & Remediation Status (Current)

### A. App-Side Agent Tenant Isolation & Proxy Hardening (Implemented & Tested)
- `backend/app/services/agent_client.py`:
  - `mint_agent_token` requires a non-empty `ctx.tenant_id` (`403 TENANT_REQUIRED`), encodes `tenant_id` into the signed HS256 JWT, and `AgentClient._headers` forwards `X-Tenant-Id: ctx.tenant_id`.
  - `AgentApiConfig.allowed_tenants` (configured via `AGENT_ALLOWED_TENANTS`, defaulting to `("T001",)`) restricts all live agent proxy calls (`call` and `open_event_stream`) to an isolated tenant allowlist (`403 AGENT_TENANT_RESTRICTED`) until multi-tenant filtering is implemented inside the external agent service.
- `backend/app/routers/agent_live_routes.py`:
  - Rejects any user-supplied `tenant_id` / `tenantId` in query params (`_ctx`) or JSON bodies (`_reject_tenant_override` -> `403 TENANT_OVERRIDE_FORBIDDEN`).
  - Enforces `_assert_order_tenant` (`store.exists_for_other_tenant("customer_orders", order_id, ctx.tenant_id)` -> `403 TENANT_ACCESS_DENIED`) before forwarding order-scoped reads or mutations (`/orders/{id}*`, `/events*`, `/inventory/check`, `/rfq/recommend`, `/transport/estimate`).
  - Enforces `resolve_query_plant_scope(ctx, plant_id)` on plant-scoped endpoints (`/inventory/check`, `/allocation/scan`, `/risk/briefing`, `/risk/scan`).

### B. External Agent Codebase (`Supply Chain & Procurement Ai/SupplyChainManagement/`) — Teammate-Owned Audit Findings
Without modifying teammate-owned agent internals, inspection confirmed the exact files and SQL paths lacking `Principal.tenant_id` filtering:
- `src/platform/auth.py`: `Principal.tenant_id` (`verify_token` line 166) parses `tenant_id` from JWT claims, but downstream routers/services do not enforce it.
- `src/mcp_servers/inventory_server.py`: lines 1138 & 1152 hardcode `'T001'` on `INSERT INTO scm.shortage_alerts` and `INSERT INTO scm.replenishment_proposals`.
- `src/api_v1/orders.py` & `src/services/read_models.py`: `v_order_overview` (lines 75, 123), `customer_order_items` (102), `allocation_proposals` (131, 187), `risk_alerts` (139), `communication_drafts` (144), `order_change_requests` (149), `v_orders_unified` (176), `order_date_proposals` (301), `v_order_audit_timeline` (317), `quotes` (353), `unmapped_product_queue` (365), `inventory_review_queue` (374) execute without `tenant_id` predicates.
- `src/api_v1/proposals.py`: `scm.allocation_proposals` / `scm.allocation_conflicts` query (line 45) has no `tenant_id` filter.
- `src/api_v1/insights.py`: `scm.risk_alerts` (lines 49, 60, 85, 94, 97) and `scm.simulation_runs` (line 170) have no `tenant_id` filter.
- `src/api_v1/workflows.py`: `scm.communication_drafts` (lines 38, 46), `scm.order_change_requests` (line 104), and `scm.supplier_updates` (line 204) have no `tenant_id` filter.
- `src/api_v1/events.py` & `src/api_v1/ops.py`: `scm.domain_events` (events.py lines 50, 88), `scm.webhook_subscriptions` (lines 81, 90, 101), `scm.order_events` (ops.py lines 52, 121, 149, 155), `scm.order_orchestration_runs` (lines 57, 83), `scm.agent_calls` (lines 72, 88), and `scm.webhook_deliveries` (lines 95, 128, 174) are global/unscoped.
- `src/orchestrator/consumer.py`: `scm.order_events` (lines 465–577), `scm.stock_reservations` (119), `scm.customer_orders` (135), `scm.allocation_proposals` / `scm.allocation_conflicts` (209, 319, 321, 335, 400, 404, 413), and `scm.order_date_proposals` (343) do not propagate/filter `tenant_id`.
- **Required teammate fix before multi-tenant direct agent exposure:** Scope all queries in `src/api_v1/*`, `src/services/read_models.py`, `src/orchestrator/consumer.py`, and `src/mcp_servers/inventory_server.py` by `Principal.tenant_id` (and remove hardcoded `'T001'`).
- **Authorization-Contract Handoff (Least-Privilege RBAC Alignment):**
  - `src/api_v1/insights.py` (line 123, `POST /api/v1/risk/scan`): Currently requires `Depends(OPS)` (`Role.ADMIN`, `Role.SERVICE`). App mints `planner` for `Supply Chain Manager`; agent should accept `PLAN` (`Role.PLANNER`, `Role.SENIOR_PLANNER`) + `OPS` so planners can trigger risk scans without elevating to `admin`/`service`.
  - `src/api.py` (`POST /v1/rfq/recommend`): Currently requires `Depends(_LEGACY_PLAN)` (`Role.PLANNER`, `Role.SENIOR_PLANNER`). App mints `buyer` for `Buyer / Procurement User`; agent should accept `Role.BUYER` alongside `PLAN` without elevating buyers to `planner`.

### C. Durable Self-Hosted PO Intake & Outbox (Implemented & Tested)
- `backend/app/services/po_intake_store.py` (`SqlitePoIntakeStore`) persists `po_documents`, `po_intake_idempotency`, `po_extractions`, `po_extraction_outbox`, and `po_handoff_events` to persistent SQLite (`PO_INTAKE_DB_PATH` / `<LOCAL_DOCUMENT_STORAGE_DIR>/po_intake_state.sqlite`, defaulting to `backend/data/po_documents/po_intake_state.sqlite`).
- `PoIntakeService` (`backend/app/services/po_intake_service.py`) writes documents and outbox rows durably before publishing, supports atomic job claiming (`claim_pending_outbox_jobs` via `BEGIN IMMEDIATE`), bounded concurrency (`max_concurrency`), retry/failed state transitions (`max_attempts`), and `process_pending_outbox` recovery across service restarts.
- `backend/app/main.py` runs an automatic background outbox recovery loop on startup (`PO_OUTBOX_POLL_SECONDS`, default `5.0`s), cleanly cancelled on shutdown, in addition to manual drain via `POST /api/v1/po-intake/outbox/process`.

### D. Integrated UI Areas & Live Execution Status
- `OrderDetailView.tsx`, `InventoryView.tsx`, `ProcurementView.tsx`, `LogisticsView.tsx`, `ExceptionsView.tsx`, `CommandCentreView.tsx` all use `AgentActionPanel` + `agentLiveApi`, render returned backend fields (no fabricated outputs), handle `idle`/`running`/`completed`/`failed`/`unavailable` + retry states, and enforce role-based trigger permissions.
- **Live End-to-End Agent Execution Status:** **Blocked** in this environment because `Supply Chain & Procurement Ai/SupplyChainManagement/.env` points directly to the production Neon endpoint (`DATABASE_URL` / `INVENTORY_DATABASE_URL`) and no local non-Neon PostgreSQL instance is provisioned. Mocked proxy tests and Playwright E2E UI tests pass, but are explicitly **not** counted as live agent execution evidence.
