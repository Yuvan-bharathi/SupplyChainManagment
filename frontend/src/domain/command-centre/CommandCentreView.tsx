import React, { useEffect, useState } from 'react';
import type { DashboardDto, AgentPipelineDto } from '@/services/api/types';
import { AgentPipelineDiagram } from '@/components/pipeline/AgentPipelineDiagram';
import { useAuth } from '@/core/auth/AuthContext';
import { type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { fetchCommandCentreData } from '@/domain/criticalViewActions';
import {
  AlertTriangle,
  Clock,
  CheckCircle2,
  Package,
  ArrowRight,
} from 'lucide-react';

export const CommandCentreView: React.FC<{ onNavigate: (route: string) => void }> = ({
  onNavigate,
}) => {
  const { currentPlant, currentUser } = useAuth();
  const [dashboard, setDashboard] = useState<DashboardDto | null>(null);
  const [pipeline, setPipeline] = useState<AgentPipelineDto | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      const res = await fetchCommandCentreData(currentPlant);
      if (!active) return;
      setDashboard(res.dashboard);
      setPipeline(res.pipeline);
      setLoadError(res.error);
      setLoading(false);
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, currentUser.id, currentUser.role, reloadSeq]);

  const kpis = dashboard?.kpis;

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-xl font-bold text-[var(--text-primary)]">Supply Chain Command Centre</h1>

      {loading ? (
        <GearLoader label={`Loading Plant ${currentPlant}...`} />
      ) : loadError && !dashboard ? (
        <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
      ) : (
        <>
          {loadError && <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />}

          {/* Flat KPI Strip */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-[var(--border-line)] border-y border-[var(--border-line)] py-3">
            <div className="flex flex-col gap-1 sm:pr-4 py-2 sm:py-0">
              <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
                <span>Customer Orders (Plant {currentPlant})</span>
                <Package className="w-4 h-4 text-[var(--brand-purple)]" />
              </div>
              <div className="text-2xl font-bold text-[var(--text-primary)]">
                {kpis ? kpis.totalOrdersCount.toLocaleString() : '—'}
              </div>
            </div>

            <div className="flex flex-col gap-1 sm:px-4 py-2 sm:py-0">
              <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
                <span>Material Deficit Exposure</span>
                <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
              </div>
              <div className="text-2xl font-bold text-[var(--text-primary)]">
                ₹{kpis ? (kpis.revenueAtRiskInr / 1000000).toFixed(1) : '0.0'}M
              </div>
            </div>

            <div className="flex flex-col gap-1 sm:px-4 py-2 sm:py-0">
              <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
                <span>Pending DoA Approvals</span>
                <Clock className="w-4 h-4 text-[var(--brand-blue)]" />
              </div>
              <div className="text-2xl font-bold text-[var(--text-primary)]">
                {kpis?.pendingApprovalsCount ?? 0}
              </div>
            </div>

            <div className="flex flex-col gap-1 sm:pl-4 py-2 sm:py-0">
              <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
                <span>On-Time Delivery Rate</span>
                <CheckCircle2 className="w-4 h-4 text-emerald-600" />
              </div>
              <div className="text-2xl font-bold text-[var(--text-primary)]">
                {kpis?.onTimeDeliveryPct ?? 98.4}%
              </div>
            </div>
          </div>

          {/* Workflow Stages & Plant Capacity */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
            <div className="lg:col-span-2 flex flex-col gap-3">
              <h2 className="text-sm font-bold text-[var(--text-primary)] border-b border-[var(--border-line)] pb-2">
                Workflow Stages
              </h2>

              <div className="grid grid-cols-2 sm:grid-cols-5 gap-4 text-xs py-1">
                <button
                  type="button"
                  onClick={() => onNavigate('/app/orders')}
                  className="flex flex-col gap-0.5 text-left hover:opacity-80 cursor-pointer"
                >
                  <span className="font-semibold text-[var(--text-secondary)]">1. Intake</span>
                  <span className="font-bold text-emerald-700">{dashboard?.stages.intakeCleared ?? 0}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate('/app/inventory')}
                  className="flex flex-col gap-0.5 text-left hover:opacity-80 cursor-pointer"
                >
                  <span className="font-semibold text-[var(--text-secondary)]">2. Feasibility</span>
                  <span className="font-bold text-amber-700">{dashboard?.stages.shortagesOpen ?? 0}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate('/app/procurement/rfqs')}
                  className="flex flex-col gap-0.5 text-left hover:opacity-80 cursor-pointer"
                >
                  <span className="font-semibold text-[var(--text-secondary)]">3. Sourcing</span>
                  <span className="font-bold text-[var(--brand-purple)]">{dashboard?.stages.awardsRecommended ?? 0}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate('/app/production')}
                  className="flex flex-col gap-0.5 text-left hover:opacity-80 cursor-pointer"
                >
                  <span className="font-semibold text-[var(--text-secondary)]">4. Assembly</span>
                  <span className="font-bold text-[var(--text-primary)]">{dashboard?.stages.inProduction ?? 0}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate('/app/logistics/shipments')}
                  className="flex flex-col gap-0.5 text-left hover:opacity-80 cursor-pointer"
                >
                  <span className="font-semibold text-[var(--text-secondary)]">5. Dispatch</span>
                  <span className="font-bold text-[#2563eb]">{dashboard?.stages.dispatchedInTransit ?? 0}</span>
                </button>
              </div>

              {dashboard?.highlightOrder && (
                <div className="pt-2 border-t border-[var(--border-line)] text-xs flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium text-[var(--text-primary)]">
                    {dashboard.highlightOrder.orderId} ({dashboard.highlightOrder.customerPoNo}) — {dashboard.highlightOrder.status.toUpperCase()}
                  </span>
                  <div className="flex items-center gap-4">
                    <button
                      type="button"
                      onClick={() => onNavigate(`/app/orders/${dashboard.highlightOrder!.orderId}`)}
                      className="font-semibold text-[var(--brand-purple)] hover:underline flex items-center gap-1 cursor-pointer"
                    >
                      Open Order <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => onNavigate('/app/approvals')}
                      className="font-semibold text-[var(--brand-purple)] hover:underline flex items-center gap-1 cursor-pointer"
                    >
                      Approvals <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              )}
            </div>

            <div className="flex flex-col gap-3">
              <h2 className="text-sm font-bold text-[var(--text-primary)] border-b border-[var(--border-line)] pb-2">
                Plant Capacity
              </h2>

              <div className="flex flex-col gap-3">
                {(dashboard?.plantCapacity || []).map((pc) => (
                  <div key={pc.plantId} className="flex flex-col gap-1">
                    <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-primary)]">
                      <span>{pc.plantName} ({pc.plantId})</span>
                      <span className={pc.plantId === 'P01' ? 'text-[var(--brand-purple)]' : 'text-[var(--brand-blue)]'}>
                        {pc.utilizationPct}%
                      </span>
                    </div>
                    <div className="w-full bg-[var(--muted-fill)] h-2 overflow-hidden">
                      <div
                        className={pc.plantId === 'P01' ? 'bg-[var(--brand-purple)] h-full' : 'bg-[var(--brand-blue)] h-full'}
                        style={{ width: `${pc.utilizationPct}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <AgentPipelineDiagram pipeline={pipeline} onNavigate={onNavigate} />
        </>
      )}
    </div>
  );
};
