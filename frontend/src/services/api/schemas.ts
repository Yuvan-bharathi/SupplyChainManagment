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
  avgLatencyMs: z.number().nullable(),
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
    pendingBooking: z.number().optional(),
    booked: z.number().optional(),
    inTransit: z.number(),
    delivered: z.number(),
    failedDelivery: z.number().optional(),
    podDisputed: z.number().optional(),
    cancelled: z.number().optional(),
    rejected: z.number().optional(),
    podsVerified: z.number(),
    podsDisputed: z.number(),
    podsPending: z.number().optional(),
  }),
  procurement: z
    .object({
      totalPos: z.number(),
      openPos: z.number(),
      totalPoValueInr: z.number(),
      totalGrns: z.number(),
    })
    .optional(),
  budgets: z
    .object({
      totalBudgetInr: z.number(),
      totalSpentInr: z.number(),
      totalBalanceInr: z.number(),
      utilizationPct: z.number(),
    })
    .optional(),
  cycleCounts: z
    .object({
      totalCounts: z.number(),
      varianceCount: z.number(),
      unadjustedVarianceCount: z.number(),
      netVarianceQty: z.number(),
    })
    .optional(),
});

export const ReconciliationReportSchema = z.object({
  plantId: z.string(),
  generatedAt: z.string(),
  healthy: z.boolean(),
  summary: z.record(z.string(), z.number()),
  inventoryLedger: z.object({
    reconciledCount: z.number(),
    varianceCount: z.number(),
    unverifiableCount: z.number(),
    variances: z.array(z.any()),
    unverifiable: z.array(z.any()),
  }),
  inTransit: z.object({
    reconciledCount: z.number(),
    varianceCount: z.number(),
    unverifiableCount: z.number(),
    totalStockInTransitQty: z.number(),
    totalExpectedTransferInTransitQty: z.number(),
    variances: z.array(z.any()),
    unverifiable: z.array(z.any()),
  }),
  reservations: z.object({
    matchedCount: z.number(),
    mismatchCount: z.number(),
    totalHardReservedQty: z.number(),
    totalSoftReservedQty: z.number(),
    softReservationCount: z.number(),
    mismatches: z.array(z.any()),
  }),
  inboundPoGrn: z.object({
    totalPoLines: z.number(),
    fullyReceivedLines: z.number(),
    fullyAcceptedLines: z.number(),
    openLines: z.number(),
    overReceivedCount: z.number(),
    totals: z.object({
      orderedQty: z.number(),
      receivedQty: z.number(),
      acceptedQty: z.number(),
      rejectedQty: z.number(),
      quarantinedQty: z.number(),
      outstandingQty: z.number(),
      overReceivedQty: z.number(),
    }),
  }),
  outboundOrderShipment: z.object({
    overShippedCount: z.number(),
    underShippedCount: z.number(),
    fullyShippedItemsCount: z.number(),
    partiallyShippedItemsCount: z.number(),
    partialDeliveriesCount: z.number(),
    cancelledShipmentsCount: z.number(),
    rejectedShipmentsCount: z.number(),
    deliveredWithoutVerifiedPod: z.array(z.string()),
    disputedPodsCount: z.number(),
    disputedPods: z.array(z.any()),
  }),
  cycleCountsAndBudgets: z.object({
    unadjustedCycleCountCount: z.number(),
    budgetBalanceMismatchCount: z.number(),
  }),
});

/** Validates runtime API payloads against frozen Zod schemas without mutating data. */
export function parseWithSchema<T>(schema: z.ZodType<T>, payload: unknown): T {
  return schema.parse(payload);
}
