import React from 'react';
import { useRouter } from '@/core/router/RouterContext';
import { useAuth } from '@/core/auth/AuthContext';
import { useAuthorization } from '@/core/auth/AuthorizationGuard';
import { GearLoader } from '@/components/feedback/GearLoader';
import { NotFoundView } from '@/app/views/NotFoundView';
import { DeferredRouteView } from '@/app/views/DeferredRouteView';
import { AccessDeniedView } from '@/app/views/AccessDeniedView';
import { ParamRouteView } from '@/app/views/ParamRouteView';

// Domain views
import { CommandCentreView } from '@/domain/command-centre/CommandCentreView';
import { OrdersView } from '@/domain/orders/OrdersView';
import { OrderDetailView } from '@/domain/orders/OrderDetailView';
import { InventoryView } from '@/domain/inventory/InventoryView';
import { InventorySubViews } from '@/domain/inventory/InventorySubViews';
import { RecordDetailView } from '@/domain/records/RecordDetailView';
import { ProcurementView } from '@/domain/procurement/ProcurementView';
import { RfqDetailView } from '@/domain/procurement/RfqDetailView';
import { PurchaseOrderDetailView } from '@/domain/procurement/PurchaseOrderDetailView';
import { ApprovalEvidenceView } from '@/domain/approvals/ApprovalEvidenceView';
import { ApprovalsView } from '@/domain/approvals/ApprovalsView';
import { ExceptionsView } from '@/domain/exceptions/ExceptionsView';
import { InboundView } from '@/domain/inbound/InboundView';
import { LogisticsView } from '@/domain/logistics/LogisticsView';
import { AgentOpsView } from '@/domain/agent-ops/AgentOpsView';
import { AnalyticsView } from '@/domain/analytics/AnalyticsView';
import { AuditView } from '@/domain/audit/AuditView';
import { SuppliersView } from '@/domain/suppliers/SuppliersView';
import { ProductionView } from '@/domain/production/ProductionView';
import { AdminView } from '@/domain/admin/AdminView';
import { WorkspaceProfileView } from '@/domain/workspaces/WorkspaceProfileView';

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
  const id = (value: string) => encodeURIComponent(value);
  const detail = (apiPath: string, backTo: string, backLabel: string) => (
    <RecordDetailView key={apiPath} apiPath={apiPath} backTo={backTo} backLabel={backLabel} />
  );
  switch (matchedRoute?.path) {
    case '/app/dashboard':
      return <CommandCentreView onNavigate={navigate} />;

    case '/app/workspaces':
      return <WorkspaceProfileView mode="workspaces" />;

    case '/app/orders':
      return <OrdersView onNavigate={navigate} />;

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
      return <InventorySubViews mode="transfers" />;

    case '/app/inventory/transfers/:transferId':
      return detail(`/inventory/transfers/${id(params.transferId)}`, '/app/inventory/transfers', 'All transfers');

    case '/app/inventory/ledger':
      return <InventorySubViews mode="ledger" />;

    case '/app/inventory/materials/:materialId':
      return <InventorySubViews mode="material" materialId={params.materialId} />;

    case '/app/procurement':
    case '/app/procurement/rfqs':
      return <ProcurementView initialTab="rfqs" />;

    case '/app/procurement/rfqs/:rfqId':
    case '/app/procurement/rfqs/:rfqId/compare':
      return <RfqDetailView key={params.rfqId} rfqId={params.rfqId} />;

    case '/app/procurement/awards':
      return <ProcurementView key="awards" initialTab="awards" />;

    case '/app/procurement/rfqs/new':
      return <ProcurementView initialTab="rfqs" initialCreateRfq />;

    case '/app/procurement/purchase-orders':
      return <ProcurementView key="purchase_orders" initialTab="purchase_orders" />;

    case '/app/procurement/purchase-orders/:poId':
      return <PurchaseOrderDetailView key={params.poId} poId={params.poId} />;

    case '/app/approvals/:approvalId':
      return <ApprovalEvidenceView key={params.approvalId} approvalId={params.approvalId} />;

    case '/app/approvals':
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
      return <InboundView key="receipts" initialTab="receipts" />;

    case '/app/inbound/receipts/:receiptId':
      return detail(`/inbound/receipts/${id(params.receiptId)}`, '/app/inbound/receipts', 'All receipts');

    case '/app/inbound/asns':
      return <InboundView key="asns" initialTab="asns" />;

    case '/app/inbound/asns/:asnId':
      return detail(`/inbound/asns/${id(params.asnId)}`, '/app/inbound/asns', 'All shipment notices');

    case '/app/logistics':
    case '/app/logistics/shipments':
      return <LogisticsView />;

    case '/app/logistics/shipments/:shipmentId':
      return <LogisticsView focusShipmentId={params.shipmentId} />;

    case '/app/logistics/pod/:podId':
      return <LogisticsView focusPodId={params.podId} />;

    case '/app/agent-operations':
      return <AgentOpsView initialTab="overview" />;

    case '/app/agent-operations/runs/:runId':
      return detail(`/agent-operations/tasks/${id(params.runId)}`, '/app/agent-operations', 'Agent operations');

    case '/app/agent-operations/tasks/:taskId':
      return detail(`/agent-operations/tasks/${id(params.taskId)}`, '/app/agent-operations', 'Agent operations');

    case '/app/agent-operations/integrations':
      return <AgentOpsView initialTab="integrations" />;

    case '/app/analytics':
      return <AnalyticsView />;

    case '/app/audit':
    case '/app/admin/audit':
      return <AuditView />;

    case '/app/audit/events/:eventId':
      return detail(`/audit/events/${id(params.eventId)}`, '/app/audit', 'Audit trail');

    case '/app/audit/workflows/:workflowId':
      return detail(`/audit/workflows/${id(params.workflowId)}`, '/app/audit', 'Audit trail');

    case '/app/suppliers':
      return <SuppliersView />;

    case '/app/suppliers/:supplierId':
      return detail(`/suppliers/${id(params.supplierId)}`, '/app/suppliers', 'All suppliers');

    case '/app/suppliers/:supplierId/performance':
      return detail(`/suppliers/${id(params.supplierId)}/performance`, '/app/suppliers', 'All suppliers');

    case '/app/production':
    case '/app/production/readiness':
      return <ProductionView />;

    case '/app/admin':
      return <AdminView key="all" />;

    case '/app/admin/tenants':
      return <AdminView key="tenants" section="tenants" />;

    case '/app/admin/users':
      return <AdminView key="users" section="users" />;

    case '/app/admin/roles':
      return <AdminView key="roles" section="roles" />;

    case '/app/admin/policies':
      return <AdminView key="policies" section="policies" />;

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
