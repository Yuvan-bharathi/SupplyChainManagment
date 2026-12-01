import { apiClient } from './client';
import type {
  AgentOperationsDto,
  AgentPipelineDto,
  ApprovalDto,
  AuditTelemetryDto,
  DashboardDto,
  DatasetHealthDto,
  InboundReceiptDto,
  InventorySummaryDto,
  OrderDetailDto,
  OrderSummaryDto,
  PaginatedResponse,
  RfqDto,
  ShipmentDto,
  ShortageDto,
} from './types';

export const systemApi = {
  getDatasetHealth: () => apiClient.get<DatasetHealthDto>('/system/dataset-health'),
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
};

export const procurementApi = {
  listRfqs: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<RfqDto>>('/procurement/rfqs', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),

  listPurchaseOrders: (params?: { plantId?: string; page?: number; limit?: number }) =>
    apiClient.get<PaginatedResponse<any>>('/procurement/purchase-orders', {
      plant_id: params?.plantId,
      page: params?.page,
      limit: params?.limit,
    }),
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
};
