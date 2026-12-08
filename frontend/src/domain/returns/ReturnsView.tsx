import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, formatMutationError } from '@/core/errors/apiErrorClassifier';
import { queryKeys } from '@/core/query/queryKeys';
import { returnsApi } from '@/services/api/supplyChainApi';
import type { ReturnAuthorizationDto } from '@/services/api/types';
import { Plus, RefreshCw, RotateCcw, ArrowRight } from 'lucide-react';

const STATUS_BADGE_VARIANT: Record<string, 'neutral' | 'blue' | 'orange' | 'green' | 'red'> = {
  requested: 'orange',
  authorized: 'blue',
  partially_received: 'blue',
  received: 'green',
  dispatched: 'green',
  closed: 'neutral',
  cancelled: 'red',
};

export const ReturnsView: React.FC = () => {
  const { hasPermission, currentPlant, currentUser, tenantId } = useAuth();
  const { navigate } = useRouter();
  const queryClient = useQueryClient();

  const [returnTypeFilter, setReturnTypeFilter] = useState<string>('ALL');
  const [statusFilter, setStatusFilter] = useState<string>('ALL');

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [mutationSuccess, setMutationSuccess] = useState<string | null>(null);

  const [formType, setFormType] = useState<'customer' | 'supplier'>('customer');
  const [orderId, setOrderId] = useState('');
  const [shipmentId, setShipmentId] = useState('');
  const [orderItemId, setOrderItemId] = useState('');
  const [poId, setPoId] = useState('');
  const [grnId, setGrnId] = useState('');
  const [grnLineId, setGrnLineId] = useState('');
  const [materialId, setMaterialId] = useState('');
  const [lotId, setLotId] = useState('');
  const [requestedQty, setRequestedQty] = useState('1');
  const [reasonCode, setReasonCode] = useState('damaged');
  const [reasonNotes, setReasonNotes] = useState('');

  const canCreate = hasPermission('rma.create');
  const scope = { tenantId, plantId: currentPlant, userId: currentUser.id };
  const filters = { returnType: returnTypeFilter, status: statusFilter, limit: 50 };

  const returnsQuery = useQuery({
    queryKey: queryKeys.returns.list(scope, filters),
    queryFn: ({ signal }) => returnsApi.list(filters, signal),
    staleTime: 30_000,
  });

  const createMutation = useMutation({
    mutationFn: (payload: Parameters<typeof returnsApi.create>[0]) => returnsApi.create(payload),
    onSuccess: (created) => {
      setMutationSuccess(`Created ${created.returnType} RMA ${created.rmaId}.`);
      setShowCreateForm(false);
      setOrderId('');
      setShipmentId('');
      setOrderItemId('');
      setPoId('');
      setGrnId('');
      setGrnLineId('');
      setMaterialId('');
      setLotId('');
      setRequestedQty('1');
      setReasonNotes('');
      void queryClient.invalidateQueries({ queryKey: queryKeys.returns.all(scope) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard(scope) });
    },
    onError: (err) => {
      setMutationError(formatMutationError(err, 'Failed to create return authorization.'));
    },
  });

  const items = returnsQuery.data?.items || [];
  const loading = returnsQuery.isLoading;
  const creating = createMutation.isPending;
  const loadError = returnsQuery.error
    ? classifyApiError(returnsQuery.error, 'Failed to load return authorizations.')
    : null;

  const loadReturns = () => {
    void returnsQuery.refetch();
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setMutationError(null);
    setMutationSuccess(null);

    const qtyNum = Number(requestedQty);
    if (!Number.isFinite(qtyNum) || qtyNum <= 0) {
      setMutationError('Requested quantity must be a positive number.');
      return;
    }

    await createMutation
      .mutateAsync({
        returnType: formType,
        orderId: formType === 'customer' && orderId.trim() ? orderId.trim() : undefined,
        shipmentId: formType === 'customer' && shipmentId.trim() ? shipmentId.trim() : undefined,
        poId: formType === 'supplier' && poId.trim() ? poId.trim() : undefined,
        grnId: formType === 'supplier' && grnId.trim() ? grnId.trim() : undefined,
        reasonCode: reasonCode.trim() || 'damaged',
        reasonNotes: reasonNotes.trim() || undefined,
        items: [
          {
            orderItemId: formType === 'customer' && orderItemId.trim() ? orderItemId.trim() : undefined,
            grnLineId: formType === 'supplier' && grnLineId.trim() ? grnLineId.trim() : undefined,
            materialId: materialId.trim() || undefined,
            lotId: lotId.trim() || undefined,
            requestedQty: qtyNum,
          },
        ],
      })
      .catch(() => undefined);
  };

  const columns: Column<ReturnAuthorizationDto>[] = [
    {
      key: 'rmaId',
      header: 'RMA ID',
      sortable: true,
      render: (row) => <span className="font-mono font-medium text-text-primary">{row.rmaId}</span>,
    },
    {
      key: 'returnType',
      header: 'Type',
      sortable: true,
      render: (row) => (
        <Badge variant={row.returnType === 'customer' ? 'blue' : 'orange'} className="uppercase">
          {row.returnType}
        </Badge>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      render: (row) => (
        <Badge variant={STATUS_BADGE_VARIANT[row.status] ?? 'neutral'}>
          {row.status.replace(/_/g, ' ')}
        </Badge>
      ),
    },
    {
      key: 'reference',
      header: 'Source Ref',
      render: (row) => (
        <span className="font-mono text-xs text-text-secondary">
          {row.returnType === 'customer'
            ? row.orderId || row.shipmentId || '—'
            : row.grnId || row.poId || '—'}
        </span>
      ),
    },
    {
      key: 'reasonCode',
      header: 'Reason',
      render: (row) => <span className="text-text-secondary">{row.reasonCode}</span>,
    },
    {
      key: 'totalRequestedQty',
      header: 'Qty / Items',
      render: (row) => (
        <span className="text-text-primary">
          {row.totalRequestedQty} ({row.itemCount} line{row.itemCount === 1 ? '' : 's'})
        </span>
      ),
    },
    {
      key: 'plantId',
      header: 'Plant',
      render: (row) => <span className="font-mono text-xs">{row.plantId}</span>,
    },
    {
      key: 'actions',
      header: 'Action',
      render: (row) => (
        <Button
          variant="ghost"
          size="sm"
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/app/returns/${encodeURIComponent(row.rmaId)}`);
          }}
        >
          Open <ArrowRight className="w-3.5 h-3.5 ml-1" />
        </Button>
      ),
    },
  ];

  const customerCount = items.filter((i) => i.returnType === 'customer').length;
  const supplierCount = items.filter((i) => i.returnType === 'supplier').length;
  const openCount = items.filter((i) => !['closed', 'cancelled'].includes(i.status)).length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-text-primary flex items-center gap-2">
            <RotateCcw className="w-5 h-5 text-accent-primary" />
            Returns &amp; RMA Workspace
          </h1>
          <p className="text-sm text-text-secondary mt-1">
            Manage customer return authorizations, QC dispositions, and supplier return dispatches.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void loadReturns()} disabled={loading}>
            <RefreshCw className={`w-4 h-4 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          {canCreate && (
            <Button variant="primary" size="sm" onClick={() => setShowCreateForm((v) => !v)}>
              <Plus className="w-4 h-4 mr-1.5" />
              {showCreateForm ? 'Close Form' : 'Create RMA'}
            </Button>
          )}
        </div>
      </div>

      {mutationError && (
        <div className="rounded-md border border-status-danger/40 bg-status-danger/10 px-4 py-3 text-sm text-status-danger">
          {mutationError}
        </div>
      )}
      {mutationSuccess && (
        <div className="rounded-md border border-status-success/40 bg-status-success/10 px-4 py-3 text-sm text-status-success">
          {mutationSuccess}
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <Card className="p-4">
          <div className="text-xs text-text-muted uppercase">Active RMAs</div>
          <div className="text-2xl font-bold text-text-primary mt-1">{openCount}</div>
        </Card>
        <Card className="p-4">
          <div className="text-xs text-text-muted uppercase">Customer Returns</div>
          <div className="text-2xl font-bold text-text-primary mt-1">{customerCount}</div>
        </Card>
        <Card className="p-4">
          <div className="text-xs text-text-muted uppercase">Supplier Returns (RTS)</div>
          <div className="text-2xl font-bold text-text-primary mt-1">{supplierCount}</div>
        </Card>
      </div>

      {showCreateForm && canCreate && (
        <Card className="p-5">
          <h2 className="text-base font-semibold text-text-primary mb-4">New Return Authorization</h2>
          <form onSubmit={(e) => void handleCreate(e)} className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Return Type</label>
                <select
                  aria-label="Return Type"
                  value={formType}
                  onChange={(e) => setFormType(e.target.value as 'customer' | 'supplier')}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                >
                  <option value="customer">Customer Return</option>
                  <option value="supplier">Supplier Return (RTS)</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Reason Code</label>
                <input
                  aria-label="Reason Code"
                  value={reasonCode}
                  onChange={(e) => setReasonCode(e.target.value)}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  required
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Requested Qty</label>
                <input
                  aria-label="Requested Qty"
                  type="number"
                  min="1"
                  step="any"
                  value={requestedQty}
                  onChange={(e) => setRequestedQty(e.target.value)}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  required
                />
              </div>
            </div>

            {formType === 'customer' ? (
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div>
                  <label className="block text-xs font-medium text-text-secondary mb-1">Order ID</label>
                  <input
                    aria-label="Order ID"
                    value={orderId}
                    onChange={(e) => setOrderId(e.target.value)}
                    placeholder="e.g. ORD-1001"
                    className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-text-secondary mb-1">Shipment ID (optional)</label>
                  <input
                    aria-label="Shipment ID"
                    value={shipmentId}
                    onChange={(e) => setShipmentId(e.target.value)}
                    placeholder="e.g. SHP-1001"
                    className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-text-secondary mb-1">Order Item ID</label>
                  <input
                    aria-label="Order Item ID"
                    value={orderItemId}
                    onChange={(e) => setOrderItemId(e.target.value)}
                    placeholder="e.g. OI-1001"
                    className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  />
                </div>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
                <div>
                  <label className="block text-xs font-medium text-text-secondary mb-1">PO ID</label>
                  <input
                    aria-label="PO ID"
                    value={poId}
                    onChange={(e) => setPoId(e.target.value)}
                    placeholder="e.g. PO-1001"
                    className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-text-secondary mb-1">GRN ID</label>
                  <input
                    aria-label="GRN ID"
                    value={grnId}
                    onChange={(e) => setGrnId(e.target.value)}
                    placeholder="e.g. GRN-1001"
                    className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-text-secondary mb-1">GRN Line ID</label>
                  <input
                    aria-label="GRN Line ID"
                    value={grnLineId}
                    onChange={(e) => setGrnLineId(e.target.value)}
                    placeholder="e.g. GRNL-1001"
                    className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-text-secondary mb-1">Material / Lot</label>
                  <input
                    aria-label="Material ID"
                    value={materialId}
                    onChange={(e) => setMaterialId(e.target.value)}
                    placeholder="Material ID (optional)"
                    className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  />
                </div>
              </div>
            )}

            <div>
              <label className="block text-xs font-medium text-text-secondary mb-1">Reason Notes</label>
              <input
                aria-label="Reason Notes"
                value={reasonNotes}
                onChange={(e) => setReasonNotes(e.target.value)}
                placeholder="Describe defect, damage, or return context"
                className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
              />
            </div>

            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={() => setShowCreateForm(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" size="sm" disabled={creating}>
                {creating ? 'Creating...' : 'Submit RMA'}
              </Button>
            </div>
          </form>
        </Card>
      )}

      <Card className="p-4">
        <div className="flex flex-wrap items-center gap-3 mb-4">
          <select
            aria-label="Filter by Return Type"
            value={returnTypeFilter}
            onChange={(e) => setReturnTypeFilter(e.target.value)}
            className="rounded-md border border-border-default bg-bg-surface px-3 py-1.5 text-sm text-text-primary"
          >
            <option value="ALL">All Types</option>
            <option value="customer">Customer Returns</option>
            <option value="supplier">Supplier Returns (RTS)</option>
          </select>

          <select
            aria-label="Filter by Status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-md border border-border-default bg-bg-surface px-3 py-1.5 text-sm text-text-primary"
          >
            <option value="ALL">All Statuses</option>
            <option value="requested">Requested</option>
            <option value="authorized">Authorized</option>
            <option value="partially_received">Partially Received</option>
            <option value="received">Received</option>
            <option value="dispatched">Dispatched</option>
            <option value="closed">Closed</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </div>

        {loadError ? (
          <ApiErrorState error={loadError} onRetry={() => void loadReturns()} />
        ) : (
          <DataTable
            data={items}
            columns={columns}
            keyExtractor={(row) => row.rmaId}
            loading={loading}
            searchPlaceholder="Search RMA ID, source ref, reason..."
            emptyMessage="No return authorizations found."
            onRowClick={(row) => navigate(`/app/returns/${encodeURIComponent(row.rmaId)}`)}
          />
        )}
      </Card>
    </div>
  );
};
