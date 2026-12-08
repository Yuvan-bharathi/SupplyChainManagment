export interface QueryTenantScope {
  tenantId: string;
  plantId: string;
  userId: string;
}

export const queryKeys = {
  dashboard: (scope: QueryTenantScope) =>
    ['dashboard', scope.tenantId, scope.plantId, scope.userId] as const,

  orders: {
    all: (scope: QueryTenantScope) =>
      ['orders', scope.tenantId, scope.plantId, scope.userId] as const,
    list: (scope: QueryTenantScope, filters: { status: string; page: number; limit: number }) =>
      ['orders', scope.tenantId, scope.plantId, scope.userId, 'list', filters] as const,
    detail: (scope: QueryTenantScope, orderId: string) =>
      ['orders', scope.tenantId, scope.plantId, scope.userId, 'detail', orderId] as const,
  },

  returns: {
    all: (scope: QueryTenantScope) =>
      ['returns', scope.tenantId, scope.plantId, scope.userId] as const,
    list: (scope: QueryTenantScope, filters: { returnType: string; status: string; limit: number }) =>
      ['returns', scope.tenantId, scope.plantId, scope.userId, 'list', filters] as const,
    detail: (scope: QueryTenantScope, rmaId: string) =>
      ['returns', scope.tenantId, scope.plantId, scope.userId, 'detail', rmaId] as const,
  },

  debitNotes: {
    all: (scope: QueryTenantScope) =>
      ['debit-notes', scope.tenantId, scope.plantId, scope.userId] as const,
    list: (scope: QueryTenantScope, filters: { status: string; limit: number }) =>
      ['debit-notes', scope.tenantId, scope.plantId, scope.userId, 'list', filters] as const,
    detail: (scope: QueryTenantScope, debitNoteId: string) =>
      ['debit-notes', scope.tenantId, scope.plantId, scope.userId, 'detail', debitNoteId] as const,
  },

  inventory: {
    all: (scope: QueryTenantScope) =>
      ['inventory', scope.tenantId, scope.plantId, scope.userId] as const,
  },

  approvals: {
    all: (scope: QueryTenantScope) =>
      ['approvals', scope.tenantId, scope.plantId, scope.userId] as const,
  },
};
