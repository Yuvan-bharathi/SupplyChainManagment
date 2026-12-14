# 09 – Glossary and Learning Guide

Each concept: **simple idea → where it lives in this project → what to study/copy**.

## A. Agent-engineering concepts

| Concept | Simple explanation | In this project |
|---|---|---|
| **Agent** | A program where an LLM chooses actions (tools) in a loop to reach a goal | Intake, Inventory, RFQ, Allocation(react): `create_react_agent` |
| **Workflow / "agentic" code** | Code decides the steps, LLM fills a slot | Allocation *fast* mode, Comms polish, Supplier extractor, Copilot |
| **ReAct** | *Reason → Act (call tool) → Observe → repeat* until a final answer | The `{"thought","action","action_input"}` protocol in `domo_llm.py`; LangGraph prebuilt loop |
| **Tool / function calling** | LLM emits a structured request ("call `save_order` with these args"); your code runs it and feeds back the result | MCP tools; `StructuredTool`; **emulated in text** because Domo lacks native tools |
| **Allow-list** | Only named tools may run | `_parse_and_validate_output` rejects unknown tool names |
| **MCP (Model Context Protocol)** | A standard way to expose tools to agents (server process + client) | `FastMCP("db-mcp")` servers; `MultiServerMCPClient` over stdio |
| **Supervisor / orchestrator** | A controller that decides which agent runs when and holds workflow state | `state_machine.py` StateGraph + `registry.py` |
| **LangGraph StateGraph** | A graph of Python functions (nodes) over a shared typed state with (conditional) edges | `OrchestrationState`, `_build_initial_graph()` |
| **create_react_agent** | LangGraph's ready-made two-node (agent/tools) loop | graph.py, inventory_agent.py, allocation_agent.py, rfq/agent.py |
| **Checkpointer** | LangGraph feature that saves graph state so it can resume | **Not used**; state saved manually to Postgres |
| **Conditional edge / routing** | Choose next node from state | `_route_after_inventory`; also email classification, pre-router |
| **Human-in-the-loop (HITL)** | Agent proposes, human approves; flow pauses then resumes | `awaiting_planner_approval`, `approve_proposal`, drafts, date confirm |
| **Guardrails** | Rules that constrain/validate LLM behaviour | `guardrails.py`, `ToolOrderGuard`, verifiers, grounding checks |
| **Grounding** | Forcing text to contain only facts that came from tools/DB | `check_grounding` (emails), `_safe_llm_explanation` (dates), rationale-number checks (allocation/RFQ) |
| **Verifier ("LLM proposes, code disposes")** | Deterministic checker validates LLM output before it is saved | `allocation_verifier`, `rfq/verifier`, server-side `calculate_order_confidence` |
| **Prompt injection** | Untrusted text (an email) tries to give the model instructions | regex detector + "untrusted data" prompt sections + narrow tools |
| **Structured output** | Making the LLM return JSON that matches a schema | `generate_json(system, prompt, PydanticModel, max_repairs)` |
| **Repair loop** | Show the model its validation error and ask again | `generate_json`, `submit_recommendation` (≤2 repairs), `DomoChatModel._generate` |
| **Deterministic fallback / graceful degradation** | When the LLM is down, use rules so the system keeps working | regex intake, `--no-llm`, template emails, solver allocation |
| **Circuit breaker** | After repeated failures, stop calling a dependency for a while | `CircuitBreaker` in `platform/llm.py` |
| **Idempotency** | Doing the same thing twice has the same effect as once | `dedupe_key`, `request_id UNIQUE`, `Idempotency-Key`, `ON CONFLICT` |
| **Outbox pattern** | Write the event in the same DB transaction as the data, process it asynchronously | `scm.order_events` + triggers + consumer |
| **LISTEN/NOTIFY** | Postgres push notification used as a wake-up signal | consumer `LISTEN order_events` |
| **Lease / claim** | A worker "borrows" an event for N seconds; if it dies the event is retried | `ORCH_CLAIM_LEASE_SECONDS` |
| **Dead-letter** | Where permanently failing messages go for humans | `/ops/dead-letter` |
| **Few-shot learning from feedback** | Put past human corrections into the prompt | `few_shot_examples` → intake prompt |
| **RAG** | Retrieve documents by semantic search and put them in the prompt | **Not used here** (direct SQL retrieval instead) |
| **Evals / golden set** | Fixed test cases that score agent behaviour; gate CI on them | `evals/golden/*.jsonl`, `run_agent_evals.py` |
| **Token / cost accounting** | Record tokens per call to compute spend | `record_llm_usage` → `scm.agent_calls` |
| **Policy/prompt version stamping** | Know which prompt produced a decision | `prompt_policy_version`, `*_PROMPT_VERSION` |
| **Least privilege** | Give each component only the DB rights it needs | `order_intake_service`, `inventory_agent_service` roles |

## B. Supply-chain terms used in the code

| Term | Meaning |
|---|---|
| **PO** | Purchase order – customer's PO to us (intake) or our PO to a supplier (documents) |
| **SO-E00081** | Internal sales-order id for an email-originated order |
| **FG / RM** | Finished goods / raw material |
| **BOM** | Bill of materials: materials needed per product unit (with scrap factor) |
| **Soft vs hard reservation** | Soft = held but movable (can be re-allocated with approval); hard = locked/started |
| **Movable pool** | Free stock + soft reservations held by competing orders |
| **Allocation ladder L1-L5 / lot sources S1-S5** | free FG → FG reallocation → free RM → RM reallocation → purchase |
| **Lot** | A slice of an order line fulfilled from one source |
| **Conflict** | ≥2 open orders need more of a material than the movable pool |
| **Substitute** | Approved alternative material (ratio, max %, may need customer approval) |
| **Line stop / penalty / tier** | Commercial risk terms feeding the cost model |
| **MILP** | Mixed-integer linear program (PuLP) – used to find the minimum-cost allocation |
| **RFQ** | Request for quotation to suppliers; here: supplier selection |
| **MOQ / order multiple** | Supplier minimum order / pack size |
| **Landed cost** | price × FX + freight + duty |
| **P50 / P80** | Median / 80th-percentile duration (P80 = conservative promise) |
| **ASN / GRN / POD / LR** | Advance ship notice / goods receipt note / proof of delivery / lorry receipt |
| **GSTIN / HSN** | Indian tax id / product tax code |
| **Plant P01/P02** | Chennai / Noida |
| **Working days Mon-Sat (`CAL-STD`)** | Calendar used for date arithmetic |

## C. How to read this codebase (suggested path)

1. `src/agent/domo_llm.py` – how an LLM without function calling becomes a tool-using agent.
2. `src/agent/graph.py` + `prompts.py` – a full ReAct agent with MCP tools and a fallback.
3. `src/mcp_servers/db_server.py::save_order` – where LLM output meets validation.
4. `src/agent/inventory_agent.py` – "LLM as sequencer" with `ToolOrderGuard`.
5. `src/agent/allocation_fast.py` + `allocation_verifier.py` – the best example of the **propose → verify → human approve** pattern and why they dropped the pure ReAct loop (README: 4-9 min vs ~20 s).
6. `src/orchestrator/state_machine.py` + `consumer.py` – supervisor graph + outbox.
7. `src/agents/communications/` – grounded text generation.
8. `src/agents/copilot/agent.py` – the smallest hand-written agent loop (~100 lines) – good to rebuild yourself.
9. `src/platform/llm.py` – production wrappers.

## D. Design principles you can reuse (distilled from this project)

1. **LLM for language, code for facts.** Every number, date, quantity, price is computed or fetched by code; the LLM chooses/explains.
2. **Constrain the action space** – small tool sets, ordered or allow-listed, args validated.
3. **Verify before persisting** – verifier functions that re-derive and reject; fail to a human queue (`inventory_review_queue`, `needs_information`).
4. **Always have a deterministic path** – and be explicit where you *don't* (RFQ agentic).
5. **Humans own commitments** – model recommends; API + RBAC + value limits decide.
6. **Event-driven hand-offs** – database triggers/outbox decouple agents; make everything idempotent.
7. **Persist everything an auditor asks for** – inputs, outputs, tokens, model id, prompt version, who decided.
8. **Fewer LLM calls** – move fixed steps into code (fast allocation: 12-20 calls → 2-3).
9. **Treat all external text as hostile** – prompts, regex, tools, verifiers, least-privilege DB.
10. **Measure** – golden sets and eval scripts; turn each production error into a test case.

## E. Common pitfalls visible in the code (learning moments)
* Re-sending the whole transcript each ReAct turn makes loops slow/expensive.
* Asking an LLM to write big JSON structures is slow (~100 tok/s) – let code build them (`allocation_fast`).
* Domo returning `"final_answer"` as an object required special-casing (`DomoFinalAnswerPayload.model_validate`).
* Demanding JSON for plain-text calls made every explanation fail (commit `03576fa`).
* dict_row vs tuple row bugs (`KeyError: 0`) when mixing cursors (`1413737`, `bc40c2e`).
* Shared dataset tables vs migrations drift (`customer_orders` DDL not versioned).
* Tests that wipe tables must be gated (`ALLOW_DESTRUCTIVE_TESTS`).

## F. Exercises to learn by doing (no changes to this repo required)
1. Rebuild the Copilot loop with a different tool (e.g. `get_supplier`), keep the "no evidence → refuse" rule.
2. Write a tiny verifier that checks every number in an LLM sentence exists in a JSON of facts (see `grounding.py`).
3. Trace one event: insert a dummy row in a scratch DB and watch `order_events` → consumer logs (`python -m src.main stream-order`).
4. Draw the prompt the model really sees for one intake turn by calling `DomoChatModel._convert_messages_to_prompt` with sample messages (see `tests/test_domo_llm.py`).
5. Add a new golden case to `evals/golden/change_detection.jsonl` and run `scripts/run_agent_evals.py`.
