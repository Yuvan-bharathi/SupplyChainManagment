import { describe, expect, it, vi } from 'vitest';
import { apiClient } from '@/services/api/client';
import { agentLiveApi, parseSseBlock, type AuditEntry, type DateExplanation, type LiveOrderDetail } from '@/services/api/agentLiveApi';
import { buildLiveTrace, liveActionsFor, orderChip, routeNodesForLots, timeAgo } from './liveModel';

// Shapes copied from the agent API (v1) for real orders; values trimmed.
const baseOrder: LiveOrderDetail = {
  order_id: 'SO-E02278',
  source: 'intake',
  client_name: 'Sagar Mobiles Distribution Pvt Ltd',
  po_number: 'PO-UAT-F1E7F3',
  requested_date: '2026-12-30',
  total_amount: 24999000,
  currency: 'INR',
  status: 'extracted',
  priority: 'normal',
  plant_id: null,
  created_at: '2026-12-02 17:09:54.138018+00',
  email_message_id: '<x@gmail.com>',
  extraction_confidence: 1,
  run_id: 'ORCH-BDC86B8F092B',
  workflow_state: 'needs_planner_attention',
  failed_stage: null,
  workflow_summary: 'Order SO-E02278 proposal DP-C90E6BA020 at plant P01: confidence=low (weakest=transport).',
  workflow_updated_at: '2026-12-02T17:12:35.744782+00:00',
  date_proposal_id: 'DP-C90E6BA020',
  date_proposal_status: 'needs_planner_attention',
  first_delivery_date: '2026-12-08',
  complete_delivery_date: '2026-12-08',
  meets_request: true,
  days_late: 0,
  date_confidence: 'low',
  critical_stage: 'transport',
  open_risk_alerts: 0,
  items: [{ item_id: 'ITM-1', product_id: 'NN5', sku: 'NN5-128-GRA', product_text: 'Nova N5', quantity: 1000, unit_price: 24999, expected_delivery_date: '2026-12-30' }],
  pending_allocation_proposals: [],
  open_risk_alerts_detail: [],
  pending_drafts: [],
  pending_change_requests: [],
  available_actions: ['view_audit', 'simulate', 'confirm_date', 'reject_date', 'override_date', 'reprocess', 'request_change'],
};

const call = (at: string, action: string, lot: string | null): AuditEntry => ({
  order_id: 'SO-E02278',
  at,
  source: 'agent_call',
  action,
  actor: `agent:${action.split(':')[0]}`,
  entity_type: 'agent_call',
  entity_id: '1',
  details: { error: null, lot_id: lot, models: [], cost_usd: 0, llm_calls: 0, duration_ms: 4000 },
  policy_version: null,
});

const audit: AuditEntry[] = [
  call('2026-12-02T17:11:47Z', 'transport:ok', 'LOT-SO-E02278-ITM-E2278-01-S3'),
  call('2026-12-02T17:11:34Z', 'inventory:ok', null),
  call('2026-12-02T17:11:54Z', 'production_planning:ok', 'LOT-SO-E02278-ITM-E2278-01-S3'),
  call('2026-12-02T17:12:11Z', 'rfq:no_supplier', 'LOT-SO-E02278-ITM-E2278-01-S5'),
];

const explanation: DateExplanation = {
  decision: { first_delivery_date: '2026-12-08', complete_delivery_date: '2026-12-08', status: 'needs_planner_attention' },
  confidence: 'low',
  is_indicative: true,
  reasons: ['Critical path stage: transport.'],
  narrative: null,
  lots: [
    { lot_id: 'LOT-SO-E02278-ITM-E2278-01-S3', source: 'S3_free_rm', qty: 750, stages: [{ stage: 'inventory', source: 'S3_free_rm', qty: 750 }], flags: [] },
    { lot_id: 'LOT-SO-E02278-ITM-E2278-01-S5', source: 'S5_purchase', qty: 250, stages: [{ stage: 'inventory', source: 'S5_purchase', qty: 250 }], flags: ['procurement_required', 'provisional'] },
  ],
  validation: { valid: true, rules: { rule_1_conservation_and_completeness: 'PASS' } },
  assumptions: [],
  flags: ['assumes_purchase_approval', 'no_supplier:MAT-0014', 'rfq:no_supplier'],
  alternatives: null,
};

describe('routeNodesForLots', () => {
  it('maps ladder sources to the route boxes', () => {
    expect(routeNodesForLots(['S1_free_fg'])).toEqual(['stock']);
    expect(routeNodesForLots(['S3_free_rm'])).toEqual(['full']);
    expect(routeNodesForLots(['S3_free_rm', 'S5_purchase'])).toEqual(['partial']);
    expect(routeNodesForLots(['S1_free_fg', 'S5_purchase'])).toEqual(['stock', 'partial']);
    expect(routeNodesForLots(['S5_purchase'])).toEqual(['partial']);
  });
});

describe('buildLiveTrace', () => {
  it('replays a real split order in order, ending at needs-planner-attention', () => {
    const t = buildLiveTrace({ order: baseOrder, audit, explanation });
    expect(t.steps.map((s) => s.node)).toEqual(['cust', 'intake', 'order', 'orders', 'inv', 'partial', 'logi', 'pp', 'rfq', 'dp', 'flag']);
    expect(t.current).toBe('flag');
    // Lot A builds now (e8), lot B goes to RFQ (e9); RFQ found no supplier so no material-ready date (e12 off).
    expect(t.edges.has('e8')).toBe(true);
    expect(t.edges.has('e9')).toBe(true);
    expect(t.edges.has('e12')).toBe(false);
    expect(t.edges.has('e16')).toBe(true);
    expect(t.edges.has('e14')).toBe(false);
    expect(t.edges.has('e19')).toBe(false);
    expect(t.steps.find((s) => s.node === 'rfq')?.text).toContain('no approved supplier');
    expect(t.steps.find((s) => s.node === 'rfq')?.text).toContain('purchase');
    expect(t.payloads.dp).toMatchObject({ confidence: 'low', date_proposal_id: 'DP-C90E6BA020' });
    expect(t.payloads.rfq).toMatchObject({ flags: ['assumes_purchase_approval', 'no_supplier:MAT-0014', 'rfq:no_supplier'] });
  });

  it('holds a low-confidence intake order at the order intake box', () => {
    const order: LiveOrderDetail = { ...baseOrder, order_id: 'SO-E02333', status: 'needs_review', run_id: null, workflow_state: null, date_proposal_id: null, date_proposal_status: null, extraction_confidence: 0.7, available_actions: ['view_audit', 'simulate', 'request_change'] };
    const t = buildLiveTrace({ order, audit: [], explanation: null });
    expect(t.steps.map((s) => s.node)).toEqual(['cust', 'intake', 'order']);
    expect(t.current).toBe('order');
    expect(t.steps[2].text).toContain('70% confidence');
    expect([...t.edges].sort()).toEqual(['e1', 'e2']);
  });

  it('follows domain events: reallocation approval, confirmation and promise', () => {
    const ev = (at: string, action: string): AuditEntry => ({ order_id: 'SO-1', at, source: 'event', action, actor: 'system', entity_type: 'order', entity_id: 'SO-1', details: {}, policy_version: null });
    const order: LiveOrderDetail = { ...baseOrder, workflow_state: 'ready_for_review', date_proposal_status: 'confirmed' };
    const t = buildLiveTrace({
      order,
      audit: [ev('1', 'order.received'), ev('2', 'order.inventory_check'), ev('3', 'order.awaiting_planner_approval'), ev('4', 'proposal.approved'), ev('5', 'order.inventory_resolved'), ev('6', 'date.proposed'), ev('7', 'order.ready_for_review'), ev('8', 'date.confirmed')],
      explanation: { ...explanation, lots: [{ lot_id: 'L1', source: 'S2_fg_reallocation', qty: 10, stages: [], flags: [] }] },
    });
    expect(t.steps.filter((s) => s.origin === 'derived' && s.node === 'orders')).toHaveLength(0);
    expect(t.reached.has('stock')).toBe(true);
    expect(t.edges.has('eg2')).toBe(true);
    expect(t.current).toBe('final');
    expect(t.edges.has('e18')).toBe(true);
  });

  it('keeps unknown audit actions visible instead of dropping them', () => {
    const t = buildLiveTrace({ order: baseOrder, audit: [...audit, call('2026-12-02T17:13:00Z', 'mystery_agent:ok', null)], explanation });
    expect(t.unmapped.map((u) => u.action)).toEqual(['mystery_agent:ok']);
  });
});

describe('liveActionsFor', () => {
  it('offers date decisions only to planners and only when the agent lists them', () => {
    expect(liveActionsFor(baseOrder, true)).toEqual({ intakeApprove: false, date: true, allocation: false });
    expect(liveActionsFor(baseOrder, false)).toEqual({ intakeApprove: false, date: false, allocation: false });
    const review = { ...baseOrder, status: 'needs_review', run_id: null, available_actions: ['view_audit'] };
    expect(liveActionsFor(review, true).intakeApprove).toBe(true);
  });
});

describe('display helpers', () => {
  it('labels order state and age', () => {
    expect(orderChip(baseOrder).label).toBe('Needs planner');
    expect(orderChip({ ...baseOrder, status: 'needs_review', run_id: null, workflow_state: null }).label).toBe('Needs intake review');
    expect(timeAgo('2026-12-04 09:20:10.194868+00', Date.parse('2026-12-04T09:25:10Z'))).toBe('5m ago');
  });
});

describe('parseSseBlock', () => {
  it('reads id, event and data; ignores comments and retry-only blocks', () => {
    expect(parseSseBlock('id: 41\nevent: order.received\ndata: {"a":1}')).toEqual({ id: '41', event: 'order.received', data: '{"a":1}' });
    expect(parseSseBlock(': keep-alive')).toBeNull();
    expect(parseSseBlock('retry: 3000')).toBeNull();
  });
});

describe('agentLiveApi.explanation', () => {
  it('treats the data:null envelope (no proposal yet) as no explanation', async () => {
    const spy = vi.spyOn(apiClient, 'get').mockResolvedValueOnce({ ok: true, data: null } as never);
    expect(await agentLiveApi.explanation('SO-1')).toBeNull();
    spy.mockResolvedValueOnce(explanation as never);
    expect(await agentLiveApi.explanation('SO-1')).toEqual(explanation);
    spy.mockRestore();
  });
});
