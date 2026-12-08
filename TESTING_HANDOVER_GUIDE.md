# Supply Chain Agentic Platform — Testing Handover Guide

**Target Audience:** QA / UAT Testing Team  
**Baseline:** `01_Decision_Baseline_v1_2_1.docx` (Decisions 1–52)

---

## 1. Local Startup (SQLite Runtime — Safe, No Neon Writes)

### Backend (`FastAPI`)
```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```
*(For isolated local QA without touching Neon, unset `DATABASE_URL` so `RelationalDataStore` uses local SQLite `backend/data/scm_runtime.sqlite`.)*

### Frontend (`React + Vite`)
```powershell
cd frontend
npm run dev
```
Open `http://127.0.0.1:5173`. Vite proxies `/api/*` and `/auth/*` to `http://127.0.0.1:8000`.

---

## 2. Automated Verification Commands

- **Frontend Unit, Component & Browser E2E Suites:**
  ```powershell
  cd frontend
  pnpm test
  pnpm run test:e2e
  pnpm run lint
  pnpm run build
  ```
- **Backend Consolidated Regression Suite (Run in unsandboxed Windows shell):**
  ```powershell
  cd backend
  .\.venv\Scripts\python.exe -m pytest tests/test_security_and_read_apis.py tests/test_mutations_idempotency_concurrency.py tests/test_postgres_tenant_isolation.py tests/test_phase3_7_end_to_end.py tests/test_phase4_completion_workflows.py tests/test_agent_live_routes.py -v
  ```
  *(Note: On Windows, `TestClient`-based tests require an unsandboxed shell so `socket.socketpair()` loopback succeeds.)*

---

## 3. Core End-to-End UAT Scenarios

1. **Order Intake, Parallel Gates & Partial Fulfilment** (`/app/orders`, `/app/orders/:orderId`)
   - Create/validate draft order (`Order Manager`). Verify `financeGate` and `inventoryGate` run independently; verify partial fulfilment proposal & customer acceptance recording.
2. **Inventory Buckets, Cycle Counts & Hybrid Forecasts** (`/app/inventory`, `/app/inventory/cycle-counts`, `/app/inventory/forecasts`)
   - Verify `on_hand`, `reserved`, `qc_hold`, `blocked`, `in_transit` separation.
   - Record a physical cycle count as `Inventory Manager` / `Warehouse / Receiving User`; confirm variance is flagged `PENDING_ERP_RECONCILIATION` without mutating ERP financial balances.
   - Open `/app/inventory/forecasts` to verify deterministic hybrid demand & recommended reorder quantities.
3. **RFQ → Supplier Quote Submission → Buyer Award → PO Approval** (`/app/procurement/rfqs`, `/app/procurement/purchase-orders`)
   - Issue RFQ, record a supplier quote (`Record Quote`), award the winning quote to generate a Draft PO, and approve the PO as `Buyer / Procurement User`.
4. **Production Readiness & Shortage Impact** (`/app/production/readiness`)
   - Verify read-only ERP/MES work-center capacity, active work orders, and linked `shortageImpacts` (`Order` / `PWO` impact dates).
5. **Returns / RMA & Debit Notes** (`/app/returns`, `/app/debit-notes`)
   - Create customer/supplier RMA, authorize, receive, inspect/disposition, dispatch, and create/submit/hand off debit note to Finance without auto-posting.
6. **DoA Approvals, Inbound QMS & Logistics POD** (`/app/approvals`, `/app/inbound/receipts`, `/app/logistics/shipments`)
   - Verify multi-step DoA approval/delegation, GRN quarantine & QMS release, shipment booking approval, and digital POD dispute resolution.
7. **RBAC & Cross-Tenant Isolation**
   - Verify `Auditor` is read-only (`403` on mutations), `Platform Administrator` is viewer-only on `/api/v1/agent-live` decisions, and cross-tenant requests fail closed (`403`/`404`).

---

## 4. GCP Stage 3.5 Live Verification Prerequisites

To run the live GCS and Pub/Sub integration tests against GCP project `supplychainmanagment-517007`:
1. Authenticate Application Default Credentials (`gcloud auth application-default login` or `GOOGLE_APPLICATION_CREDENTIALS`).
2. Run:
   ```powershell
   cd backend
   $env:RUN_LIVE_GCS_TEST="1"
   $env:GCS_PO_BUCKET="supplychainmanagment-517007-po-documents"
   $env:RUN_LIVE_PUBSUB_TEST="1"
   $env:GCP_PROJECT_ID="supplychainmanagment-517007"
   $env:PUBSUB_TOPIC_PO_EXTRACTION="po-extraction-requested"
   $env:PUBSUB_SUBSCRIPTION_PO_EXTRACTION="po-extraction-worker-sub"
   .\.venv\Scripts\python.exe -m pytest tests/test_gcs_live_integration.py tests/test_pubsub_live_integration.py -v
   ```

---

## 5. Known External Blockers
- **External Blockers:**
  - Neon migrations `003`, `004`, `005`, `006`, `052` are **DRAFT / unapplied** pending explicit Neon approval.
  - Gate 2 historical cleanup (`59` synthetic + `8` Gmail/UAT orders) is on **HOLD** pending Gate 2.4 disposable-branch dry-run and business sign-off.
  - Production Auth0 deployment (`Phase 2E`) and Phase 4 hardware/ML features (RFID, live GPS telematics, external ERP bi-directional sync) remain deferred/blocked on approval.
  - Live GCP GCS/PubSub integration tests (`test_gcs_live_integration.py`, `test_pubsub_live_integration.py`) require ADC + opt-in env vars.
