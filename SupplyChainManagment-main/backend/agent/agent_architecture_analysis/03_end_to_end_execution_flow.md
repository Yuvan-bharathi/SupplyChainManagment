# 03 – End-to-End Execution Flow

Six distinct workflows exist. **Workflow 1 is the main one** (email → delivery-date proposal → customer draft). The others branch off it or run independently.

Legend: 🧠 = LLM decision · ⚙️ = deterministic code · 🔧 = tool execution · 👤 = human gate · 🗄️ = DB write

---

## Workflow 1 – Customer email → order → delivery-date proposal → customer draft

### Stage A – Mail intake (Poller process)

| # | What happens | File · function |
|---|---|---|
| A1 | APScheduler fires every `POLL_INTERVAL_SECONDS` (default 60), `max_instances=1`. ⚙️ | `src/main.py` `main()` → `_scheduler.add_job(poll_and_process_mailbox, "interval", …)` (L763) |
| A2 | `list_unread_emails(limit=25)` is called **directly** (Python import, not via the LLM) over IMAP. ⚙️🔧 | `src/main.py:137` → `src/mcp_servers/mail_server.py:80` |
| A3 | For each unread email, sequentially: `await process_email_message(uid)`. Exceptions are caught per email so one bad mail never stops the loop. ⚙️ | `main.py:160-228` |
| A4 | A `correlation_id` (`email_<uid>_<rand>`) is set in a context-var for log tracing. ⚙️ | `graph.py:512` |
| A5 | `MultiServerMCPClient.get_tools()` – spawns/loads the three stdio MCP servers (`db_server`, `mail_server`, `document_server`) as `python -m src.mcp_servers.<x>` and returns LangChain tools; builds `tools_map`. ⚙️ | `graph.py:47-69`, `515-517` |

### Stage B – Pre-routing (deterministic, before any LLM call)
| # | What | File |
|---|---|---|
| B1 | `pre_route_email(uid, tools_map)`: `get_email` → idempotency → injection check. ⚙️🔧 | `src/agent/pre_router.py:43` |
| B2 | Sender is a known supplier? → `ingest_supplier_email` (**Workflow 3**), mark processed, **return handled**. | `pre_router.py:57-65` |
| B3 | Regex says "amend/cancel PO-123"? and order matches → `create_change_request` (**Workflow 3**), **return handled**. | `pre_router.py:67-78` |
| B4 | Otherwise fetch ≤3 similar past human corrections (`few_shot_examples`) and format as a prompt block. ⚙️🗄️(read) | `pre_router.py:80-83` |

### Stage C – The LLM ReAct loop (intake agent)

| # | What | File · function |
|---|---|---|
| C1 | `build_order_intake_agent()` → `create_react_agent(model=DomoChatModel, tools=<9 MCP tools>, prompt=SYSTEM_PROMPT)`. If Domo creds are missing it returns `None` → fallback. ⚙️ | `graph.py:88-105` |
| C2 | The user message is a scripted 7-step prompt + few-shot block. `agent.ainvoke({"messages":[HumanMessage]}, config={"recursion_limit": 15, "configurable":{"thread_id": …}})`. ⚙️ | `graph.py:538-556` |
| C3 | LangGraph's prebuilt loop: **agent node** calls the chat model; if the AIMessage has `tool_calls`, the **tools node** executes them and appends `ToolMessage`s; loop until no tool call or recursion limit. ⚙️ | `langgraph.prebuilt` |
| C4 | Inside the agent node, `DomoChatModel._generate` runs (see §Detailed LLM call below). 🧠 | `domo_llm.py:497` |
| C5 | Typical tool sequence the LLM chooses: 🧠→🔧 `get_email(uid)` → `extract_attachment_text(uid, filename)` per PDF/DOCX/CSV → `is_email_already_processed(message_id)` → *(classification is pure LLM reasoning)* → `save_order(order={…})` **or** `save_enquiry(…)` **or** `record_non_order_email(…)` → `mark_email_processed(uid)` → final text `DONE order SO-E00123`. | prompts.py SYSTEM_PROMPT; tools in `mcp_servers/` |
| C6 | **`save_order` is where the LLM's output meets deterministic code**: Pydantic validate → recompute confidence/status → `enrich_order` (customer fuzzy-match ≥0.86, credit/GSTIN, field confidence) → single transaction: insert `processed_emails`, `public.customer_orders` (`ON CONFLICT (email_message_id) DO UPDATE`), `customer_order_items`, convert matching open enquiry. 🗄️ | `db_server.py:137-360` |
| C7 | Result parsing: the code scans all messages for a JSON containing `order_id` and for `DONE <outcome>`, builds `{"status":"completed","outcome":…,"order_id":"SO-E000nn","extraction_source":"llm"}`. ⚙️ | `graph.py:558-590` |
| C8 | **On any exception**: warn + deterministic regex engine `execute_deterministic_react_workflow(is_fallback=True)` – same tools called by code in a fixed 9-step order, status forced to `needs_review`. If *that* fails → record `classification='error'`. | `graph.py:591-636` |

> **Detailed LLM call (one loop iteration)** — `DomoChatModel._generate` (`domo_llm.py:497-540`)
> 1. `_convert_messages_to_prompt` flattens LangChain messages into **`system`** (prompt + injected tool catalogue + JSON-format rules, L232-262) and a text **`input` transcript** (`User:`, `Assistant Action: tool with input {…}`, `Tool Output (name): …`).
> 2. `_guarded_request` → circuit-breaker `before_call()` → `_execute_domo_request` (tenacity: 3 attempts, exp. backoff, retry only 429/5xx/network; 401/403 fail fast) → `POST /api/ai/v1/text/generation` with `{"input","system","modelConfiguration":{"temperature":0.0}[,"model"]}` and header `X-DOMO-Developer-Token`.
> 3. `record_llm_usage` stores token usage in a context-var scope.
> 4. `res["output"]` text → `_parse_and_validate_output`: extract first balanced JSON object → if `"action"` ⇒ validate `DomoActionPayload`, **check the tool name is in the bound allow-list**, return `AIMessage(tool_calls=[…])`; if `"final_answer"` ⇒ plain `AIMessage`.
> 5. On `ValueError` (bad JSON / disallowed tool) → append `"System Error: …Please output ONLY valid JSON"` to the transcript and retry (up to `LLM_MAX_RETRIES`).
> This is how a model **without native function-calling** (Domo ignores the `tools` field – README "LLM tool calling (Domo)") is turned into a tool-calling agent.

### Stage D – Database trigger = hand-off (no code calls the orchestrator)

| # | What | Where |
|---|---|---|
| D1 | `AFTER INSERT` on `public.customer_orders`: if `email_message_id IS NOT NULL AND status='extracted'` → `scm.fn_enqueue_order_event('order_created', 'SO-Exxxxx', 'intake', NULL, plant, 'order_created:SO-Exxxxx')`. Dedupe via `UNIQUE(dedupe_key)`; then `pg_notify('inventory_events', id)`. 🗄️ | `migrations/030_event_outbox.sql` (`fn_trg_customer_orders_insert`) |
| D2 | `needs_review` orders do **not** fire; when a human approves (`status` → approved/extracted) the UPDATE trigger enqueues `order_approved`. | `030…fn_trg_customer_orders_update`; `api_v1/intake.py` `…/approve` |
| D3 | Separately, trigger `trg_orch_run_domain_event` on `scm.order_orchestration_runs` publishes `order.<state>` into `scm.domain_events` on every state change (INSERT with `state='received'` ⇒ `order.received`). That event – emitted when the **orchestrator** creates the run, not at intake – later drives the acknowledgement draft. | `050_agent_platform.sql` (`fn_trg_orch_run_domain_event`) |

### Stage E – Orchestrator process consumes the outbox

| # | What | File · function |
|---|---|---|
| E1 | `python -m src.main orchestrate` → `run_orchestrator_loop`: opens a dedicated connection, `LISTEN order_events; LISTEN inventory_events;`, loops: heartbeat every 10 s; poll every `ORCH_POLL_SECONDS`; wake on NOTIFY. ⚙️ | `consumer.py:750-819` |
| E2 | `_maybe_collect_batch_window` waits up to `BATCH_WINDOW_SECONDS` (10 s) so simultaneous same-plant `order_created` events are processed together (conflict detection sees them as one conflict). | `consumer.py:706`, `orchestrator/batching.py` |
| E3 | `drain_once` → `claim_next_event` (status `pending`→`processing`, lease `ORCH_CLAIM_LEASE_SECONDS`=900 so a dead worker's event is retried) → `process_claimed_event`. On failure `handle_event_failure` (≤`ORCH_MAX_ATTEMPTS`=5, then `failed` → dead-letter API). | `consumer.py:482-592, 652` |
| E4 | `process_claimed_event` (L222) for `order_created|approved|amended|donor_reallocated|date_proposal_rejected`: resolve plant, then `run_orchestration_for_event(event, no_llm)`. | `consumer.py:222-290` |

### Stage F – The Orchestrator StateGraph (supervisor)

`run_orchestration_for_event` (`state_machine.py:894`) builds `OrchestrationState` and runs `_INITIAL_GRAPH.invoke(initial)`:

```
START → received → inventory_check ──(_route_after_inventory)──┬─► needs_planner_attention → END
                                                                ├─► awaiting_planner_approval → END   (PAUSE)
                                                                └─► inventory_resolved → pending_other_agents → END
```

| Node | Does | Writes |
|---|---|---|
| `received` (L344) | resolve plant via `resolve_plant` (request → rules → default); `_upsert_orchestration_run` | `scm.order_orchestration_runs` |
| `inventory_check` (L361) | `invoke_registered_agent("inventory", {...})` → `run_inventory_check` (**Workflow 1 · Stage G**); `_record_agent_call` with duration/tokens | `scm.agent_calls` |
| `_route_after_inventory` (L419) | **conditional edge**: any `UNMAPPED` product ⇒ `needs_planner_attention`; any pending allocation proposal or route `allocated_pending_approval` ⇒ `awaiting_planner_approval`; else `inventory_resolved` | – |
| `needs_planner_attention` | pause; summary tells ops to map the product (`map-product` CLI / `/intake/unmapped-products/map`) | run row |
| `awaiting_planner_approval` (L711) | pause; **but still dispatches the lots that are not waiting** (`_dispatch_runnable_lots`) | run row |
| `inventory_resolved` (L724) | derive `pending_agents` from `lots[].next_agents` | run row |
| `pending_other_agents` (L733) | `_dispatch_runnable_lots` → build + persist **date proposal** → set state `ready_for_review | provisional | needs_planner_attention` | `order_date_proposals`, run row |

### Stage G – Inventory agent (LLM sequencer) – called from node `inventory_check`

| # | What | File |
|---|---|---|
| G1 | `registry._call_inventory_agent` validates `InventoryCheckRequest`, calls `run_inventory_check(req, no_llm, force)`; before that `start_usage_scope()` opens token accounting. | `orchestrator/registry.py` |
| G2 | `preflight_order_eligibility` – order status gate (only `INTAKE_ELIGIBLE_STATUSES`). | `inventory_agent.py:329` |
| G3 | No Domo creds or `no_llm` → `run_deterministic_check` (6 tool functions called directly). | `inventory_agent.py:337-340` |
| G4 | Else: `ToolOrderGuard` + `build_guarded_tools` → `create_react_agent(llm, tools, INVENTORY_SYSTEM_PROMPT)` → `agent.invoke(user_prompt)`. 🧠 chooses tool each turn; guard rejects order violations. | `inventory_agent.py:343-373` |
| G5 | `load_order_lines(…, enable_ladder=True)`: reads `public.customer_orders/_items`, maps each line to a catalogue `product_id` (SKU → alias → exact normalised name; **no fuzzy**), runs the **5-step allocation ladder** (L1 free FG → L2 FG reallocation → L3 free RM → L4 RM reallocation → L5 purchase) in `engine/ladder.py` + `services/ladder_service.py`, writes `inventory_check_plans`. L2/L4 preemptions become `allocation_proposals` in `pending_approval`. | `inventory_server.py:145…` |
| G6 | `check_finished_goods` → `check_bom_availability` → `reserve_stock` (soft reservations in `fg_reservations`/`stock_reservations`) → `record_shortfall` (`shortage_alerts`, `replenishment_proposals`) → `get_inventory_result`. | `inventory_server.py` |
| G7 | The code (not the LLM) calls `get_inventory_result(plan_id, explanation)` with the LLM's explanation, sets `mode='agent'`, validates `InventoryResult`. | `inventory_agent.py:388-396` |
| G8 | Back in node: `_extract_pending_proposals`, `_record_agent_call(status ok|pending_approval)`. |

### Stage H – Multi-order conflict detection (after the state graph returns)
`process_claimed_event` (L240-270): if route ∈ `partial_material | no_material | mixed` **and** no preemption proposal is pending **and** the short materials are shared with other open orders (`materials_shared_with_other_orders`) → `_run_immediate_conflict_check` → `detect_conflicts(persist=True)` → for new/uncovered conflicts → `run_allocation_for_conflict` (**Workflow 2**).

### Stage I – Per-lot downstream chain (`_dispatch_runnable_lots`, `state_machine.py:530-700`)
For every lot not `pending_planner_approval` and `qty>0`:

| Lot source | Chain (each hop = `_call_lot_stage` → `invoke_registered_agent` → `scm.agent_calls`) |
|---|---|
| `S1_free_fg`, `S2_fg_reallocation` | Transport(`plan`) only (after `FG_HANDLING_DAYS`) |
| `S3_free_rm`, `S4_rm_reallocation` | material ready *today* → Transport(`estimate`) → Planning → Transport(`plan`) |
| `S5_purchase` | **RFQ** 🧠 (→ `material_ready_date`) → +`INBOUND_QC_DAYS` → Transport(`estimate`) → Planning → Transport(`plan`) |

Idempotent: `_load_prior_lot_calls` reuses earlier `agent_calls` so a resumed run does not re-call finished stages. Any lot failure ⇒ run state `failed`, `failed_stage` recorded, `RuntimeError` ⇒ outbox retry.

RFQ details (S5): `run_rfq_agent` → `RFQToolSession` loads candidates (code) → LLM ReAct (`recursion_limit` 35) → `submit_recommendation` → `verify_rfq_submission` → `materialize_response` → `scm.rfq_recommendations`.

### Stage J – Date proposal
`build_and_persist_order_date_proposal` (`orchestrator/date_proposal.py`): combine lot dates (first/complete delivery), compare with item requested dates (`meets_request`, `days_late`), run `validate_order_date_proposal` (6 rules), compute confidence, `_safe_llm_explanation` (🧠 optional, grounded) → insert `scm.order_date_proposals` (`ready_for_review | provisional | needs_planner_attention`). Final run state mirrors that status. Trigger `fn_trg_date_proposal_domain_event` publishes `date.proposed`.

### Stage K – Human gates and completion
| Gate | API | Effect |
|---|---|---|
| Allocation proposal | `POST /api/v1/proposals/{id}/approve` → `approve_proposal` | re-verify on live stock (row lock), commit reservations, DB trigger `fn_trg_proposal_decision_update` enqueues `allocation_approved` → orchestrator `resume_orchestration_for_decision` → `_RESUME_GRAPH` (inventory_resolved → pending_other_agents). Reject → `allocation_rejected` → re-check. |
| Date proposal | `POST /api/v1/orders/{id}/date-proposal/confirm` (or `/override`, `/reject`) | status `confirmed`, `domain_event date.confirmed`; reject ⇒ `date_proposal_rejected` event ⇒ re-plan (`trigger=rerun`) |
| Intake review | `POST /api/v1/intake/orders/{id}/approve`, `/corrections`, `/emails/{id}/reclassify` | feeds `agent_feedback` (learning loop) |

### Stage L – Customer communication (Workers process)
`run_comms_cycle` (60 s) reads `scm.domain_events` after cursor `scm.worker_cursors['comms']`: `order.received` ⇒ `draft_order_acknowledgement`; `date.confirmed|overridden` ⇒ `draft_delivery_promise`. Facts from DB → template → optional LLM polish → grounding check → `scm.communication_drafts` (`pending_review`). 👤 `POST /api/v1/drafts/{id}/send` → SMTP. Webhook worker fans every `domain_event` out to subscribed UI/ERP endpoints (HMAC-signed, retried).

### Final result to the frontend
The frontend never gets a synchronous "agent response". It **polls or subscribes**: `GET /api/v1/orders`, `GET /api/v1/orders/{id}` (workflow state, date proposal, pending decisions), `GET /api/v1/events` (cursor), `GET /api/v1/events/stream` (SSE), `GET /api/v1/approvals`, or receives webhooks. Legacy `/v1/orchestration/stream` and `/uat` show live progress from `emit_progress`/`service_heartbeats`.

---

## Workflow 2 – Allocation conflict → proposal → human decision

1. **Detect** (`engine/conflict_detector.detect_conflicts`): sum of open-order demand within `ALLOCATION_HORIZON_DAYS` > *movable pool* (free + soft reservations of competing orders; excludes hard/started/blocked/QC/in-transit/other-plant). Persist to `scm.allocation_conflicts`, uniqueness on `(plant_id, orderset_hash)` while open. ⚙️
2. **Propose** (`allocation_agent.run_allocation_for_conflict`): token check → `no_llm`? deterministic solver : `allocation_agent_mode=="fast"` ? `_run_fast` : react loop.
3. **Fast mode** sequence — facts (code) → 🧠 signals → options (code, MILP+baselines) → 🧠 choose → verifier → (🧠 repair) → save `allocation_proposals(pending_approval, expires_at = now + PROPOSAL_TTL_HOURS)`.
4. **Human**: `GET /proposals/{id}` (+`/explanation`), `POST …/approve` (option, confirmations) / `…/reject` / `…/rerun`.
5. **Expiry**: `expire_stale_proposals` every 15 min → `proposal_expired` event → consumer regenerates or syncs paused runs (`sync_paused_runs_after_expiry`).
6. **Staleness**: `supplier_delay` / `stock_status_changed` events (DB triggers on `supplier_delay_events` and `inventory_stock`) supersede pending proposals and re-run detection.

## Workflow 3 – Supplier reply / order change email (via pre-router)
Supplier: `ingest_supplier_email` → 🧠`generate_json(_SupplierUpdate)` (fallback regex) → `scm.supplier_updates` → 👤 `POST /supplier-updates/{id}/decision` apply → `scm.fn_record_supplier_eta` → `supplier_delay_events` insert → trigger → `supplier_delay` event → Workflow 2/1 re-check.
Order change: detector (regex) → `match_order` → 🧠`extract_changes` → `assess_impact` → `order_change_requests(pending_review)` → 👤 decision → apply (reservation release/re-check) → comms `change_confirmation` draft.

## Workflow 4 – Copilot question
`POST /api/v1/copilot/ask` (`api_v1/insights.py:187`) → `copilot.ask` → ≤5 steps of 🧠`generate_json(_Step)` + 🔧 whitelisted read tool → answer + citations → insert `scm.copilot_queries` → response. Falls back to a regex router on `LLMUnavailableError`/`ValueError`.

## Workflow 5 – Document generation (no AI)
`POST /api/v1/documents/purchase-orders/{po_id}` → load facts → `build_purchase_order` (pure) → checks → `render_pdf` → `save_document` (versioned, SHA-256, idempotent on `facts_sha256`) → 👤 approve/reject/issue → `document.*` events.

## Workflow 6 – Scheduled housekeeping
Poller scheduler: reservation expiry (hourly), proposal TTL (15 min), lead-time and transport statistics (24 h), conflict scan (`CONFLICT_SCAN_MINUTES`). Workers: webhooks 15 s, comms 60 s, risk scan (`RISK_SCAN_MINUTES`), supplier follow-ups 24 h. Orchestrator: heartbeat 10 s, claim-lease reaper `reclaim_expired_claims`.

---

## Worked example (one order, end to end)

*Acme emails "PO-2026-0842, 500 × Widget, deliver 2026-12-20" with a PDF.*

1. Poller finds UID 57. `pre_route_email`: sender not a supplier, no change language, no injection → few-shot block (maybe empty).
2. Intake LLM turn 1 → `{"action":"get_email","action_input":{"uid":"57"}}` → tool returns subject/body/attachments.
3. Turn 2 → `extract_attachment_text` for the PDF → text with the line table.
4. Turn 3 → `is_email_already_processed` → `false`.
5. Turn 4 → `save_order({client_name:"Acme", po_number:"PO-2026-0842", items:[…], status:"extracted", confidence:0.95…})`. Server recomputes confidence 0.95→ e.g. 1.0 or lower, enrichment matches customer `CUS-…`, inserts rows, returns `{order_id:81,status:"extracted"}`; trigger enqueues `order_created:SO-E00081`.
6. Turn 5 → `mark_email_processed`; Turn 6 → `DONE order 81`. Poller logs outcome.
7. Orchestrator wakes (NOTIFY), claims event, waits ≤10 s for batch peers, runs StateGraph: `received` → `inventory_check`.
8. Inventory LLM calls the 6 tools in order; 300 FG free ⇒ S1 lot 300, 200 short ⇒ BOM check finds enough RM for 120 ⇒ S3 lot 120, 80 short ⇒ S5 lot 80 (purchase). Reservations written, shortage alert logged.
9. Route `partial_material`, no preemption → `inventory_resolved` → `pending_other_agents`: S1 → Transport plan; S3 → Transport estimate → Planning → Transport plan; S5 → RFQ (LLM picks supplier SUP-07, verifier passes) → estimate → planning → plan.
10. Date proposal: first delivery 2026-12-12 (S1), complete 2026-12-23, requested 12-20 ⇒ `meets_request=false, days_late=3`, flags; validator passes; state `ready_for_review`.
11. Planner sees it in `GET /api/v1/approvals`, reads `/orders/{id}/explanation`, confirms (or overrides date). Event `date.confirmed`.
12. Comms drafter creates `delivery_promise` draft (template + grounded LLM polish); sales approves; SMTP sends.
(Numbers in the example are illustrative; the control flow is exactly what the code does.)
