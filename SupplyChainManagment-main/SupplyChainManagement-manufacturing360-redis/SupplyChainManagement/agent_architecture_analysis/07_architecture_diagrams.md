# 07 – Architecture Diagrams (Mermaid)

All diagrams reflect the code as analysed. View in VS Code with a Mermaid preview extension, or on GitHub.

## Diagram A – Overall system architecture

```mermaid
flowchart LR
    subgraph EXT["External"]
        MAIL[("Customer / supplier mailbox<br/>IMAP + SMTP")]
        UI["Separate UI team<br/>(consumes /api/v1)"]
        ERP["ERP / Teams / UI backend<br/>(webhook receivers)"]
        DOMO["Domo AI Services<br/>/api/ai/v1/text/generation"]
        OIDC["OIDC IdP (JWKS)"]
    end

    subgraph API["API process  (uvicorn src.api:app)"]
        FA["FastAPI<br/>/api/v1 + legacy /v1<br/>auth - RBAC - idempotency - envelope"]
        COP["Copilot / Quotes / Simulation / Documents<br/>(in-process agents)"]
    end

    subgraph POLL["Poller process  (python -m src.main)"]
        SCHED["APScheduler"]
        INTAKE["Intake agent<br/>LangGraph create_react_agent"]
        PRE["Pre-router<br/>supplier / order-change"]
    end

    subgraph MCP["MCP stdio servers (subprocesses)"]
        MDB["db_server"]
        MMAIL["mail_server"]
        MDOC["document_server"]
    end

    subgraph ORCH["Orchestrator process  (main orchestrate)"]
        CONS["Outbox consumer<br/>LISTEN/NOTIFY + poll"]
        SM["Order Orchestrator<br/>LangGraph StateGraph"]
        REG["AGENT_REGISTRY"]
        INV["Inventory agent<br/>(ReAct + ToolOrderGuard)"]
        ALLOC["Allocation advisor<br/>fast / react / deterministic"]
        RFQ["RFQ agent"]
        TRN["Transport agent (no LLM)"]
        PLN["Planning provider (no LLM)"]
        DP["Date-proposal builder + validator"]
    end

    subgraph WORK["Workers process  (main workers)"]
        COMMS["Comms drafter"]
        RISK["Risk monitor"]
        FUP["Supplier follow-ups"]
        WH["Webhook dispatcher"]
    end

    PLATFORM["platform/llm.py<br/>circuit breaker - usage - generate_json"]

    DB[("PostgreSQL (Neon)<br/>public.* + scm.*<br/>outbox - triggers - events")]

    MAIL --> MMAIL
    SCHED --> INTAKE
    INTAKE --> PRE
    INTAKE <--> MDB
    INTAKE <--> MMAIL
    INTAKE <--> MDOC
    MDB --> DB
    PRE --> DB
    DB -- "trigger: order_created" --> CONS
    CONS --> SM --> REG
    REG --> INV & RFQ & TRN & PLN
    CONS --> ALLOC
    SM --> DP
    INV --> DB
    ALLOC --> DB
    RFQ --> DB
    TRN --> DB
    PLN --> DB
    DP --> DB
    DB -- "domain_events" --> COMMS & RISK & WH
    COMMS --> DB
    COMMS -- "SMTP after human approval" --> MAIL
    WH --> ERP
    UI --> FA
    OIDC -.-> FA
    FA --> DB
    FA --> COP
    COP --> DB
    DB -- "SSE / poll" --> FA

    INTAKE -.LLM.-> PLATFORM
    INV -.LLM.-> PLATFORM
    ALLOC -.LLM.-> PLATFORM
    RFQ -.LLM.-> PLATFORM
    COMMS -.LLM.-> PLATFORM
    COP -.LLM.-> PLATFORM
    PLATFORM --> DOMO
```

## Diagram B – End-to-end execution (email → date proposal → customer draft)

```mermaid
sequenceDiagram
    autonumber
    participant Poll as Poller (APScheduler)
    participant Pre as pre_router
    participant Ag as Intake ReAct agent
    participant LLM as Domo LLM
    participant MCP as MCP tools (mail/doc/db)
    participant DB as Postgres
    participant Orc as Orchestrator (consumer + StateGraph)
    participant Inv as Inventory agent
    participant Rfq as RFQ / Transport / Planning
    participant Hum as Planner (API)
    participant Wk as Comms worker

    Poll->>MCP: list_unread_emails()
    loop each email
        Poll->>Pre: pre_route_email(uid)
        alt known supplier or change request
            Pre->>DB: supplier_updates / order_change_requests
            Pre-->>Poll: handled
        else normal email
            Pre-->>Poll: few-shot block
            Poll->>Ag: ainvoke(7-step prompt)
            loop ReAct until final_answer
                Ag->>LLM: system+tools+transcript
                LLM-->>Ag: JSON action {tool,args}
                Ag->>MCP: get_email / extract_attachment_text / is_email_already_processed
                MCP-->>Ag: tool output
            end
            Ag->>MCP: save_order(order)
            MCP->>DB: validate, recompute confidence, INSERT orders (1 tx)
            DB-->>DB: trigger -> scm.order_events + NOTIFY
            Ag->>MCP: mark_email_processed
            Ag-->>Poll: DONE order SO-E000nn
        end
    end
    DB-->>Orc: NOTIFY inventory_events
    Orc->>DB: claim event (pending -> processing)
    Orc->>Orc: StateGraph received -> inventory_check
    Orc->>Inv: run_inventory_check
    loop 6 guarded tools
        Inv->>LLM: choose next tool
        Inv->>DB: load lines / FG / BOM / reserve / shortfall
    end
    Inv-->>Orc: InventoryResult (lots S1..S5)
    alt unmapped product
        Orc->>DB: state needs_planner_attention
    else preemption proposal pending
        Orc->>DB: state awaiting_planner_approval (PAUSE)
        Hum->>DB: approve proposal -> trigger allocation_approved
        DB-->>Orc: resume graph
    end
    loop each runnable lot
        Orc->>Rfq: RFQ(S5) -> Transport estimate -> Planning -> Transport plan
        Rfq->>DB: rfq_recommendations / planning_results / transport_plans
    end
    Orc->>DB: order_date_proposals (6-rule validator, optional LLM paragraph)
    Hum->>DB: confirm date proposal (domain_event date.confirmed)
    Wk->>DB: read domain_events after cursor
    Wk->>LLM: polish draft (grounding-checked)
    Wk->>DB: communication_drafts (pending_review)
    Hum->>Wk: send draft -> SMTP
```

## Diagram C – Multi-agent interaction and control

```mermaid
flowchart TB
    H1(["HUMAN planner / buyer / sales"])
    subgraph SUP["SUPERVISOR (deterministic)"]
        O["Order Orchestrator<br/>StateGraph + AGENT_REGISTRY"]
    end
    subgraph LLMA["LLM-driven agents"]
        I["Intake<br/>(ReAct, MCP tools)"]
        V["Inventory<br/>(ReAct, forced tool order)"]
        A["Allocation advisor<br/>(code builds options, LLM chooses)"]
        R["RFQ<br/>(ReAct + verifier)"]
        C["Communications<br/>(template + grounded polish)"]
        P["Copilot<br/>(bounded read-only loop)"]
        S["Supplier / Order-change extractors"]
    end
    subgraph DET["Deterministic agents"]
        T["Transport"]
        L["Planning (dummy / MILP)"]
        D["Date proposal + 6-rule validator"]
        K["Risk monitor"]
        Q["Quotes"]
        M["Simulation"]
        X["Documents (PDF)"]
    end
    DB[("Postgres:<br/>tables + outbox + domain_events")]

    I -- "writes order row; DB trigger" --> DB
    DB -- "order_created event" --> O
    O -- "registry call" --> V
    V -- "preemption proposals" --> DB
    V -- "result.lots" --> O
    O -- "S5 lots" --> R
    O -- "per lot" --> T
    O -- "per lot" --> L
    O -- "assemble" --> D
    DB -- "short material shared" --> A
    A -- "pending_approval proposal" --> DB
    DB -- "proposal / date / draft awaiting" --> H1
    H1 -- "approve / reject / confirm (API)" --> DB
    DB -- "allocation_approved -> resume" --> O
    DB -- "domain_events" --> C
    DB -- "domain_events" --> K
    I -. "pre-router, in-process" .-> S
    S --> DB
    H1 -- "ask" --> P
    P -. "read-only tools" .-> DB
```

Key point: arrows between agents are **mediated by the database or by the supervisor** – no agent calls another agent's LLM directly, except the Intake → pre-router → extractor in-process hand-off.

## Diagram D – Orchestrator LangGraph state machine

```mermaid
stateDiagram-v2
    [*] --> received
    received --> inventory_check
    inventory_check --> needs_planner_attention: UNMAPPED product
    inventory_check --> awaiting_planner_approval: pending proposal or allocated_pending_approval
    inventory_check --> inventory_resolved: otherwise
    needs_planner_attention --> [*]: wait for product alias (map-product) -> order_amended
    awaiting_planner_approval --> [*]: PAUSE (non-waiting lots still dispatched)
    awaiting_planner_approval --> inventory_resolved: allocation_approved (RESUME graph)
    awaiting_planner_approval --> inventory_check: allocation_rejected / expired (RECHECK graph)
    inventory_resolved --> pending_other_agents
    pending_other_agents --> ready_for_review: date proposal ok
    pending_other_agents --> provisional: a lot assumes purchase approval
    pending_other_agents --> needs_planner_attention: validator failed
    pending_other_agents --> failed: lot stage error (outbox retry)
    ready_for_review --> confirmed: human confirm
    ready_for_review --> rejected: human reject (-> date_proposal_rejected -> re-plan)
```
(States `ready_for_review`, `provisional`, `confirmed`, `rejected` come from migration 040/050 CHECK and `build_and_persist_order_date_proposal`; the compiled graph nodes themselves stop at `pending_other_agents`/`END` and set these as the run's `state` field.)

## Diagram E – Database architecture (agent-relevant core)

```mermaid
erDiagram
    processed_emails ||--o| customer_orders : "email_message_id"
    processed_emails ||--o| enquiries : "email_message_id"
    customer_orders ||--|{ customer_order_items : "order_fk_id"
    customer_orders ||--o{ order_events : "trigger (soft key order_id)"
    order_events ||--o{ order_orchestration_runs : "event_id"
    order_orchestration_runs ||--o{ agent_calls : "run_id"
    order_orchestration_runs ||--o{ inventory_lots : "run_id"
    order_orchestration_runs ||--o{ order_date_proposals : "run_id"
    allocation_conflicts ||--o{ allocation_proposals : "conflict_id"
    allocation_proposals }o--o{ inventory_review_queue : "conflict/proposal"
    inventory_check_plans ||--o| inventory_check_runs : "plan/request"
    products ||--o{ bill_of_materials : product_id
    bill_of_materials ||--o{ bom_items : bom_id
    materials ||--o{ bom_items : material_id
    suppliers ||--o{ supplier_materials : supplier_id
    materials ||--o{ supplier_materials : material_id
    inventory_stock ||--o{ stock_reservations : stock_id
    finished_goods_stock ||--o{ fg_reservations : fg_stock_id
    domain_events ||--o{ webhook_deliveries : event_id
    webhook_subscriptions ||--o{ webhook_deliveries : subscription_id
    order_orchestration_runs ||--o{ rfq_recommendations : "order_id/lot_id (soft)"
    order_orchestration_runs ||--o{ transport_plans : "order_id/lot_id (soft)"
    order_orchestration_runs ||--o{ planning_results : "order_id (soft)"
    customer_orders ||--o{ communication_drafts : "order_id (soft)"
    customer_orders ||--o{ order_change_requests : "order_id (soft)"
    agent_feedback }o--|| customer_orders : "entity (soft)"

    processed_emails { bigint id PK
        text message_id UK
        text classification }
    customer_orders { bigint id
        text order_id
        text email_message_id UK
        text status
        numeric confidence
        jsonb raw_extraction }
    order_events { bigint event_id PK
        text event_type
        text dedupe_key UK
        text status }
    order_orchestration_runs { text run_id PK
        text order_id
        text state
        jsonb inventory_result }
    agent_calls { bigint call_id PK
        text run_id FK
        text agent
        int input_tokens
        numeric cost_usd }
    allocation_conflicts { text conflict_id PK
        text status }
    allocation_proposals { text proposal_id PK
        text conflict_id FK
        text status
        jsonb options
        jsonb verifier_report }
    inventory_lots { text lot_id PK
        text run_id FK
        text source
        text status }
    order_date_proposals { text proposal_id PK
        text run_id FK
        text status
        date complete_delivery_date }
    domain_events { bigint event_id PK
        text event_type
        jsonb payload }
```
Dashed "soft" relations are business-id links without database foreign keys.
