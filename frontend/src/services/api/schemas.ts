import { z } from 'zod';

export const OrderSummarySchema = z.object({
  id: z.string(),
  orderNumber: z.string(),
  customerPoNo: z.string(),
  customerName: z.string(),
  plantId: z.string(),
  status: z.string(),
  totalAmount: z.number(),
  totalUnits: z.number(),
  financeStatus: z.enum(['PASS', 'FAIL', 'PENDING']),
  shortageCount: z.number(),
  version: z.number(),
});

export const InventorySummarySchema = z.object({
  materialId: z.string(),
  materialCode: z.string(),
  materialName: z.string(),
  plantId: z.string(),
  currentNetAvailable: z.number(),
  deductSafetyStock: z.boolean(),
});

export const ApprovalSchema = z.object({
  id: z.string(),
  subjectType: z.string(),
  title: z.string(),
  amountInr: z.number(),
  status: z.enum(['ACTIONABLE', 'READ_ONLY', 'APPROVED', 'REJECTED', 'INFO_REQUESTED']),
  version: z.number(),
});

export const AgentPipelineMetricSchema = z.object({
  agentId: z.string(),
  name: z.string(),
  domain: z.string(),
  tasksCount: z.number(),
  avgLatencyMs: z.number(),
  isActive: z.boolean(),
});

export const AgentPipelineSchema = z.object({
  plantId: z.string(),
  triggerCount: z.number(),
  sources: z.array(z.object({ id: z.string(), label: z.string(), count: z.number() })),
  specialists: z.array(AgentPipelineMetricSchema),
  policyCheck: z.object({
    activeRulesCount: z.number(),
    financeChecksCount: z.number(),
    passedCount: z.number(),
  }),
  auditOutcomes: z.object({
    eventsLoggedCount: z.number(),
    groundingTotalCount: z.number(),
    groundingPassedPct: z.number(),
  }),
});

export const WorkflowExceptionSchema = z.object({
  id: z.string(),
  workflowId: z.string(),
  exceptionType: z.string(),
  recommendation: z.string(),
  status: z.string(),
  plantId: z.string(),
});

export const AnalyticsOverviewSchema = z.object({
  plantId: z.string(),
  orders: z.object({
    total: z.number(),
    byStatus: z.array(z.object({ status: z.string(), count: z.number() })),
  }),
  suppliers: z.object({
    total: z.number(),
    avgOtifPct: z.number(),
    avgFillRatePct: z.number(),
    highRiskCount: z.number(),
  }),
  logistics: z.object({
    totalShipments: z.number(),
    inTransit: z.number(),
    delivered: z.number(),
    podsVerified: z.number(),
    podsDisputed: z.number(),
  }),
});

/** Validates runtime API payloads against frozen Zod schemas without mutating data. */
export function parseWithSchema<T>(schema: z.ZodType<T>, payload: unknown): T {
  return schema.parse(payload);
}
