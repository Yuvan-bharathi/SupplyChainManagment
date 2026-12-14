# Supply Chain & Procurement AI Agent - sample dataset

Synthetic data for a two-plant smartphone manufacturer (Chennai P01, Noida P02). Window: 2025-12-01 to 2026-11-30 (cut-off 17:30 on 30 Nov 2026).
94 tables, one CSV per table, all in this single folder. Group labels below are for reading only; the files are not split by agent.

## Conventions

- Every table ends with `tenant_id` (T001), `plant_id` (blank for shared masters), `created_at`, `updated_at`. `created_at` is the event time for transactional rows.
- Money is INR unless a `currency_code` column says otherwise. `vendor_invoices.invoice_amount` and `payments.amount` are in INR. `purchase_orders.total_cost` is in the PO currency.
- JSON columns (`shared_context`, `input_payload`, `risks`, `metadata` and similar) hold compact JSON text. `trade_documents.document_embedding` is blank: fill it from your embedding pipeline.
- Future-dated values are plans, not events: promised and target dates, planned work orders, in-transit POs, `inventory_projections` (28-day horizon), `capacity_calendar` (to +60 days), `stock_reservations.expires_at`.
- Every order has a workflow, feasibility plan and promise check. `order_changes` rows trigger a second promise check (re-run).
- Demo order: SO for 10,000 units placed 26 Nov 2026, promised 24 Dec 2026, with PCB and battery RFQs (matches slide 10).
- GSTINs, IRNs, e-way bill numbers and FX rates are format-valid but fictional. Supplier, customer and user names are invented.


## Customer request date vs company promise date

For `customer_orders.csv`:

- `created_at` is the timestamp when the customer order was received/recorded.
- `requested_date` is the delivery date requested by the customer.
- `promised_date` is the company's committed delivery date, determined after checking
  material availability, machine/work-centre capacity, workforce availability,
  production feasibility and the required buffer.
- `promised_date` may be earlier than or later than `requested_date`. The difference
  is not, by itself, a data-quality error. Do not enforce
  `promised_date >= requested_date` as a universal validation rule.
- A promise is a company commitment, not an automatic acceptance of the customer's
  requested date. The commitment remains subject to the required order-desk approval
  and customer communication represented in the workflow and approval tables.

The current v1.2.1 dataset stores a single committed `promised_date`, not a delivery
window. Where a range such as 1–5 January is required, the future schema should
represent it explicitly with `promised_delivery_start_date` and
`promised_delivery_end_date`. Do not fabricate these bounds from the existing
single-date value. Until those fields are populated from source planning data,
`promised_date` remains the committed target date used by this dataset.

For `order_fulfilment_schedules.csv`, `requested_date` carries the customer's
requested delivery date and `approved_date` carries the approved fulfilment date.
These are distinct business concepts and should not be treated as interchangeable.

## Additions to the revised schema

Added for the gaps agreed earlier: `order_changes`, `feasibility_plans`, `plan_steps`, `customer_terms`, `price_lists`, `currencies`, `work_centers`, `capacity_calendar`, `capa_tasks`, `workflow_exceptions`, `user_plants`. Extra columns include `currency_code`, `alert_type` on `shortage_alerts`, `idempotency_key` on tool calls, cost and prompt version on `llm_calls`, and `due_at`/`escalated_at` on approvals.

## Tables and row counts

### Orchestrator & AI telemetry

- `workflows.csv`: 2,019 rows
- `workflow_tasks.csv`: 9,105 rows
- `agent_tool_executions.csv`: 24,251 rows
- `workflow_events.csv`: 18,963 rows
- `approval_requests.csv`: 3,382 rows
- `trade_documents.csv`: 6,770 rows
- `inbound_messages.csv`: 1,793 rows
- `extracted_fields.csv`: 7,913 rows
- `policy_rules.csv`: 18 rows
- `llm_calls.csv`: 13,209 rows
- `grounding_checks.csv`: 9,105 rows
- `outbound_messages.csv`: 5,313 rows
- `users_and_roles.csv`: 18 rows
- `user_plants.csv`: 20 rows
- `agents.csv`: 7 rows
- `workflow_exceptions.csv`: 218 rows
- `tenants.csv`: 1 rows (added in v1.2.1 alignment)
- `calculation_runs.csv`: 3,423 rows (added in v1.2.1 alignment)
- `approval_steps.csv`: 3,382 rows (added in v1.2.1 alignment)
- `approval_delegations.csv`: 0 rows (added in v1.2.1 alignment)
- `sla_policies.csv`: 6 rows (added in v1.2.1 alignment)
- `sla_timers.csv`: 3,381 rows (added in v1.2.1 alignment)
- `business_calendars.csv`: 1 rows (added in v1.2.1 alignment)
- `notifications.csv`: 3,600 rows (added in v1.2.1 alignment)
- `notification_preferences.csv`: 18 rows (added in v1.2.1 alignment)
- `finance_requests.csv`: 1,005 rows (added in v1.2.1 alignment)

### Shared master data

- `products.csv`: 12 rows
- `materials.csv`: 43 rows
- `bill_of_materials.csv`: 15 rows
- `bom_items.csv`: 522 rows
- `plants.csv`: 2 rows
- `warehouses.csv`: 4 rows
- `storage_locations.csv`: 14 rows
- `uom_conversions.csv`: 43 rows
- `packaging_conversions.csv`: 43 rows
- `customers.csv`: 22 rows
- `customer_terms.csv`: 22 rows
- `price_lists.csv`: 72 rows
- `suppliers.csv`: 18 rows
- `supplier_materials.csv`: 100 rows
- `currencies.csv`: 4 rows
- `work_centers.csv`: 6 rows
- `capacity_calendar.csv`: 2,550 rows

### Order agent

- `customer_orders.csv`: 901 rows
- `customer_order_items.csv`: 1,136 rows
- `promise_checks.csv`: 996 rows
- `order_status_history.csv`: 6,789 rows
- `order_changes.csv`: 95 rows
- `finance_checks.csv`: 901 rows
- `proforma_invoices.csv`: 104 rows
- `payments.csv`: 2,483 rows
- `feasibility_plans.csv`: 901 rows
- `plan_steps.csv`: 4,091 rows
- `order_fulfilment_schedules.csv`: 1,136 rows (added in v1.2.1 alignment)

### Inventory agent

- `inventory_stock.csv`: 108 rows
- `material_policies.csv`: 84 rows
- `material_lots.csv`: 557 rows
- `inventory_movements.csv`: 41,392 rows
- `stock_reservations.csv`: 562 rows
- `inventory_projections.csv`: 17,808 rows
- `shortage_alerts.csv`: 406 rows
- `replenishment_proposals.csv`: 2,564 rows
- `transfer_proposals.csv`: 44 rows
- `cycle_counts.csv`: 277 rows (added in v1.2.1 alignment)
- `demand_forecasts.csv`: 336 rows (added in v1.2.1 alignment)
- `shortage_impacts.csv`: 317 rows (added in v1.2.1 alignment)

### RFQ agent

- `rfqs.csv`: 262 rows
- `rfq_suppliers.csv`: 702 rows
- `supplier_quotes.csv`: 582 rows
- `award_decisions.csv`: 262 rows
- `purchase_orders.csv`: 1,084 rows
- `purchase_order_lines.csv`: 2,553 rows
- `financial_budgets.csv`: 10 rows

### Supplier agent

- `supplier_scorecards.csv`: 200 rows
- `supplier_risk_assessments.csv`: 166 rows
- `asns.csv`: 2,289 rows
- `asn_lines.csv`: 2,695 rows
- `goods_receipt_notes.csv`: 2,239 rows
- `supplier_delay_events.csv`: 183 rows
- `grn_lines.csv`: 2,637 rows
- `debit_note_drafts.csv`: 187 rows
- `qc_inspections.csv`: 1,693 rows
- `vendor_invoices.csv`: 2,224 rows
- `capa_tasks.csv`: 114 rows
- `return_requests.csv`: 186 rows (added in v1.2.1 alignment)
- `return_lines.csv`: 187 rows (added in v1.2.1 alignment)

### Logistics agent

- `carriers.csv`: 7 rows
- `shipments.csv`: 849 rows
- `shipment_packages.csv`: 2,350 rows
- `tracking_events.csv`: 4,047 rows
- `eway_bills.csv`: 849 rows
- `proof_of_delivery.csv`: 837 rows
- `production_work_orders.csv`: 1,120 rows
- `customer_tax_invoices.csv`: 849 rows

## v1.2.1 alignment (30 Nov 2026)

This version aligns the data to Decision Baseline v1.2.1. Run `tools/align_v121.py` on the original folder to reproduce it (fixed seed); `tools/validate_v121.py` re-runs the 23 checks in `VALIDATION_REPORT.txt`. Run it from this dataset folder with the folder path as its required first argument: `python tools/validate_v121.py .` (or pass the absolute path to this folder).

### Authority model (now matches the baseline)

- Every purchase order has a Buyer approval (level L1) decided before the PO is created in ERP. Thresholds in `policy_rules` add further levels (L2-L4); they never replace the Buyer.
- Every supplier award is decided by a person. `award_decisions.recommended_by` is the RFQ Agent; `decided_by` is the Buyer or a higher approver.
- Every customer delivery-date commitment has an order-desk approval before the promise reply is sent. Promise replies, their `promise_sent` events and the `promised` status moved later where needed.
- Every truck booking has a Logistics Lead approval before `dispatch_booked`.
- `outbound_messages.approved_by = policy:auto` now appears only on informational messages: RFQ invites, dispatch notices, delivery confirmations and internal delay notices.
- New roles: `buyer` (USR-015 P01, USR-016 P02) and `logistics_lead` (USR-017 P01, USR-018 P02).

### Inventory quantity meaning

- `inventory_stock.on_hand` is gross physical on-hand; it reconciles to `inventory_movements`.
- `allocated` = hard allocations to orders in production; `reserved` = soft holds for confirmed orders. They never overlap, so both can be subtracted.
- `blocked`, `qc_hold` and `damaged_rejected` are status quantities inside on-hand. `damaged_rejected` is 0 because rejected lots are returned without entering stock.
- `in_transit` is not on-hand. Safety stock lives only in `material_policies`.
- Net available = on_hand - allocated - reserved - blocked - qc_hold - damaged_rejected - policy safety stock.

### Proposed defaults awaiting owner confirmation

`sla_policies` and `business_calendars` hold placeholder values (24-hour target, 16-hour warning, Mon-Sat 09:00-18:00) marked `proposed_default_pending_owner_confirmation`. Replace them with the values the business owners confirm.

### Change log

- Added Buyer (USR-015 P01, USR-016 P02) and Logistics Lead (USR-017 P01, USR-018 P02) users.
- award_decisions: decided_by is now a human approver for all 262 awards; RFQ Agent kept as recommended_by; added awarded_quantity.
- purchase_orders: every one of 1084 POs now has a Buyer approval (L1) before ERP issue; existing DoA approvals moved to L2-L4; po_issue messages carry the final human approver. 42 PO approval chains whose original DoA approvals were requested before their workflow started were re-timed in level order inside the workflow window.
- customer commitments: every order now has an order-desk approval (L1) before the promise reply; 901 promise replies moved later so no commitment precedes its approvals.
- shipments: every one of 849 truck bookings now has a Logistics Lead approval before booking.
- Added approval_steps, approval_delegations (empty: none in period), sla_policies and business_calendars (proposed defaults, owner confirmation pending), sla_timers, notifications, notification_preferences.
- BOM revision: bom_id added to customer_order_items (active revision at order date), stock_reservations (+order_item_id) and promise_checks (bom_refs). Work orders on an order line BOM: 1120 of 1120.
- inventory_stock: allocated = hard allocations to orders in production; new reserved = soft holds for confirmed orders (no overlap); new damaged_rejected bucket (0: rejected lots are not received into stock); safety_stock removed (material_policies is the source).
- Added order_fulfilment_schedules (1136 lines); shipment_packages now link order_item_id and schedule_id.
- Added return_requests (186) and return_lines (187) for supplier returns of QC-rejected quantities; no customer returns occur in the period (return_type supports both).
- Added finance_requests (1005): credit/margin checks and proforma requests sent to Finance, each linked to Finance's answer.
- Added cycle_counts (277): one per existing stock adjustment, with system and counted quantities reconstructed from the movement ledger.
- Added shortage_impacts (317): each order-linked shortage alert tied to the production orders it affects.
- Added demand_forecasts (336): 4 weekly buckets per material and plant, open work orders x BOM where planned, else 8-week moving average of issues.
- Added tenants (1) and calculation_runs (3423): every run_id in the dataset now resolves to a run record.
- Columns added: supplier_materials.order_multiple, tracking_events (source, provider, received_at, dedupe_key, eta_type), proof_of_delivery (receiver_designation, receiver_organisation, discrepancy_status), llm_calls.provider.

### Not added

- Customer returns: none occur in the period; `return_requests.return_type` supports them.
- Serial numbers and RFID: no material is serial-tracked and RFID is a later phase.
- Approval delegations: none in the period; the table is present and empty.
