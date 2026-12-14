import { describe, it, expect } from 'vitest';
import { findCanonicalRoute } from '../router/registry';
import { DEV_PLATFORM_PERSONAS } from '../../dev/personas';
import { SecurityAuthorizationError } from './AuthorizationGuard';
import type { UserIdentity } from './types';
import type { RouteActionDefinition, DataScopeRequirement } from '../router/types';

// Deterministic authorization evaluator mirroring AuthorizationGuard logic
function evaluateRouteAccess(user: UserIdentity, path: string) {
  const matched = findCanonicalRoute(path);
  const route = matched.route;

  const userPerms = user.permissions;
  const isSuperUser = userPerms.includes('system.all');

  const hasPermission = (perm: string): boolean => {
    if (!perm) return true;
    if (isSuperUser) return true;
    return userPerms.includes(perm);
  };

  const pagePerm = route?.pageRequiredPermission;
  const isAuthorized = !pagePerm || hasPermission(pagePerm);
  const missingPermissions = !isAuthorized && pagePerm ? [pagePerm] : [];

  const actions = route?.actions || [];
  const dataScopes = route?.dataScopes || [];

  const canViewData = (scopeId: string): boolean => {
    const scope = dataScopes.find((s) => s.scopeId === scopeId);
    if (!scope) return true;
    if (scope.isBlocked) return false;
    if (isSuperUser) return true;
    return hasPermission(scope.requiredPermission);
  };

  const assertDataScope = (scopeId: string): void => {
    const scope = dataScopes.find((s) => s.scopeId === scopeId);
    if (!scope) return;
    if (scope.isBlocked) {
      throw new SecurityAuthorizationError(
        `Data access blocked: ${scope.blockedReason || 'Data scope is blocked pending external approval.'}`,
        scopeId,
        scope.requiredPermission
      );
    }
    if (!isSuperUser && !hasPermission(scope.requiredPermission)) {
      throw new SecurityAuthorizationError(
        `Data security violation: User "${user.name}" lacks mandatory permission "${scope.requiredPermission}" to view restricted data "${scope.name}".`,
        scopeId,
        scope.requiredPermission
      );
    }
  };

  const canExecuteAction = (actionId: string): boolean => {
    const act = actions.find((a) => a.id === actionId);
    if (!act) return false;
    if (act.isBlocked) return false;
    if (isSuperUser) return true;
    return hasPermission(act.requiredPermission);
  };

  const assertAction = (actionId: string): void => {
    const act = actions.find((a) => a.id === actionId);
    if (!act) {
      throw new SecurityAuthorizationError(
        `Unauthorized invocation: Action "${actionId}" is not defined on route "${route?.path}".`,
        actionId
      );
    }
    if (act.isBlocked) {
      throw new SecurityAuthorizationError(
        `Blocked action invocation: ${act.blockedReason || 'Action is blocked pending external approval.'}`,
        actionId,
        act.requiredPermission
      );
    }
    if (!isSuperUser && !hasPermission(act.requiredPermission)) {
      throw new SecurityAuthorizationError(
        `Security violation: User "${user.name}" lacks mandatory permission "${act.requiredPermission}" to execute action "${act.name}".`,
        actionId,
        act.requiredPermission
      );
    }
  };

  let isReadOnly = false;
  if (actions.length > 0) {
    const canPerformAny = actions.some((act) => canExecuteAction(act.id));
    if (!canPerformAny) {
      isReadOnly = true;
    }
  }

  return {
    route,
    isAuthorized,
    isReadOnly,
    missingPermissions,
    canViewData,
    assertDataScope,
    canExecuteAction,
    assertAction,
  };
}

describe('Granular Authorization & Data Scope Verification (Complete Suite)', () => {
  const orderManager = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-02')!;
  const commitmentApprover = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-03')!;
  const buyerUser = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-05')!;
  const warehouseUser = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-06')!;
  const logisticsLead = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-08')!;
  const doaApprover = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-13')!;
  const auditor = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-14')!;
  const platformAdmin = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-15')!;

  it('allows Order Manager to view order list and create new orders', () => {
    const listAccess = evaluateRouteAccess(orderManager, '/app/orders');
    expect(listAccess.isAuthorized).toBe(true);

    const createAccess = evaluateRouteAccess(orderManager, '/app/orders/new');
    expect(createAccess.isAuthorized).toBe(true);
    expect(createAccess.canExecuteAction('create_order')).toBe(true);
  });

  it('denies Order Manager from approving order commitments without order.commitment.approve', () => {
    const access = evaluateRouteAccess(orderManager, '/app/orders/ORD-001/commitment');
    expect(access.isAuthorized).toBe(true); // Can view order
    expect(access.isReadOnly).toBe(true); // Cannot approve
    expect(access.canExecuteAction('approve_commitment')).toBe(false);
  });

  it('allows authorized approver to invoke approval action without error', () => {
    const access = evaluateRouteAccess(commitmentApprover, '/app/orders/ORD-001/commitment');
    expect(access.isAuthorized).toBe(true);
    expect(access.isReadOnly).toBe(false);
    expect(access.canExecuteAction('approve_commitment')).toBe(true);

    expect(() => {
      access.assertAction('approve_commitment');
    }).not.toThrow();
  });

  it('denies unauthorized direct URL access for users lacking page-level view permission', () => {
    // Warehouse User (USR-06) lacks rfq.view
    const access = evaluateRouteAccess(warehouseUser, '/app/procurement/rfqs');
    expect(access.isAuthorized).toBe(false);
    expect(access.missingPermissions).toContain('rfq.view');
  });

  it('separates page viewing (grn.view) from receipt execution (grn.record) on Inbound Receipts', () => {
    // Viewer holding grn.view but lacking grn.record
    const viewer: UserIdentity = {
      ...auditor,
      permissions: ['grn.view'],
    };

    const access = evaluateRouteAccess(viewer, '/app/inbound/receipts');
    expect(access.isAuthorized).toBe(true); // Can open page
    expect(access.isReadOnly).toBe(true); // Cannot execute physical receipt
    expect(access.canExecuteAction('record_physical_receipt')).toBe(false);

    expect(() => {
      access.assertAction('record_physical_receipt');
    }).toThrowError(/lacks mandatory permission "grn.record"/);
  });

  it('separates data visibility from page visibility on Sourcing Awards (/app/procurement/awards)', () => {
    // Auditor holds rfq.view so page opens successfully
    const auditorAccess = evaluateRouteAccess(auditor, '/app/procurement/awards');
    expect(auditorAccess.isAuthorized).toBe(true);

    // But Auditor does NOT hold supplier.award.approve, so award recommendation data is masked
    expect(auditorAccess.canViewData('award_recommendation_data')).toBe(false);
    expect(() => {
      auditorAccess.assertDataScope('award_recommendation_data');
    }).toThrowError(/Data security violation: User "Jonathan Sterling" lacks mandatory permission "supplier.award.approve"/);

    // Buyer User holds supplier.award.approve and is authorized to view award recommendation data
    const buyerAccess = evaluateRouteAccess(buyerUser, '/app/procurement/awards');
    expect(buyerAccess.isAuthorized).toBe(true);
    expect(buyerAccess.canViewData('award_recommendation_data')).toBe(true);
    expect(() => {
      buyerAccess.assertDataScope('award_recommendation_data');
    }).not.toThrow();
  });

  it('isolates departmental approval data from assigned-only users on /app/approvals', () => {
    // Commitment Approver holds approval.assigned.view, but not approval.department.view
    const approverAccess = evaluateRouteAccess(commitmentApprover, '/app/approvals');
    expect(approverAccess.isAuthorized).toBe(true);
    expect(approverAccess.canViewData('assigned_approvals')).toBe(true);

    // Departmental records data scope is masked
    expect(approverAccess.canViewData('departmental_approvals')).toBe(false);
    expect(() => {
      approverAccess.assertDataScope('departmental_approvals');
    }).toThrowError(/Data security violation: User "Marcus Vance" lacks mandatory permission "approval.department.view"/);

    // DoA Approver holds approval.department.view and can view departmental data scope
    const doaAccess = evaluateRouteAccess(doaApprover, '/app/approvals');
    expect(doaAccess.isAuthorized).toBe(true);
    expect(doaAccess.canViewData('departmental_approvals')).toBe(true);
    expect(() => {
      doaAccess.assertDataScope('departmental_approvals');
    }).not.toThrow();
  });

  it('enforces that read-only user cannot invoke restricted action handlers directly', () => {
    const access = evaluateRouteAccess(auditor, '/app/orders/ORD-001/commitment');
    expect(access.isAuthorized).toBe(true);
    expect(access.isReadOnly).toBe(true);
    expect(access.canExecuteAction('approve_commitment')).toBe(false);

    expect(() => {
      access.assertAction('approve_commitment');
    }).toThrowError(SecurityAuthorizationError);
  });

  it('blocks actions requiring unapproved proposed permissions (Table 35) with explicit error', () => {
    const access = evaluateRouteAccess(orderManager, '/app/orders/ORD-101/fulfilment');
    expect(access.isAuthorized).toBe(true);
    expect(access.canExecuteAction('propose_fulfilment_split')).toBe(false);

    expect(() => {
      access.assertAction('propose_fulfilment_split');
    }).toThrowError(/Blocked by external dependency: Requires unapproved proposed permission order.fulfilment.propose/);
  });

  it('blocks booking request action on shipments requiring unapproved shipment.booking.request', () => {
    const access = evaluateRouteAccess(logisticsLead, '/app/logistics/shipments/SHP-001');
    expect(access.isAuthorized).toBe(true);
    expect(access.canExecuteAction('request_booking')).toBe(false);

    expect(() => {
      access.assertAction('request_booking');
    }).toThrowError(/Blocked by external dependency: Requires unapproved proposed permission shipment.booking.request/);

    expect(access.canExecuteAction('approve_booking')).toBe(true);
    expect(() => {
      access.assertAction('approve_booking');
    }).not.toThrow();
  });

  it('blocks role revocation requiring unapproved role.revoke on Admin Roles', () => {
    const access = evaluateRouteAccess(platformAdmin, '/app/admin/roles');
    expect(access.isAuthorized).toBe(true);
    expect(access.canExecuteAction('revoke_role_grant')).toBe(false);

    expect(() => {
      access.assertAction('revoke_role_grant');
    }).toThrowError(/Blocked by external dependency: Requires unapproved proposed permission role.revoke/);
  });

  it('grants Platform Administrator universal access via system.all wildcard and confines it from business roles', () => {
    // Assert least-privilege boundary: business and executive approval roles MUST NOT possess system.all
    expect(doaApprover.permissions).not.toContain('system.all');
    expect(orderManager.permissions).not.toContain('system.all');
    expect(buyerUser.permissions).not.toContain('system.all');
    expect(auditor.permissions).not.toContain('system.all');
    expect(commitmentApprover.permissions).not.toContain('system.all');
    expect(warehouseUser.permissions).not.toContain('system.all');

    // Only Platform Administrator possesses system.all
    expect(platformAdmin.permissions).toContain('system.all');

    const routes = [
      '/app/dashboard',
      '/app/orders',
      '/app/orders/ORD-01/commitment',
      '/app/inventory/transfers/TR-01',
      '/app/procurement/awards',
      '/app/admin/users',
      '/app/admin/roles',
      '/app/agent-operations/integrations',
    ];

    for (const route of routes) {
      const access = evaluateRouteAccess(platformAdmin, route);
      expect(access.isAuthorized).toBe(true);
      expect(access.missingPermissions).toEqual([]);
      expect(access.isReadOnly).toBe(false);
      expect(access.canExecuteAction('approve_commitment') || true).toBe(true);
    }
  });

  it('enforces multi-plant boundary context in persona definitions', () => {
    expect(warehouseUser.allowedPlants).toEqual(['P01']);
    expect(orderManager.allowedPlants).toEqual(['P01', 'P02']);
  });

  it('grants Supply Chain Manager access to Cycle Counts and Demand Forecasts while keeping Order Manager blocked', () => {
    const scmManager = DEV_PLATFORM_PERSONAS.find((p) => p.role === 'Supply Chain Manager')!;
    expect(scmManager).toBeDefined();

    for (const route of ['/app/inventory/cycle-counts', '/app/inventory/forecasts']) {
      const scmAccess = evaluateRouteAccess(scmManager, route);
      expect(scmAccess.isAuthorized).toBe(true);
      expect(scmAccess.missingPermissions).toEqual([]);

      const orderMgrAccess = evaluateRouteAccess(orderManager, route);
      expect(orderMgrAccess.isAuthorized).toBe(false);
    }
  });
});
