import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Card } from '@/components/primitives/Card';
import { Button } from '@/components/primitives/Button';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { OrderStatusBadge, GateCheckBadge, type OrderStatusType } from '@/components/status/StatusBadge';
import { ordersApi } from '@/services/api/supplyChainApi';
import type { OrderSummaryDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, isDemoMockEnabled } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { queryKeys } from '@/core/query/queryKeys';
import { fetchOrdersViewData } from '@/domain/criticalViewActions';
import {
  ShoppingCart,
  CheckCircle2,
  Calendar,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Plus,
  X,
  Mail,
} from 'lucide-react';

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

export const OrdersView: React.FC<{ onNavigate: (route: string) => void; initialCreateOpen?: boolean }> = ({
  onNavigate,
  initialCreateOpen = false,
}) => {
  const { currentPlant, currentUser, tenantId } = useAuth();
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<string>('ALL');
  const [page, setPage] = useState(1);
  const [showCreateModal, setShowCreateModal] = useState(initialCreateOpen);
  const [newCustomerPo, setNewCustomerPo] = useState('');
  const [newQty, setNewQty] = useState(2500);
  const [newReqDate, setNewReqDate] = useState('2026-12-28');

  const scope = { tenantId, plantId: currentPlant, userId: currentUser.id };
  const filters = { status: statusFilter, page, limit: 20 };

  const ordersQuery = useQuery<{ orders: OrderSummaryDto[]; totalPages: number; totalOrders: number }>({
    queryKey: queryKeys.orders.list(scope, filters),
    queryFn: async ({ signal }) => {
      try {
        const res = await ordersApi.list({
          plantId: currentPlant,
          status: statusFilter,
          page,
          limit: 20,
        }, signal);
        return {
          orders: res.items,
          totalPages: res.pagination.totalPages,
          totalOrders: res.pagination.total,
        };
      } catch (err) {
        if (isDemoMockEnabled()) {
          const fallback = await fetchOrdersViewData({ plantId: currentPlant, status: statusFilter, page, limit: 20 });
          if (!fallback.error) {
            return {
              orders: fallback.orders,
              totalPages: fallback.totalPages,
              totalOrders: fallback.totalOrders,
            };
          }
        }
        throw err;
      }
    },
    staleTime: 30_000,
  });

  const createOrderMutation = useMutation({
    mutationFn: (payload: { customerPoNo?: string; quantity: number; requestedDate: string; plantId: string }) =>
      ordersApi.create(payload),
    onSuccess: (created) => {
      setShowCreateModal(false);
      setNewCustomerPo('');
      void queryClient.invalidateQueries({ queryKey: queryKeys.orders.all(scope) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard(scope) });
      onNavigate(`/app/orders/${created.id}`);
    },
    onError: (err: any) => {
      alert(err?.message || 'Unable to create order');
    },
  });

  const orders = ordersQuery.data?.orders ?? [];
  const totalPages = ordersQuery.data?.totalPages ?? 1;
  const totalOrders = ordersQuery.data?.totalOrders ?? 0;
  const loading = ordersQuery.isLoading;
  const creating = createOrderMutation.isPending;
  const loadError = ordersQuery.error
    ? classifyApiError(ordersQuery.error, 'Unable to load customer orders.')
    : null;

  const loadOrders = () => {
    void ordersQuery.refetch();
  };

  const canCreateOrder =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('order.create');

  const handleCreateOrder = async (e: React.FormEvent) => {
    e.preventDefault();
    await createOrderMutation.mutateAsync({
      customerPoNo: newCustomerPo || undefined,
      quantity: newQty,
      requestedDate: newReqDate,
      plantId: currentPlant,
    }).catch(() => undefined);
  };

  const columns: Column<OrderSummaryDto>[] = [
    {
      key: 'orderNumber',
      header: 'Order #',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-bold text-[var(--brand-purple)] hover:underline flex items-center gap-1">
            {row.orderNumber}
            <ArrowRight className="w-3 h-3" />
          </span>
          <span className="text-[10px] font-mono text-[var(--text-muted)]">{row.customerPoNo}</span>
        </div>
      ),
    },
    {
      key: 'customerName',
      header: 'Customer',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-medium text-[var(--text-primary)]">{row.customerName}</span>
          <span className="text-[10px] text-[var(--text-muted)]">{row.shipTo}</span>
        </div>
      ),
    },
    {
      key: 'requestedDate',
      header: 'Requested Date',
      sortable: true,
      render: (row) => (
        <div className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
          <Calendar className="w-3.5 h-3.5 text-[var(--text-muted)]" />
          <span>{row.requestedDate}</span>
        </div>
      ),
    },
    {
      key: 'promisedDate',
      header: 'Promised Date',
      render: (row) =>
        row.promisedDate ? (
          <span className="font-semibold text-emerald-700 flex items-center gap-1">
            <CheckCircle2 className="w-3.5 h-3.5" /> {row.promisedDate}
          </span>
        ) : (
          <span className="text-[var(--text-muted)] italic">Pending Commitment</span>
        ),
    },
    {
      key: 'totalAmount',
      header: 'Total Value',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-mono font-semibold">₹{(row.totalAmount / 100000).toFixed(1)} Lakh</span>
          <span className="text-[10px] text-[var(--text-muted)]">{row.totalUnits.toLocaleString()} units</span>
        </div>
      ),
    },
    {
      key: 'financeStatus',
      header: 'Finance Gate',
      render: (row) => <GateCheckBadge status={row.financeStatus} />,
    },
    {
      key: 'status',
      header: 'Lifecycle Status',
      render: (row) => (
        <div className="flex items-center gap-1.5">
          <OrderStatusBadge status={mapStatusToBadge(row.status)} />
        </div>
      ),
    },
  ];

  const statuses = ['ALL', 'promised', 'confirmed', 'in_production', 'shipped', 'delivered', 'closed'];

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Customer Order Management</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Click any order row to open its full Order 360 Cockpit drilldown page ({loading ? 'loading...' : `${totalOrders.toLocaleString()} records in Plant ${currentPlant}`})
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            icon={<Mail className="w-3.5 h-3.5" />}
            onClick={() => onNavigate('/app/intake')}
          >
            Mail &amp; PO Intake Queue
          </Button>
          <Button
            variant="primary"
            size="sm"
            disabled={!canCreateOrder}
            icon={<ShoppingCart className="w-3.5 h-3.5" />}
            onClick={() => setShowCreateModal(true)}
          >
            New Order Intake
          </Button>
        </div>
      </div>

      {/* Status Filter Pills */}
      <div className="flex flex-wrap items-center gap-2">
        {statuses.map((st) => (
          <button
            type="button"
            key={st}
            onClick={() => {
              setStatusFilter(st);
              setPage(1);
            }}
            className={`px-3 py-1 rounded-full text-xs font-semibold transition-colors cursor-pointer border ${
              statusFilter === st
                ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                : 'bg-[var(--surface)] text-[var(--text-secondary)] border-[var(--border-line)] hover:bg-[var(--brand-purple-soft)]'
            }`}
          >
            {st === 'ALL' ? 'All Orders' : st.replace('_', ' ').toUpperCase()}
          </button>
        ))}
      </div>

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={loadOrders} />
      ) : (
        <Card className="flex flex-col gap-4">
          <DataTable
          data={orders}
          columns={columns}
          loading={loading}
          pageSize={20}
          keyExtractor={(item) => item.id}
          onRowClick={(row) => onNavigate(`/app/orders/${row.id}`)}
        />

        {totalPages > 1 && (
          <div className="flex items-center justify-between pt-2 border-t border-[var(--border-line)] text-xs text-[var(--text-secondary)]">
            <span>
              Server Page {page} of {totalPages} ({totalOrders.toLocaleString()} total orders)
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                icon={<ChevronLeft className="w-3.5 h-3.5" />}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Prev
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                icon={<ChevronRight className="w-3.5 h-3.5" />}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                Next
              </Button>
            </div>
          </div>
        )}
        </Card>
      )}

      {/* New Order Intake Modal */}
      {showCreateModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <div className="bg-[var(--surface)] border border-[var(--border-line)] rounded-xl shadow-xl max-w-md w-full p-5 flex flex-col gap-4">
            <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
              <div className="flex items-center gap-2">
                <Plus className="w-4 h-4 text-[var(--brand-purple)]" />
                <h2 className="text-sm font-bold text-[var(--text-primary)]">New Customer Order Intake</h2>
              </div>
              <button
                type="button"
                onClick={() => setShowCreateModal(false)}
                className="p-1 rounded hover:bg-[var(--muted-fill)] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleCreateOrder} className="flex flex-col gap-3 text-xs">
              <label className="flex flex-col gap-1">
                <span className="font-semibold text-[var(--text-secondary)]">Customer PO Number</span>
                <input
                  type="text"
                  value={newCustomerPo}
                  onChange={(e) => setNewCustomerPo(e.target.value)}
                  placeholder="e.g. NEX/PO/2026/9901"
                  className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                />
              </label>

              <label className="flex flex-col gap-1">
                <span className="font-semibold text-[var(--text-secondary)]">Order Quantity (PCS)</span>
                <input
                  type="number"
                  min={1}
                  value={newQty}
                  onChange={(e) => setNewQty(Number(e.target.value))}
                  className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                />
              </label>

              <label className="flex flex-col gap-1">
                <span className="font-semibold text-[var(--text-secondary)]">Requested Delivery Date</span>
                <input
                  type="date"
                  value={newReqDate}
                  onChange={(e) => setNewReqDate(e.target.value)}
                  className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                />
              </label>

              <div className="flex items-center justify-end gap-2 pt-2">
                <Button variant="ghost" size="sm" type="button" onClick={() => setShowCreateModal(false)}>
                  Cancel
                </Button>
                <Button variant="primary" size="sm" type="submit" loading={creating}>
                  Create & Open Order Cockpit
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
