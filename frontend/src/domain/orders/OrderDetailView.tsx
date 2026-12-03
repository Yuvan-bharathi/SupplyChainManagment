import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ordersApi } from '@/services/api/supplyChainApi';
import type { OrderDetailDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  ArrowLeft,
  CheckCircle2,
  Package,
  Truck,
  Factory,
  Boxes,
} from 'lucide-react';

interface OrderDetailViewProps {
  orderId: string;
  initialTab?: 'overview' | 'workflow' | 'fulfilment' | 'commitment';
}

const NOT_CONFIRMED_STEPS = [
  { id: 'ENQUIRY', label: '1. Enquiry Received' },
  { id: 'QUOTATION_SENT', label: '2. Quotation Sent (BOM & Cost)' },
  { id: 'PO_ISSUED', label: '3. PO Issued by Customer' },
];

const FG_STEPS = [
  { id: 'IN_WAREHOUSE', label: '1. In Warehouse' },
  { id: 'IN_TRANSIT', label: '2. In Transit' },
  { id: 'DELIVERED_TO_CUSTOMER', label: '3. Delivered to Customer' },
];

const PROD_STEPS = [
  { id: 'GETTING_RAW_MATERIAL', label: '1. Raw Material from Supplier' },
  { id: 'IN_PRODUCTION', label: '2. In Production' },
  { id: 'IN_TRANSPORTATION', label: '3. In Transportation' },
  { id: 'DELIVERED_TO_CUSTOMER', label: '4. Delivered to Customer' },
];

export const OrderDetailView: React.FC<OrderDetailViewProps> = ({
  orderId,
}) => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();

  const [order, setOrder] = useState<OrderDetailDto | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  // Flow transition inputs
  const [quoteCompletionDate, setQuoteCompletionDate] = useState('');
  const [quoteCost, setQuoteCost] = useState('');
  const [customerPoInput, setCustomerPoInput] = useState('');
  const [selectedPlan, setSelectedPlan] = useState<'FINISHED_GOODS' | 'PRODUCTION'>('FINISHED_GOODS');

  const loadOrder = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await ordersApi.getById(orderId);
      setOrder(data);
      setQuoteCompletionDate(data.estimatedCompletionDate || data.requestedDate || '2026-12-28');
      setQuoteCost(String(data.estimatedCost ?? data.totalAmount ?? ''));
      setCustomerPoInput(data.customerPoNo || '');
      setSelectedPlan(data.fulfilmentPlan === 'PRODUCTION' ? 'PRODUCTION' : 'FINISHED_GOODS');
    } catch (err) {
      setOrder(null);
      setError(classifyApiError(err, `Order ${orderId} could not be loaded.`));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadOrder();
  }, [orderId, currentPlant]);

  const canModify =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('order.create') ||
    currentUser.permissions.includes('order.validate');

  const runFlowAction = async (
    payload: Parameters<typeof ordersApi.advanceFlow>[1],
    msg: string
  ) => {
    if (!order) return;
    setActionBusy(true);
    setActionFeedback(null);
    setActionError(null);
    try {
      const updated = await ordersApi.advanceFlow(order.id, payload);
      setOrder(updated);
      setSelectedPlan(updated.fulfilmentPlan === 'PRODUCTION' ? 'PRODUCTION' : 'FINISHED_GOODS');
      setActionFeedback(msg);
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to update order stage.'));
    } finally {
      setActionBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="flex flex-col gap-4">
        <div className="h-10 border-b border-[var(--border-line)] animate-pulse" />
        <div className="h-48 animate-pulse" />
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
            Back to Orders
          </Button>
        </div>
      </div>
    );
  }

  const isNotConfirmed = order.orderCategory === 'not_confirmed';
  const plan = order.fulfilmentPlan || 'FINISHED_GOODS';
  const isFinishedGoodsPlan = !isNotConfirmed && plan === 'FINISHED_GOODS';
  const isProductionPlan = !isNotConfirmed && plan === 'PRODUCTION';

  const activeSteps = isNotConfirmed
    ? NOT_CONFIRMED_STEPS
    : isFinishedGoodsPlan
    ? FG_STEPS
    : PROD_STEPS;
  const currentStepIdx = Math.max(
    0,
    activeSteps.findIndex((s) => s.id === order.flowStage)
  );

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-3 border-b border-[var(--border-line)]">
        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            icon={<ArrowLeft className="w-4 h-4" />}
            onClick={() => navigate('/app/orders')}
          >
            Orders
          </Button>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold text-[var(--text-primary)]">{order.orderNumber}</h1>
              <Badge variant={isNotConfirmed ? 'orange' : 'green'} size="sm">
                {isNotConfirmed ? 'Not Confirmed' : 'Confirmed'}
              </Badge>
              {!isNotConfirmed && (
                <Badge variant={isFinishedGoodsPlan ? 'blue' : 'purple'} size="sm">
                  {isFinishedGoodsPlan ? 'Finished Goods' : 'After Production'}
                </Badge>
              )}
              <Badge variant="neutral" size="sm">
                {order.intakeChannel === 'email'
                  ? 'Email'
                  : order.intakeChannel === 'excel'
                  ? 'Excel'
                  : 'Manual'}
              </Badge>
            </div>
            <div className="text-xs text-[var(--text-secondary)] mt-1">
              {order.customerName} &bull; PO: <span className="font-mono">{order.customerPoNo || '—'}</span> &bull; Plant {order.plantId}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-4 text-xs font-mono">
          <div>
            <span className="text-[var(--text-muted)] mr-1">Qty:</span>
            <strong>{order.totalUnits.toLocaleString()}</strong>
          </div>
          <div>
            <span className="text-[var(--text-muted)] mr-1">Value:</span>
            <strong>₹{(order.totalAmount / 100000).toFixed(2)} Lakh</strong>
          </div>
          <div>
            <span className="text-[var(--text-muted)] mr-1">Requested:</span>
            <strong>{order.requestedDate}</strong>
          </div>
        </div>
      </div>

      {actionFeedback && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionFeedback}</span>
        </div>
      )}

      {actionError && (
        <div className="py-2 px-3 bg-rose-50 border-l-4 border-rose-600 text-rose-800 text-xs">
          {actionError}
        </div>
      )}

      {/* Stage Stepper */}
      <div className="border-b border-[var(--border-line)] pb-4">
        <div className={`grid gap-2 ${activeSteps.length === 4 ? 'grid-cols-2 md:grid-cols-4' : 'grid-cols-1 md:grid-cols-3'}`}>
          {activeSteps.map((step, idx) => {
            const done = idx < currentStepIdx;
            const current = idx === currentStepIdx;
            return (
              <div
                key={step.id}
                className={`py-2 px-3 border-l-2 text-xs ${
                  current
                    ? 'border-[var(--brand-purple)] bg-[var(--brand-purple-soft)]/50 font-bold text-[var(--brand-purple)]'
                    : done
                    ? 'border-emerald-600 text-emerald-800 font-semibold'
                    : 'border-[var(--border-line)] text-[var(--text-muted)]'
                }`}
              >
                {step.label}
              </div>
            );
          })}
        </div>
      </div>

      {/* SECTION A: NOT CONFIRMED ORDER FLOW */}
      {isNotConfirmed && (
        <div className="flex flex-col gap-6">
          {/* Quotation / PO / Confirmation Controls */}
          {canModify && (
            <div className="border-b border-[var(--border-line)] pb-5 flex flex-wrap items-end gap-4 text-xs">
              {order.flowStage === 'ENQUIRY' && (
                <>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Completion Date</span>
                    <input
                      type="date"
                      value={quoteCompletionDate}
                      onChange={(e) => setQuoteCompletionDate(e.target.value)}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Quoted Cost (INR)</span>
                    <input
                      type="number"
                      value={quoteCost}
                      onChange={(e) => setQuoteCost(e.target.value)}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] w-36"
                    />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Plan</span>
                    <select
                      value={selectedPlan}
                      onChange={(e) => setSelectedPlan(e.target.value as 'FINISHED_GOODS' | 'PRODUCTION')}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    >
                      <option value="FINISHED_GOODS">Finished Goods</option>
                      <option value="PRODUCTION">After Production</option>
                    </select>
                  </label>
                  <Button
                    variant="primary"
                    size="sm"
                    loading={actionBusy}
                    onClick={() =>
                      runFlowAction(
                        {
                          action: 'SEND_QUOTATION',
                          estimatedCompletionDate: quoteCompletionDate,
                          quotedCost: Number(quoteCost) || order.totalAmount,
                          fulfilmentPlan: selectedPlan,
                        },
                        'Quotation sent'
                      )
                    }
                  >
                    Send Quotation
                  </Button>
                </>
              )}

              {order.flowStage === 'QUOTATION_SENT' && (
                <>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Customer PO #</span>
                    <input
                      type="text"
                      value={customerPoInput}
                      onChange={(e) => setCustomerPoInput(e.target.value)}
                      placeholder="Enter Customer PO #"
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    />
                  </label>
                  <Button
                    variant="outline"
                    size="sm"
                    loading={actionBusy}
                    onClick={() =>
                      runFlowAction(
                        { action: 'RECORD_PO', customerPoNo: customerPoInput },
                        'Customer PO recorded'
                      )
                    }
                  >
                    Mark PO Issued
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    loading={actionBusy}
                    onClick={() =>
                      runFlowAction(
                        {
                          action: 'CONFIRM_ORDER',
                          customerPoNo: customerPoInput,
                          fulfilmentPlan: selectedPlan,
                        },
                        'Order confirmed'
                      )
                    }
                  >
                    Confirm Order
                  </Button>
                </>
              )}

              {order.flowStage === 'PO_ISSUED' && (
                <>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Decided Plan</span>
                    <select
                      value={selectedPlan}
                      onChange={(e) => setSelectedPlan(e.target.value as 'FINISHED_GOODS' | 'PRODUCTION')}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    >
                      <option value="FINISHED_GOODS">Finished Goods</option>
                      <option value="PRODUCTION">After Production</option>
                    </select>
                  </label>
                  <Button
                    variant="primary"
                    size="sm"
                    loading={actionBusy}
                    onClick={() =>
                      runFlowAction(
                        {
                          action: 'CONFIRM_ORDER',
                          customerPoNo: customerPoInput,
                          fulfilmentPlan: selectedPlan,
                        },
                        'Order confirmed and moved to Active Orders'
                      )
                    }
                  >
                    Confirm Order
                  </Button>
                </>
              )}
            </div>
          )}

          {/* Bill of Materials & Cost Check */}
          <div className="flex flex-col gap-3">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
              <Package className="w-4 h-4 text-[var(--brand-purple)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                Items &amp; Bill of Materials ({order.items.length})
              </h2>
            </div>

            <div className="overflow-x-auto border-b border-[var(--border-line)]">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-[var(--border-line)] text-[var(--text-secondary)] uppercase text-[11px] font-semibold">
                    <th className="py-2 pr-4">Product / SKU</th>
                    <th className="py-2 pr-4">BOM</th>
                    <th className="py-2 pr-4">Quantity</th>
                    <th className="py-2 pr-4">Unit Price</th>
                    <th className="py-2">Total</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {order.items.map((item) => (
                    <tr key={item.itemId}>
                      <td className="py-2.5 pr-4">
                        <div className="font-semibold text-[var(--text-primary)]">{item.productName}</div>
                        <div className="text-[11px] font-mono text-[var(--brand-purple)]">{item.sku}</div>
                      </td>
                      <td className="py-2.5 pr-4">
                        <Badge variant="purple" size="sm">
                          {item.bomId} ({item.bomComponentsCount} parts)
                        </Badge>
                      </td>
                      <td className="py-2.5 pr-4 font-mono">
                        {item.quantity.toLocaleString()} {item.uom}
                      </td>
                      <td className="py-2.5 pr-4 font-mono">₹{item.unitPrice.toLocaleString()}</td>
                      <td className="py-2.5 font-mono font-bold">₹{item.totalPrice.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* SECTION B: CONFIRMED — FINISHED GOODS PLAN (ONLY TRANSPORTATION STATUS) */}
      {isFinishedGoodsPlan && (
        <div className="flex flex-col gap-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-3">
            <div className="flex items-center gap-2">
              <Truck className="w-4 h-4 text-[var(--brand-blue)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">Transportation Status</h2>
            </div>

            {canModify && (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                {FG_STEPS.map((st) => (
                  <Button
                    key={st.id}
                    variant={order.flowStage === st.id ? 'primary' : 'outline'}
                    size="sm"
                    disabled={actionBusy}
                    onClick={() =>
                      runFlowAction(
                        { action: 'UPDATE_STAGE', stage: st.id },
                        `Status updated to ${st.label}`
                      )
                    }
                  >
                    {st.label.replace(/^\d+\.\s*/, '')}
                  </Button>
                ))}
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={actionBusy}
                  onClick={() =>
                    runFlowAction(
                      { action: 'SET_PLAN', fulfilmentPlan: 'PRODUCTION' },
                      'Switched plan to After Production'
                    )
                  }
                >
                  Switch to Production Plan
                </Button>
              </div>
            )}
          </div>

          {order.shipments.length === 0 ? (
            <div className="py-4 text-xs text-[var(--text-secondary)]">
              {order.flowStage === 'IN_WAREHOUSE'
                ? 'Stock ready in warehouse for dispatch.'
                : order.flowStage === 'IN_TRANSIT'
                ? 'Dispatched and currently in transit to customer.'
                : 'Delivered to customer.'}
            </div>
          ) : (
            <div className="overflow-x-auto border-b border-[var(--border-line)]">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-[var(--border-line)] text-[var(--text-secondary)] uppercase text-[11px] font-semibold">
                    <th className="py-2 pr-4">Shipment #</th>
                    <th className="py-2 pr-4">Carrier</th>
                    <th className="py-2 pr-4">Vehicle / Tracking</th>
                    <th className="py-2 pr-4">Dispatch / ETA</th>
                    <th className="py-2 pr-4">E-Way Bill</th>
                    <th className="py-2">POD</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {order.shipments.map((s) => (
                    <tr key={s.shipmentId}>
                      <td className="py-2.5 pr-4 font-mono font-bold text-[var(--brand-purple)]">{s.shipmentId}</td>
                      <td className="py-2.5 pr-4">{s.carrierName}</td>
                      <td className="py-2.5 pr-4 font-mono">
                        {s.vehicleNo || '—'} • {s.trackingNumber || '—'}
                      </td>
                      <td className="py-2.5 pr-4 font-mono">
                        {s.dispatchDate || '—'} → {s.eta || '—'}
                      </td>
                      <td className="py-2.5 pr-4 font-mono">{s.eWayBillNo || '—'}</td>
                      <td className="py-2.5">
                        <Badge variant={s.podStatus === 'VERIFIED' ? 'green' : 'blue'} size="sm">
                          {s.podStatus}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* SECTION C: CONFIRMED — AFTER PRODUCTION PLAN (RAW MATERIAL + PRODUCTION + TRANSPORTATION) */}
      {isProductionPlan && (
        <div className="flex flex-col gap-6">
          {canModify && (
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-3 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                {PROD_STEPS.map((st) => (
                  <Button
                    key={st.id}
                    variant={order.flowStage === st.id ? 'primary' : 'outline'}
                    size="sm"
                    disabled={actionBusy}
                    onClick={() =>
                      runFlowAction(
                        { action: 'UPDATE_STAGE', stage: st.id },
                        `Status updated to ${st.label}`
                      )
                    }
                  >
                    {st.label.replace(/^\d+\.\s*/, '')}
                  </Button>
                ))}
              </div>
              <Button
                variant="ghost"
                size="sm"
                disabled={actionBusy}
                onClick={() =>
                  runFlowAction(
                    { action: 'SET_PLAN', fulfilmentPlan: 'FINISHED_GOODS' },
                    'Switched plan to Finished Goods'
                  )
                }
              >
                Switch to Finished Goods Plan
              </Button>
            </div>
          )}

          {/* 1. Raw Material & Supplier Status */}
          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
              <Boxes className="w-4 h-4 text-[var(--brand-orange)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                Raw Material &amp; Supplier Status
              </h2>
            </div>
            {order.inventoryGate.shortages.length === 0 ? (
              <div className="py-2 text-xs text-[var(--text-secondary)]">
                Raw materials available / cleared for production.
              </div>
            ) : (
              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {order.inventoryGate.shortages.map((sh) => (
                  <div key={sh.impactId} className="py-2 flex items-center justify-between text-xs">
                    <span className="font-semibold text-[var(--text-primary)]">{sh.materialName}</span>
                    <div className="flex items-center gap-4 font-mono">
                      <span className="text-rose-700 font-bold">Short: {sh.qtyShort.toLocaleString()}</span>
                      <span className="text-[var(--text-muted)]">Need by: {sh.needBy}</span>
                      <Badge variant={sh.status === 'open' ? 'orange' : 'green'} size="sm">
                        {sh.status}
                      </Badge>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 2. Production Status */}
          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
              <Factory className="w-4 h-4 text-[var(--brand-purple)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                Production Work Orders ({order.productionWorkOrders.length})
              </h2>
            </div>
            {order.productionWorkOrders.length === 0 ? (
              <div className="py-2 text-xs text-[var(--text-secondary)]">
                No production work order started yet.
              </div>
            ) : (
              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {order.productionWorkOrders.map((pwo) => (
                  <div key={pwo.pwoId} className="py-2 flex flex-wrap items-center justify-between gap-4 text-xs">
                    <div className="flex items-center gap-3">
                      <span className="font-mono font-bold text-[var(--brand-purple)]">{pwo.pwoId}</span>
                      <span className="font-mono text-[var(--text-muted)]">{pwo.bomId}</span>
                    </div>
                    <div className="flex items-center gap-4 font-mono">
                      <span>{pwo.quantity.toLocaleString()} units</span>
                      <span className="text-[var(--text-muted)]">Target: {pwo.targetDate}</span>
                      <Badge variant={pwo.status === 'completed' ? 'green' : 'purple'} size="sm">
                        {pwo.status}
                      </Badge>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 3. Transportation Status */}
          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
              <Truck className="w-4 h-4 text-[var(--brand-blue)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                Transportation Status ({order.shipments.length})
              </h2>
            </div>
            {order.shipments.length === 0 ? (
              <div className="py-2 text-xs text-[var(--text-secondary)]">
                Pending dispatch after production completion.
              </div>
            ) : (
              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {order.shipments.map((s) => (
                  <div key={s.shipmentId} className="py-2 flex flex-wrap items-center justify-between gap-4 text-xs">
                    <span className="font-mono font-bold text-[var(--brand-purple)]">
                      {s.shipmentId} — {s.carrierName}
                    </span>
                    <div className="flex items-center gap-4 font-mono">
                      <span>{s.vehicleNo || '—'}</span>
                      <span>ETA: {s.eta || '—'}</span>
                      <Badge variant={s.podStatus === 'VERIFIED' ? 'green' : 'blue'} size="sm">
                        {s.status} ({s.podStatus})
                      </Badge>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
