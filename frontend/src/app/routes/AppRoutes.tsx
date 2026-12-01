import React from 'react';
import { useRouter } from '@/core/router/RouterContext';
import { useAuthorization } from '@/core/auth/AuthorizationGuard';
import { NotFoundView } from '@/app/views/NotFoundView';
import { DeferredRouteView } from '@/app/views/DeferredRouteView';
import { AccessDeniedView } from '@/app/views/AccessDeniedView';
import { ParamRouteView } from '@/app/views/ParamRouteView';

// Domain views
import { CommandCentreView } from '@/domain/command-centre/CommandCentreView';
import { OrdersView } from '@/domain/orders/OrdersView';
import { OrderDetailView } from '@/domain/orders/OrderDetailView';
import { InventoryView } from '@/domain/inventory/InventoryView';
import { ProcurementView } from '@/domain/procurement/ProcurementView';
import { ApprovalsView } from '@/domain/approvals/ApprovalsView';
import { InboundView } from '@/domain/inbound/InboundView';
import { LogisticsView } from '@/domain/logistics/LogisticsView';
import { AgentOpsView } from '@/domain/agent-ops/AgentOpsView';
import { AuditView } from '@/domain/audit/AuditView';
import { SuppliersView } from '@/domain/suppliers/SuppliersView';
import { ProductionView } from '@/domain/production/ProductionView';
import { AdminView } from '@/domain/admin/AdminView';

export const AppRoutes: React.FC = () => {
  const { matchedRoute, pathname, params, isNotFound, isDeferred, navigate } = useRouter();
  const { isAuthorized, missingPermissions } = useAuthorization();

  // 1. Not Found (404)
  if (isNotFound) {
    return <NotFoundView />;
  }

  // 2. Explicit Access Denied route
  if (pathname === '/access-denied') {
    return <AccessDeniedView route={matchedRoute} missingPermissions={[]} />;
  }

  // 3. Deferred Roadmap Route (Tier D)
  if (isDeferred) {
    return <DeferredRouteView route={matchedRoute} />;
  }

  // 4. Granular RBAC / ABAC Route Authorization Check
  if (!isAuthorized) {
    return <AccessDeniedView route={matchedRoute} missingPermissions={missingPermissions} />;
  }

  // 5. Auth / Public Entry Screens
  if (pathname === '/login' || pathname === '/auth/callback') {
    return (
      <div className="flex flex-col items-center justify-center min-h-[400px] text-center p-6 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl">
        <h2 className="text-lg font-bold text-[var(--text-primary)] mb-2">Corporate Identity Provider</h2>
        <p className="text-xs text-[var(--text-secondary)] mb-4">
          Session established. Active user verified via enterprise Single Sign-On (SSO).
        </p>
        <button
          type="button"
          onClick={() => navigate('/app/dashboard')}
          className="px-4 py-2 rounded-lg bg-[var(--brand-purple)] text-white text-xs font-semibold cursor-pointer"
        >
          Enter Platform Workspace
        </button>
      </div>
    );
  }

  // 6. Matched Canonical Views
  switch (matchedRoute?.path) {
    case '/app/dashboard':
      return <CommandCentreView onNavigate={navigate} />;

    case '/app/orders':
      return <OrdersView onNavigate={navigate} />;

    case '/app/orders/:orderId':
      return <OrderDetailView orderId={params.orderId} initialTab="overview" />;

    case '/app/orders/:orderId/workflow':
      return <OrderDetailView orderId={params.orderId} initialTab="workflow" />;

    case '/app/orders/:orderId/fulfilment':
      return <OrderDetailView orderId={params.orderId} initialTab="fulfilment" />;

    case '/app/orders/:orderId/commitment':
      return <OrderDetailView orderId={params.orderId} initialTab="commitment" />;

    case '/app/inventory':
      return <InventoryView />;

    case '/app/procurement':
    case '/app/procurement/rfqs':
      return <ProcurementView />;

    case '/app/approvals':
    case '/app/approvals/assigned':
    case '/app/approvals/department':
      return <ApprovalsView />;

    case '/app/inbound':
    case '/app/inbound/receipts':
      return <InboundView />;

    case '/app/logistics':
    case '/app/logistics/shipments':
      return <LogisticsView />;

    case '/app/agent-operations':
      return <AgentOpsView />;

    case '/app/audit':
      return <AuditView />;

    case '/app/suppliers':
      return <SuppliersView />;

    case '/app/production':
    case '/app/production/readiness':
      return <ProductionView />;

    case '/app/admin':
      return <AdminView />;

    // For all other parameterized or secondary canonical routes:
    default:
      if (matchedRoute) {
        return <ParamRouteView route={matchedRoute} params={params} />;
      }
      return <NotFoundView />;
  }
};
