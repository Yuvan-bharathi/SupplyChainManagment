# 06 – API and Backend Integration

## 1. The big picture: the API does **not** run the agents synchronously

Agents are started by **events and schedulers**, not by HTTP requests. The API is mostly:
* a **read layer** over agent output (orders, proposals, drafts, alerts, events),
* a **decision layer** where humans approve/reject (which writes DB rows that *trigger* further agent work),
* a few **on-demand agent endpoints** (Copilot, simulation, quote draft, document generation, order reprocess, legacy inventory check / RFQ / transport).

```
UI ──HTTP──► FastAPI (src/api.py) ──► services / read_models / agents (in-process Python)
                                   └─► DB writes ──trigger──► scm.order_events ──► Orchestrator process
UI ◄──SSE / webhooks / polling ◄──── scm.domain_events ◄── triggers + emit_event
```

## 2. Application assembly (`src/api.py`)

| Concern | Implementation |
|---|---|
| App | `FastAPI(title="Supply Chain Agent Backend API", version="1.0.0", lifespan=…)` |
| Startup checks (`lifespan`) | `effective_inventory_db_url` must exist; `assert_auth_config_safe()` (**`AUTH_MODE=disabled` forbidden in staging/production**); `init_tracing()`; in production-like envs `assert_schema_current()` (migrations 050-052 must be applied) |
| Middleware | `RequestContextMiddleware` (X-Request-ID, access log), CORS only for `CORS_ALLOW_ORIGINS`, allowed headers `Authorization, Content-Type, Idempotency-Key, X-Request-ID, Last-Event-ID` |
| Errors | `install_exception_handlers(app)` → every error becomes the standard envelope |
| Routers | `/api/v1` ← `api_v1_router` (views, orders, proposals, intake, workflows, documents, insights, events, ops); **legacy `/v1/*`** routes defined inline in `api.py` for scripts; `/health`, `/healthz`, `/uat` |
| Sync vs async | Most v1 handlers are plain `def` (FastAPI runs them in its threadpool, which suits blocking psycopg and blocking LLM calls). A few legacy handlers are `async def` (`check_inventory`, SSE). Background work is **not** done with FastAPI `BackgroundTasks`/Celery – it is done by separate processes. |

## 3. Contract conventions (`/api/v1`)

* **Envelope** `{"data": …, "error": null|{code,message,details}, "meta": {request_id, page…}}` (`platform/errors.envelope`). Clients branch on `error.code`.
* **Stable error codes → HTTP**: `VALIDATION_ERROR 422`, `NOT_FOUND 404`, `UNAUTHENTICATED 401`, `FORBIDDEN 403`, `APPROVAL_LIMIT_EXCEEDED 403`, `CONFLICT 409`, `PROPOSAL_STALE 409`, `PROPOSAL_EXPIRED 409`, `INVALID_STATE 409`, `IDEMPOTENCY_KEY_REUSED 422`, `UNMAPPED_PRODUCT 422`, `LLM_UNAVAILABLE 503`, `DEPENDENCY_UNAVAILABLE 503`, `RATE_LIMITED 429` (declared; no limiter found), `INTERNAL_ERROR 500`. `classify_legacy_value_error` maps the service layer's `ValueError`s to codes.
* **Pagination**: opaque cursor (`Page.from_cursor`, base64), `limit` 1-200.
* **Idempotency**: `Idempotency-Key` header (8-128 chars) on state-changing endpoints → `run_idempotent` (`platform/idempotency.py`, table `scm.api_idempotency`): same key+same body ⇒ replay stored response; same key+different body ⇒ 422; concurrent ⇒ 409. Scoped per principal+route.
* **Identity from the token only**: the legacy `decided_by` body field is ignored in v1; `principal.audit_name` is stored.

## 4. Authentication and authorization (implemented)

`src/platform/auth.py`:
* `AUTH_MODE`: `oidc` (RS256 via JWKS, e.g. Entra ID) | `hs256` (shared secret ≥32 chars) | `disabled` (local only → `ANONYMOUS_LOCAL` = admin).
* Validates `iss`, `aud`, expiry with `AUTH_CLOCK_SKEW_SECONDS`; roles from `AUTH_ROLES_CLAIM`.
* **Roles**: `viewer, planner, senior_planner, buyer, sales, admin, service` with implication map (`admin` ⊇ all; `senior_planner` ⊇ planner ⊇ viewer…).
* Dependency groups (`api_v1/deps.py`): `READ=viewer`, `PLAN=planner|senior_planner`, `BUY=buyer|planner`, `SELL=sales|planner`, `ADMIN`, `OPS=admin|service`.
* **Value-based approval limits**: `enforce_approval_limit(principal, value)` with `APPROVAL_LIMIT_PLANNER=500000`, `…_SENIOR_PLANNER=5000000`; admin unlimited; other roles 0 → `APPROVAL_LIMIT_EXCEEDED`.
* Webhook security: HMAC-SHA256 `X-SCM-Signature`, timestamp, `https://`-only targets.
* Not implemented: per-tenant isolation in queries (a `tenant_id` column exists but queries default to `T001`), API rate limiting, audit of reads.

## 4b. Endpoint inventory (grouped by agent relevance)

| Area | Endpoints (prefix `/api/v1`) | Backing code |
|---|---|---|
| Dashboard / UI screens | `GET dashboard/summary`, `approvals`, `orders/{id}/stock-check`, `…/fulfilment`, `purchase-orders[/{id}]`, `rfqs[/{id}]`, `asns`, `goods-receipts[/{id}]` | `api_v1/views.py`, `services/ui_views.py` |
| Orders / date promise | `GET orders`, `orders/{id}`, `…/explanation`, `…/audit`; `POST orders/{id}/date-proposal/confirm|reject|override`, `orders/{id}/reprocess` | `orders.py`, `read_models`, `orchestrator/date_proposal.py`, `services/date_decisions.py` |
| Allocation proposals | `GET proposals[/{id}[/explanation]]`; `POST proposals/{id}/approve|reject|rerun` | `proposals.py`, `services/allocation_approval.py` |
| Intake review | `GET intake/emails`, `enquiries`, `intake/unmapped-products`, `review-queue`; `POST intake/emails/{id}/reclassify`, `intake/orders/{id}/corrections|approve`, `intake/unmapped-products/map` | `intake.py`, `services/intake_actions.py` |
| Workflows | drafts (`GET/POST drafts…/send|reject`), `orders/{id}/drafts`, `order-changes…`, `enquiries/{id}/quote`, `quotes/{id}[/approve]`, `supplier-updates…/decision`, `supplier-followups` | `workflows.py` + agents |
| Documents | `POST documents/purchase-orders/{po_id}`, `documents/goods-receipts/{grn_id}`, `GET documents[/{id}[/file]]`, `POST documents/{id}/approve|reject|issue` | `documents.py`, `agents/documents/*` |
| Insights | `GET risk/alerts[/{id}]`, `risk/briefing`; `POST risk/alerts/{id}/action`, `risk/scan`, `simulations`, `copilot/ask`, `copilot/queries/{id}/rating` | `insights.py` |
| Events | `GET events` (cursor poll), `events/stream` (**SSE**, `Last-Event-ID` resumable), `meta/event-types`, `GET/POST/DELETE webhooks` | `events.py`, `platform/webhooks.py` |
| Ops | `GET system/status` (degraded_mode), `ops/metrics`, `ops/dead-letter`, `POST ops/dead-letter/order-events/{id}`, `…/webhooks/{id}/retry`, `GET ops/feedback/disagreements|calibration/{agent}`, `POST feedback` | `ops.py` |
| Legacy (`/v1`) | `POST /v1/inventory/check` (sync Inventory agent!), `allocation/scan|proposals…`, `orchestration/runs|stream`, `rfq/recommend`, `transport/estimate`, `orders/{id}/date-proposal…`; `/uat` HTML dashboard | `api.py` |
| Health | `/health`, `/healthz` (dispatcher heartbeat age + oldest pending outbox event) | `api.py` |

## 5. Request/response schemas
Pydantic v2 everywhere: request bodies (`Approve`, `RejectProposalRequest`, `DateProposalDecisionRequest`, `InventoryCheckRequest`, `RFQRequest`, `TransportRequest`, `AllocationScanRequest`) and domain schemas (`agent/schemas.py`: `OrderPayload`, `EnquiryPayload`, `InventoryResult` with lots; `agents/rfq/schemas.py`; `TransportResponse`). Agent outputs are stored as JSONB and returned through `to_jsonable` (Decimal→int/float, dates→ISO).

## 6. Service layer and how agents are invoked from the API

| Layer | Role | Example |
|---|---|---|
| `api_v1/*` | HTTP, auth, idempotency, envelope | `orders.reprocess` |
| `services/*` | transactional business operations, feedback capture, read models | `approve_proposal`, `approve_intake_order`, `read_models.get_order` |
| `agents/*`, `agent/*` | agent logic | `copilot.ask`, `run_rfq_agent` |
| `orchestrator/*` | workflow state machine & outbox consumer (separate process) | `run_orchestration_for_event` |
| `engine/*` | pure deterministic logic | ladder, MILP, calendars |
| `platform/*` | cross-cutting | auth, db, llm, events, webhooks |
| `mcp_servers/*` | tool implementations (shared by MCP stdio and in-process callers) | `inventory_server.reserve_stock` |

Agent invocation mechanisms: (a) **outbox event → orchestrator → registry** (main path); (b) **APScheduler jobs** (intake poller, risk, comms, follow-ups); (c) **direct in-process call** from a request handler (Copilot, quote, simulation, document, legacy inventory/RFQ/transport, `reprocess_order` which re-enqueues an `order_amended` event); (d) **CLI** (`python -m src.main check|alloc-scan|rfq-recommend|…`).

## 7. Asynchronous execution

* Cross-process asynchrony = Postgres outbox + `LISTEN/NOTIFY` + polling fallback (at-least-once, deduped).
* Poller: `AsyncIOScheduler` coroutine awaiting the LangGraph async agent (`ainvoke`) sequentially per email.
* Orchestrator: **synchronous, single-threaded loop** (`psycopg` sync); micro-batching and per-plant advisory/serialization; `ThreadPoolExecutor` only for parallel allocation conflicts (`ALLOCATION_PARALLEL_WORKERS`, ≤16).
* Throughput limits: Domo calls are blocking HTTP inside these loops; the LLM is the latency bottleneck (react allocation 4-9 min – hence "fast" mode ≈20-40 s).
* Long-running API operations are avoided by design; the UI follows progress via SSE/webhooks.

## 8. Error handling (by layer)
| Layer | Behaviour |
|---|---|
| LLM HTTP | tenacity retries; 401/403 fail fast with clear message; circuit breaker |
| LLM format | corrective re-prompt (`LLM_MAX_RETRIES`), `generate_json` repair loop |
| Agent | fallbacks (see doc 05 §8), persisted failure rows (`rfq_recommendations.failed`, `inventory_review_queue`, error runs) |
| Outbox | `attempts`, `next_attempt_at` backoff, `ORCH_MAX_ATTEMPTS=5` then `failed`; **dead-letter** API to retry/skip |
| Claim lease | `ORCH_CLAIM_LEASE_SECONDS=900` re-queues events stranded by a dead worker (all orchestrators must be upgraded together – README) |
| API | `AppError(code)` + handlers → envelope; `PROPOSAL_STALE` when live stock changed since proposal |
| DB | `run_with_operror_retry`, pool reset for Neon connection drops |
| Poller | per-email try/except; error recorded in `processed_emails` |

## 9. Logging and observability
* JSON logging (`python-json-logger`, `logging_setup.setup_logger`), `correlation_id_ctx` (per email or per request), `mask_secrets`, `redact_pii`.
* `RequestContextMiddleware`: X-Request-ID in/out and `meta.request_id`.
* Optional OpenTelemetry (`OTEL_EXPORTER_OTLP_ENDPOINT`, `span()` no-op otherwise); `invoke_registered_agent` wraps `span("agent.<name>")`.
* Domain metrics: `scm.agent_calls` (latency, tokens, cost), `GET /ops/metrics`, `/healthz`, `scm.service_heartbeats`, live progress (`orchestrator/progress.py` `emit_progress`, `notify_pg_progress`, `iter_cli_progress`, `/uat`).
* Audit: `scm.v_order_audit_timeline` (events + agent calls + feedback) via `GET /orders/{id}/audit`.
* LangSmith/LangChain tracing: settings only; **not wired**.

## 10. Full request→response example (planner approves an allocation proposal)

1. `POST /api/v1/proposals/PROP-…/approve` with `Authorization: Bearer <jwt>`, `Idempotency-Key`, body `{option_id, confirmations[], note}`.
2. `get_principal` verifies JWT → `Principal`; `PLAN` dependency checks role.
3. `enforce_approval_limit(principal, proposal_value_at_stake)`.
4. `idempotent(...)` → begin/replay check in `scm.api_idempotency`.
5. `approve_proposal` (one transaction): `SELECT … FOR UPDATE` on proposal, status & TTL checks, confirmations for customer-approval substitutes, **re-verification of the option on live stock**; commits soft reservations; sets proposal `approved`. If live stock changed ⇒ stale ⇒ regenerated ⇒ `PROPOSAL_STALE` 409.
6. DB trigger `fn_trg_proposal_decision_update` enqueues `allocation_approved` in `scm.order_events` and domain event `proposal.approved` is emitted.
7. `record_feedback(proposal_decision)` stores recommended vs. chosen option (learning loop).
8. Response `{data: {...}, error: null, meta: {request_id}}`; result cached for the idempotency key.
9. Asynchronously the orchestrator process claims `allocation_approved`, runs `resume_orchestration_for_decision` → `_RESUME_GRAPH` → downstream agents → date proposal; UI learns through SSE/webhook `order.ready_for_review`, `date.proposed`.
