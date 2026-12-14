# 08 – Implementation Status (what exists vs. what is missing)

Scope: **status only** – no recommendations (as requested). Classification: **Implemented / Partially implemented / Not implemented / Cannot verify**. Evidence = file/function from the codebase.

| # | Component | Status | Evidence |
|---|---|---|---|
| 1 | **Agent architecture** | **Implemented** | ~16 agents/agent-like components in 3 categories (doc 02); supervisor = `state_machine.py` StateGraph + `registry.AGENT_REGISTRY`; per-lot sequential chain; parallel conflict scan (`ThreadPoolExecutor`). |
| 2 | **LLM integration** | **Implemented** (single provider) | `DomoChatModel`, `DomoTextProvider`; config in `config.py`; token/cost accounting; circuit breaker. Only Domo is registered (`get_providers`). Exact model **cannot be verified** (Domo default when `DOMO_MODEL_ID` empty). |
| 3 | **Tool calling** | **Partially implemented** | Works, but through a **JSON-in-text emulation** because Domo ignores native tools (`DOMO_NATIVE_TOOLS=false`; probe script). Native path coded but unused/untested against a real endpoint. Allow-list + schema validation in place. |
| 4 | **Agent orchestration** | **Implemented** | `OrchestrationState`, three compiled graphs, conditional edge, pause/resume, outbox consumer with lease, retries, dead-letter API, micro-batching. LangGraph used for the supervisor but **without its checkpointer** (state persisted manually). |
| 5 | **Database integration** | **Implemented** | psycopg3 pools, least-privilege roles, 15 migrations, triggers, `LISTEN/NOTIFY`, `schema_check`. **Partial caveat:** `public.customer_orders` DDL is not in migrations; legacy `orders` table unused; `enquiries.converted_order_id` FK points to the unused `orders(id)`. |
| 6 | **State management** | **Partially implemented** | Orchestration state persisted per node in `scm.order_orchestration_runs` + idempotency keys; **no LangGraph checkpointer**, ReAct sub-agents are stateless/in-memory; `thread_id` passed in intake config has no effect. |
| 7 | **Memory – conversation / short-term** | **Not implemented** | No history store; Copilot is single-turn (`copilot_queries` logs Q&A rows only). |
| 8 | **Memory – long-term** | **Partially implemented** | `scm.agent_feedback` → `few_shot_examples` (token Jaccard + `SequenceMatcher`, pool of 200) injected into the **intake** prompt only. Other agents record feedback but do not consume it in prompts. Calibration/disagreement reports exist. |
| 9 | **RAG / vector search** | **Not implemented** | No embeddings, vector store, chunking or ingestion (grep clean). Retrieval is direct SQL via tools and pre-fetching. |
| 10 | **API integration** | **Implemented** | `/api/v1` (79 route handlers in `api_v1/` plus 18 in `api.py`), envelope, stable error codes, pagination, SSE, webhooks, idempotency; legacy `/v1`. |
| 11 | **Error handling** | **Implemented** | Layered: HTTP retries, format re-prompts, JSON repair, circuit breaker, deterministic fallbacks, failure rows, outbox backoff/dead-letter, claim lease. Gap inside: broad `except Exception` swallow in places (e.g. date-proposal persistence logs at `debug` and continues, `state_machine.py` ~L795). |
| 12 | **Logging & observability** | **Partially implemented** | JSON logs, correlation ids, PII redaction, request ids, `agent_calls` metrics, heartbeats, `/ops/metrics`, `/healthz`. OpenTelemetry **optional** (off unless endpoint + packages). LangSmith/LangChain tracing settings declared but **not wired**. LLM cost = 0 unless per-1k prices configured. No central dashboard/alerting code. |
| 13 | **Evaluation & testing** | **Partially implemented** | 38 pytest modules (~8.6k lines); CI runs ruff, `pytest -m offline` (allow-listed modules in `conftest.py`), and an **eval gate** over `evals/golden/*.jsonl` (26 cases: change detection 12, customer matching 6, supplier parsing 4, grounding 4) – these evaluate the **deterministic** parts (regex detector, fallback parser, matcher, grounding checker). LLM-quality evals exist as scripts (`run_evals.py` LLM vs `--no-llm`, `eval_rfq_llm.py`, `eval_allocation_fast.py`; `cache/eval_allocation_fast.json` shows 17/17 verified, median 16.6 s) but are **manual / not in CI**. No golden set for intake classification/extraction accuracy of the LLM path. Live tests need a dedicated DB (README warning); some wipe tables and are guarded by `ALLOW_DESTRUCTIVE_TESTS`. CI lint covers only a subset of paths (`LINT_PATHS`). |
| 14 | **Security & permissions** | **Partially implemented** | JWT OIDC/HS256, RBAC, value-based approval limits, startup guard for auth, HMAC webhooks, least-privilege DB roles, prompt-injection regex + prompts + verifiers, secrets masked, `.env` ignored. Gaps visible in code: no rate limiting (code declared only), `tenant_id` not enforced on queries, injection detector is a short regex list, MCP stdio servers run under the same OS user, `AUTH_MODE=hs256` is default for non-production. |
| 15 | **Human-in-the-loop** | **Implemented** | Allocation approval (live re-verify, TTL, confirmations), date confirm/override/reject, intake `needs_review` approval/reclassify, drafts approve/send, order-change & supplier-update decisions, quote approval, document approve/issue; `AUTO_APPROVE_MAX_VALUE`, `AUTO_COMMIT_PROMISE`, `COMMS_AUTO_SEND`, `ALLOW_HARD_REALLOCATION` all hard-guarded. |
| 16 | **Deployment & scalability** | **Partially implemented** | Dockerfile (non-root user, healthcheck), docker-compose (4 roles), CI docker build. Scale limits visible: orchestrator is a single sync loop (horizontal scaling relies on claim/lease semantics but several flows assume one consumer – README "replace all running orchestrators"); circuit-breaker state is per process; Domo calls are blocking; per-email sequential intake; MCP stdio subprocess model. No Kubernetes/Helm, no autoscaling or queue other than Postgres. **Cannot verify** production topology. |

## Additional observations (facts, not recommendations)

### Placeholder / legacy / mock content found
* `execute_deterministic_react_workflow` (`graph.py`) contains **hard-coded customer-name and product-name lists** (Acme, Bharat, Tata … "CNC Milling Spindle Motor") – test/demo data baked into the fallback extractor.
* Many `is_synthetic=TRUE` seed rows (cost params, commercial terms, substitutes, order notes, aliases); several `date_parameters` flagged `[ASSUMPTION]`; calendar status `proposed_default_pending_owner_confirmation`.
* Migration 001 `orders`/`order_items` superseded by the dataset tables.
* `cache/attachments/mock-*`, `cache/client_deck/` (HTML slides) and `scripts/demo_*.py`, `send_demo_email.py` are demo scaffolding.
* `scm.legacy_test_orders` marks non-catalogue test orders (CNC/aerospace) excluded from the pipeline.
* `RFQ_MODE`, `PLANNING_PROVIDER=dummy`: planning default is an **indicative** dummy provider; finite-capacity MILP is opt-in and has **no routing master loaded** (README: standard routing used).
* TODO/placeholder wording: summary strings mention "placeholder agents" (stale).

### Documented-vs-actual differences (see also doc 01 §6)
* README: allocation "fast" = 1–2 calls → code allows 3.
* README: "LLM resilience … deterministic fallbacks for **every** agent" → true for degrade paths, but **RFQ in agentic mode intentionally has none** (fails/escalates to `needs_information`).
* `domo_llm.py` header: "JSON-RPC" → custom JSON.

### Things that look implemented but are only partly wired
* `RATE_LIMITED` error code – no limiter.
* `langchain_*` tracing settings – unused.
* `LLM_COST_PER_1K_*` default 0 – cost accounting inert until configured.
* Provider fallback chain – single provider.
* Webhooks/SSE – implemented; **consumer side not in this repo**.

### Cannot verify (not determinable from the repo)
* Underlying Domo model identity/version and its real rate limits.
* Production data volumes, real Neon topology and roles actually present.
* Behaviour of `MultiServerMCPClient.get_tools()` regarding per-call stdio subprocess lifecycle (depends on installed `langchain-mcp-adapters` version; `graph.py` re-fetches tools for each email).
* The UI's use of the API.
* Whether the live DB actually has all synthetic seeds applied.
