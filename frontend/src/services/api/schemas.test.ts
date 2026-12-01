import { describe, expect, it } from 'vitest';
import {
  AgentPipelineSchema,
  AnalyticsOverviewSchema,
  WorkflowExceptionSchema,
  parseWithSchema,
} from './schemas';

describe('API Runtime Zod Contract Schemas', () => {
  it('validates AgentPipelineDto responses cleanly', () => {
    const parsed = parseWithSchema(AgentPipelineSchema, {
      plantId: 'P01',
      triggerCount: 460,
      sources: [{ id: 'email', label: 'Email', count: 678 }],
      specialists: [
        { agentId: 'A-INV', name: 'Inventory', domain: 'inventory', tasksCount: 874, avgLatencyMs: 3500, isActive: true },
      ],
      policyCheck: { activeRulesCount: 9, financeChecksCount: 460, passedCount: 412 },
      auditOutcomes: { eventsLoggedCount: 9652, groundingTotalCount: 4569, groundingPassedPct: 97.2 },
    });
    expect(parsed.plantId).toBe('P01');
  });

  it('validates AnalyticsOverviewDto and WorkflowExceptionDto contracts', () => {
    const analytics = parseWithSchema(AnalyticsOverviewSchema, {
      plantId: 'P01',
      orders: { total: 460, byStatus: [{ status: 'delivered', count: 310 }] },
      suppliers: { total: 20, avgOtifPct: 95.4, avgFillRatePct: 98.1, highRiskCount: 2 },
      logistics: { totalShipments: 434, inTransit: 40, delivered: 394, podsVerified: 380, podsDisputed: 14 },
    });
    expect(analytics.suppliers.avgOtifPct).toBe(95.4);

    const ex = parseWithSchema(WorkflowExceptionSchema, {
      id: 'EXC-000001',
      workflowId: 'WF-000010',
      exceptionType: 'delivery_delayed',
      recommendation: 'Notify customer',
      status: 'open',
      plantId: 'P02',
    });
    expect(ex.status).toBe('open');
  });
});
