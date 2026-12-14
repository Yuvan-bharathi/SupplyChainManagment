import React, { useMemo, useState } from 'react';
import {
  Search,
  Plus,
  Download,
  RefreshCw,
  X,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  CheckCircle2,
  AlertTriangle,
  Clock,
  FileText,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import {
  CustomerOrder,
  CUSTOMERS,
  OrderStatus,
  PLANTS,
  RiskLevel,
} from './customerOrderStore';

export type CustomerOrderTab =
  | 'order-book'
  | 'new-order'
  | 'feasibility'
  | 'commitment'
  | 'tracking';

interface OrderBookSubpageProps {
  orders: CustomerOrder[];
  onSelectTab: (tab: CustomerOrderTab, orderId?: string) => void;
  onUpdateOrder: (orderId: string, patch: Partial<CustomerOrder>) => void;
  onRefresh: () => void;
}

const statusBadgeVariant = (status: OrderStatus): 'green' | 'blue' | 'orange' | 'red' | 'neutral' => {
  if (status === 'Confirmed' || status === 'Delivered' || status === 'Ready for Dispatch') return 'green';
  if (status === 'In Production' || status === 'Dispatched' || status === 'Feasibility Completed') return 'blue';
  if (status === 'On Hold' || status === 'Cancelled') return 'red';
  if (
    status === 'Validation Pending' ||
    status === 'Feasibility Pending' ||
    status === 'Awaiting Customer Confirmation' ||
    status === 'Quality Inspection'
  )
    return 'orange';
  return 'neutral';
};

const riskBadgeVariant = (risk: RiskLevel): 'green' | 'orange' | 'red' => {
  if (risk === 'Low') return 'green';
  if (risk === 'Medium') return 'orange';
  return 'red';
};

export const OrderBookSubpage: React.FC<OrderBookSubpageProps> = ({
  orders,
  onSelectTab,
  onUpdateOrder,
  onRefresh,
}) => {
  const [search, setSearch] = useState('');
  const [customerFilter, setCustomerFilter] = useState('All');
  const [plantFilter, setPlantFilter] = useState('All');
  const [statusFilter, setStatusFilter] = useState('All');
  const [riskFilter, setRiskFilter] = useState('All');
  const [kpiFilter, setKpiFilter] = useState<'all' | 'open' | 'pending-confirm' | 'at-risk' | 'overdue'>('all');
  const [sortField, setSortField] = useState<'requestedDeliveryDate' | 'orderQuantity' | 'poNumber'>('requestedDeliveryDate');
  const [sortAsc, setSortAsc] = useState(true);
  const [page, setPage] = useState(1);
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);
  const pageSize = 8;

  const kpis = useMemo(() => {
    const total = orders.length;
    const open = orders.filter((o) => !['Delivered', 'Cancelled'].includes(o.status)).length;
    const pendingConfirm = orders.filter((o) => o.status === 'Awaiting Customer Confirmation').length;
    const atRisk = orders.filter((o) => o.riskLevel === 'High' || o.riskLevel === 'Critical').length;
    const overdue = orders.filter(
      (o) =>
        o.committedDeliveryDate &&
        o.estimatedDeliveryDate &&
        o.estimatedDeliveryDate > o.committedDeliveryDate &&
        o.status !== 'Delivered'
    ).length;
    return { total, open, pendingConfirm, atRisk, overdue };
  }, [orders]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = orders.filter((o) => {
      if (kpiFilter === 'open' && ['Delivered', 'Cancelled'].includes(o.status)) return false;
      if (kpiFilter === 'pending-confirm' && o.status !== 'Awaiting Customer Confirmation') return false;
      if (kpiFilter === 'at-risk' && o.riskLevel !== 'High' && o.riskLevel !== 'Critical') return false;
      if (
        kpiFilter === 'overdue' &&
        !(
          o.committedDeliveryDate &&
          o.estimatedDeliveryDate &&
          o.estimatedDeliveryDate > o.committedDeliveryDate &&
          o.status !== 'Delivered'
        )
      )
        return false;

      if (customerFilter !== 'All' && o.customerName !== customerFilter) return false;
      if (plantFilter !== 'All' && o.plant !== plantFilter) return false;
      if (statusFilter !== 'All' && o.status !== statusFilter) return false;
      if (riskFilter !== 'All' && o.riskLevel !== riskFilter) return false;

      if (q) {
        const hay = `${o.id} ${o.poNumber} ${o.customerName} ${o.productName} ${o.productCode}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list.sort((a, b) => {
      const av = a[sortField];
      const bv = b[sortField];
      if (typeof av === 'number' && typeof bv === 'number') {
        return sortAsc ? av - bv : bv - av;
      }
      return sortAsc
        ? String(av).localeCompare(String(bv))
        : String(bv).localeCompare(String(av));
    });
    return list;
  }, [orders, kpiFilter, customerFilter, plantFilter, statusFilter, riskFilter, search, sortField, sortAsc]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const paged = filtered.slice((page - 1) * pageSize, page * pageSize);
  const selectedOrder = orders.find((o) => o.id === selectedOrderId) || null;

  const handleExport = () => {
    const headers = ['Order ID', 'Customer PO', 'Customer', 'Product', 'Plant', 'Qty', 'Requested Date', 'Proposed Date', 'Status', 'Risk'];
    const rows = filtered.map((o) => [
      o.id,
      o.poNumber,
      o.customerName,
      o.productName,
      o.plant,
      o.orderQuantity,
      o.requestedDeliveryDate,
      o.proposedDeliveryDate || '-',
      o.status,
      o.riskLevel,
    ]);
    const csv = [headers, ...rows].map((r) => r.join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'customer-order-book.csv';
    a.click();
    URL.revokeObjectURL(url);
  };

  const toggleSort = (field: 'requestedDeliveryDate' | 'orderQuantity' | 'poNumber') => {
    if (sortField === field) setSortAsc(!sortAsc);
    else {
      setSortField(field);
      setSortAsc(true);
    }
  };

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">Customer Order Book</h2>
          <p className="text-xs text-slate-500">
            Manage incoming customer orders, feasibility assessments, delivery commitments, and fulfillment progress.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </button>
          <button
            type="button"
            onClick={handleExport}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="w-3.5 h-3.5" />
            Export Orders
          </button>
          <button
            type="button"
            onClick={() => onSelectTab('new-order')}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-violet-600 text-white text-xs font-semibold hover:bg-violet-700"
          >
            <Plus className="w-3.5 h-3.5" />
            New Customer Order
          </button>
        </div>
      </div>

      {/* 5 KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        {[
          { key: 'all' as const, label: 'Total Orders', value: kpis.total, sub: 'All registered POs', icon: FileText },
          { key: 'open' as const, label: 'Open Orders', value: kpis.open, sub: 'Active in pipeline', icon: Clock },
          { key: 'pending-confirm' as const, label: 'Pending Confirmations', value: kpis.pendingConfirm, sub: 'Awaiting customer', icon: CheckCircle2 },
          { key: 'at-risk' as const, label: 'Orders at Risk', value: kpis.atRisk, sub: 'High / Critical risk', icon: AlertTriangle },
          { key: 'overdue' as const, label: 'Overdue Orders', value: kpis.overdue, sub: 'Past committed date', icon: AlertTriangle },
        ].map((k) => {
          const Icon = k.icon;
          const active = kpiFilter === k.key;
          return (
            <button
              key={k.key}
              type="button"
              onClick={() => {
                setKpiFilter(active ? 'all' : k.key);
                setPage(1);
              }}
              className={`text-left rounded-xl border p-3.5 transition-all bg-white shadow-sm ${
                active ? 'border-violet-500 ring-2 ring-violet-100' : 'border-slate-200 hover:border-slate-300'
              }`}
            >
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>{k.label}</span>
                <Icon className="w-4 h-4 text-violet-600" />
              </div>
              <div className="text-2xl font-bold text-slate-900 mt-1">{k.value}</div>
              <div className="text-[11px] text-slate-400 mt-0.5">{k.sub}</div>
            </button>
          );
        })}
      </div>

      {/* Search & Filters */}
      <Card className="p-3.5">
        <div className="grid grid-cols-1 md:grid-cols-6 gap-2.5 items-center">
          <div className="md:col-span-2 relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
            <input
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Search PO, Order ID, Customer, Product..."
              className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-slate-200 text-xs focus:outline-none focus:border-violet-500"
            />
          </div>
          <select
            value={customerFilter}
            onChange={(e) => {
              setCustomerFilter(e.target.value);
              setPage(1);
            }}
            className="h-8 px-2 rounded-lg border border-slate-200 text-xs bg-white"
          >
            <option value="All">All Customers</option>
            {CUSTOMERS.map((c) => (
              <option key={c.id} value={c.name}>{c.name}</option>
            ))}
          </select>
          <select
            value={plantFilter}
            onChange={(e) => {
              setPlantFilter(e.target.value);
              setPage(1);
            }}
            className="h-8 px-2 rounded-lg border border-slate-200 text-xs bg-white"
          >
            <option value="All">All Plants</option>
            {PLANTS.map((p) => (
              <option key={p} value={p}>{p}</option>
            ))}
          </select>
          <select
            value={riskFilter}
            onChange={(e) => {
              setRiskFilter(e.target.value);
              setPage(1);
            }}
            className="h-8 px-2 rounded-lg border border-slate-200 text-xs bg-white"
          >
            <option value="All">All Risks</option>
            {(['Low', 'Medium', 'High', 'Critical'] as RiskLevel[]).map((r) => (
              <option key={r} value={r}>{r}</option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => {
              setSearch('');
              setCustomerFilter('All');
              setPlantFilter('All');
              setStatusFilter('All');
              setRiskFilter('All');
              setKpiFilter('all');
              setPage(1);
            }}
            className="h-8 px-3 rounded-lg border border-slate-200 text-xs font-medium text-slate-600 hover:bg-slate-50"
          >
            Clear All Filters
          </button>
        </div>
      </Card>

      {/* Main Table */}
      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3 cursor-pointer" onClick={() => toggleSort('poNumber')}>
                  <span className="inline-flex items-center gap-1">Customer PO <ArrowUpDown className="w-3 h-3" /></span>
                </th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Product / Material</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3 cursor-pointer" onClick={() => toggleSort('orderQuantity')}>
                  <span className="inline-flex items-center gap-1">Order Qty <ArrowUpDown className="w-3 h-3" /></span>
                </th>
                <th className="py-2 pr-3">Confirmed</th>
                <th className="py-2 pr-3 cursor-pointer" onClick={() => toggleSort('requestedDeliveryDate')}>
                  <span className="inline-flex items-center gap-1">Requested <ArrowUpDown className="w-3 h-3" /></span>
                </th>
                <th className="py-2 pr-3">Proposed</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Risk</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {paged.map((o) => (
                <tr
                  key={o.id}
                  onClick={() => setSelectedOrderId(o.id)}
                  className={`cursor-pointer hover:bg-slate-50 ${selectedOrderId === o.id ? 'bg-violet-50/60' : ''}`}
                >
                  <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">{o.poNumber}</td>
                  <td className="py-2.5 pr-3 font-medium text-slate-800">{o.customerName}</td>
                  <td className="py-2.5 pr-3">
                    <div className="font-medium text-slate-800">{o.productName}</div>
                    <div className="text-[10px] text-slate-400 font-mono">{o.productCode}</div>
                  </td>
                  <td className="py-2.5 pr-3 text-slate-600">{o.plant}</td>
                  <td className="py-2.5 pr-3 font-semibold">{o.orderQuantity.toLocaleString()} {o.unit}</td>
                  <td className="py-2.5 pr-3">{o.confirmedQuantity > 0 ? o.confirmedQuantity.toLocaleString() : '-'}</td>
                  <td className="py-2.5 pr-3">{o.requestedDeliveryDate}</td>
                  <td className="py-2.5 pr-3">{o.proposedDeliveryDate || '-'}</td>
                  <td className="py-2.5 pr-3">
                    <Badge variant={statusBadgeVariant(o.status)}>{o.status}</Badge>
                  </td>
                  <td className="py-2.5 pr-3">
                    <Badge variant={riskBadgeVariant(o.riskLevel)}>{o.riskLevel}</Badge>
                  </td>
                  <td className="py-2.5" onClick={(e) => e.stopPropagation()}>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => onSelectTab('feasibility', o.id)}
                        className="px-2 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium text-slate-700"
                      >
                        Feasibility
                      </button>
                      <button
                        type="button"
                        onClick={() => onSelectTab('commitment', o.id)}
                        className="px-2 py-1 rounded bg-violet-50 hover:bg-violet-100 text-[11px] font-medium text-violet-700"
                      >
                        Commit
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
              {paged.length === 0 && (
                <tr>
                  <td colSpan={11} className="py-8 text-center text-slate-400">
                    No customer orders match the selected filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        <div className="flex items-center justify-between pt-3 mt-3 border-t border-slate-100 text-xs text-slate-500">
          <span>
            Showing {filtered.length === 0 ? 0 : (page - 1) * pageSize + 1}–{Math.min(page * pageSize, filtered.length)} of {filtered.length} orders
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="p-1 rounded border border-slate-200 disabled:opacity-40"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <span className="px-2 font-medium text-slate-700">Page {page} of {totalPages}</span>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="p-1 rounded border border-slate-200 disabled:opacity-40"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      </Card>

      {/* Order Detail Side Panel */}
      {selectedOrder && (
        <div className="fixed inset-y-0 right-0 w-full max-w-md bg-white border-l border-slate-200 shadow-2xl z-50 flex flex-col">
          <div className="p-4 border-b border-slate-200 flex items-center justify-between">
            <div>
              <div className="text-xs font-mono text-violet-700 font-semibold">{selectedOrder.id} · {selectedOrder.poNumber}</div>
              <h3 className="text-base font-bold text-slate-900">{selectedOrder.customerName}</h3>
            </div>
            <button
              type="button"
              onClick={() => setSelectedOrderId(null)}
              className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-500"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="p-4 overflow-y-auto flex-1 space-y-4 text-xs">
            <div className="flex items-center gap-2">
              <Badge variant={statusBadgeVariant(selectedOrder.status)}>{selectedOrder.status}</Badge>
              <Badge variant={riskBadgeVariant(selectedOrder.riskLevel)}>{selectedOrder.riskLevel} Risk</Badge>
              <Badge variant="neutral">{selectedOrder.priority} Priority</Badge>
            </div>

            <div className="rounded-lg border border-slate-200 p-3 space-y-1.5">
              <div className="font-bold text-slate-800 uppercase text-[11px]">Order Information</div>
              <div className="flex justify-between"><span className="text-slate-500">Product</span><span className="font-medium">{selectedOrder.productName} ({selectedOrder.productCode})</span></div>
              <div className="flex justify-between"><span className="text-slate-500">Plant</span><span className="font-medium">{selectedOrder.plant}</span></div>
              <div className="flex justify-between"><span className="text-slate-500">Quantity</span><span className="font-medium">{selectedOrder.orderQuantity.toLocaleString()} {selectedOrder.unit}</span></div>
              <div className="flex justify-between"><span className="text-slate-500">Requested Date</span><span className="font-medium">{selectedOrder.requestedDeliveryDate}</span></div>
              <div className="flex justify-between"><span className="text-slate-500">Proposed Date</span><span className="font-medium">{selectedOrder.proposedDeliveryDate || 'Pending'}</span></div>
              <div className="flex justify-between"><span className="text-slate-500">Committed Date</span><span className="font-medium">{selectedOrder.committedDeliveryDate || 'Not Approved'}</span></div>
            </div>

            <div className="rounded-lg border border-slate-200 p-3 space-y-1.5">
              <div className="font-bold text-slate-800 uppercase text-[11px]">Commercial Information</div>
              <div className="flex justify-between"><span className="text-slate-500">Unit Price</span><span className="font-medium">{selectedOrder.currency} {selectedOrder.unitPrice.toLocaleString()}</span></div>
              <div className="flex justify-between"><span className="text-slate-500">Total Order Value</span><span className="font-bold text-slate-900">{selectedOrder.currency} {selectedOrder.totalValue.toLocaleString()}</span></div>
              <div className="flex justify-between"><span className="text-slate-500">Payment Terms</span><span className="font-medium">{selectedOrder.paymentTerms}</span></div>
            </div>

            <div className="rounded-lg border border-slate-200 p-3 space-y-1.5">
              <div className="font-bold text-slate-800 uppercase text-[11px]">Fulfillment & Feasibility Summary</div>
              <div className="flex justify-between"><span className="text-slate-500">Feasibility Result</span><span className="font-semibold">{selectedOrder.feasibilityResult}</span></div>
              <p className="text-slate-600 leading-relaxed">{selectedOrder.feasibilitySummary}</p>
            </div>
          </div>

          <div className="p-4 border-t border-slate-200 bg-slate-50 flex flex-wrap gap-2">
            {(selectedOrder.status === 'New' || selectedOrder.status === 'Validation Pending') && (
              <button
                type="button"
                onClick={() => onUpdateOrder(selectedOrder.id, { status: 'Feasibility Pending' })}
                className="px-3 py-1.5 rounded-lg bg-sky-600 text-white text-xs font-semibold hover:bg-sky-700"
              >
                Validate Order
              </button>
            )}
            <button
              type="button"
              onClick={() => onSelectTab('feasibility', selectedOrder.id)}
              className="px-3 py-1.5 rounded-lg bg-violet-600 text-white text-xs font-semibold hover:bg-violet-700"
            >
              Run Feasibility
            </button>
            <button
              type="button"
              onClick={() => onSelectTab('commitment', selectedOrder.id)}
              className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 text-xs font-semibold hover:bg-slate-100"
            >
              Delivery Commitment
            </button>
            <button
              type="button"
              onClick={() => onSelectTab('tracking', selectedOrder.id)}
              className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 text-xs font-semibold hover:bg-slate-100"
            >
              View Tracking
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
