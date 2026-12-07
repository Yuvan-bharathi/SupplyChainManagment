# Agent Backend – API Integration Guide (v1)

Audience: the UI/app team integrating with the supply-chain agent backend.
Contract version: `1.0.0` (returned by `GET /api/v1/system/status` as `api_contract_version`).
Live, typed reference: `GET /docs` (Swagger) or `GET /openapi.json`. Generate a client from `openapi.json`
rather than hand-writing types.

All endpoints below are under `/api/v1`. The old `/v1/...` routes still work for existing callers, but
they are deprecated. New screens should use `/api/v1` only.

---

## 1. Authentication & roles

Every request must send `Authorization: Bearer <JWT>`. The token must contain `sub`, `exp` and a roles claim
(`AUTH_ROLES_CLAIM`, default `roles`). Production uses your identity provider (OIDC/JWKS, `AUTH_MODE=oidc`).
Local and dev environments can use shared-secret HS256 tokens.

| Role | Can do |
|---|---|
| `viewer` | Read everything, ask the copilot, run simulations, rate outputs |
| `planner` | viewer + confirm/reject/override dates, approve allocation proposals (up to `APPROVAL_LIMIT_PLANNER`), intake corrections, change requests, risk alert actions |
| `senior_planner` | planner, with a higher approval limit (`APPROVAL_LIMIT_SENIOR_PLANNER`) |
| `buyer` | viewer + apply supplier updates and draft PO follow-ups |
| `sales` | viewer + quotes and customer email drafts (send/reject) |
| `admin` | Everything, including webhooks and dead-letter recovery |
| `service` | Machine-to-machine: ops metrics and risk scan |

Who made a decision is always taken from the token (`name <sub>`). The backend ignores any `decided_by`
field sent in a request body.

Use `GET /orders/{id}` → `available_actions` to show or hide buttons. Don't reproduce the role rules in the UI.

## 2. Response envelope

Every response has the same shape:

```json
{ "data": { ... } | [ ... ] | null,
  "error": null | { "code": "PROPOSAL_STALE", "message": "human readable", "details": { ... } },
  "meta": { "request_id": "c0ffee...", "page": { "limit": 50, "next_cursor": "..." } } }
```

* `meta.request_id` matches the `X-Request-ID` response header. Show it in error toasts so support can find the
  server log. You can also send your own `X-Request-ID`.
* Pagination: pass `?limit=` (1–200) and `?cursor=<meta.page.next_cursor>`. A `null` `next_cursor` means the
  last page.

### Error codes (stable – switch on `error.code`, never on `message`)

| Code | HTTP | UI handling |
|---|---|---|
| `VALIDATION_ERROR` | 422 | Show field errors from `details` |
| `UNAUTHENTICATED` | 401 | Re-login |
| `FORBIDDEN` | 403 | Hide or disable the action |
| `APPROVAL_LIMIT_EXCEEDED` | 403 | "Needs senior planner". `details` has the value and the limit |
| `NOT_FOUND` | 404 | |
| `CONFLICT` / `INVALID_STATE` | 409 | Refresh the entity; someone else acted first |
| `PROPOSAL_STALE` | 409 | Stock changed since the proposal was made. Offer **Re-run** |
| `PROPOSAL_EXPIRED` | 409 | Offer **Re-run** |
| `IDEMPOTENCY_KEY_REUSED` | 409 | Bug: the same key was sent with a different body |
| `UNMAPPED_PRODUCT` | 422 | Link to the unmapped-products screen |
| `LLM_UNAVAILABLE` | 503 | AI features degraded. Deterministic fallbacks still answer |
| `DEPENDENCY_UNAVAILABLE` | 503 | For example, SMTP is down. Draft kept; retry later |
| `RATE_LIMITED` | 429 | Back off |
| `INTERNAL_ERROR` | 500 | Generic message; quote `request_id` |

## 3. Safe retries: `Idempotency-Key`

Send `Idempotency-Key: <uuid>` (8–128 chars) on every **POST that changes state**: approve, reject, confirm,
override, send, apply. Generate one key per user click and reuse it on retries. A replay returns the first
result, and the action never runs twice. If the original call failed, the same key can be retried.

## 4. Real-time updates

Three options, best first:

1. **SSE** – `GET /events/stream?types=order.*,risk.*` (`text/event-stream`). Each message has `id`
   (= `event_id`), `event` (type) and `data` (JSON). On reconnect the browser sends `Last-Event-ID`
   automatically, so no events are lost. Behind a proxy, disable response buffering.
2. **Polling** – `GET /events?after=<last event_id>&types=...&order_id=...`. Use `meta.next_after` as the next cursor.
3. **Webhooks** (server-to-server, admin) – `POST /webhooks` with an `https` URL and event patterns. Each delivery is
   signed: `X-SCM-Signature: sha256=hex(HMAC_SHA256(secret, "{X-SCM-Timestamp}.{raw body}"))`. Receivers must
   verify the signature, reject timestamps older than 5 minutes, and de-duplicate on `X-SCM-Event-Id`. Delivery is
   at least once; failed deliveries retry with exponential backoff.

Event catalogue: `GET /meta/event-types`. Main families:
`order.<workflow_state>`, `proposal.*`, `date.*` (proposed/confirmed/rejected/overridden), `draft.*`, `quote.*`,
`order_change.*`, `risk.alert_*`, `supplier.update_received`, `feedback.recorded`.

The recommended pattern: use an event as a signal to re-fetch the entity. Don't patch local state from the event payload.

## 5. Screens → endpoints

| Screen | Read | Actions |
|---|---|---|
| Order list | `GET /orders?at_risk=&workflow_state=&customer=&plant_id=&sort=` | – |
| Order detail | `GET /orders/{id}` (items, pending decisions, alerts, drafts, `available_actions`) | `POST …/date-proposal/confirm`, `…/reject` (note required), `…/override` (date + reason), `…/reprocess` |
| "Why this date?" | `GET /orders/{id}/explanation` (stages, critical path, `is_indicative`) | – |
| Audit timeline | `GET /orders/{id}/audit` | – |
| Allocation approvals | `GET /allocation-proposals`, `GET /allocation-proposals/{id}`, `…/explanation` | `…/approve` (option_id), `…/reject`, `…/rerun` |
| Intake inbox | `GET /intake/emails`, `GET /review-queue` | `…/reclassify`, `POST /intake/orders/{id}/corrections`, `…/approve` |
| Unmapped products | `GET /intake/unmapped-products` | `POST /intake/unmapped-products/map` |
| Enquiries & quotes | `GET /enquiries`, `GET /quotes/{id}` | `POST /enquiries/{id}/quote`, `POST /quotes/{id}/approve` |
| Email drafts | `GET /drafts`, `GET /drafts/{id}` (shows the facts the text is grounded in) | `…/send` (optional edited subject/body), `…/reject` |
| Order changes | `GET /order-changes` | `POST /order-changes/{id}/decision`, `…/assign`, `POST /orders/{id}/changes` |
| Supplier inbox | `GET /supplier-updates` | `…/decision`, `POST /supplier-followups` |
| Risk cockpit | `GET /risk/alerts`, `GET /risk/briefing` | `POST /risk/alerts/{id}/action` (acknowledge / resolve / dismiss + note) |
| What-if | – | `POST /simulations` (`supplier_delay`, `rush_order`, `demand_change`), `GET /simulations/{id}` |
| Copilot | – | `POST /copilot/ask`, `POST /copilot/queries/{id}/rating` |
| Banner | `GET /system/status` (`degraded_mode`, `planning_is_indicative`) | – |
| Thumbs up/down | – | `POST /feedback` |

### UI rules that matter

* **Human in the loop.** The agents never send email, commit allocations, or apply changes on their own. Each of
  those is a draft or proposal that waits for a user action.
* **Indicative planning.** When `planning_is_indicative` is true (`PLANNING_PROVIDER=dummy`), label production
  dates as *indicative*.
* **Degraded mode.** When `degraded_mode` is true, the LLM is unavailable. Deterministic fallbacks still work
  (templates, rule-based parsing, copilot quick answers). Show a non-blocking banner.
* **Copilot answers** include `citations` (`[{type, id}]`). Render them as links. `mode` is `llm` or `deterministic`.
* **Supplier ETA apply** responses include `erp_writeback_ref` (the PO delay-event id), `erp_writeback_note`
  (`recorded`, `unchanged`, `already_recorded`, `po_not_found` or `no_po_reference`) and `recheck`. When the note
  is `po_not_found` or `no_po_reference`, show a "not written to PO" warning. A closed PO returns `INVALID_STATE`;
  a PO that belongs to another supplier returns `CONFLICT`.
* **Production plans.** Each lot's `assumptions` says whether its product routing was used. Show that text in
  "Why this date?".
* **Low-confidence fields.** Intake orders store `raw_extraction.enrichment.low_confidence_fields`, for example
  `items[2].price`. Highlight those fields in the review form.

## 6. Simulation request examples

```json
{ "scenario": { "type": "supplier_delay", "material_id": "RM-104", "delay_working_days": 5 } }
{ "scenario": { "type": "rush_order", "product_id": "PRD-001", "quantity": 200, "need_by": "2026-12-20" } }
{ "scenario": { "type": "demand_change", "order_id": "SO-E00042", "item_id": "ITM-E0042-01", "new_quantity": 900 } }
```

Simulations are read-only. Each result includes `assumptions`; show them under the result.
