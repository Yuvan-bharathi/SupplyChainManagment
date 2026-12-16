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
import { CustomerOrderManagementModule } from '@/domain/customer-orders/CustomerOrderManagementModule';
import { LiveOrdersView } from '@/domain/live-orders/LiveOrdersView';
import { SalesDashboardView } from '@/domain/sales/SalesDashboardView';
import { CustomersView } from '@/domain/sales/CustomersView';
import { IncomingPoInboxView } from '@/domain/sales/IncomingPoInboxView';
import { CreateOrderView } from '@/domain/sales/CreateOrderView';
import { OrderBookView } from '@/domain/sales/OrderBookView';
import { OrderValidationView } from '@/domain/sales/OrderValidationView';
import { FeasibilityWorkspaceView } from '@/domain/sales/FeasibilityWorkspaceView';
import { SalesOrderDetailView } from '@/domain/sales/SalesOrderDetailView';
import { CustomerCommunicationView } from '@/domain/sales/CustomerCommunicationView';
import { PlantHeadDashboardView } from '@/domain/plant-head/PlantHeadDashboardView';
import { ApprovalQueueView } from '@/domain/plant-head/ApprovalQueueView';
import { FeasibilityReviewView } from '@/domain/plant-head/FeasibilityReviewView';
import { OrderRiskMonitorView } from '@/domain/plant-head/OrderRiskMonitorView';
import { PlantOperationsView } from '@/domain/plant-head/PlantOperationsView';
import { ProductionCapacityView } from '@/domain/plant-head/ProductionCapacityView';
import { SupplyChainOverviewView } from '@/domain/plant-head/SupplyChainOverviewView';
import { ApprovalHistoryView } from '@/domain/plant-head/ApprovalHistoryView';
import { OperationalAlertsView } from '@/domain/plant-head/OperationalAlertsView';
import { PlantHeadOrderOverviewView } from '@/domain/plant-head/PlantHeadOrderOverviewView';
import { PlantHeadSupplierOverviewView } from '@/domain/plant-head/PlantHeadSupplierOverviewView';
import { PlantHeadLogisticsOverviewView } from '@/domain/plant-head/PlantHeadLogisticsOverviewView';
import { PlantHeadWarehouseOverviewView } from '@/domain/plant-head/PlantHeadWarehouseOverviewView';
import { OrderDetailView } from '@/domain/orders/OrderDetailView';
import {
  WarehouseCommandCenterView,
  MaterialReceivingGRNView,
  WarehouseInventoryView,
  MaterialIssueRequestsView,
  WarehouseTransfersView,
  StockAuditReconciliationView,
  FinishedGoodsReadinessView,
  InventoryExceptionsAlertsView,
  WarehousePerformanceAnalyticsView,
  WarehouseProductionOrdersView,
} from '@/domain/warehouse/WarehouseWorkspaceViews';
import { InventoryView } from '@/domain/inventory/InventoryView';
import { InventorySubViews } from '@/domain/inventory/InventorySubViews';
import { ProcurementDashboardView } from '@/domain/procurement/ProcurementDashboardView';
import { PurchaseRequisitionsView } from '@/domain/procurement/PurchaseRequisitionsView';
import { SourcingRfqManagementView } from '@/domain/procurement/SourcingRfqManagementView';
import { PurchaseOrderManagementView } from '@/domain/procurement/PurchaseOrderManagementView';
import { SupplierManagementView } from '@/domain/procurement/SupplierManagementView';
import { PurchaseOrderDeliveryExpeditingView } from '@/domain/procurement/PurchaseOrderDeliveryExpeditingView';
import { GoodsReceiptInvoiceMatchingView } from '@/domain/procurement/GoodsReceiptInvoiceMatchingView';
import { ContractsAgreementsView } from '@/domain/procurement/ContractsAgreementsView';
import { ProcurementAnalyticsSpendView } from '@/domain/procurement/ProcurementAnalyticsSpendView';
import { ApprovalsView } from '@/domain/approvals/ApprovalsView';
import { ExceptionsView } from '@/domain/exceptions/ExceptionsView';
import { InboundView } from '@/domain/inbound/InboundView';
import { LogisticsView } from '@/domain/logistics/LogisticsView';
import {
  LogisticsCommandCenterView,
  ShipmentDispatchPlanningView,
  TransportationManagementView,
  ShipmentTrackingView,
  ShippingDocumentationView,
  DeliveryRiskExceptionsView,
  LogisticsPerformanceAnalyticsView,
} from '@/domain/logistics/LogisticsWorkspaceViews';
import { AgentOpsView } from '@/domain/agent-ops/AgentOpsView';

// The agent flow demo is self-contained and fairly large, so it loads as its own chunk.
const AgentFlowView = React.lazy(() =>
  import('@/domain/agent-flow/AgentFlowView').then((m) => ({ default: m.AgentFlowView })),
);
import { AnalyticsView } from '@/domain/analytics/AnalyticsView';
import { AuditView } from '@/domain/audit/AuditView';
import { SuppliersView } from '@/domain/suppliers/SuppliersView';
import { ProductionView } from '@/domain/production/ProductionView';
import { ReturnsView } from '@/domain/returns/ReturnsView';
import { ReturnDetailView } from '@/domain/returns/ReturnDetailView';
import { DebitNotesView } from '@/domain/returns/DebitNotesView';
import { AdminView } from '@/domain/admin/AdminView';
import { WorkspaceProfileView } from '@/domain/workspaces/WorkspaceProfileView';

const ENABLE_V14_ROUTES = (import.meta as any).env?.VITE_ENABLE_V14_ROUTES === 'true';

const RedirectRoute: React.FC<{ to: string; fallback: React.ReactNode }> = ({ to, fallback }) => {
  const { navigate } = useRouter();
  React.useEffect(() => {
    navigate(to);
  }, [navigate, to]);
  return <>{fallback}</>;
};

export const AppRoutes: React.FC = () => {
  const { matchedRoute, pathname, params, isNotFound, isDeferred, navigate } = useRouter();
  const { authLoading, currentUser } = useAuth();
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
  switch (matchedRoute?.path) {
    case '/app/dashboard':
      return currentUser.role === 'Order Manager' ? (
        <SalesDashboardView />
      ) : currentUser.role === 'Order Commitment Approver' ? (
        <PlantHeadDashboardView />
      ) : currentUser.role === 'Logistics Manager' ? (
        <LogisticsCommandCenterView />
      ) : currentUser.role === 'Buyer / Procurement User' ? (
        <ProcurementDashboardView onNavigate={navigate} />
      ) : currentUser.role === 'Warehouse / Receiving User' ? (
        <WarehouseCommandCenterView />
      ) : (
        <CommandCentreView onNavigate={navigate} />
      );

    case '/app/workspaces':
      return <WorkspaceProfileView mode="workspaces" />;

    case '/app/orders':
      return <CustomerOrderManagementModule initialTab="order-book" />;

    case '/app/orders/new':
      return <CustomerOrderManagementModule initialTab="new-order" />;

    case '/app/orders/:orderId':
      return <OrderDetailView orderId={params.orderId} initialTab="overview" />;

    case '/app/orders/:orderId/workflow':
      return <OrderDetailView orderId={params.orderId} initialTab="workflow" />;

    case '/app/orders/:orderId/fulfilment':
      return <OrderDetailView orderId={params.orderId} initialTab="fulfilment" />;

    case '/app/orders/:orderId/commitment':
      return <OrderDetailView orderId={params.orderId} initialTab="commitment" />;

    case '/app/warehouse':
      return <WarehouseCommandCenterView />;
    case '/app/warehouse/receiving':
      return <RedirectRoute to="/app/inbound/receipts" fallback={<InboundView initialTab="receipts" />} />;
    case '/app/warehouse/inventory':
      return <WarehouseInventoryView />;
    case '/app/warehouse/material-issue':
      return <MaterialIssueRequestsView />;
    case '/app/warehouse/transfers':
      return <WarehouseTransfersView />;
    case '/app/warehouse/audit':
      return <StockAuditReconciliationView />;
    case '/app/warehouse/finished-goods':
      return <FinishedGoodsReadinessView />;
    case '/app/warehouse/exceptions':
      return <InventoryExceptionsAlertsView />;
    case '/app/warehouse/analytics':
      return <WarehousePerformanceAnalyticsView />;
    case '/app/warehouse/production-orders':
      return <WarehouseProductionOrdersView />;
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

    case '/app/procurement':
      return <ProcurementDashboardView onNavigate={navigate} />;

    case '/app/procurement/requisitions':
      return <PurchaseRequisitionsView />;

    case '/app/procurement/rfqs':
    case '/app/procurement/rfqs/:rfqId':
    case '/app/procurement/rfqs/:rfqId/compare':
    case '/app/procurement/awards':
    case '/app/procurement/rfqs/new':
      return <SourcingRfqManagementView />;

    case '/app/procurement/purchase-orders':
    case '/app/procurement/purchase-orders/:poId':
      return <PurchaseOrderManagementView />;

    case '/app/procurement/delivery-expediting':
      return <PurchaseOrderDeliveryExpeditingView />;

    case '/app/procurement/goods-receipt':
      return <GoodsReceiptInvoiceMatchingView />;

    case '/app/procurement/contracts':
      return <ContractsAgreementsView />;

    case '/app/procurement/analytics':
      return <ProcurementAnalyticsSpendView />;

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
      return <LogisticsCommandCenterView onNavigate={navigate} />;

    case '/app/logistics/dispatch-planning':
      return <ShipmentDispatchPlanningView />;

    case '/app/logistics/transportation':
      return <TransportationManagementView />;

    case '/app/logistics/tracking':
      return <ShipmentTrackingView />;

    case '/app/logistics/documentation':
      return <ShippingDocumentationView />;

    case '/app/logistics/risk-exceptions':
      return <DeliveryRiskExceptionsView />;

    case '/app/logistics/analytics':
      return <LogisticsPerformanceAnalyticsView />;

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

    case '/app/agent-logs':
      return <AgentOpsView initialTab="logs" />;

    case '/app/plant-head/inventory':
      return <SupplyChainOverviewView />;
    case '/app/plant-head/warehouse':
      return <PlantHeadWarehouseOverviewView />;
    case '/app/plant-head/orders':
      return <PlantHeadOrderOverviewView />;
    case '/app/plant-head/suppliers':
      return <PlantHeadSupplierOverviewView />;
    case '/app/plant-head/logistics':
      return <PlantHeadLogisticsOverviewView />;
    case '/app/plant-head/dashboard':
      return ENABLE_V14_ROUTES ? (
        <PlantHeadDashboardView />
      ) : (
        <DeferredRouteView
          route={{
            path: '/app/plant-head/dashboard',
            title: 'Plant Head Dashboard (Proposed v1.4)',
            area: 'Plant Head',
            domain: 'Approvals',
            classification: 'D',
            deferralCategory: 'ADVANCED_CAPABILITY_DEFERRED',
            pageActionTier: 'view',
            pageRequiredPermission: 'platform.dashboard.view',
            actions: [],
            permittedRoles: ['Level Approver (DoA)'],
            status: 'DEFERRED',
            notes: 'Behind VITE_ENABLE_V14_ROUTES feature flag pending Route Spec v1.4 approval.',
          }}
        />
      );
    case '/app/plant-head/approvals':
      return <ApprovalQueueView />;
    case '/app/plant-head/feasibility-review':
      return <FeasibilityReviewView />;
    case '/app/plant-head/risks':
      return <OrderRiskMonitorView />;
    case '/app/plant-head/operations':
      return <PlantOperationsView />;
    case '/app/plant-head/capacity':
      return <ProductionCapacityView />;
    case '/app/plant-head/supply-chain':
      return <SupplyChainOverviewView />;
    case '/app/plant-head/history':
      return <ApprovalHistoryView />;
    case '/app/plant-head/alerts':
      return <OperationalAlertsView />;
    case '/app/sales/dashboard':
      return <SalesDashboardView />;
    case '/app/sales/customers':
      return <CustomersView />;
    case '/app/sales/po-inbox':
      return <IncomingPoInboxView />;
    case '/app/sales/orders/new':
      return <CreateOrderView />;
    case '/app/sales/orders':
      return <OrderBookView />;
    case '/app/sales/validation':
      return <OrderValidationView />;
    case '/app/sales/feasibility':
      return ENABLE_V14_ROUTES ? (
        <FeasibilityWorkspaceView />
      ) : (
        <DeferredRouteView
          route={{
            path: '/app/sales/feasibility',
            title: 'Sales Feasibility Workspace (Proposed v1.4)',
            area: 'Sales',
            domain: 'Orders',
            classification: 'D',
            deferralCategory: 'ADVANCED_CAPABILITY_DEFERRED',
            pageActionTier: 'view',
            pageRequiredPermission: 'order.view',
            actions: [],
            permittedRoles: ['Order Manager'],
            status: 'DEFERRED',
            notes: 'Behind VITE_ENABLE_V14_ROUTES feature flag pending Route Spec v1.4 approval.',
          }}
        />
      );
    case '/app/sales/orders/:orderId':
      return <SalesOrderDetailView />;
    case '/app/sales/communications':
      return <CustomerCommunicationView />;
    case '/app/live-orders':
      return <LiveOrdersView />;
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
      return <SupplierManagementView />;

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
