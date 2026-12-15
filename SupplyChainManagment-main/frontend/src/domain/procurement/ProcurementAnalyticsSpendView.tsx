import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { BarChart3, RefreshCw } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { procurementApi, suppliersApi } from '@/services/api/supplyChainApi';

export const ProcurementAnalyticsSpendView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [pos, setPos] = useState<any[]>([]);
  const [rfqs, setRfqs] = useState<any[]>([]);
  const [suppliersCount, setSuppliersCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [poRes, rfqRes, supRes] = await Promise.all([
        procurementApi.listPurchaseOrders({ plantId: currentPlant, page: 1, limit: 100 }),
        procurementApi.listRfqs({ plantId: currentPlant, page: 1, limit: 100 }),
        suppliersApi.list().catch(() => []),
      ]);
      setPos(poRes?.items || []);
      setRfqs(rfqRes?.items || []);
      setSuppliersCount(Array.isArray(supRes) ? supRes.length : 0);
    } catch (err) {
      setPos([]);
      setRfqs([]);
      setError(classifyApiError(err, 'Unable to load procurement spend analytics.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const totalSpend = useMemo(() => pos.reduce((s, p) => s + Number(p.totalCost || 0), 0), [pos]);
  const awardedRfqs = useMemo(() => rfqs.filter((r) => Boolean(r.awardDecision) || r.status === 'awarded').length, [rfqs]);

  const spendBySupplier = useMemo(() => {
    const map = new Map<string, { name: string; orders: number; spend: number }>();
    for (const po of pos) {
      const name = String(po.supplierName || po.supplier_id || 'Unknown');
      const prev = map.get(name) || { name, orders: 0, spend: 0 };
      prev.orders += 1;
      prev.spend += Number(po.totalCost || 0);
      map.set(name, prev);
    }
    return Array.from(map.values()).sort((a, b) => b.spend - a.spend).slice(0, 8);
  }, [pos]);

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Procurement Analytics &amp; Spend</h1>
          <p className="text-xs text-slate-500">Live Purchase Order spend, supplier concentration, and RFQ award conversion for Plant {currentPlant}</p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void loadData()} loading={loading}>
          <RefreshCw className="w-3.5 h-3.5 mr-1" />
          Refresh
        </Button>
      </div>

      {error && <ApiErrorState error={error} onRetry={loadData} />}

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <Card className="p-3 bg-white">
          <div className="text-slate-500">Total PO Spend</div>
          <div className="text-xl font-bold text-slate-900 mt-1">{loading ? '...' : `INR ${totalSpend.toLocaleString()}`}</div>
        </Card>
        <Card className="p-3 bg-white">
          <div className="text-slate-500">Purchase Orders</div>
          <div className="text-xl font-bold text-slate-900 mt-1">{loading ? '...' : pos.length}</div>
        </Card>
        <Card className="p-3 bg-white">
          <div className="text-slate-500">RFQs Awarded / Total</div>
          <div className="text-xl font-bold text-slate-900 mt-1">{loading ? '...' : `${awardedRfqs} / ${rfqs.length}`}</div>
        </Card>
        <Card className="p-3 bg-white">
          <div className="text-slate-500">Active Suppliers</div>
          <div className="text-xl font-bold text-slate-900 mt-1">{loading ? '...' : suppliersCount}</div>
        </Card>
      </div>

      <Card className="p-4 bg-white space-y-3">
        <h2 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
          <BarChart3 className="w-4 h-4 text-violet-600" /> Top Suppliers by Committed PO Spend
        </h2>
        {loading ? (
          <GearLoader compact label="Loading supplier spend breakdown..." />
        ) : spendBySupplier.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No Purchase Order spend recorded for Plant {currentPlant}.</div>
        ) : (
          <div className="space-y-2.5">
            {spendBySupplier.map((s) => {
              const pct = totalSpend > 0 ? Math.round((s.spend / totalSpend) * 100) : 0;
              return (
                <div key={s.name} className="space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-slate-800">{s.name} <Badge variant="neutral">{s.orders} PO(s)</Badge></span>
                    <span className="font-semibold text-slate-700">INR {s.spend.toLocaleString()} ({pct}%)</span>
                  </div>
                  <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                    <div className="h-full bg-violet-600 rounded-full" style={{ width: `${pct}%` }} />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>
    </div>
  );
};
