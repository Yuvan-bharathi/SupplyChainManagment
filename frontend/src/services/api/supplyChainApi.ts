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
  ReconciliationReportDto,
  RecordTrackingEventRequest,
  ResolvePodDisputeRequest,
  RfqDto,
  ProcurementHistoryDto,
  RecordDto,
  AuditActionDto,
  ApprovalEvidenceDto,
  AwardListItemDto,
  PurchaseOrderDetailDto,
  QuoteAttachmentDto,
  SourcingMaterialDto,
  SpreadsheetPreviewDto,
  ShipmentDetailDto,
  ShipmentDto,
  ShortageDto,
  SubmitPodRequest,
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

  createTransfer: (payload: { materialId: string; fromPlant: string; toPlant: string; quantity: number }) =>
    apiClient.post<any>('/inventory/transfers', payload),

  requestTransferExecution: (transferId: string) =>
    apiClient.post<any>(`/inventory/transfers/${encodeURIComponent(transferId)}/request-execution`),
};

export const procurementApi = {
  listRfqs: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<RfqDto> & { attachmentStorageAvailable: boolean }>('/procurement/rfqs', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  getRfq: (rfqId: string) =>
    apiClient.get<RfqDto & { attachmentStorageAvailable: boolean }>(`/procurement/rfqs/${encodeURIComponent(rfqId)}`),

  createRfq: (payload: { materialId: string; quantity: number; deadline: string; plantId?: string }) =>
    apiClient.post<{ id: string; rfqNumber: string; invitedSupplierCount: number }>('/procurement/rfqs', payload),

  listMaterials: (plantId?: string) =>
    apiClient.get<SourcingMaterialDto[]>('/procurement/materials', { plant_id: plantId }),

  createAward: (payload: { rfqId: string; quoteId: string; reason: string }) =>
    apiClient.post<{ awardId: string; poId: string }>('/procurement/awards', payload),

  listAwards: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<AwardListItemDto>>('/procurement/awards', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  getHistory: (params: { plantId?: string; dateFrom?: string; dateTo?: string; materialId?: string; supplierId?: string }) =>
    apiClient.get<ProcurementHistoryDto>('/procurement/history', {
      plant_id: params.plantId,
      date_from: params.dateFrom,
      date_to: params.dateTo,
      material_id: params.materialId,
      supplier_id: params.supplierId,
    }),

  listPurchaseOrders: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<any>>('/procurement/purchase-orders', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  getPurchaseOrder: (poId: string) =>
    apiClient.get<PurchaseOrderDetailDto>(`/procurement/purchase-orders/${encodeURIComponent(poId)}`),

  approvePurchaseOrder: (poId: string) =>
    apiClient.post<any>(`/procurement/purchase-orders/${encodeURIComponent(poId)}/approve`),

  listQuoteAttachments: (quoteId: string) =>
    apiClient.get<{ storageAvailable: boolean; items: QuoteAttachmentDto[] }>(
      `/procurement/quotes/${encodeURIComponent(quoteId)}/attachments`
    ),

  getAttachmentFile: (attachmentId: string) =>
    apiClient.getBlob(`/procurement/attachments/${encodeURIComponent(attachmentId)}/content`),

  previewAttachment: (attachmentId: string) =>
    apiClient.get<SpreadsheetPreviewDto>(`/procurement/attachments/${encodeURIComponent(attachmentId)}/preview`),
};

export const approvalsApi = {
  getEvidence: (approvalId: string) =>
    apiClient.get<ApprovalEvidenceDto>(`/approvals/${encodeURIComponent(approvalId)}/evidence`),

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

export const recordsApi = {
  /** `path` is built by the caller from fixed route prefixes and an encoded id. */
  get: (path: string) => apiClient.get<RecordDto>(path),
  listActions: (params?: { page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<AuditActionDto>>('/audit/actions', { page: params?.page, limit: params?.limit }),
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
