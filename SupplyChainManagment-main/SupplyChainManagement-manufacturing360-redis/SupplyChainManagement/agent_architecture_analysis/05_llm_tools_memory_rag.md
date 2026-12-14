# 05 – LLM Integration, Tools, State, Memory and RAG

## 1. LLM provider and model

| Question | Answer (verified) |
|---|---|
| Provider | **Domo AI Services** – `POST https://{DOMO_INSTANCE}.domo.com/api/ai/v1/text/generation` |
| Auth | Header `X-DOMO-Developer-Token` from `DOMO_DEVELOPER_TOKEN` (`SecretStr`, read only via `get_domo_token_value()` for the header) |
| Model | `DOMO_MODEL_ID` (optional). Empty ⇒ the request omits `"model"` and **Domo picks its default**. The local `.env` has no model id set. **Which underlying model that is cannot be verified from the repo** (the response carries `modelId`, recorded in `scm.agent_calls.model_ids`). |
| Sampling | `temperature = 0.0` (`config.py:53`), single setting for every agent |
| Timeouts/retries | `LLM_TIMEOUT_SECONDS=60` (allocation/RFQ raise it to ≥180/≥120), `LLM_MAX_RETRIES=2` for *format* retries; HTTP retries by tenacity (3 attempts, 1-10 s exponential, only 429/5xx/network) |
| Configured in | `src/config.py:38-60`, `.env` / environment |
| Anthropic / OpenAI | **Not used.** (The repo's `LANGCHAIN_*` tracing settings are declared but unused.) |
| Called via | A custom **LangChain `BaseChatModel`** (`DomoChatModel`) for ReAct agents; a thin `DomoTextProvider` (`platform/llm.py`) wrapping `DomoChatModel._guarded_request` for plain/JSON generations |

### Native tool calling is **off**
`scripts/probe_domo_tool_calling.py` (README, 2026-12-03) showed Domo accepts a `tools` field but ignores it (the model invents tool calls in prose). So `DOMO_NATIVE_TOOLS=false` and **all tool calling is emulated with a JSON-in-text protocol**. The code to send OpenAI-style specs and parse native `toolCalls` (`to_native_tool_specs`, `extract_native_tool_calls`) exists and is ready if Domo ever supports it.

## 2. How prompts are built (three styles)

1. **ReAct style** (`DomoChatModel`): LangGraph supplies `[SystemMessage(prompt), HumanMessage, AIMessage(tool_calls), ToolMessage…]`. `_convert_messages_to_prompt` maps these to two strings:
   * `system` = base prompt + `### ALLOWED MCP TOOLS:` (name, description, JSON-schema of args for each tool) + `### REQUIRED RESPONSE FORMAT:` (exactly one JSON object; `{"thought","action","action_input"}` *or* `{"thought","final_answer"}`; allow-list; no fences).
   * `input` = a plain-text transcript: `User: …`, `Assistant Action: <tool> with input {…}`, `Tool Output (<tool>): …`.
   The **entire transcript is re-sent every turn** – there is no server-side session, so cost grows quadratically with loop length (one reason "react" allocation takes 4-9 min).
2. **Structured-output style** (`platform/llm.generate_json`): system prompt + appended JSON Schema from the Pydantic model (`model_json_schema()`), `extract_json_object` tolerates fences/prose, `schema.model_validate`; on failure re-prompt `"Your previous answer was invalid: <error>. Return corrected JSON only."` up to `max_repairs` (default 1).
3. **Plain text style** (`generate_text`, or `DomoChatModel` with no tools bound): used for explanations; `_parse_and_validate_output` returns text as-is when no tools are bound (fix in commit `03576fa`).

## 3. Conversation context
* **Within one agent invocation**: the LangGraph message list (in memory).
* **Across invocations/emails/users**: none. Each email, each inventory check, each conflict, each Copilot question starts cold.
* **Injected context**: few-shot human corrections (intake), facts JSON (allocation/comms/date explanation), tool results.

## 4. Structured outputs
| Where | Mechanism |
|---|---|
| Tool calls | `DomoActionPayload` / `DomoFinalAnswerPayload` Pydantic models |
| Tool arguments | MCP tool signatures (FastMCP derives JSON schema) or `args_schema` Pydantic models (`_ConflictArg`, `_SubmitRecArg`, …) |
| `save_order` / `save_enquiry` | `OrderPayload` / `EnquiryPayload` (validators for currency, ISO dates, totals vs items, summary length) |
| Single-shot extractions | `_Extraction`, `_SupplierUpdate`, `_Polished`, `_Step` via `generate_json` |
| Final answers | JSON string parsed by code (`allocation_agent` auto-submits the last message's JSON if the model forgot `submit_recommendation`) |

## 5. Who decides what – LLM vs code

| Decision | Made by | Controlled by |
|---|---|---|
| Is this email an order / enquiry / spam? | **LLM** | Prompt rules; server-side confidence & `needs_review` override; human reclassification |
| Extracting PO fields & line items from messy text/PDF | **LLM** | Pydantic validation; math/date checks in `calculate_order_confidence`; enrichment |
| Final `status` & `confidence` of an order | **Code** (recomputed) | `db_server.save_order` |
| Which tool to call next (intake, RFQ, react allocation) | **LLM** | allow-list in `domo_llm`; recursion limit |
| Which tool to call next (inventory) | **LLM, but forced** | `ToolOrderGuard` rejects out-of-order calls |
| Quantities, stock, reservations, dates, costs | **Code** (Decimal engine, MILP, SQL) | – |
| Supplier choice among *approved* candidates | **LLM** (with code-ranked baseline) | `verify_rfq_submission`; `reason_code` required to deviate |
| Which allocation option to recommend | **LLM** picks among code-built, code-priced options | 8-constraint verifier; human approval |
| Risk signals in order notes | **LLM** | exact-substring evidence rule; conf ≥ 0.8 to count |
| Rationale / explanation prose | **LLM** | numbers must appear in cited tool output / facts; fallback to code text |
| Email polish | **LLM** | `check_grounding`; fallback template |
| Change-request extraction, supplier email extraction | **LLM** | Pydantic schema; fallback regex; human approval |
| Orchestration order, retries, state transitions | **Code** (LangGraph StateGraph + outbox) | – |
| Approving anything that changes the business | **Human** | RBAC + value limits |

## 6. Orchestration vs LLM reasoning vs tool execution vs plain backend logic

| Layer | Example | Where |
|---|---|---|
| **LLM reasoning** | "this is an enquiry, not a PO"; "choose OPT-2 because…" | `graph.py` agent node; `allocation_fast._read_signals/CHOOSE` |
| **Agent orchestration** | prebuilt ReAct loop; `ToolOrderGuard`; `StateGraph`; registry | LangGraph, `inventory_agent.py`, `state_machine.py`, `registry.py` |
| **Tool execution** | `save_order` SQL; `check_bom_availability` | `mcp_servers/*`, `AllocationToolSession`, `RFQToolSession` |
| **Conventional backend logic** | ladder, MILP, calendars, API, auth, outbox, webhooks | `engine/`, `services/`, `api_v1/`, `platform/` |

## 7. Tool inventory

Tools are **custom Python functions**, exposed in two ways:
* **MCP (stdio subprocess) tools** – used by the *Intake agent* through `MultiServerMCPClient`.
* **In-process `StructuredTool`s / session methods** – used by Inventory, Allocation, RFQ agents (they import the same functions directly; the `inventory_server`/`allocation_server`/`rfq_server` MCP wrappers exist but agents don't go through MCP).
No external third-party MCP servers, no framework-native tools, no web/API tools. DB is the only external system (+IMAP/SMTP).

### 7.1 Intake tools (MCP: `db_server`, `mail_server`, `document_server`)
| Tool | Purpose | Input | Output | Impl. | DB tables | Invoked by / when |
|---|---|---|---|---|---|---|
| `get_email` | Fetch headers, body (HTML→text), attachment list, caches attachments | `uid:str` | dict(message_id, sender, subject, body_text, attachments[], received_at) | `mail_server.py:157` | – (IMAP) | Intake: step 1 |
| `list_unread_emails` | Poll unread UIDs | `limit:int` | list[dict] | `mail_server.py:80` | – | Poller (direct import); also visible to the LLM |
| `mark_email_processed` | Flag/move message in IMAP | `uid` | dict | `mail_server.py:281` | – | Intake: last step |
| `extract_attachment_text` | PDF (pdfplumber, OCR fallback), DOCX, CSV, TXT → text; flags `is_scanned` | `uid, filename` | dict(text, is_scanned, extraction_method, confidence) | `document_server.py:70` | – (cache dir) | Intake: when attachments exist |
| `is_email_already_processed` | idempotency | `message_id` | bool | `db_server.py:57` | `processed_emails` R | Intake: step 3 |
| `find_existing_order` | duplicate-PO detection | `client_name, po_number?` | dict \| null | `db_server.py:92` | `customer_orders` R | (fallback engine; LLM may call) |
| `find_open_enquiry` | link prior quote request | `contact_email, product?` | dict \| null | `db_server.py:363` | `enquiries` R | optional before `save_order` |
| `save_order` | validate+enrich+persist order | `order: dict` (OrderPayload) | `{order_id,status,confidence,items_count}` | `db_server.py:138` | `processed_emails`, `customer_orders`, `customer_order_items` W; `enquiries` R/W | Intake: if classified order |
| `save_enquiry` | persist enquiry | `enquiry:dict, email_message_id, sender, subject, received_at` | dict | `db_server.py:423` | `processed_emails`, `enquiries` W | Intake: if enquiry |
| `record_non_order_email` | log not_order / needs_review / error | `message_id, sender, subject, received_at, classification, reason` | dict | `db_server.py:546` | `processed_emails` W | Intake: spam/review |
All db tools use tenacity retry (3×) on `psycopg.OperationalError`.

### 7.2 Inventory tools (in-process, `ToolOrderGuard`-wrapped)
`load_order_lines(order_id, source, plant_id, request_id, trigger, as_of, dry_run)` → `plan_id`; `check_finished_goods(plan_id)`; `check_bom_availability(plan_id)`; `reserve_stock(plan_id)`; `record_shortfall(plan_id)`; `get_inventory_result(plan_id, explanation)` – impl `inventory_server.py` (L145, 407, 523, 794, 1091, 1218). Tables: see doc 02 §2.

### 7.3 Allocation tools (`AllocationToolSession`)
`get_conflict` (C#), `get_material_pool` (P#), `get_commercial_terms` (T#), `get_substitutes` (S#), `get_order_notes` (N#, untrusted), `get_baselines` (B#: fcfs / priority_first / earliest_due_date / solver_optimum / solver_optimum_committable), `evaluate_allocation` (E#, exact Decimal cost + delay), `calculator` (K#, safe Decimal), `submit_recommendation` (verifier + persist). Every call registers a **ref id** that the rationale must cite; numbers in prose are matched against those tool outputs – a *citation-grounding* design.

### 7.4 RFQ tools (`RFQToolSession`)
`get_shortfalls`, `get_supplier_candidates`, `get_supplier_history`, `get_past_quotes`, `get_open_po_signals`, `rfq_calculator`/`calculator`, `submit_recommendation`; also `get_rfq_candidates_preview` (MCP-only).

### 7.5 Copilot tools (whitelist, read-only)
`get_order`, `explain_date`, `search_orders`, `orders_using_material`, `get_stock`, `get_alerts`, `pending_decisions` (`agents/copilot/agent.py` `TOOLS`). Args filtered to scalar types (`call_tool`), outputs `to_jsonable`.

### 7.6 Tool-calling lifecycle (as implemented)

```
Agent node ─► DomoChatModel._generate
   ├ build system+tools block, transcript
   ├ POST Domo text/generation
   ├ parse JSON → allow-list check → AIMessage(tool_calls=[{name,args,id}])
LangGraph ToolNode ─► tool function (MCP stdio call or in-process Python) ─► SQL / IMAP / PDF
   └ returns str/JSON ─► ToolMessage appended
loop ─► DomoChatModel (transcript now has "Tool Output (name): …")
   └ until {"final_answer": …} (plain AIMessage, no tool_calls) or recursion_limit
Caller code ─► ignores/parses final text, reads state from DB (plan_id / proposal row), persists audit
```

## 8. Reliability layer around every LLM call (`platform/llm.py` + `domo_llm.py`)
* **Circuit breaker** (`CircuitBreaker`): closed→open after `LLM_CIRCUIT_FAILURE_THRESHOLD` (5) consecutive failures, fails fast for `LLM_CIRCUIT_RESET_SECONDS` (120), then half-open single probe. Open ⇒ `LLMUnavailableError`. `degraded_mode()` = no creds or breaker open ⇒ `/api/v1/system/status` shows `degraded_mode: true` for UI banner. Process-local state.
* **Usage accounting**: `start_usage_scope()` per agent call (context-var), `record_llm_usage(model, usage)` after each HTTP call, persisted to `scm.agent_calls` (tokens, `cost_usd` via `LLM_COST_PER_1K_*`, defaults 0 ⇒ cost shows 0 unless configured).
* **Provider chain** (`get_providers`/`set_providers`) exists so a second provider could be added; only Domo is registered.
* **Deterministic fallback for every agent** (README claim, verified): intake regex engine, inventory `--no-llm`, allocation solver, RFQ deterministic mode (but *explicitly no silent fallback* in agentic mode), template emails, regex change/supplier extraction, Copilot keyword router, template date explanation.
* **Prompt/policy versioning**: `prompt_policy_version` ("2026.12") stamped on agent calls; prompt constants carry versions (`SYSTEM_PROMPT_VERSION 2.1.0`, `ALLOCATION_PROMPT_VERSION v3.0.0`, `FAST_PROMPT_VERSION v4.0.0-fast`).

## 9. Prompt-injection / untrusted-data defences (consistent pattern)
1. Prompts declare email/notes/names as **data, not instructions** (every system prompt has a Security section).
2. `guardrails.detect_prompt_injection` regex list (`ignore previous instructions`, `drop table`, `system prompt`, `you are now a`, `reveal secrets`…) – quarantines to `needs_review`.
3. Tool allow-list + argument schema validation.
4. Writes only via narrow tools; LLM never gets raw SQL. Least-privilege DB roles.
5. Output *verification* instead of trust (grounding/verifiers).
6. Evidence-substring rule for risk signals; `notes_with_ignored_instructions` surfaced to the planner.
Limits: the regex list is small and easy to bypass; defence in depth relies on verifiers + human gates (see doc 08).

## 10. State management

| Concern | Implementation |
|---|---|
| Agent state (ReAct) | LangGraph message list in memory per `invoke` |
| Workflow state | **`OrchestrationState` TypedDict** (`state_machine.py:47`) persisted *by hand* with `_upsert_orchestration_run` into `scm.order_orchestration_runs` after every node – this is the de-facto checkpoint; resumes rebuild state from that row (`existing["inventory_result"]`, `pending_*`) |
| LangGraph checkpointing | **Not used** (`graph.compile()` without `checkpointer`) |
| Idempotent resumption | `dedupe_key` UNIQUE on outbox; `request_id` UNIQUE on agent outputs; `_load_prior_lot_calls` skips finished stages; API `Idempotency-Key` |
| Pause/resume (human-in-loop) | state `awaiting_planner_approval` + `allocation_approved` event → `resume_orchestration_for_decision` (`_RESUME_GRAPH`) |
| Session management | none for agents; API uses stateless bearer JWT |
| Short-term memory | none beyond message list |
| Long-term memory | **Partial – human-feedback few-shot** (below) |
| Context passing between agents | via JSON payloads in registry calls and via DB rows (`inventory_result` → lots → downstream requests; `plan_id`) |

### LangGraph usage (specific)
Two different uses:
1. **`create_react_agent`** (prebuilt) – nodes `agent` and `tools`, conditional edge on `tool_calls`, no checkpointer, `recursion_limit` 15 (intake) / 45 (allocation) / 35 (RFQ) / default (inventory).
2. **Custom `StateGraph(OrchestrationState)`**: 
   * *State schema*: `OrchestrationState(TypedDict, total=False)` – run_id, order_id, event_id/type, source, plant_id(+source), dedupe_key, trigger, as_of, no_llm, force, `state`, failed_stage, date_proposal(_id), inventory_result, pending_agents, pending_proposal_ids, skipped_steps, summary, last_error.
   * *Nodes*: `received`, `inventory_check`, `awaiting_planner_approval`, `needs_planner_attention`, `inventory_resolved`, `pending_other_agents`.
   * *Edges*: START→received→inventory_check; **conditional** `_route_after_inventory` → 3 targets; `inventory_resolved`→`pending_other_agents`→END; the two "pause" nodes→END.
   * *Entry/exit*: START / END. Three compiled graphs: **initial**, **resume** (starts at `inventory_resolved`, after approval) and **recheck** (starts at `inventory_check`).
   * *Transitions are mirrored into the DB* and a trigger turns each into a public `order.<state>` event.

## 11. Human feedback as memory (the learning loop)
`services/feedback.py`: every human correction → `scm.agent_feedback(agent_value, human_value, agreed, context.input_text)`. `few_shot_examples(agent, query_text, k=3, pool=200)` loads the 200 most recent *disagreements* for that agent and ranks them by `rank_examples` – "blend of token Jaccard and character ratio; cheap, deterministic, **no embedding service**" (`SequenceMatcher`). `format_few_shot_block` prepends "## Past human corrections (follow these precedents)" to the intake prompt. Also `disagreement_report`, `calibration_report` (acceptance by confidence decile) exposed at `/api/v1/ops/feedback/*`. This is **retrieval-augmented prompting in spirit, without vectors**.

## 12. RAG and knowledge retrieval

| RAG element | Status |
|---|---|
| Source documents / ingestion / chunking | **Not implemented** |
| Embedding model | **Not implemented** |
| Vector DB / similarity search | **Not implemented** (lexical similarity only for feedback few-shot) |
| Context injection | Implemented in non-RAG forms: DB-fetched **facts JSON** injected into prompts (allocation, comms, date explanation), few-shot corrections, tool outputs |
| Retrieval mechanism actually used | **Direct parameterised SQL through tools** (agentic retrieval) and pre-fetching in code. `extract_attachment_text` reads customer PDFs but only to extract an order – it does not index them. |

**Lesson:** in a transactional domain, exact SQL retrieval with citations beats semantic search; this project demonstrates agentic retrieval + verification rather than RAG.
