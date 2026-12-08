import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, formatMutationError } from '@/core/errors/apiErrorClassifier';
import { queryKeys } from '@/core/query/queryKeys';
import { debitNotesApi } from '@/services/api/supplyChainApi';
import type { DebitNoteDto } from '@/services/api/types';
import { FileText, Plus, RefreshCw, Send, Landmark, Trash2 } from 'lucide-react';

const DN_STATUS_VARIANT: Record<string, 'neutral' | 'blue' | 'orange' | 'green' | 'red'> = {
  draft: 'neutral',
  pending_approval: 'orange',
  approved: 'blue',
  handed_off: 'green',
  settled: 'green',
  rejected: 'red',
};

interface AdjustmentDraft {
  adjustmentType: 'tax' | 'freight' | 'deduction';
  description: string;
  ratePct: string;
  amount: string;
}

export const DebitNotesView: React.FC = () => {
  const { hasPermission, currentPlant, currentUser, tenantId } = useAuth();
  const queryClient = useQueryClient();

  const [statusFilter, setStatusFilter] = useState<string>('ALL');

  const [selectedDn, setSelectedDn] = useState<DebitNoteDto | null>(null);
  const [financeRefInput, setFinanceRefInput] = useState('');

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [mutationSuccess, setMutationSuccess] = useState<string | null>(null);

  // Explicit financial inputs (no invented calculation formulas)
  const [rmaId, setRmaId] = useState('');
  const [supplierId, setSupplierId] = useState('');
  const [poId, setPoId] = useState('');
  const [grnId, setGrnId] = useState('');
  const [currencyCode, setCurrencyCode] = useState('INR');
  const [subtotalAmount, setSubtotalAmount] = useState('');
  const [taxAmount, setTaxAmount] = useState('0');
  const [freightAmount, setFreightAmount] = useState('0');
  const [deductionsAmount, setDeductionsAmount] = useState('0');
  const [totalAmount, setTotalAmount] = useState('');
  const [adjustments, setAdjustments] = useState<AdjustmentDraft[]>([]);

  const canCreate = hasPermission('debit_note.create');
  const canSubmit = hasPermission('debit_note.submit');
  const canHandoff = hasPermission('debit_note.handoff');

  const scope = { tenantId, plantId: currentPlant, userId: currentUser.id };
  const filters = { status: statusFilter, limit: 50 };

  const debitNotesQuery = useQuery({
    queryKey: queryKeys.debitNotes.list(scope, filters),
    queryFn: ({ signal }) => debitNotesApi.list(filters, signal),
    staleTime: 30_000,
  });

  const createMutation = useMutation({
    mutationFn: (payload: Parameters<typeof debitNotesApi.create>[0]) => debitNotesApi.create(payload),
    onSuccess: (created) => {
      setMutationSuccess(`Created Debit Note ${created.debitNoteId}.`);
      setShowCreateForm(false);
      setRmaId('');
      setSupplierId('');
      setPoId('');
      setGrnId('');
      setSubtotalAmount('');
      setTaxAmount('0');
      setFreightAmount('0');
      setDeductionsAmount('0');
      setTotalAmount('');
      setAdjustments([]);
      void queryClient.invalidateQueries({ queryKey: queryKeys.debitNotes.all(scope) });
    },
    onError: (err) => {
      setMutationError(formatMutationError(err, 'Failed to create debit note.'));
    },
  });

  const submitMutation = useMutation({
    mutationFn: (dn: DebitNoteDto) =>
      debitNotesApi.submit(dn.debitNoteId, { expectedVersion: dn.version }),
    onSuccess: (updated) => {
      setMutationSuccess(`Submitted ${updated.debitNoteId} for DoA approval (${updated.approvalId || 'pending'}).`);
      setSelectedDn(updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.debitNotes.all(scope) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.approvals.all(scope) });
    },
    onError: (err) => {
      setMutationError(formatMutationError(err, 'Failed to submit debit note for approval.'));
    },
  });

  const handoffMutation = useMutation({
    mutationFn: ({ dn, financeRef }: { dn: DebitNoteDto; financeRef?: string }) =>
      debitNotesApi.financeHandoff(dn.debitNoteId, {
        financeRef,
        expectedVersion: dn.version,
      }),
    onSuccess: (updated) => {
      setMutationSuccess(
        `Finance handoff completed for ${updated.debitNoteId} (${updated.financeHandoffRef || updated.financeRequestId || 'handed off'}).`,
      );
      setFinanceRefInput('');
      setSelectedDn(updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.debitNotes.all(scope) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.approvals.all(scope) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.dashboard(scope) });
    },
    onError: (err) => {
      setMutationError(formatMutationError(err, 'Failed to execute Finance handoff.'));
    },
  });

  const items = debitNotesQuery.data?.items || [];
  const loading = debitNotesQuery.isLoading;
  const loadError = debitNotesQuery.error
    ? classifyApiError(debitNotesQuery.error, 'Failed to load debit notes.')
    : null;
  const busyAction = createMutation.isPending
    ? 'create'
    : submitMutation.isPending && submitMutation.variables
      ? `submit:${submitMutation.variables.debitNoteId}`
      : handoffMutation.isPending && handoffMutation.variables
        ? `handoff:${handoffMutation.variables.dn.debitNoteId}`
        : null;

  const loadDebitNotes = () => {
    void debitNotesQuery.refetch();
  };

  const handleAddAdjustment = () => {
    setAdjustments((prev) => [
      ...prev,
      { adjustmentType: 'tax', description: '', ratePct: '', amount: '' },
    ]);
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setMutationError(null);
    setMutationSuccess(null);

    const subtotal = Number(subtotalAmount);
    const total = Number(totalAmount);
    if (!rmaId.trim()) {
      setMutationError('RMA ID is required.');
      return;
    }
    if (!Number.isFinite(subtotal) || subtotal < 0 || !Number.isFinite(total) || total < 0) {
      setMutationError('Subtotal and Total amounts must be valid non-negative numbers.');
      return;
    }

    await createMutation
      .mutateAsync({
        rmaId: rmaId.trim(),
        supplierId: supplierId.trim() || undefined,
        poId: poId.trim() || undefined,
        grnId: grnId.trim() || undefined,
        currencyCode: currencyCode.trim() || 'INR',
        subtotalAmount: subtotal,
        taxAmount: Number(taxAmount || 0),
        freightAmount: Number(freightAmount || 0),
        deductionsAmount: Number(deductionsAmount || 0),
        totalAmount: total,
        adjustments: adjustments
          .filter((a) => a.description.trim() && a.amount !== '')
          .map((a) => ({
            adjustmentType: a.adjustmentType,
            description: a.description.trim(),
            ratePct: a.ratePct !== '' ? Number(a.ratePct) : undefined,
            amount: Number(a.amount),
          })),
      })
      .catch(() => undefined);
  };

  const handleSubmitDoA = async (dn: DebitNoteDto) => {
    setMutationError(null);
    setMutationSuccess(null);
    await submitMutation.mutateAsync(dn).catch(() => undefined);
  };

  const handleFinanceHandoff = async (dn: DebitNoteDto) => {
    setMutationError(null);
    setMutationSuccess(null);
    await handoffMutation
      .mutateAsync({ dn, financeRef: financeRefInput.trim() || undefined })
      .catch(() => undefined);
  };

  const columns: Column<DebitNoteDto>[] = [
    {
      key: 'debitNoteId',
      header: 'Debit Note ID',
      sortable: true,
      render: (row) => <span className="font-mono font-medium text-text-primary">{row.debitNoteId}</span>,
    },
    {
      key: 'rmaId',
      header: 'RMA Ref',
      render: (row) => <span className="font-mono text-xs text-text-secondary">{row.rmaId}</span>,
    },
    {
      key: 'supplierId',
      header: 'Supplier',
      render: (row) => <span className="font-mono text-xs">{row.supplierId}</span>,
    },
    {
      key: 'totalAmount',
      header: 'Total',
      sortable: true,
      render: (row) => (
        <span className="font-medium text-text-primary">
          {row.currencyCode} {row.totalAmount.toLocaleString()}
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      render: (row) => (
        <Badge variant={DN_STATUS_VARIANT[row.status] ?? 'neutral'}>
          {row.status.replace(/_/g, ' ')}
        </Badge>
      ),
    },
    {
      key: 'approvalId',
      header: 'DoA / Finance Ref',
      render: (row) => (
        <span className="font-mono text-xs text-text-secondary">
          {row.financeHandoffRef || row.financeRequestId || row.approvalId || '—'}
        </span>
      ),
    },
    {
      key: 'actions',
      header: 'Actions',
      render: (row) => (
        <div className="flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
          {canSubmit && row.status === 'draft' && (
            <Button
              variant="primary"
              size="sm"
              disabled={busyAction === `submit:${row.debitNoteId}`}
              onClick={() => void handleSubmitDoA(row)}
            >
              <Send className="w-3.5 h-3.5 mr-1" />
              Submit DoA
            </Button>
          )}
          {canHandoff && row.status === 'approved' && (
            <Button
              variant="secondary"
              size="sm"
              disabled={busyAction === `handoff:${row.debitNoteId}`}
              onClick={() => void handleFinanceHandoff(row)}
            >
              <Landmark className="w-3.5 h-3.5 mr-1" />
              Finance Handoff
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={() => setSelectedDn(row)}>
            Details
          </Button>
        </div>
      ),
    },
  ];

  const pendingApprovalCount = items.filter((d) => d.status === 'pending_approval').length;
  const handedOffCount = items.filter((d) => d.status === 'handed_off' || d.status === 'settled').length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-text-primary flex items-center gap-2">
            <FileText className="w-5 h-5 text-accent-primary" />
            Debit Notes &amp; Supplier Claims
          </h1>
          <p className="text-sm text-text-secondary mt-1">
            Create supplier debit notes from RTS RMAs, submit for DoA approval, and track Finance handoff.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void loadDebitNotes()} disabled={loading}>
            <RefreshCw className={`w-4 h-4 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          {canCreate && (
            <Button variant="primary" size="sm" onClick={() => setShowCreateForm((v) => !v)}>
              <Plus className="w-4 h-4 mr-1.5" />
              {showCreateForm ? 'Close Form' : 'Create Debit Note'}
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
          <div className="text-xs text-text-muted uppercase">Total Debit Notes</div>
          <div className="text-2xl font-bold text-text-primary mt-1">{items.length}</div>
        </Card>
        <Card className="p-4">
          <div className="text-xs text-text-muted uppercase">Pending DoA Approval</div>
          <div className="text-2xl font-bold text-text-primary mt-1">{pendingApprovalCount}</div>
        </Card>
        <Card className="p-4">
          <div className="text-xs text-text-muted uppercase">Handed Off / Settled</div>
          <div className="text-2xl font-bold text-text-primary mt-1">{handedOffCount}</div>
        </Card>
      </div>

      {showCreateForm && canCreate && (
        <Card className="p-5">
          <h2 className="text-base font-semibold text-text-primary mb-4">Create Debit Note</h2>
          <form onSubmit={(e) => void handleCreate(e)} className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Supplier RMA ID</label>
                <input
                  aria-label="RMA ID"
                  value={rmaId}
                  onChange={(e) => setRmaId(e.target.value)}
                  placeholder="e.g. RMA-1001"
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  required
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Supplier ID</label>
                <input
                  aria-label="Supplier ID"
                  value={supplierId}
                  onChange={(e) => setSupplierId(e.target.value)}
                  placeholder="Optional if linked on RMA"
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">PO / GRN Ref</label>
                <input
                  aria-label="GRN ID"
                  value={grnId}
                  onChange={(e) => setGrnId(e.target.value)}
                  placeholder="GRN ID (optional)"
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Currency</label>
                <input
                  aria-label="Currency Code"
                  value={currencyCode}
                  onChange={(e) => setCurrencyCode(e.target.value)}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-5 gap-4">
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Subtotal Amount</label>
                <input
                  aria-label="Subtotal Amount"
                  type="number"
                  min="0"
                  step="any"
                  value={subtotalAmount}
                  onChange={(e) => setSubtotalAmount(e.target.value)}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  required
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Tax Amount</label>
                <input
                  aria-label="Tax Amount"
                  type="number"
                  min="0"
                  step="any"
                  value={taxAmount}
                  onChange={(e) => setTaxAmount(e.target.value)}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Freight Amount</label>
                <input
                  aria-label="Freight Amount"
                  type="number"
                  min="0"
                  step="any"
                  value={freightAmount}
                  onChange={(e) => setFreightAmount(e.target.value)}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Deductions Amount</label>
                <input
                  aria-label="Deductions Amount"
                  type="number"
                  min="0"
                  step="any"
                  value={deductionsAmount}
                  onChange={(e) => setDeductionsAmount(e.target.value)}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-text-secondary mb-1">Total Amount</label>
                <input
                  aria-label="Total Amount"
                  type="number"
                  min="0"
                  step="any"
                  value={totalAmount}
                  onChange={(e) => setTotalAmount(e.target.value)}
                  className="w-full rounded-md border border-border-default bg-bg-surface px-3 py-2 text-sm text-text-primary"
                  required
                />
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-text-secondary">Adjustments (Tax / Freight / Deduction)</span>
                <Button type="button" variant="ghost" size="sm" onClick={handleAddAdjustment}>
                  <Plus className="w-3.5 h-3.5 mr-1" /> Add Adjustment
                </Button>
              </div>
              {adjustments.map((adj, idx) => (
                <div key={idx} className="grid grid-cols-1 md:grid-cols-5 gap-2 items-center">
                  <select
                    aria-label={`Adjustment Type ${idx}`}
                    value={adj.adjustmentType}
                    onChange={(e) =>
                      setAdjustments((prev) =>
                        prev.map((item, i) =>
                          i === idx
                            ? { ...item, adjustmentType: e.target.value as 'tax' | 'freight' | 'deduction' }
                            : item,
                        ),
                      )
                    }
                    className="rounded-md border border-border-default bg-bg-surface px-2.5 py-1.5 text-sm text-text-primary"
                  >
                    <option value="tax">Tax</option>
                    <option value="freight">Freight</option>
                    <option value="deduction">Deduction</option>
                  </select>
                  <input
                    aria-label={`Adjustment Description ${idx}`}
                    value={adj.description}
                    onChange={(e) =>
                      setAdjustments((prev) =>
                        prev.map((item, i) => (i === idx ? { ...item, description: e.target.value } : item)),
                      )
                    }
                    placeholder="Description"
                    className="md:col-span-2 rounded-md border border-border-default bg-bg-surface px-2.5 py-1.5 text-sm text-text-primary"
                  />
                  <input
                    aria-label={`Adjustment Amount ${idx}`}
                    type="number"
                    step="any"
                    value={adj.amount}
                    onChange={(e) =>
                      setAdjustments((prev) =>
                        prev.map((item, i) => (i === idx ? { ...item, amount: e.target.value } : item)),
                      )
                    }
                    placeholder="Amount"
                    className="rounded-md border border-border-default bg-bg-surface px-2.5 py-1.5 text-sm text-text-primary"
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setAdjustments((prev) => prev.filter((_, i) => i !== idx))}
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </Button>
                </div>
              ))}
            </div>

            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={() => setShowCreateForm(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" size="sm" disabled={busyAction === 'create'}>
                {busyAction === 'create' ? 'Creating...' : 'Save Debit Note'}
              </Button>
            </div>
          </form>
        </Card>
      )}

      {selectedDn && (
        <Card className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-text-primary font-mono">
                {selectedDn.debitNoteId}
              </h2>
              <p className="text-xs text-text-secondary">
                RMA {selectedDn.rmaId} · Supplier {selectedDn.supplierId} · Version {selectedDn.version}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Badge variant={DN_STATUS_VARIANT[selectedDn.status] ?? 'neutral'}>
                {selectedDn.status.replace(/_/g, ' ')}
              </Badge>
              <Button variant="ghost" size="sm" onClick={() => setSelectedDn(null)}>
                Close
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-5 gap-3 text-sm">
            <div>
              <div className="text-xs text-text-muted">Subtotal</div>
              <div className="font-medium">{selectedDn.currencyCode} {selectedDn.subtotalAmount}</div>
            </div>
            <div>
              <div className="text-xs text-text-muted">Tax</div>
              <div className="font-medium">{selectedDn.currencyCode} {selectedDn.taxAmount}</div>
            </div>
            <div>
              <div className="text-xs text-text-muted">Freight</div>
              <div className="font-medium">{selectedDn.currencyCode} {selectedDn.freightAmount}</div>
            </div>
            <div>
              <div className="text-xs text-text-muted">Deductions</div>
              <div className="font-medium">{selectedDn.currencyCode} {selectedDn.deductionsAmount}</div>
            </div>
            <div>
              <div className="text-xs text-text-muted">Total</div>
              <div className="font-bold text-text-primary">{selectedDn.currencyCode} {selectedDn.totalAmount}</div>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs border-t border-border-default pt-3">
            <div>
              <span className="text-text-muted">DoA Approval ID: </span>
              <span className="font-mono text-text-primary">{selectedDn.approvalId || 'Not submitted'}</span>
            </div>
            <div>
              <span className="text-text-muted">Finance Request ID: </span>
              <span className="font-mono text-text-primary">{selectedDn.financeRequestId || '—'}</span>
            </div>
            <div>
              <span className="text-text-muted">Finance Handoff Ref: </span>
              <span className="font-mono text-text-primary">{selectedDn.financeHandoffRef || '—'}</span>
            </div>
          </div>

          {canHandoff && selectedDn.status === 'approved' && (
            <div className="flex flex-wrap items-center gap-2 border-t border-border-default pt-3">
              <input
                aria-label="Finance Reference"
                value={financeRefInput}
                onChange={(e) => setFinanceRefInput(e.target.value)}
                placeholder="Optional Finance Handoff Reference"
                className="rounded-md border border-border-default bg-bg-surface px-3 py-1.5 text-sm text-text-primary flex-1 min-w-[220px]"
              />
              <Button
                variant="primary"
                size="sm"
                disabled={busyAction === `handoff:${selectedDn.debitNoteId}`}
                onClick={() => void handleFinanceHandoff(selectedDn)}
              >
                <Landmark className="w-4 h-4 mr-1.5" />
                Execute Finance Handoff
              </Button>
            </div>
          )}
        </Card>
      )}

      <Card className="p-4">
        <div className="flex flex-wrap items-center gap-3 mb-4">
          <select
            aria-label="Filter Debit Notes by Status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-md border border-border-default bg-bg-surface px-3 py-1.5 text-sm text-text-primary"
          >
            <option value="ALL">All Statuses</option>
            <option value="draft">Draft</option>
            <option value="pending_approval">Pending Approval</option>
            <option value="approved">Approved</option>
            <option value="handed_off">Handed Off</option>
            <option value="settled">Settled</option>
            <option value="rejected">Rejected</option>
          </select>
        </div>

        {loadError ? (
          <ApiErrorState error={loadError} onRetry={() => void loadDebitNotes()} />
        ) : (
          <DataTable
            data={items}
            columns={columns}
            keyExtractor={(row) => row.debitNoteId}
            loading={loading}
            searchPlaceholder="Search debit note ID, RMA, supplier..."
            emptyMessage="No debit notes found."
            onRowClick={(row) => setSelectedDn(row)}
          />
        )}
      </Card>
    </div>
  );
};
