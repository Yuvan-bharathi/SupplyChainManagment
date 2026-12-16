import { apiClient } from './client';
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
  PurchaseRequisitionDto,
  ReconciliationReportDto,
  RecordTrackingEventRequest,
  ResolvePodDisputeRequest,
  RfqDto,
  ShipmentDetailDto,
  ShipmentDto,
  ShortageDto,
  SubmitPodRequest,
  SupplierQuoteDto,
  WorkflowExceptionDto,
} from './types';

export const systemApi = {
  getDatasetHealth: () => apiClient.get<DatasetHealthDto>('/system/dataset-health'),
  getNotifications: () => apiClient.get<Array<Record<string, string>>>('/me/notifications'),
  getWorkspaces: () =>
    apiClient.get<{ tenantId: string; plants: Array<Record<string, string>>; allowedPlants: string[] }>('/workspaces'),
};

export const dashboardApi = {
  getDashboard: (plantId?: string) => apiClient.get<DashboardDto>('/dashboard', { plant_id: plantId }),
};

export const ordersApi = {
  list: (params?: { plantId?: string; status?: string; search?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<OrderSummaryDto>>('/orders', {
      plant_id: params?.plantId,
      status: params?.status,
      search: params?.search,
      page: params?.page,
      limit: params?.limit,
    }),

  getById: (orderId: string, plantId?: string) =>
    apiClient.get<OrderDetailDto>(`/orders/${encodeURIComponent(orderId)}`, { plant_id: plantId }),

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

  createTransfer: (
    payload: { materialId: string; fromPlant: string; toPlant: string; quantity: number },
    idempotencyKey?: string,
  ) => apiClient.post<any>('/inventory/transfers', payload, idempotencyKey || makeIdempotencyKey()),

  requestTransferExecution: (transferId: string, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/inventory/transfers/${encodeURIComponent(transferId)}/request-execution`,
      {},
      idempotencyKey || makeIdempotencyKey(),
    ),

  approveTransfer: (transferId: string, reason = 'Approved for inter-plant transfer', idempotencyKey?: string) =>
    apiClient.post<any>(
      `/inventory/transfers/${encodeURIComponent(transferId)}/approve`,
      { reason },
      idempotencyKey || makeIdempotencyKey(),
    ),

  rejectTransfer: (transferId: string, reason: string, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/inventory/transfers/${encodeURIComponent(transferId)}/reject`,
      { reason },
      idempotencyKey || makeIdempotencyKey(),
    ),

  dispatchTransfer: (transferId: string, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/inventory/transfers/${encodeURIComponent(transferId)}/dispatch`,
      {},
      idempotencyKey || makeIdempotencyKey(),
    ),

  receiveTransfer: (
    transferId: string,
    payload: { receivedQty?: number; discrepancyReason?: string } = {},
    idempotencyKey?: string,
  ) =>
    apiClient.post<any>(
      `/inventory/transfers/${encodeURIComponent(transferId)}/receive`,
      payload,
      idempotencyKey || makeIdempotencyKey(),
    ),

  cancelTransfer: (transferId: string, reason = 'Cancelled by warehouse', idempotencyKey?: string) =>
    apiClient.post<any>(
      `/inventory/transfers/${encodeURIComponent(transferId)}/cancel`,
      { reason },
      idempotencyKey || makeIdempotencyKey(),
    ),
};

const makeIdempotencyKey = (): string => {
  const c = globalThis.crypto as Crypto | undefined;
  if (c?.randomUUID) return `proc-${c.randomUUID()}`;
  return `proc-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
};

export const procurementApi = {
  listRequisitions: (params?: { plantId?: string; status?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<PurchaseRequisitionDto>>('/procurement/requisitions', {
      plant_id: params?.plantId,
      status: params?.status,
      page: params?.page,
      limit: params?.limit,
    }),

  getRequisition: (prId: string) =>
    apiClient.get<PurchaseRequisitionDto>(`/procurement/requisitions/${encodeURIComponent(prId)}`),

  listReplenishmentProposals: (params?: { plantId?: string; status?: string }) =>
    apiClient.get<
      Array<{
        proposalId: string;
        materialId: string;
        materialCode: string;
        materialName: string;
        plantId: string;
        qtyNeeded: number;
        rationale: string;
        status: string;
        runId: string;
        createdAt: string;
      }>
    >('/procurement/replenishment-proposals', {
      plant_id: params?.plantId,
      status: params?.status,
    }),

  convertProposalToPr: (
    proposalId: string,
    payload: { requiredDate?: string; justification?: string } = {},
    idempotencyKey?: string,
  ) =>
    apiClient.post<{ proposalId: string; requisition: PurchaseRequisitionDto }>(
      `/procurement/replenishment-proposals/${encodeURIComponent(proposalId)}/convert-to-pr`,
      payload,
      idempotencyKey || makeIdempotencyKey(),
    ),

  createRequisition: (
    payload: {
      plantId?: string;
      justification: string;
      requiredDate: string;
      materialId?: string;
      quantity?: number;
      lines?: Array<{ materialId: string; quantity: number }>;
    },
    idempotencyKey?: string,
  ) => apiClient.post<PurchaseRequisitionDto>('/procurement/requisitions', payload, idempotencyKey || makeIdempotencyKey()),

  updateRequisition: (
    prId: string,
    payload: { status?: string; justification?: string; requiredDate?: string },
    idempotencyKey?: string,
  ) =>
    apiClient.patch<PurchaseRequisitionDto>(
      `/procurement/requisitions/${encodeURIComponent(prId)}`,
      payload,
      idempotencyKey || makeIdempotencyKey(),
    ),

  convertRequisitionToRfq: (
    prId: string,
    payload: { deadline?: string; supplierIds?: string[] },
    idempotencyKey?: string,
  ) =>
    apiClient.post<{ requisition: PurchaseRequisitionDto; rfq: RfqDto }>(
      `/procurement/requisitions/${encodeURIComponent(prId)}/convert-to-rfq`,
      payload,
      idempotencyKey || makeIdempotencyKey(),
    ),

  listRfqs: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<RfqDto>>('/procurement/rfqs', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  createRfq: (
    payload: {
      materialId?: string;
      quantity?: number;
      lines?: Array<{ materialId: string; quantity: number }>;
      deadline: string;
      plantId?: string;
      supplierIds?: string[];
    },
    idempotencyKey?: string,
  ) => apiClient.post<RfqDto>('/procurement/rfqs', payload, idempotencyKey || makeIdempotencyKey()),

  listRfqQuotes: (rfqId: string) =>
    apiClient.get<SupplierQuoteDto[]>(`/procurement/rfqs/${encodeURIComponent(rfqId)}/quotes`),

  submitRfqQuote: (
    rfqId: string,
    payload: {
      supplierId: string;
      leadTimeDays: number;
      currencyCode?: string;
      validUntil: string;
      paymentTerms?: string;
      unitPrice?: number;
      freight?: number;
      dutyTax?: number;
      lines?: Array<{
        materialId: string;
        quantity?: number;
        unitPrice: number;
        freight?: number;
        dutyTax?: number;
      }>;
    },
    idempotencyKey?: string,
  ) =>
    apiClient.post<SupplierQuoteDto>(
      `/procurement/rfqs/${encodeURIComponent(rfqId)}/quotes`,
      payload,
      idempotencyKey || makeIdempotencyKey(),
    ),

  createAward: (
    payload: { rfqId: string; quoteId: string; reason: string; awardedQuantity?: number },
    idempotencyKey?: string,
  ) => apiClient.post<any>('/procurement/awards', payload, idempotencyKey || makeIdempotencyKey()),

  listPurchaseOrders: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<any>>('/procurement/purchase-orders', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  approvePurchaseOrder: (poId: string, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/procurement/purchase-orders/${encodeURIComponent(poId)}/approve`,
      {},
      idempotencyKey || makeIdempotencyKey(),
    ),

  listContracts: (plantId?: string) =>
    apiClient.get<any[]>('/procurement/contracts', { plant_id: plantId }),
};

export const warehouseApi = {
  listProductionOrders: (plantId?: string) =>
    apiClient.get<any[]>('/warehouse/production-orders', { plant_id: plantId }),

  issueMaterial: (
    payload: { materialId: string; quantity: number; plantId?: string; workOrderId?: string; reference?: string },
    idempotencyKey?: string,
  ) =>
    apiClient.post<any>('/warehouse/material-issues', payload, idempotencyKey || makeIdempotencyKey()),

  recordCycleCount: (
    payload: { materialId: string; countedQty: number; plantId?: string; reason?: string },
    idempotencyKey?: string,
  ) =>
    apiClient.post<any>('/warehouse/cycle-counts', payload, idempotencyKey || makeIdempotencyKey()),

  receiveFinishedGoods: (
    payload: {
      materialId: string;
      quantity: number;
      qcResult?: 'pass' | 'conditional' | 'fail';
      workOrderId?: string;
      lotId?: string;
      plantId?: string;
    },
    idempotencyKey?: string,
  ) =>
    apiClient.post<any>('/warehouse/finished-goods/receive', payload, idempotencyKey || makeIdempotencyKey()),

  recordScrap: (
    payload: {
      materialId: string;
      quantity: number;
      sourceBucket?: 'on_hand' | 'qc_hold';
      reason: string;
      workOrderId?: string;
      plantId?: string;
    },
    idempotencyKey?: string,
  ) =>
    apiClient.post<any>('/warehouse/scrap', payload, idempotencyKey || makeIdempotencyKey()),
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

  listNcrDrafts: (plantId?: string) => apiClient.get<{ ncrs: any[] }>('/inbound/ncr-drafts', { plant_id: plantId }),

  getReceiptNcrDraft: (receiptId: string) =>
    apiClient.get<any>(`/inbound/receipts/${encodeURIComponent(receiptId)}/ncr-draft`),

  recordReceipt: (
    payload: {
      poId: string;
      poLineId?: string;
      materialId?: string;
      plantId?: string;
      asnId?: string;
      receivedQty: number;
      rejectedQty?: number;
      qcResult?: 'pass' | 'conditional' | 'fail';
      passedQty?: number;
      conditionalQty?: number;
      failedQty?: number;
    },
    idempotencyKey?: string,
  ) => apiClient.post<InboundReceiptDto>('/inbound/receipts', payload, idempotencyKey || makeIdempotencyKey()),

  releaseQuarantine: (grnId: string, releasedQty?: number, idempotencyKey?: string) =>
    apiClient.post<any>(
      `/inbound/receipts/${encodeURIComponent(grnId)}/qms-release`,
      releasedQty !== undefined ? { releasedQty } : {},
      idempotencyKey || makeIdempotencyKey(),
    ),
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
  getOperations: (plantId?: string) => apiClient.get<AgentOperationsDto>('/agent-operations/runs', { plant_id: plantId }),
  getPipeline: (plantId?: string) => apiClient.get<AgentPipelineDto>('/agent-operations/pipeline', { plant_id: plantId }),
  getIntegrations: (plantId?: string) => apiClient.get<IntegrationHealthDto>('/agent-operations/integrations', { plant_id: plantId }),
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
  list: (params?: { returnType?: string; status?: string; page?: number; limit?: number }) => {
    const query = new URLSearchParams();
    if (params?.returnType && params.returnType !== 'ALL') query.set('return_type', params.returnType);
    if (params?.status && params.status !== 'ALL') query.set('status', params.status);
    if (params?.page) query.set('page', String(params.page));
    if (params?.limit) query.set('limit', String(params.limit));
    const qs = query.toString();
    return apiClient.get<PaginatedResponse<import('./types').ReturnAuthorizationDto>>(
      `/returns${qs ? `?${qs}` : ''}`,
    );
  },
  getDetail: (rmaId: string) =>
    apiClient.get<import('./types').ReturnAuthorizationDto>(`/returns/${encodeURIComponent(rmaId)}`),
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
  list: (params?: { status?: string; supplierId?: string; page?: number; limit?: number }) => {
    const query = new URLSearchParams();
    if (params?.status && params.status !== 'ALL') query.set('status', params.status);
    if (params?.supplierId && params.supplierId !== 'ALL') query.set('supplier_id', params.supplierId);
    if (params?.page) query.set('page', String(params.page));
    if (params?.limit) query.set('limit', String(params.limit));
    const qs = query.toString();
    return apiClient.get<PaginatedResponse<import('./types').DebitNoteDto>>(
      `/debit-notes${qs ? `?${qs}` : ''}`,
    );
  },
  getDetail: (debitNoteId: string) =>
    apiClient.get<import('./types').DebitNoteDto>(`/debit-notes/${encodeURIComponent(debitNoteId)}`),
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

export const agentTriggersApi = {
  triggerShortageScan: (payload?: { plantId?: string; limit?: number }, idempotencyKey?: string) =>
    apiClient.post<any>('/agent/workflows/shortage-scan', payload || {}, idempotencyKey || makeIdempotencyKey()),

  recommendRfqAward: (rfqId: string, idempotencyKey?: string) =>
    apiClient.post<any>('/agent/proposals/rfq-award', { rfqId }, idempotencyKey || makeIdempotencyKey()),

  proposeRebalance: (payload?: { plantId?: string; materialId?: string }, idempotencyKey?: string) =>
    apiClient.post<any>('/agent/proposals/rebalance', payload || {}, idempotencyKey || makeIdempotencyKey()),
};

export interface DocumentRecordDto {
  documentId: string;
  tenantId: string;
  docType: string;
  title: string;
  documentNumber: string;
  entityId: string;
  orderId?: string | null;
  fileName: string;
  sizeBytes: number;
  sha256: string;
  status: 'draft' | 'approved' | 'rejected' | 'issued' | 'superseded';
  createdBy: string;
  createdAt: string;
  reviewedBy?: string | null;
  reviewedAt?: string | null;
  issuedBy?: string | null;
  issuedAt?: string | null;
  reviewNote?: string | null;
}

export const documentsApi = {
  list: (params?: { docType?: string; status?: string; entityId?: string; orderId?: string }) =>
    apiClient.get<DocumentRecordDto[]>('/documents', {
      doc_type: params?.docType,
      status: params?.status,
      entity_id: params?.entityId,
      order_id: params?.orderId,
    }),

  generate: (
    payload: { docType: string; entityId: string; orderId?: string; extraFacts?: Record<string, unknown> },
    idempotencyKey?: string,
  ) => apiClient.post<DocumentRecordDto>('/documents/generate', payload, idempotencyKey || makeIdempotencyKey()),

  approve: (documentId: string, note?: string) =>
    apiClient.post<DocumentRecordDto>(`/documents/${encodeURIComponent(documentId)}/approve`, { note: note || null }),

  reject: (documentId: string, reason: string) =>
    apiClient.post<DocumentRecordDto>(`/documents/${encodeURIComponent(documentId)}/reject`, { reason }),

  issue: (documentId: string, note?: string) =>
    apiClient.post<DocumentRecordDto>(`/documents/${encodeURIComponent(documentId)}/issue`, { note: note || null }),

  fetchFileBlob: async (documentId: string, download = false): Promise<{ blobUrl: string; fileName: string }> => {
    const ctx = apiClient.getContext();
    const baseUrl = (import.meta as any).env?.VITE_API_BASE_URL || '/api/v1';
    const headers: Record<string, string> = {
      'X-Tenant-Id': ctx.tenantId,
      'X-Plant-Id': ctx.plantId,
    };
    if ((import.meta as any).env?.DEV && ctx.devUserId && ctx.devRole) {
      headers['X-Dev-User-Id'] = ctx.devUserId;
      headers['X-Dev-Role'] = ctx.devRole;
    }
    const res = await fetch(`${baseUrl}/documents/${encodeURIComponent(documentId)}/file?download=${download}`, {
      headers,
      credentials: 'include',
    });
    if (!res.ok) {
      throw new Error(`Unable to load document PDF (${res.status}).`);
    }
    const blob = await res.blob();
    const blobUrl = URL.createObjectURL(blob);
    return { blobUrl, fileName: `${documentId}.pdf` };
  },
};

export const manufacturingPluginApi = {
  getSkills: () => apiClient.get<any>('/manufacturing/skills'),
  runMorningPulse: (plantId?: string) => apiClient.post<any>('/manufacturing/morning-pulse', { plantId }),
  runNcrCapa: (plantId?: string) => apiClient.post<any>('/manufacturing/ncr-capa', { plantId }),
  runBreakdownDiagnosis: (plantId?: string) => apiClient.post<any>('/manufacturing/breakdown-diagnosis', { plantId }),
  runQuoteBuildup: (payload?: { orderId?: string; quantity?: number }) =>
    apiClient.post<any>('/manufacturing/quote-buildup', payload || {}),
};
