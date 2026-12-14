# 01 – Project Overview

> Everything below was verified from the source in `SupplyChainManagement/`. Where something could not be verified it is marked **[cannot verify]**. Line numbers are approximate anchors into the files as they existed when analysed.

## 1. What the project is

An **agent backend for order-to-delivery in a manufacturing company** (a smartphone-style manufacturer with plants P01 Chennai and P02 Noida, per the prompts and seed data). It does **not** include a UI – a separate team builds the UI against the `/api/v1` HTTP contract ([README.md](../README.md), [docs/API_INTEGRATION_GUIDE.md](../docs/API_INTEGRATION_GUIDE.md)).

The business flow it automates:

```
customer email (PO / enquiry)
   -> classify + extract           (Intake agent, LLM)
   -> stock check + reserve        (Inventory agent, LLM-guided tools + deterministic engine)
   -> resolve scarce-stock clashes (Allocation advisor, LLM + MILP solver + verifier)
   -> sourcing / production / transport estimates (RFQ agent, Planning, Transport)
   -> validated delivery-date proposal  (deterministic validator, 6 rules)
   -> HUMAN confirms
   -> customer email DRAFT (template, optional LLM polish)  -> HUMAN approves -> SMTP send
```

Core design rule (stated in README "Safety model" and enforced in code): **humans decide**. Allocation commits, delivery-date confirmation, customer/supplier emails, order changes and ETA writebacks are *proposals/drafts* until an authorised user acts through the API.

## 2. Technology stack (verified from `requirements.txt`, `Dockerfile`, imports)

| Layer | Technology | Evidence |
|---|---|---|
| Language | Python 3.12 (Docker); `.mypy_cache/3.14` shows local dev on 3.14 | `Dockerfile`, `.mypy_cache/` |
| Web/API | **FastAPI** + Uvicorn | `src/api.py`, `requirements.txt` |
| Agent framework | **LangGraph** (`langgraph.prebuilt.create_react_agent`, `langgraph.graph.StateGraph`) + `langchain_core` | `src/agent/*.py`, `src/orchestrator/state_machine.py` |
| Tool protocol | **MCP** (`mcp.server.fastmcp.FastMCP`) servers + `langchain-mcp-adapters` `MultiServerMCPClient` | `src/mcp_servers/*.py`, `src/agent/graph.py:47` |
| LLM provider | **Domo AI Services** `POST https://{instance}.domo.com/api/ai/v1/text/generation` (custom LangChain `BaseChatModel`) | `src/agent/domo_llm.py` |
| LLM model | Not pinned in code. `DOMO_MODEL_ID` optional; empty ⇒ Domo's default model. **[cannot verify which model Domo serves]** | `src/config.py:47`, `.env.example` |
| Database | **PostgreSQL on Neon** (SSL), accessed with **psycopg 3** + `psycopg_pool`; no ORM | `src/config.py:17`, `.env.example`, `src/mcp_servers/db_server.py` |
| Scheduling | **APScheduler** (`AsyncIOScheduler`) | `src/main.py`, `src/workers.py` |
| Optimisation | **PuLP** MILP (allocation optimum; finite-capacity planning) | `requirements.txt`, `src/engine/allocation_cost.py`, `src/agents/planning/finite_capacity.py` |
| Documents | ReportLab (PDF), pdfplumber, python-docx, openpyxl, pytesseract + pypdfium2 (OCR) | `requirements.txt` |
| Mail | IMAP (poll) / SMTP (send), Ethereal/Mailpit/generic | `src/mcp_servers/mail_server.py`, `src/config.py:25` |
| Validation | Pydantic v2 / pydantic-settings | everywhere |
| Resilience | tenacity retries, custom circuit breaker | `src/agent/domo_llm.py`, `src/platform/llm.py` |
| Auth | PyJWT (OIDC/JWKS RS256 or HS256) | `src/platform/auth.py` |
| Observability | JSON logging, `X-Request-ID`, optional OpenTelemetry | `src/logging_setup.py`, `src/platform/observability.py` |
| Tests/CI | pytest (38 files, ~8.6k lines), ruff, mypy, GitHub Actions, golden-set evals | `tests/`, `.github/workflows/ci.yml`, `evals/golden/` |

### Things that are **not** in the stack
* **No vector database, no embeddings, no pgvector, no RAG pipeline** (grep for `embedding|pgvector|faiss|chroma|vectorstore` finds only a comment in `services/feedback.py:114` saying similarity is *not* embedding-based).
* **No LangGraph checkpointer / persistent conversation memory** (no `MemorySaver`/`PostgresSaver` anywhere).
* **No Anthropic/OpenAI SDK.** Despite LangChain being present, there is no `langchain-openai` etc.; the only model client is the in-repo `DomoChatModel`.
* **LangChain tracing** keys exist in `config.py:162-164` (`langchain_tracing_v2`, …) but nothing in `src/` consumes them beyond declaring the settings.

## 3. Folder structure (important parts)

```
SupplyChainManagement/
├─ src/
│  ├─ main.py            CLI + mail poller + scheduler (entry point for 4 roles)
│  ├─ api.py             FastAPI app (legacy /v1 + mounts /api/v1)
│  ├─ workers.py         background jobs (webhooks, comms drafter, risk scan, supplier follow-ups)
│  ├─ dispatcher.py      alias loop for the outbox consumer
│  ├─ config.py          Pydantic Settings (all env vars)
│  ├─ agent/             LLM-driven agents: intake (graph.py), inventory, allocation(+fast,+verifier),
│  │                     domo_llm.py (LLM client), prompts*.py, guardrails.py, pre_router.py, schemas.py
│  ├─ agents/            "platform" agents: rfq, transport, planning, communications, copilot,
│  │                     order_changes, suppliers, quotes, risk, simulation, documents
│  ├─ mcp_servers/       FastMCP tool servers: db, mail, document, inventory, allocation, rfq
│  ├─ orchestrator/      state_machine.py (LangGraph), consumer.py (outbox loop), registry.py,
│  │                     date_proposal.py, validator.py, batching.py, progress.py
│  ├─ engine/            pure deterministic logic: inventory_engine, ladder, allocation_cost (MILP),
│  │                     conflict_detector, calendar_utils, plant_resolver, calculator
│  ├─ services/          DB-backed services: allocation_approval, ladder_service, feedback,
│  │                     read_models, ui_views, customer_intake, intake_actions, date_decisions…
│  ├─ api_v1/            versioned REST contract (views, orders, proposals, intake, workflows,
│  │                     documents, insights, events, ops)
│  ├─ platform/          auth, db helpers, llm (breaker/usage/generate_json), events, webhooks,
│  │                     idempotency, errors, observability, schema_check
│  └─ db/resilience.py   OperationalError retry + keepalive
├─ migrations/           001…052 SQL (idempotent)
├─ scripts/              apply_migration*, loaders, seeders, evals, probes, demos (~60 files)
├─ tests/  evals/golden/  docs/  .github/workflows/ci.yml  Dockerfile  docker-compose.yml
```

`cache/`, `.venv/`, `.mypy_cache/`, `.ruff_cache/`, `.pytest_cache/` are tooling/artefacts (cache holds mock attachments and a client deck, not source).

## 4. Entry points / processes

One image, four roles (`Dockerfile`, `docker-compose.yml`):

| Role | Command | What runs |
|---|---|---|
| **API** | `uvicorn src.api:app` | FastAPI: `/api/v1/*`, legacy `/v1/*`, `/healthz`, `/uat` |
| **Orchestrator** | `python -m src.main orchestrate` | `run_orchestrator_loop` – LISTEN/NOTIFY + polling consumer of `scm.order_events` → LangGraph state machine |
| **Poller** | `python -m src.main` | APScheduler: `poll_and_process_mailbox` (intake agent) every `POLL_INTERVAL_SECONDS`, reservation cleaner, proposal-TTL expirer, stats refresh, conflict scan, (+ agent jobs when `AGENT_JOBS_IN_POLLER=true`) |
| **Workers** | `python -m src.main workers` | webhooks (15 s), comms drafter (60 s), risk scan (`RISK_SCAN_MINUTES`), supplier follow-ups (24 h) |

Plus many CLI sub-commands in `src/main.py:460+` (`check`, `alloc-scan`, `alloc-approve`, `rfq-recommend`, `transport-estimate`, `map-product`, `stream-order`, `run-job`, …).

## 5. Architecture in one picture

* **Event-driven via a Postgres outbox.** Inserting an `extracted` row into `public.customer_orders` fires a DB trigger (`migrations/030_event_outbox.sql`) that writes `scm.order_events` and `pg_notify`s. The orchestrator process LISTENs and processes it. The LLM intake agent therefore never "calls" the rest of the pipeline – the **database trigger is the hand-off**.
* **Two agent shapes:**
  1. *LangGraph prebuilt ReAct agents* (`create_react_agent`) where the LLM picks tools: Intake, Inventory, Allocation (react mode), RFQ (agentic mode).
  2. *Hand-rolled LLM calls* via `platform/llm.py` (`generate_text`/`generate_json`) for narrow tasks: allocation "fast" mode, comms polish, change extraction, supplier-email extraction, Copilot loop.
* **A deterministic LangGraph `StateGraph`** (not LLM-driven) is the **Order Orchestrator** that sequences the specialist agents through a registry.
* **Safety layers around the LLM:** schema validation, allow-listed tools, tool-order guard, code-side verifiers (allocation, RFQ), numeric/date *grounding* checks on free text, circuit breaker, deterministic fallbacks, and human approval gates.

## 6. Discrepancies between docs and code (code is the truth)

| Doc / comment says | Code actually does |
|---|---|
| `migrations/001_init.sql` creates `orders` / `order_items` | The running code writes **`public.customer_orders` / `public.customer_order_items`** (a consolidated table that also holds the 901 dataset orders – `scripts/consolidate_order_tables.py`). The DDL of those tables is **not in `migrations/`**; it comes from the dataset loader. The `orders` table from 001 is unused by the agents. |
| `domo_llm.py` docstring: "strict JSON-RPC ReAct protocol" | It is a custom **JSON-in-text** protocol (`{"thought","action","action_input"}` / `{"thought","final_answer"}`), not JSON-RPC. |
| README: fast allocation uses "one or two AI calls" | Up to **three** (`allocation_fast.run_fast_allocation`: signals call, choose call, optional rationale-repair call). |
| `state_machine.py` summary text says "Pending downstream placeholder agents" | RFQ, Transport and Planning are real implementations; only the wording is stale. |
| Intake `config={"configurable":{"thread_id":…}}` suggests thread memory | No checkpointer is attached, so `thread_id` has no persistence effect. |
| Inventory prompt: agent "decides nothing yourself" | Accurate – the LLM is a sequencer; `ToolOrderGuard` + deterministic engine decide everything (see doc 02). |
| `.env.example` Ethereal mail; README mentions Gmail in progress text | Poller log messages say "Gmail INBOX" (`main.py:144`) while default `MAIL_SERVER_TYPE=ethereal` – cosmetic. |

## 7. Security notes about the repository itself
* A real `.env` exists in the folder. It is git-ignored (`.gitignore`) and **was not opened** during this analysis; only `.env.example` was read. No secret values appear in these documents.
* Commit history shows hard-coded DB passwords were removed from 30 scripts (`e3820b6`, `b2421ff`) – scripts now read `ADMIN_DATABASE_URL` from the environment.
