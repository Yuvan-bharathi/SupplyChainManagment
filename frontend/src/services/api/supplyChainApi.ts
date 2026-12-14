import { apiClient } from './client';
import { newIdempotencyKey } from './agentLiveApi';
import type {
  AgentOperationsDto,
  AgentPipelineDto,
  AnalyticsOverviewDto,
  ApprovalDelegationDto,
  ApprovalDto,
  AuditTelemetryDto,
  CancelShipmentRequest,
  CreateShipmentRequest,
  DashboardDto,
  DatasetHealthDto,
  DispatchShipmentRequest,
  FailDeliveryRequest,
  InboundReceiptDto,
  IntegrationHealthDto,
  InventorySummaryDto,
  OrderDetailDto,
  OrderSummaryDto,
  PaginatedResponse,
  ReconciliationReportDto,
  RecordTrackingEventRequest,
  ResolvePodDisputeRequest,
  RfqDto,
  ShipmentDetailDto,
  ShipmentDto,
  ShortageDto,
  SubmitPodRequest,
  WorkflowExceptionDto,
} from './types';

export const systemApi = {
  getDatasetHealth: (signal?: AbortSignal) => apiClient.get<DatasetHealthDto>('/system/dataset-health', undefined, signal),
  getNotifications: (signal?: AbortSignal) => apiClient.get<Array<Record<string, string>>>('/me/notifications', undefined, signal),
  getWorkspaces: (signal?: AbortSignal) =>
    apiClient.get<{ tenantId: string; plants: Array<Record<string, string>>; allowedPlants: string[] }>('/workspaces', undefined, signal),
};

export const dashboardApi = {
  getDashboard: (plantId?: string, signal?: AbortSignal) => apiClient.get<DashboardDto>('/dashboard', { plant_id: plantId }, signal),
};

export const ordersApi = {
  list: (params?: { plantId?: string; status?: string; search?: string; page?: number; limit?: number }, signal?: AbortSignal) =>
    apiClient.get<PaginatedResponse<OrderSummaryDto>>('/orders', {
      plant_id: params?.plantId,
      status: params?.status,
      search: params?.search,
      page: params?.page,
      limit: params?.limit,
    }, signal),

  getById: (orderId: string, plantId?: string, signal?: AbortSignal) =>
    apiClient.get<OrderDetailDto>(`/orders/${encodeURIComponent(orderId)}`, { plant_id: plantId }, signal),

  create: (payload: {
    customerId?: string;
    customerPoNo?: string;
    productId?: string;
    quantity?: number;
    requestedDate?: string;
    plantId?: string;
    shipTo?: string;
  }) => apiClient.post<OrderSummaryDto>('/orders', payload),

  validate: (orderId: string) => apiClient.post<OrderDetailDto>(`/orders/${encodeURIComponent(orderId)}/validate`),

  getWorkflow: (orderId: string) =>
    apiClient.get<{ orderId: string; workflows: OrderDetailDto['workflows']; statusHistory: OrderDetailDto['statusHistory'] }>(
      `/orders/${encodeURIComponent(orderId)}/workflow`
    ),

  createFulfilmentProposal: (
    orderId: string,
    payload: {
      splits: Array<{ orderItemId: string; quantity: number; requestedDate?: string; notes?: string }>;
      rationale?: string;
    },
    idempotencyKey?: string
  ) =>
    apiClient.post<NonNullable<OrderDetailDto['fulfilmentProposals']>[number]>(
      `/orders/${encodeURIComponent(orderId)}/fulfilment-proposals`,
      payload,
      idempotencyKey
    ),

  recordFulfilmentCustomerAcceptance: (
    orderId: string,
    proposalId: string,
    payload: {
      acceptedBy: string;
      decision?: 'ACCEPTED' | 'REJECTED';
      acceptedAt?: string;
      evidenceRefs?: unknown[];
      notes?: string;
    },
    idempotencyKey?: string
  ) =>
    apiClient.post<NonNullable<OrderDetailDto['fulfilmentProposals']>[number]>(
      `/orders/${encodeURIComponent(orderId)}/fulfilment-proposals/${encodeURIComponent(proposalId)}/customer-acceptance`,
      payload,
      idempotencyKey
    ),
};

export const inventoryApi = {
  getSummary: (plantId?: string, deductSafetyStock = true) =>
    apiClient.get<InventorySummaryDto[]>('/inventory/summary', {
      plant_id: plantId,
      deduct_safety_stock: deductSafetyStock,
    }),

  getMaterialDetail: (materialId: string, plantId?: string) =>
    apiClient.get<any>(`/inventory/materials/${encodeURIComponent(materialId)}`, { plant_id: plantId }),

  getShortages: (plantId?: string) => apiClient.get<ShortageDto[]>('/inventory/shortages', { plant_id: plantId }),

  getLedger: (params?: { plantId?: string; materialId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<any>>('/inventory/ledger', {
      plant_id: params?.plantId,
      material_id: params?.materialId,
      page: params?.page,
      limit: params?.limit,
    }),

  getTransfers: (plantId?: string) => apiClient.get<any[]>('/inventory/transfers', { plant_id: plantId }),

  createTransfer: (payload: { materialId: string; fromPlant: string; toPlant: string; quantity: number }) =>
    apiClient.post<any>('/inventory/transfers', payload),

  requestTransferExecution: (transferId: string) =>
    apiClient.post<any>(`/inventory/transfers/${encodeURIComponent(transferId)}/request-execution`),

  getCycleCounts: (plantId?: string) =>
    apiClient.get<any>('/inventory/cycle-counts', { plant_id: plantId }),

  createCycleCount: (payload: {
    materialId: string;
    locationId: string;
    countedQty: number;
    lotId?: string;
    plantId?: string;
  }) => apiClient.post<any>('/inventory/cycle-counts', payload),

  getForecasts: (plantId?: string) =>
    apiClient.get<any>('/inventory/forecasts', { plant_id: plantId }),
};

export const procurementApi = {
  listRfqs: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<RfqDto>>('/procurement/rfqs', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  createRfq: (payload: { materialId: string; quantity: number; deadline: string; plantId?: string }) =>
    apiClient.post<any>('/procurement/rfqs', payload),

  createAgentDraftRfq: (payload: {
    plantId?: string;
    materialId: string;
    quantity?: number;
    needByDate?: string;
    agentRationale?: string;
    recommendedSupplierId?: string;
  }) => apiClient.post<RfqDto>('/procurement/rfqs/agent-draft', payload, newIdempotencyKey()),

  decideAgentDraftRfq: (rfqId: string, payload: { decision: 'APPROVE' | 'REJECT'; reason?: string }) =>
    apiClient.post<any>(`/procurement/rfqs/${encodeURIComponent(rfqId)}/approve-draft`, payload, newIdempotencyKey()),

  submitQuote: (
    rfqId: string,
    payload: {
      supplierId: string;
      unitPrice: number;
      leadTimeDays: number;
      freight?: number;
      dutyTax?: number;
      paymentTerms?: string;
      validUntil?: string;
    },
  ) => apiClient.post<any>(`/procurement/rfqs/${encodeURIComponent(rfqId)}/quotes`, payload),

  createAward: (payload: { rfqId: string; quoteId: string; reason: string }) =>
    apiClient.post<any>('/procurement/awards', payload),

  listPurchaseOrders: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<any>>('/procurement/purchase-orders', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  approvePurchaseOrder: (poId: string) =>
    apiClient.post<any>(`/procurement/purchase-orders/${encodeURIComponent(poId)}/approve`),
};

export const poIntakeApi = {
  uploadDocument: (file: File, plantId?: string, idempotencyKey?: string) => {
    const fd = new FormData();
    fd.append('file', file);
    if (plantId) fd.append('plant_id', plantId);
    return apiClient.postForm<any>('/po-intake/upload', fd, idempotencyKey || newIdempotencyKey());
  },
  listDocuments: () => apiClient.get<any[]>('/po-intake/documents'),
  getDocument: (documentId: string) => apiClient.get<any>(`/po-intake/documents/${encodeURIComponent(documentId)}`),
  getExtraction: (documentId: string) => apiClient.get<any>(`/po-intake/documents/${encodeURIComponent(documentId)}/extraction`),
  submitCorrections: (documentId: string, payload: Record<string, unknown>) =>
    apiClient.post<any>(`/po-intake/documents/${encodeURIComponent(documentId)}/corrections`, payload),
  handoffToOrder: (documentId: string) =>
    apiClient.post<any>(`/po-intake/documents/${encodeURIComponent(documentId)}/handoff`, {}, newIdempotencyKey()),
  processOutboxNext: () =>
    apiClient.post<any>('/po-intake/outbox/process', { maxJobs: 1, maxConcurrency: 1 }),
};

export const approvalsApi = {
  list: (scope: 'assigned' | 'department', params?: { plantId?: string; status?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<ApprovalDto>>(`/approvals/${scope}`, {
      plant_id: params?.plantId,
      status: params?.status,
      page: params?.page,
      limit: params?.limit,
    }),

  decide: (
    approvalId: string,
    payload: { decision: 'APPROVE' | 'REJECT' | 'REQUEST_INFO'; reason: string; expectedVersion: number },
    idempotencyKey?: string
  ) =>
    apiClient.post<{ id: string; status: string; decisionReason: string; responseAt: string; version: number }>(
      `/approvals/${encodeURIComponent(approvalId)}/decisions`,
      payload,
      idempotencyKey
    ),
};

export const inboundApi = {
  listReceipts: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<InboundReceiptDto>>('/inbound/receipts', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  listAsns: (plantId?: string) => apiClient.get<Array<Record<string, string>>>('/inbound/asns', { plant_id: plantId }),

  recordReceipt: (payload: { poId: string; asnId?: string; receivedQty: number; rejectedQty?: number; qcResult?: 'pass' | 'conditional' | 'fail' }) =>
    apiClient.post<InboundReceiptDto>('/inbound/receipts', payload),

  releaseQuarantine: (grnId: string) =>
    apiClient.post<any>(`/inbound/receipts/${encodeURIComponent(grnId)}/qms-release`),
};

export const logisticsApi = {
  listShipments: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<ShipmentDto>>('/logistics/shipments', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  getShipment: (shipmentId: string) =>
    apiClient.get<ShipmentDetailDto>(`/logistics/shipments/${encodeURIComponent(shipmentId)}`),

  createShipment: (payload: CreateShipmentRequest, idempotencyKey?: string) =>
    apiClient.post<any>('/logistics/shipments', payload, idempotencyKey || `shp-create-${Date.now()}`),

  approveBooking: (shipmentId: string) =>
    apiClient.post<any>(`/logistics/shipments/${encodeURIComponent(shipmentId)}/approve-booking`),

  dispatchShipment: (shipmentId: string, payload: DispatchShipmentRequest, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/logistics/shipments/${encodeURIComponent(shipmentId)}/dispatch`,
      payload,
      idempotencyKey || `shp-dispatch-${shipmentId}-${Date.now()}`
    ),

  recordTrackingEvent: (shipmentId: string, payload: RecordTrackingEventRequest, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/logistics/shipments/${encodeURIComponent(shipmentId)}/tracking-events`,
      payload,
      idempotencyKey || `shp-trk-${shipmentId}-${Date.now()}`
    ),

  failDelivery: (shipmentId: string, payload: FailDeliveryRequest, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/logistics/shipments/${encodeURIComponent(shipmentId)}/fail-delivery`,
      payload,
      idempotencyKey || `shp-fail-${shipmentId}-${Date.now()}`
    ),

  cancelShipment: (shipmentId: string, payload: CancelShipmentRequest, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/logistics/shipments/${encodeURIComponent(shipmentId)}/cancel`,
      payload,
      idempotencyKey || `shp-cancel-${shipmentId}-${Date.now()}`
    ),

  submitPod: (shipmentId: string, payload: SubmitPodRequest, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/logistics/shipments/${encodeURIComponent(shipmentId)}/pod`,
      payload,
      idempotencyKey || `shp-pod-${shipmentId}-${Date.now()}`
    ),

  resolvePodDispute: (podId: string, payload: ResolvePodDisputeRequest, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/logistics/pod/${encodeURIComponent(podId)}/resolve-dispute`,
      payload,
      idempotencyKey || `pod-resolve-${podId}-${Date.now()}`
    ),

  getPod: (podId: string) =>
    apiClient.get<any>(`/logistics/pod/${encodeURIComponent(podId)}`),
};

export const delegationsApi = {
  list: (plantId?: string) => apiClient.get<ApprovalDelegationDto[]>('/approvals/delegations', { plant_id: plantId }),
  create: (payload: { delegateUserId: string; scope?: string; validFrom: string; validTo: string; reason: string }) =>
    apiClient.post<ApprovalDelegationDto>('/approvals/delegations', payload),
  revoke: (delegationId: string) =>
    apiClient.delete<any>(`/approvals/delegations/${encodeURIComponent(delegationId)}`),
};

export const exceptionsApi = {
  list: (params?: { plantId?: string; status?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<WorkflowExceptionDto>>('/exceptions', {
      plant_id: params?.plantId,
      status: params?.status,
      page: params?.page,
      limit: params?.limit,
    }),
  resolve: (exceptionId: string, reason: string) =>
    apiClient.post<any>(`/exceptions/${encodeURIComponent(exceptionId)}/resolve`, { reason }),
};

export const analyticsApi = {
  getOverview: (plantId?: string) => apiClient.get<AnalyticsOverviewDto>('/analytics/overview', { plant_id: plantId }),
  getReconciliation: (plantId?: string) =>
    apiClient.get<ReconciliationReportDto>('/analytics/reconciliation', { plant_id: plantId }),
};

export const suppliersApi = {
  list: () => apiClient.get<any[]>('/suppliers'),
};

export const productionApi = {
  getReadiness: (plantId?: string) => apiClient.get<any>('/production/readiness', { plant_id: plantId }),
};

export const agentOpsApi = {
  getOperations: (plantId?: string, signal?: AbortSignal) =>
    apiClient.get<AgentOperationsDto>('/agent-operations/runs', { plant_id: plantId }, signal),
  getPipeline: (plantId?: string, signal?: AbortSignal) =>
    apiClient.get<AgentPipelineDto>('/agent-operations/pipeline', { plant_id: plantId }, signal),
  getIntegrations: (plantId?: string, signal?: AbortSignal) =>
    apiClient.get<IntegrationHealthDto>('/agent-operations/integrations', { plant_id: plantId }, signal),
  retryRun: (taskId: string) => apiClient.post<any>(`/agent-operations/runs/${encodeURIComponent(taskId)}/retry`),
};

export const auditApi = {
  listEvents: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<AuditTelemetryDto>>('/audit/events', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),
};

export const adminApi = {
  getOverview: () => apiClient.get<any>('/admin/overview'),
  inviteUser: (payload: { name: string; email: string; role: string; plantId?: string }) =>
    apiClient.post<any>('/admin/users', payload),
  assignRole: (payload: { userId: string; role: string }) =>
    apiClient.post<any>('/admin/roles/assign', payload),
  updatePolicy: (ruleId: string, patch: { active?: boolean; limitAmount?: string }) =>
    apiClient.patch<any>(`/admin/policies/${encodeURIComponent(ruleId)}`, patch),
};

export const returnsApi = {
  list: (params?: { returnType?: string; status?: string; page?: number; limit?: number }, signal?: AbortSignal) => {
    const query = new URLSearchParams();
    if (params?.returnType && params.returnType !== 'ALL') query.set('return_type', params.returnType);
    if (params?.status && params.status !== 'ALL') query.set('status', params.status);
    if (params?.page) query.set('page', String(params.page));
    if (params?.limit) query.set('limit', String(params.limit));
    const qs = query.toString();
    return apiClient.get<PaginatedResponse<import('./types').ReturnAuthorizationDto>>(
      `/returns${qs ? `?${qs}` : ''}`,
      undefined,
      signal,
    );
  },
  getDetail: (rmaId: string, signal?: AbortSignal) =>
    apiClient.get<import('./types').ReturnAuthorizationDto>(`/returns/${encodeURIComponent(rmaId)}`, undefined, signal),
  create: (payload: {
    returnType: 'customer' | 'supplier';
    orderId?: string;
    shipmentId?: string;
    poId?: string;
    grnId?: string;
    reasonCode: string;
    reasonNotes?: string;
    items: Array<{
      orderItemId?: string;
      grnLineId?: string;
      requestedQty: number;
      materialId?: string;
      lotId?: string;
    }>;
  }, idempotencyKey?: string) =>
    apiClient.post<import('./types').ReturnAuthorizationDto>(
      '/returns',
      payload,
      idempotencyKey || `rma-create-${Date.now()}`,
    ),
  authorize: (rmaId: string, payload?: { expectedVersion?: number }) =>
    apiClient.post<import('./types').ReturnAuthorizationDto>(`/returns/${encodeURIComponent(rmaId)}/authorize`, payload || {}),
  receive: (
    rmaId: string,
    payload: {
      items: Array<{
        returnItemId: string;
        receivedQty: number;
        disposition: 'restock' | 'quarantine' | 'scrap';
        qcResult?: string;
        notes?: string;
        lotId?: string;
        materialId?: string;
      }>;
      expectedVersion?: number;
      notes?: string;
    },
    idempotencyKey?: string,
  ) =>
    apiClient.post<import('./types').ReturnAuthorizationDto>(
      `/returns/${encodeURIComponent(rmaId)}/receive`,
      payload,
      idempotencyKey || `rma-receive-${rmaId}-${Date.now()}`,
    ),
  dispatch: (
    rmaId: string,
    payload: {
      items: Array<{
        returnItemId: string;
        dispatchedQty: number;
        sourceBucket?: 'damaged_rejected' | 'qc_hold' | 'on_hand';
        dispatchRef?: string;
        lotId?: string;
        materialId?: string;
      }>;
      dispatchRef?: string;
      expectedVersion?: number;
    },
    idempotencyKey?: string,
  ) =>
    apiClient.post<import('./types').ReturnAuthorizationDto>(
      `/returns/${encodeURIComponent(rmaId)}/dispatch`,
      payload,
      idempotencyKey || `rma-dispatch-${rmaId}-${Date.now()}`,
    ),
};

export const debitNotesApi = {
  list: (params?: { status?: string; supplierId?: string; page?: number; limit?: number }, signal?: AbortSignal) => {
    const query = new URLSearchParams();
    if (params?.status && params.status !== 'ALL') query.set('status', params.status);
    if (params?.supplierId && params.supplierId !== 'ALL') query.set('supplier_id', params.supplierId);
    if (params?.page) query.set('page', String(params.page));
    if (params?.limit) query.set('limit', String(params.limit));
    const qs = query.toString();
    return apiClient.get<PaginatedResponse<import('./types').DebitNoteDto>>(
      `/debit-notes${qs ? `?${qs}` : ''}`,
      undefined,
      signal,
    );
  },
  getDetail: (debitNoteId: string, signal?: AbortSignal) =>
    apiClient.get<import('./types').DebitNoteDto>(`/debit-notes/${encodeURIComponent(debitNoteId)}`, undefined, signal),
  create: (payload: {
    rmaId: string;
    grnId?: string;
    poId?: string;
    supplierId?: string;
    currencyCode?: string;
    subtotalAmount: number;
    taxAmount?: number;
    freightAmount?: number;
    deductionsAmount?: number;
    totalAmount: number;
    taxBreakdown?: Record<string, unknown>;
    adjustments?: Array<{
      adjustmentType: 'tax' | 'freight' | 'deduction';
      description: string;
      ratePct?: number;
      amount: number;
    }>;
  }, idempotencyKey?: string) =>
    apiClient.post<import('./types').DebitNoteDto>(
      '/debit-notes',
      payload,
      idempotencyKey || `dn-create-${Date.now()}`,
    ),
  submit: (debitNoteId: string, payload?: { expectedVersion?: number }, idempotencyKey?: string) =>
    apiClient.post<import('./types').DebitNoteDto>(
      `/debit-notes/${encodeURIComponent(debitNoteId)}/submit`,
      payload || {},
      idempotencyKey || `dn-submit-${debitNoteId}-${Date.now()}`,
    ),
  financeHandoff: (
    debitNoteId: string,
    payload?: { financeRef?: string; expectedVersion?: number },
    idempotencyKey?: string,
  ) =>
    apiClient.post<import('./types').DebitNoteDto>(
      `/debit-notes/${encodeURIComponent(debitNoteId)}/finance-handoff`,
      payload || {},
      idempotencyKey || `dn-handoff-${debitNoteId}-${Date.now()}`,
    ),
};
