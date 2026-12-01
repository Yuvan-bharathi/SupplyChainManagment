# Supply Chain Agentic Platform — fixed frontend handoff pack

## What changed
1. Product & Route Specification updated to v1.3. Its Section 3 now explicitly references and incorporates eight proposed permission additions in Section 3.2.
2. Added `API_Contract_Draft/supply-chain-agentic-platform.openapi.draft.yaml` (OpenAPI 3.1.0). This is a draft integration-planning artifact only. It is NOT an approved or signed backend contract. Request/response DTOs, authentication, pagination, error formats, idempotency, concurrency and authoritative writers remain subject to owner approval.
3. Added `Frontend_Theme/Supply_Chain_Frontend_Theme_Specification_v1_0.docx` and `supply-chain-theme.css`. Confirmed palette/background/font/mode values are separated from proposed semantic defaults. The original standalone theme source was not present in the input archive, so this is a transparent reconstructed handoff baseline, not a claim that the original source was recovered.

## Authority / status
- Decision Baseline v1.2.1 remains the platform decision authority.
- Product & Route Specification v1.3 remains a confirmation draft.
- MVP Scope & API Contract Specification v1.1.1 remains the MVP candidate-contract source.
- OpenAPI draft mirrors the MVP candidate endpoint inventory; do not generate production clients or treat it as a frozen backend contract until signed by Backend, Security and business owners.
- The file `06_Original_Agent_Workflow_SUPERSEDED.docx` remains superseded and is retained only for historical traceability.

## Permission additions (all PROPOSED)
- `supplier.award.view`
- `approval.view`
- `inbound.view`
- `notification.view`
- `order.fulfilment.propose`
- `order.fulfilment.acceptance.record`
- `shipment.booking.request`
- `role.revoke`

## Validation
- OpenAPI YAML parsed successfully as YAML.
- Archive integrity checked after packaging.

## Follow-up completion (v1.3.1 handoff update)
- Recovered the complete original theme token source from the user's supplied pasted theme specification (Sections 9.1–9.9).
- Replaced the reconstructed theme handoff with `Frontend_Theme/Supply_Chain_Frontend_Theme_Specification_v1_1.docx` and full `Frontend_Theme/theme.css`.
- Added `FINAL_HANDOFF_APPROVAL_REGISTER_v1_0.docx` to distinguish completed document work from external approvals that cannot be granted by document preparation.
- Permission additions remain proposed pending Security, Backend and Product/process owner approval.
- OpenAPI remains a draft pending Backend/API, Identity/Security and domain-owner contract approval. No signed contract was present in the supplied sources.
- Shipment authoritative writer remains an external Logistics/ERP/TMS decision.
