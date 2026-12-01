import type { IncomingMessage } from 'node:http';
import type { RelationalDataStore, CsvRow } from '../data/DataStore.ts';

export interface RequestContext {
  tenantId: string;
  allowedTenants: string[];
  plantId: string | null;
  userId: string;
  role: string;
  permissions: string[];
  allowedPlants: string[];
}

export class HttpError extends Error {
  statusCode: number;
  code: string;
  details?: unknown;

  constructor(statusCode: number, code: string, message: string, details?: unknown) {
    super(message);
    this.statusCode = statusCode;
    this.code = code;
    this.details = details;
  }
}

const ROLE_PERMISSION_MAP: Record<string, string[]> = {
  'Platform Administrator': [
    'system.all',
    'platform.dashboard.view',
    'platform.settings.manage',
    'tenant.view',
    'tenant.configure',
    'user.view',
    'user.invite',
    'role.view',
    'role.assign',
    'policy.view',
    'policy.manage',
    'order.view',
    'inventory.view',
    'rfq.view',
    'approval.assigned.view',
    'approval.department.view',
    'approval.decide',
    'grn.view',
    'grn.record',
    'shipment.view',
    'audit.view',
    'agent_run.view',
  ],
  'Supply Chain Manager': [
    'platform.dashboard.view',
    'order.view',
    'order.validate',
    'inventory.view',
    'inventory.ledger.view',
    'inventory.batch.view',
    'inventory.transfer.propose',
    'rfq.view',
    'quotation.compare',
    'supplier.view',
    'supplier.performance.view',
    'production_plan.view',
    'production_readiness.view',
    'shipment.view',
    'asn.view',
    'grn.view',
    'approval.assigned.view',
    'approval.department.view',
    'approval.decide',
    'exception.view',
    'exception.resolve',
    'analytics.view',
    'quality_handoff.request',
  ],
  'Order Manager': [
    'platform.dashboard.view',
    'order.view',
    'order.create',
    'order.update_draft',
    'order.validate',
    'inventory.view',
    'exception.view',
  ],
  'Order Commitment Approver': [
    'platform.dashboard.view',
    'order.view',
    'order.commitment.approve',
    'approval.assigned.view',
    'approval.decide',
  ],
  'Inventory Manager': [
    'platform.dashboard.view',
    'inventory.view',
    'inventory.ledger.view',
    'inventory.batch.view',
    'inventory.transfer.propose',
    'inventory.transfer.approve',
    'inventory.transfer.execution.request',
    'order.view',
    'asn.view',
    'grn.view',
    'production_readiness.view',
  ],
  'Warehouse / Receiving User': [
    'platform.dashboard.view',
    'asn.view',
    'grn.view',
    'grn.record',
    'receipt.discrepancy.record',
    'quality_inspection.handoff.request',
    'inventory.view',
    'inventory.ledger.view',
    'inventory.transfer.execution.request',
  ],
  'Buyer / Procurement User': [
    'platform.dashboard.view',
    'rfq.view',
    'rfq.create',
    'rfq.issue.request',
    'quotation.compare',
    'supplier.award.recommend',
    'supplier.award.approve',
    'purchase_order.draft.view',
    'purchase_order.draft.approve',
    'purchase_order.send_to_erp',
    'supplier.view',
    'supplier.performance.view',
    'approval.assigned.view',
    'approval.decide',
    'inventory.view',
  ],
  'Logistics Manager': [
    'platform.dashboard.view',
    'shipment.view',
    'shipment.create.request',
    'shipment.track',
    'pod.review',
    'order.view',
  ],
  'Logistics Lead': [
    'platform.dashboard.view',
    'shipment.view',
    'shipment.booking.approve',
    'approval.assigned.view',
    'approval.decide',
  ],
  'Quality User': [
    'platform.dashboard.view',
    'quality_status.view',
    'quality_handoff.request',
    'grn.view',
    'inventory.batch.view',
    'approval.assigned.view',
  ],
  'Finance Approver / User': [
    'platform.dashboard.view',
    'finance_gate.view',
    'finance_action.request',
    'purchase_order.draft.view',
    'purchase_order.draft.approve',
    'approval.assigned.view',
    'approval.decide',
    'pod.review',
  ],
  'Level Approver (DoA)': [
    'platform.dashboard.view',
    'approval.assigned.view',
    'approval.department.view',
    'approval.decide',
    'approval.delegate',
    'supplier.award.approve',
  ],
  Auditor: [
    'platform.dashboard.view',
    'audit.view',
    'audit.export',
    'order.view',
    'inventory.view',
    'inventory.ledger.view',
    'inventory.batch.view',
    'rfq.view',
    'shipment.view',
    'pod.review',
    'asn.view',
    'grn.view',
    'analytics.view',
    'agent_run.view',
  ],
  'Platform Support / Operations': [
    'platform.dashboard.view',
    'agent_run.view',
    'agent_task.view',
    'agent.retry.technical',
    'integration.view',
    'integration.manage',
    'exception.view',
    'exception.resolve',
    'order.view',
  ],
};

const DEV_PERSONA_CONFIG: Record<string, { allowedTenants: string[]; allowedPlants: string[] }> = {
  'USR-01': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-02': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-03': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-04': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-05': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-06': { allowedTenants: ['T001'], allowedPlants: ['P01'] },
  'USR-07': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-08': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-09': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-10': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-11': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-12': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-13': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-14': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-15': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-16': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
  'USR-PROD-ACTIVE': { allowedTenants: ['T001'], allowedPlants: ['P01', 'P02'] },
};

function resolveUserAllowedTenants(
  userId: string,
  store: RelationalDataStore,
  isProd: boolean
): { allowedTenants: string[]; devFallback: { allowedTenants: string[]; allowedPlants: string[] } | null } {
  const userRow = store.usersById.get(userId);
  if (userRow && String(userRow.is_active || 'true').toLowerCase() === 'false') {
    throw new HttpError(403, 'USER_INACTIVE', `User "${userId}" is inactive.`);
  }

  const plantGrantTenants = store
    .getTable('user_plants')
    .filter((r) => r.user_id === userId && r.tenant_id)
    .map((r) => r.tenant_id);

  const explicitTenants = new Set<string>();
  if (userRow?.tenant_id) explicitTenants.add(userRow.tenant_id);
  for (const t of plantGrantTenants) explicitTenants.add(t);

  if (explicitTenants.size > 0) {
    return { allowedTenants: Array.from(explicitTenants), devFallback: null };
  }

  // Strictly bound dev persona IDs only outside production; never fall back to all active tenants.
  if (!isProd && Object.hasOwn(DEV_PERSONA_CONFIG, userId)) {
    const devCfg = DEV_PERSONA_CONFIG[userId];
    return { allowedTenants: [...devCfg.allowedTenants], devFallback: devCfg };
  }

  throw new HttpError(
    403,
    'USER_TENANT_FORBIDDEN',
    `Access denied: user "${userId}" is unknown or has no tenant membership.`
  );
}

export function resolveRequestContext(req: IncomingMessage, store: RelationalDataStore): RequestContext {
  const isProd = process.env.NODE_ENV === 'production';

  const devRoleHeader = !isProd && req.headers['x-dev-role'] ? String(req.headers['x-dev-role']) : null;
  const devUserHeader = !isProd && req.headers['x-dev-user-id'] ? String(req.headers['x-dev-user-id']) : null;

  const role = devRoleHeader || 'Supply Chain Manager';
  const userId = devUserHeader || 'USR-005';

  const { allowedTenants, devFallback } = resolveUserAllowedTenants(userId, store, isProd);
  const requestedTenantHeader = req.headers['x-tenant-id'] ? String(req.headers['x-tenant-id']).trim() : '';
  const tenantId = requestedTenantHeader || allowedTenants[0];

  // Reject arbitrary, ungranted, or inactive tenants for all users (including system.all)
  const activeKnownTenants = new Set(
    store
      .getTable('tenants')
      .filter((t) => String(t.status || 'active').toLowerCase() === 'active')
      .map((t) => t.tenant_id)
      .filter(Boolean)
  );
  if (
    !tenantId ||
    !allowedTenants.includes(tenantId) ||
    (activeKnownTenants.size > 0 && !activeKnownTenants.has(tenantId))
  ) {
    throw new HttpError(
      403,
      'TENANT_SCOPE_FORBIDDEN',
      `User ${userId} is not authorized for tenant "${tenantId || 'UNASSIGNED'}".`
    );
  }

  const permissions = ROLE_PERMISSION_MAP[role] || ['platform.dashboard.view', 'order.view', 'inventory.view'];

  const tenantPlantGrants = store.getUserPlants(userId, tenantId);
  const allowedPlants =
    tenantPlantGrants.length > 0
      ? [...tenantPlantGrants]
      : devFallback && devFallback.allowedTenants.includes(tenantId)
      ? [...devFallback.allowedPlants]
      : permissions.includes('system.all')
      ? store
          .getTable('plants')
          .filter((p) => p.tenant_id === tenantId)
          .map((p) => p.plant_id)
          .filter(Boolean)
      : [];

  const rawPlant = req.headers['x-plant-id'] ? String(req.headers['x-plant-id']).trim() : null;
  if (rawPlant && rawPlant !== 'ALL' && !allowedPlants.includes(rawPlant) && !permissions.includes('system.all')) {
    throw new HttpError(403, 'PLANT_SCOPE_FORBIDDEN', `User ${userId} does not have access to plant ${rawPlant}`);
  }

  return {
    tenantId,
    allowedTenants,
    plantId: rawPlant === 'ALL' ? null : rawPlant,
    userId,
    role,
    permissions,
    allowedPlants,
  };
}

export function assertPermission(ctx: RequestContext, permission: string): void {
  if (ctx.permissions.includes('system.all')) return;
  if (!ctx.permissions.includes(permission)) {
    throw new HttpError(
      403,
      'PERMISSION_DENIED',
      `Role "${ctx.role}" lacks required permission "${permission}".`
    );
  }
}

/**
 * Validates ?plant_id= query overrides against authorized user plants and active header scope.
 */
export function resolveQueryPlantScope(ctx: RequestContext, requestedPlant: string | null): string | null {
  const isSuperUser = ctx.permissions.includes('system.all');
  if (requestedPlant && requestedPlant.trim() !== '') {
    const target = requestedPlant.trim();
    if (target === 'ALL') {
      if (!isSuperUser && ctx.allowedPlants.length < 2) {
        throw new HttpError(
          403,
          'PLANT_SCOPE_FORBIDDEN',
          `User ${ctx.userId} does not have cross-plant access.`
        );
      }
      return null;
    }
    if (!isSuperUser && !ctx.allowedPlants.includes(target)) {
      throw new HttpError(
        403,
        'PLANT_SCOPE_FORBIDDEN',
        `User ${ctx.userId} does not have access to plant ${target}`
      );
    }
    if (!isSuperUser && ctx.plantId && ctx.plantId !== target) {
      throw new HttpError(
        403,
        'PLANT_SCOPE_MISMATCH',
        `Query plant_id=${target} conflicts with active X-Plant-Id=${ctx.plantId}`
      );
    }
    return target;
  }

  if (ctx.plantId) return ctx.plantId;
  if (!isSuperUser && ctx.allowedPlants.length === 1) {
    return ctx.allowedPlants[0];
  }
  return null;
}

export function assertTenantAccess(
  ctx: RequestContext,
  entityTenantId: string | undefined | null,
  resourceName: string
): void {
  if (!entityTenantId || entityTenantId !== ctx.tenantId) {
    throw new HttpError(
      403,
      'TENANT_SCOPE_FORBIDDEN',
      `Access denied: ${resourceName} belongs to tenant "${entityTenantId || 'UNASSIGNED'}", not "${ctx.tenantId}".`
    );
  }
}

/**
 * Enforces both tenant and plant ownership on single-entity reads and mutations.
 */
export function assertEntityScope(
  ctx: RequestContext,
  entity: CsvRow | { tenant_id?: string; plant_id?: string },
  resourceName: string,
  explicitPlantFilter?: string | null
): void {
  assertTenantAccess(ctx, entity.tenant_id, resourceName);
  assertPlantAccess(ctx, entity.plant_id, resourceName, explicitPlantFilter);
}

export function assertPlantAccess(
  ctx: RequestContext,
  entityPlantId: string | undefined | null,
  resourceName: string,
  explicitPlantFilter?: string | null
): void {
  if (ctx.permissions.includes('system.all')) {
    if (explicitPlantFilter && entityPlantId && entityPlantId !== explicitPlantFilter) {
      throw new HttpError(
        403,
        'PLANT_SCOPE_MISMATCH',
        `${resourceName} belongs to plant ${entityPlantId}, not ${explicitPlantFilter}.`
      );
    }
    return;
  }

  if (!entityPlantId) return;

  if (!ctx.allowedPlants.includes(entityPlantId)) {
    throw new HttpError(
      403,
      'PLANT_SCOPE_FORBIDDEN',
      `User ${ctx.userId} does not have access to ${resourceName} in plant ${entityPlantId}.`
    );
  }

  const activePlant = explicitPlantFilter ?? ctx.plantId;
  if (activePlant && activePlant !== entityPlantId) {
    throw new HttpError(
      403,
      'PLANT_SCOPE_MISMATCH',
      `${resourceName} belongs to plant ${entityPlantId}, not active plant ${activePlant}.`
    );
  }
}
