# Agent Architecture Analysis – Supply Chain & Procurement AI backend

A read-only study of the agent implementation in `SupplyChainManagement/`. Every statement was checked against the source; unverifiable items are labelled **[cannot verify]**. No project files were modified; `.env` was not opened and no secrets appear here.

## Recommended reading order

| Step | File | Read it to learn |
|---|---|---|
| 1 | [01_project_overview.md](01_project_overview.md) | What the system does, stack, processes, doc-vs-code discrepancies |
| 2 | [07_architecture_diagrams.md](07_architecture_diagrams.md) | Get the picture first (Diagrams A–E) |
| 3 | [02_agent_architecture.md](02_agent_architecture.md) | Every agent: purpose, prompt, tools, tables, errors, control |
| 4 | [03_end_to_end_execution_flow.md](03_end_to_end_execution_flow.md) | Step-by-step trace from email to delivery-date proposal (the most important file) |
| 5 | [05_llm_tools_memory_rag.md](05_llm_tools_memory_rag.md) | How the LLM is called, tool lifecycle, LLM-vs-code decisions, state/memory, (absent) RAG |
| 6 | [04_database_schema.md](04_database_schema.md) | Tables, relationships, which agent touches what |
| 7 | [06_api_backend_integration.md](06_api_backend_integration.md) | API, auth, idempotency, async execution, error handling |
| 8 | [08_implementation_gap_analysis.md](08_implementation_gap_analysis.md) | Implemented / partial / missing checklist with evidence |
| 9 | [09_glossary_and_learning_guide.md](09_glossary_and_learning_guide.md) | Concepts in plain language + reusable design principles |

Fast path (30 min): 01 → 07 → 03 §Workflow 1 → 05 §5 and §7.

## One-paragraph summary
An email-driven order-to-delivery backend. An LLM **Intake agent** (LangGraph ReAct over MCP tools, Domo AI as provider) turns emails into orders; a Postgres trigger/outbox hands each order to a deterministic LangGraph **Order Orchestrator** that calls an **Inventory agent** (LLM sequencing six guarded tools), **Allocation advisor**, **RFQ agent**, and deterministic **Transport/Planning** agents, then builds a validated **delivery-date proposal**. Humans approve every commitment; LLM text is checked for grounding; every agent has a deterministic fallback (except RFQ agentic mode by design). No RAG, no vector DB, no LangGraph checkpointer.
