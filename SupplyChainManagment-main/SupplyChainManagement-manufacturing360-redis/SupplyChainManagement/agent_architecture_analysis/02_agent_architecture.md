# 02 – Agent Architecture

## 0. The honest summary

The project is a **multi-agent system with a supervisor/orchestrator**, but the "agents" fall into three very different categories. Learning to tell them apart is the main lesson of this codebase.

| Category | Who decides the next step? | Agents |
|---|---|---|
| **A. LLM-driven tool-calling agents** (LangGraph `create_react_agent`) | The LLM picks a tool each turn | Intake, Inventory (guarded), Allocation (react mode), RFQ (agentic mode) |
| **B. LLM used for narrow sub-tasks inside deterministic code** (`generate_text` / `generate_json`) | Code decides the steps; LLM fills one slot (extract / choose / polish) | Allocation *fast* mode, Communications polish, Order-change extraction, Supplier-email extraction, Copilot (small custom loop), Delivery-date explanation |
| **C. Deterministic "agents"** (no LLM at all) | Code | Order Orchestrator (LangGraph `StateGraph`), Transport, Planning, Quotes, Risk monitor, Simulation, Document agent, pre-router, date validator |

Patterns **actually implemented**: multi-agent, supervisor/orchestrator (`order_orchestrator` StateGraph + `AGENT_REGISTRY`), sequential execution (per-lot chain RFQ→Transport→Planning→Transport), conditional routing (`_route_after_inventory`, pre-router, classification), human-in-the-loop (approval gates – pervasive), parallel execution (allocation scan uses `ThreadPoolExecutor`, `allocation_parallel_workers`), event-driven hand-off via DB outbox. **Not implemented:** agent-to-agent free-form messaging, parent/child spawned sub-agents, LLM-driven delegation, long-term/vector memory, hierarchical planning by an LLM.

> All LLM agents share **one provider/model client**: `DomoChatModel` (`src/agent/domo_llm.py`) or `DomoTextProvider` (`src/platform/llm.py`) → Domo `text/generation`, temperature 0.0 (`config.py:53`), model = `DOMO_MODEL_ID` or Domo default.

---

## 1. Email Intake Agent  *(Category A, with deterministic pre-router + fallback)*

| Attribute | Detail |
|---|---|
| **Files** | `src/agent/graph.py` (`process_email_message` L505, `build_order_intake_agent` L88, `execute_deterministic_react_workflow` L126), `src/agent/prompts.py` (`SYSTEM_PROMPT`, v2.1.0), `src/agent/pre_router.py`, `src/agent/guardrails.py`, `src/agent/schemas.py` |
| **Why it exists** | Customers send POs/enquiries as free-text email + PDF/DOCX/CSV. Someone must classify and structure them into DB rows. |
| **Responsibilities** | Read email → read attachments → idempotency check → classify into `order | enquiry | not_order | needs_review` → extract fields/line items → call exactly one save tool → mark email processed → emit `DONE <outcome> <id>`. |
| **Input** | IMAP `uid` (string) from the poller. |
| **Output** | Row(s) in `public.processed_emails` + `public.customer_orders`/`customer_order_items` **or** `enquiries`, and a result dict `{status, outcome, order_id, extraction_source}`. |
| **Model** | `DomoChatModel` (Domo default or `DOMO_MODEL_ID`), temp 0, `LLM_TIMEOUT_SECONDS`=60, `LLM_MAX_RETRIES`=2. |
| **System prompt** | `SYSTEM_PROMPT` – 4-way routing rules; precedence ("PO number ⇒ order even if asking a question"); "when unsure choose ENQUIRY"; attachment rules (*must* call `extract_attachment_text`); `OrderPayload`/`EnquiryPayload` field lists; "CRITICAL: extract ALL line items"; **security section** (email is untrusted data, injection ⇒ `needs_review`); output discipline (`DONE …`). |
| **User prompt** | Built inline in `graph.py:538-550`: a 7-step script ("Step 1: call get_email … Step 7: DONE …") + optional few-shot block from `pre_route_email`. |
| **Tools (9, all via MCP stdio)** | `get_email`, `list_unread_emails`*, `mark_email_processed` (mail server); `extract_attachment_text` (document server); `is_email_already_processed`, `find_existing_order`, `find_open_enquiry`, `save_order`, `save_enquiry`, `record_non_order_email` (db server). *`list_unread_emails` is used by the poller directly, but is also exposed to the model because `get_tools()` returns every tool. |
| **Tables read** | `processed_emails`, `customer_orders`, `enquiries`, `scm.customers`/customer master (fuzzy match inside `enrich_order`), `scm.agent_feedback` (few-shot, via pre-router). |
| **Tables written** | `processed_emails`, `public.customer_orders`, `public.customer_order_items`, `enquiries` (+ `UPDATE enquiries … converted_to_order`). |
| **Talks to other agents** | Indirectly. The **pre-router** may divert the email to the Supplier agent or Order-change agent *before* the LLM runs. After `save_order`, a **DB trigger** enqueues `order_created` for the Orchestrator. |
| **Controlled by** | Poller (`main.poll_and_process_mailbox`), sequentially per email. The LLM controls its own tool order. |
| **Errors** | (1) any exception in the LLM path → **deterministic regex fallback** `execute_deterministic_react_workflow(is_fallback=True)` which forces `status='needs_review'`, confidence 0.70 (`graph.py:591-613`); (2) outer `except` records `classification='error'` in `processed_emails` and marks the mail processed (`graph.py:615-636`). |
| **Memory/state** | None persisted. `thread_id` is passed but no checkpointer exists. Module-level counters `_extraction_stats` (llm vs fallback). Cross-email "learning" is via few-shot corrections from `scm.agent_feedback`. |

### Pre-router (deterministic, runs *before* the LLM) – `src/agent/pre_router.py`
1. `get_email` → skip if already processed → skip if `detect_prompt_injection` (let the intake path quarantine it).
2. `find_supplier_by_sender(sender)` → if sender is a known supplier ⇒ `ingest_supplier_email` (Supplier agent) → record `supplier_update` → mark processed → **handled**.
3. `detect_change_intent(subject, body)` (regex) → if change/cancel + matching order ⇒ `create_change_request` (Order-change agent) → **handled**.
4. Else build few-shot block from past human corrections (`few_shot_examples("intake", …, k=3)`) and return it for the prompt.
5. **Fail-open:** any exception ⇒ log and continue normal intake.

### Server-side guardrails inside `save_order` (the LLM does **not** get the last word)
`db_server.save_order` (L137-360) re-validates with Pydantic `OrderPayload`, **recomputes** `confidence` and `status` with `calculate_order_confidence` (guardrails.py L94: deducts for missing prices/dates/qty, 1 % math mismatch, delivery before receipt…, `<0.75 ⇒ needs_review`), runs `enrich_order` (customer master fuzzy-match, credit/GSTIN checks, per-field confidence) and may force `needs_review`. It writes header + items in **one transaction** and links an open enquiry.

---

## 2. Inventory Agent  *(Category A, "LLM as sequencer" + deterministic engine)*

| Attribute | Detail |
|---|---|
| **Files** | `src/agent/inventory_agent.py` (`run_inventory_check` L314, `ToolOrderGuard` L51, `build_guarded_tools` L103, `run_deterministic_check` L212), `src/mcp_servers/inventory_server.py` (tool bodies), `src/engine/inventory_engine.py`, `src/engine/ladder.py`, `src/services/ladder_service.py`, `src/agent/prompts.py` (`INVENTORY_SYSTEM_PROMPT`) |
| **Why** | Decide, per order line, whether stock exists as finished goods (FG), raw material via BOM, or must be bought/produced; reserve free stock; log shortages. |
| **Input** | `InventoryCheckRequest` (order_id, source `intake|dataset`, plant, trigger, dry_run, no_llm, as_of). |
| **Output** | `InventoryResult` (per-item routes, **lots[]** each with source `S1_free_fg … S5_purchase`, status, `next_agents`, pending reallocation proposals). Persisted as `scm.inventory_check_runs.result`. |
| **Prompt** | `INVENTORY_SYSTEM_PROMPT`: fixed tool order; "never invent ids/quantities"; "all numbers come from tool outputs"; exceptions ⇒ call `get_inventory_result` and explain; order text is untrusted; final answer = one JSON `{"thought","final_answer"}` of ≤3 sentences. |
| **Tools (6)** | `load_order_lines` → `check_finished_goods` → `check_bom_availability` → `reserve_stock` → `record_shortfall` → `get_inventory_result`. Custom Python functions wrapped as `StructuredTool` **in-process** (they import the `inventory_server` functions directly; no MCP subprocess here). |
| **Tables read** | `public.customer_orders/_items`, `scm.products`, `product_aliases`, `bill_of_materials`, `bom_items`, `inventory_stock`, `finished_goods_stock`, `stock_reservations`, `fg_reservations`, `materials`, `plants`, `plant_assignment_rules`, purchase orders/ASNs (via views), `production_work_orders`, `customer_commercial_terms`. |
| **Tables written** | `inventory_check_plans`, `inventory_check_runs`, `stock_reservations`, `fg_reservations`, `shortage_alerts`, `shortage_impacts`, `replenishment_proposals`, `inventory_lots`, `allocation_proposals` (ladder L2/L4 preemption, `pending_approval`), `unmapped_product_queue`, `inventory_review_queue`. |
| **Controlled by** | Orchestrator (`registry._call_inventory_agent`). |
| **Errors** | Raises → `_record_error_run` writes an error run; orchestrator marks the run `failed`. No credentials / `--no-llm` / `no_llm` ⇒ `run_deterministic_check` (same six steps in plain Python, `mode='deterministic'`). |
| **State** | `ToolOrderGuard` (in-memory per run: current_step, plan_id, has_exception). Durable state = `plan_id` row in `scm.inventory_check_plans` (TTL `PLAN_TTL_MINUTES`). |

**Key insight – "tool-order guard".** `ToolOrderGuard.validate_and_advance` rejects an out-of-order tool call by *returning an error string to the LLM* (e.g. `"Tool order violation… Expected next tool is 'check_finished_goods'"`). So the LLM can only *choose*, never *skip*. After the loop the code **ignores the LLM's content** except for the explanation text and calls `get_inventory_result(plan_id, explanation)` itself (`inventory_agent.py:389-396`). The LLM adds a ≤3-sentence explanation – nothing else.

---

## 3. Scarce-Material Allocation Advisor  *(A or B depending on mode)*

| Attribute | Detail |
|---|---|
| **Files** | `src/agent/allocation_agent.py`, `allocation_fast.py`, `allocation_verifier.py`, `prompts_allocation.py`, `src/mcp_servers/allocation_server.py` (`AllocationToolSession`), `src/engine/conflict_detector.py`, `src/engine/allocation_cost.py` |
| **Why** | When ≥2 open orders need more of a material than the *movable pool*, someone must propose who gets what. |
| **Trigger** | `consumer._run_immediate_conflict_check`, `supplier_delay`/`stock_status_changed` events, hourly `allocation_conflict_scan_job`, `alloc-scan` CLI. |
| **Modes** | `ALLOCATION_AGENT_MODE`: **`fast`** (default), **`react`**, or deterministic (`no_llm` / no creds / LLM unavailable). |
| **Fast mode (B)** | `run_fast_allocation`: code gathers facts (`get_conflict`, `get_material_pool`, `get_commercial_terms`, `get_substitutes`, `get_order_notes`, `get_baselines`) → **LLM call 1** `SIGNALS_SYSTEM` reads free-text notes and returns risk signals (kept only if `evidence` is an **exact substring** of the note) → code builds up to 4 candidate options (MILP optimum, committable optimum, priority-first, EDD, FCFS), prices each exactly (`evaluate_allocation`) → **LLM call 2** `CHOOSE_SYSTEM` picks an option + writes rationale using only cited numbers → `submit_recommendation` runs the **8-constraint verifier** → on rationale-only errors **LLM call 3** `REPAIR_SYSTEM`, then a code-written fallback rationale. |
| **React mode (A)** | `create_react_agent` with 9 `StructuredTool`s (`get_conflict … submit_recommendation`), prompt `ALLOCATION_SYSTEM_PROMPT` v3.0.0, `recursion_limit=45`, ≤3 submits (2 repairs). 12-20 LLM calls, 4-9 min. |
| **Tools** | `get_conflict`, `get_material_pool`, `get_commercial_terms`, `get_substitutes`, `get_order_notes`, `get_baselines`, `evaluate_allocation`, `calculator` (safe Decimal), `submit_recommendation`. Implemented as methods on `AllocationToolSession` (also exposed as MCP tools in `allocation_server.py`, but the agents call the session in-process). |
| **Output** | `scm.allocation_proposals` row `pending_approval` (or `needs_information`) + `scm.inventory_review_queue` row on failure. |
| **Tables** | Reads: `allocation_conflicts`, orders/items, `inventory_stock`, `stock_reservations`, `customer_commercial_terms`, `approved_substitutes`, `order_notes`, `allocation_cost_params`, POs/ASNs. Writes: `allocation_conflicts`, `allocation_proposals`, `inventory_review_queue`. |
| **Errors** | `LLMUnavailableError` ⇒ deterministic solver run; other exceptions ⇒ enqueue review item and raise; verification failure ⇒ `failed_verification` + review queue. |
| **Human gate** | `services/allocation_approval.approve_proposal` – re-verifies on *live* stock in one transaction (`FOR UPDATE`), TTL, needs explicit confirmations for customer-approval substitutes; `AUTO_APPROVE_MAX_VALUE` must be 0. |

**Verifier (`allocation_verifier.verify_recommendation`)** enforces physical conservation, immovable-stock exclusion (hard reservations, started, blocked, QC-hold, other-plant), substitute ratios/caps/approvals, cost grounding (every number in the rationale must appear in a cited tool output), ref traceability (`[C1] [P1] [E1]…`), baseline gap, verbatim risk-signal evidence, and missing commercial data.

---

## 4. RFQ / Supplier-Selection Agent  *(A in `agentic` mode, C in `deterministic`)*

| Attribute | Detail |
|---|---|
| **Files** | `src/agents/rfq/agent.py` (`run_rfq_agent`), `candidates.py`, `lead_time_model.py`, `verifier.py`, `schemas.py`, `src/mcp_servers/rfq_server.py` (`RFQToolSession`) |
| **Why** | For each shortfall material in a lot, pick an approved, non-high-risk supplier (or split) considering cost, P80 lead time, reliability, risk. |
| **Tools (7)** | `get_shortfalls`, `get_supplier_candidates`, `get_supplier_history`, `get_past_quotes`, `get_open_po_signals`, `calculator`, `submit_recommendation`. |
| **Prompt** | `RFQ_SYSTEM_PROMPT`: untrusted data rule; mandatory call order; "NEVER invent dates, quantities, prices"; `reason_code` required for non-baseline picks; ≤2 repairs. |
| **Verifier** | `verify_rfq_submission` – allowed-number/date whitelist built from candidate records; rejects any number in the rationale not present in tool output. |
| **Tables** | Reads: `suppliers`, `supplier_materials`, `supplier_lead_time_stats`, `supplier_scorecards`, `supplier_risk_assessments`, `supplier_quotes`, POs, `supplier_delay_events`. Writes: `scm.rfq_recommendations` (idempotent on `request_id`). |
| **Errors** | **No silent fallback** (explicit design): missing creds in agentic mode ⇒ persisted `failed` row + `RuntimeError`; exhausted repairs ⇒ `needs_information` for planner. `RFQ_MODE=deterministic` / `no_llm` ⇒ `_deterministic_submission` (rank-1 candidate, on-time preference). |
| **Controlled by** | Orchestrator `_dispatch_runnable_lots` via `AGENT_REGISTRY["rfq"]`. |

---

## 5. Transport Agent  *(C – no LLM)*
`src/agents/transport/agent.py` + `stats_model.py`. `plan_transport(TransportRequest)` estimates transit P50/P80 from historical `shipments`/`proof_of_delivery`/`tracking_events` (hierarchical shrinkage, `MIN_SAMPLES`), picks carrier/mode, computes dispatch & delivery dates with the working-day calendar. Writes `scm.transport_plans` (`request_mode` `estimate|plan`). Reads `scm.transport_stats` (refreshed daily by `refresh_transport_stats`).

## 6. Production Planning  *(C – no LLM)*
`src/agents/planning/provider.py` – `get_planning_provider()` returns either the **dummy** capacity planner or `finite_capacity.py` (PuLP MILP over `scm.capacity_calendar`, `scm.product_routings`). Selected by `PLANNING_PROVIDER`. Writes `scm.planning_results`, `scm.planning_tentative_load` (`held`/`released`).

## 7. Order Orchestrator  *(C – the supervisor)*
See doc 03 §3 and doc 05 §6. A **LangGraph `StateGraph(OrchestrationState)`** (`src/orchestrator/state_machine.py:828-891`), three compiled variants (`_INITIAL_GRAPH`, `_RESUME_GRAPH`, `_RECHECK_GRAPH`). It owns workflow state, invokes sub-agents by name via `AGENT_REGISTRY`, records every call in `scm.agent_calls` (duration, tokens, cost, policy version), pauses at planner approval and resumes on `allocation_approved/rejected` events. The LLM is used in exactly one optional place here: a 1–2 sentence summary in `_build_plain_summary` (guarded, falls back to a template).

## 8. Delivery-Date Proposal builder  *(C + optional B)*
`src/orchestrator/date_proposal.py` + `validator.py`: merges lot results into `order_date_proposals`, validates **6 deterministic rules** (`validator.py`): (1) lot-qty conservation per item + required stage completeness, (2) every date ≥ `as_of` and chronological per lot, (3) cross-stage date/shortfall hand-off consistency, (4) dates fall on Mon–Sat working days (`CAL-STD`), (5) reallocated lots carry an approved `proposal_id` and donor audit, (6) lowest stage confidence, S5 ⇒ provisional flag, `meets_request`/`days_late`. `_safe_llm_explanation` asks the LLM for ≤6 sentences, then rejects it unless every date/number appears verbatim in the proposal JSON (grounding), else keeps the deterministic text. `AUTO_COMMIT_PROMISE` must stay false; confirmation is human (`confirm_order_date_proposal`, which never touches `customer_orders.promised_date`).

## 9. Communications Agent  *(B)*
`src/agents/communications/agent.py`, `templates.py`, `grounding.py`. Facts from DB (`load_order_facts`, `load_date_facts`) → deterministic `render(kind, facts)` template → optional `polish_with_llm` (`POLISH_SYSTEM`; JSON `{subject, body}`) → **`check_grounding`** (every date/number/reference must derive from facts, else template kept) → `scm.communication_drafts` (`generator` = `template|llm`, dedupe key). Sending requires human approval via API; `COMMS_AUTO_SEND` is blocked in production-like envs. Driven by `run_comms_cycle` (cursor over `scm.domain_events`: `order.received`, `date.confirmed`, `date.overridden`).

## 10. Order-Change Agent  *(C detector + B extractor)*
`order_changes/detector.py` (conservative regex: needs PO/order ref **and** change language; `NEW_ORDER_RE` to avoid stealing new POs) → `service.match_order` (order ref 0.98; PO + same sender domain 0.95; PO other domain 0.75; ambiguous 0.3) → `extract_changes` (LLM `EXTRACT_SYSTEM` with `_Extraction` schema, else deterministic fallback) → `assess_impact` (counts soft/hard reservations, holds, workflow state) → `scm.order_change_requests` `pending_review`. Applying is human-approved.

## 11. Supplier-Update Agent  *(B)*
`agents/suppliers/agent.py`: sender→supplier match (free-mail domains never count as identity) → `generate_json(SYSTEM, …, _SupplierUpdate)` (else regex fallback, conf 0.6 vs 0.85) → resolves PO line/material → `scm.supplier_updates` `pending_review`. Human "apply" calls `scm.fn_record_supplier_eta` (migration 051) which appends `supplier_delay_events`, whose trigger re-checks every material on that PO (→ `supplier_delay` event → Orchestrator). Also `draft_po_followups` (daily job).

## 12. Copilot  *(B – small hand-written ReAct loop)*
`agents/copilot/agent.py`: `MAX_STEPS=5`; each step `generate_json(SYSTEM, transcript, _Step)` where `_Step.action ∈ {call_tool, final_answer}`; **7 whitelisted read-only tools** (`get_order`, `explain_date`, `search_orders`, `orders_using_material`, `get_stock`, `get_alerts`, `pending_decisions`) – parameterised SQL, **no SQL generation, no writes**; tool output fenced as untrusted and truncated to 6000 chars; **answers with no tool evidence are refused**; citations extracted from returned ids; deterministic keyword router if the LLM is down. Logged to `scm.copilot_queries`.

## 13. Quotes, Risk monitor, Simulation, Documents  *(C)*
* **Quotes** (`agents/quotes/engine.py`, `service.py`): pure Decimal pricing, availability tier, P80 lead time → `scm.quotes` `draft` → human approve → comms draft. No LLM.
* **Risk monitor** (`agents/risk/monitor.py`, `rules.py`): snapshot → pure rules → upsert `scm.risk_alerts` (dedupe key, auto-resolve cleared) → delay drafts.
* **Simulation** (`agents/simulation/simulator.py`): read-only what-if (`supplier_delay`, `rush_order`, `demand_change`) → `scm.simulation_runs`.
* **Document Preparation** (`agents/documents/*`): facts from DB → checks → deterministic A4 PDF (ReportLab) → `scm.documents` versioned with SHA-256; **README states and code confirms: no AI**.

---

## 14. Who talks to whom (communication model)

There is **no direct agent→agent messaging**. Agents exchange information through four mechanisms:

1. **Database rows + triggers/outbox** (primary): `customer_orders` insert → trigger → `scm.order_events` → Orchestrator. `scm.domain_events` (written by triggers/`emit_event`) feeds the Comms drafter, risk scan, webhooks, SSE.
2. **Registry calls inside the Orchestrator**: `invoke_registered_agent("inventory"|"rfq"|"production_planning"|"transport", payload)` – plain Python function calls with Pydantic-validated dict payloads and dict results.
3. **Pre-router hand-off**: the Intake path calls Supplier / Order-change code in-process before the LLM runs.
4. **Human approval as a message bus**: pending proposals/drafts/change-requests are the "mailbox" between agents and people; their decision (API call) emits an event that resumes the flow (`allocation_approved` → `resume_orchestration_for_decision`).

## 15. Control hierarchy

```
Poller ──► Intake agent (LLM) ──► DB trigger ──► Orchestrator (supervisor, deterministic)
                                                   ├─► Inventory agent (LLM sequencer)
                                                   │      └─► ladder / allocation proposals ─► HUMAN ─► event ─► resume
                                                   ├─► [per lot] RFQ agent (LLM) ─► Transport(estimate) ─► Planning ─► Transport(plan)
                                                   └─► Date-proposal builder (+LLM paragraph) ─► HUMAN confirm
Workers ──► Comms drafter (LLM polish) · Risk monitor · Supplier follow-ups · Webhooks
API ──────► Copilot (LLM) · Simulation · Quotes · Documents · Approvals
```
