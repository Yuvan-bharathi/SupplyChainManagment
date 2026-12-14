import React, { useMemo, useState } from 'react';
import {
  Play,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Truck,
  Factory,
  Boxes,
  ArrowRight,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import {
  calculateDeliverySchedule,
  CustomerOrder,
  FeasibilityResultType,
  PRODUCTS,
  RAW_MATERIALS,
  SUPPLIERS,
} from './customerOrderStore';
import { CustomerOrderTab } from './OrderBookSubpage';

interface OrderFeasibilitySubpageProps {
  orders: CustomerOrder[];
  selectedOrderId: string;
  onSelectOrderId: (id: string) => void;
  onUpdateOrder: (orderId: string, patch: Partial<CustomerOrder>) => void;
  onNavigateTab: (tab: CustomerOrderTab, orderId?: string) => void;
}

export const OrderFeasibilitySubpage: React.FC<OrderFeasibilitySubpageProps> = ({
  orders,
  selectedOrderId,
  onSelectOrderId,
  onUpdateOrder,
  onNavigateTab,
}) => {
  const order = orders.find((o) => o.id === selectedOrderId) || orders[0];
  const [savedToast, setSavedToast] = useState(false);

  const product = useMemo(
    () => PRODUCTS.find((p) => p.code === order.productCode) || PRODUCTS[0],
    [order.productCode]
  );

  const usableFg = Math.max(0, product.physicalStock - product.reservedStock - product.qualityBlockedStock);
  const remainingToProduce = Math.max(0, order.orderQuantity - usableFg);

  const rawMaterialAnalysis = useMemo(() => {
    return product.bom.map((b) => {
      const mat = RAW_MATERIALS.find((r) => r.code === b.materialCode) || RAW_MATERIALS[0];
      const requiredQty = remainingToProduce * b.qtyPerUnit;
      const usableStock = Math.max(0, mat.physicalStock - mat.reservedStock - mat.qualityBlockedStock);
      const shortage = Math.max(0, requiredQty - usableStock);
      const status =
        shortage === 0
          ? 'Available'
          : usableStock > 0
          ? 'Partial Availability'
          : 'Shortage';
      const supplier = SUPPLIERS.find((s) => s.id === mat.supplierId);
      return { mat, requiredQty, usableStock, shortage, status, supplier };
    });
  }, [product, remainingToProduce]);

  const shortages = rawMaterialAnalysis.filter((r) => r.shortage > 0);
  const schedule = useMemo(() => calculateDeliverySchedule(order), [order]);

  const computedResult: FeasibilityResultType = useMemo(() => {
    if (remainingToProduce === 0) return 'Feasible';
    if (shortages.some((s) => s.mat.delayRisk === 'High') || schedule.delayDays > 5) return 'Not Feasible';
    if (shortages.length > 0 || schedule.delayDays > 0) return 'Feasible with Risk';
    return 'Feasible';
  }, [remainingToProduce, shortages, schedule.delayDays]);

  const handleRunAssessment = () => {
    const summary =
      remainingToProduce === 0
        ? `100% fulfilled from usable finished goods (${usableFg.toLocaleString()} ${order.unit}).`
        : `${usableFg.toLocaleString()} usable FG; ${remainingToProduce.toLocaleString()} to produce. ${shortages.length} material shortage(s) identified.`;
    onUpdateOrder(order.id, {
      feasibilityResult: computedResult,
      feasibilitySummary: summary,
      proposedDeliveryDate: schedule.earliestDate,
      status: order.status === 'New' || order.status === 'Validation Pending' || order.status === 'Feasibility Pending'
        ? 'Feasibility Completed'
        : order.status,
    });
    setSavedToast(true);
    setTimeout(() => setSavedToast(false), 2500);
  };

  const linesCapacity = [
    { name: 'Line 1 (SMT & Assembly)', util: 85, availHrs: 160, loadHrs: 136 },
    { name: 'Line 2 (Final Integration)', util: 72, availHrs: 160, loadHrs: 115 },
    { name: 'Line 3 (High-Power Test)', util: 94, availHrs: 160, loadHrs: 150 },
  ];

  return (
    <div className="space-y-4 text-xs">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">Order Feasibility</h2>
          <p className="text-xs text-slate-500">
            Evaluate material availability, production capacity, and delivery feasibility before confirming customer orders.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={order.id}
            onChange={(e) => onSelectOrderId(e.target.value)}
            className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white font-medium text-slate-800"
          >
            {orders.map((o) => (
              <option key={o.id} value={o.id}>
                {o.poNumber} — {o.customerName} ({o.orderQuantity.toLocaleString()} {o.unit})
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={handleRunAssessment}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700"
          >
            <Play className="w-3.5 h-3.5" />
            Run Feasibility Assessment
          </button>
          <button
            type="button"
            onClick={handleRunAssessment}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-medium hover:bg-slate-50"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </button>
        </div>
      </div>

      {savedToast && (
        <div className="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 font-medium flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4" />
          Feasibility assessment saved for {order.poNumber} ({computedResult}).
        </div>
      )}

      {/* Selected Order Summary + Overall Result */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-8 p-4">
          <h3 className="text-sm font-bold text-slate-800 mb-3">Selected Order Summary</h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div><div className="text-[11px] text-slate-500">Customer</div><div className="font-semibold text-slate-900">{order.customerName}</div></div>
            <div><div className="text-[11px] text-slate-500">Customer PO</div><div className="font-mono font-semibold text-violet-700">{order.poNumber}</div></div>
            <div><div className="text-[11px] text-slate-500">Product</div><div className="font-semibold text-slate-900">{order.productName}</div></div>
            <div><div className="text-[11px] text-slate-500">Requested Qty</div><div className="font-bold text-slate-900">{order.orderQuantity.toLocaleString()} {order.unit}</div></div>
            <div><div className="text-[11px] text-slate-500">Requested Date</div><div className="font-semibold text-slate-900">{order.requestedDeliveryDate}</div></div>
            <div><div className="text-[11px] text-slate-500">Plant</div><div className="font-semibold text-slate-900">{order.plant}</div></div>
            <div><div className="text-[11px] text-slate-500">Priority</div><div className="font-semibold text-slate-900">{order.priority}</div></div>
            <div><div className="text-[11px] text-slate-500">Earliest Completion</div><div className="font-bold text-sky-700">{schedule.earliestDate}</div></div>
          </div>
        </Card>

        <Card className="lg:col-span-4 p-4 flex flex-col justify-between">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-slate-800">Overall Result</h3>
            <Badge
              variant={
                order.feasibilityResult === 'Feasible'
                  ? 'green'
                  : order.feasibilityResult === 'Feasible with Risk'
                  ? 'orange'
                  : order.feasibilityResult === 'Not Feasible'
                  ? 'red'
                  : 'neutral'
              }
            >
              {order.feasibilityResult}
            </Badge>
          </div>
          <p className="text-slate-600 my-2 leading-relaxed">{order.feasibilitySummary}</p>
          <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
            {computedResult === 'Feasible' ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-600" />
            ) : computedResult === 'Not Feasible' ? (
              <XCircle className="w-4 h-4 text-rose-600" />
            ) : (
              <AlertTriangle className="w-4 h-4 text-amber-600" />
            )}
            <span>Assessment is a recommendation; authorized approval required.</span>
          </div>
        </Card>
      </div>

      {/* Finished Goods Availability */}
      <Card className="p-4">
        <div className="flex items-center gap-2 mb-3">
          <Boxes className="w-4 h-4 text-violet-600" />
          <h3 className="text-sm font-bold text-slate-800">Finished Goods Availability</h3>
        </div>
        <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
          {[
            { label: 'Required Quantity', val: order.orderQuantity.toLocaleString() },
            { label: 'Physical FG Stock', val: product.physicalStock.toLocaleString() },
            { label: 'Reserved Quantity', val: product.reservedStock.toLocaleString() },
            { label: 'Quality-Blocked Qty', val: product.qualityBlockedStock.toLocaleString() },
            { label: 'Usable Available Qty', val: usableFg.toLocaleString(), highlight: 'text-emerald-700' },
            { label: 'Remaining to Produce', val: remainingToProduce.toLocaleString(), highlight: 'text-violet-700' },
          ].map((item) => (
            <div key={item.label} className="rounded-lg border border-slate-200 p-2.5 bg-slate-50/50">
              <div className="text-[11px] text-slate-500">{item.label}</div>
              <div className={`text-lg font-bold mt-0.5 ${item.highlight || 'text-slate-900'}`}>{item.val}</div>
            </div>
          ))}
        </div>
      </Card>

      {/* Raw Material Availability & Procurement ETA */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-7 p-4 overflow-x-auto">
          <h3 className="text-sm font-bold text-slate-800 mb-3">Raw Material Availability (for {remainingToProduce.toLocaleString()} units to produce)</h3>
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-2">Material</th>
                <th className="py-2 pr-2">Required</th>
                <th className="py-2 pr-2">Usable Stock</th>
                <th className="py-2 pr-2">Shortage</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rawMaterialAnalysis.map((r) => (
                <tr key={r.mat.code}>
                  <td className="py-2 pr-2">
                    <div className="font-medium text-slate-800">{r.mat.name}</div>
                    <div className="text-[10px] text-slate-400 font-mono">{r.mat.code}</div>
                  </td>
                  <td className="py-2 pr-2">{r.requiredQty.toLocaleString()}</td>
                  <td className="py-2 pr-2">{r.usableStock.toLocaleString()}</td>
                  <td className="py-2 pr-2 font-bold text-rose-600">{r.shortage.toLocaleString()}</td>
                  <td className="py-2">
                    <Badge variant={r.status === 'Available' ? 'green' : r.status === 'Partial Availability' ? 'orange' : 'red'}>
                      {r.status}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card className="lg:col-span-5 p-4 overflow-x-auto">
          <h3 className="text-sm font-bold text-slate-800 mb-3">Procurement & Supplier ETA</h3>
          {shortages.length === 0 ? (
            <div className="py-6 text-center text-slate-500">
              No raw material shortages. All BOM components are available in usable stock.
            </div>
          ) : (
            <table className="w-full text-left text-xs whitespace-nowrap">
              <thead className="border-b border-slate-200 text-slate-500">
                <tr>
                  <th className="py-2 pr-2">Material</th>
                  <th className="py-2 pr-2">PO #</th>
                  <th className="py-2 pr-2">Supplier</th>
                  <th className="py-2 pr-2">ETA</th>
                  <th className="py-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {shortages.map((s) => (
                  <tr key={s.mat.code}>
                    <td className="py-2 pr-2 font-medium">{s.mat.name}</td>
                    <td className="py-2 pr-2 font-mono">{s.mat.poNumber || 'TBD'}</td>
                    <td className="py-2 pr-2">{s.supplier?.name || 'Assigned'}</td>
                    <td className="py-2 pr-2">{s.mat.expectedDeliveryDate || 'TBD'}</td>
                    <td className="py-2">
                      <Badge variant={s.mat.supplierStatus === 'Delayed' ? 'red' : 'blue'}>
                        {s.mat.supplierStatus || 'Pending'}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      {/* Production Capacity & Logistics */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card className="p-4 space-y-3">
          <div className="flex items-center gap-2">
            <Factory className="w-4 h-4 text-violet-600" />
            <h3 className="text-sm font-bold text-slate-800">Production Capacity Assessment ({order.plant})</h3>
          </div>
          <div className="space-y-2.5">
            {linesCapacity.map((line) => (
              <div key={line.name} className="space-y-1">
                <div className="flex justify-between text-xs">
                  <span className="font-medium text-slate-700">{line.name}</span>
                  <span className="font-bold text-slate-900">{line.util}% utilized ({line.loadHrs}/{line.availHrs} hrs)</span>
                </div>
                <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                  <div
                    className={`h-full ${line.util > 90 ? 'bg-rose-500' : line.util > 80 ? 'bg-amber-500' : 'bg-emerald-500'}`}
                    style={{ width: `${line.util}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card className="p-4 space-y-3">
          <div className="flex items-center gap-2">
            <Truck className="w-4 h-4 text-violet-600" />
            <h3 className="text-sm font-bold text-slate-800">Logistics & Transportation Assessment</h3>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div><div className="text-[11px] text-slate-500">Destination</div><div className="font-semibold">{order.customerName} Hub</div></div>
            <div><div className="text-[11px] text-slate-500">Transport Mode</div><div className="font-semibold">Dedicated FTL (Road)</div></div>
            <div><div className="text-[11px] text-slate-500">Estimated Transit</div><div className="font-semibold">3 Days</div></div>
            <div><div className="text-[11px] text-slate-500">Estimated Arrival</div><div className="font-bold text-sky-700">{schedule.earliestDate}</div></div>
          </div>
          <div className="pt-2 border-t border-slate-100 flex justify-end gap-2">
            <button
              type="button"
              onClick={() => onNavigateTab('order-book')}
              className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-medium hover:bg-slate-50"
            >
              Return to Order Book
            </button>
            <button
              type="button"
              onClick={() => onNavigateTab('commitment', order.id)}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700"
            >
              Proceed to Delivery Commitment
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </Card>
      </div>
    </div>
  );
};
