import React, { useCallback, useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { inventoryApi } from '@/services/api/supplyChainApi';
import { TrendingUp } from 'lucide-react';

interface ForecastRow {
  materialId: string;
  materialName: string;
  uom: string;
  historicalConsumptionQty: number;
  productionBomDemandQty: number;
  openOrderDemandQty: number;
  hybridForecastQty: number;
  onHandQty: number;
  expectedInboundQty: number;
  safetyStockQty: number;
  reorderPointQty: number;
  leadTimeDays: number;
  projectedNetPosition: number;
  recommendedReorderQty: number;
  riskLevel: 'HIGH' | 'MEDIUM' | 'LOW';
  assumptions: string;
}

export const DemandForecastView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [items, setItems] = useState<ForecastRow[]>([]);
  const [summary, setSummary] = useState({ materialsEvaluated: 0, highRiskCount: 0, reorderRecommendedCount: 0 });
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await inventoryApi.getForecasts(currentPlant);
      setItems(res.items || []);
      if (res.summary) setSummary(res.summary);
    } catch (err) {
      setItems([]);
      setLoadError(classifyApiError(err, 'Unable to load hybrid demand forecasts.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const columns: Column<ForecastRow>[] = [
    {
      key: 'materialId',
      header: 'Material',
      sortable: true,
      render: (r) => (
        <div>
          <div className="font-mono font-bold text-[var(--brand-purple)]">{r.materialId}</div>
          <div className="text-[11px] text-[var(--text-muted)]">{r.materialName}</div>
        </div>
      ),
    },
    {
      key: 'productionBomDemandQty',
      header: 'Prod BOM',
      sortable: true,
      render: (r) => <span className="font-mono">{r.productionBomDemandQty.toLocaleString()}</span>,
    },
    {
      key: 'openOrderDemandQty',
      header: 'Order Demand',
      sortable: true,
      render: (r) => <span className="font-mono">{r.openOrderDemandQty.toLocaleString()}</span>,
    },
    {
      key: 'hybridForecastQty',
      header: 'Hybrid Forecast',
      sortable: true,
      render: (r) => <span className="font-mono font-semibold">{r.hybridForecastQty.toLocaleString()} {r.uom}</span>,
    },
    {
      key: 'onHandQty',
      header: 'On Hand + Inbound',
      render: (r) => (
        <span className="font-mono">
          {r.onHandQty.toLocaleString()} + {r.expectedInboundQty.toLocaleString()}
        </span>
      ),
    },
    {
      key: 'projectedNetPosition',
      header: 'Projected Net',
      sortable: true,
      render: (r) => (
        <span className={`font-mono font-bold ${r.projectedNetPosition < 0 ? 'text-rose-700' : 'text-emerald-700'}`}>
          {r.projectedNetPosition.toLocaleString()}
        </span>
      ),
    },
    {
      key: 'recommendedReorderQty',
      header: 'Rec. Reorder',
      sortable: true,
      render: (r) => (
        <span className="font-mono font-bold text-[var(--brand-purple)]">
          {r.recommendedReorderQty > 0 ? `${r.recommendedReorderQty.toLocaleString()} ${r.uom}` : '—'}
        </span>
      ),
    },
    {
      key: 'riskLevel',
      header: 'Risk',
      render: (r) => (
        <Badge variant={r.riskLevel === 'HIGH' ? 'red' : r.riskLevel === 'MEDIUM' ? 'orange' : 'green'} size="sm" dot>
          {r.riskLevel}
        </Badge>
      ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Hybrid Demand Planning & Forecasting</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Decision 46 deterministic forecast (Production BOM + Open Orders + Historical Consumption vs. Stock & Expected Receipts) for Plant {currentPlant}
          </p>
        </div>
        <Badge variant="purple" dot>
          <TrendingUp className="w-3 h-3" /> Deterministic Hybrid Model
        </Badge>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <Card depth={2}>
          <div className="text-[11px] text-[var(--text-muted)] uppercase">Materials Evaluated</div>
          <div className="text-xl font-bold font-mono mt-1">{summary.materialsEvaluated}</div>
        </Card>
        <Card depth={2}>
          <div className="text-[11px] text-[var(--text-muted)] uppercase">High-Risk Deficit Materials</div>
          <div className="text-xl font-bold font-mono text-rose-700 mt-1">{summary.highRiskCount}</div>
        </Card>
        <Card depth={2}>
          <div className="text-[11px] text-[var(--text-muted)] uppercase">Reorder Recommended</div>
          <div className="text-xl font-bold font-mono text-[var(--brand-purple)] mt-1">{summary.reorderRecommendedCount}</div>
        </Card>
      </div>

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={loadData} />
      ) : (
        <Card>
          <DataTable
            data={items}
            columns={columns}
            loading={loading}
            pageSize={15}
            keyExtractor={(r) => r.materialId}
          />
        </Card>
      )}
    </div>
  );
};
