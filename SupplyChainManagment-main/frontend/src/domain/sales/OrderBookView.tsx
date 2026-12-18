import { apiClient } from '@/services/api/client';
import React, { useEffect, useMemo, useState } from 'react';
import { BookOpen, Download, RotateCcw, Search } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useRouter } from '@/core/router/RouterContext';
import { ordersApi } from '@/services/api/supplyChainApi';
type OrderListItem = Awaited<ReturnType<typeof ordersApi.list>>['items'][number] & {
  salesOrderNumber?: string;
};

export const OrderBookView: React.FC = () => {
  const { navigate } = useRouter();
  const [orders, setOrders] = useState<OrderListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [plantFilter, setPlantFilter] = useState('ALL');
  const [statusFilter, setStatusFilter] = useState('ALL');

  const loadOrders = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get<{ items?: any[] }>(`/sales/orders?_t=${Date.now()}`);
      const mapped = (res.items ?? []).map((o) => ({
        id: o.order_id ?? o.id,
        salesOrderNumber: o.salesOrderNumber || o.order_id || o.id,
        customerPoNo: o.poNumber ?? o.customerPoNo,
        customerName: o.customerName ?? o.customer_name,
        plantId: o.plant_id ?? o.plantId ?? 'PLT-HOS-001',
        requestedDate: o.requestedDate ?? o.requestedDeliveryDate,
        promisedDate: o.promisedDate ?? o.promisedDeliveryDate ?? 'Pending',
        requestedDeliveryDate: o.requestedDate ?? o.requestedDeliveryDate,
        promisedDeliveryDate: o.promisedDate ?? o.promisedDeliveryDate ?? '-',
        status: o.status,
      }));
      setOrders(mapped as any);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load orders from backend.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadOrders();
  }, []);

  const filtered = useMemo(() => {
    return orders.filter((o) => {
      const mSearch =
        !search ||
        o.id.toLowerCase().includes(search.toLowerCase()) ||
        (o.salesOrderNumber ?? '').toLowerCase().includes(search.toLowerCase()) ||
        (o.customerPoNo ?? '').toLowerCase().includes(search.toLowerCase()) ||
        (o.customerName ?? '').toLowerCase().includes(search.toLowerCase());
      const mPlant = plantFilter === 'ALL' || o.plantId === plantFilter;
      const mStatus = statusFilter === 'ALL' || o.status === statusFilter;
      return mSearch && mPlant && mStatus;
    });
  }, [orders, search, plantFilter, statusFilter]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <BookOpen className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Order Book</h1>
          <Badge variant="neutral">{filtered.length} Orders (Live DB)</Badge>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="secondary" onClick={() => void loadOrders()}>
            <RotateCcw className="w-3.5 h-3.5 mr-1.5" />
            Refresh
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
            const csv = [
              'OrderID,PONumber,Customer,Plant,RequestedDate,Status',
              ...filtered.map(
                (o) =>
                  `${o.id},${o.customerPoNo ?? ''},"${o.customerName ?? o.customerId}",${o.plantId},${o.requestedDate ?? ''},${o.status}`,
              ),
            ].join('\n');
            const blob = new Blob([csv], { type: 'text/csv' });
            const a = document.createElement('a');
            a.href = URL.createObjectURL(blob);
            a.download = 'sales_order_book.csv';
            a.click();
          }}
        >
            <Download className="w-3.5 h-3.5 mr-1.5" />
            Export CSV
          </Button>
        </div>
      </div>

      {error && (
        <Card className="p-3 border border-rose-300 bg-rose-50 text-xs text-rose-900">{error}</Card>
      )}

      <Card className="p-4 space-y-4">
        <div className="flex flex-wrap gap-2.5 items-center">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="w-4 h-4 absolute left-3 top-2.5 text-[var(--text-muted)]" />
            <input
              placeholder="Search by PO number or sales order number..."
              className="w-full pl-9 pr-3 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select
            className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]"
            value={plantFilter}
            onChange={(e) => setPlantFilter(e.target.value)}
          >
            <option value="ALL">All Plants</option>
            <option value="P01">Plant P01</option>
            <option value="P02">Plant P02</option>
          </select>
          <select
            className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="ALL">All Statuses</option>
            {Array.from(new Set(orders.map((o) => o.status))).map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setSearch('');
              setPlantFilter('ALL');
              setStatusFilter('ALL');
            }}
          >
            <RotateCcw className="w-3.5 h-3.5 mr-1" />
            Clear filters
          </Button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Sales Order No.</th>
                <th className="py-2 pr-3">Customer PO No.</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Requested Date</th>
                <th className="py-2 pr-3">Promised Date</th>
                <th className="py-2 pr-3">Order Status</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {loading ? (
                <tr>
                  <td colSpan={8} className="py-4">
                    <GearLoader compact label="Loading orders..." />
                  </td>
                </tr>
              ) : filtered.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-6 text-center text-[var(--text-muted)]">
                    No matching orders found.
                  </td>
                </tr>
              ) : (
                filtered.map((o) => (
                  <tr
                    key={o.id}
                    onClick={() => navigate(`/app/sales/orders/${o.id}`)}
                    className="hover:bg-[var(--bg-surface-hover)] cursor-pointer"
                  >
                    <td className="py-2.5 pr-3 font-mono font-medium text-purple-700">
                      {o.salesOrderNumber || o.id}
                    </td>
                    <td className="py-2.5 pr-3 font-mono">{o.customerPoNo ?? '—'}</td>
                    <td className="py-2.5 pr-3">{o.customerName ?? o.customerId}</td>
                    <td className="py-2.5 pr-3">{o.plantId}</td>
                    <td className="py-2.5 pr-3">{o.requestedDate ?? '—'}</td>
                    <td className="py-2.5 pr-3">{o.promisedDate ?? 'Pending'}</td>
                    <td className="py-2.5 pr-3">
                      <Badge variant="neutral">{o.status}</Badge>
                    </td>
                    <td className="py-2.5">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={(e) => {
                          e.stopPropagation();
                          navigate(`/app/sales/orders/${o.id}`);
                        }}
                      >
                        View / Track
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
