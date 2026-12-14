/**
 * Order-to-delivery agent flow: the model behind the interactive demo page.
 *
 * Every node, rule and payload field mirrors the agent backend in
 * "Supply Chain & Procurement Ai/SupplyChainManagement" (orchestrator state machine,
 * allocation ladder, RFQ/transport/planning agents, date-proposal validator, comms agent).
 * Values in payloads are illustrative; field names and behaviour come from that code.
 */

export type NodeType = 'ai' | 'human' | 'external' | 'exception' | 'state' | 'final';

export const NODE_TYPE_LABEL: Record<NodeType, string> = {
  ai: 'AI agent',
  human: 'Human decision',
  external: 'Pluggable provider',
  exception: 'Exception',
  state: 'Data or route',
  final: 'Outcome',
};

export type NodeId =
  | 'cust'
  | 'intake'
  | 'order'
  | 'orders'
  | 'inv'
  | 'gate'
  | 'stock'
  | 'full'
  | 'partial'
  | 'rfq'
  | 'sup'
  | 'pp'
  | 'logi'
  | 'flag'
  | 'dp'
  | 'review'
  | 'final';

export interface FlowNode {
  id: NodeId;
  type: NodeType;
  title: string;
  sub: string;
  x: number;
  y: number;
  w: number;
  h: number;
  summary: string;
  trigger: string;
  handsOffTo: string;
  code: string[];
  does: string[];
  reads: string[];
  writes: string[];
  guardrails: string[];
  failure: string[];
  payload: unknown;
}

export interface FlowEdge {
  id: string;
  from: NodeId;
  to: NodeId;
  d: string;
  dashed?: boolean;
  label?: { text: string; x: number; y: number };
}

export const ORCH_FRAME = { x: 14, y: 92, w: 740, h: 1050 };
export const VIEWBOX = { w: 768, h: 1152 };

export const ORCHESTRATOR = {
  title: 'Order orchestrator',
  sub: 'LangGraph state machine: case state, pauses and audit across every step',
  summary:
    'One consumer reads the order event outbox and drives each order through a deterministic state machine. It calls agents through a registry and records every call; it never decides stock, price or dates itself.',
  code: ['src/orchestrator/state_machine.py', 'src/orchestrator/consumer.py', 'src/orchestrator/registry.py'],
  states: [
    'received',
    'inventory_check',
    'awaiting_planner_approval',
    'needs_planner_attention',
    'inventory_resolved',
    'pending_other_agents',
    'provisional',
    'ready_for_review',
  ],
  does: [
    'received → inventory_check, then one of: awaiting_planner_approval, needs_planner_attention or inventory_resolved.',
    'inventory_resolved → pending_other_agents: each lot runs its own chain (RFQ, transport estimate, planning, transport plan).',
    'The date proposal then sets the final state: ready_for_review, provisional or needs_planner_attention.',
    'Each agent call is stored in scm.agent_calls with duration, status, LLM calls, tokens, cost and prompt policy version.',
    'Retries reuse earlier successful lot calls, so a re-run never duplicates work (E2E scenario 12).',
  ],
};

export const NODES: Record<NodeId, FlowNode> = {
  cust: {
    id: 'cust',
    type: 'state',
    title: 'Customer email',
    sub: 'Places order by mail',
    x: 40, y: 16, w: 220, h: 52,
    summary: 'A customer purchase order arrives by email. The raw message is kept unchanged as the audit source.',
    trigger: 'Customer action',
    handsOffTo: 'Intake watcher',
    code: ['src/mcp_servers/mail_server.py'],
    does: [
      'Example: AAA orders 50,000 back-case panels, requested for 15 Dec.',
      'Supplier replies and order changes arrive in the same mailbox; the intake watcher separates them.',
    ],
    reads: [],
    writes: ['inbound mail (raw)'],
    guardrails: ['The mailbox connector is read-only for intake.'],
    failure: ['The same email delivered twice is de-duplicated by the intake path.'],
    payload: null,
  },
  intake: {
    id: 'intake',
    type: 'ai',
    title: 'Intake watcher',
    sub: 'Pre-routes mail, opens the case',
    x: 40, y: 150, w: 220, h: 52,
    summary:
      'Polls the order mailbox. Supplier replies go to the supplier agent, changes to existing orders go to the order-change agent, and everything else goes to order intake.',
    trigger: 'Poller finds a new message',
    handsOffTo: 'Order intake agent (or supplier / order-change agent)',
    code: ['src/agent/pre_router.py', 'src/main.py'],
    does: [
      'Known supplier sender: routed to the supplier follow-up agent.',
      'Change or cancellation of an existing order: routed to the order-change agent, applied only after a person approves.',
      'Anything else goes to order intake, with few-shot examples from past human corrections of similar emails.',
    ],
    reads: ['suppliers', 'customer_orders', 'agent_feedback'],
    writes: ['change requests', 'supplier updates'],
    guardrails: ['Fail-open: if pre-routing errors, the email still continues down the normal intake path, so intake is never blocked.'],
    failure: ['Order change with no matching order: kept as "unmatched" until a person assigns it.'],
    payload: { route: 'order_intake', supplier_id: null, change_request_id: null, precedents_used: 2 },
  },
  order: {
    id: 'order',
    type: 'ai',
    title: 'Order intake agent',
    sub: 'Extracts AAA, 50,000 units, 15 Dec',
    x: 40, y: 236, w: 220, h: 52,
    summary:
      'Extracts customer, PO number, lines, quantities and requested date with an LLM, falls back to deterministic parsing, and scores every field.',
    trigger: 'Email routed to order intake',
    handsOffTo: 'Orders table',
    code: ['src/agent/graph.py', 'src/mcp_servers/document_server.py', 'src/mcp_servers/db_server.py'],
    does: [
      'Customer is matched only at a score of 0.86 or above (CUSTOMER_MATCH_THRESHOLD).',
      'Fields below 0.75 confidence (FIELD_REVIEW_CONFIDENCE) are flagged for a person to check.',
      'Attachments can be read with OCR when OCR_ENABLED is on.',
      'Unknown SKU becomes product_unmapped: the order pauses in needs_planner_attention until someone maps it.',
    ],
    reads: ['customers', 'products'],
    writes: ['customer_orders', 'customer_order_items'],
    guardrails: [
      'Instructions hidden in an email are treated as data, not followed (E2E scenario 14).',
      'Deterministic fallback when the LLM is unavailable; a circuit breaker reports degraded mode.',
    ],
    failure: ['Low-confidence customer match: the order is held for review instead of guessing.'],
    payload: {
      order_id: 'SO-DEMO-001',
      customer: 'AAA',
      customer_po_no: 'AAA/PO/2026/118',
      lines: [{ sku: 'BACK-PANEL', qty: 50000 }],
      requested_date: '2026-12-15',
      field_confidence: { customer: 0.97, qty: 0.99, requested_date: 0.93 },
    },
  },
  orders: {
    id: 'orders',
    type: 'state',
    title: 'Orders table + event outbox',
    sub: 'Insert enqueues an order event',
    x: 400, y: 236, w: 220, h: 52,
    summary:
      'A database trigger writes an event to scm.order_events. One orchestrator consumes this outbox, so agents never call each other directly.',
    trigger: 'Order inserted or amended',
    handsOffTo: 'Order orchestrator → Inventory agent',
    code: ['migrations/030_event_outbox.sql', 'src/orchestrator/consumer.py'],
    does: [
      'New order: order_received. Changed order: order_amended.',
      'Re-runs enter here too: supplier delays, rejected date proposals and donor reallocations.',
      'Events are claimed with a lease (ORCH_CLAIM_LEASE_SECONDS, default 900 s); an event left by a dead worker is retried.',
    ],
    reads: [],
    writes: ['scm.order_events'],
    guardrails: ['Every event carries a dedupe_key, so replaying an event does not create a second run.'],
    failure: ['Orchestrator crashes mid-run: the lease expires and another worker picks the event up.'],
    payload: { event_type: 'order_received', order_id: 'SO-DEMO-001', dedupe_key: 'order_received:SO-DEMO-001:1', plant_id: null },
  },
  inv: {
    id: 'inv',
    type: 'ai',
    title: 'Inventory agent',
    sub: '5-step allocation ladder',
    x: 40, y: 330, w: 220, h: 52,
    summary:
      'Takes each order line down the allocation ladder, L1 to L5, and splits it into lots. Free stock is reserved automatically; taking stock from another order needs a planner.',
    trigger: 'order_received / order_amended event',
    handsOffTo: 'One chain per lot: stock, build or purchase',
    code: ['src/engine/ladder.py', 'src/agent/inventory_agent.py', 'src/mcp_servers/inventory_server.py'],
    does: [
      'L1: free finished goods at the plant are reserved automatically (lot S1_free_fg).',
      'L2: finished goods held by lower-priority orders become a proposal for a planner (S2_fg_reallocation).',
      'L3: build from free raw material through the BOM, reserved automatically (S3_free_rm).',
      'L4: raw material held by other orders becomes a proposal for a planner (S4_rm_reallocation).',
      'L5: the rest is a purchase shortfall per material, rounded to MOQ (S5_purchase), handed to the RFQ agent.',
    ],
    reads: ['finished_goods_stock', 'inventory_stock', 'stock_reservations', 'bom_items', 'material_policies'],
    writes: ['fg_reservations', 'stock_reservations', 'scm.inventory_lots', 'scm.allocation_proposals'],
    guardrails: [
      'Tool-order guard: check_finished_goods → check_bom_availability → reserve_stock → get_inventory_result.',
      'Quantities and costs use exact decimal arithmetic.',
      'AUTO_APPROVE_MAX_VALUE = 0: reallocation is never automatic.',
      'A preemption is proposed only when the net saving is positive and above the minimum saving percentage.',
    ],
    failure: [
      'Stock moved between check and reserve: rows are locked in a fixed order and the reservation re-reads availability.',
      'Missing BOM or unmapped product: the order goes to needs_planner_attention instead of guessing.',
    ],
    payload: {
      overall_route: 'partial_material',
      plant_id: 'P01',
      lots: [
        { lot_id: 'LOT-A', source: 'S3_free_rm', qty: 25000, status: 'allocated', next_agents: ['transport', 'production_planning'] },
        {
          lot_id: 'LOT-B',
          source: 'S5_purchase',
          qty: 25000,
          status: 'rfq_shortfall',
          shortfalls: [{ material_id: 'MAT-0007', qty_short: 25000 }],
          next_agents: ['rfq', 'transport', 'production_planning'],
        },
      ],
    },
  },
  gate: {
    id: 'gate',
    type: 'human',
    title: 'Planner approval',
    sub: 'L2 / L4 reallocation proposals',
    x: 470, y: 326, w: 240, h: 48,
    summary:
      'Only a planner can let one order take stock reserved for another. The run pauses in awaiting_planner_approval; lots that do not depend on the proposal keep moving.',
    trigger: 'Ladder proposes an L2 or L4 move',
    handsOffTo: 'Approve: lot allocated. Reject: ladder re-runs without that step.',
    code: ['src/orchestrator/state_machine.py (resume_orchestration_for_decision)', 'src/services/allocation_approval.py'],
    does: [
      'Shows the donor orders, quantities and the delay cost saved.',
      'Approve: the lot becomes allocated and its chain starts; the donor order is re-checked.',
      'Reject: the step is skipped, soft reservations are released, and the ladder continues from the next step.',
      'Proposals expire; an expired proposal re-checks the order.',
    ],
    reads: ['scm.allocation_proposals', 'scm.allocation_conflicts'],
    writes: ['scm.allocation_proposals', 'scm.agent_calls (planner_approval)'],
    guardrails: ['ALLOW_HARD_REALLOCATION = false: stock already in production is never taken.'],
    failure: ['No decision before the proposal TTL: it expires and the order is re-checked.'],
    payload: { proposal_id: 'AP-7F31C2', ladder_step: 'L2', qty: 10000, donor_orders: ['SO-0412'], status: 'pending_approval' },
  },
  stock: {
    id: 'stock',
    type: 'state',
    title: 'Stock available',
    sub: 'S1 / S2 finished goods',
    x: 30, y: 430, w: 116, h: 48,
    summary: 'Finished goods cover the lot. No production: it ships after one handling day.',
    trigger: 'Lot source S1_free_fg or approved S2_fg_reallocation',
    handsOffTo: 'Logistics agent',
    code: ['src/orchestrator/state_machine.py (_dispatch_runnable_lots)'],
    does: ['Ready to ship = evaluation date + FG_HANDLING_DAYS (1 working day).', 'Goes straight to a transport plan.'],
    reads: ['finished_goods_stock'],
    writes: ['fg_reservations'],
    guardrails: [],
    failure: [],
    payload: { source: 'S1_free_fg', qty: 50000, ready_to_ship_date: '2026-12-05', next_agents: ['transport'] },
  },
  full: {
    id: 'full',
    type: 'state',
    title: 'Build from stock',
    sub: 'S3 / S4 raw material',
    x: 156, y: 430, w: 116, h: 48,
    summary: 'Raw material covers the lot. It is reserved, and the lot goes to production planning.',
    trigger: 'Lot source S3_free_rm or approved S4_rm_reallocation',
    handsOffTo: 'Logistics estimate → Production planning',
    code: ['src/orchestrator/state_machine.py (_dispatch_runnable_lots)'],
    does: ['Material ready = next working day.', 'Transport estimate sets the target finish, then planning schedules the build.'],
    reads: ['inventory_stock', 'bom_items'],
    writes: ['stock_reservations'],
    guardrails: [],
    failure: ['Reserved material becomes blocked or held for QC before planning: the order is re-checked.'],
    payload: { source: 'S3_free_rm', qty: 50000, material_ready_date: '2026-12-05', next_agents: ['transport', 'production_planning'] },
  },
  partial: {
    id: 'partial',
    type: 'state',
    title: 'Split order',
    sub: 'Lot A builds now, lot B buys',
    x: 400, y: 430, w: 220, h: 48,
    summary: 'Material covers only part of the order. What can be built starts now; the rest waits for suppliers. Each lot runs its own chain.',
    trigger: 'Ladder leaves an L5 purchase shortfall',
    handsOffTo: 'Lot A → Production planning; lot B → RFQ agent',
    code: ['src/engine/ladder.py', 'src/orchestrator/state_machine.py'],
    does: ['Lot A (S3_free_rm): material reserved, goes to planning at once.', 'Lot B (S5_purchase): shortfall per material goes to the RFQ agent.'],
    reads: ['inventory_stock', 'bom_items'],
    writes: ['stock_reservations', 'scm.inventory_lots'],
    guardrails: ['Lot B is flagged provisional: it assumes the buyer approves the purchase.'],
    failure: ['A shortfall material with no approved supplier: the RFQ agent returns no proposal and the lot is not achievable.'],
    payload: { lots: [{ lot_id: 'LOT-A', source: 'S3_free_rm', qty: 25000 }, { lot_id: 'LOT-B', source: 'S5_purchase', qty: 25000, flags: ['provisional'] }] },
  },
  rfq: {
    id: 'rfq',
    type: 'ai',
    title: 'RFQ agent',
    sub: 'Recommends suppliers for lot B',
    x: 410, y: 520, w: 200, h: 52,
    summary:
      'Ranks approved, non-high-risk suppliers for each shortfall material and recommends one. Arrival dates come from historical P80 lead times, computed by code.',
    trigger: 'S5_purchase lot',
    handsOffTo: 'Logistics estimate → Production planning (material-ready date)',
    code: ['src/agents/rfq/agent.py', 'src/agents/rfq/candidates.py', 'src/agents/rfq/verifier.py', 'src/agents/rfq/lead_time_model.py'],
    does: [
      'Baseline score = 35% cost + 30% lead time + 25% reliability + 10% risk (weights in scm.date_parameters).',
      'Order quantity is rounded up to MOQ; buying more than 2× the need is flagged.',
      'Agentic mode: the LLM may choose a supplier other than rank 1 only with a reason code; a verifier checks it and allows 2 repairs.',
      'Material ready = latest supplier arrival + 1 inbound QC day.',
    ],
    reads: ['supplier_materials', 'supplier_scorecards', 'supplier_risk_assessments', 'purchase history'],
    writes: ['scm.rfq_recommendations'],
    guardrails: [
      'Never invents dates, quantities or prices.',
      'Every number in the rationale must appear in the candidate data.',
      'Supplier names and notes are treated as untrusted data.',
      'No silent switch between agentic and deterministic mode (RFQ_MODE).',
    ],
    failure: [
      'No eligible supplier: status is not proposed, so the lot is not achievable (E2E scenario 8).',
      'Several materials: the latest arrival sets the material-ready date (E2E scenario 9).',
    ],
    payload: {
      status: 'proposed',
      material_ready_date: '2026-12-08',
      recommendations: [{ material_id: 'MAT-0007', supplier_id: 'SUP-0014', order_qty: 25000, reason_code: null, baseline_rank: 1 }],
      confidence: 'medium',
    },
  },
  sup: {
    id: 'sup',
    type: 'ai',
    title: 'Supplier agent',
    sub: 'Follows up POs, reads replies',
    x: 410, y: 615, w: 200, h: 52,
    summary:
      'After a buyer raises the PO, it drafts follow-ups for unconfirmed lines and turns supplier emails into ETA changes, delays and confirmations for a buyer to apply.',
    trigger: 'Open PO lines due soon; email from a known supplier',
    handsOffTo: 'Buyer; an applied ETA change re-checks affected orders',
    code: ['src/agents/suppliers/agent.py'],
    does: [
      'Drafts follow-ups for open PO lines due soon with no confirmation (a person approves the send).',
      'Parses supplier replies into quote, ETA change, delay or confirmation.',
      'Applying an ETA change writes it to the PO record; a database trigger re-checks every order that uses the material.',
      'The original promise date stays on the PO line, so supplier on-time statistics stay correct.',
    ],
    reads: ['purchase_orders', 'purchase_order_lines', 'suppliers'],
    writes: ['supplier_delay_events', 'supplier updates (pending buyer)', 'outbound drafts'],
    guardrails: ['Nothing is applied until a buyer accepts the update.'],
    failure: ['Reply without a PO reference: still triggers a material-level re-check, flagged for the buyer.'],
    payload: { update_type: 'eta_change', po_id: 'PO-001233', material_id: 'MAT-0007', new_eta: '2026-12-11', status: 'pending_buyer' },
  },
  pp: {
    id: 'pp',
    type: 'external',
    title: 'Production planning',
    sub: 'Capacity check per lot',
    x: 170, y: 720, w: 300, h: 56,
    summary:
      'A pluggable planning provider. Today it is a built-in capacity planner (dummy or finite-capacity); the planning team’s system can replace it without changing the orchestrator.',
    trigger: 'Lot with a material-ready date',
    handsOffTo: 'Logistics agent (plan), or Needs planner attention',
    code: ['src/agents/planning/provider.py', 'src/agents/planning/finite_capacity.py'],
    does: [
      'Input per lot: material-ready date and target finish (requested date − transit days − 1 post-production day).',
      'Books tentative load on the bottleneck work centre, Monday to Saturday.',
      'Returns a planned finish, or not_achievable with the earliest feasible finish.',
      'A second order sees the first order’s tentative load (E2E scenario 7).',
    ],
    reads: ['capacity_calendar', 'work_centers', 'scm.product_routings'],
    writes: ['scm.planning_results', 'tentative planning load'],
    guardrails: ['PLANNING_PROVIDER selects dummy or finite_capacity; the interface stays the same.'],
    failure: ['Not enough capacity before the target date: status not_achievable (E2E scenario 6).'],
    payload: {
      results: [{ lot_id: 'LOT-B', status: 'achievable', material_ready_date: '2026-12-08', target_finish_date: '2026-12-11', planned_finish_date: '2026-12-11' }],
    },
  },
  logi: {
    id: 'logi',
    type: 'ai',
    title: 'Logistics agent',
    sub: 'P80 transit estimate and plan',
    x: 170, y: 815, w: 200, h: 52,
    summary: 'Estimates transit time from historical shipment and proof-of-delivery data, then plans dispatch and delivery for each lot.',
    trigger: 'Ready-to-ship date (stock) or planned finish (build)',
    handsOffTo: 'Date proposal',
    code: ['src/agents/transport/agent.py', 'src/agents/transport/stats_model.py'],
    does: [
      'Estimate mode: P80 transit days, used to set the planning target.',
      'Plan mode: dispatch on the ready-to-ship date (finish + 1 day); delivery = dispatch + transit.',
      'Fewer than 5 historical samples lowers confidence and records the basis (E2E scenario 15).',
    ],
    reads: ['shipments', 'proof_of_delivery', 'carriers', 'customers'],
    writes: ['scm.transport_plans'],
    guardrails: ['Idempotent per request_id: a retry returns the same plan.'],
    failure: ['Missing destination: falls back to the customer address (E2E scenario 11).'],
    payload: { mode: 'plan', lot_id: 'LOT-B', ready_to_ship_date: '2026-12-12', transit_days_p80: 1.6, transit_days_used: 2, delivery_date: '2026-12-15', confidence: 'high' },
  },
  flag: {
    id: 'flag',
    type: 'exception',
    title: 'Needs planner attention',
    sub: 'Not achievable or a rule failed',
    x: 500, y: 815, w: 220, h: 52,
    summary: 'Raised when a lot cannot meet its date, an agent stage fails, a product is unmapped, or a date rule fails. A person decides; the agents do not.',
    trigger: 'not_achievable lot, failed stage, or validator error',
    handsOffTo: 'Planner (revise date, partial shipment, or re-run)',
    code: ['src/orchestrator/date_proposal.py', 'src/agents/risk/monitor.py'],
    does: [
      'Records the reason and the earliest feasible dates.',
      'The planner can offer a revised date or a partial shipment; a change re-runs the order.',
      'The risk monitor can draft a delay alert for a person to send.',
    ],
    reads: ['scm.order_date_proposals', 'scm.planning_results'],
    writes: ['scm.order_date_proposals (needs_planner_attention)', 'risk alerts'],
    guardrails: ['The system never sends a new date to the customer on its own.'],
    failure: ['Alert left open: the risk monitor keeps it open until the condition clears.'],
    payload: { status: 'needs_planner_attention', critical_stage: 'production_planning', earliest_feasible_finish_date: '2026-12-18', complete_delivery_date: '2026-12-21', days_late: 6 },
  },
  dp: {
    id: 'dp',
    type: 'state',
    title: 'Date proposal',
    sub: 'Checked by 6 integrity rules',
    x: 150, y: 905, w: 260, h: 52,
    summary: 'Combines the lots into first and complete delivery dates, then checks them with 6 deterministic rules before anyone sees them.',
    trigger: 'All runnable lots have dates',
    handsOffTo: 'Planner review, or Needs planner attention',
    code: ['src/orchestrator/date_proposal.py', 'src/orchestrator/validator.py'],
    does: [
      'Rule 1: every lot is complete, with no failed stage and no missing result.',
      'Rule 2: every date is on or after today and in order within each lot.',
      'Rule 3: stages agree (RFQ covers the shortfall; planning used the RFQ date; ship = finish + 1 day).',
      'Rule 4: schedule and dispatch dates fall Monday to Saturday.',
      'Rule 5: reallocated lots carry an approved proposal and a donor audit.',
      'Rule 6: confidence equals the weakest stage; purchase lots are provisional; days late is consistent.',
    ],
    reads: ['scm.inventory_lots', 'scm.rfq_recommendations', 'scm.planning_results', 'scm.transport_plans'],
    writes: ['scm.order_date_proposals'],
    guardrails: ['Status: ready_for_review, provisional (has purchase lots) or needs_planner_attention.'],
    failure: ['Any rule fails: the proposal goes to needs_planner_attention instead of review.'],
    payload: {
      proposal_id: 'DP-4C1E9A20B7',
      status: 'provisional',
      first_delivery_date: '2026-12-12',
      complete_delivery_date: '2026-12-15',
      requested_date: '2026-12-15',
      meets_request: true,
      days_late: 0,
      confidence: 'medium',
      critical_stage: 'rfq:MAT-0007',
      rule_results: {
        rule_1_conservation_and_completeness: 'PASS',
        rule_2_chronology_and_horizon: 'PASS',
        rule_3_cross_stage_consistency: 'PASS',
        rule_4_working_days_mon_sat: 'PASS',
        rule_5_reallocation_and_donor_audit: 'PASS',
        rule_6_confidence_provisional_request_fit: 'PASS',
      },
    },
  },
  review: {
    id: 'review',
    type: 'human',
    title: 'Planner reviews the date',
    sub: 'Confirm or reject',
    x: 150, y: 990, w: 260, h: 52,
    summary:
      'A planner confirms or rejects the proposal. Confirming does not overwrite the order’s promised date by itself; rejecting releases the tentative planning load and re-runs the order.',
    trigger: 'Proposal ready_for_review or provisional',
    handsOffTo: 'Confirm: promise draft. Reject: re-run.',
    code: ['src/orchestrator/date_proposal.py (confirm / reject)', 'src/api_v1/proposals.py'],
    does: [
      'Value limits per role: planner up to ₹5,00,000; senior planner up to ₹50,00,000 (APPROVAL_LIMIT_*).',
      'Reject supersedes the proposal and enqueues a re-run event (E2E scenario 13).',
    ],
    reads: ['scm.order_date_proposals'],
    writes: ['scm.order_date_proposals (confirmed / rejected)', 'domain events'],
    guardrails: ['Only an authorised user can confirm, through the API.'],
    failure: [],
    payload: { action: 'confirm', proposal_id: 'DP-4C1E9A20B7', decided_by: 'planner@plant-p01' },
  },
  final: {
    id: 'final',
    type: 'final',
    title: 'Promise to customer',
    sub: 'Comms agent drafts, a person sends',
    x: 130, y: 1072, w: 300, h: 52,
    summary:
      'The communications agent drafts the promise from database facts. Optional LLM polish must pass a grounding check, and a person approves the send.',
    trigger: 'date.confirmed event',
    handsOffTo: 'Customer reply on the original thread',
    code: ['src/agents/communications/agent.py', 'src/agents/communications/grounding.py'],
    does: [
      'Facts come only from the database, never from LLM recall.',
      'Any date or number in the LLM text that is not in the facts rejects it; the template is used instead.',
      'Edits a person makes before sending are saved as feedback.',
    ],
    reads: ['customer_orders', 'scm.order_date_proposals'],
    writes: ['communication drafts', 'outbound_messages'],
    guardrails: ['COMMS_AUTO_SEND must stay false in production.', 'One draft per kind, order and version: event replays do not duplicate it.'],
    failure: ['Customer changes quantity or date: the order-change agent proposes the change; once applied, the order re-runs.'],
    payload: { kind: 'delivery_promise', order_id: 'SO-DEMO-001', generator: 'template+llm_grounded', status: 'pending_approval' },
  },
};

export const EDGES: FlowEdge[] = [
  { id: 'e1', from: 'cust', to: 'intake', d: 'M150 68V150' },
  { id: 'e2', from: 'intake', to: 'order', d: 'M150 202V236' },
  { id: 'e3', from: 'order', to: 'orders', d: 'M260 262H400', label: { text: 'writes order', x: 296, y: 254 } },
  { id: 'e4', from: 'orders', to: 'inv', d: 'M510 288V308H150V330', label: { text: 'event → orchestrator', x: 290, y: 302 } },
  { id: 'eg1', from: 'inv', to: 'gate', d: 'M260 340H470', label: { text: 'L2 / L4 proposal', x: 300, y: 334 } },
  { id: 'eg2', from: 'gate', to: 'inv', d: 'M470 364H260', dashed: true, label: { text: 'approved: lot allocated', x: 300, y: 378 } },
  { id: 'e5s', from: 'inv', to: 'stock', d: 'M88 382V430' },
  { id: 'e5f', from: 'inv', to: 'full', d: 'M214 382V430' },
  { id: 'e5p', from: 'inv', to: 'partial', d: 'M244 382V404H510V430', label: { text: 'L5 shortfall', x: 420, y: 398 } },
  { id: 'e6', from: 'stock', to: 'logi', d: 'M88 478V841H170', label: { text: 'ship from stock', x: 96, y: 700 } },
  { id: 'e7', from: 'full', to: 'pp', d: 'M214 478V720', label: { text: 'build', x: 222, y: 600 } },
  { id: 'e8', from: 'partial', to: 'pp', d: 'M400 454H300V720', label: { text: 'lot A: build now', x: 306, y: 500 } },
  { id: 'e9', from: 'partial', to: 'rfq', d: 'M510 478V520', label: { text: 'lot B shortfall', x: 518, y: 503 } },
  { id: 'e10', from: 'rfq', to: 'sup', d: 'M510 572V615', label: { text: 'buyer raises PO', x: 518, y: 598 } },
  { id: 'e11', from: 'sup', to: 'rfq', d: 'M610 641H644V546H610', dashed: true, label: { text: 'ETA change:\nre-check', x: 650, y: 588 } },
  { id: 'e12', from: 'rfq', to: 'pp', d: 'M410 546H360V720', label: { text: 'lot B: material-ready date', x: 366, y: 704 } },
  { id: 'e13', from: 'pp', to: 'logi', d: 'M270 776V815', label: { text: 'planned finish', x: 278, y: 800 } },
  { id: 'e14', from: 'pp', to: 'flag', d: 'M440 776V841H500', label: { text: 'not achievable', x: 448, y: 800 } },
  { id: 'e15', from: 'logi', to: 'dp', d: 'M270 867V905' },
  { id: 'e16', from: 'dp', to: 'flag', d: 'M410 931H610V867', label: { text: 'a rule fails', x: 470, y: 925 } },
  { id: 'e17', from: 'dp', to: 'review', d: 'M280 957V990' },
  { id: 'e18', from: 'review', to: 'final', d: 'M280 1042V1072', label: { text: 'confirmed', x: 288, y: 1061 } },
  { id: 'e19', from: 'review', to: 'orders', d: 'M410 1016H742V262H620', dashed: true, label: { text: 'rejected: supersede and re-run', x: 470, y: 1010 } },
];

// ---------------------------------------------------------------------------
// Scenarios
// ---------------------------------------------------------------------------

export interface ChoiceOption {
  id: string;
  label: string;
  tone: 'approve' | 'reject';
  steps: FlowStep[];
}

export interface FlowStep {
  node: NodeId;
  edges: string[];
  text: string;
  state?: string;
  payload?: unknown;
  choice?: { question: string; options: ChoiceOption[] };
}

export interface Scenario {
  id: string;
  label: string;
  blurb: string;
  scenarioRef: string;
  steps: FlowStep[];
}

const intakeSteps = (qty: string, requested: string): FlowStep[] => [
  { node: 'cust', edges: [], text: `AAA emails a purchase order for ${qty} back-case panels, requested for ${requested}.` },
  { node: 'intake', edges: ['e1'], text: 'The intake watcher sees a new email from a customer, not a supplier, and not a change to an existing order. It routes it to order intake.' },
  { node: 'order', edges: ['e2'], text: 'The order intake agent extracts the customer, item, quantity and date, each with a confidence score. All fields clear the 0.75 review threshold.' },
  { node: 'orders', edges: ['e3'], state: 'received', text: 'The order is written. A database trigger puts an order_received event in the outbox, and the orchestrator claims it.' },
];

const rejectTail: FlowStep[] = [
  {
    node: 'orders',
    edges: ['e19'],
    state: 'received',
    text: 'The proposal is superseded and its tentative planning load released. A re-run event goes back into the outbox, and the agents compute a fresh proposal.',
  },
];

const reviewSteps = (dpPayload: unknown, confirmText: string): FlowStep[] => [
  {
    node: 'review',
    edges: ['e17'],
    text: 'The proposal waits for a planner. Nothing reaches the customer until a person confirms it.',
    choice: {
      question: 'You are the planner. Confirm this delivery date?',
      options: [
        {
          id: 'confirm',
          label: 'Confirm date',
          tone: 'approve',
          steps: [{ node: 'final', edges: ['e18'], text: confirmText, payload: NODES.final.payload }],
        },
        { id: 'reject', label: 'Reject', tone: 'reject', steps: rejectTail },
      ],
    },
    payload: dpPayload,
  },
];

const dpPayload = (over: Record<string, unknown>) => ({ ...(NODES.dp.payload as Record<string, unknown>), ...over });

export const SCENARIOS: Scenario[] = [
  {
    id: 'split',
    label: 'Split: AAA 25k / 25k',
    blurb: 'Material covers half the order. Lot A builds now; lot B is bought, then built.',
    scenarioRef: 'E2E scenarios 2 and 4 (S3 + S5)',
    steps: [
      ...intakeSteps('50,000', '15 Dec'),
      {
        node: 'inv',
        edges: ['e4'],
        state: 'inventory_check',
        text: 'The inventory agent walks the ladder. No finished goods (L1, L2). Free raw material builds 25,000 (L3). The other 25,000 is a purchase shortfall (L5).',
        payload: NODES.inv.payload,
      },
      { node: 'partial', edges: ['e5p'], state: 'inventory_resolved', text: 'The order splits into two lots that run independently: lot A (S3_free_rm) and lot B (S5_purchase, flagged provisional).' },
      {
        node: 'pp',
        edges: ['e8'],
        state: 'pending_other_agents',
        text: 'Lot A goes straight to production planning with material ready tomorrow. It is planned to finish 9 Dec.',
        payload: { results: [{ lot_id: 'LOT-A', status: 'achievable', material_ready_date: '2026-12-05', planned_finish_date: '2026-12-09' }] },
      },
      {
        node: 'rfq',
        edges: ['e9'],
        text: 'The RFQ agent ranks approved suppliers for MAT-0007. SUP-0014 ranks first on cost, lead time, reliability and risk. Its P80 arrival is 7 Dec, so material is ready 8 Dec after a QC day.',
        payload: NODES.rfq.payload,
      },
      {
        node: 'pp',
        edges: ['e12'],
        text: 'Lot B is planned against the RFQ material-ready date (8 Dec) and a target finish of 11 Dec. Capacity allows it.',
        payload: NODES.pp.payload,
      },
      {
        node: 'logi',
        edges: ['e13'],
        text: 'The logistics agent plans both lots from P80 transit history: lot A arrives 12 Dec and lot B arrives 15 Dec.',
        payload: NODES.logi.payload,
      },
      {
        node: 'dp',
        edges: ['e15'],
        state: 'provisional',
        text: 'The proposal says first delivery 12 Dec, complete delivery 15 Dec, which meets the request. All 6 rules pass. It is provisional because lot B assumes the buyer approves the purchase.',
        payload: NODES.dp.payload,
      },
      ...reviewSteps(NODES.dp.payload, 'The communications agent drafts one promise to AAA with both lot dates. A person reviews and sends it on the original email thread.'),
    ],
  },
  {
    id: 'stock',
    label: 'Stock available',
    blurb: 'Finished goods cover the whole order: no production, ship from stock.',
    scenarioRef: 'E2E scenario 1 (S1)',
    steps: [
      ...intakeSteps('50,000', '15 Dec'),
      {
        node: 'inv',
        edges: ['e4'],
        state: 'inventory_check',
        text: 'L1: 50,000 free finished goods at plant P01. They are reserved automatically; nothing else on the ladder is needed.',
        payload: { overall_route: 'stock_available', lots: [{ lot_id: 'LOT-A', source: 'S1_free_fg', qty: 50000, status: 'allocated', next_agents: ['transport'] }] },
      },
      { node: 'stock', edges: ['e5s'], state: 'inventory_resolved', text: 'Ready to ship after one handling day: 5 Dec.', payload: NODES.stock.payload },
      {
        node: 'logi',
        edges: ['e6'],
        state: 'pending_other_agents',
        text: 'The logistics agent plans dispatch on 5 Dec. P80 transit is 2 working days, so delivery is 8 Dec.',
        payload: { mode: 'plan', lot_id: 'LOT-A', ready_to_ship_date: '2026-12-05', transit_days_used: 2, delivery_date: '2026-12-08', confidence: 'high' },
      },
      {
        node: 'dp',
        edges: ['e15'],
        state: 'ready_for_review',
        text: 'Delivery on 8 Dec is a week early. All 6 rules pass, and with no purchase lot the status is ready_for_review.',
        payload: dpPayload({ status: 'ready_for_review', first_delivery_date: '2026-12-08', complete_delivery_date: '2026-12-08', confidence: 'high', critical_stage: 'transport' }),
      },
      ...reviewSteps(
        dpPayload({ status: 'ready_for_review', complete_delivery_date: '2026-12-08' }),
        'The communications agent drafts the promise for 8 Dec. A person approves the send.',
      ),
    ],
  },
  {
    id: 'full',
    label: 'Build from stock',
    blurb: 'No finished goods, but raw material covers every unit.',
    scenarioRef: 'E2E scenario 3 (S3)',
    steps: [
      ...intakeSteps('50,000', '15 Dec'),
      {
        node: 'inv',
        edges: ['e4'],
        state: 'inventory_check',
        text: 'L1 and L2 find no finished goods. L3: free raw material builds all 50,000 through the BOM, so it is reserved.',
        payload: { overall_route: 'full_material', lots: [{ lot_id: 'LOT-A', source: 'S3_free_rm', qty: 50000, status: 'allocated', next_agents: ['transport', 'production_planning'] }] },
      },
      { node: 'full', edges: ['e5f'], state: 'inventory_resolved', text: 'Material is ready on the next working day, 5 Dec.', payload: NODES.full.payload },
      {
        node: 'pp',
        edges: ['e7'],
        state: 'pending_other_agents',
        text: 'Transport estimates 2 transit days, so planning must finish by 11 Dec. The capacity planner books the bottleneck and finishes 11 Dec.',
        payload: { results: [{ lot_id: 'LOT-A', status: 'achievable', material_ready_date: '2026-12-05', target_finish_date: '2026-12-11', planned_finish_date: '2026-12-11' }] },
      },
      {
        node: 'logi',
        edges: ['e13'],
        text: 'Ready to ship 12 Dec (finish + 1 day). Delivery on 15 Dec.',
        payload: { mode: 'plan', lot_id: 'LOT-A', ready_to_ship_date: '2026-12-12', transit_days_used: 2, delivery_date: '2026-12-15' },
      },
      {
        node: 'dp',
        edges: ['e15'],
        state: 'ready_for_review',
        text: 'Complete delivery 15 Dec meets the request exactly. All 6 rules pass.',
        payload: dpPayload({ status: 'ready_for_review', first_delivery_date: '2026-12-15', critical_stage: 'production_planning', confidence: 'high' }),
      },
      ...reviewSteps(dpPayload({ status: 'ready_for_review' }), 'The communications agent drafts the promise for 15 Dec. A person approves the send.'),
    ],
  },
  {
    id: 'realloc',
    label: 'Reallocation: planner decides',
    blurb: 'Half the finished goods are free; the rest are held by a lower-priority order.',
    scenarioRef: 'E2E scenario 10 (S1 + S2)',
    steps: [
      ...intakeSteps('20,000', '10 Dec'),
      {
        node: 'inv',
        edges: ['e4'],
        state: 'inventory_check',
        text: 'L1 reserves 10,000 free finished goods. L2 finds 10,000 more held by order SO-0412, which has slack. Taking them saves more delay cost than it creates, so the agent proposes the move. It does not take the stock.',
        payload: {
          overall_route: 'allocated_pending_approval',
          lots: [
            { lot_id: 'LOT-A', source: 'S1_free_fg', qty: 10000, status: 'allocated' },
            { lot_id: 'LOT-B', source: 'S2_fg_reallocation', qty: 10000, status: 'pending_planner_approval', proposal_id: 'AP-7F31C2', donor_orders: ['SO-0412'] },
          ],
        },
      },
      {
        node: 'gate',
        edges: ['eg1'],
        state: 'awaiting_planner_approval',
        text: 'The run pauses for lot B only. Lot A (free stock) keeps moving toward dispatch in the background.',
        payload: NODES.gate.payload,
        choice: {
          question: 'You are the planner. Let this order take 10,000 units reserved for SO-0412?',
          options: [
            {
              id: 'approve',
              label: 'Approve reallocation',
              tone: 'approve',
              steps: [
                { node: 'inv', edges: ['eg2'], state: 'inventory_resolved', text: 'Lot B becomes allocated (flag reallocation_approved). SO-0412 is queued for a re-check so it gets new supply.' },
                { node: 'stock', edges: ['e5s'], text: 'Both lots are finished goods: ready to ship 5 Dec.' },
                {
                  node: 'logi',
                  edges: ['e6'],
                  state: 'pending_other_agents',
                  text: 'Both lots ship 5 Dec and arrive 8 Dec.',
                  payload: { mode: 'plan', lot_id: 'LOT-B', ready_to_ship_date: '2026-12-05', delivery_date: '2026-12-08' },
                },
                {
                  node: 'dp',
                  edges: ['e15'],
                  state: 'ready_for_review',
                  text: 'Rule 5 checks that lot B carries the approved proposal and a donor audit for SO-0412. All rules pass.',
                  payload: dpPayload({ status: 'ready_for_review', first_delivery_date: '2026-12-08', complete_delivery_date: '2026-12-08', requested_date: '2026-12-10', critical_stage: 'transport', confidence: 'high' }),
                },
                ...reviewSteps(dpPayload({ status: 'ready_for_review', complete_delivery_date: '2026-12-08' }), 'The promise for 8 Dec is drafted for a person to send.'),
              ],
            },
            {
              id: 'reject',
              label: 'Reject',
              tone: 'reject',
              steps: [
                {
                  node: 'inv',
                  edges: ['e4'],
                  state: 'inventory_check',
                  text: 'L2 is skipped. Soft reservations are released and the ladder re-runs: L3 builds the remaining 10,000 from free raw material.',
                  payload: {
                    overall_route: 'mixed',
                    skipped_steps: ['AP-7F31C2', 'L2'],
                    lots: [
                      { lot_id: 'LOT-A', source: 'S1_free_fg', qty: 10000 },
                      { lot_id: 'LOT-B', source: 'S3_free_rm', qty: 10000 },
                    ],
                  },
                },
                { node: 'full', edges: ['e5f'], state: 'inventory_resolved', text: 'Lot B is now a build lot. SO-0412 keeps its stock.' },
                {
                  node: 'pp',
                  edges: ['e7'],
                  state: 'pending_other_agents',
                  text: 'Lot B must finish by 7 Dec to arrive 10 Dec. Planning finishes it 7 Dec.',
                  payload: { results: [{ lot_id: 'LOT-B', status: 'achievable', planned_finish_date: '2026-12-07' }] },
                },
                { node: 'logi', edges: ['e13'], text: 'Lot A arrives 8 Dec; lot B arrives 10 Dec.' },
                {
                  node: 'dp',
                  edges: ['e15'],
                  state: 'ready_for_review',
                  text: 'Complete delivery 10 Dec still meets the request, without taking another customer’s stock.',
                  payload: dpPayload({ status: 'ready_for_review', first_delivery_date: '2026-12-08', complete_delivery_date: '2026-12-10', requested_date: '2026-12-10' }),
                },
                ...reviewSteps(dpPayload({ status: 'ready_for_review', complete_delivery_date: '2026-12-10' }), 'The promise for 10 Dec is drafted for a person to send.'),
              ],
            },
          ],
        },
      },
    ],
  },
  {
    id: 'delay',
    label: 'Supplier late: re-check',
    blurb: 'A supplier pushes its ETA after the PO; affected orders re-run automatically.',
    scenarioRef: 'Supplier agent + supplier_delay re-check',
    steps: [
      ...intakeSteps('50,000', '15 Dec'),
      { node: 'inv', edges: ['e4'], state: 'inventory_check', text: 'As in the split scenario: lot A builds 25,000 now, lot B is a 25,000 purchase shortfall.', payload: NODES.inv.payload },
      { node: 'partial', edges: ['e5p'], state: 'inventory_resolved', text: 'Lot B goes to the RFQ agent.' },
      { node: 'rfq', edges: ['e9'], state: 'pending_other_agents', text: 'SUP-0014 is recommended with material ready 8 Dec. The first proposal meets 15 Dec, and the buyer raises the PO.', payload: NODES.rfq.payload },
      {
        node: 'sup',
        edges: ['e10'],
        text: 'Two days later SUP-0014 emails that MAT-0007 will arrive 11 Dec. The supplier agent parses it as an ETA change and queues it. The buyer applies it, which writes it to the PO record.',
        payload: NODES.sup.payload,
      },
      {
        node: 'rfq',
        edges: ['e11'],
        state: 'inventory_check',
        text: 'A database trigger re-checks every order that uses MAT-0007. This order re-runs, and material for lot B is now ready 12 Dec.',
        payload: { ...(NODES.rfq.payload as Record<string, unknown>), material_ready_date: '2026-12-12' },
      },
      {
        node: 'pp',
        edges: ['e12'],
        state: 'pending_other_agents',
        text: 'Lot B can now finish 15 Dec at the earliest, past its target of 11 Dec. Planning reports not_achievable with the earliest feasible finish.',
        payload: { results: [{ lot_id: 'LOT-B', status: 'not_achievable', target_finish_date: '2026-12-11', earliest_feasible_finish_date: '2026-12-15' }] },
      },
      {
        node: 'flag',
        edges: ['e14'],
        state: 'needs_planner_attention',
        text: 'The proposal goes to needs_planner_attention: complete delivery 18 Dec, 3 days late. The planner decides whether to offer AAA a revised date or a partial shipment of lot A; the risk monitor can draft a delay alert.',
        payload: { ...(NODES.flag.payload as Record<string, unknown>), earliest_feasible_finish_date: '2026-12-15', days_late: 3 },
      },
    ],
  },
  {
    id: 'nofeas',
    label: 'Not achievable',
    blurb: 'Supplier lead time is too long for the requested date.',
    scenarioRef: 'E2E scenario 5 (S5, material late)',
    steps: [
      ...intakeSteps('50,000', '15 Dec'),
      { node: 'inv', edges: ['e4'], state: 'inventory_check', text: 'Lot A builds 25,000 now; lot B is a 25,000 purchase shortfall.', payload: NODES.inv.payload },
      { node: 'partial', edges: ['e5p'], state: 'inventory_resolved', text: 'Lot B goes to the RFQ agent.' },
      {
        node: 'rfq',
        edges: ['e9'],
        state: 'pending_other_agents',
        text: 'Every eligible supplier’s P80 arrival is 14 Dec or later. The best option makes material ready 15 Dec. The agent picks it and records reason_code meets_need_by_only_option for the trade-off.',
        payload: { ...(NODES.rfq.payload as Record<string, unknown>), material_ready_date: '2026-12-15', confidence: 'low' },
      },
      {
        node: 'pp',
        edges: ['e12'],
        text: 'Target finish is 11 Dec, but material arrives 15 Dec. Planning returns not_achievable; earliest feasible finish is 18 Dec.',
        payload: { results: [{ lot_id: 'LOT-B', status: 'not_achievable', target_finish_date: '2026-12-11', earliest_feasible_finish_date: '2026-12-18' }] },
      },
      {
        node: 'flag',
        edges: ['e14'],
        state: 'needs_planner_attention',
        text: 'The order needs planner attention. No date goes to the customer automatically; a person chooses between a revised date (21 Dec) and shipping lot A first.',
        payload: NODES.flag.payload,
      },
    ],
  },
];

export interface ResolvedPath {
  steps: FlowStep[];
  /** Index (in `steps`) of a choice that has not been answered yet, or null. */
  openChoiceAt: number | null;
}

/** Flattens a scenario into its walked path given the choices made so far. */
export function resolvePath(steps: FlowStep[], decisions: string[]): ResolvedPath {
  const out: FlowStep[] = [];
  let list = steps;
  let d = 0;
  let i = 0;
  while (i < list.length) {
    const step = list[i];
    out.push(step);
    if (step.choice) {
      const picked = decisions[d] ? step.choice.options.find((o) => o.id === decisions[d]) : undefined;
      if (!picked) return { steps: out, openChoiceAt: out.length - 1 };
      d += 1;
      list = picked.steps;
      i = 0;
      continue;
    }
    i += 1;
  }
  return { steps: out, openChoiceAt: null };
}

// ---------------------------------------------------------------------------
// Allocation ladder playground (simplified src/engine/ladder.py)
// ---------------------------------------------------------------------------

export interface LadderInput {
  qty: number;
  freeFg: number;
  donorFg: number;
  freeRmBuildable: number;
  donorRmBuildable: number;
}

export type LotSource = 'S1_free_fg' | 'S2_fg_reallocation' | 'S3_free_rm' | 'S4_rm_reallocation' | 'S5_purchase';

export interface LadderStep {
  step: 'L1' | 'L2' | 'L3' | 'L4' | 'L5';
  label: string;
  source: LotSource;
  qty: number;
  status: 'auto_reserved' | 'pending_approval' | 'rfq_shortfall' | 'none';
  nextAgents: string[];
}

export interface LadderResult {
  steps: LadderStep[];
  route: string;
}

const LADDER_DEF: { step: LadderStep['step']; label: string; source: LotSource; key: keyof LadderInput | null; status: LadderStep['status']; nextAgents: string[] }[] = [
  { step: 'L1', label: 'Free finished goods', source: 'S1_free_fg', key: 'freeFg', status: 'auto_reserved', nextAgents: ['transport'] },
  { step: 'L2', label: 'Finished goods from other orders', source: 'S2_fg_reallocation', key: 'donorFg', status: 'pending_approval', nextAgents: ['transport'] },
  { step: 'L3', label: 'Build from free raw material', source: 'S3_free_rm', key: 'freeRmBuildable', status: 'auto_reserved', nextAgents: ['transport', 'production_planning'] },
  { step: 'L4', label: 'Build from other orders’ material', source: 'S4_rm_reallocation', key: 'donorRmBuildable', status: 'pending_approval', nextAgents: ['transport', 'production_planning'] },
  { step: 'L5', label: 'Purchase the shortfall', source: 'S5_purchase', key: null, status: 'rfq_shortfall', nextAgents: ['rfq', 'transport', 'production_planning'] },
];

const clean = (n: number) => (Number.isFinite(n) && n > 0 ? Math.floor(n) : 0);

/** Walks L1→L5 for one order line, the way the inventory agent splits it into lots. */
export function computeLadder(input: LadderInput): LadderResult {
  let remaining = clean(input.qty);
  const steps: LadderStep[] = LADDER_DEF.map((def) => {
    const available = def.key === null ? remaining : clean(input[def.key]);
    const take = Math.min(remaining, available);
    remaining -= take;
    return { step: def.step, label: def.label, source: def.source, qty: take, status: take > 0 ? def.status : 'none', nextAgents: def.nextAgents };
  });

  const qtyOf = (s: LadderStep['step']) => steps.find((x) => x.step === s)?.qty ?? 0;
  const fg = qtyOf('L1') + qtyOf('L2');
  const build = qtyOf('L3') + qtyOf('L4');
  const buy = qtyOf('L5');
  let route: string;
  if (clean(input.qty) === 0) route = 'none';
  else if (qtyOf('L2') > 0 || qtyOf('L4') > 0) route = 'allocated_pending_approval';
  else if (buy > 0) route = build > 0 || fg > 0 ? 'partial_material' : 'no_material';
  else if (build > 0) route = 'full_material';
  else route = 'stock_available';
  return { steps, route };
}

export const ROUTE_EXPLANATION: Record<string, string> = {
  none: 'Enter an order quantity.',
  stock_available: 'Finished goods cover everything. The order ships from stock.',
  full_material: 'Raw material covers what finished goods do not. Production planning schedules the build.',
  partial_material: 'Part of the order is covered now; the rest goes to the RFQ agent as a purchase shortfall.',
  no_material: 'Nothing is in stock. The whole quantity is bought, then built.',
  allocated_pending_approval: 'Some quantity would come from other orders. The run pauses for a planner; free lots keep moving.',
};
