# Supply Chain Agentic Platform — Development Completion & Testing Handover Plan

**Plan Date:** 2026-12-08  
**Goal:** Close all unblocked, approved functional and testing gaps so the application is ready for testing-team handover, while preserving Phase 3 behavior and respecting all Neon/deployment/teammate-agent holds.

---

## 1. Prioritized Implementation Tasks (Unblocked)

### Task 1 — Physical Cycle Counts (API + RBAC + UI + Tests)
- **Priority:** P1 (Workstream 2)
- **Dependencies:** Existing `cycle_counts` table (`data_store.py`), `inventory_stock` table, `RequestContext` (`context.py`).
- **Affected Files:**
  - `backend/app/middleware/context.py` (add `inventory.cycle_count.view` & `inventory.cycle_count.request` to `ROLE_PERMISSION_MAP` for Inventory Manager, Warehouse / Receiving User, Supply Chain Manager, Auditor/Viewer read)
  - `backend/app/services/platform_service.py` (add `get_cycle_counts` & `create_cycle_count` with tenant/plant isolation, idempotency, variance calculation, and non-ERP-posting boundary per Decision 21/37)
  - `backend/app/routers/read_routes.py` (`GET /api/v1/inventory/cycle-counts`)
  - `backend/app/routers/mutation_routes.py` (`POST /api/v1/inventory/cycle-counts`)
  - `frontend/src/core/router/registry.ts` (activate `/app/inventory/cycle-counts` from `DEFERRED` to `ACTIVE`)
  - `frontend/src/app/routes/AppRoutes.tsx` & `frontend/src/domain/inventory/CycleCountsView.tsx`
  - `frontend/src/services/api/supplyChainApi.ts` & `frontend/src/services/api/types.ts`
- **Acceptance Criteria:**
  - Users with `inventory.cycle_count.view` can list cycle counts scoped to their tenant/plant with variance and adjustment-reference status.
  - Users with `inventory.cycle_count.request` can record/request a physical count (`materialId`, `locationId`, `countedQty`, `lotId`), which computes `variance_qty = counted_qty - system_qty` without mutating ERP-owned financial ledger balances.
  - Cross-tenant and unauthorized roles receive `403`.
- **Required Tests:** Backend unit/API tests (`backend/tests/test_cycle_counts_and_forecasts.py`) + Frontend Vitest component/API tests.

### Task 2 — Hybrid Demand Planning & Forecasting (Decision 46, No ML)
- **Priority:** P1 (Workstream 4)
- **Dependencies:** `inventory_stock`, `inventory_movements`, `production_work_orders`, `bom_items`, `customer_orders`, `customer_order_items`, `purchase_orders`, `po_lines`, `suppliers`.
- **Affected Files:**
  - `backend/app/middleware/context.py` (add `inventory.forecast.view` to `ROLE_PERMISSION_MAP`)
  - `backend/app/services/platform_service.py` (add `get_demand_forecasts` computing deterministic hybrid demand: historical consumption + open `production_work_orders` × `bom_items` + open `customer_orders` demand vs `on_hand` + `in_transit` + open PO receipts, recommending reorder quantity & urgency)
  - `backend/app/routers/read_routes.py` (`GET /api/v1/inventory/forecasts`)
  - `frontend/src/core/router/registry.ts` (activate `/app/inventory/forecasts`)
  - `frontend/src/app/routes/AppRoutes.tsx` & `frontend/src/domain/inventory/DemandForecastView.tsx`
  - `frontend/src/services/api/supplyChainApi.ts`
- **Acceptance Criteria:**
  - Deterministic calculation combines production plan × BOM, customer-order demand, historical consumption, and expected inbound receipts without any new ML model.
  - Surfaces recommended reorder quantity, net projected deficit, and assumption breakdown per material.
- **Required Tests:** Backend calculation & tenant/plant scope tests + Frontend Vitest rendering tests.

### Task 3 — Supplier RFQ Quotation Submission Workflow
- **Priority:** P1 (Workstream 5)
- **Dependencies:** `rfqs`, `supplier_quotes`, `suppliers` (`platform_service.py`).
- **Affected Files:**
  - `backend/app/services/platform_service.py` (add `submit_rfq_quote` with distributed lock, tenant/plant scope check, RFQ `open` status validation, landed-cost calculation `price + freight + duty_tax`, idempotency)
  - `backend/app/routers/mutation_routes.py` (`POST /api/v1/procurement/rfqs/{rfq_id}/quotes`)
  - `frontend/src/services/api/supplyChainApi.ts` (`procurementApi.submitQuote`)
  - `frontend/src/domain/procurement/ProcurementView.tsx` (add "Record Supplier Quote" form/modal for open RFQs alongside comparison & award)
- **Acceptance Criteria:**
  - Buyers/Procurement users can record a real supplier quotation against an open RFQ, immediately updating quote comparison and award eligibility.
  - Submitting a quote on an already-awarded RFQ returns `409`; cross-tenant submission returns `403`.
- **Required Tests:** Backend quote submission + award flow + conflict/auth tests + Frontend Vitest test.

### Task 4 — Production Readiness Shortage-Impact & Capacity Visibility (Decision 47)
- **Priority:** P2 (Workstream 3)
- **Dependencies:** `get_production_readiness`, `shortage_alerts`, `shortage_impacts`, `production_work_orders`.
- **Affected Files:**
  - `backend/app/services/platform_service.py` (enrich `get_production_readiness` with `shortageImpacts` linked to open `production_work_orders` / plant shortages and `workCenterSummary`, keeping ERP/MES strictly read-only per Decision 17)
  - `frontend/src/domain/production/ProductionView.tsx` (display production-impact shortage alerts & work-center capacity summary)
- **Acceptance Criteria:**
  - `GET /production/readiness` and `ProductionView.tsx` remain strictly read-only while surfacing material shortages affecting production orders and earliest impact dates.
- **Required Tests:** Backend test for enriched `get_production_readiness` + Frontend Vitest test.

### Task 5 — End-to-End Integration, Regression & Testing Handover Pack
- **Priority:** P1 (Workstream 8)
- **Dependencies:** Tasks 1–4.
- **Affected Files:**
  - `backend/tests/test_phase4_completion_workflows.py` (end-to-end API tests for Cycle Counts, Demand Forecasts, RFQ Quote Submission → Award → PO Approval, and Production Readiness shortage impact)
  - `frontend/src/domain/inventory/inventoryPhase4Views.test.tsx` (Vitest tests for `CycleCountsView`, `DemandForecastView`, `ProductionView`, and `ProcurementView` quote submission)
  - `TESTING_HANDOVER_GUIDE.md` (Testing-team handover instructions, role/test-account matrix, environment setup, smoke/E2E scenarios, and known external blockers).

---

## 2. Externally Blocked Items (Do Not Execute Without Explicit Approval)

| Blocker | Reason / Required Approval |
| :--- | :--- |
| Neon migrations `003`, `004`, `005`, `006`, `052` | Explicit Neon migration approval + RLS/maintenance window. |
| Gate 2 historical cleanup (`59` synthetic + `8` Gmail/UAT) | Gate 2.4 disposable Neon branch dry-run + business-owner sign-off for 8 UAT orders + main-branch approval. |
| Production deployment (`Auth Phase 2E`) | Explicit production release approval. |
| Teammate-owned agent internals (`Supply Chain & Procurement Ai/`) | Maintainer approval required before modifying agent internals. |

---

## 3. Testing Handover Criteria & Latest Evidence (2026-12-08)

| Criterion | Status | Evidence |
| :--- | :---: | :--- |
| Tasks 1–4 implemented without breaking Phase 3 | **DONE / TESTED** | `test_phase4_completion_workflows.py` (`4/4`), `test_phase3_1` (`4/4`), `test_phase3_7` (`1/1`), `test_returns_rma_persistence.py` (`2/2`) |
| Frontend `pnpm test`, `pnpm run lint`, `pnpm run build` | **DONE / TESTED** | Vitest `13/13` files (`76/76` tests, `7.15s`), `oxlint` `0` errors, `vite build` `3.77s` |
| Frontend Playwright E2E (`pnpm run test:e2e`) | **DONE / TESTED** | `6/6` passed (`23.9s`) in `frontend/e2e/platform-workflows.spec.ts` (mocked APIs) |
| Consolidated 6-suite backend regression | **DONE / TESTED** | `47/47` passed (`494.85s`) in single `pytest` run |
| GCP Stage 3.5 mocked/local pipeline verified | **DONE / TESTED** | `test_document_storage.py` (`4/4`), `test_extractor_pdf_xlsx_adapter.py` (`2/2`), `test_messaging_and_extraction_worker.py` (`4/4`), `test_po_intake_api.py` (`6/6`), `test_po_lifecycle_and_handoff.py` (`3/3`) |
| Live GCP / Neon / Production Deployment | **BLOCKED / NOT TESTED** | Requires ADC (`RUN_LIVE_GCS_TEST=1`, `RUN_LIVE_PUBSUB_TEST=1`) and explicit Neon/deployment approvals |
| `TESTING_HANDOVER_GUIDE.md` updated | **DONE** | Startup, test commands, UAT scenarios, GCP setup, and known test drift documented |
