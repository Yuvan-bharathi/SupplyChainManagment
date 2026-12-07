/**
 * Maps a real order from the agent backend onto the Agent Flow diagram.
 *
 * Inputs are what the agent API returns for one order: the order overview row (status, workflow_state,
 * date proposal), its audit timeline (domain events + agent calls) and, once a date has been proposed, the
 * "why this date?" explanation (lots by ladder source, validator rules, flags). Output is an ordered list
 * of steps on the diagram's nodes, the set of edges the order travelled, and the real payload per node.
 */
import { EDGES, type NodeId } from './flowModel';
import type { AuditEntry, DateExplanation, LiveOrder, LiveOrderDetail } from '@/services/api/agentLiveApi';

export interface LiveStep {
  node: NodeId;
  at: string | null;
  title: string;
  text: string;
  /** Where the step comes from: a domain event, an agent call, or derived from the order/explanation. */
  origin: 'event' | 'agent_call' | 'derived';
  action?: string;
  tone?: 'ok' | 'warn' | 'error' | 'wait';
}

export interface LiveTrace {
  steps: LiveStep[];
  reached: Set<NodeId>;
  current: NodeId;
  edges: Set<string>;
  payloads: Partial<Record<NodeId, unknown>>;
  /** Audit entries that did not map to a box (kept so nothing the agent did is hidden). */
  unmapped: AuditEntry[];
  headline: string;
}

export interface LiveBundle {
  order: LiveOrderDetail | LiveOrder;
  audit: AuditEntry[];
  explanation: DateExplanation | null;
}

const LOT_SOURCE_LABEL: Record<string, string> = {
  S1_free_fg: 'free finished goods',
  S2_fg_reallocation: 'finished goods reallocated from another order',
  S3_free_rm: 'free raw material',
  S4_rm_reallocation: 'raw material reallocated from another order',
  S5_purchase: 'purchase (no stock)',
};

const STATE_NODE: Record<string, NodeId> = {
  received: 'orders',
  inventory_check: 'inv',
  awaiting_planner_approval: 'gate',
  needs_planner_attention: 'flag',
  inventory_resolved: 'inv',
  pending_other_agents: 'pp',
  provisional: 'review',
  ready_for_review: 'review',
};

const AGENT_NODE: Record<string, NodeId> = {
  inventory: 'inv',
  rfq: 'rfq',
  supplier: 'sup',
  production_planning: 'pp',
  transport: 'logi',
  logistics: 'logi',
  date_proposal: 'dp',
  delivery_date: 'dp',
  planner_approval: 'gate',
  comms: 'final',
  communication: 'final',
};

const AGENT_TITLE: Record<string, string> = {
  inventory: 'Inventory agent',
  rfq: 'RFQ agent',
  supplier: 'Supplier agent',
  production_planning: 'Production planning',
  transport: 'Logistics agent',
  logistics: 'Logistics agent',
  date_proposal: 'Date proposal',
  delivery_date: 'Date proposal',
  planner_approval: 'Planner approval',
};

const RESULT_TEXT: Record<string, string> = {
  ok: 'completed',
  no_supplier: 'found no approved supplier for the shortfall material',
  not_achievable: 'could not meet the target date',
  error: 'failed',
  failed: 'failed',
  skipped: 'skipped',
};

/** Ladder source → route box. A purchase (S5) lot always goes through the split box to the RFQ agent. */
export function routeNodesForLots(sources: string[]): NodeId[] {
  const has = (p: string[]) => sources.some((s) => p.includes(s));
  const out: NodeId[] = [];
  const purchase = has(['S5_purchase']);
  if (has(['S1_free_fg', 'S2_fg_reallocation'])) out.push('stock');
  if (has(['S3_free_rm', 'S4_rm_reallocation']) && !purchase) out.push('full');
  if (purchase) out.push('partial');
  return out;
}

function lotLabel(lotId: unknown, explanation: DateExplanation | null): string {
  if (typeof lotId !== 'string' || !lotId) return '';
  const lot = (explanation?.lots ?? []).find((l) => l.lot_id === lotId);
  const source = lot?.source ?? (lotId.match(/-(S[1-5])$/)?.[1] ?? '');
  const key = Object.keys(LOT_SOURCE_LABEL).find((k) => k === source || k.startsWith(`${source}_`));
  const qty = lot ? ` · ${lot.qty.toLocaleString('en-IN')} units` : '';
  return key ? ` for the ${LOT_SOURCE_LABEL[key]} lot${qty}` : ` for lot ${lotId}`;
}

function stepForAudit(entry: AuditEntry, explanation: DateExplanation | null): LiveStep | null {
  const action = entry.action || '';
  if (entry.source === 'agent_call' || action.includes(':')) {
    const [agent, result = ''] = action.split(':');
    const node = AGENT_NODE[agent];
    if (!node) return null;
    const d = entry.details ?? {};
    const err = typeof d.error === 'string' && d.error ? ` (${d.error})` : '';
    const ms = typeof d.duration_ms === 'number' ? ` in ${(d.duration_ms / 1000).toFixed(1)} s` : '';
    const llm = typeof d.llm_calls === 'number' && d.llm_calls > 0 ? `, ${d.llm_calls} LLM call${d.llm_calls > 1 ? 's' : ''}` : '';
    return {
      node,
      at: entry.at,
      title: AGENT_TITLE[agent] ?? agent,
      text: `${RESULT_TEXT[result] ?? result.replace(/_/g, ' ')}${lotLabel(d.lot_id, explanation)}${ms}${llm}${err}.`,
      origin: 'agent_call',
      action,
      tone: result === 'ok' ? 'ok' : result === 'error' || result === 'failed' ? 'error' : 'warn',
    };
  }

  const [family, verb = ''] = action.split('.');
  const d = entry.details ?? {};
  const summary = typeof d.summary === 'string' && d.summary ? ` ${d.summary}` : '';
  if (family === 'order') {
    if (verb === 'inventory_resolved') return { node: 'inv', at: entry.at, title: 'Inventory resolved', text: 'Every lot has a source; runnable lots move on.', origin: 'event', action, tone: 'ok' };
    const node = STATE_NODE[verb];
    if (!node) return null;
    const text: Record<string, string> = {
      received: 'The orchestrator picked the order up from the event outbox and started a run.',
      inventory_check: 'The inventory agent is checking stock across the allocation ladder.',
      awaiting_planner_approval: 'Part of the order would take stock from another order. Waiting for a planner.',
      needs_planner_attention: 'Paused for a planner.',
      pending_other_agents: 'Lots are with production planning, logistics and suppliers.',
      provisional: 'A provisional date is ready: it assumes a purchase is approved.',
      ready_for_review: 'A date is ready for the planner to review.',
    };
    return {
      node,
      at: entry.at,
      title: node === 'flag' ? 'Needs planner attention' : node === 'review' ? 'Ready for planner review' : `State: ${verb.replace(/_/g, ' ')}`,
      text: `${text[verb] ?? ''}${summary}`.trim(),
      origin: 'event',
      action,
      tone: node === 'flag' ? 'warn' : node === 'gate' || node === 'review' ? 'wait' : 'ok',
    };
  }
  if (family === 'date') {
    if (verb === 'proposed') return { node: 'dp', at: entry.at, title: 'Date proposed', text: 'A delivery date was proposed and checked by the validator rules.', origin: 'event', action, tone: 'ok' };
    if (verb === 'confirmed' || verb === 'overridden')
      return { node: 'final', at: entry.at, title: verb === 'confirmed' ? 'Date confirmed' : 'Date overridden', text: `A planner ${verb} the delivery date.`, origin: 'event', action, tone: 'ok' };
    if (verb === 'rejected' || verb === 'superseded')
      return { node: 'orders', at: entry.at, title: `Date ${verb}`, text: 'The proposal was set aside and the order is re-run.', origin: 'event', action, tone: 'warn' };
    return null;
  }
  if (family === 'proposal') {
    return { node: 'gate', at: entry.at, title: `Reallocation proposal ${verb.replace(/_/g, ' ')}`, text: 'Stock reserved for another order is only ever proposed; a planner decides.', origin: 'event', action, tone: verb === 'approved' ? 'ok' : 'wait' };
  }
  if (family === 'supplier') {
    return { node: 'sup', at: entry.at, title: 'Supplier update', text: 'A supplier changed an ETA; affected lots are re-checked.', origin: 'event', action, tone: 'warn' };
  }
  if (family === 'draft' || family === 'communication') {
    return { node: 'final', at: entry.at, title: 'Customer draft', text: 'The comms agent drafted the customer email; a person sends it.', origin: 'event', action, tone: 'ok' };
  }
  return null;
}

const isNeedsReview = (o: LiveOrder) => o.status === 'needs_review' && !o.run_id;

/** Builds the diagram trace for one live order. Pure: same input, same output. */
export function buildLiveTrace({ order, audit, explanation }: LiveBundle): LiveTrace {
  const steps: LiveStep[] = [];
  const payloads: Partial<Record<NodeId, unknown>> = {};
  const unmapped: AuditEntry[] = [];
  const items = 'items' in order ? order.items : undefined;

  steps.push({ node: 'cust', at: order.created_at, title: 'Order email received', text: `${order.client_name ?? 'A customer'} emailed an order${order.po_number ? ` (PO ${order.po_number})` : ''}.`, origin: 'derived', tone: 'ok' });
  steps.push({ node: 'intake', at: order.created_at, title: 'Intake watcher', text: 'The mailbox poller picked the email up and classified it as an order.', origin: 'derived', tone: 'ok' });
  payloads.cust = { email_message_id: order.email_message_id, client_name: order.client_name, po_number: order.po_number };

  const conf = order.extraction_confidence;
  payloads.order = {
    order_id: order.order_id,
    status: order.status,
    extraction_confidence: conf,
    client_name: order.client_name,
    po_number: order.po_number,
    requested_date: order.requested_date,
    total_amount: order.total_amount,
    currency: order.currency,
    items: items?.map((i) => ({ sku: i.sku, product: i.product_text, quantity: i.quantity, unit_price: i.unit_price })),
  };

  if (isNeedsReview(order)) {
    steps.push({
      node: 'order',
      at: order.created_at,
      title: 'Held for human review',
      text: `The order intake agent extracted the order with ${conf !== null ? `${Math.round(conf * 100)}% confidence` : 'low confidence'}, below the auto-approve threshold. A planner checks it against the email and approves it into the pipeline.`,
      origin: 'derived',
      tone: 'wait',
    });
    return finish(steps, payloads, unmapped, explanation, 'Waiting for a planner to approve the extracted order.');
  }

  steps.push({
    node: 'order',
    at: order.created_at,
    title: 'Order extracted',
    text: `The order intake agent extracted the order${conf !== null ? ` (${Math.round(conf * 100)}% confidence)` : ''} and wrote it to the orders table.`,
    origin: 'derived',
    tone: 'ok',
  });

  if (!order.run_id) {
    steps.push({ node: 'orders', at: order.created_at, title: 'Queued for the orchestrator', text: `Order status: ${order.status ?? 'unknown'}. The orchestrator has not started a run yet.`, origin: 'derived', tone: 'wait' });
    payloads.orders = { order_id: order.order_id, status: order.status, run_id: null };
    return finish(steps, payloads, unmapped, explanation, 'Queued: waiting for the orchestrator to pick it up.');
  }

  payloads.orders = { order_id: order.order_id, status: order.status, run_id: order.run_id, workflow_state: order.workflow_state, workflow_updated_at: order.workflow_updated_at };
  const sorted = [...(audit ?? [])].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));
  const auditSteps: LiveStep[] = [];
  const perNode: Partial<Record<NodeId, AuditEntry[]>> = {};
  for (const entry of sorted) {
    const s = stepForAudit(entry, explanation);
    if (!s) {
      unmapped.push(entry);
      continue;
    }
    auditSteps.push(s);
    (perNode[s.node] ??= []).push(entry);
  }

  if (!auditSteps.some((s) => s.node === 'orders' && s.action === 'order.received')) {
    steps.push({ node: 'orders', at: order.created_at, title: 'Run started', text: `The orchestrator started run ${order.run_id}.`, origin: 'derived', tone: 'ok' });
  }

  // Route boxes come from the ladder sources in the explanation, placed right after the last inventory step.
  const routes = explanation ? routeNodesForLots((explanation.lots ?? []).map((l) => l.source)) : [];
  const routeSteps: LiveStep[] = routes.map((node) => {
    const lots = (explanation?.lots ?? []).filter((l) => routeNodesForLots([l.source]).includes(node) || (node === 'partial'));
    payloads[node] = { lots: lots.map((l) => ({ lot_id: l.lot_id, source: l.source, qty: l.qty, flags: l.flags })) };
    const text =
      node === 'stock'
        ? 'Finished goods cover a lot: it ships from stock.'
        : node === 'full'
          ? 'Raw material covers the order: it goes to production planning.'
          : `Split into lots: ${lots.map((l) => `${l.qty.toLocaleString('en-IN')} from ${LOT_SOURCE_LABEL[l.source] ?? l.source}`).join(', ')}.`;
    return { node, at: null, title: node === 'partial' ? 'Split order' : node === 'stock' ? 'Stock available' : 'Build from stock', text, origin: 'derived', tone: 'ok' };
  });

  let lastInv = -1;
  auditSteps.forEach((s, i) => {
    if (s.node === 'inv' || s.node === 'gate') lastInv = i;
  });
  if (routeSteps.length && lastInv === -1) {
    steps.push({ node: 'inv', at: null, title: 'Inventory agent', text: 'Checked stock across the allocation ladder.', origin: 'derived', tone: 'ok' });
  }
  steps.push(...auditSteps.slice(0, lastInv + 1), ...routeSteps, ...auditSteps.slice(lastInv + 1));

  if (explanation) {
    payloads.inv = { lots: (explanation.lots ?? []).map((l) => ({ lot_id: l.lot_id, source: l.source, qty: l.qty, stages: l.stages, flags: l.flags })) };
    payloads.dp = {
      date_proposal_id: order.date_proposal_id,
      decision: explanation.decision,
      confidence: explanation.confidence,
      is_indicative: explanation.is_indicative,
      reasons: explanation.reasons,
      validation: explanation.validation,
      alternatives: explanation.alternatives,
      assumptions: explanation.assumptions,
    };
    if (!steps.some((s) => s.node === 'dp')) {
      const meets = order.meets_request === true ? 'meets the requested date' : order.meets_request === false ? `is ${order.days_late ?? '?'} day(s) late` : '';
      steps.push({
        node: 'dp',
        at: order.workflow_updated_at,
        title: 'Date proposed',
        text: `First delivery ${order.first_delivery_date ?? '?'}, complete ${order.complete_delivery_date ?? '?'}${meets ? `; ${meets}` : ''}. Confidence ${explanation.confidence ?? 'unknown'}${order.critical_stage ? ` (weakest stage: ${order.critical_stage})` : ''}.`,
        origin: 'derived',
        tone: 'ok',
      });
    }
  }

  for (const [node, entries] of Object.entries(perNode) as [NodeId, AuditEntry[]][]) {
    if (node === 'inv' && payloads.inv) continue;
    if (node === 'dp' && payloads.dp) continue;
    const existing = payloads[node];
    const calls = entries.map((e) => ({ at: e.at, action: e.action, actor: e.actor, ...(e.details ?? {}) }));
    payloads[node] = existing ? { ...(existing as object), calls } : { calls };
  }
  if (explanation && payloads.rfq) {
    payloads.rfq = { ...(payloads.rfq as object), flags: (explanation.flags ?? []).filter((f) => /rfq|supplier|procurement|purchase/.test(f)) };
  }

  // Where the run is now, from the order's current workflow state and date proposal status.
  const ws = order.workflow_state;
  const dps = order.date_proposal_status;
  const last = steps[steps.length - 1]?.node;
  let headline = order.workflow_summary ?? '';
  if (dps === 'confirmed' || dps === 'overridden') {
    if (!steps.some((s) => s.node === 'review')) steps.push({ node: 'review', at: null, title: 'Planner reviewed', text: 'A planner reviewed the proposed date.', origin: 'derived', tone: 'ok' });
    if (last !== 'final') steps.push({ node: 'final', at: null, title: 'Promise to customer', text: `The date was ${dps}; the comms agent drafts the customer email for a person to send.`, origin: 'derived', tone: 'ok' });
    headline = `Delivery date ${dps}.`;
  } else if (ws === 'needs_planner_attention') {
    if (last !== 'flag') steps.push({ node: 'flag', at: order.workflow_updated_at, title: 'Needs planner attention', text: order.workflow_summary ?? 'Paused for a planner.', origin: 'derived', tone: 'warn' });
    payloads.flag = { workflow_state: ws, failed_stage: order.failed_stage, summary: order.workflow_summary, flags: explanation?.flags ?? [], at_risk_reasons: order.at_risk_reasons ?? [] };
  } else if (ws === 'ready_for_review' || ws === 'provisional') {
    if (last !== 'review') steps.push({ node: 'review', at: order.workflow_updated_at, title: 'Ready for planner review', text: ws === 'provisional' ? 'A provisional date is ready: it assumes a purchase is approved.' : 'A date is ready for the planner to confirm or reject.', origin: 'derived', tone: 'wait' });
    headline = headline || 'Waiting for a planner to review the date.';
  } else if (ws === 'awaiting_planner_approval') {
    if (last !== 'gate') steps.push({ node: 'gate', at: order.workflow_updated_at, title: 'Planner approval', text: 'Waiting for a planner to decide a reallocation proposal.', origin: 'derived', tone: 'wait' });
  } else if (ws === 'failed') {
    headline = `Run failed${order.failed_stage ? ` at ${order.failed_stage}` : ''}.`;
  }
  if (dps && payloads.review === undefined && steps.some((s) => s.node === 'review')) {
    payloads.review = { date_proposal_id: order.date_proposal_id, status: dps, first_delivery_date: order.first_delivery_date, complete_delivery_date: order.complete_delivery_date, meets_request: order.meets_request };
  }
  return finish(steps, payloads, unmapped, explanation, headline || `Workflow state: ${ws ?? 'unknown'}.`);
}

function finish(
  steps: LiveStep[],
  payloads: Partial<Record<NodeId, unknown>>,
  unmapped: AuditEntry[],
  explanation: DateExplanation | null,
  headline: string,
): LiveTrace {
  const reached = new Set<NodeId>(steps.map((s) => s.node));
  const actions = new Set(steps.map((s) => s.action).filter(Boolean) as string[]);
  const lotSources = (explanation?.lots ?? []).map((l) => l.source) ?? [];
  const rfqFound = steps.some((s) => s.node === 'rfq' && s.action === 'rfq:ok');
  const both = (a: NodeId, b: NodeId) => reached.has(a) && reached.has(b);

  // Edges whose meaning is narrower than "both ends were visited".
  const conditional: Record<string, () => boolean> = {
    eg2: () => actions.has('proposal.approved'),
    e8: () => both('partial', 'pp') && lotSources.some((s) => s !== 'S5_purchase'),
    e11: () => [...actions].some((a) => a.startsWith('supplier.')),
    e12: () => both('rfq', 'pp') && rfqFound,
    e14: () => both('pp', 'flag') && !reached.has('dp'),
    e16: () => both('dp', 'flag'),
    e19: () => actions.has('date.rejected') || actions.has('date.superseded'),
  };
  const edges = new Set<string>();
  for (const e of EDGES) {
    const ok = conditional[e.id] ? conditional[e.id]() : both(e.from, e.to);
    if (ok) edges.add(e.id);
  }
  return { steps, reached, current: steps[steps.length - 1].node, edges, payloads, unmapped, headline };
}

/** Planner actions this page offers for an order, from the agent's own available_actions list. */
export function liveActionsFor(order: LiveOrderDetail | null, canDecide: boolean): { intakeApprove: boolean; date: boolean; allocation: boolean } {
  if (!order || !canDecide) return { intakeApprove: false, date: false, allocation: false };
  const a = new Set(order.available_actions ?? []);
  return {
    intakeApprove: isNeedsReview(order),
    date: a.has('confirm_date'),
    allocation: a.has('decide_allocation') && (order.pending_allocation_proposals?.length ?? 0) > 0,
  };
}

// ---------------------------------------------------------------------------
// Display helpers
// ---------------------------------------------------------------------------

export function timeAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return '';
  const t = Date.parse(iso.replace(' ', 'T').replace(/\+00$/, 'Z'));
  if (Number.isNaN(t)) return '';
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export type Chip = { label: string; variant: 'purple' | 'blue' | 'orange' | 'green' | 'red' | 'gray' };

export function orderChip(o: LiveOrder): Chip {
  if (o.date_proposal_status === 'confirmed' || o.date_proposal_status === 'overridden') return { label: 'Date confirmed', variant: 'green' };
  if (o.status === 'needs_review' && !o.run_id) return { label: 'Needs intake review', variant: 'orange' };
  if (o.workflow_state === 'needs_planner_attention') return { label: 'Needs planner', variant: 'red' };
  if (o.workflow_state === 'awaiting_planner_approval') return { label: 'Awaiting approval', variant: 'orange' };
  if (o.workflow_state === 'ready_for_review' || o.workflow_state === 'provisional') return { label: 'Ready for review', variant: 'purple' };
  if (o.workflow_state === 'failed') return { label: 'Failed', variant: 'red' };
  if (o.workflow_state) return { label: o.workflow_state.replace(/_/g, ' '), variant: 'blue' };
  if (o.status === 'approved') return { label: 'Approved, queued', variant: 'blue' };
  return { label: o.status ?? 'received', variant: 'gray' };
}
