import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { dashboardApi, systemApi, agentOpsApi } from '@/services/api/supplyChainApi';
import type { DashboardDto, DatasetHealthDto, AgentPipelineDto } from '@/services/api/types';
import { AgentPipelineDiagram } from '@/components/pipeline/AgentPipelineDiagram';
import { mockRepository } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  TrendingUp,
  AlertTriangle,
  Clock,
  CheckCircle2,
  Package,
  Layers,
  ArrowRight,
  Database,
} from 'lucide-react';

export const CommandCentreView: React.FC<{ onNavigate: (route: string) => void }> = ({
  onNavigate,
}) => {
  const { currentPlant, currentUser } = useAuth();
  const [dashboard, setDashboard] = useState<DashboardDto | null>(null);
  const [health, setHealth] = useState<DatasetHealthDto | null>(null);
  const [pipeline, setPipeline] = useState<AgentPipelineDto | null>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [dash, dsHealth, pipe] = await Promise.all([
          dashboardApi.getDashboard(currentPlant),
          systemApi.getDatasetHealth(),
          agentOpsApi.getPipeline(currentPlant),
        ]);
        if (active) {
          setDashboard(dash);
          setHealth(dsHealth);
          setPipeline(pipe);
        }
      } catch {
        // Offline fallback if backend server is not running
        const [orders, shortages, approvals] = await Promise.all([
          mockRepository.getOrders(currentPlant),
          mockRepository.getShortages(currentPlant),
          mockRepository.getApprovals(),
        ]);
        if (!active) return;
        const totalUnits = orders.reduce(
          (sum, o) => sum + o.items.reduce((s, it) => s + it.quantity, 0),
          0
        );
        const revRisk = shortages.reduce((sum, s) => sum + s.revenueAtRiskInr, 0);
        setDashboard({
          kpis: {
            totalOrdersCount: orders.length,
            activeOrdersCount: orders.length,
            activeUnits: totalUnits,
            openShortagesCount: shortages.length,
            totalShortagesCount: shortages.length,
            revenueAtRiskInr: revRisk,
            pendingApprovalsCount: approvals.filter((a) => a.status === 'ACTIONABLE').length,
            totalApprovalsCount: approvals.length,
            onTimeDeliveryPct: 98.4,
            openPurchaseOrdersCount: 1,
            inTransitShipmentsCount: 1,
            rfqsCount: 1,
          },
          stages: {
            intakeCleared: orders.length,
            shortagesOpen: shortages.length,
            awardsRecommended: 1,
            inProduction: 1,
            dispatchedInTransit: 1,
          },
          plantCapacity: [
            {
              plantId: 'P01',
              plantName: 'Chennai Plant (P01)',
              state: 'TN',
              utilizationPct: 82,
              workCentersCount: 3,
              specialization: 'Specialized in 5G Flagship Assembly (Apex / Orion)',
            },
            {
              plantId: 'P02',
              plantName: 'Noida Plant (P02)',
              state: 'UP',
              utilizationPct: 64,
              workCentersCount: 3,
              specialization: 'Specialized in Budget 4G Series (Pulse)',
            },
          ],
          highlightOrder: orders[0]
            ? {
                orderId: orders[0].id,
                customerPoNo: orders[0].orderNumber,
                status: orders[0].status,
                plantId: orders[0].plantId,
              }
            : null,
          agentsActiveCount: 5,
        });
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, currentUser.id, currentUser.role]);

  const kpis = dashboard?.kpis;

  return (
    <div className="flex flex-col gap-6">
      {/* Page Title & Status */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Supply Chain Command Centre</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Operational control tower across multi-echelon intake, inventory, sourcing and logistics
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {health && (
            <Badge variant="purple" dot>
              <Database className="w-3 h-3" /> {health.tablesLoaded} Tables • {health.totalRows.toLocaleString()} Rows
            </Badge>
          )}
          <Badge variant="green" dot>
            All {dashboard?.agentsActiveCount ?? 5} Specialist Agents Active
          </Badge>
          <Badge variant="blue">
            Orchestrator v1.2.1
          </Badge>
        </div>
      </div>

      {/* High-Level Metric Ribbon */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card depth={1} className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
            <span>Customer Orders (Plant {currentPlant})</span>
            <Package className="w-4 h-4 text-[var(--brand-purple)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">
            {kpis ? kpis.totalOrdersCount.toLocaleString() : '—'} Orders
          </div>
          <div className="text-[11px] text-[var(--text-muted)] flex items-center gap-1">
            <span className="text-emerald-700 font-semibold flex items-center">
              <TrendingUp className="w-3 h-3 mr-0.5" /> {kpis ? kpis.activeUnits.toLocaleString() : '0'} units
            </span>
            <span>in {kpis?.activeOrdersCount ?? 0} active orders</span>
          </div>
        </Card>

        <Card depth={3} className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
            <span>Material Deficit Exposure</span>
            <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">
            ₹{kpis ? (kpis.revenueAtRiskInr / 1000000).toFixed(1) : '0.0'}M
          </div>
          <div className="text-[11px] text-[var(--text-muted)]">
            {kpis?.openShortagesCount ?? 0} open shortages ({kpis?.totalShortagesCount ?? 0} historical alerts)
          </div>
        </Card>

        <Card depth={2} className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
            <span>Pending DoA Approvals</span>
            <Clock className="w-4 h-4 text-[var(--brand-blue)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">
            {kpis?.pendingApprovalsCount ?? 0} Actionable
          </div>
          <div className="text-[11px] text-[var(--brand-blue)] font-medium">
            {kpis ? kpis.totalApprovalsCount.toLocaleString() : 0} total audited approvals
          </div>
        </Card>

        <Card depth={4} className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
            <span>On-Time Delivery Rate</span>
            <CheckCircle2 className="w-4 h-4 text-emerald-600" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">
            {kpis?.onTimeDeliveryPct ?? 98.4}%
          </div>
          <div className="text-[11px] text-[var(--text-muted)]">
            Promised vs. Requested SLA compliance
          </div>
        </Card>
      </div>

      {/* Operational Bottleneck Heatmap & Plant Split */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <Card className="lg:col-span-2 flex flex-col gap-4">
          <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
            <div>
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                Supply Chain Workflow Bottleneck Heatmap
              </h2>
              <p className="text-xs text-[var(--text-secondary)] mt-0.5">
                Real-time gate friction across the lifecycle
              </p>
            </div>
            <Badge variant="purple">Live State</Badge>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-center text-xs">
            <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50 flex flex-col gap-1.5">
              <span className="font-semibold text-emerald-950">1. Intake</span>
              <span className="text-xs font-bold text-emerald-700">CLEARED ({dashboard?.stages.intakeCleared ?? 0})</span>
              <span className="text-[10px] text-emerald-800">PO OCR Verified</span>
            </div>

            <div className="p-3 rounded-lg border border-amber-300 bg-amber-50 flex flex-col gap-1.5">
              <span className="font-semibold text-amber-950">2. Feasibility</span>
              <span className="text-xs font-bold text-amber-700">OPEN ({dashboard?.stages.shortagesOpen ?? 0})</span>
              <span className="text-[10px] text-amber-900">Material Alerts</span>
            </div>

            <div className="p-3 rounded-lg border border-[var(--brand-purple)]/30 bg-[var(--brand-purple-soft)] flex flex-col gap-1.5">
              <span className="font-semibold text-[var(--brand-navy)]">3. Sourcing</span>
              <span className="text-xs font-bold text-[var(--brand-purple)]">AWARDS ({dashboard?.stages.awardsRecommended ?? 0})</span>
              <span className="text-[10px] text-[var(--text-secondary)]">Buyer Gate</span>
            </div>

            <div className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-col gap-1.5">
              <span className="font-semibold text-[var(--text-secondary)]">4. Assembly</span>
              <span className="text-xs font-bold text-[var(--text-primary)]">ACTIVE ({dashboard?.stages.inProduction ?? 0})</span>
              <span className="text-[10px] text-[var(--text-muted)]">Read-only PP</span>
            </div>

            <div className="p-3 rounded-lg border border-[var(--brand-blue)]/30 bg-[var(--brand-blue-soft)] flex flex-col gap-1.5">
              <span className="font-semibold text-[var(--brand-navy)]">5. Dispatch</span>
              <span className="text-xs font-bold text-[#2563eb]">TRANSIT ({dashboard?.stages.dispatchedInTransit ?? 0})</span>
              <span className="text-[10px] text-[var(--text-secondary)]">Logistics Lead</span>
            </div>
          </div>

          <div className="p-3 rounded-lg bg-[var(--brand-purple-soft)] border border-[var(--brand-purple)]/20 text-xs text-[var(--brand-purple)] flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Layers className="w-4 h-4 text-[var(--brand-purple)] shrink-0" />
              <span>
                <strong>Actionable Focus:</strong>{' '}
                {dashboard?.highlightOrder
                  ? `Order ${dashboard.highlightOrder.orderId} (${dashboard.highlightOrder.customerPoNo}) is currently ${dashboard.highlightOrder.status.toUpperCase()} in Plant ${dashboard.highlightOrder.plantId}.`
                  : 'All workflow queues operational.'}
              </span>
            </div>
            <div className="flex items-center gap-3">
              {dashboard?.highlightOrder && (
                <button
                  type="button"
                  onClick={() => onNavigate(`/app/orders/${dashboard.highlightOrder!.orderId}`)}
                  className="font-bold underline hover:opacity-80 flex items-center gap-1 cursor-pointer"
                >
                  Open Order <ArrowRight className="w-3.5 h-3.5" />
                </button>
              )}
              <button
                type="button"
                onClick={() => onNavigate('/app/approvals')}
                className="font-bold underline hover:opacity-80 flex items-center gap-1 cursor-pointer"
              >
                Approvals Inbox <ArrowRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </Card>

        {/* Dual Plant Comparison Card */}
        <Card className="flex flex-col gap-4">
          <div className="border-b border-[var(--border-line)] pb-3">
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Plant Capacity Comparison</h2>
            <p className="text-xs text-[var(--text-secondary)] mt-0.5">Chennai P01 vs. Noida P02</p>
          </div>

          <div className="flex flex-col gap-3">
            {(dashboard?.plantCapacity || []).map((pc) => (
              <div
                key={pc.plantId}
                className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] flex flex-col gap-1"
              >
                <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-primary)]">
                  <span>{pc.plantName} ({pc.plantId})</span>
                  <span className={pc.plantId === 'P01' ? 'text-[var(--brand-purple)]' : 'text-[var(--brand-blue)]'}>
                    {pc.utilizationPct}% Utilized
                  </span>
                </div>
                <div className="w-full bg-[var(--muted-fill)] h-2 rounded-full overflow-hidden">
                  <div
                    className={pc.plantId === 'P01' ? 'bg-[var(--brand-purple)] h-full' : 'bg-[var(--brand-blue)] h-full'}
                    style={{ width: `${pc.utilizationPct}%` }}
                  />
                </div>
                <span className="text-[10px] text-[var(--text-muted)]">
                  {pc.specialization}
                </span>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {/* Live Agentic Orchestration Pipeline */}
      <AgentPipelineDiagram pipeline={pipeline} onNavigate={onNavigate} />
    </div>
  );
};
