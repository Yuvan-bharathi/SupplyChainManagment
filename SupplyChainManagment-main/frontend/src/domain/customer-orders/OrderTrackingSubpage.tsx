import React, { useMemo, useState } from 'react';
import {
  Search,
  CheckCircle2,
  Factory,
  ShieldCheck,
  PackageCheck,
  Truck,
  AlertTriangle,
  ArrowRight,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { CustomerOrder, OrderStatus, PLANTS } from './customerOrderStore';

interface OrderTrackingSubpageProps {
  orders: CustomerOrder[];
  selectedOrderId: string;
  onSelectOrderId: (id: string) => void;
  onUpdateOrder: (orderId: string, patch: Partial<CustomerOrder>) => void;
}

const LIFECYCLE_STAGES = [
  'Order Received',
  'Order Validated',
  'Feasibility Completed',
  'Delivery Commitment Approved',
  'Customer Confirmation',
  'Material Procurement',
  'Production Started',
  'Production Completed',
  'Quality Inspection',
  'Quality Released',
  'Ready for Dispatch',
  'Dispatched',
  'Delivered',
];

const stageIndexForStatus = (status: OrderStatus, progress: number): number => {
  switch (status) {
    case 'New':
    case 'Draft':
      return 0;
    case 'Validation Pending':
      return 1;
    case 'Feasibility Pending':
    case 'Feasibility Completed':
      return 2;
    case 'Awaiting Customer Confirmation':
      return 3;
    case 'Confirmed':
      return 5;
    case 'In Production':
      return progress >= 100 ? 7 : 6;
    case 'Quality Inspection':
      return 8;
    case 'Ready for Dispatch':
      return 10;
    case 'Dispatched':
      return 11;
    case 'Delivered':
      return 12;
    default:
      return 2;
  }
};

export const OrderTrackingSubpage: React.FC<OrderTrackingSubpageProps> = ({
  orders,
  selectedOrderId,
  onSelectOrderId,
  onUpdateOrder,
}) => {
  const [search, setSearch] = useState('');
  const [plantFilter, setPlantFilter] = useState('All');
  const [kpiFilter, setKpiFilter] = useState<string>('all');

  const kpis = useMemo(
    () => [
      { key: 'Confirmed', label: 'Confirmed Orders', count: orders.filter((o) => o.status === 'Confirmed').length, icon: CheckCircle2 },
      { key: 'In Production', label: 'In Production', count: orders.filter((o) => o.status === 'In Production').length, icon: Factory },
      { key: 'Quality Inspection', label: 'Orders in Quality', count: orders.filter((o) => o.status === 'Quality Inspection').length, icon: ShieldCheck },
      { key: 'Ready for Dispatch', label: 'Ready for Dispatch', count: orders.filter((o) => o.status === 'Ready for Dispatch').length, icon: PackageCheck },
      { key: 'Dispatched', label: 'Dispatched', count: orders.filter((o) => o.status === 'Dispatched').length, icon: Truck },
      {
        key: 'Delayed',
        label: 'Delayed Orders',
        count: orders.filter(
          (o) =>
            o.committedDeliveryDate &&
            o.estimatedDeliveryDate &&
            o.estimatedDeliveryDate > o.committedDeliveryDate &&
            o.status !== 'Delivered'
        ).length,
        icon: AlertTriangle,
      },
    ],
    [orders]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return orders.filter((o) => {
      if (kpiFilter !== 'all') {
        if (kpiFilter === 'Delayed') {
          if (!(o.committedDeliveryDate && o.estimatedDeliveryDate && o.estimatedDeliveryDate > o.committedDeliveryDate && o.status !== 'Delivered')) {
            return false;
          }
        } else if (o.status !== kpiFilter) {
          return false;
        }
      }
      if (plantFilter !== 'All' && o.plant !== plantFilter) return false;
      if (q) {
        const hay = `${o.id} ${o.poNumber} ${o.customerName} ${o.productName}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [orders, kpiFilter, plantFilter, search]);

  const activeOrder = orders.find((o) => o.id === selectedOrderId) || filtered[0] || orders[0];
  const currentStageIdx = stageIndexForStatus(activeOrder.status, activeOrder.productionProgress);

  const advanceStage = () => {
    const map: Partial<Record<OrderStatus, Partial<CustomerOrder>>> = {
      Confirmed: { status: 'In Production', productionProgress: 45 },
      'In Production': { status: 'Quality Inspection', productionProgress: 100 },
      'Quality Inspection': { status: 'Ready for Dispatch', productionProgress: 100 },
      'Ready for Dispatch': { status: 'Dispatched', shipmentRef: activeOrder.shipmentRef || 'SHP-810', transporter: 'BlueDart Surface' },
      Dispatched: { status: 'Delivered' },
    };
    const next = map[activeOrder.status];
    if (next) onUpdateOrder(activeOrder.id, next);
  };

  return (
    <div className="space-y-4 text-xs">
      {/* Header */}
      <div>
        <h2 className="text-lg font-bold text-slate-900">Order Tracking</h2>
        <p className="text-xs text-slate-500">
          Monitor confirmed customer orders from production through final delivery.
        </p>
      </div>

      {/* 6 KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
        {kpis.map((k) => {
          const Icon = k.icon;
          const active = kpiFilter === k.key;
          return (
            <button
              key={k.key}
              type="button"
              onClick={() => setKpiFilter(active ? 'all' : k.key)}
              className={`text-left rounded-xl border p-3 bg-white shadow-sm transition-all ${
                active ? 'border-violet-500 ring-2 ring-violet-100' : 'border-slate-200 hover:border-slate-300'
              }`}
            >
              <div className="flex items-center justify-between text-[11px] text-slate-500">
                <span>{k.label}</span>
                <Icon className="w-3.5 h-3.5 text-violet-600" />
              </div>
              <div className="text-xl font-bold text-slate-900 mt-1">{k.count}</div>
            </button>
          );
        })}
      </div>

      {/* Search & Filter */}
      <Card className="p-3 flex flex-wrap items-center gap-2.5">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search Order ID, Customer PO, Customer, Product..."
            className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-slate-200 text-xs"
          />
        </div>
        <select
          value={plantFilter}
          onChange={(e) => setPlantFilter(e.target.value)}
          className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white"
        >
          <option value="All">All Plants</option>
          {PLANTS.map((p) => (
            <option key={p} value={p}>{p}</option>
          ))}
        </select>
        {kpiFilter !== 'all' && (
          <button
            type="button"
            onClick={() => setKpiFilter('all')}
            className="h-8 px-2.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50"
          >
            Clear Stage Filter
          </button>
        )}
      </Card>

      {/* Tracking Table */}
      <Card className="p-4 overflow-x-auto">
        <table className="w-full text-left text-xs whitespace-nowrap">
          <thead className="border-b border-slate-200 text-slate-500">
            <tr>
              <th className="py-2 pr-3">Order ID</th>
              <th className="py-2 pr-3">Customer PO</th>
              <th className="py-2 pr-3">Customer</th>
              <th className="py-2 pr-3">Product</th>
              <th className="py-2 pr-3">Quantity</th>
              <th className="py-2 pr-3">Production Progress</th>
              <th className="py-2 pr-3">Current Stage</th>
              <th className="py-2 pr-3">Committed Date</th>
              <th className="py-2 pr-3">Estimated Date</th>
              <th className="py-2">Risk</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {filtered.map((o) => (
              <tr
                key={o.id}
                onClick={() => onSelectOrderId(o.id)}
                className={`cursor-pointer hover:bg-slate-50 ${activeOrder.id === o.id ? 'bg-violet-50/70' : ''}`}
              >
                <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">{o.id}</td>
                <td className="py-2.5 pr-3 font-mono">{o.poNumber}</td>
                <td className="py-2.5 pr-3 font-medium">{o.customerName}</td>
                <td className="py-2.5 pr-3">{o.productName}</td>
                <td className="py-2.5 pr-3">{o.orderQuantity.toLocaleString()} {o.unit}</td>
                <td className="py-2.5 pr-3 w-36">
                  <div className="flex items-center gap-2">
                    <div className="flex-1 h-2 bg-slate-100 rounded-full overflow-hidden">
                      <div className="h-full bg-violet-600" style={{ width: `${o.productionProgress}%` }} />
                    </div>
                    <span className="text-[11px] font-semibold w-8">{o.productionProgress}%</span>
                  </div>
                </td>
                <td className="py-2.5 pr-3">
                  <Badge variant={o.status === 'Delivered' || o.status === 'Confirmed' ? 'green' : 'blue'}>
                    {o.status}
                  </Badge>
                </td>
                <td className="py-2.5 pr-3">{o.committedDeliveryDate || '-'}</td>
                <td className="py-2.5 pr-3">{o.estimatedDeliveryDate || '-'}</td>
                <td className="py-2.5">
                  <Badge variant={o.riskLevel === 'Low' ? 'green' : o.riskLevel === 'Medium' ? 'orange' : 'red'}>
                    {o.riskLevel}
                  </Badge>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      {/* Detailed Order Tracking View */}
      <Card className="p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-200">
          <div>
            <div className="text-[11px] font-mono text-violet-700 font-semibold">
              {activeOrder.id} · {activeOrder.poNumber}
            </div>
            <h3 className="text-base font-bold text-slate-900">
              {activeOrder.customerName} — {activeOrder.productName}
            </h3>
          </div>
          {['Confirmed', 'In Production', 'Quality Inspection', 'Ready for Dispatch', 'Dispatched'].includes(activeOrder.status) && (
            <button
              type="button"
              onClick={advanceStage}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700"
            >
              Advance Execution Stage
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        {/* 13-Stage End-to-End Timeline */}
        <div>
          <div className="text-[11px] font-bold text-slate-700 uppercase mb-2">End-to-End Order Lifecycle</div>
          <div className="flex flex-wrap gap-1.5">
            {LIFECYCLE_STAGES.map((stage, idx) => {
              const state =
                idx < currentStageIdx
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                  : idx === currentStageIdx
                  ? 'bg-violet-600 border-violet-600 text-white font-semibold'
                  : 'bg-slate-50 border-slate-200 text-slate-400';
              return (
                <span key={stage} className={`px-2.5 py-1 rounded-full border text-[11px] ${state}`}>
                  {idx + 1}. {stage}
                </span>
              );
            })}
          </div>
        </div>

        {/* Execution Details Grid */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-1">
          <div className="rounded-lg border border-slate-200 p-3 space-y-1.5">
            <div className="font-bold text-slate-800 uppercase text-[11px]">Production Progress</div>
            <div className="flex justify-between"><span className="text-slate-500">Work Order</span><span className="font-mono font-medium">{activeOrder.workOrderNumber || 'WO-PENDING'}</span></div>
            <div className="flex justify-between"><span className="text-slate-500">Line</span><span className="font-medium">{activeOrder.productionLine || 'Line 2'}</span></div>
            <div className="flex justify-between"><span className="text-slate-500">Completed</span><span className="font-bold text-violet-700">{activeOrder.productionProgress}%</span></div>
          </div>

          <div className="rounded-lg border border-slate-200 p-3 space-y-1.5">
            <div className="font-bold text-slate-800 uppercase text-[11px]">Quality Status</div>
            <div className="flex justify-between"><span className="text-slate-500">Inspection</span><span className="font-medium">{currentStageIdx >= 8 ? 'In Progress / Passed' : 'Pending'}</span></div>
            <div className="flex justify-between"><span className="text-slate-500">QA Release</span><span className="font-medium">{currentStageIdx >= 10 ? 'Released' : 'Awaiting'}</span></div>
          </div>

          <div className="rounded-lg border border-slate-200 p-3 space-y-1.5">
            <div className="font-bold text-slate-800 uppercase text-[11px]">Dispatch & Delivery</div>
            <div className="flex justify-between"><span className="text-slate-500">Shipment Ref</span><span className="font-mono font-medium">{activeOrder.shipmentRef || 'Pending'}</span></div>
            <div className="flex justify-between"><span className="text-slate-500">Transporter</span><span className="font-medium">{activeOrder.transporter || 'TBD'}</span></div>
            <div className="flex justify-between"><span className="text-slate-500">Committed Date</span><span className="font-semibold">{activeOrder.committedDeliveryDate || 'Pending'}</span></div>
          </div>
        </div>
      </Card>
    </div>
  );
};
