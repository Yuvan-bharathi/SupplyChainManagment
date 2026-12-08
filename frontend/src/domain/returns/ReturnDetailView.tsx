import React, { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, formatMutationError } from '@/core/errors/apiErrorClassifier';
import { queryKeys } from '@/core/query/queryKeys';
import { returnsApi } from '@/services/api/supplyChainApi';
import type { ReturnItemDto } from '@/services/api/types';
import { ArrowLeft, CheckCircle2, PackageCheck, Truck, FileText } from 'lucide-react';

interface ReturnDetailViewProps {
  rmaId: string;
}

export const ReturnDetailView: React.FC<ReturnDetailViewProps> = ({ rmaId }) => {
  const { hasPermission, currentPlant, currentUser, tenantId } = useAuth();
  const { navigate } = useRouter();
  const queryClient = useQueryClient();

  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);

  // Per-item receipt/dispatch form state
  const [receiveQtyMap, setReceiveQtyMap] = useState<Record<string, string>>({});
  const [dispositionMap, setDispositionMap] = useState<Record<string, 'restock' | 'quarantine' | 'scrap'>>({});
  const [qcResultMap, setQcResultMap] = useState<Record<string, string>>({});
  const [receiveNotes, setReceiveNotes] = useState('');

  const [dispatchQtyMap, setDispatchQtyMap] = useState<Record<string, string>>({});
  const [sourceBucketMap, setSourceBucketMap] = useState<Record<string, 'damaged_rejected' | 'qc_hold' | 'on_hand'>>({});
  const [dispatchRef, setDispatchRef] = useState('');

  const canAuthorize = hasPermission('rma.authorize');
  const canReceive = hasPermission('rma.receive');
  const canDispatch = hasPermission('rma.dispatch');
  const canViewDebitNotes = hasPermission('debit_note.view');

  const scope = { tenantId, plantId: currentPlant, userId: currentUser.id };

  const detailQuery = useQuery({
    queryKey: queryKeys.returns.detail(scope, rmaId),
    queryFn: ({ signal }) => returnsApi.getDetail(rmaId, signal),
    staleTime: 30_000,
  });

  const rma = detailQuery.data ?? null;
  const loading = detailQuery.isLoading;
  const loadError = detailQuery.error
    ? classifyApiError(detailQuery.error, `Failed to load RMA ${rmaId}.`)
    : null;

  useEffect(() => {
    if (!rma) return;
    const nextRecQty: Record<string, string> = {};
    const nextDisp: Record<string, 'restock' | 'quarantine' | 'scrap'> = {};
    const nextQc: Record<string, string> = {};
    const nextDispQty: Record<string, string> = {};
    const nextBucket: Record<string, 'damaged_rejected' | 'qc_hold' | 'on_hand'> = {};
    for (const item of rma.items || []) {
      const remaining = Math.max(0, item.requestedQty - item.receivedQty);
      nextRecQty[item.returnItemId] = String(remaining || item.requestedQty);
      nextDisp[item.returnItemId] = 'restock';
      nextQc[item.returnItemId] = 'PASS';
      nextDispQty[item.returnItemId] = String(item.requestedQty);
      nextBucket[item.returnItemId] = 'damaged_rejected';
    }
    setReceiveQtyMap(nextRecQty);
    setDispositionMap(nextDisp);
    setQcResultMap(nextQc);
    setDispatchQtyMap(nextDispQty);
    setSourceBucketMap(nextBucket);
  }, [rma]);

  const authorizeMutation = useMutation({
    mutationFn: (expectedVersion: number) => returnsApi.authorize(rmaId, { expectedVersion }),
    onSuccess: (updated) => {
      setActionSuccess(`RMA ${updated.rmaId} authorized.`);
      void queryClient.invalidateQueries({ queryKey: queryKeys.returns.detail(scope, rmaId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.returns.all(scope) });
    },
    onError: (err) => {
      setActionError(formatMutationError(err, 'Failed to authorize RMA.'));
    },
  });

  const receiveMutation = useMutation({
    mutationFn: (payload: Parameters<typeof returnsApi.receive>[1]) => returnsApi.receive(rmaId, payload),
    onSuccess: () => {
      setActionSuccess(`Customer return receipt recorded for ${rmaId}.`);
      setReceiveNotes('');
      void queryClient.invalidateQueries({ queryKey: queryKeys.returns.detail(scope, rmaId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.returns.all(scope) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.inventory.all(scope) });
    },
    onError: (err) => {
      setActionError(formatMutationError(err, 'Failed to record customer return receipt.'));
    },
  });

  const dispatchMutation = useMutation({
    mutationFn: (payload: Parameters<typeof returnsApi.dispatch>[1]) => returnsApi.dispatch(rmaId, payload),
    onSuccess: () => {
      setActionSuccess(`Supplier return dispatched for ${rmaId}.`);
      void queryClient.invalidateQueries({ queryKey: queryKeys.returns.detail(scope, rmaId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.returns.all(scope) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.inventory.all(scope) });
    },
    onError: (err) => {
      setActionError(formatMutationError(err, 'Failed to dispatch supplier return.'));
    },
  });

  const busyAction = authorizeMutation.isPending
    ? 'authorize'
    : receiveMutation.isPending
      ? 'receive'
      : dispatchMutation.isPending
        ? 'dispatch'
        : null;

  const loadDetail = () => {
    void detailQuery.refetch();
  };

  const handleAuthorize = async () => {
    if (!rma) return;
    setActionError(null);
    setActionSuccess(null);
    await authorizeMutation.mutateAsync(rma.version).catch(() => undefined);
  };

  const handleReceive = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rma || !rma.items?.length) return;
    setActionError(null);
    setActionSuccess(null);

    const payloadItems = rma.items
      .map((item) => ({
        returnItemId: item.returnItemId,
        receivedQty: Number(receiveQtyMap[item.returnItemId] ?? 0),
        disposition: dispositionMap[item.returnItemId] ?? 'restock',
        qcResult: qcResultMap[item.returnItemId] || 'PASS',
        lotId: item.lotId || undefined,
        materialId: item.materialId || undefined,
      }))
      .filter((x) => Number.isFinite(x.receivedQty) && x.receivedQty > 0);

    if (payloadItems.length === 0) {
      setActionError('Enter at least one positive received quantity.');
      return;
    }

    await receiveMutation
      .mutateAsync({
        items: payloadItems,
        expectedVersion: rma.version,
        notes: receiveNotes.trim() || undefined,
      })
      .catch(() => undefined);
  };

  const handleDispatch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rma || !rma.items?.length) return;
    setActionError(null);
    setActionSuccess(null);

    const payloadItems = rma.items
      .map((item) => ({
        returnItemId: item.returnItemId,
        dispatchedQty: Number(dispatchQtyMap[item.returnItemId] ?? 0),
        sourceBucket: sourceBucketMap[item.returnItemId] ?? 'damaged_rejected',
        dispatchRef: dispatchRef.trim() || undefined,
        lotId: item.lotId || undefined,
        materialId: item.materialId || undefined,
      }))
      .filter((x) => Number.isFinite(x.dispatchedQty) && x.dispatchedQty > 0);

    if (payloadItems.length === 0) {
      setActionError('Enter at least one positive dispatch quantity.');
      return;
    }

    await dispatchMutation
      .mutateAsync({
        items: payloadItems,
        dispatchRef: dispatchRef.trim() || undefined,
        expectedVersion: rma.version,
      })
      .catch(() => undefined);
  };

  if (loading) {
    return <GearLoader label={`Loading RMA ${rmaId}...`} />;
  }

  if (loadError) {
    return <ApiErrorState error={loadError} onRetry={() => void loadDetail()} />;
  }

  if (!rma) {
    return null;
  }

  const itemColumns: Column<ReturnItemDto>[] = [
    {
      key: 'returnItemId',
      header: 'Item ID',
      render: (it) => <span className="font-mono text-xs">{it.returnItemId}</span>,
    },
    {
      key: 'asset',
      header: 'Product / Material / Lot',
      render: (it) => (
        <span className="font-mono text-xs text-text-secondary">
          {it.productId || it.materialId || '—'} {it.lotId ? `(${it.lotId})` : ''}
        </span>
      ),
    },
    {
      key: 'requestedQty',
      header: 'Requested',
      render: (it) => <span>{it.requestedQty}</span>,
    },
    {
      key: 'receivedQty',
      header: 'Processed',
      render: (it) => <span>{it.receivedQty}</span>,
    },
    {
      key: 'disposition',
      header: 'Disposition',
      render: (it) =>
        it.disposition ? <Badge variant="blue">{it.disposition}</Badge> : <span className="text-text-muted">—</span>,
    },
    {
      key: 'qcInspectionId',
      header: 'QC / Dispatch Ref',
      render: (it) => (
        <span className="font-mono text-xs text-text-secondary">
          {it.qcInspectionId || it.dispatchRef || '—'}
        </span>
      ),
    },
  ];

  const showReceiveForm =
    canReceive &&
    rma.returnType === 'customer' &&
    (rma.status === 'authorized' || rma.status === 'partially_received');

  const showDispatchForm =
    canDispatch && rma.returnType === 'supplier' && rma.status === 'authorized';

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Button variant="ghost" size="sm" onClick={() => navigate('/app/returns')}>
            <ArrowLeft className="w-4 h-4 mr-1" /> Back to Returns
          </Button>
          <div>
            <h1 className="text-xl font-bold text-text-primary font-mono">{rma.rmaId}</h1>
            <p className="text-xs text-text-secondary">
              {rma.returnType.toUpperCase()} RMA · Plant {rma.plantId} · Version {rma.version}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Badge variant={rma.returnType === 'customer' ? 'blue' : 'orange'}>
            {rma.returnType}
          </Badge>
          <Badge variant="neutral">{rma.status.replace(/_/g, ' ')}</Badge>
          {canAuthorize && rma.status === 'requested' && (
            <Button
              variant="primary"
              size="sm"
              onClick={() => void handleAuthorize()}
              disabled={busyAction === 'authorize'}
            >
              <CheckCircle2 className="w-4 h-4 mr-1.5" />
              {busyAction === 'authorize' ? 'Authorizing...' : 'Authorize RMA'}
            </Button>
          )}
          {canViewDebitNotes && rma.returnType === 'supplier' && (
            <Button variant="secondary" size="sm" onClick={() => navigate('/app/debit-notes')}>
              <FileText className="w-4 h-4 mr-1.5" />
              Debit Notes
            </Button>
          )}
        </div>
      </div>

      {actionError && (
        <div className="rounded-md border border-status-danger/40 bg-status-danger/10 px-4 py-3 text-sm text-status-danger">
          {actionError}
        </div>
      )}
      {actionSuccess && (
        <div className="rounded-md border border-status-success/40 bg-status-success/10 px-4 py-3 text-sm text-status-success">
          {actionSuccess}
        </div>
      )}

      <Card className="p-5 grid grid-cols-1 md:grid-cols-4 gap-4 text-sm">
        <div>
          <div className="text-xs text-text-muted uppercase">Source Reference</div>
          <div className="font-mono text-text-primary mt-1">
            {rma.orderId || rma.grnId || rma.poId || rma.shipmentId || '—'}
          </div>
        </div>
        <div>
          <div className="text-xs text-text-muted uppercase">Counterparty</div>
          <div className="font-mono text-text-primary mt-1">
            {rma.customerId || rma.supplierId || '—'}
          </div>
        </div>
        <div>
          <div className="text-xs text-text-muted uppercase">Reason</div>
          <div className="text-text-primary mt-1">
            {rma.reasonCode}
            {rma.reasonNotes ? ` — ${rma.reasonNotes}` : ''}
          </div>
        </div>
        <div>
          <div className="text-xs text-text-muted uppercase">Authorized By</div>
          <div className="text-text-primary mt-1">{rma.authorizedBy || 'Pending'}</div>
        </div>
      </Card>

      <Card className="p-4">
        <h2 className="text-base font-semibold text-text-primary mb-3">RMA Line Items</h2>
        <DataTable
          data={rma.items || []}
          columns={itemColumns}
          keyExtractor={(it) => it.returnItemId}
          searchable={false}
          emptyMessage="No return items found."
        />
      </Card>

      {showReceiveForm && (
        <Card className="p-5">
          <h2 className="text-base font-semibold text-text-primary flex items-center gap-2 mb-4">
            <PackageCheck className="w-4 h-4 text-accent-primary" />
            Receive Customer Return &amp; Record QC Disposition
          </h2>
          <form onSubmit={(e) => void handleReceive(e)} className="space-y-4">
            {(rma.items || []).map((item) => (
              <div
                key={item.returnItemId}
                className="grid grid-cols-1 md:grid-cols-4 gap-3 items-end border border-border-default rounded-md p-3"
              >
                <div>
                  <div className="text-xs text-text-muted">Item</div>
                  <div className="font-mono text-sm text-text-primary">{item.returnItemId}</div>
                </div>
                <div>
                  <label className="block text-xs text-text-secondary mb-1">Received Qty</label>
                  <input
                    aria-label={`Received Qty ${item.returnItemId}`}
                    type="number"
                    min="0"
                    step="any"
                    value={receiveQtyMap[item.returnItemId] ?? ''}
                    onChange={(e) =>
                      setReceiveQtyMap((m) => ({ ...m, [item.returnItemId]: e.target.value }))
                    }
                    className="w-full rounded-md border border-border-default bg-bg-surface px-2.5 py-1.5 text-sm text-text-primary"
                  />
                </div>
                <div>
                  <label className="block text-xs text-text-secondary mb-1">Disposition</label>
                  <select
                    aria-label={`Disposition ${item.returnItemId}`}
                    value={dispositionMap[item.returnItemId] ?? 'restock'}
                    onChange={(e) =>
                      setDispositionMap((m) => ({
                        ...m,
                        [item.returnItemId]: e.target.value as 'restock' | 'quarantine' | 'scrap',
                      }))
                    }
                    className="w-full rounded-md border border-border-default bg-bg-surface px-2.5 py-1.5 text-sm text-text-primary"
                  >
                    <option value="restock">Restock</option>
                    <option value="quarantine">Quarantine</option>
                    <option value="scrap">Scrap</option>
                  </select>
                </div>
                <div>
                  <label className="block text-xs text-text-secondary mb-1">QC Result</label>
                  <select
                    aria-label={`QC Result ${item.returnItemId}`}
                    value={qcResultMap[item.returnItemId] ?? 'PASS'}
                    onChange={(e) =>
                      setQcResultMap((m) => ({ ...m, [item.returnItemId]: e.target.value }))
                    }
                    className="w-full rounded-md border border-border-default bg-bg-surface px-2.5 py-1.5 text-sm text-text-primary"
                  >
                    <option value="PASS">PASS</option>
                    <option value="CONDITIONAL">CONDITIONAL</option>
                    <option value="FAIL">FAIL</option>
                  </select>
                </div>
              </div>
            ))}

            <div>
              <label className="block text-xs text-text-secondary mb-1">Receiving Notes</label>
              <input
                aria-label="Receiving Notes"
                value={receiveNotes}
                onChange={(e) => setReceiveNotes(e.target.value)}
                placeholder="Optional inspection or receiving notes"
                className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
              />
            </div>

            <div className="flex justify-end">
              <Button type="submit" variant="primary" size="sm" disabled={busyAction === 'receive'}>
                {busyAction === 'receive' ? 'Recording Receipt...' : 'Receive Customer Return'}
              </Button>
            </div>
          </form>
        </Card>
      )}

      {showDispatchForm && (
        <Card className="p-5">
          <h2 className="text-base font-semibold text-text-primary flex items-center gap-2 mb-4">
            <Truck className="w-4 h-4 text-accent-primary" />
            Dispatch Supplier Return (RTS)
          </h2>
          <form onSubmit={(e) => void handleDispatch(e)} className="space-y-4">
            {(rma.items || []).map((item) => (
              <div
                key={item.returnItemId}
                className="grid grid-cols-1 md:grid-cols-3 gap-3 items-end border border-border-default rounded-md p-3"
              >
                <div>
                  <div className="text-xs text-text-muted">Item</div>
                  <div className="font-mono text-sm text-text-primary">{item.returnItemId}</div>
                </div>
                <div>
                  <label className="block text-xs text-text-secondary mb-1">Dispatched Qty</label>
                  <input
                    aria-label={`Dispatched Qty ${item.returnItemId}`}
                    type="number"
                    min="0"
                    step="any"
                    value={dispatchQtyMap[item.returnItemId] ?? ''}
                    onChange={(e) =>
                      setDispatchQtyMap((m) => ({ ...m, [item.returnItemId]: e.target.value }))
                    }
                    className="w-full rounded-md border border-border-default bg-bg-surface px-2.5 py-1.5 text-sm text-text-primary"
                  />
                </div>
                <div>
                  <label className="block text-xs text-text-secondary mb-1">Source Bucket</label>
                  <select
                    aria-label={`Source Bucket ${item.returnItemId}`}
                    value={sourceBucketMap[item.returnItemId] ?? 'damaged_rejected'}
                    onChange={(e) =>
                      setSourceBucketMap((m) => ({
                        ...m,
                        [item.returnItemId]: e.target.value as 'damaged_rejected' | 'qc_hold' | 'on_hand',
                      }))
                    }
                    className="w-full rounded-md border border-border-default bg-bg-surface px-2.5 py-1.5 text-sm text-text-primary"
                  >
                    <option value="damaged_rejected">Damaged / Rejected</option>
                    <option value="qc_hold">QC Hold</option>
                    <option value="on_hand">On Hand</option>
                  </select>
                </div>
              </div>
            ))}

            <div>
              <label className="block text-xs text-text-secondary mb-1">Dispatch Reference</label>
              <input
                aria-label="Dispatch Reference"
                value={dispatchRef}
                onChange={(e) => setDispatchRef(e.target.value)}
                placeholder="e.g. AWB-RTS-901"
                className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
              />
            </div>

            <div className="flex justify-end">
              <Button type="submit" variant="primary" size="sm" disabled={busyAction === 'dispatch'}>
                {busyAction === 'dispatch' ? 'Dispatching...' : 'Dispatch Supplier Return'}
              </Button>
            </div>
          </form>
        </Card>
      )}
    </div>
  );
};
