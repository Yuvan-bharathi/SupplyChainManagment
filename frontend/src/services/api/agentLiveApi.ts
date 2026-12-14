/**
 * Live agent integration. Every call goes through this app's backend (/api/v1/agent-live), which checks the
 * user's session and role and then calls the agent API with a short-lived token. The browser never holds
 * agent credentials.
 */
import { apiClient } from './client';

const BASE = '/agent-live';

export interface AgentLiveStatus {
  configured: boolean;
  reachable: boolean;
  health?: { status?: string; dispatcher_heartbeat_age_s?: number | null; pending_events_count?: number; [k: string]: unknown };
  system?: {
    environment?: string;
    policy_version?: string;
    degraded_mode?: boolean;
    planning_provider?: string;
    planning_is_indicative?: boolean;
    comms_auto_send?: boolean;
    llm?: { configured?: boolean; circuit?: { state?: string } };
    [k: string]: unknown;
  };
  capabilities: { canDecide: boolean; role: string };
  error?: { code: string; message: string };
}

export interface LiveOrder {
  order_id: string;
  source: string;
  client_name: string | null;
  po_number: string | null;
  requested_date: string | null;
  total_amount: number | null;
  currency: string | null;
  status: string | null;
  priority: string | null;
  plant_id: string | null;
  created_at: string;
  email_message_id: string | null;
  extraction_confidence: number | null;
  run_id: string | null;
  workflow_state: string | null;
  failed_stage: string | null;
  workflow_summary: string | null;
  workflow_updated_at: string | null;
  date_proposal_id: string | null;
  date_proposal_status: string | null;
  first_delivery_date: string | null;
  complete_delivery_date: string | null;
  meets_request: boolean | null;
  days_late: number | null;
  date_confidence: string | null;
  critical_stage: string | null;
  open_risk_alerts: number;
  at_risk?: boolean;
  at_risk_reasons?: string[];
  needs_action?: boolean;
}

export interface LiveOrderItem {
  item_id: string;
  product_id: string | null;
  sku: string | null;
  product_text: string | null;
  quantity: number | null;
  unit_price: number | null;
  expected_delivery_date: string | null;
}

export interface PendingAllocationProposal {
  proposal_id: string;
  status: string;
  recommended_option: string | null;
  expires_at: string | null;
}

export interface LiveOrderDetail extends LiveOrder {
  items: LiveOrderItem[];
  pending_allocation_proposals: PendingAllocationProposal[];
  open_risk_alerts_detail: { alert_id: string; alert_type: string; severity: string; title: string }[];
  pending_drafts: { draft_id: string; kind: string; subject: string }[];
  pending_change_requests: unknown[];
  available_actions: string[];
}

export interface AuditEntry {
  order_id: string;
  at: string;
  source: 'event' | 'agent_call' | string;
  action: string;
  actor: string | null;
  entity_type: string | null;
  entity_id: string | null;
  details: Record<string, unknown> | null;
  policy_version: string | null;
}

export interface ExplanationLot {
  lot_id: string;
  source: string;
  qty: number;
  stages: { stage: string; detail?: string; source?: string; qty?: number; [k: string]: unknown }[];
  flags: string[];
}

export interface DateExplanation {
  decision: { first_delivery_date: string | null; complete_delivery_date: string | null; status: string | null };
  confidence: string | null;
  is_indicative: boolean;
  reasons: string[];
  narrative: string | null;
  lots: ExplanationLot[];
  validation: { valid: boolean; rules: Record<string, string> } | null;
  assumptions: string[];
  flags: string[];
  alternatives: Record<string, unknown> | null;
}

export interface IntakeEmail {
  message_id: string;
  sender: string | null;
  subject: string | null;
  received_at: string | null;
  classification: string | null;
  processed_at: string | null;
  order_id: string | null;
  order_status: string | null;
  order_confidence: number | null;
}

export interface AgentEvent {
  event_id: number;
  event_type: string;
  entity_type: string | null;
  entity_id: string | null;
  order_id: string | null;
  payload: Record<string, unknown> | null;
  actor: string | null;
  created_at: string;
}

export interface ProposalOption {
  option_id: string;
  label?: string;
  description?: string;
  total_cost?: number;
  [k: string]: unknown;
}

export interface ProposalDetail {
  proposal_id: string;
  status: string;
  recommended_option: string | null;
  options?: ProposalOption[];
  rationale?: string;
  [k: string]: unknown;
}

export type DateDecision = { action: 'confirm'; note?: string } | { action: 'reject'; note: string } | { action: 'override'; deliveryDate: string; reason: string };

export function newIdempotencyKey(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c?.randomUUID) return `af-${c.randomUUID()}`;
  return `af-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

const id = (v: string) => encodeURIComponent(v);

export const agentLiveApi = {
  status: () => apiClient.get<AgentLiveStatus>(`${BASE}/status`),
  inbox: (limit = 30) => apiClient.get<IntakeEmail[]>(`${BASE}/inbox`, { limit }),
  orders: (limit = 30) => apiClient.get<LiveOrder[]>(`${BASE}/orders`, { limit, source: 'intake' }),
  order: (orderId: string) => apiClient.get<LiveOrderDetail>(`${BASE}/orders/${id(orderId)}`),
  audit: (orderId: string) => apiClient.get<AuditEntry[]>(`${BASE}/orders/${id(orderId)}/audit`, { limit: 200 }),
  // The backend answers data:null until a date is proposed; apiClient then hands back the whole envelope,
  // so anything without a decision and lots list is treated as "no explanation yet".
  explanation: async (orderId: string): Promise<DateExplanation | null> => {
    const res = await apiClient.get<DateExplanation | { ok: boolean; data: null } | null>(`${BASE}/orders/${id(orderId)}/explanation`);
    return res && 'decision' in res && Array.isArray((res as DateExplanation).lots) ? (res as DateExplanation) : null;
  },
  proposal: (proposalId: string) => apiClient.get<ProposalDetail>(`${BASE}/proposals/${id(proposalId)}`),
  events: (after: number, limit = 100) => apiClient.get<AgentEvent[]>(`${BASE}/events`, { after, limit }),
  eventStream: (signal: AbortSignal, lastEventId?: string) =>
    apiClient.openStream(`${BASE}/events/stream`, { signal, lastEventId }),

  decideDate: (orderId: string, decision: DateDecision, key: string) => {
    const { action, ...body } = decision;
    return apiClient.post<unknown>(`${BASE}/orders/${id(orderId)}/date-proposal/${action}`, body, key);
  },
  approveIntake: (orderId: string, note: string, key: string) =>
    apiClient.post<unknown>(`${BASE}/orders/${id(orderId)}/intake-approve`, { note }, key),
  approveProposal: (proposalId: string, optionId: string, note: string, key: string) =>
    apiClient.post<unknown>(`${BASE}/proposals/${id(proposalId)}/approve`, { optionId, note }, key),
  rejectProposal: (proposalId: string, note: string, key: string) =>
    apiClient.post<unknown>(`${BASE}/proposals/${id(proposalId)}/reject`, { note }, key),

  listAllocationProposals: (status?: string) =>
    apiClient.get<any>(`${BASE}/allocation-proposals`, status ? { status } : undefined),
  triggerInventoryCheck: (orderId: string, plantId?: string, noLlm = true) =>
    apiClient.post<any>(`${BASE}/inventory/check`, { orderId, plantId, noLlm }, newIdempotencyKey()),
  triggerAllocationScan: (payload: Record<string, unknown> = {}) =>
    apiClient.post<any>(`${BASE}/allocation/scan`, payload, newIdempotencyKey()),
  triggerRfqRecommend: (payload: Record<string, unknown>) =>
    apiClient.post<any>(`${BASE}/rfq/recommend`, payload, newIdempotencyKey()),
  triggerTransportEstimate: (payload: Record<string, unknown>) =>
    apiClient.post<any>(`${BASE}/transport/estimate`, payload, newIdempotencyKey()),
  reprocessOrder: (orderId: string) =>
    apiClient.post<any>(`${BASE}/orders/${id(orderId)}/reprocess`, {}, newIdempotencyKey()),
  getRiskBriefing: (plantId?: string) =>
    apiClient.get<any>(`${BASE}/risk/briefing`, plantId ? { plant_id: plantId } : undefined),
  getRiskAlerts: (status?: string) =>
    apiClient.get<any>(`${BASE}/risk/alerts`, status ? { status } : undefined),
  triggerRiskScan: () => apiClient.post<any>(`${BASE}/risk/scan`, {}, newIdempotencyKey()),
  actOnRiskAlert: (alertId: string, action: string, note?: string) =>
    apiClient.post<any>(`${BASE}/risk/alerts/${id(alertId)}/action`, { action, note }, newIdempotencyKey()),
  runSimulation: (scenario: Record<string, unknown>) => apiClient.post<any>(`${BASE}/simulations`, scenario),
  askCopilot: (question: string) => apiClient.post<any>(`${BASE}/copilot/ask`, { question }),

  // Mail Intake & Human-in-the-Loop review queue
  intakeEmails: (params?: { classification?: string; limit?: number }) =>
    apiClient.get<IntakeEmail[]>(`${BASE}/intake/emails`, params),
  reclassifyEmail: (messageId: string, classification: string, note?: string) =>
    apiClient.post<any>(`${BASE}/intake/emails/${id(messageId)}/reclassify`, { classification, note }, newIdempotencyKey()),
  submitIntakeOrderCorrections: (orderId: string, corrections: Record<string, unknown>) =>
    apiClient.post<any>(`${BASE}/intake/orders/${id(orderId)}/corrections`, corrections, newIdempotencyKey()),
  unmappedProducts: () => apiClient.get<any[]>(`${BASE}/intake/unmapped-products`),
  mapUnmappedProduct: (payload: { queue_id?: string; raw_text?: string; product_id: string; note?: string }) =>
    apiClient.post<any>(`${BASE}/intake/unmapped-products/map`, payload, newIdempotencyKey()),
  reviewQueue: () => apiClient.get<any[]>(`${BASE}/review-queue`),
};

/** Parses Server-Sent Events from a fetch body. Yields one event per blank-line-terminated block. */
export async function* readServerSentEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<{ id?: string; event?: string; data: string }> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n?/g, '\n');
      let sep = buffer.indexOf('\n\n');
      while (sep !== -1) {
        const block = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        const parsed = parseSseBlock(block);
        if (parsed) yield parsed;
        sep = buffer.indexOf('\n\n');
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export function parseSseBlock(block: string): { id?: string; event?: string; data: string } | null {
  let id: string | undefined;
  let event: string | undefined;
  const data: string[] = [];
  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue;
    const i = line.indexOf(':');
    const field = i === -1 ? line : line.slice(0, i);
    const value = i === -1 ? '' : line.slice(i + 1).replace(/^ /, '');
    if (field === 'id') id = value;
    else if (field === 'event') event = value;
    else if (field === 'data') data.push(value);
  }
  if (id === undefined && event === undefined && data.length === 0) return null;
  return { id, event, data: data.join('\n') };
}
