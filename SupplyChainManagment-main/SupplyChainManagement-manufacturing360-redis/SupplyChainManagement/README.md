# Supply Chain Agent Backend

Agent backend for order-to-delivery: email intake, inventory and allocation, procurement (RFQ), production
planning, transport, delivery-date proposals, and the agents that work with planners (communications, order
changes, supplier updates, quotes, risk monitoring, what-if simulation, copilot). The UI is built by a separate
team against the **v1 API**. See [docs/API_INTEGRATION_GUIDE.md](docs/API_INTEGRATION_GUIDE.md).

## Processes

All roles run from one image (see `Dockerfile` and `docker-compose.yml`):

| Role | Command | Purpose |
|---|---|---|
| API | `uvicorn src.api:app` | `/api/v1` contract (auth, envelope, SSE), legacy `/v1`, `/healthz` |
| Orchestrator | `python -m src.main orchestrate` | Consumes the `scm.order_events` outbox and drives the order state machine |
| Poller | `python -m src.main` | Mail intake plus housekeeping jobs (reservations, proposal TTL, stats, conflict scan) |
| Agent workers | `python -m src.main workers` | Webhook delivery, comms drafter, risk scan, supplier follow-ups |

Run one job once (cron-friendly; exit code 1 on failure):
`python -m src.main run-job risk_scan|comms_drafter|webhooks|supplier_followups`.
With `AGENT_JOBS_IN_POLLER=true` (the default), the poller also runs the agent jobs. Set it to `false` when you
run a separate `workers` process.

## Safety model

* **Humans decide.** Allocation commits, delivery-date confirmations, customer and supplier emails, order changes
  and supplier ETA changes are all drafts or proposals. They take effect only after an authorised user acts on
  them through the API. `COMMS_AUTO_SEND` must stay `false` in production.
* **Approval limits.** Value-based limits apply per role (`APPROVAL_LIMIT_PLANNER`, `APPROVAL_LIMIT_SENIOR_PLANNER`).
* **Grounded text.** LLM-polished emails are checked against the order facts. Any date or number that isn't in the
  facts rejects the LLM text, and the deterministic template is used instead.
* **LLM resilience.** A circuit breaker plus deterministic fallbacks for every agent. `GET /api/v1/system/status`
  exposes `degraded_mode`.
* **Audit.** Domain events (`scm.domain_events`), agent calls with token and cost usage (`scm.agent_calls`), and
  human feedback (`scm.agent_feedback`) feed the order audit timeline.

## Configuration

Settings come from environment variables or `.env` (see `src/config.py` for the full list and defaults).
Production-critical settings:

| Variable | Notes |
|---|---|
| `APP_ENV` | `local` / `staging` / `production`. Staging and production refuse to start with auth disabled or a stale schema |
| `AUTH_MODE` | `oidc` (production), `hs256` (dev), `disabled` (local tests only) |
| `AUTH_JWKS_URL`, `AUTH_ISSUER`, `AUTH_AUDIENCE`, `AUTH_ROLES_CLAIM` | OIDC validation |
| `AUTH_JWT_SECRET` | HS256 only, at least 32 characters |
| `CORS_ALLOW_ORIGINS` | Comma-separated UI origins |
| `WEBHOOK_SIGNING_SECRET` | HMAC secret for outbound webhooks |
| `ORCH_CLAIM_LEASE_SECONDS` | Default 900. An order event still processing after this (dead worker) is retried. When upgrading, replace **all** running orchestrators: an older orchestrator does not set this deadline |
| `PLANNING_PROVIDER` | `dummy` (indicative) or `finite_capacity` (MILP; `PLANNING_SOLVER_SECONDS`) |
| `LLM_CIRCUIT_FAILURE_THRESHOLD`, `LLM_CIRCUIT_RESET_SECONDS` | Breaker tuning |
| `LLM_COST_PER_1K_INPUT_TOKENS`, `LLM_COST_PER_1K_OUTPUT_TOKENS` | Cost accounting |
| `SMTP_*`, `MAIL_FROM_ADDRESS` | Sending approved drafts |
| `RISK_SCAN_MINUTES`, `RISK_AT_RISK_SLACK_DAYS` | Risk monitor |
| `CUSTOMER_MATCH_THRESHOLD`, `FIELD_REVIEW_CONFIDENCE`, `OCR_ENABLED` | Intake enrichment |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Turns on OpenTelemetry tracing (install the optional packages) |

## Database migrations

Migrations live in `migrations/`. Apply them in numeric order with an owner/admin role. Each file is idempotent,
and `--dry-run` validates it inside a transaction that is rolled back:

```bash
ADMIN_DATABASE_URL=postgresql://... python scripts/apply_migration.py 050_agent_platform.sql --dry-run
ADMIN_DATABASE_URL=postgresql://... python scripts/apply_migration.py 050_agent_platform.sql
ADMIN_DATABASE_URL=postgresql://... python scripts/apply_migration.py 051_eta_writeback_and_routings.sql --dry-run
ADMIN_DATABASE_URL=postgresql://... python scripts/apply_migration.py 051_eta_writeback_and_routings.sql
ADMIN_DATABASE_URL=postgresql://... python scripts/apply_migration.py 052_document_agent.sql --dry-run
ADMIN_DATABASE_URL=postgresql://... python scripts/apply_migration.py 052_document_agent.sql
```

* **050** adds the agent platform: idempotency, domain events, webhooks, feedback, drafts, quotes, change
  requests, risk, supplier updates, simulations, copilot, and the unified order views.
* **051** adds supplier ETA writeback to the purchase-order record and product routings. It requires 050.
* **052** adds `scm.documents` for the Document Preparation agent. It requires 050.

**Apply all three before deploying this version.** The API refuses to start in staging or production when the schema is
behind.

## Production routings

The finite-capacity planner follows each product's routing in `scm.product_routings`. Load or refresh the routing
master from CSV or Excel (template: [docs/templates/routing_template.csv](docs/templates/routing_template.csv)):

```bash
python scripts/load_routings.py routings.xlsx                                        # validate only (read-only)
ADMIN_DATABASE_URL=... python scripts/load_routings.py routings.xlsx --apply --by "Name"   # load
```

Give each operation either `load_factor` (capacity units used per product unit) or `units_per_day` (converted using
the work center's `daily_capacity`). Turn on the planner with `PLANNING_PROVIDER=finite_capacity`.

**Routings are optional.** There is no routing master today, so every product uses the *standard routing*: all work
centers of the plant are loaded on the production day. Production history supports this: 932 of 1,073 completed work
orders (87%) finished the day they started, and 99.6% within 2 days. Load a routing only for products that really
span several days or put uneven load on one line. Plans say which routing each lot used.

## UI screen endpoints

Read-only endpoints behind the Order Agents UI (dashboard plus stages 1 to 6). Any signed-in role can read them;
decisions still go through the existing action endpoints.

| Screen | Endpoint |
|---|---|
| Dashboard counters | `GET /api/v1/dashboard/summary`: open orders, orders by stage, at risk, shortages, shipments in transit, approvals by type and `awaiting_my_approval` |
| Order pipeline | `GET /api/v1/orders?open_only=true&stage=1..6`: each row adds `stage`, `stage_name`, `stage_status`, `total_qty` |
| Needs your approval | `GET /api/v1/approvals` (`scope=mine\|all`, `type=`, `order_id=`): one inbox of every pending decision, with `can_decide` and the `href` to act on |
| Stage 1 checks | `GET /api/v1/orders/{id}` adds `checks.credit` (ok, on_hold, blocked, over_limit or not_set) and `checks.gstin` (format and state code; not portal-verified) |
| Stage 2 | `GET /api/v1/orders/{id}/stock-check`: BOM explosion (needed, gap, covered by need date), finished goods, shortage alerts, replenishment proposals |
| Stage 3 | `GET /api/v1/purchase-orders`, `GET /api/v1/purchase-orders/{id}`, `GET /api/v1/rfqs`, `GET /api/v1/rfqs/{id}` (quote comparison) |
| Stage 4 | `GET /api/v1/asns` (`status=in_transit\|overdue\|arrived`), `GET /api/v1/goods-receipts`, `GET /api/v1/goods-receipts/{id}` |
| Stage 5 | `GET /api/v1/orders/{id}/fulfilment`: work orders, transport plan, shipments with LR and vehicle, tracking events, proof of delivery |

**How the stage is derived**, using the most advanced evidence first:

| Stage | Rule |
|---|---|
| 6 | Status is delivered or closed |
| 5 | Status is shipped or in production, or confirmed with no open shortage |
| 4 | Confirmed, but an open shortage alert means it is waiting for material |
| 3 | A delivery date proposal is awaiting review, or sourcing and planning agents are running |
| 2 | Stock check or allocation decision |
| 1 | Intake: extracted or needs review |

Declined and cancelled orders have no stage. "Open orders" excludes closed, declined and cancelled.

**Quote costs:** `unit_price` is in the quote currency. `unit_price_inr`, `freight_inr`, `duty_tax_inr` and
`landed_cost_inr` are per unit in INR, and landed cost = unit price × rate to INR + freight + duty (checked on all
582 quotes). The awarded quote is not always the cheapest: the RFQ agent also weighs lead time and supplier risk.

## Document Preparation agent

The Document agent turns system records into reviewable business documents, so they no longer have to be typed up
by hand. It uses no AI: every figure comes from the database, and it is recalculated and checked before anyone sees
the document.

1. **Load facts** from the system tables (for example the PO, its lines, the supplier, the plant and the winning quote).
2. **Check** them. Blocking issues stop approval: a header total that disagrees with its lines, a missing price or
   quantity, or an unknown material or supplier. Warnings are shown to the reviewer: a missing HSN code or GSTIN, an
   invalid GSTIN, or a promised date that has passed.
3. **Render** an A4 PDF. The output is deterministic: the same facts always give byte-identical files. Amounts use
   exact decimals. INR uses Indian grouping and amount in words; other currencies use international grouping. The
   supply type (intra-state, inter-state or import) comes from the GSTIN state codes.
4. **Store** a new version in `scm.documents` with the file, its SHA-256, the source facts and the checks. If nothing
   changed, regenerating returns the same version.
5. **Review:** a person approves, rejects (with a reason) or marks the document issued. Each step emits a
   `document.*` event.

| Endpoint | Role |
|---|---|
| `POST /api/v1/documents/purchase-orders/{po_id}` | buyer, planner |
| `POST /api/v1/documents/goods-receipts/{grn_id}` (GRN, plus a debit note when goods were rejected) | buyer, planner |
| `GET /api/v1/documents`, `GET /api/v1/documents/{id}` (`?include_facts=true`), `GET /api/v1/documents/{id}/file` (`?download=true`) | viewer |
| `POST /api/v1/documents/{id}/approve`, `/reject`, `/issue` | buyer, sales, planner |

Set `COMPANY_NAME`, `COMPANY_ADDRESS` and `DOCUMENT_ACCENT_COLOR` for the letterhead. Available now: purchase
order, goods receipt note, and debit note (created automatically when goods are rejected). More document types are being added one at a time.

## Supplier ETA writeback

When a buyer applies a supplier ETA or delay update, the backend records it on the purchase order through
`scm.fn_record_supplier_eta`:

* It appends to `public.supplier_delay_events`, which the allocation engine and lead-time statistics already read.
  The existing trigger then re-checks every material on that PO.
* The original `promised_date` on the PO line is **kept**, so supplier on-time and slip statistics stay correct.
* The writeback is idempotent per source email.
* Closed POs and supplier mismatches are refused.
* Updates without a matching PO number fall back to a material-level re-check, and the update is flagged
  (`erp_writeback_note`).

## Allocation advisor (stock conflicts)

When orders compete for the same scarce material, the advisor proposes who gets what. A planner always approves.

* **Fast mode** (default, `ALLOCATION_AGENT_MODE=fast`) takes about 20 s per conflict, using one or two AI calls.
  Code gathers the facts and builds the options from the MILP solver and the three rule baselines (FCFS, priority
  first, earliest due date), then prices each one exactly. The AI does two short jobs:
  * reads the free-text order notes for risk signals, keeping only those whose evidence is an exact quote;
  * chooses an option and writes the planner-facing reason.
* **ReAct mode** (`ALLOCATION_AGENT_MODE=react`) is the original tool-calling loop: 12–20 AI calls and 4–9 minutes per
  conflict. Almost all of that time is the model writing long JSON, at roughly 100 output tokens a second.
* Both modes go through the same verifier before saving, which enforces 8 hard constraints. If Domo is unavailable,
  fast mode falls back to the deterministic solver run.
* A scan works on independent conflicts in parallel (`ALLOCATION_PARALLEL_WORKERS`, default 4).
* `python scripts/eval_allocation_fast.py` checks the fast advisor against every open conflict and **saves
  nothing**, so it is safe on a shared database. `scripts/run_evals_allocation.py` wipes the allocation tables, so
  run it only on a disposable database.
* `python scripts/purge_test_orders.py [--apply]` removes leftover live-test orders (`SO-EVTEST-`, `ZZ-TEST-`,
  `SO-ORCHTEST-`) and gives their reserved stock back. Without `--apply` it is a dry run.

## LLM tool calling (Domo)

`scripts/probe_domo_tool_calling.py` tests whether the Domo endpoint supports native tool calls. It sends one
synthetic request with no business data. As of 2026-12-03, Domo's `text/generation` endpoint accepts the `tools`
field but **ignores** it: the model invents tool calls in plain text. So `DOMO_NATIVE_TOOLS=false` stays, and the
agents use the JSON-in-text protocol: schema-validated, checked against an allow-list of tools, with one repair
retry. If the probe ever reports `SUPPORTED` (for example on a new endpoint or model), set `DOMO_NATIVE_TOOLS=true`.
The JSON protocol stays as the automatic fallback.

## Testing against a database

The live tests (`python -m pytest -m "not offline"`) create and process their own orders. Run them against a
**dedicated test database**, such as a Neon branch of production, with no orchestrator or poller attached. If another
orchestrator shares the database, it takes the test events and the tests time out or see changed stock.

## Development

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Windows; use .venv/bin on Linux/macOS
python -m pytest -m offline                     # fast suite, no DB / LLM / network
python -m pytest                                # full suite; needs DATABASE_URL and other live services
python scripts/run_agent_evals.py               # golden-set eval gate (exit 1 on regression)
ruff check <paths from .github/workflows/ci.yml>
```

* **Evals.** Golden cases live in `evals/golden/*.jsonl`. Turn every production misclassification into a new
  case. Thresholds are in `scripts/run_agent_evals.py`.
* **CI.** `.github/workflows/ci.yml` runs ruff on the agent-platform modules, the offline tests and the eval gate.

## Known limitations

* Native tool calling waits on Domo (see above). The current protocol is production-safe and tested.
* Supplier emails quote the internal `po_id` (for example `PO-000242`); the business confirmed this on 2026-12-04.
  An email with no recognisable PO number is flagged `no_po_reference` or `po_not_found` for the buyer.
* OCR quality depends on the scan. OCR text is marked `extraction_method: "ocr"` with a confidence score, and orders
  built from it still pass the normal confidence guardrails.
