import React from 'react';
import { useRouter } from '@/core/router/RouterContext';
import { useAuth } from '@/core/auth/AuthContext';
import { useAuthorization } from '@/core/auth/AuthorizationGuard';
import { GearLoader } from '@/components/feedback/GearLoader';
import { NotFoundView } from '@/app/views/NotFoundView';
import { DeferredRouteView } from '@/app/views/DeferredRouteView';
import { AccessDeniedView } from '@/app/views/AccessDeniedView';
import { ParamRouteView } from '@/app/views/ParamRouteView';

// Core synchronous views (keep fast initial shell)
import { CommandCentreView } from '@/domain/command-centre/CommandCentreView';
import { OrdersView } from '@/domain/orders/OrdersView';
import { InventoryView } from '@/domain/inventory/InventoryView';
import { InventorySubViews } from '@/domain/inventory/InventorySubViews';
import { ApprovalsView } from '@/domain/approvals/ApprovalsView';
import { ExceptionsView } from '@/domain/exceptions/ExceptionsView';
import { InboundView } from '@/domain/inbound/InboundView';
import { AgentOpsView } from '@/domain/agent-ops/AgentOpsView';
import { AuditView } from '@/domain/audit/AuditView';
import { WorkspaceProfileView } from '@/domain/workspaces/WorkspaceProfileView';

// Route-level lazy chunks for heavy domain views
const OrderDetailView = React.lazy(() =>
  import('@/domain/orders/OrderDetailView').then((m) => ({ default: m.OrderDetailView })),
);
const MailIntakeView = React.lazy(() =>
  import('@/domain/orders/MailIntakeView').then((m) => ({ default: m.MailIntakeView })),
);
const ProcurementView = React.lazy(() =>
  import('@/domain/procurement/ProcurementView').then((m) => ({ default: m.ProcurementView })),
);
const LogisticsView = React.lazy(() =>
  import('@/domain/logistics/LogisticsView').then((m) => ({ default: m.LogisticsView })),
);
const AgentFlowView = React.lazy(() =>
  import('@/domain/agent-flow/AgentFlowView').then((m) => ({ default: m.AgentFlowView })),
);
const AnalyticsView = React.lazy(() =>
  import('@/domain/analytics/AnalyticsView').then((m) => ({ default: m.AnalyticsView })),
);
const SuppliersView = React.lazy(() =>
  import('@/domain/suppliers/SuppliersView').then((m) => ({ default: m.SuppliersView })),
);
const ProductionView = React.lazy(() =>
  import('@/domain/production/ProductionView').then((m) => ({ default: m.ProductionView })),
);
const ReturnsView = React.lazy(() =>
  import('@/domain/returns/ReturnsView').then((m) => ({ default: m.ReturnsView })),
);
const ReturnDetailView = React.lazy(() =>
  import('@/domain/returns/ReturnDetailView').then((m) => ({ default: m.ReturnDetailView })),
);
const DebitNotesView = React.lazy(() =>
  import('@/domain/returns/DebitNotesView').then((m) => ({ default: m.DebitNotesView })),
);
const AdminView = React.lazy(() =>
  import('@/domain/admin/AdminView').then((m) => ({ default: m.AdminView })),
);
const CycleCountsView = React.lazy(() =>
  import('@/domain/inventory/CycleCountsView').then((m) => ({ default: m.CycleCountsView })),
);
const DemandForecastView = React.lazy(() =>
  import('@/domain/inventory/DemandForecastView').then((m) => ({ default: m.DemandForecastView })),
);

export const AppRoutes: React.FC = () => {
  const { matchedRoute, pathname, params, isNotFound, isDeferred, navigate } = useRouter();
  const { authLoading } = useAuth();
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

  // Wait for /auth/me session bootstrap before evaluating route permissions
  if (authLoading) {
    return <GearLoader label="Verifying session & permissions..." />;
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
  const renderMatchedView = () => {
    switch (matchedRoute?.path) {
    case '/app/dashboard':
      return <CommandCentreView onNavigate={navigate} />;

    case '/app/workspaces':
      return <WorkspaceProfileView mode="workspaces" />;

    case '/app/orders':
      return <OrdersView onNavigate={navigate} />;

    case '/app/intake':
      return (
        <React.Suspense fallback={<GearLoader label="Loading mail & PO intake queue..." />}>
          <MailIntakeView onNavigate={navigate} />
        </React.Suspense>
      );

    case '/app/orders/new':
      return <OrdersView onNavigate={navigate} initialCreateOpen />;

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

    case '/app/inventory/shortages':
      return <InventorySubViews mode="shortages" />;

    case '/app/inventory/transfers':
    case '/app/inventory/transfers/:transferId':
      return <InventorySubViews mode="transfers" />;

    case '/app/inventory/ledger':
      return <InventorySubViews mode="ledger" />;

    case '/app/inventory/materials/:materialId':
      return <InventorySubViews mode="material" materialId={params.materialId} />;

    case '/app/inventory/cycle-counts':
      return <CycleCountsView />;

    case '/app/inventory/forecasts':
      return <DemandForecastView />;

    case '/app/procurement':
    case '/app/procurement/rfqs':
    case '/app/procurement/rfqs/:rfqId':
    case '/app/procurement/rfqs/:rfqId/compare':
    case '/app/procurement/awards':
      return <ProcurementView initialTab="rfqs" />;

    case '/app/procurement/rfqs/new':
      return <ProcurementView initialTab="rfqs" initialCreateRfq />;

    case '/app/procurement/purchase-orders':
    case '/app/procurement/purchase-orders/:poId':
      return <ProcurementView initialTab="purchase_orders" />;

    case '/app/approvals':
    case '/app/approvals/:approvalId':
    case '/app/approvals/department':
      return <ApprovalsView initialScope="department" />;

    case '/app/approvals/assigned':
      return <ApprovalsView initialScope="assigned" />;

    case '/app/approvals/delegations':
      return <ApprovalsView initialScope="delegations" />;

    case '/app/exceptions':
    case '/app/exceptions/:exceptionId':
      return <ExceptionsView focusExceptionId={params.exceptionId} />;

    case '/app/inbound':
    case '/app/inbound/receipts':
    case '/app/inbound/receipts/:receiptId':
      return <InboundView initialTab="receipts" />;

    case '/app/inbound/asns':
    case '/app/inbound/asns/:asnId':
      return <InboundView initialTab="asns" />;

    case '/app/logistics':
    case '/app/logistics/shipments':
      return <LogisticsView />;

    case '/app/logistics/shipments/:shipmentId':
      return <LogisticsView focusShipmentId={params.shipmentId} />;

    case '/app/logistics/pod/:podId':
      return <LogisticsView focusPodId={params.podId} />;

    case '/app/agent-operations':
    case '/app/agent-operations/runs/:runId':
    case '/app/agent-operations/tasks/:taskId':
      return <AgentOpsView initialTab="overview" />;

    case '/app/agent-operations/integrations':
      return <AgentOpsView initialTab="integrations" />;

    case '/app/agent-flow':
      return (
        <React.Suspense fallback={<GearLoader label="Loading agent flow..." />}>
          <AgentFlowView />
        </React.Suspense>
      );

    case '/app/analytics':
      return <AnalyticsView />;

    case '/app/audit':
    case '/app/audit/events/:eventId':
    case '/app/audit/workflows/:workflowId':
    case '/app/admin/audit':
      return <AuditView />;

    case '/app/suppliers':
    case '/app/suppliers/:supplierId':
    case '/app/suppliers/:supplierId/performance':
      return <SuppliersView />;

    case '/app/production':
    case '/app/production/readiness':
      return <ProductionView />;

    case '/app/returns':
      return <ReturnsView />;

    case '/app/returns/:rmaId':
      return <ReturnDetailView rmaId={params.rmaId} />;

    case '/app/debit-notes':
      return <DebitNotesView />;

    case '/app/admin':
    case '/app/admin/tenants':
    case '/app/admin/users':
    case '/app/admin/roles':
    case '/app/admin/policies':
      return <AdminView />;

    case '/app/profile':
      return <WorkspaceProfileView mode="profile" />;

    case '/app/profile/preferences':
      return <WorkspaceProfileView mode="preferences" />;

      default:
        if (matchedRoute) {
          return <ParamRouteView route={matchedRoute} params={params} />;
        }
        return <NotFoundView />;
    }
  };

  return (
    <React.Suspense fallback={<GearLoader label="Loading workspace..." />}>
      {renderMatchedView()}
    </React.Suspense>
  );
};
