import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { analyticsApi } from '@/services/api/supplyChainApi';
import type { AnalyticsOverviewDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { BarChart3, Truck, Users2, Bot, AlertTriangle, CheckCircle2 } from 'lucide-react';

export const AnalyticsView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const [data, setData] = useState<AnalyticsOverviewDto | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      try {
        const res = await analyticsApi.getOverview(currentPlant);
        if (active) setData(res);
      } catch (err) {
        if (active) {
          setData(null);
          setLoadError(classifyApiError(err, 'Unable to load analytics overview.'));
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, currentUser.id, currentUser.role, reloadSeq]);

  const maxStatusCount = Math.max(1, ...(data?.orders.byStatus.map((s) => s.count) || [1]));

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Supply Chain Analytics & Reports</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Live cross-domain KPI rollups computed from Plant {currentPlant} operational tables
          </p>
        </div>
        <Badge variant="purple" dot>
          Plant Scope: {data?.plantId || currentPlant}
        </Badge>
      </div>

      {loading ? (
        <GearLoader label={`Loading Plant ${currentPlant} analytics...`} />
      ) : loadError && !data ? (
        <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
      ) : (
        <>
          {/* Top Executive KPI Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
            <span>Total Plant Orders</span>
            <BarChart3 className="w-4 h-4 text-[var(--brand-purple)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">{data?.orders.total ?? 0}</div>
          <span className="text-[11px] text-[var(--text-muted)]">Across all lifecycle stages</span>
        </Card>

        <Card className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
            <span>Open Material Risk</span>
            <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--brand-orange)]">
            ₹{((data?.inventory.estimatedRiskInr ?? 0) / 100000).toFixed(1)}L
          </div>
          <span className="text-[11px] text-[var(--text-muted)]">
            {data?.inventory.openShortages ?? 0} open shortage alerts
          </span>
        </Card>

        <Card className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
            <span>Supplier Avg OTIF</span>
            <Users2 className="w-4 h-4 text-[var(--brand-blue)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--brand-navy)]">
            {data?.suppliers.avgOtifPct ?? 0}%
          </div>
          <span className="text-[11px] text-[var(--text-muted)]">
            {data?.suppliers.highRiskCount ?? 0} high-risk vendors monitored
          </span>
        </Card>

        <Card className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
            <span>Agent Grounding Accuracy</span>
            <CheckCircle2 className="w-4 h-4 text-emerald-600" />
          </div>
          <div className="text-2xl font-bold text-emerald-700">
            {data?.agents.groundingPassedPct ?? 100}%
          </div>
          <span className="text-[11px] text-[var(--text-muted)]">
            {data?.agents.totalLlmCalls ?? 0} verified LLM calls
          </span>
        </Card>
      </div>

      {/* Breakdown Panels */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card className="flex flex-col gap-4">
          <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Order Fulfilment Distribution</h2>
            <Badge variant="blue" size="sm">Live Lifecycle</Badge>
          </div>
          <div className="flex flex-col gap-2.5">
            {(data?.orders.byStatus || []).map((row) => (
              <div key={row.status} className="flex flex-col gap-1 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-semibold uppercase text-[var(--text-primary)]">{row.status}</span>
                  <span className="font-mono text-[var(--text-secondary)]">{row.count} orders</span>
                </div>
                <div className="w-full h-2 rounded-full bg-[var(--muted-fill)] overflow-hidden">
                  <div
                    className="h-full bg-[var(--brand-purple)] rounded-full"
                    style={{ width: `${Math.round((row.count / maxStatusCount) * 100)}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </Card>

        <div className="flex flex-col gap-4">
          <Card className="flex flex-col gap-3">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
              <Truck className="w-4 h-4 text-[var(--brand-blue)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">Logistics & POD Reconciliation</h2>
            </div>
            <div className="grid grid-cols-2 gap-3 text-xs">
              <div className="p-3 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                <div className="text-[var(--text-muted)]">In Transit Shipments</div>
                <div className="text-lg font-bold text-[#2563eb]">{data?.logistics.inTransit ?? 0}</div>
              </div>
              <div className="p-3 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                <div className="text-[var(--text-muted)]">Delivered Shipments</div>
                <div className="text-lg font-bold text-emerald-700">{data?.logistics.delivered ?? 0}</div>
              </div>
              <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200">
                <div className="text-emerald-800">Verified Clean PODs</div>
                <div className="text-lg font-bold text-emerald-900">{data?.logistics.podsVerified ?? 0}</div>
              </div>
              <div className="p-3 rounded-lg bg-amber-50 border border-amber-200">
                <div className="text-amber-800">Disputed PODs</div>
                <div className="text-lg font-bold text-amber-900">{data?.logistics.podsDisputed ?? 0}</div>
              </div>
            </div>
          </Card>

          <Card className="flex flex-col gap-3">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
              <Bot className="w-4 h-4 text-[var(--brand-purple)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">AI Orchestrator Cost & Latency</h2>
            </div>
            <div className="grid grid-cols-3 gap-3 text-xs font-mono">
              <div>
                <div className="text-[var(--text-muted)]">Total Tokens</div>
                <div className="text-sm font-bold">{(data?.agents.totalTokens ?? 0).toLocaleString()}</div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Est. Cost</div>
                <div className="text-sm font-bold text-[var(--brand-purple)]">₹{(data?.agents.totalCostInr ?? 0).toLocaleString()}</div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Avg Latency</div>
                <div className="text-sm font-bold">{data?.agents.avgLatencyMs ?? 0} ms</div>
              </div>
            </div>
          </Card>
        </div>
      </div>
        </>
      )}
    </div>
  );
};
