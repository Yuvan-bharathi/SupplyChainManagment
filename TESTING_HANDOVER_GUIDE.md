# Supply Chain Agentic Platform — Testing Handover Guide (`feature/UIAlignment/yuvan`)

**Target Audience:** QA / UAT Testing Team  
**Branch:** `feature/UIAlignment/yuvan` (Self-Hosted Storage & Cache + Agent Integration + Phase 3/4)  
**Authoritative Baseline:** `01_Decision_Baseline_v1_2_1.docx` (Decisions 1–52)

---

## 1. Local Startup (Self-Hosted — Zero Cloud Dependencies)

### 1.1 Main Platform Backend (`FastAPI`)
```powershell
cd backend
$env:LOCAL_QA_MODE = "true"
$env:DB_BACKEND = "sqlite"
$env:AGENT_ALLOWED_TENANTS = "T001"
$env:LOCAL_DOCUMENT_STORAGE_DIR = ".\data\po_documents"
$env:CACHE_MAX_ENTRIES = "512"
$env:CACHE_TTL_SECONDS = "30"
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```
- `LOCAL_QA_MODE=true` + `DB_BACKEND=sqlite` forces local SQLite (`backend/data/scm_runtime.sqlite`) and ignores any cloud `DATABASE_URL` in `backend/.env` (failing closed if `DB_BACKEND=sqlite` is omitted). Uses `LocalFilesystemDocumentStorage`, `TenantTTLCache`, and `SqlitePoIntakeStore` (`po_intake_state.sqlite`) as the durable source of pending PO outbox jobs and extraction state; `InMemoryMessagePublisher` is only an in-process notification/wakeup mechanism, with `PoExtractionWorker` + startup background recovery (`PO_OUTBOX_POLL_SECONDS=5.0`).

### 1.2 Frontend (`React + Vite`)
```powershell
cd frontend
pnpm run dev
```
Open `http://127.0.0.1:5173`. Vite proxies `/api/*` and `/auth/*` to `http://127.0.0.1:8000`.

### 1.3 Live Agent API Service (Optional — Required Only for Live Agent Execution)
To exercise live `AGENT_API_BASE_URL` proxy calls (otherwise domain pages gracefully show `UNAVAILABLE` without breaking Phase 3/4 workflows):
- Set matching `AGENT_API_JWT_SECRET` (>= 32 chars) and `AGENT_API_AUDIENCE=scm-agent-api` in `backend/.env` and `Supply Chain & Procurement Ai/SupplyChainManagement/.env`.
- Start the agent API (`Supply Chain & Procurement Ai/SupplyChainManagement`) with `INVENTORY_DATABASE_URL` and optional `DOMO_INSTANCE` / `DOMO_DEVELOPER_TOKEN` / `DOMO_MODEL_ID` (deterministic fallbacks operate when LLM creds are absent).

---

## 2. Agent Integration & Trigger Matrix (Phase 3)

| Agent | Proxy Endpoint (`/api/v1/agent-live/...`) | Trigger Mode | UI Page & Panel |
| :--- | :--- | :--- | :--- |
| **Order Intake** (`graph.py`) | `GET /inbox`, `POST /orders/{id}/intake-approve` | Automatic (IMAP) + Manual | `/app/agent-flow` (`LivePanel`) |
| **Order Orchestrator** (`state_machine.py`) | `GET /orders/{id}`, `.../explanation`, `.../audit`, `POST .../date-proposal/{action}`, `POST .../reprocess` | Automatic (`scm.order_events`) + Manual | `/app/orders/:orderId` (`Workflow & Agents` tab), `/app/agent-flow` |
| **Inventory Agent** (`inventory_agent.py`) | `POST /inventory/check` | Automatic + Manual | `/app/orders/:orderId` (`AgentActionPanel`) |
| **Allocation Agent** (`allocation_agent.py`) | `GET /allocation-proposals`, `POST /allocation/scan`, `POST /proposals/{id}/{action}` | Automatic + Manual | `/app/inventory` (`AgentActionPanel`), `/app/agent-flow` |
| **RFQ Agent** (`agents/rfq/`) | `POST /rfq/recommend` | Automatic + Manual | `/app/procurement/rfqs` (`AgentActionPanel`) |
| **Transport Agent** (`agents/transport/`) | `POST /transport/estimate` | Automatic + Manual | `/app/logistics` (`AgentActionPanel`) |
| **Risk Monitor** (`agents/risk/`) | `GET /risk/briefing`, `GET /risk/alerts`, `POST /risk/scan`, `POST /risk/alerts/{id}/action` | Automatic + Manual | `/app/exceptions` (`AgentActionPanel`) |
| **Simulation Agent** (`agents/simulation/`) | `POST /simulations` | Manual (read-only) | Guarded proxy ready |
| **Copilot Agent** (`agents/copilot/`) | `POST /copilot/ask` | Manual (read-only) | `/app/dashboard` (`Ask Supply Chain Copilot`) |
| **Planning / Comms / Changes / Suppliers / Quotes** | Via Orchestrator & `AGENT_CODEBASE_ANALYSIS.md` | Automatic / External API | `/app/production/readiness` (read-only Decision 17) |

---

## 3. Automated Verification Commands

- **Frontend Unit, Lint, Build & Playwright E2E:**
  ```powershell
  cd frontend
  pnpm test
  pnpm run test:e2e
  pnpm run lint
  pnpm run build
  ```
- **Backend Complete Regression Suite (Run in unsandboxed Windows shell for `TestClient`):**
  ```powershell
  cd backend
  .\.venv\Scripts\python.exe -m pytest tests -q
  ```
- **Backend Targeted Verification (Self-Hosted, Agent-Live & Core Workflows):**
  ```powershell
  cd backend
  .\.venv\Scripts\python.exe -m pytest tests/test_self_hosted_storage_and_cache.py tests/test_extractor_pdf_xlsx_adapter.py tests/test_messaging_and_extraction_worker.py tests/test_po_intake_api.py tests/test_po_lifecycle_and_handoff.py tests/test_agent_live_routes.py tests/test_security_and_read_apis.py tests/test_phase4_completion_workflows.py tests/test_returns_rma_persistence.py tests/test_phase3_7_end_to_end.py tests/test_postgres_tenant_isolation.py tests/test_mutations_idempotency_concurrency.py -v
  ```

---

## 4. Controlled QA Scope, Exclusions & Prerequisites

### 4.1 Core Platform QA Scope (Ready for Controlled QA)
- **Phase 3 & Phase 4 Business Workflows:** Orders, Returns/RMA, Debit Notes, Cycle Counts, Hybrid Demand Forecasts, RFQ Quote Submission, Production Readiness Shortage Impacts (read-only), Inventory, Procurement, Logistics, Exceptions, Approvals, Audit.
- **RBAC & Application Tenant Boundary:** Multi-tenant isolation (`403` on cross-tenant entity access), plant-scope enforcement (`resolve_query_plant_scope`), and role-based permissions.
- **Self-Hosted Storage, Cache & PO Outbox:** `LocalFilesystemDocumentStorage` (atomic writes, SHA-256 deduplication, tenant-isolated paths), `TenantTTLCache` (bounded LRU/TTL), `SqlitePoIntakeStore` (`backend/data/po_documents/po_intake_state.sqlite`), automatic background outbox recovery (`PO_OUTBOX_POLL_SECONDS=5.0`), atomic claiming, retry/terminal failure handling, and idempotent order handoff.

### 4.2 Agent Proxy Restricted QA Scope (`AGENT_ALLOWED_TENANTS=T001` Only)
- **Allowed in Isolated Mode:** Proxy boundary checks in `backend/app/routers/agent_live_routes.py` and `backend/app/services/agent_client.py` (JWT `tenant_id` minting, `X-Tenant-Id` forwarding, rejection of `tenant_id`/`tenantId` overrides with `403 TENANT_OVERRIDE_FORBIDDEN`, cross-tenant order blocking with `403 TENANT_ACCESS_DENIED`, and allowlist enforcement `403 AGENT_TENANT_RESTRICTED` for non-`T001` tenants).
- **UI Integration:** All 6 integrated views (`OrderDetailView`, `InventoryView`, `ProcurementView`, `LogisticsView`, `ExceptionsView`, `CommandCentreView`) wire `agentLiveApi` and handle `idle`/`running`/`completed`/`failed`/`unavailable` states.

### 4.3 Live Agent Execution Status & Security Blockers
- **Live `T001` Agent-to-UI Verification (Isolated Local PostgreSQL `scm_agent_qa`):**
  - **Verified (`3/6`):** Command Centre Copilot (`PASS`, `CQ-6CFFC2FFF8`), Order Details Inventory Check (`PASS`, `SO-000901` → `no_material`), Inventory Allocation Scan (`PASS`, `PROP-48D1B477CE12` `needs_information`).
  - **Guarded (`1/6`):** Logistics Transport Estimate (`GUARDED` in UI because dataset shipments carry `order_id` and `schedule_id` without orchestrator `lot_id`; direct proxy probe with `SO-000901` + `LOT-0001` returned `HTTP 200`, `TRP-06EB8A503F`).
  - **Blocked (`2/6`):** Exceptions Risk Scan (`HTTP 403`, requires `admin`/`service` vs app `planner`) and Procurement RFQ Recommendation (`HTTP 403`, requires `planner`/`senior_planner`/`service` vs app `buyer`).
- **Full Six-Agent Sign-Off:** **NOT COMPLETE** until agent-owner RBAC changes, Logistics shipment-to-`lot_id` linkage, and internal tenant SQL isolation are resolved.
- **Open Security Blocker (Agent-Repo Owner Handoff):** `Supply Chain & Procurement Ai/SupplyChainManagement` (`src/api_v1/*`, `src/services/read_models.py`, `src/orchestrator/consumer.py`) does not filter SQL queries by `Principal.tenant_id`, and `src/mcp_servers/inventory_server.py` (lines 1138, 1152) hardcodes `'T001'`. See `AGENT_INTEGRATION_GAP_REPORT.md` Section 2B for the exact file/line list.
- **Restriction:** Keep `AGENT_ALLOWED_TENANTS=T001`, `LOCAL_QA_MODE=true`, and `DB_BACKEND=sqlite`. Do **not** enable additional tenants or point `INVENTORY_DATABASE_URL` / `DATABASE_URL` at production Neon.

### 4.4 Live Agent QA Prerequisites (Dedicated Non-Neon PostgreSQL `scm.*`)
Before running live agent-to-UI QA for isolated tenant `T001`:
1. **Provision Local/Isolated PostgreSQL:** Create a dedicated non-Neon database (e.g., `postgresql://postgres:postgres@127.0.0.1:5432/scm_qa_local`). Never use production Neon.
2. **Initialize `scm.*` Schema:** Apply migrations in `Supply Chain & Procurement Ai/SupplyChainManagement/migrations/` (`001_init.sql` through `051_eta_writeback_and_routings.sql`) using `scripts/apply_migration*.py` and load test fixtures via `scripts/load_dataset.py` / `scripts/seed_scenario_fixtures.py` (and `scripts/load_routings.py` if testing routings).
3. **Configure Environment Variables:**
   - Agent service (`Supply Chain & Procurement Ai/SupplyChainManagement/.env`): set `DATABASE_URL` and `INVENTORY_DATABASE_URL` to the local test PostgreSQL DSN, `AUTH_MODE=hs256`, `AUTH_JWT_SECRET` (>= 32 chars, matching `AGENT_API_JWT_SECRET`), `AUTH_AUDIENCE=scm-agent-api`.
   - Main backend (`backend/.env`): set `AGENT_API_BASE_URL=http://127.0.0.1:8100`, `AGENT_API_JWT_SECRET`, `AGENT_API_AUDIENCE=scm-agent-api`, and `AGENT_ALLOWED_TENANTS=T001`.
4. **Zero Cloud Dependencies:** `feature/UIAlignment/yuvan` has no GCS, Pub/Sub, AWS, Azure, or managed Redis dependencies.

### 4.5 Latest Verification Summary (Frozen Baseline — `be8265870e00592b9a2a82ad541376f5b7c70cd9` + Working Tree)
> **Git Note for QA:** `be8265870e00592b9a2a82ad541376f5b7c70cd9` is the base commit; the tested application state includes the current uncommitted working-tree changes on `feature/UIAlignment/yuvan`. QA must test from this exact working copy (or an explicitly approved snapshot commit) and record both the commit SHA and working-tree version.
- **Verified on Current Working Tree:**
  - **Backend Complete Suite (`pytest tests -q`):** `135 passed, 3 skipped, 0 failed` (`test_auth_neon_integration.py` [2] and `test_stage3_postgres_concurrency.py` [1] skipped because `POSTGRES_TEST_DSN` is unset).
  - **Frontend Unit Tests (`pnpm test`):** `13` files, `77 passed, 0 failed`.
  - **Frontend Production Build (`pnpm run build`):** Passed.
- **Pending Re-Run on Current Working Tree (Last Run Prior to Final UI Contract Tweaks):**
  - **Frontend Playwright E2E (`pnpm run test:e2e`):** Pending re-run on final working tree (earlier mocked-API baseline passed `7/7`).
  - **Frontend Lint (`pnpm run lint`):** Pending re-run on final working tree (earlier run had `0` errors, `49` warnings: `17` unused imports, `18` React Compiler `set-state-in-effect`, `7` `exhaustive-deps`, `6` `only-export-components`, `1` `preserve-manual-memoization`).

### 4.6 QA Entry & Exit Criteria
- **Entry Criteria (Met for Controlled Local QA):** Core Phase 3/4 workflows, RBAC, local SQLite isolation (`LOCAL_QA_MODE=true`, `DB_BACKEND=sqlite`), self-hosted storage/cache, durable PO outbox auto-recovery, and 3 live `T001` agent integrations are verified.
- **Exit Criteria for Full Multi-Tenant / Six-Agent Sign-Off (Pending):**
  1. Agent-owner resolves Risk Scan & RFQ Recommendation RBAC and `Principal.tenant_id` SQL filtering (removing hardcoded `'T001'`).
  2. Valid shipment-to-orchestrator-`lot_id` relationship available for Logistics UI verification.
  3. Live PostgreSQL integration tests (`test_auth_neon_integration.py`, `test_stage3_postgres_concurrency.py`) executed against an approved isolated PostgreSQL `POSTGRES_TEST_DSN`.
