import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { fetchSuppliersData } from '@/domain/criticalViewActions';
import { Users2, Globe, ShieldCheck } from 'lucide-react';

interface SupplierRow {
  supplier_id: string;
  name: string;
  email: string;
  country: string;
  risk_tier: string;
  onTimePct: number;
  fillRate: number;
  rejectRate: number;
}

export const SuppliersView: React.FC = () => {
  const [suppliers, setSuppliers] = useState<SupplierRow[]>([]);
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
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Supplier Directory & Scorecards</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {suppliers.length} qualified vendors with OTIF performance, fill rates and risk tiers
          </p>
        </div>
        <Badge variant="purple" dot>
          <Users2 className="w-3 h-3" /> Supplier Performance Tracking
        </Badge>
      </div>

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
      ) : (
        <Card>
          <DataTable
            data={suppliers}
            columns={columns}
            loading={loading}
            pageSize={20}
            keyExtractor={(r) => r.supplier_id}
          />
        </Card>
      )}
    </div>
  );
};
