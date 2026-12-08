import React, { useCallback, useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { inventoryApi } from '@/services/api/supplyChainApi';
import { ClipboardCheck, Plus, CheckCircle2 } from 'lucide-react';

interface CycleCountRow {
  countId: string;
  materialId: string;
  materialName: string;
  uom: string;
  locationId: string;
  lotId: string;
  plantId: string;
  systemQty: number;
  countedQty: number;
  varianceQty: number;
  adjustmentMovementId: string | null;
  reconciliationStatus: string;
  countedBy: string;
  countDate: string;
}

interface CycleCountSummary {
  totalCounts: number;
  varianceCount: number;
  unadjustedVarianceCount: number;
  netVarianceQty: number;
}

export const CycleCountsView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const [items, setItems] = useState<CycleCountRow[]>([]);
  const [summary, setSummary] = useState<CycleCountSummary>({
    totalCounts: 0,
    varianceCount: 0,
    unadjustedVarianceCount: 0,
    netVarianceQty: 0,
  });
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [materialId, setMaterialId] = useState('MAT-0001');
  const [locationId, setLocationId] = useState('LOC-W01-ESD');
  const [lotId, setLotId] = useState('');
  const [countedQty, setCountedQty] = useState('0');
  const [submitting, setSubmitting] = useState(false);
  const [actionMsg, setActionMsg] = useState<string | null>(null);

  const canRecord =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('inventory.cycle_count.request');

  const loadData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await inventoryApi.getCycleCounts(currentPlant);
      setItems(res.items || []);
      if (res.summary) setSummary(res.summary);
    } catch (err) {
      setItems([]);
      setLoadError(classifyApiError(err, 'Unable to load cycle count records.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setActionMsg(null);
    try {
      const created = await inventoryApi.createCycleCount({
        materialId: materialId.trim(),
        locationId: locationId.trim(),
        lotId: lotId.trim() || undefined,
        countedQty: Number(countedQty),
        plantId: currentPlant,
      });
      setActionMsg(
        `Recorded ${created.countId} (${created.materialId}): variance ${created.varianceQty} (${created.reconciliationStatus}).`,
      );
      setShowForm(false);
      await loadData();
    } catch (err: any) {
      setActionMsg(err?.message || 'Unable to record cycle count.');
    } finally {
      setSubmitting(false);
    }
  };

  const columns: Column<CycleCountRow>[] = [
    {
      key: 'countId',
      header: 'Count ID',
      sortable: true,
      render: (r) => <span className="font-mono font-bold text-[var(--brand-purple)]">{r.countId}</span>,
    },
    {
      key: 'materialId',
      header: 'Material',
      sortable: true,
      render: (r) => (
        <div>
          <div className="font-mono font-semibold text-xs">{r.materialId}</div>
          <div className="text-[11px] text-[var(--text-muted)]">{r.materialName}</div>
        </div>
      ),
    },
    { key: 'locationId', header: 'Location', sortable: true },
    {
      key: 'systemQty',
      header: 'System Qty',
      sortable: true,
      render: (r) => <span className="font-mono">{r.systemQty.toLocaleString()} {r.uom}</span>,
    },
    {
      key: 'countedQty',
      header: 'Counted Qty',
      sortable: true,
      render: (r) => <span className="font-mono font-semibold">{r.countedQty.toLocaleString()} {r.uom}</span>,
    },
    {
      key: 'varianceQty',
      header: 'Variance',
      sortable: true,
      render: (r) => (
        <span className={`font-mono font-bold ${r.varianceQty === 0 ? 'text-emerald-700' : 'text-amber-700'}`}>
          {r.varianceQty > 0 ? `+${r.varianceQty}` : r.varianceQty}
        </span>
      ),
    },
    {
      key: 'reconciliationStatus',
      header: 'ERP Reconciliation',
      render: (r) => (
        <Badge
          variant={
            r.reconciliationStatus === 'MATCHED'
              ? 'green'
              : r.reconciliationStatus === 'ADJUSTED_IN_ERP'
                ? 'blue'
                : 'orange'
          }
          size="sm"
          dot
        >
          {r.reconciliationStatus}
        </Badge>
      ),
    },
    { key: 'countDate', header: 'Count Date', sortable: true },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Physical Cycle Counts & Variances</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Warehouse physical counts for Plant {currentPlant} (ERP retains financial write-off authority)
          </p>
        </div>
        {canRecord && (
          <Button
            variant="primary"
            size="sm"
            icon={<Plus className="w-3.5 h-3.5" />}
            onClick={() => setShowForm((v) => !v)}
          >
            Record Physical Count
          </Button>
        )}
      </div>

      {actionMsg && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionMsg}</span>
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
        <Card depth={2}>
          <div className="text-[11px] text-[var(--text-muted)] uppercase">Total Counts</div>
          <div className="text-xl font-bold font-mono mt-1">{summary.totalCounts}</div>
        </Card>
        <Card depth={2}>
          <div className="text-[11px] text-[var(--text-muted)] uppercase">Counts With Variance</div>
          <div className="text-xl font-bold font-mono text-amber-700 mt-1">{summary.varianceCount}</div>
        </Card>
        <Card depth={2}>
          <div className="text-[11px] text-[var(--text-muted)] uppercase">Pending ERP Reconciliation</div>
          <div className="text-xl font-bold font-mono text-rose-700 mt-1">{summary.unadjustedVarianceCount}</div>
        </Card>
        <Card depth={2}>
          <div className="text-[11px] text-[var(--text-muted)] uppercase">Net Variance Qty</div>
          <div className="text-xl font-bold font-mono mt-1">{summary.netVarianceQty}</div>
        </Card>
      </div>

      {showForm && (
        <Card className="border-2 border-[var(--brand-purple)]/30">
          <h2 className="text-sm font-bold text-[var(--text-primary)] mb-3 flex items-center gap-2">
            <ClipboardCheck className="w-4 h-4 text-[var(--brand-purple)]" />
            Record Physical Warehouse Count
          </h2>
          <form onSubmit={handleSubmit} className="grid grid-cols-1 sm:grid-cols-5 gap-3 text-xs items-end">
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Material ID</label>
              <input
                value={materialId}
                onChange={(e) => setMaterialId(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                required
              />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Location ID</label>
              <input
                value={locationId}
                onChange={(e) => setLocationId(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                required
              />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Lot ID (optional)</label>
              <input
                value={lotId}
                onChange={(e) => setLotId(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Counted Qty</label>
              <input
                type="number"
                step="0.001"
                min="0"
                value={countedQty}
                onChange={(e) => setCountedQty(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                required
              />
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm" loading={submitting}>
                Save Count
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={() => setShowForm(false)}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={loadData} />
      ) : (
        <Card>
          <DataTable
            data={items}
            columns={columns}
            loading={loading}
            pageSize={15}
            keyExtractor={(r) => r.countId}
          />
        </Card>
      )}
    </div>
  );
};
