import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { OrderStatusBadge, GateCheckBadge, type OrderStatusType } from '@/components/status/StatusBadge';
import { ordersApi, approvalsApi } from '@/services/api/supplyChainApi';
import { agentLiveApi } from '@/services/api/agentLiveApi';
import { AgentActionPanel, type AgentPanelStatus } from '@/components/agents/AgentActionPanel';
import type { OrderDetailDto } from '@/services/api/types';
import { AgentPipelineDiagram } from '@/components/pipeline/AgentPipelineDiagram';
import { useAuth } from '@/core/auth/AuthContext';
import { useAuthorization } from '@/core/auth/AuthorizationGuard';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  ArrowLeft,
  Building2,
  Calendar,
  CheckCircle2,
  Clock,
  Cpu,
  FileCheck,
  GitBranch,
  Layers,
  Package,
  ShieldCheck,
  Truck,
  AlertTriangle,
  Lock,
} from 'lucide-react';

interface OrderDetailViewProps {
  orderId: string;
  initialTab?: 'overview' | 'workflow' | 'fulfilment' | 'commitment';
}

function mapStatusToBadge(status: string): OrderStatusType {
  const upper = status.toUpperCase();
  if (upper === 'RECEIVED' || upper === 'DRAFT') return 'DRAFT';
  if (upper === 'VALIDATING') return 'VALIDATING';
  if (upper === 'CONFIRMED' || upper === 'PROMISED') return 'COMMITTED';
  if (upper === 'IN_PRODUCTION') return 'IN_PRODUCTION';
  if (upper === 'SHIPPED' || upper === 'DISPATCHED') return 'DISPATCHED';
  if (upper === 'DELIVERED' || upper === 'CLOSED') return 'DELIVERED';
  if (upper === 'CANCELLED' || upper === 'DECLINED') return 'CANCELLED';
  return 'VALIDATING';
}

export const OrderDetailView: React.FC<OrderDetailViewProps> = ({
  orderId,
  initialTab = 'overview',
}) => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();
  const { canExecuteAction } = useAuthorization();

  const [activeTab, setActiveTab] = useState<'overview' | 'workflow' | 'fulfilment' | 'commitment'>(initialTab);
  const [order, setOrder] = useState<OrderDetailDto | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);
  const [splitQty, setSplitQty] = useState('');
  const [splitDate, setSplitDate] = useState('');
  const [splitRationale, setSplitRationale] = useState('');
  const [acceptedByInput, setAcceptedByInput] = useState('');
  const [liveAgentStatus, setLiveAgentStatus] = useState<AgentPanelStatus>('idle');
  const [liveAgentSummary, setLiveAgentSummary] = useState<string | null>(null);
  const [liveAgentError, setLiveAgentError] = useState<string | null>(null);
  const [liveAgentRanAt, setLiveAgentRanAt] = useState<string | null>(null);

  const canRunOrderAgent =
    currentUser.permissions.includes('system.all') ||
    ['Supply Chain Manager', 'Inventory Manager', 'Order Commitment Approver'].includes(currentUser.role);

  const handleRunInventoryAgent = async () => {
    setLiveAgentStatus('running');
    setLiveAgentError(null);
    try {
      const res = await agentLiveApi.triggerInventoryCheck(orderId, currentPlant, true);
      setLiveAgentStatus('completed');
      setLiveAgentRanAt(new Date().toLocaleTimeString());
      setLiveAgentSummary(
        `Inventory Agent completed (${res?.overall_route || res?.status || 'checked'}).`,
      );
    } catch (err: any) {
      setLiveAgentStatus(err?.statusCode === 503 || err?.code === 'AGENT_NOT_CONFIGURED' ? 'unavailable' : 'failed');
      setLiveAgentError(err?.message || 'Live Inventory Agent unavailable.');
    }
  };

  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);

  const loadOrder = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await ordersApi.getById(orderId);
      setOrder(data);
    } catch (err) {
      if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true') {
        const { mockRepository } = await import('@/services/mock/MockRepository');
        const fallback = await mockRepository.getOrderById(orderId);
        if (fallback) {
          setOrder({
            ...fallback,
            customerPoNo: `PO-${fallback.orderNumber}`,
            shipTo: fallback.plantId === 'P01' ? 'Chennai, TN' : 'Noida, UP',
            priority: 'normal',
            paymentTerms: 'Net 30',
            feasibilityStatus: fallback.feasibility.plantCapacityAvailable ? 'feasible' : 'pending',
            totalUnits: fallback.items.reduce((s, i) => s + i.quantity, 0),
            lineCount: fallback.items.length,
            financeStatus: fallback.financeGate.status === 'PASS' ? 'PASS' : fallback.financeGate.status === 'FAIL' ? 'FAIL' : 'PENDING',
            shortageCount: fallback.inventoryGate.shortageItemsCount,
            createdAt: '2026-11-26 10:00:00',
            updatedAt: '2026-11-30 10:00:00',
            customer: {
              customerId: fallback.customerId,
              name: fallback.customerName,
              email: 'procurement@customer.example',
              gstin: '33AABCU9603R1ZM',
              billingAddress: 'Industrial Estate, India',
              creditLimit: 25000000,
              paymentTerms: 'Net 30',
            },
            items: fallback.items.map((it) => ({
              lineNo: it.lineNo,
              itemId: `ITM-${it.lineNo}`,
              productId: it.materialId,
              sku: it.materialId,
              productName: it.materialName,
              quantity: it.quantity,
              unitPrice: it.unitPrice,
              totalPrice: it.totalPrice,
              uom: it.uom,
              lineStatus: fallback.status,
              bomId: 'BOM-0001',
              bomVersion: 'v1',
              bomComponentsCount: 3,
              bomItems: [],
            })),
            financeGate: {
              checkId: 'FIN-MOCK',
              status: fallback.financeGate.status === 'PASS' ? 'PASS' : fallback.financeGate.status === 'FAIL' ? 'FAIL' : 'PENDING',
              creditOk: fallback.financeGate.creditLimitChecked,
              marginOk: fallback.financeGate.minMarginChecked,
              advanceRequired: false,
              marginPct: 19.4,
              requests: [],
            },
            inventoryGate: {
              status: fallback.inventoryGate.status === 'PASS' ? 'PASS' : fallback.inventoryGate.status === 'HOLD' ? 'HOLD' : 'PENDING',
              bomExplosionComplete: fallback.inventoryGate.bomExplosionComplete,
              hasShortage: fallback.inventoryGate.hasShortage,
              shortageItemsCount: fallback.inventoryGate.shortageItemsCount,
              shortages: [],
            },
            feasibilityPlans: [],
            promiseChecks: [],
            fulfilmentSchedules: [],
            statusHistory: [],
            orderChanges: [],
            workflows: [],
            approvals: [],
            shipments: [],
            productionWorkOrders: [],
          });
          return;
        }
      }
      setOrder(null);
      setError(classifyApiError(err, `Order ${orderId} could not be loaded.`));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadOrder();
  }, [orderId, currentPlant]);

  const handleValidateOrder = async () => {
    if (!order) return;
    setActionBusy(true);
    setActionFeedback(null);
    try {
      const updated = await ordersApi.validate(order.id);
      setOrder(updated);
      setActionFeedback('Parallel Finance & Decision 11 Inventory validation completed.');
    } catch (err: unknown) {
      setActionFeedback(formatMutationError(err, 'Unable to trigger gate validation.'));
    } finally {
      setActionBusy(false);
    }
  };

  const handleApprovePendingCommitment = async (approvalId: string, version: number) => {
    setActionBusy(true);
    setActionFeedback(null);
    try {
      await approvalsApi.decide(approvalId, {
        decision: 'APPROVE',
        reason: `Customer commitment approved by ${currentUser.name}`,
        expectedVersion: version,
      });
      await loadOrder();
      setActionFeedback('Order commitment approved and promised date locked.');
    } catch (err: unknown) {
      setActionFeedback(formatMutationError(err, 'Unable to approve commitment.'));
    } finally {
      setActionBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="flex flex-col gap-4">
        <div className="h-12 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
        <div className="h-64 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      </div>
    );
  }

  if (error || !order) {
    const resolvedError: ClassifiedApiError = error ?? {
      kind: 'not_found',
      status: 404,
      code: 'ORDER_NOT_FOUND',
      title: 'Order Not Found',
      message: `Order ${orderId} could not be found in Plant ${currentPlant}.`,
    };
    return (
      <div className="flex flex-col gap-4">
        <ApiErrorState error={resolvedError} onRetry={loadOrder} />
        <div>
          <Button variant="outline" size="sm" icon={<ArrowLeft className="w-4 h-4" />} onClick={() => navigate('/app/orders')}>
            Back to Order List
          </Button>
        </div>
      </div>
    );
  }

  const tabs: Array<{ id: 'overview' | 'workflow' | 'fulfilment' | 'commitment'; label: string; route: string }> = [
    { id: 'overview', label: 'Overview & Gates', route: `/app/orders/${order.id}` },
    { id: 'workflow', label: `Workflow & Agents (${order.workflows.length})`, route: `/app/orders/${order.id}/workflow` },
    { id: 'fulfilment', label: `Fulfilment & Shipments (${order.fulfilmentSchedules.length})`, route: `/app/orders/${order.id}/fulfilment` },
    { id: 'commitment', label: `Commitment & Approvals (${order.approvals.length})`, route: `/app/orders/${order.id}/commitment` },
  ];

  const canProposeFulfilment =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('order.fulfilment.propose');
  const canRecordAcceptance =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('order.fulfilment.acceptance.record');

  const handleCreateProposal = async () => {
    if (!order || order.items.length === 0) return;
    const qtyNum = Number(splitQty);
    if (!Number.isFinite(qtyNum) || qtyNum <= 0) {
      setActionFeedback('Enter a positive split quantity.');
      return;
    }
    setActionBusy(true);
    setActionFeedback(null);
    try {
      const created = await ordersApi.createFulfilmentProposal(order.id, {
        splits: [
          {
            orderItemId: order.items[0].itemId,
            quantity: qtyNum,
            requestedDate: splitDate || order.requestedDate,
          },
        ],
        rationale: splitRationale || 'Partial fulfilment proposal',
      });
      setActionFeedback(`Proposal ${created.proposalId} created (pending customer acceptance).`);
      setSplitQty('');
      setSplitRationale('');
      await loadOrder();
    } catch (err) {
      setActionFeedback(formatMutationError(err, 'Failed to create fulfilment proposal.'));
    } finally {
      setActionBusy(false);
    }
  };

  const handleRecordAcceptance = async (proposalId: string, decision: 'ACCEPTED' | 'REJECTED') => {
    if (!order) return;
    const actor = acceptedByInput.trim() || order.customer?.name || 'Customer Representative';
    setActionBusy(true);
    setActionFeedback(null);
    try {
      const updated = await ordersApi.recordFulfilmentCustomerAcceptance(order.id, proposalId, {
        acceptedBy: actor,
        decision,
      });
      setActionFeedback(
        decision === 'ACCEPTED'
          ? `Customer acceptance recorded for ${proposalId}. Approval ${updated.approvalId || ''} staged.`
          : `Customer rejection recorded for ${proposalId}.`
      );
      await loadOrder();
    } catch (err) {
      setActionFeedback(formatMutationError(err, 'Failed to record customer acceptance.'));
    } finally {
      setActionBusy(false);
    }
  };

  const canValidate =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('order.validate') ||
    canExecuteAction('validate_order');

  const canApproveCommitment =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('order.commitment.approve') ||
    canExecuteAction('approve_commitment');

  return (
    <div className="flex flex-col gap-6">
      {/* Top Breadcrumb & Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-4 border-b border-[var(--border-line)]">
        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            icon={<ArrowLeft className="w-4 h-4" />}
            onClick={() => navigate('/app/orders')}
          >
            Back to Orders
          </Button>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold text-[var(--text-primary)]">
                Order Cockpit: {order.orderNumber}
              </h1>
              <OrderStatusBadge status={mapStatusToBadge(order.status)} />
              <Badge variant="purple" size="sm">
                {order.status.toUpperCase()}
              </Badge>
              <Badge variant="blue" size="sm">
                Plant {order.plantId}
              </Badge>
            </div>
            <p className="text-xs text-[var(--text-secondary)] mt-1">
              Customer PO: <strong className="font-mono text-[var(--text-primary)]">{order.customerPoNo}</strong> &bull; {order.customerName} &bull; Version v{order.version}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            loading={actionBusy}
            disabled={!canValidate}
            icon={<ShieldCheck className="w-3.5 h-3.5" />}
            onClick={handleValidateOrder}
          >
            Re-Run Gate Validation
          </Button>
        </div>
      </div>

      {actionFeedback && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionFeedback}</span>
        </div>
      )}

      {/* Drilldown Navigation Tabs */}
      <div className="flex flex-wrap items-center gap-2 border-b border-[var(--border-line)] pb-3">
        {tabs.map((tab) => {
          const active = activeTab === tab.id;
          return (
            <button
              type="button"
              key={tab.id}
              onClick={() => {
                setActiveTab(tab.id);
                navigate(tab.route);
              }}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
                active
                  ? 'bg-[var(--brand-purple)] text-white shadow-xs'
                  : 'bg-[var(--surface)] text-[var(--text-secondary)] border border-[var(--border-line)] hover:bg-[var(--brand-purple-soft)] hover:text-[var(--brand-purple)]'
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* TAB 1: OVERVIEW & PARALLEL GATES */}
      {activeTab === 'overview' && (
        <div className="flex flex-col gap-6">
          {/* Commercial & Delivery Summary Cards */}
          <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
            <Card depth={1} className="flex flex-col gap-1">
              <span className="text-[11px] font-semibold uppercase text-[var(--text-muted)]">Order Value</span>
              <span className="text-lg font-bold font-mono text-[var(--text-primary)]">
                ₹{(order.totalAmount / 100000).toFixed(2)} Lakh
              </span>
              <span className="text-xs text-[var(--text-secondary)]">
                {order.totalUnits.toLocaleString()} Units &bull; {order.paymentTerms}
              </span>
            </Card>

            <Card depth={2} className="flex flex-col gap-1">
              <span className="text-[11px] font-semibold uppercase text-[var(--text-muted)]">Customer Requested</span>
              <span className="text-lg font-bold font-mono text-[var(--text-primary)] flex items-center gap-1.5">
                <Calendar className="w-4 h-4 text-[var(--brand-blue)]" />
                {order.requestedDate}
              </span>
              <span className="text-xs text-[var(--text-secondary)]">Ship To: {order.shipTo}</span>
            </Card>

            <Card depth={4} className="flex flex-col gap-1">
              <span className="text-[11px] font-semibold uppercase text-[var(--text-muted)]">Company Promise Date</span>
              <span className="text-lg font-bold font-mono text-[var(--brand-purple)]">
                {order.promisedDate || 'Pending Approval'}
              </span>
              <span className="text-xs text-[var(--text-secondary)]">
                Feasibility: {order.feasibilityStatus.toUpperCase()}
              </span>
            </Card>

            <Card depth={6} className="flex flex-col gap-1">
              <span className="text-[11px] font-semibold uppercase text-[var(--text-muted)]">Customer Profile</span>
              <span className="text-sm font-bold text-[var(--text-primary)] truncate">
                {order.customer?.name || order.customerName}
              </span>
              <span className="text-[11px] font-mono text-[var(--text-muted)]">
                GSTIN: {order.customer?.gstin || 'N/A'}
              </span>
            </Card>
          </div>

          {/* Decoupled Parallel Gates */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Finance Gate */}
            <Card depth={order.financeGate.status === 'PASS' ? 2 : 0} className="flex flex-col gap-3">
              <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2.5">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="w-4 h-4 text-[var(--brand-blue)]" />
                  <span className="font-bold text-xs text-[var(--text-primary)]">
                    Finance Gate (External Boundary)
                  </span>
                </div>
                <GateCheckBadge status={order.financeGate.status} />
              </div>

              <div className="grid grid-cols-3 gap-2 text-xs">
                <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                  <span className="text-[10px] text-[var(--text-muted)] block">Credit Check</span>
                  <span className="font-bold text-[var(--text-primary)]">
                    {order.financeGate.creditOk ? '✓ Approved' : '✗ Hold'}
                  </span>
                </div>
                <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                  <span className="text-[10px] text-[var(--text-muted)] block">Margin Floor</span>
                  <span className="font-bold text-[var(--text-primary)]">
                    {order.financeGate.marginOk ? `✓ ${order.financeGate.marginPct}%` : '✗ Below'}
                  </span>
                </div>
                <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                  <span className="text-[10px] text-[var(--text-muted)] block">Credit Limit</span>
                  <span className="font-bold font-mono text-[var(--text-primary)]">
                    {order.customer?.creditLimit
                      ? `₹${(order.customer.creditLimit / 1000000).toFixed(1)}M`
                      : 'Standard'}
                  </span>
                </div>
              </div>
            </Card>

            {/* Inventory & BOM Gate */}
            <Card depth={order.inventoryGate.hasShortage ? 3 : 2} className="flex flex-col gap-3">
              <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2.5">
                <div className="flex items-center gap-2">
                  <Layers className="w-4 h-4 text-[var(--brand-orange)]" />
                  <span className="font-bold text-xs text-[var(--text-primary)]">
                    Inventory & BOM Availability Gate (Decision 11)
                  </span>
                </div>
                <GateCheckBadge status={order.inventoryGate.status} />
              </div>

              {order.inventoryGate.hasShortage ? (
                <div className="flex flex-col gap-2">
                  <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 p-2.5 rounded-lg">
                    Detected <strong>{order.inventoryGate.shortageItemsCount} open component shortages</strong> affecting this order.
                  </p>
                  {order.inventoryGate.shortages.map((sh) => (
                    <div key={sh.impactId} className="flex items-center justify-between text-xs px-2 py-1 bg-[var(--kg-bg-2)] rounded">
                      <span className="font-medium text-[var(--text-primary)]">{sh.materialName}</span>
                      <span className="font-mono text-rose-700 font-semibold">Short: {sh.qtyShort.toLocaleString()}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-emerald-800 bg-emerald-50 border border-emerald-200 p-2.5 rounded-lg">
                  All BOM components and promise stock checks cleared for production.
                </p>
              )}
            </Card>
          </div>

          {/* Order Line Items & BOM Breakdown */}
          <Card className="flex flex-col gap-4">
            <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
              <div className="flex items-center gap-2">
                <Package className="w-4 h-4 text-[var(--brand-purple)]" />
                <h2 className="text-sm font-bold text-[var(--text-primary)]">
                  Order Line Items & Active BOM Revisions ({order.items.length})
                </h2>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="bg-[var(--kg-bg-2)] border-b border-[var(--border-line)] text-[var(--text-secondary)] uppercase text-[11px] font-semibold">
                    <th className="px-4 py-2.5">Line</th>
                    <th className="px-4 py-2.5">Product / SKU</th>
                    <th className="px-4 py-2.5">BOM Revision</th>
                    <th className="px-4 py-2.5">Quantity</th>
                    <th className="px-4 py-2.5">Unit Price</th>
                    <th className="px-4 py-2.5">Line Total</th>
                    <th className="px-4 py-2.5">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {order.items.map((item) => (
                    <tr key={item.itemId} className="hover:bg-[var(--muted-fill)]/50">
                      <td className="px-4 py-3 font-mono text-[var(--text-muted)]">#{item.lineNo}</td>
                      <td className="px-4 py-3">
                        <div className="font-semibold text-[var(--text-primary)]">{item.productName}</div>
                        <div className="text-[11px] font-mono text-[var(--brand-purple)]">{item.sku}</div>
                      </td>
                      <td className="px-4 py-3">
                        <Badge variant="purple" size="sm">
                          {item.bomId} ({item.bomComponentsCount} parts)
                        </Badge>
                      </td>
                      <td className="px-4 py-3 font-mono font-semibold">
                        {item.quantity.toLocaleString()} {item.uom}
                      </td>
                      <td className="px-4 py-3 font-mono">₹{item.unitPrice.toLocaleString()}</td>
                      <td className="px-4 py-3 font-mono font-bold text-[var(--text-primary)]">
                        ₹{item.totalPrice.toLocaleString()}
                      </td>
                      <td className="px-4 py-3">
                        <Badge variant="neutral" size="sm">
                          {item.lineStatus}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          {/* Status History & Feasibility Plan Steps */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card className="flex flex-col gap-3">
              <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
                <Clock className="w-4 h-4 text-[var(--brand-blue)]" />
                <h3 className="text-sm font-bold text-[var(--text-primary)]">Order Lifecycle History</h3>
              </div>
              {order.statusHistory.length === 0 ? (
                <span className="text-xs text-[var(--text-muted)]">No status transitions logged yet.</span>
              ) : (
                <div className="flex flex-col gap-2">
                  {order.statusHistory.map((h) => (
                    <div key={h.historyId} className="flex items-center justify-between text-xs p-2 rounded bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                      <div className="flex items-center gap-2">
                        <span className="text-[var(--text-muted)] font-mono">{h.fromStatus || 'NEW'}</span>
                        <span>→</span>
                        <span className="font-bold text-[var(--brand-purple)] uppercase">{h.toStatus}</span>
                      </div>
                      <span className="font-mono text-[11px] text-[var(--text-muted)]">{h.changedAt}</span>
                    </div>
                  ))}
                </div>
              )}
            </Card>

            <Card className="flex flex-col gap-3">
              <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
                <Building2 className="w-4 h-4 text-[var(--brand-purple)]" />
                <h3 className="text-sm font-bold text-[var(--text-primary)]">Feasibility Plan & Production Readiness</h3>
              </div>
              {order.feasibilityPlans.length === 0 ? (
                <span className="text-xs text-[var(--text-muted)]">No feasibility plan generated yet.</span>
              ) : (
                order.feasibilityPlans.map((plan) => (
                  <div key={plan.planId} className="flex flex-col gap-2 text-xs">
                    <div className="flex items-center justify-between bg-[var(--brand-purple-soft)] p-2.5 rounded-lg">
                      <span className="font-bold text-[var(--brand-purple)]">{plan.planId} ({plan.verdict.toUpperCase()})</span>
                      <span className="text-[var(--text-primary)]">Buffer: <strong>{plan.bufferDays} days</strong> &bull; Risk: {plan.biggestRisk}</span>
                    </div>
                    <div className="flex flex-col gap-1.5">
                      {plan.steps.map((st) => (
                        <div key={st.stepId} className="flex items-center justify-between px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]">
                          <span className="font-medium text-[var(--text-primary)]">{st.stepName}</span>
                          <span className="font-mono text-[11px] text-[var(--text-muted)]">Day {st.startDay}–{st.endDay}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ))
              )}
            </Card>
          </div>
        </div>
      )}

      {/* TAB 2: WORKFLOW & AGENT TASKS */}
      {activeTab === 'workflow' && (
        <div className="flex flex-col gap-4">
          <AgentActionPanel
            agentName="Order Orchestrator & Inventory Agent (AGT-18 / AGT-09)"
            triggerType="Manual + Automatic"
            status={liveAgentStatus}
            referenceId={order.orderNumber}
            executedAt={liveAgentRanAt}
            actionLabel="Run Live Inventory Check"
            canTrigger={canRunOrderAgent}
            onTrigger={handleRunInventoryAgent}
            summary={liveAgentSummary}
            errorMessage={liveAgentError}
            approvalNote="Delivery date commitments and donor reallocations require planner approval."
          />
          <AgentPipelineDiagram
            orderTrace={order}
            onNavigate={navigate}
            title="Order Orchestration Execution Trace"
            subtitle={`End-to-end execution path for ${order.orderNumber} (${order.customerPoNo})`}
          />
          {order.workflows.length === 0 ? (
            <Card className="p-8 text-center text-xs text-[var(--text-muted)]">
              No orchestrator workflows attached to this order.
            </Card>
          ) : (
            order.workflows.map((wf) => (
              <Card key={wf.workflowId} className="flex flex-col gap-4">
                <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
                  <div className="flex items-center gap-2">
                    <GitBranch className="w-4 h-4 text-[var(--brand-purple)]" />
                    <span className="font-bold text-sm text-[var(--text-primary)]">
                      Workflow {wf.workflowId}
                    </span>
                    <Badge variant="green" size="sm" dot>{wf.status}</Badge>
                  </div>
                  <span className="font-mono text-xs text-[var(--text-muted)]">Started: {wf.startedAt}</span>
                </div>

                <div className="flex flex-col gap-2">
                  <span className="text-[11px] font-bold uppercase text-[var(--text-muted)]">
                    Specialist Agent Tasks ({wf.tasks.length})
                  </span>
                  {wf.tasks.map((task) => (
                    <div key={task.taskId} className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-col gap-1.5">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <Cpu className="w-3.5 h-3.5 text-[var(--brand-purple)]" />
                          <span className="font-bold text-xs text-[var(--text-primary)]">
                            {task.agentName} ({task.agentId})
                          </span>
                          <Badge variant="blue" size="sm">{task.status}</Badge>
                        </div>
                        <div className="flex items-center gap-2 text-[11px] font-mono">
                          <span className="text-emerald-700 font-semibold">
                            Conf: {(task.confidence * 100).toFixed(0)}%
                          </span>
                          <span className="text-[var(--text-muted)]">{task.createdAt}</span>
                        </div>
                      </div>
                      <p className="text-xs text-[var(--text-secondary)]">{task.reasoningSummary}</p>
                    </div>
                  ))}
                </div>
              </Card>
            ))
          )}
        </div>
      )}

      {/* TAB 3: FULFILMENT & SHIPMENTS */}
      {activeTab === 'fulfilment' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <Card className="flex flex-col gap-3">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
              <Calendar className="w-4 h-4 text-[var(--brand-purple)]" />
              <h3 className="text-sm font-bold text-[var(--text-primary)]">
                Order Fulfilment Schedules ({order.fulfilmentSchedules.length})
              </h3>
            </div>
            {order.fulfilmentSchedules.length === 0 ? (
              <span className="text-xs text-[var(--text-muted)]">No partial fulfilment schedules generated yet.</span>
            ) : (
              order.fulfilmentSchedules.map((f) => (
                <div key={f.scheduleId} className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] text-xs flex items-center justify-between">
                  <div>
                    <div className="font-bold text-[var(--brand-purple)]">{f.scheduleId}</div>
                    <div className="text-[var(--text-secondary)]">
                      Qty: <strong>{f.plannedQuantity.toLocaleString()}</strong> &bull; Approved Date: <strong>{f.approvedDate}</strong>
                    </div>
                  </div>
                  <Badge variant="green" size="sm">{f.status}</Badge>
                </div>
              ))
            )}

            <div className="pt-3 mt-2 border-t border-[var(--border-line)] flex flex-col gap-2">
              <h4 className="text-xs font-bold text-[var(--text-primary)]">
                Partial Fulfilment Proposals ({order.fulfilmentProposals?.length ?? 0})
              </h4>
              {(order.fulfilmentProposals ?? []).map((p) => (
                <div key={p.proposalId} className="p-2.5 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] text-xs flex flex-col gap-1.5">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-[var(--brand-purple)]">{p.proposalId}</span>
                    <Badge variant={p.status === 'APPROVED' ? 'green' : p.status === 'CUSTOMER_REJECTED' ? 'red' : 'orange'} size="sm">
                      {p.status}
                    </Badge>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    Proposed Qty: <strong>{p.totalProposedQty.toLocaleString()}</strong>
                    {p.approvalId && <> &bull; Approval: <strong>{p.approvalId}</strong></>}
                  </div>
                  {p.acceptance && (
                    <div className="text-[11px] text-[var(--text-muted)]">
                      Customer {p.acceptance.decision} by {p.acceptance.acceptedBy}
                    </div>
                  )}
                  {p.status === 'PENDING_CUSTOMER_ACCEPTANCE' && canRecordAcceptance && (
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <input
                        type="text"
                        value={acceptedByInput}
                        onChange={(e) => setAcceptedByInput(e.target.value)}
                        placeholder="Accepted by (customer contact)"
                        className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface-page)] text-xs flex-1 min-w-[140px]"
                      />
                      <Button size="sm" variant="primary" disabled={actionBusy} onClick={() => handleRecordAcceptance(p.proposalId, 'ACCEPTED')}>
                        Record Acceptance
                      </Button>
                      <Button size="sm" variant="outline" disabled={actionBusy} onClick={() => handleRecordAcceptance(p.proposalId, 'REJECTED')}>
                        Reject
                      </Button>
                    </div>
                  )}
                </div>
              ))}
              {canProposeFulfilment && order.items.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <input
                    type="number"
                    min="1"
                    value={splitQty}
                    onChange={(e) => setSplitQty(e.target.value)}
                    placeholder="Split qty"
                    className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface-page)] text-xs w-24"
                  />
                  <input
                    type="date"
                    value={splitDate}
                    onChange={(e) => setSplitDate(e.target.value)}
                    className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface-page)] text-xs"
                  />
                  <input
                    type="text"
                    value={splitRationale}
                    onChange={(e) => setSplitRationale(e.target.value)}
                    placeholder="Rationale"
                    className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface-page)] text-xs flex-1 min-w-[120px]"
                  />
                  <Button size="sm" variant="secondary" disabled={actionBusy} onClick={handleCreateProposal}>
                    Propose Split
                  </Button>
                </div>
              )}
            </div>
          </Card>

          <Card className="flex flex-col gap-3">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
              <Truck className="w-4 h-4 text-[var(--brand-blue)]" />
              <h3 className="text-sm font-bold text-[var(--text-primary)]">
                Outbound Shipments & POD ({order.shipments.length})
              </h3>
            </div>
            {order.shipments.length === 0 ? (
              <span className="text-xs text-[var(--text-muted)]">No outbound shipments dispatched yet.</span>
            ) : (
              order.shipments.map((s) => (
                <div key={s.shipmentId} className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] text-xs flex flex-col gap-1">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-[var(--brand-purple)]">{s.shipmentId} — {s.carrierName}</span>
                    <Badge variant="green" size="sm">{s.podStatus}</Badge>
                  </div>
                  <div className="text-[var(--text-secondary)] font-mono">
                    Vehicle: {s.vehicleNo} &bull; EWB: {s.eWayBillNo || 'N/A'}
                  </div>
                  {s.signedBy && <div className="text-[11px] text-[var(--text-muted)]">POD Signed By: {s.signedBy}</div>}
                </div>
              ))
            )}
          </Card>
        </div>
      )}

      {/* TAB 4: COMMITMENT & APPROVALS */}
      {activeTab === 'commitment' && (
        <Card className="flex flex-col gap-4">
          <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
            <div className="flex items-center gap-2">
              <FileCheck className="w-4 h-4 text-[var(--brand-purple)]" />
              <h3 className="text-sm font-bold text-[var(--text-primary)]">
                Delivery Commitment Gate & Audited Approvals
              </h3>
            </div>
            {!canApproveCommitment && (
              <span className="text-xs text-[var(--text-muted)] flex items-center gap-1">
                <Lock className="w-3.5 h-3.5" /> Read-Only (Requires Order Commitment Approver)
              </span>
            )}
          </div>

          {order.approvals.length === 0 ? (
            <span className="text-xs text-[var(--text-muted)]">No approval records linked to this order.</span>
          ) : (
            <div className="flex flex-col gap-3">
              {order.approvals.map((app) => (
                <div key={app.approvalId} className="p-4 rounded-xl border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-wrap items-center justify-between gap-4">
                  <div className="flex flex-col gap-1 text-xs">
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-[var(--text-primary)]">{app.approvalId}</span>
                      <Badge variant={app.status === 'approved' ? 'green' : app.status === 'pending' ? 'orange' : 'neutral'} size="sm">
                        {app.status.toUpperCase()} ({app.approvalLevel})
                      </Badge>
                    </div>
                    <span className="text-[var(--text-secondary)]">
                      Type: <strong>{app.subjectType}</strong> &bull; Reason: {app.decisionReason || 'Awaiting human review'}
                    </span>
                    <span className="text-[11px] font-mono text-[var(--text-muted)]">
                      Requested: {app.requestedAt} {app.responseAt ? `• Responded: ${app.responseAt}` : ''}
                    </span>
                  </div>

                  {app.status === 'pending' && (
                    <Button
                      variant="primary"
                      size="sm"
                      loading={actionBusy}
                      disabled={!canApproveCommitment}
                      icon={<CheckCircle2 className="w-3.5 h-3.5" />}
                      onClick={() => handleApprovePendingCommitment(app.approvalId, app.version)}
                    >
                      Approve Commitment
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </Card>
      )}
    </div>
  );
};
