import React from 'react';
import { useRouter } from '@/core/router/RouterContext';
import { useAuth } from '@/core/auth/AuthContext';
import { useAuthorization } from '@/core/auth/AuthorizationGuard';
import { GearLoader } from '@/components/feedback/GearLoader';
import { NotFoundView } from '@/app/views/NotFoundView';
import { DeferredRouteView } from '@/app/views/DeferredRouteView';
import { AccessDeniedView } from '@/app/views/AccessDeniedView';
import { ParamRouteView } from '@/app/views/ParamRouteView';

const lazyNamed = <T extends React.ComponentType<any>>(
  loader: () => Promise<Record<string, any>>,
  exportName: string,
) =>
  React.lazy(async () => {
    const mod = await loader();
    return { default: mod[exportName] as T };
  });

// Domain views (code-split per view for fast initial load)
const CommandCentreView = lazyNamed(() => import('@/domain/command-centre/CommandCentreView'), 'CommandCentreView');
const CustomerOrderManagementModule = lazyNamed(() => import('@/domain/customer-orders/CustomerOrderManagementModule'), 'CustomerOrderManagementModule');
const LiveOrdersView = lazyNamed(() => import('@/domain/live-orders/LiveOrdersView'), 'LiveOrdersView');
const SalesDashboardView = lazyNamed(() => import('@/domain/sales/SalesDashboardView'), 'SalesDashboardView');
const CustomersView = lazyNamed(() => import('@/domain/sales/CustomersView'), 'CustomersView');
const IncomingPoInboxView = lazyNamed(() => import('@/domain/sales/IncomingPoInboxView'), 'IncomingPoInboxView');
const CreateOrderView = lazyNamed(() => import('@/domain/sales/CreateOrderView'), 'CreateOrderView');
const OrderBookView = lazyNamed(() => import('@/domain/sales/OrderBookView'), 'OrderBookView');
const OrderValidationView = lazyNamed(() => import('@/domain/sales/OrderValidationView'), 'OrderValidationView');
const FeasibilityWorkspaceView = lazyNamed(() => import('@/domain/sales/FeasibilityWorkspaceView'), 'FeasibilityWorkspaceView');
const SalesOrderDetailView = lazyNamed(() => import('@/domain/sales/SalesOrderDetailView'), 'SalesOrderDetailView');
const CustomerCommunicationView = lazyNamed(() => import('@/domain/sales/CustomerCommunicationView'), 'CustomerCommunicationView');
const PlantHeadDashboardView = lazyNamed(() => import('@/domain/plant-head/PlantHeadDashboardView'), 'PlantHeadDashboardView');
const ApprovalQueueView = lazyNamed(() => import('@/domain/plant-head/ApprovalQueueView'), 'ApprovalQueueView');
const FeasibilityReviewView = lazyNamed(() => import('@/domain/plant-head/FeasibilityReviewView'), 'FeasibilityReviewView');
const OrderRiskMonitorView = lazyNamed(() => import('@/domain/plant-head/OrderRiskMonitorView'), 'OrderRiskMonitorView');
const PlantOperationsView = lazyNamed(() => import('@/domain/plant-head/PlantOperationsView'), 'PlantOperationsView');
const ProductionCapacityView = lazyNamed(() => import('@/domain/plant-head/ProductionCapacityView'), 'ProductionCapacityView');
const SupplyChainOverviewView = lazyNamed(() => import('@/domain/plant-head/SupplyChainOverviewView'), 'SupplyChainOverviewView');
const ApprovalHistoryView = lazyNamed(() => import('@/domain/plant-head/ApprovalHistoryView'), 'ApprovalHistoryView');
const OperationalAlertsView = lazyNamed(() => import('@/domain/plant-head/OperationalAlertsView'), 'OperationalAlertsView');
const PlantHeadOrderOverviewView = lazyNamed(() => import('@/domain/plant-head/PlantHeadOrderOverviewView'), 'PlantHeadOrderOverviewView');
const PlantHeadSupplierOverviewView = lazyNamed(() => import('@/domain/plant-head/PlantHeadSupplierOverviewView'), 'PlantHeadSupplierOverviewView');
const PlantHeadLogisticsOverviewView = lazyNamed(() => import('@/domain/plant-head/PlantHeadLogisticsOverviewView'), 'PlantHeadLogisticsOverviewView');
const PlantHeadWarehouseOverviewView = lazyNamed(() => import('@/domain/plant-head/PlantHeadWarehouseOverviewView'), 'PlantHeadWarehouseOverviewView');
const MailWatcherAdminView = lazyNamed(() => import('@/domain/plant-head/MailWatcherAdminView'), 'MailWatcherAdminView');
const OrderDetailView = lazyNamed(() => import('@/domain/orders/OrderDetailView'), 'OrderDetailView');
const WarehouseCommandCenterView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'WarehouseCommandCenterView');
const MaterialReceivingGRNView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'MaterialReceivingGRNView');
const WarehouseInventoryView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'WarehouseInventoryView');
const MaterialIssueRequestsView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'MaterialIssueRequestsView');
const WarehouseTransfersView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'WarehouseTransfersView');
const StockAuditReconciliationView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'StockAuditReconciliationView');
const FinishedGoodsReadinessView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'FinishedGoodsReadinessView');
const InventoryExceptionsAlertsView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'InventoryExceptionsAlertsView');
const WarehousePerformanceAnalyticsView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'WarehousePerformanceAnalyticsView');
const WarehouseProductionOrdersView = lazyNamed(() => import('@/domain/warehouse/WarehouseWorkspaceViews'), 'WarehouseProductionOrdersView');
const InventoryView = lazyNamed(() => import('@/domain/inventory/InventoryView'), 'InventoryView');
const InventorySubViews = lazyNamed(() => import('@/domain/inventory/InventorySubViews'), 'InventorySubViews');
const ProcurementDashboardView = lazyNamed(() => import('@/domain/procurement/ProcurementDashboardView'), 'ProcurementDashboardView');
const PurchaseRequisitionsView = lazyNamed(() => import('@/domain/procurement/PurchaseRequisitionsView'), 'PurchaseRequisitionsView');
const SourcingRfqManagementView = lazyNamed(() => import('@/domain/procurement/SourcingRfqManagementView'), 'SourcingRfqManagementView');
const PurchaseOrderManagementView = lazyNamed(() => import('@/domain/procurement/PurchaseOrderManagementView'), 'PurchaseOrderManagementView');
const SupplierManagementView = lazyNamed(() => import('@/domain/procurement/SupplierManagementView'), 'SupplierManagementView');
const PurchaseOrderDeliveryExpeditingView = lazyNamed(() => import('@/domain/procurement/PurchaseOrderDeliveryExpeditingView'), 'PurchaseOrderDeliveryExpeditingView');
const GoodsReceiptInvoiceMatchingView = lazyNamed(() => import('@/domain/procurement/GoodsReceiptInvoiceMatchingView'), 'GoodsReceiptInvoiceMatchingView');
const ContractsAgreementsView = lazyNamed(() => import('@/domain/procurement/ContractsAgreementsView'), 'ContractsAgreementsView');
const ProcurementAnalyticsSpendView = lazyNamed(() => import('@/domain/procurement/ProcurementAnalyticsSpendView'), 'ProcurementAnalyticsSpendView');
const ApprovalsView = lazyNamed(() => import('@/domain/approvals/ApprovalsView'), 'ApprovalsView');
const ExceptionsView = lazyNamed(() => import('@/domain/exceptions/ExceptionsView'), 'ExceptionsView');
const InboundView = lazyNamed(() => import('@/domain/inbound/InboundView'), 'InboundView');
const LogisticsView = lazyNamed(() => import('@/domain/logistics/LogisticsView'), 'LogisticsView');
const LogisticsCommandCenterView = lazyNamed(() => import('@/domain/logistics/LogisticsWorkspaceViews'), 'LogisticsCommandCenterView');
const ShipmentDispatchPlanningView = lazyNamed(() => import('@/domain/logistics/LogisticsWorkspaceViews'), 'ShipmentDispatchPlanningView');
const TransportationManagementView = lazyNamed(() => import('@/domain/logistics/LogisticsWorkspaceViews'), 'TransportationManagementView');
const ShipmentTrackingView = lazyNamed(() => import('@/domain/logistics/LogisticsWorkspaceViews'), 'ShipmentTrackingView');
const ShippingDocumentationView = lazyNamed(() => import('@/domain/logistics/LogisticsWorkspaceViews'), 'ShippingDocumentationView');
const DeliveryRiskExceptionsView = lazyNamed(() => import('@/domain/logistics/LogisticsWorkspaceViews'), 'DeliveryRiskExceptionsView');
const LogisticsPerformanceAnalyticsView = lazyNamed(() => import('@/domain/logistics/LogisticsWorkspaceViews'), 'LogisticsPerformanceAnalyticsView');
const AgentOpsView = lazyNamed(() => import('@/domain/agent-ops/AgentOpsView'), 'AgentOpsView');
const AgentFlowView = lazyNamed(() => import('@/domain/agent-flow/AgentFlowView'), 'AgentFlowView');
const AnalyticsView = lazyNamed(() => import('@/domain/analytics/AnalyticsView'), 'AnalyticsView');
const AuditView = lazyNamed(() => import('@/domain/audit/AuditView'), 'AuditView');
const SuppliersView = lazyNamed(() => import('@/domain/suppliers/SuppliersView'), 'SuppliersView');
const ProductionView = lazyNamed(() => import('@/domain/production/ProductionView'), 'ProductionView');
const PpcDashboardView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcDashboardView');
const PpcRequirementsView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcRequirementsView');
const PpcPlanningWorkspaceView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcPlanningWorkspaceView');
const PpcScheduleBoardView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcScheduleBoardView');
const PpcCapacityView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcCapacityView');
const PpcMaterialReadinessView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcMaterialReadinessView');
const PpcOrdersView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcOrdersView');
const PpcMonitoringView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcMonitoringView');
const PpcExceptionsView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcExceptionsView');
const PpcReportsView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcReportsView');
const PpcNotificationsView = lazyNamed(() => import('@/domain/ppc/PpcWorkspaceViews'), 'PpcNotificationsView');
const ReturnsView = lazyNamed(() => import('@/domain/returns/ReturnsView'), 'ReturnsView');
const ReturnDetailView = lazyNamed(() => import('@/domain/returns/ReturnDetailView'), 'ReturnDetailView');
const DebitNotesView = lazyNamed(() => import('@/domain/returns/DebitNotesView'), 'DebitNotesView');
const AdminView = lazyNamed(() => import('@/domain/admin/AdminView'), 'AdminView');
const WorkspaceProfileView = lazyNamed(() => import('@/domain/workspaces/WorkspaceProfileView'), 'WorkspaceProfileView');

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
  const renderCanonicalView = () => {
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
      ) : currentUser.role === 'Production Planner / Viewer' ? (
        <PpcDashboardView />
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
      return <MaterialReceivingGRNView />;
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
      return <PlantHeadDashboardView />;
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
    case '/app/plant-head/mail-watcher':
      return <MailWatcherAdminView />;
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
      return <FeasibilityWorkspaceView />;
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
    case '/app/production/dashboard':
      return <PpcDashboardView />;
    case '/app/production/requirements':
      return <PpcRequirementsView />;
    case '/app/production/planning':
      return <PpcPlanningWorkspaceView />;
    case '/app/production/schedule':
      return <PpcScheduleBoardView />;
    case '/app/production/capacity':
      return <PpcCapacityView />;
    case '/app/production/material-readiness':
      return <PpcMaterialReadinessView />;
    case '/app/production/orders':
      return <PpcOrdersView />;
    case '/app/production/monitoring':
      return <PpcMonitoringView />;
    case '/app/production/exceptions':
      return <PpcExceptionsView />;
    case '/app/production/reports':
      return <PpcReportsView />;
    case '/app/production/notifications':
      return <PpcNotificationsView />;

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
      {renderCanonicalView()}
    </React.Suspense>
  );
};
