import {
  agentOpsApi,
  approvalsApi,
  dashboardApi,
  delegationsApi,
  inboundApi,
  ordersApi,
  suppliersApi,
  systemApi,
} from '@/services/api/supplyChainApi';
import type {
  AgentOperationsDto,
  AgentPipelineDto,
  ApprovalDelegationDto,
  ApprovalDto,
  DashboardDto,
  DatasetHealthDto,
  InboundReceiptDto,
  IntegrationHealthDto,
  OrderSummaryDto,
} from '@/services/api/types';
import {
  classifyApiError,
  formatMutationError,
  type ClassifiedApiError,
} from '@/core/errors/apiErrorClassifier';

export async function fetchApprovalsViewData(params: {
  scope: 'assigned' | 'department' | 'delegations';
  plantId: string;
  page: number;
  limit?: number;
}): Promise<{
  approvals: ApprovalDto[];
  delegations: ApprovalDelegationDto[];
  totalPages: number;
  totalCount: number;
  error: ClassifiedApiError | null;
}> {
  try {
    if (params.scope === 'delegations') {
      const dels = await delegationsApi.list(params.plantId);
      return { approvals: [], delegations: dels, totalPages: 1, totalCount: dels.length, error: null };
    }
    const res = await approvalsApi.list(params.scope, {
      plantId: params.plantId,
      page: params.page,
      limit: params.limit ?? 12,
    });
    return {
      approvals: res.items,
      delegations: [],
      totalPages: res.pagination.totalPages,
      totalCount: res.pagination.total,
      error: null,
    };
  } catch (err) {
    if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true' && params.scope !== 'delegations') {
      const { mockRepository } = await import('@/services/mock/MockRepository');
      const fallback = await mockRepository.getApprovals();
      return {
        approvals: fallback.map((a) => ({
          id: a.id,
          taskId: 'TSK-01',
          subjectType: a.type,
          subjectReference: a.subjectReference,
          title: a.title,
          amountInr: a.amountInr || 0,
          approvalLevel: 'L1',
          status: a.status,
          assignedUserId: a.assignedUserId || 'USR-03',
          assignedUserName: a.assignedRole,
          assignedRole: a.assignedRole,
          reason: a.reason,
          requestedAt: '2026-11-30',
          responseAt: null,
          dueAt: a.dueAt,
          plantId: params.plantId,
          version: a.version,
        })),
        delegations: [],
        totalPages: 1,
        totalCount: fallback.length,
        error: null,
      };
    }
    return {
      approvals: [],
      delegations: [],
      totalPages: 1,
      totalCount: 0,
      error: classifyApiError(err, 'Unable to load approvals queue.'),
    };
  }
}

export async function executeApprovalDecision(params: {
  approvalId: string;
  expectedVersion: number;
  decision: 'APPROVE' | 'REJECT' | 'REQUEST_INFO';
  reason: string;
}): Promise<{ ok: boolean; feedback: string | null; error: string | null }> {
  try {
    await approvalsApi.decide(params.approvalId, {
      decision: params.decision,
      reason: params.reason,
      expectedVersion: params.expectedVersion,
    });
    return {
      ok: true,
      feedback: `Successfully recorded decision: ${params.decision} for ${params.approvalId}`,
      error: null,
    };
  } catch (err: unknown) {
    if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true') {
      const { mockRepository } = await import('@/services/mock/MockRepository');
      await mockRepository.decideApproval(
        params.approvalId,
        params.decision,
        params.reason,
        params.expectedVersion
      );
      return {
        ok: true,
        feedback: `Recorded demo decision: ${params.decision} for ${params.approvalId}`,
        error: null,
      };
    }
    return {
      ok: false,
      feedback: null,
      error: formatMutationError(err, 'Error recording approval decision.'),
    };
  }
}

export async function fetchInboundViewData(params: {
  tab: 'receipts' | 'asns';
  plantId: string;
  page: number;
  limit?: number;
}): Promise<{
  receipts: InboundReceiptDto[];
  asns: Array<Record<string, string>>;
  totalPages: number;
  totalCount: number;
  error: ClassifiedApiError | null;
}> {
  try {
    if (params.tab === 'receipts') {
      const res = await inboundApi.listReceipts({
        plantId: params.plantId,
        page: params.page,
        limit: params.limit ?? 20,
      });
      return {
        receipts: res.items,
        asns: [],
        totalPages: res.pagination.totalPages,
        totalCount: res.pagination.total,
        error: null,
      };
    }
    const asnList = await inboundApi.listAsns(params.plantId);
    return { receipts: [], asns: asnList, totalPages: 1, totalCount: asnList.length, error: null };
  } catch (err) {
    if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true' && params.tab === 'receipts') {
      const { mockRepository } = await import('@/services/mock/MockRepository');
      const fallback = await mockRepository.getInboundReceipts();
      return {
        receipts: fallback.map((r) => ({
          ...r,
          plantId: params.plantId,
          status: r.qmsDisposition === 'PASS' ? 'accepted' : 'partially_accepted',
        })),
        asns: [],
        totalPages: 1,
        totalCount: fallback.length,
        error: null,
      };
    }
    return {
      receipts: [],
      asns: [],
      totalPages: 1,
      totalCount: 0,
      error: classifyApiError(err, 'Unable to load inbound receiving data.'),
    };
  }
}

export async function executeQmsRelease(
  grnId: string
): Promise<{ ok: boolean; feedback: string | null; error: string | null }> {
  try {
    await inboundApi.releaseQuarantine(grnId);
    return {
      ok: true,
      feedback:
        'QMS Release Authorized: Stock moved from Quality-Held to Usable in single WMS/ERP inventory ledger update.',
      error: null,
    };
  } catch (err: unknown) {
    if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true') {
      const { mockRepository } = await import('@/services/mock/MockRepository');
      await mockRepository.releaseQuarantine(grnId);
      return {
        ok: true,
        feedback: 'QMS Release Authorized (Demo): Stock moved from Quality-Held to Usable.',
        error: null,
      };
    }
    return {
      ok: false,
      feedback: null,
      error: formatMutationError(err, 'Unable to authorize QMS release.'),
    };
  }
}

export async function fetchOrdersViewData(params: {
  plantId: string;
  status: string;
  category?: string;
  stage?: string;
  plan?: string;
  search?: string;
  page: number;
  limit?: number;
}): Promise<{
  orders: OrderSummaryDto[];
  counts?: { notConfirmed: number; confirmed: number };
  totalPages: number;
  totalOrders: number;
  error: ClassifiedApiError | null;
}> {
  try {
    const res = await ordersApi.list({
      plantId: params.plantId,
      status: params.status,
      category: params.category,
      stage: params.stage,
      plan: params.plan,
      search: params.search,
      page: params.page,
      limit: params.limit ?? 20,
    });
    return {
      orders: res.items,
      counts: res.counts,
      totalPages: res.pagination.totalPages,
      totalOrders: res.pagination.total,
      error: null,
    };
  } catch (err) {
    if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true') {
      const { mockRepository } = await import('@/services/mock/MockRepository');
      const fallback = await mockRepository.getOrders(params.plantId);
      const mapped: OrderSummaryDto[] = fallback.map((o) => ({
        id: o.id,
        orderNumber: o.orderNumber,
        customerPoNo: `PO-${o.orderNumber}`,
        customerId: o.customerId,
        customerName: o.customerName,
        plantId: o.plantId,
        shipTo: o.plantId === 'P01' ? 'Chennai, TN' : 'Noida, UP',
        priority: 'normal',
        paymentTerms: 'Net 30',
        requestedDate: o.requestedDate,
        promisedDate: o.promisedDate,
        feasibilityStatus: o.feasibility.plantCapacityAvailable ? 'feasible' : 'pending',
        status: o.status,
        currency: o.currency,
        totalAmount: o.totalAmount,
        totalUnits: o.items.reduce((s, i) => s + i.quantity, 0),
        lineCount: o.items.length,
        financeStatus:
          o.financeGate.status === 'PASS' ? 'PASS' : o.financeGate.status === 'FAIL' ? 'FAIL' : 'PENDING',
        shortageCount: o.inventoryGate.shortageItemsCount,
        createdAt: '2026-11-26',
        updatedAt: '2026-11-30',
        version: o.version,
      }));
      return { orders: mapped, totalPages: 1, totalOrders: mapped.length, error: null };
    }
    return {
      orders: [],
      totalPages: 1,
      totalOrders: 0,
      error: classifyApiError(err, 'Unable to load customer orders.'),
    };
  }
}

export async function fetchCommandCentreData(plantId: string): Promise<{
  dashboard: DashboardDto | null;
  health: DatasetHealthDto | null;
  pipeline: AgentPipelineDto | null;
  error: ClassifiedApiError | null;
}> {
  try {
    const [dashboard, health, pipeline] = await Promise.all([
      dashboardApi.getDashboard(plantId),
      systemApi.getDatasetHealth(),
      agentOpsApi.getPipeline(plantId),
    ]);
    return { dashboard, health, pipeline, error: null };
  } catch (err) {
    if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true') {
      const { mockRepository } = await import('@/services/mock/MockRepository');
      const [orders, shortages, approvals] = await Promise.all([
        mockRepository.getOrders(plantId),
        mockRepository.getShortages(plantId),
        mockRepository.getApprovals(),
      ]);
      const totalUnits = orders.reduce(
        (sum, o) => sum + o.items.reduce((s, it) => s + it.quantity, 0),
        0
      );
      const revRisk = shortages.reduce((sum, s) => sum + s.revenueAtRiskInr, 0);
      return {
        dashboard: {
          kpis: {
            totalOrdersCount: orders.length,
            activeOrdersCount: orders.length,
            activeUnits: totalUnits,
            openShortagesCount: shortages.length,
            totalShortagesCount: shortages.length,
            revenueAtRiskInr: revRisk,
            pendingApprovalsCount: approvals.filter((a) => a.status === 'ACTIONABLE').length,
            totalApprovalsCount: approvals.length,
            onTimeDeliveryPct: 98.4,
            openPurchaseOrdersCount: 1,
            inTransitShipmentsCount: 1,
            rfqsCount: 1,
          },
          stages: {
            intakeCleared: orders.length,
            shortagesOpen: shortages.length,
            awardsRecommended: 1,
            inProduction: 1,
            dispatchedInTransit: 1,
          },
          plantCapacity: [
            {
              plantId: 'P01',
              plantName: 'Chennai Plant (P01)',
              state: 'TN',
              utilizationPct: 82,
              workCentersCount: 3,
              specialization: 'Specialized in 5G Flagship Assembly (Apex / Orion)',
            },
            {
              plantId: 'P02',
              plantName: 'Noida Plant (P02)',
              state: 'UP',
              utilizationPct: 64,
              workCentersCount: 3,
              specialization: 'Specialized in Budget 4G Series (Pulse)',
            },
          ],
          highlightOrder: orders[0]
            ? {
                orderId: orders[0].id,
                customerPoNo: orders[0].orderNumber,
                status: orders[0].status,
                plantId: orders[0].plantId,
              }
            : null,
          agentsActiveCount: 5,
        },
        health: null,
        pipeline: null,
        error: null,
      };
    }
    return {
      dashboard: null,
      health: null,
      pipeline: null,
      error: classifyApiError(err, 'Unable to load Command Centre telemetry.'),
    };
  }
}

export async function fetchSuppliersData<T = unknown>(): Promise<{
  suppliers: T[];
  error: ClassifiedApiError | null;
}> {
  try {
    const res = await suppliersApi.list();
    return { suppliers: res as T[], error: null };
  } catch (err) {
    return {
      suppliers: [],
      error: classifyApiError(err, 'Unable to load supplier directory.'),
    };
  }
}

export async function fetchAgentOpsData(plantId: string): Promise<{
  ops: AgentOperationsDto | null;
  pipeline: AgentPipelineDto | null;
  integrations: IntegrationHealthDto | null;
  error: ClassifiedApiError | null;
}> {
  const [opsRes, pipeRes, intRes] = await Promise.allSettled([
    agentOpsApi.getOperations(plantId),
    agentOpsApi.getPipeline(plantId),
    agentOpsApi.getIntegrations(plantId),
  ]);
  return {
    ops: opsRes.status === 'fulfilled' ? opsRes.value : null,
    pipeline: pipeRes.status === 'fulfilled' ? pipeRes.value : null,
    integrations: intRes.status === 'fulfilled' ? intRes.value : null,
    error:
      opsRes.status === 'rejected'
        ? classifyApiError(opsRes.reason, 'Unable to load agent operations status.')
        : null,
  };
}
