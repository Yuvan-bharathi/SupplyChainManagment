import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { exceptionsApi } from '@/services/api/supplyChainApi';
import type { WorkflowExceptionDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useAuthorization } from '@/core/auth/AuthorizationGuard';
import { useRouter } from '@/core/router/RouterContext';
import {
  classifyApiError,
  formatMutationError,
  type ClassifiedApiError,
} from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { AlertTriangle, CheckCircle2, ArrowRight, X } from 'lucide-react';

export const ExceptionsView: React.FC<{ focusExceptionId?: string }> = ({ focusExceptionId }) => {
  const { currentPlant, currentUser } = useAuth();
  const { canExecuteAction } = useAuthorization();
  const { navigate } = useRouter();
  const [items, setItems] = useState<WorkflowExceptionDto[]>([]);
  const [filterStatus, setFilterStatus] = useState<'ALL' | 'open' | 'resolved'>('ALL');
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<WorkflowExceptionDto | null>(null);
  const [resolutionNote, setResolutionNote] = useState('');
  const [msg, setMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);

  const loadData = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await exceptionsApi.list({
        plantId: currentPlant,
        status: filterStatus,
        limit: 100,
      });
      setItems(res.items);
      if (focusExceptionId) {
        const match = res.items.find((x) => x.exceptionId === focusExceptionId);
        if (match) setSelected(match);
      }
    } catch (err) {
      setItems([]);
      setLoadError(classifyApiError(err, 'Unable to load workflow exceptions.'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [currentPlant, currentUser.id, filterStatus, focusExceptionId]);

  const canResolve =
    canExecuteAction('resolve_exception') ||
    currentUser.permissions.includes('exception.resolve') ||
    currentUser.permissions.includes('system.all');

  const handleResolve = async () => {
    if (!selected) return;
    setMsg(null);
    setActionErr(null);
    try {
      await exceptionsApi.resolve(selected.exceptionId, resolutionNote);
      setMsg(`Exception ${selected.exceptionId} marked RESOLVED.`);
      setSelected(null);
      setResolutionNote('');
      await loadData();
    } catch (err: unknown) {
      setActionErr(formatMutationError(err, 'Unable to resolve exception.'));
    }
  };

  const columns: Column<WorkflowExceptionDto>[] = [
    {
      key: 'exceptionId',
      header: 'Exception #',
      sortable: true,
      render: (r) => <span className="font-mono font-bold text-[var(--brand-purple)]">{r.exceptionId}</span>,
    },
    {
      key: 'exceptionType',
      header: 'Type',
      sortable: true,
      render: (r) => <Badge variant="orange" size="sm">{r.exceptionType}</Badge>,
    },
    {
      key: 'workflowId',
      header: 'Workflow / Order',
      render: (r) => (
        <div className="text-xs font-mono">
          <div>{r.workflowId}</div>
          {r.orderId && <div className="text-[10px] text-[var(--brand-blue)]">{r.orderId}</div>}
        </div>
      ),
    },
    {
      key: 'recommendation',
      header: 'Agent Recommendation',
      render: (r) => <span className="line-clamp-2 max-w-md">{r.recommendation}</span>,
    },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      render: (r) => (
        <Badge variant={r.status === 'resolved' ? 'green' : 'red'} size="sm" dot>
          {r.status.toUpperCase()}
        </Badge>
      ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Workflow Exceptions</h1>
        <div className="flex items-center gap-2">
          {(['ALL', 'open', 'resolved'] as const).map((st) => (
            <Button
              key={st}
              variant={filterStatus === st ? 'primary' : 'outline'}
              size="sm"
              onClick={() => setFilterStatus(st)}
            >
              {st.toUpperCase()}
            </Button>
          ))}
        </div>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={loadData} />}

      {msg && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {actionErr && (
        <div className="py-2 px-3 bg-rose-50 border-l-4 border-rose-600 text-xs text-rose-800">
          {actionErr}
        </div>
      )}

      {/* Inline Exception Triage Panel (Replaces Drawer Popup) */}
      {selected && (
        <div className="flex flex-col gap-3 pb-5 border-b border-[var(--border-line)] text-xs">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
              <span className="text-sm font-bold text-[var(--text-primary)]">
                Exception Triage: {selected.exceptionId} ({selected.exceptionType})
              </span>
              <span className="font-mono text-[var(--text-muted)]">Workflow {selected.workflowId}</span>
            </div>
            <button
              type="button"
              onClick={() => setSelected(null)}
              className="p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="py-2 px-3 bg-amber-50 border-l-4 border-amber-500 text-amber-900">
            <strong>Recommended Action:</strong> {selected.recommendation}
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {selected.orderId && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => navigate(`/app/orders/${selected.orderId}`)}
                icon={<ArrowRight className="w-3.5 h-3.5" />}
              >
                Inspect Linked Order {selected.orderId}
              </Button>
            )}
          </div>

          {selected.status !== 'resolved' && canResolve && (
            <div className="flex flex-col sm:flex-row gap-2 items-end pt-1">
              <input
                type="text"
                value={resolutionNote}
                onChange={(e) => setResolutionNote(e.target.value)}
                placeholder="Enter root cause confirmed & corrective action applied..."
                className="flex-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] text-xs"
              />
              <Button variant="primary" size="sm" onClick={handleResolve}>
                Mark Exception Resolved
              </Button>
            </div>
          )}
        </div>
      )}

      <DataTable
        data={items}
        columns={columns}
        keyExtractor={(r) => r.id}
        loading={loading}
        searchPlaceholder="Filter exceptions by ID, workflow, type or text..."
        onRowClick={(r) => setSelected(r)}
        exportFilename={`exceptions-${currentPlant}.csv`}
      />
    </div>
  );
};
