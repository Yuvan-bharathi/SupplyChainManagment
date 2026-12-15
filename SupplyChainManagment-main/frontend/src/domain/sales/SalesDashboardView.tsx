import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Clock,
  FilePlus2,
  Inbox,
  PackageCheck,
  TrendingUp,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useRouter } from '@/core/router/RouterContext';
import { ordersApi } from '@/services/api/supplyChainApi';
import { apiClient } from '@/services/api/client';
type OrderListItem = Awaited<ReturnType<typeof ordersApi.list>>['items'][number];

export const SalesDashboardView: React.FC = () => {
  const { navigate } = useRouter();
  const [period, setPeriod] = useState<'week' | 'month'>('week');
  const [orders, setOrders] = useState<OrderListItem[]>([]);
  const [totalOrders, setTotalOrders] = useState<number>(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    apiClient
      .get<{ items?: any[]; total?: number }>('/sales/orders')
      .then((res) => {
        if (!active) return;
        const mapped = (res.items ?? []).map((o) => ({
          id: o.order_id ?? o.id,
          salesOrderNumber: o.order_id ?? o.salesOrderNumber,
          poNumber: o.poNumber ?? o.po_number,
          customerName: o.customerName ?? o.customer_name,
          plant: o.plant_id ?? o.plant ?? 'PLT-HOS-001',
          requestedDate: o.requestedDate ?? o.requested_date,
          status: o.status,
        }));
        setOrders(mapped as any);
        setTotalOrders(res.total ?? mapped.length);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : 'Failed to load sales orders.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const kpis = [
    { label: 'Total Orders', meaning: 'Total orders registered', value: String(totalOrders), icon: PackageCheck },
    { label: 'New Orders', meaning: 'Orders received but not yet submitted', value: String(orders.filter((o) => o.status === 'NEW' || o.status === 'DRAFT').length), icon: FilePlus2 },
    { label: 'Pending Feasibility', meaning: 'Orders awaiting agent analysis', value: String(orders.filter((o) => o.status?.includes('FEASIBILITY')).length), icon: Clock },
    { label: 'Pending Approval', meaning: 'Proposed delivery commitments awaiting approval', value: String(orders.filter((o) => o.status?.includes('APPROVAL')).length), icon: CalendarClock },
    { label: 'Confirmed Orders', meaning: 'Orders with approved customer commitments', value: String(orders.filter((o) => o.status === 'CONFIRMED' || o.status === 'DELIVERED').length), icon: CheckCircle2 },
    { label: 'At-Risk Orders', meaning: 'Orders with identified delivery risks', value: String(orders.filter((o) => o.status?.includes('RISK') || o.status?.includes('HOLD')).length), icon: AlertTriangle },
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <TrendingUp className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Sales Dashboard</h1>
          <Badge variant="purple">Live PostgreSQL</Badge>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="primary" onClick={() => navigate('/app/sales/orders/new')}>
            <FilePlus2 className="w-3.5 h-3.5 mr-1.5" />
            Create New Order
          </Button>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/po-inbox')}>
            <Inbox className="w-3.5 h-3.5 mr-1.5" />
            Upload Customer PO
          </Button>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/feasibility')}>
            View Pending Feasibility
          </Button>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/orders')}>
            View Pending Approvals
          </Button>
        </div>
      </div>

      {error && (
        <Card className="p-3 border border-rose-300 bg-rose-50 text-xs text-rose-900">{error}</Card>
      )}

      {/* A. KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3.5">
        {kpis.map((kpi) => {
          const Icon = kpi.icon;
          return (
            <Card key={kpi.label} className="p-4 flex flex-col justify-between gap-2">
              <div className="flex items-start justify-between gap-2">
                <div className="text-xs font-medium text-[var(--text-muted)]">{kpi.label}</div>
                <Icon className="w-4 h-4 text-purple-600 shrink-0" />
              </div>
              <div className="text-2xl font-bold text-[var(--text-primary)]">
                {loading ? '…' : kpi.value}
              </div>
              <div className="text-[11px] text-[var(--text-muted)]">{kpi.meaning}</div>
            </Card>
          );
        })}
      </div>

      {/* C. Recent Orders Table (Live DB) + E. Alerts */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-8 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              Recent Orders (from Database)
            </h2>
            <div className="flex gap-2 items-center">
              <button
                onClick={() => setPeriod(period === 'week' ? 'month' : 'week')}
                className="text-xs text-purple-700"
              >
                {period === 'week' ? 'Weekly' : 'Monthly'}
              </button>
              <Button size="sm" variant="ghost" onClick={() => navigate('/app/sales/orders')}>
                View Order Book
              </Button>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs whitespace-nowrap">
              <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
                <tr>
                  <th className="py-2 pr-2">Order ID</th>
                  <th className="py-2 pr-2">PO Number</th>
                  <th className="py-2 pr-2">Customer</th>
                  <th className="py-2 pr-2">Plant</th>
                  <th className="py-2 pr-2">Requested Date</th>
                  <th className="py-2 pr-2">Status</th>
                  <th className="py-2">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {loading ? (
                  <tr>
                    <td colSpan={7} className="py-4">
                      <GearLoader compact label="Loading orders..." />
                    </td>
                  </tr>
                ) : orders.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-6 text-center text-[var(--text-muted)]">
                      No orders found in database.
                    </td>
                  </tr>
                ) : (
                  orders.slice(0, 8).map((o) => (
                    <tr key={o.id} className="hover:bg-[var(--bg-surface-hover)]">
                      <td className="py-2 pr-2 font-mono">{o.id}</td>
                      <td className="py-2 pr-2 font-mono">{o.customerPoNo ?? '—'}</td>
                      <td className="py-2 pr-2">{o.customerName ?? o.customerId}</td>
                      <td className="py-2 pr-2">{o.plantId}</td>
                      <td className="py-2 pr-2">{o.requestedDate ?? '—'}</td>
                      <td className="py-2 pr-2">
                        <Badge variant="neutral">{o.status}</Badge>
                      </td>
                      <td className="py-2">
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => navigate(`/app/sales/orders/${o.id}`)}
                        >
                          View order
                        </Button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>

        <Card className="lg:col-span-4 p-4 space-y-3">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Order Status Distribution</h2>
          <div className="space-y-2.5 text-xs">
            {[
              { label: 'Confirmed', count: orders.filter((o) => o.status === 'CONFIRMED' || o.status === 'DELIVERED').length, color: 'bg-emerald-500' },
              { label: 'Feasibility Pending', count: orders.filter((o) => o.status?.includes('FEASIBILITY')).length, color: 'bg-violet-500' },
              { label: 'Pending Approval', count: orders.filter((o) => o.status?.includes('APPROVAL')).length, color: 'bg-amber-500' },
              { label: 'New Orders', count: orders.filter((o) => o.status === 'NEW' || o.status === 'DRAFT').length, color: 'bg-blue-500' },
              { label: 'At-Risk', count: orders.filter((o) => o.status?.includes('RISK') || o.status?.includes('HOLD')).length, color: 'bg-rose-500' },
            ].map((row) => {
              const pct = orders.length > 0 ? Math.round((row.count / orders.length) * 100) : 0;
              return (
                <div key={row.label} className="space-y-1">
                  <div className="flex justify-between text-[var(--text-secondary)]">
                    <span>{row.label}</span>
                    <span className="font-semibold text-[var(--text-primary)]">{row.count} ({pct}%)</span>
                  </div>
                  <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                    <div className={`h-full rounded-full ${row.color}`} style={{ width: `${pct}%` }} />
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      </div>
    </div>
  );
};
