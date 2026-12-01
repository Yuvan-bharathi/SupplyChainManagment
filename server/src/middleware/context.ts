import type { IncomingMessage } from 'node:http';
import type { RelationalDataStore } from '../data/DataStore.ts';

export interface RequestContext {
  tenantId: string;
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

export function resolveRequestContext(req: IncomingMessage, store: RelationalDataStore): RequestContext {
  const tenantId = String(req.headers['x-tenant-id'] || 'T001');
  const rawPlant = req.headers['x-plant-id'] ? String(req.headers['x-plant-id']) : null;
  const isProd = process.env.NODE_ENV === 'production';

  const devRoleHeader = !isProd && req.headers['x-dev-role'] ? String(req.headers['x-dev-role']) : null;
  const devUserHeader = !isProd && req.headers['x-dev-user-id'] ? String(req.headers['x-dev-user-id']) : null;

  const role = devRoleHeader || 'Supply Chain Manager';
  const userId = devUserHeader || 'USR-005';

  const permissions = ROLE_PERMISSION_MAP[role] || ['platform.dashboard.view', 'order.view', 'inventory.view'];
  const mappedPlants = store.userPlantsByUserId.get(userId);
  const allowedPlants =
    mappedPlants && mappedPlants.length > 0
      ? mappedPlants
      : userId === 'USR-06'
      ? ['P01']
      : ['P01', 'P02'];

  if (rawPlant && rawPlant !== 'ALL' && !allowedPlants.includes(rawPlant) && !permissions.includes('system.all')) {
    throw new HttpError(403, 'PLANT_SCOPE_FORBIDDEN', `User ${userId} does not have access to plant ${rawPlant}`);
  }

  return {
    tenantId,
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
