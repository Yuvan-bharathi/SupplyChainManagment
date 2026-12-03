import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { fetchSuppliersData } from '@/domain/criticalViewActions';
import { Globe, X } from 'lucide-react';

interface SupplierRow {
  supplier_id: string;
  name: string;
  email: string;
  country: string;
  risk_tier: string;
  onTimePct: number;
  fillRate: number;
  rejectRate: number;
  openDelaysCount?: number;
  activePosCount?: number;
  riskAssessment?: string;
  suppliedMaterials?: Array<{
    materialId: string;
    code: string;
    name: string;
    unitPrice: number;
    leadTimeDays: number;
  }>;
}

export const SuppliersView: React.FC = () => {
  const [suppliers, setSuppliers] = useState<SupplierRow[]>([]);
  const [selected, setSelected] = useState<SupplierRow | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      const res = await fetchSuppliersData<SupplierRow>();
      if (active) {
        setSuppliers(res.suppliers);
        setLoadError(res.error);
        setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [reloadSeq]);

  const columns: Column<SupplierRow>[] = [
    {
      key: 'supplier_id',
      header: 'Supplier ID',
      sortable: true,
      render: (r) => <span className="font-mono font-bold text-[var(--brand-purple)]">{r.supplier_id}</span>,
    },
    {
      key: 'name',
      header: 'Supplier Name',
      sortable: true,
      render: (r) => (
        <div className="flex flex-col">
          <span className="font-semibold text-[var(--text-primary)]">{r.name}</span>
          <span className="text-[11px] text-[var(--text-muted)]">{r.email}</span>
        </div>
      ),
    },
    {
      key: 'country',
      header: 'Origin',
      sortable: true,
      render: (r) => (
        <span className="inline-flex items-center gap-1 text-xs">
          <Globe className="w-3.5 h-3.5 text-[var(--brand-blue)]" /> {r.country}
        </span>
      ),
    },
    {
      key: 'risk_tier',
      header: 'Risk Tier',
      sortable: true,
      render: (r) => (
        <Badge variant={r.risk_tier === 'A' ? 'green' : r.risk_tier === 'B' ? 'blue' : 'orange'} size="sm">
          Tier {r.risk_tier}
        </Badge>
      ),
    },
    {
      key: 'onTimePct',
      header: 'OTIF %',
      sortable: true,
      render: (r) => <span className="font-mono font-semibold text-emerald-700">{r.onTimePct}%</span>,
    },
    {
      key: 'fillRate',
      header: 'Fill Rate',
      sortable: true,
      render: (r) => <span className="font-mono">{r.fillRate}%</span>,
    },
    {
      key: 'rejectRate',
      header: 'Defect Rate',
      sortable: true,
      render: (r) => (
        <span className={`font-mono ${r.rejectRate > 2 ? 'text-rose-700 font-bold' : 'text-[var(--text-secondary)]'}`}>
          {r.rejectRate}%
        </span>
      ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-bold text-[var(--text-primary)]">Supplier Directory &amp; Performance</h1>

      {/* Inline Supplier Performance & Material Contract Detail */}
      {selected && (
        <div className="flex flex-col gap-4 pb-5 border-b border-[var(--border-line)] text-xs">
          <div className="flex items-center justify-between">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="text-sm font-bold text-[var(--text-primary)]">
                {selected.supplier_id} — {selected.name}
              </span>
              <Badge variant={selected.risk_tier === 'A' ? 'green' : selected.risk_tier === 'B' ? 'blue' : 'orange'} size="sm">
                Tier {selected.risk_tier}
              </Badge>
              <span className="font-mono text-[var(--text-muted)]">{selected.email}</span>
            </div>
            <button
              type="button"
              onClick={() => setSelected(null)}
              className="p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-5 gap-4 py-2 border-y border-[var(--border-line)] font-mono">
            <div>
              <span className="text-[var(--text-muted)] font-sans block">OTIF</span>
              <span className="font-bold text-emerald-700">{selected.onTimePct}%</span>
            </div>
            <div>
              <span className="text-[var(--text-muted)] font-sans block">Fill Rate</span>
              <span className="font-bold">{selected.fillRate}%</span>
            </div>
            <div>
              <span className="text-[var(--text-muted)] font-sans block">Defect Rate</span>
              <span className="font-bold">{selected.rejectRate}%</span>
            </div>
            <div>
              <span className="text-[var(--text-muted)] font-sans block">Active POs</span>
              <span className="font-bold text-[var(--brand-purple)]">{selected.activePosCount ?? 0}</span>
            </div>
            <div>
              <span className="text-[var(--text-muted)] font-sans block">Delay Events</span>
              <span className={`font-bold ${(selected.openDelaysCount ?? 0) > 0 ? 'text-amber-700' : ''}`}>
                {selected.openDelaysCount ?? 0}
              </span>
            </div>
          </div>

          {selected.suppliedMaterials && selected.suppliedMaterials.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                    <th className="py-1.5 pr-4">Material</th>
                    <th className="py-1.5 pr-4">Code</th>
                    <th className="py-1.5 pr-4">Contract Price</th>
                    <th className="py-1.5">Lead Time</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {selected.suppliedMaterials.map((m) => (
                    <tr key={m.materialId}>
                      <td className="py-1.5 pr-4 font-semibold">{m.name}</td>
                      <td className="py-1.5 pr-4 font-mono">{m.code}</td>
                      <td className="py-1.5 pr-4 font-mono">₹{m.unitPrice.toLocaleString()}</td>
                      <td className="py-1.5 font-mono">{m.leadTimeDays} days</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
      ) : (
        <DataTable
          data={suppliers}
          columns={columns}
          loading={loading}
          pageSize={20}
          keyExtractor={(r) => r.supplier_id}
          onRowClick={(r) => setSelected(r)}
        />
      )}
    </div>
  );
};
