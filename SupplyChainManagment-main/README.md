# Supply Chain Management Agentic Platform

## Standalone Manufacturing Plugin Endpoints (Feature-Flagged)

The following standalone endpoints are gated behind `SCM_ENABLE_MFG_PLUGIN_ENDPOINTS` (default: `false`, returning HTTP `404` when disabled):

- `GET /api/v1/manufacturing/skills`
- `POST /api/v1/manufacturing/morning-pulse`
- `POST /api/v1/manufacturing/breakdown-diagnosis`
- `POST /api/v1/manufacturing/ncr-capa`
- `POST /api/v1/manufacturing/quote-buildup`

These endpoints are **reference implementations for Agents 03, 04, 05 and 16/18; not supply chain scope**.
Supply-chain-integrated plugin behaviour (automatic `DRAFT` NCR creation on rejected receipts and RFQ recommendation guardrails) remains active regardless of this flag.
