import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { productionApi } from '@/services/api/supplyChainApi';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import {
  classifyApiError,
  formatMutationError,
  type ClassifiedApiError,
} from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { CheckCircle2, Factory } from 'lucide-react';

interface WorkCenterRow {
  work_center_id: string;
  name: string;
  daily_capacity: string;
  plant_id: string;
}

interface WorkOrderRow {
  pwo_id: string;
  order_id: string;
  bom_id: string;
  productId?: string;
  sku?: string;
  productName?: string;
  customerName?: string;
  target_date: string;
  status: string;
  quantity: string;
  plant_id: string;
}

export const ProductionView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();
  const [workCenters, setWorkCenters] = useState<WorkCenterRow[]>([]);
  const [workOrders, setWorkOrders] = useState<WorkOrderRow[]>([]);
  const [summary, setSummary] = useState<{
    total: number;
    planned: number;
    inProgress: number;
    completed: number;
  }>({ total: 0, planned: 0, inProgress: 0, completed: 0 });
  const [statusFilter, setStatusFilter] = useState<string>('ALL');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      try {
        const res = await productionApi.getReadiness(currentPlant);
        if (active) {
          setWorkCenters(res.workCenters || []);
          setWorkOrders(res.workOrders || []);
          if (res.summary) setSummary(res.summary);
        }
      } catch (err) {
        if (active) {
          setWorkCenters([]);
          setWorkOrders([]);
          setLoadError(classifyApiError(err, 'Unable to load production readiness.'));
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, reloadSeq]);

  const canAdvance =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('production_readiness.view');

  const handleAdvance = async (pwoId: string, action: 'START' | 'COMPLETE') => {
    setBusyId(pwoId);
    setMsg(null);
    setActionErr(null);
    try {
      const res = await productionApi.advanceWorkOrder(pwoId, action);
      setMsg(res.message);
      setReloadSeq((n) => n + 1);
    } catch (err: unknown) {
      setActionErr(formatMutationError(err, 'Unable to advance work order.'));
    } finally {
      setBusyId(null);
    }
  };

  const columns: Column<WorkOrderRow>[] = [
    {
      key: 'pwo_id',
      header: 'Work Order #',
      sortable: true,
      render: (r) => <span className="font-mono font-bold text-[var(--brand-purple)]">{r.pwo_id}</span>,
    },
    {
      key: 'productName',
      header: 'Finished Good / BOM',
      sortable: true,
      render: (r) => (
        <div className="flex flex-col">
          <span className="font-semibold text-[var(--text-primary)]">{r.productName || r.bom_id}</span>
          <span className="font-mono text-[10px] text-[var(--text-muted)]">{r.sku || r.bom_id}</span>
        </div>
      ),
    },
    {
      key: 'order_id',
      header: 'Sales Order',
      sortable: true,
      render: (r) => (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/app/orders/${r.order_id}`);
          }}
          className="font-mono text-xs text-[var(--brand-purple)] hover:underline font-semibold cursor-pointer"
        >
          {r.order_id}
        </button>
      ),
    },
    {
      key: 'quantity',
      header: 'Planned Qty',
      sortable: true,
      render: (r) => <span className="font-mono font-semibold">{Number(r.quantity).toLocaleString()} PCS</span>,
    },
    { key: 'target_date', header: 'Target Date', sortable: true },
    {
      key: 'status',
      header: 'MES Status',
      render: (r) => (
        <Badge
          variant={r.status === 'completed' ? 'green' : r.status === 'in_progress' ? 'purple' : 'blue'}
          size="sm"
          dot
        >
          {r.status}
        </Badge>
      ),
    },
    ...(canAdvance
      ? [
          {
            key: 'actions',
            header: 'Execution',
            render: (r: WorkOrderRow) =>
              r.status === 'planned' ? (
                <Button
                  variant="outline"
                  size="sm"
                  loading={busyId === r.pwo_id}
                  onClick={(e) => {
                    e.stopPropagation();
                    handleAdvance(r.pwo_id, 'START');
                  }}
                >
                  Start Build
                </Button>
              ) : r.status === 'in_progress' ? (
                <Button
                  variant="primary"
                  size="sm"
                  loading={busyId === r.pwo_id}
                  onClick={(e) => {
                    e.stopPropagation();
                    handleAdvance(r.pwo_id, 'COMPLETE');
                  }}
                >
                  Complete &amp; Put-Away FG
                </Button>
              ) : (
                <span className="text-[11px] text-emerald-700 font-semibold">Completed</span>
              ),
          },
        ]
      : []),
  ];

  const filtered = workOrders.filter((w) =>
    statusFilter === 'ALL' ? true : w.status.toLowerCase() === statusFilter
  );

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Planning</h1>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {[
            { id: 'ALL', label: `All (${summary.total})` },
            { id: 'in_progress', label: `In Progress (${summary.inProgress})` },
            { id: 'planned', label: `Planned (${summary.planned})` },
            { id: 'completed', label: `Completed (${summary.completed})` },
          ].map((f) => (
            <button
              key={f.id}
              type="button"
              onClick={() => setStatusFilter(f.id)}
              className={`px-3 py-1 rounded-full font-semibold border cursor-pointer ${
                statusFilter === f.id
                  ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                  : 'text-[var(--text-secondary)] border-[var(--border-line)]'
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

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

      {loadError && <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />}

      <div className="grid grid-cols-1 md:grid-cols-3 divide-y md:divide-y-0 md:divide-x divide-[var(--border-line)] border-y border-[var(--border-line)] py-3">
        {workCenters.map((wc) => (
          <div key={wc.work_center_id} className="flex flex-col gap-1 px-0 md:px-4 first:pl-0 py-2 md:py-0">
            <div className="flex items-center justify-between">
              <span className="font-bold text-xs text-[var(--text-primary)]">{wc.name}</span>
              <Factory className="w-4 h-4 text-[var(--brand-purple)]" />
            </div>
            <span className="font-mono text-lg font-bold text-[var(--brand-purple)]">
              {Number(wc.daily_capacity).toLocaleString()} units/day
            </span>
          </div>
        ))}
      </div>

      <DataTable
        data={filtered}
        columns={columns}
        loading={loading}
        pageSize={15}
        keyExtractor={(r) => r.pwo_id}
      />
    </div>
  );
};
