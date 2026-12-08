# Supply Chain Agentic Platform — Development Completion & Testing Handover Audit

**Audit Date:** 2026-12-08  
**Authoritative Baseline:** `01_Decision_Baseline_v1_2_1.docx` (v1.2.1, 30 November 2026 — Decisions 1–52, all Confirmed)  
**Scope:** Full repository inspection (`backend/`, `frontend/`, `docs/`, `backend/migrations/`, `backend/tests/`, `frontend/src/`) — excluding modifications to teammate-owned agent internals (`Supply Chain & Procurement Ai/SupplyChainManagement/`) and excluding Neon DDL/DML or production deployment.

---

## 1. Executive Summary

The Supply Chain Agentic Platform has a substantial, working FastAPI + React/Vite implementation covering core Phase 2/3 workflows (Order Intake & Feasibility, Inventory Buckets & Transfers, RFQ & Awards/POs, DoA Approvals, Inbound/QMS, Logistics/POD, Returns/RMA & Debit Notes, PO Document Intake, Agent Live Proxy, Audit, and Auth0/OIDC BFF).

However, **four unblocked functional/integration gaps** and **several external/governance blockers** prevent immediate testing-team handover:
1. **Physical Cycle Counts** (`NOT IMPLEMENTED` API/UI): `cycle_counts` table exists and is aggregated in analytics/reconciliation, but there are no `/api/v1/inventory/cycle-counts` endpoints, and `/app/inventory/cycle-counts` is `DEFERRED` in `frontend/src/core/router/registry.ts`.
2. **Demand Planning / Hybrid Forecasting** (`NOT IMPLEMENTED` API/UI): No `/api/v1/inventory/forecasts` endpoint or deterministic hybrid demand forecasting service (Decision 46) exists, and `/app/inventory/forecasts` is `DEFERRED`.
3. **Supplier RFQ & Quotation Submission** (`PARTIAL`): `POST /procurement/rfqs` auto-generates two hardcoded synthetic quotes (`585` / `610`) and there is no `POST /api/v1/procurement/rfqs/{rfq_id}/quotes` endpoint to submit/record real supplier quotations.
4. **Production Readiness & Shortage Impact Visibility** (`PARTIAL`): `GET /production/readiness` returns `workCenters` and the last 50 `production_work_orders`, but does not surface Decision 47 production-impact shortage alerts or work-center capacity utilization alongside work orders in `ProductionView.tsx`.
5. **Testing & Handover Readiness** (`PARTIAL` / `NOT TESTED` E2E): Frontend Vitest (`12` files, `74` tests) passes, lint (`0` errors, `47` warnings) passes, and production build succeeds, but there are `0` frontend E2E/browser tests and no consolidated testing-team handover runbook. Backend tests pass for unit/persistence checks, while `TestClient`-based tests require unsandboxed loopback (`socket.socketpair()`) on Windows and `RelationalDataStore.load_all()` takes ~`20.5s` per cold SQLite fixture.

---

## 2. Classification Legend

- **COMPLETE** — Implemented in backend/frontend and verified with tests.
- **PARTIAL** — Implementation exists but has missing behavior, endpoints, or UI wiring.
- **DEFECTIVE** — Implemented but incorrect or unreliable.
- **NOT IMPLEMENTED** — Required functionality is missing from runtime code/APIs/UI.
- **NOT TESTED** — Implementation exists without sufficient verification.
- **BLOCKED** — External dependency, Neon migration approval, or business-owner sign-off required.

---

## 3. Prioritized Workstream Matrix (Phase 3 & Phase 4)

| # | Workstream | Status | Code & Test Evidence | Gaps / Blockers |
| :-: | :--- | :---: | :--- | :--- |
| **1** | **Returns, RMA & Debit Notes** | **COMPLETE (App) / BLOCKED (Neon)** | Backend `read_routes.py`, `mutation_routes.py`, `platform_service.py`; Frontend `ReturnsView.tsx`, `ReturnDetailView.tsx`, `DebitNotesView.tsx`; `returnsViews.test.tsx` (4 tests pass), `test_returns_rma_persistence.py` (2/2 pass), `test_returns_rma_phase3a`–`3d.py`. | Neon migration `005_returns_rma_debit_notes_DRAFT.sql` is unapplied (`BLOCKED` on Neon approval). Legacy `/app/inbound/returns` & `/app/inbound/debit-notes` remain `DEFERRED` in `registry.ts` (superseded by `/app/returns` & `/app/debit-notes`). |
| **2** | **Physical Cycle Counts** | **NOT IMPLEMENTED** | `cycle_counts` table exists in `data_store.py` & `cycle_counts.csv`, aggregated in `get_analytics_overview` & `get_reconciliation_report`. | No `GET/POST /api/v1/inventory/cycle-counts` endpoints; `inventory.cycle_count.view` / `.request` missing from `ROLE_PERMISSION_MAP` (`context.py`); `/app/inventory/cycle-counts` is `DEFERRED` in `registry.ts`. (ERP ledger write-off remains external per Decision 21/37, but physical count listing & count request/recording are unblocked.) |
| **3** | **Production Readiness & Data Flows** | **PARTIAL** | `GET /production/readiness` returns `workCenters` and last 50 `production_work_orders`; `ProductionView.tsx` renders read-only ERP/MES view (Decision 17); `shortage_impacts` exists in `platform_service.py`. | `get_production_readiness` and `ProductionView.tsx` do not surface production-impact shortage alerts or work-center load/utilization summary (Decision 47). Deep MES scheduling (`/app/production/routings`, `/capacity`) is intentionally `DEFERRED` per Decision 17. |
| **4** | **Demand Planning Improvements** | **NOT IMPLEMENTED** | `registry.ts` has `/app/inventory/forecasts` marked `DEFERRED` (`inventory.forecast.view`). | No `/api/v1/inventory/forecasts` endpoint or deterministic hybrid demand forecast service (Decision 46: historical consumption + production plan × BOM + open customer orders + lead times + open POs) without ML. |
| **5** | **Supplier RFQ & Quotation Workflows** | **PARTIAL** | `GET /procurement/rfqs`, `POST /procurement/rfqs`, `POST /procurement/awards`, `GET /procurement/purchase-orders`, `POST /procurement/purchase-orders/{po_id}/approve`; `ProcurementView.tsx`, `SuppliersView.tsx`. | `_create_rfq_locked` auto-generates 2 hardcoded synthetic quotes (`585`/`610`); no `POST /api/v1/procurement/rfqs/{rfq_id}/quotes` endpoint to record/submit supplier quotes; `ProcurementView.tsx` lacks a quote-entry form; `/app/suppliers/:supplierId/responses` is `DEFERRED`. |
| **6** | **Operational Analytics & Dashboards** | **PARTIAL** | `GET /dashboard`, `GET /analytics/overview`, `GET /analytics/reconciliation`; `CommandCentreView.tsx`, `AnalyticsView.tsx`; `test_phase3_6_analytics_reconciliation.py`. | Core overview & reconciliation are implemented. Five analytics sub-routes (`/app/analytics/orders`, `.../inventory`, `.../suppliers`, `.../logistics`, `.../agents`) remain `DEFERRED` in `registry.ts`. |
| **7** | **Reliability, Security, Permissions, Concurrency & Audit** | **PARTIAL / BLOCKED (Neon)** | Auth0/OIDC BFF (`auth_routes.py`, `001_auth_schema.sql`), `RequestContext` RBAC/tenant/plant scoping (`context.py`), `Idempotency-Key` + `_distributed_lock` + `002_stage3_concurrency_hardening.sql`, `GET /audit/events`. | `inventory.cycle_count.*` and `inventory.forecast.view` missing in `context.py`; 8 proposed permissions in `FRONTEND_HANDOFF_PACK_CHANGELOG_AND_STATUS.md` awaiting formal sign-off; Neon migrations `003`, `004`, `005`, `006`, `052` and Gate 2 historical cleanup (`67` NULL-tenant orders) are `BLOCKED` on Neon/business approval. |
| **8** | **End-to-End Business Workflow Validation** | **PARTIAL** | Backend `test_phase3_7_end_to_end.py` & `test_po_lifecycle_and_handoff.py`; Frontend Vitest `12` files / `74` tests pass. | `0` frontend E2E/Playwright browser tests; no consolidated Testing Handover Guide / UAT scenario script. |

---

## 4. Requirement-by-Requirement Status Against the 52 Confirmed Decisions

| Decision | Title | Status | Evidence & Notes |
| :-: | :--- | :---: | :--- |
| **1** | Workflow identity & case management | **COMPLETE** | `workflow_cases` & nullable `order_id` linkage in `platform_service.py`, `po_intake_service.py`, `agent_live_routes.py`. |
| **2** | Finance and Inventory validation | **COMPLETE** | Parallel `financeGate` & `inventoryGate` in `get_order_detail` & `validate_order`. |
| **3** | Partial validation failures | **COMPLETE** | Failed branch sets `HOLD`/`FAIL` without terminating workflow (`evaluate_order_feasibility`). |
| **4** | Unresolved shortages | **COMPLETE** | Open shortage alerts, `shortage_impacts`, RFQ & transfer resolution paths. |
| **5** | Full and partial fulfilment | **COMPLETE** | `POST /orders/{order_id}/fulfilment-proposals` & `.../customer-acceptance` (`test_partial_fulfilment_workflow.py`). |
| **6** | Strict BOM compliance & similar components | **COMPLETE** | Exact `bom_items` explosion in `platform_service.py`; no silent substitution. |
| **7** | BOM revision during an existing order | **PARTIAL** | `bom_id` retained on `production_work_orders` & orders; formal ECO transition workflow UI/API is minimal. |
| **8** | Supplier selection & PO award authority | **COMPLETE** | `POST /procurement/awards` creates draft PO; `POST /procurement/purchase-orders/{po_id}/approve` enforces Buyer approval. |
| **9** | RFID integration | **BLOCKED (Phase 4)** | Intentionally phased to Phase 4; no hardware/telemetry ingestion in pilot scope. |
| **10** | Inventory tracking granularity | **COMPLETE** | Material/SKU, batch/lot, location, status, movements, and project/order allocations in `data_store.py`. |
| **11** | Inventory availability calculation | **COMPLETE** | `domain/availability.py` & `AvailabilityEngine.ts` separate `on_hand`, `allocated`, `reserved`, `blocked`, `qc_hold`, `safety_stock`, `damaged_rejected`, `in_transit` (`test_phase3_1_inventory_buckets.py`). |
| **12** | Inventory allocation & reservation priority | **COMPLETE** | `stock_reservations` & transfer reservation locking (`test_phase3_2_transfer_execution.py`). |
| **13** | Inventory replenishment & reorder strategy | **PARTIAL** | Reorder/shortage triggers exist, but lacks hybrid forecast integration (Decision 46). |
| **14** | Supplier shortage & sourcing strategy | **PARTIAL** | Multi-supplier RFQ & award exist, but lacks real supplier quote submission endpoint (`POST /procurement/rfqs/{rfq_id}/quotes`). |
| **15** | Supplier performance evaluation | **PARTIAL** | `GET /suppliers` & `SuppliersView.tsx` compute OTD/fill rate/risk tier; configurable scorecard weights UI not exposed. |
| **16** | Supplier risk monitoring | **PARTIAL** | `risk_tier` surfaced in `get_suppliers` & analytics; continuous external risk feed is Phase 4/external. |
| **17** | Production Planning integration | **PARTIAL** | Read-only `GET /production/readiness` & `ProductionView.tsx` implemented; lacks shortage-impact linkage. |
| **18** | Quality Management integration | **COMPLETE** | Read-only QMS + `POST /inbound/receipts/{grn_id}/qms-release` & RMA inspection disposition. |
| **19** | Logistics & shipment tracking | **COMPLETE** | Integrated tracking (`logistics_routes` / `mutation_routes.py`, `LogisticsView.tsx`); GPS/telematics phased to Phase 4. |
| **20** | Proof of Delivery verification | **COMPLETE** | `POST /logistics/shipments/{shipment_id}/pod` & `POST /logistics/pod/{pod_id}/resolve-dispute` (`test_stage5_shipment_fulment` / `test_phase3_5_logistics.py`). |
| **21** | Finance integration & financial authority | **COMPLETE** | Credit/margin checks, `debit-notes/{id}/finance-handoff` without auto-posting to ERP. |
| **22** | Approval workflow & DoA | **COMPLETE** | Centralized DoA engine, multi-step approvals, escalations, delegations (`test_phase3_4_doa_approvals.py`). |
| **23** | Human-in-the-loop strategy | **COMPLETE** | Three-tier autonomy enforced across `agent_live_routes.py` (`can_decide`) and `mutation_routes.py`. |
| **24** | Exception handling & escalation | **COMPLETE** | `GET /exceptions`, `POST /exceptions/{id}/resolve`, `ExceptionsView.tsx`. |
| **25** | Audit trail & observability | **COMPLETE** | `GET /audit/events`, `AuditView.tsx`, `llm_calls` & `grounding_checks` metrics. |
| **26** | Multi-tenant architecture & isolation | **PARTIAL / BLOCKED (Neon)** | App-layer `tenant_id` scoping enforced & tested (`test_postgres_tenant_isolation.py`); Neon RLS `003` & `006` unapplied (`BLOCKED`). |
| **27** | Security & identity management | **COMPLETE** | Auth0/OIDC BFF + `RequestContext` RBAC (`test_auth0_routes.py`, `test_security_and_read_apis.py`). |
| **28** | Data privacy, retention & document security | **PARTIAL** | Tenant-isolated GCS/local document storage (`test_document_storage.py`); formal retention purge schedules open. |
| **29** | Document intelligence & management | **COMPLETE** | `po_intake_routes.py`, `extractor.py`, `extraction/worker.py` (`test_po_intake_api.py`, `test_extractor_pdf_xlsx_adapter.py`). |
| **30** | LLM & AI model strategy | **NOT TESTED / EXTERNAL** | Handled in teammate-owned `Supply Chain & Procurement Ai/SupplyChainManagement/` agent service. |
| **31** | Agent communication & handoff | **COMPLETE** | `agent_live_routes.py` (REST + SSE proxy) & `messaging/publisher.py` (`test_agent_live_routes.py`, `test_messaging_and_extraction_worker.py`). |
| **32** | Workflow state management & recovery | **COMPLETE** | `workflow_cases`, outbox worker, retry (`POST /agent-operations/runs/{task_id}/retry`). |
| **33** | Workflow timeout & SLA management | **PARTIAL** | `sla_policies` surfaced in admin directory; automated SLA breach scheduler/alerts minimal. |
| **34** | Notifications & communication channels | **PARTIAL** | In-app `GET /me/notifications` implemented; outbound email/Teams/SMS gateway designer is `DEFERRED`. |
| **35** | Reporting & business intelligence | **PARTIAL** | `GET /dashboard`, `GET /analytics/overview`, `GET /analytics/reconciliation` implemented; 5 analytics sub-routes `DEFERRED`. |
| **36** | Data integration & external systems | **PARTIAL** | REST + Pub/Sub + GCS adapters implemented; external ERP/WMS/MES connectors remain stubbed/read-only. |
| **37** | Data quality & master data management | **COMPLETE** | Authoritative read-only MDM tables + dataset health endpoint (`GET /system/dataset-health`). |
| **38** | Testing & quality assurance | **PARTIAL** | `34` backend test files, `12` frontend Vitest files (`74` tests); `0` frontend E2E tests; live-infra tests conditionally skipped. |
| **39** | Deployment & release | **BLOCKED (Approval)** | `STAGE4_AUTH_NEON_DEPLOYMENT.md` documented; deployment paused pending Neon/Gate 2/3 approvals. |
| **40** | Backup, disaster recovery & continuity | **OPEN (Business)** | RTO/RPO values marked open in Decision Baseline v1.2.1; Neon PITR/archival plan drafted in Gate 2.3. |
| **41** | Performance & scalability | **PARTIAL** | Async worker & Postgres pooling present; `RelationalDataStore.load_all()` takes ~`20.5s` on cold SQLite load. |
| **42** | Data architecture & database design | **COMPLETE** | Postgres/SQLite relational truth + GCS/local object storage for PO binaries. |
| **43** | Database schema standards & ownership | **COMPLETE (App) / BLOCKED (Neon)** | Standardized domain tables; migrations `003`–`006` drafted and awaiting Neon approval. |
| **44** | API design & versioning | **COMPLETE** | FastAPI `/api/v1/*` with OpenAPI & structured `{ok, data, error}` envelopes. |
| **45** | Agent autonomy & tool permissions | **COMPLETE** | `can_decide` & viewer-role enforcement verified in `test_agent_live_routes.py`. |
| **46** | Demand forecasting strategy | **NOT IMPLEMENTED** | No backend forecast endpoint or hybrid demand calculation; `/app/inventory/forecasts` is `DEFERRED`. |
| **47** | Production material shortage impact analysis | **PARTIAL** | `shortage_impacts` exists in `platform_service.py`, but not surfaced in `/production/readiness` or `ProductionView.tsx`. |
| **48** | Returns, rejected materials & reverse logistics | **COMPLETE (App) / BLOCKED (Neon)** | Full backend & frontend RMA + Debit Note lifecycle implemented & unit-tested; migration `005` unapplied on Neon. |
| **49** | Cost optimization & infrastructure governance | **PARTIAL** | `llm_calls` token & cost metrics tracked in `/analytics/overview`; budget alerts UI not implemented. |
| **50** | Tenant onboarding & configuration | **PARTIAL** | `AdminView.tsx` & `/admin/overview`, `/admin/users`, `/admin/roles/assign`, `/admin/policies/{rule_id}` implemented; self-serve tenant onboarding wizard absent. |
| **51** | Pilot scope & rollout strategy | **PARTIAL** | Phase 1 & 2 complete; Phase 3 Controlled Validation in progress; Phase 4 deferred. |
| **52** | Acceptance criteria & project completion | **PARTIAL** | Technical unit/integration suites exist; E2E & UAT handover checklist pending completion of unblocked gaps. |

---

## 5. Observed Test Coverage & Execution Baseline (Verified 2026-12-08)

### 5.1 Frontend (`frontend/`) — **TESTED & PASSING**
- **Vitest (`cd frontend && pnpm test`):** **`13` test files passed, `76` tests passed** (`7.15s`), including `Router.test.ts` (`11`), `inventoryPhase4Views.test.tsx` (`2`), `returnsViews.test.tsx` (`4`), `criticalViews.test.tsx` (`7`), `Authorization.test.ts` (`13`).
- **Playwright E2E (`cd frontend && pnpm run test:e2e`):** **`6/6` browser tests passed** (`23.9s`, Chromium `v1255`, mocked `/auth/me` & `/api/v1/**` — isolated from Neon/production): Cycle Counts view & creation, Demand Forecast view, RFQ quote submission, Production Readiness shortage impacts, Orders & Returns/RMA views, and `Auditor` RBAC read-only / Admin denial.
- **Lint (`cd frontend && pnpm run lint`):** `oxlint` passed with **`0` errors** (`49` warnings across `85` files, `552ms`).
- **Build (`cd frontend && pnpm run build`):** `tsc -b && vite build` succeeded (`3.77s`).

### 5.2 Backend (`backend/`) — **TESTED (Mocked/Local SQLite)**
- `test_phase4_completion_workflows.py` (service + `TestClient` HTTP/RBAC): **`4/4` passed** (`3` unit/service + `1` `TestClient` HTTP route/RBAC run).
- `test_returns_rma_persistence.py`: **`2/2` passed**.
- `test_phase3_1_inventory_buckets.py`: **`4/4` passed**.
- `test_phase3_7_end_to_end.py`: **`1/1` passed**.
- `test_agent_live_routes.py` (`BypassSandbox: true`): **`18/18` passed**.
- `test_postgres_tenant_isolation.py`: **`13/13` passed**.
- `test_po_intake_api.py`: **`6/6` passed**.
- `test_po_lifecycle_and_handoff.py`: **`3/3` passed**.
- `test_document_storage.py`, `test_extractor_pdf_xlsx_adapter.py`, `test_messaging_and_extraction_worker.py`: **`10/10` passed**.
- `test_security_and_read_apis.py`: **`4/4` passed** (resolved: `tablesLoaded` verified at `98` = 94 CSV tables + 4 Returns/DebitNote tables in `data_store.py`; cross-tenant `SO-T002-01` now returns `403` via `exists_for_other_tenant` + `_get_scoped_entity_or_403` without leaking record fields).
- `test_mutations_idempotency_concurrency.py`: **`7/7` passed** (resolved: cross-tenant `APR-T002-MUT` now returns `403` via `_get_scoped_entity_or_403`).
- **Backend Regression Fix Summary (2026-12-08):**
  - *Root Causes:* (1) `tablesLoaded == 94` was stale after the 4 Returns/DebitNote tables (`return_authorizations`, `return_items`, `debit_notes`, `debit_note_adjustments`) were added to `RelationalDataStore` (`98` total). (2) `get_order_detail` and `_decide_approval_locked` called `get_tenant_row(table, pk_id, ctx.tenant_id)`, which returned `None` for foreign/empty-tenant IDs and raised `404` before `assert_entity_scope` could raise `403`.
  - *Files Changed:* `backend/app/data/data_store.py` (`exists_for_other_tenant`), `backend/app/services/platform_service.py` (`_get_scoped_entity_or_403` used in `get_order_detail` and `_decide_approval_locked`), `backend/tests/test_security_and_read_apis.py` (`tablesLoaded == 98`).
- **Consolidated 6-Suite Backend Verification (`pytest tests/test_security_and_read_apis.py tests/test_mutations_idempotency_concurrency.py tests/test_postgres_tenant_isolation.py tests/test_phase3_7_end_to_end.py tests/test_phase4_completion_workflows.py tests/test_agent_live_routes.py -v`, unsandboxed):** **`47/47` passed (`0` failures, `494.85s`)**.
- **Environment Notes:** FastAPI `TestClient` uses `anyio` `socket.socketpair()` loopback, which hangs in Windows Standard Sandbox Mode and requires an unsandboxed Windows shell. `RelationalDataStore.load_all()` takes ~`20.53s` per cold SQLite fixture.

---

## 6. GCP Stage 3.5 Completion Matrix

| Stage 3.5 Component | Implementation | Automated Test Status | Live GCP / Neon Status |
| :--- | :---: | :---: | :---: |
| GCS PO upload & retrieval (`GcsDocumentStorage`, `DocumentStorage`) | **IMPLEMENTED** | **TESTED** (`test_document_storage.py` `4/4` mocked/in-memory) | **NOT TESTED / BLOCKED** (`test_gcs_live_integration.py` skipped: requires `RUN_LIVE_GCS_TEST=1` + ADC) |
| Document metadata persistence (`po_documents`, `po_extractions`, `po_extraction_fields`) | **IMPLEMENTED** | **TESTED** (`test_po_intake_api.py` `6/6`) | **BLOCKED** (Neon migration `006_po_documents_extraction_DRAFT.sql` unapplied) |
| Transactional outbox handoff (`po_extraction_outbox`) | **IMPLEMENTED** | **TESTED** (`test_outbox_durability_when_publisher_fails` passed) | **BLOCKED** (Neon migration `006` unapplied) |
| Pub/Sub message publishing (`PubSubMessagePublisher`) | **IMPLEMENTED** | **TESTED** (`test_messaging_and_extraction_worker.py` `4/4`) | **NOT TESTED / BLOCKED** (`test_pubsub_live_integration.py` skipped: requires `RUN_LIVE_PUBSUB_TEST=1` + ADC) |
| Extraction worker consumption, result persistence, retry/ack/DLQ & idempotency (`PoExtractionWorker`) | **IMPLEMENTED** | **TESTED** (`test_po_lifecycle_and_handoff.py` `3/3`, `test_extractor_pdf_xlsx_adapter.py` `2/2`) | **NOT TESTED** (live Pub/Sub worker pull not executed) |
| Tenant isolation across storage keys, messages & DB | **IMPLEMENTED** | **TESTED** (`test_tenant_object_key_and_isolation_guards`, `test_rbac_and_cross_tenant_isolation`, `test_postgres_tenant_isolation.py` `13/13`) | **BLOCKED** (Neon RLS `003` & `006` unapplied) |
| Controlled handoff into order workflow (`POST /po-intake/documents/{id}/handoff`) | **IMPLEMENTED** | **TESTED** (`test_po_lifecycle_and_handoff.py` `3/3`) | **BLOCKED** (Neon `006` unapplied) |

---

## 7. Classification of Remaining Partial Items (52 Decisions)

1. **Required for Current Pilot / Testing Handover (Done / Verified):**
   - Physical Cycle Counts (`GET/POST /api/v1/inventory/cycle-counts` + UI), Hybrid Demand Forecasting (`GET /api/v1/inventory/forecasts` + UI), Supplier RFQ Quote Submission (`POST /api/v1/procurement/rfqs/{rfq_id}/quotes` + UI), and Production Readiness Shortage Impacts (`GET /api/v1/production/readiness` + UI) are now **IMPLEMENTED** and **TESTED**.
2. **Intentionally Deferred by Approved Scope:**
   - Decision 9 (RFID hardware/telemetry), Decision 19 Phase-C GPS/telematics, Decision 34 outbound email/Teams/SMS gateway designer, Decision 35 5 analytics sub-routes (`/app/analytics/*`), and deep MES scheduling (`/app/production/routings`, `/capacity`).
3. **Blocked by External Approval or Infrastructure:**
   - Neon migrations `003`, `004`, `005`, `006`, `052`; Gate 2 historical cleanup (`59` synthetic + `8` Gmail/UAT orders); Auth Phase 2E production deployment; Live GCP GCS/PubSub integration (`RUN_LIVE_GCS_TEST=1`, `RUN_LIVE_PUBSUB_TEST=1`, ADC); Decision 40 RTO/RPO business values; Teammate-owned agent internals (`Supply Chain & Procurement Ai/`).
4. **Genuine Implementation Defects / Remaining Gaps:**
   - **0 failures** in the consolidated backend suite (`47/47` passed), frontend Vitest (`76/76` passed), and Playwright E2E (`6/6` passed).
   - `RelationalDataStore.load_all()` takes ~`20.53s` per cold SQLite fixture.
