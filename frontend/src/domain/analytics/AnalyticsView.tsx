import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { analyticsApi } from '@/services/api/supplyChainApi';
import type { AnalyticsOverviewDto, ReconciliationReportDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import {
  AlertTriangle,
  BarChart3,
  Bot,
  CheckCircle2,
  PackageCheck,
  ShieldAlert,
  Truck,
  Users2,
} from 'lucide-react';

export const AnalyticsView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const [data, setData] = useState<AnalyticsOverviewDto | null>(null);
  const [reconciliation, setReconciliation] = useState<ReconciliationReportDto | null>(null);
  const [reconError, setReconError] = useState<ClassifiedApiError | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      setReconError(null);
      try {
        const [ovRes, recRes] = await Promise.allSettled([
          analyticsApi.getOverview(currentPlant),
          analyticsApi.getReconciliation(currentPlant),
        ]);
        if (!active) return;

        if (ovRes.status === 'fulfilled') {
          setData(ovRes.value);
        } else {
          setData(null);
          setLoadError(classifyApiError(ovRes.reason, 'Unable to load analytics overview.'));
        }

        if (recRes.status === 'fulfilled') {
          setReconciliation(recRes.value);
        } else {
          setReconciliation(null);
          setReconError(classifyApiError(recRes.reason, 'Unable to load reconciliation report.'));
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
            Live cross-domain KPI rollups and read-only reconciliation for Plant {currentPlant}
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
                {data?.agents.groundingPassedPct ?? 0}%
              </div>
              <span className="text-[11px] text-[var(--text-muted)]">
                {data?.agents.totalLlmCalls ?? 0} verified LLM calls
              </span>
            </Card>
          </div>

          {/* Procurement, Budgets & Cycle Counts */}
          {(data?.procurement || data?.budgets || data?.cycleCounts) && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <Card className="flex flex-col gap-1 text-xs">
                <div className="font-bold text-[var(--text-primary)]">Procurement & Inbound</div>
                <div className="text-lg font-bold text-[var(--brand-purple)]">
                  ₹{((data?.procurement?.totalPoValueInr ?? 0) / 100000).toFixed(1)}L
                </div>
                <div className="text-[var(--text-muted)]">
                  {data?.procurement?.openPos ?? 0} open / {data?.procurement?.totalPos ?? 0} POs •{' '}
                  {data?.procurement?.totalGrns ?? 0} GRNs
                </div>
              </Card>

              <Card className="flex flex-col gap-1 text-xs">
                <div className="font-bold text-[var(--text-primary)]">Budget Utilization</div>
                <div className="text-lg font-bold text-[var(--brand-blue)]">
                  {data?.budgets?.utilizationPct ?? 0}%
                </div>
                <div className="text-[var(--text-muted)]">
                  Spent ₹{((data?.budgets?.totalSpentInr ?? 0) / 100000).toFixed(1)}L of ₹
                  {((data?.budgets?.totalBudgetInr ?? 0) / 100000).toFixed(1)}L
                </div>
              </Card>

              <Card className="flex flex-col gap-1 text-xs">
                <div className="font-bold text-[var(--text-primary)]">Cycle Counts</div>
                <div className="text-lg font-bold text-[var(--text-primary)]">
                  {data?.cycleCounts?.totalCounts ?? 0} counts
                </div>
                <div className="text-[var(--text-muted)]">
                  {data?.cycleCounts?.varianceCount ?? 0} variances ({data?.cycleCounts?.unadjustedVarianceCount ?? 0}{' '}
                  unadjusted)
                </div>
              </Card>
            </div>
          )}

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
                  <h2 className="text-sm font-bold text-[var(--text-primary)]">Logistics Lifecycle & POD Status</h2>
                </div>
                <div className="grid grid-cols-3 gap-2.5 text-xs">
                  <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                    <div className="text-[var(--text-muted)]">Pending Booking</div>
                    <div className="text-base font-bold">{data?.logistics.pendingBooking ?? 0}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                    <div className="text-[var(--text-muted)]">Booked</div>
                    <div className="text-base font-bold text-[var(--brand-purple)]">{data?.logistics.booked ?? 0}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                    <div className="text-[var(--text-muted)]">In Transit</div>
                    <div className="text-base font-bold text-[#2563eb]">{data?.logistics.inTransit ?? 0}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                    <div className="text-[var(--text-muted)]">Delivered</div>
                    <div className="text-base font-bold text-emerald-700">{data?.logistics.delivered ?? 0}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                    <div className="text-[var(--text-muted)]">Failed / Disputed</div>
                    <div className="text-base font-bold text-red-700">
                      {(data?.logistics.failedDelivery ?? 0) + (data?.logistics.podDisputed ?? 0)}
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                    <div className="text-[var(--text-muted)]">Cancelled / Rejected</div>
                    <div className="text-base font-bold text-[var(--text-secondary)]">
                      {(data?.logistics.cancelled ?? 0) + (data?.logistics.rejected ?? 0)}
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200">
                    <div className="text-emerald-800">Verified PODs</div>
                    <div className="text-base font-bold text-emerald-900">{data?.logistics.podsVerified ?? 0}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200">
                    <div className="text-amber-800">Disputed PODs</div>
                    <div className="text-base font-bold text-amber-900">{data?.logistics.podsDisputed ?? 0}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                    <div className="text-[var(--text-muted)]">PODs Pending</div>
                    <div className="text-base font-bold">{data?.logistics.podsPending ?? 0}</div>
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
                    <div className="text-sm font-bold text-[var(--brand-purple)]">
                      ₹{(data?.agents.totalCostInr ?? 0).toLocaleString()}
                    </div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">Avg Latency</div>
                    <div className="text-sm font-bold">{data?.agents.avgLatencyMs ?? 0} ms</div>
                  </div>
                </div>
              </Card>
            </div>
          </div>

          {/* Cross-Domain Reconciliation Report */}
          <Card className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-line)] pb-3">
              <div className="flex items-center gap-2">
                <PackageCheck className="w-4 h-4 text-[var(--brand-purple)]" />
                <h2 className="text-sm font-bold text-[var(--text-primary)]">
                  Cross-Domain Inventory & Operations Reconciliation
                </h2>
              </div>
              {reconciliation && (
                <Badge variant={reconciliation.healthy ? 'green' : 'orange'} dot>
                  {reconciliation.healthy ? 'Healthy (0 Variances)' : 'Variances / Unverifiable Detected'}
                </Badge>
              )}
            </div>

            {reconError ? (
              <ApiErrorState error={reconError} compact />
            ) : reconciliation ? (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 text-xs">
                {/* 1. Physical Inventory Ledger */}
                <div className="p-3 rounded-lg border border-[var(--border-line)] flex flex-col gap-1.5">
                  <div className="font-bold flex items-center justify-between">
                    <span>Physical Inventory Ledger</span>
                    <Badge
                      variant={
                        reconciliation.inventoryLedger.unverifiableCount > 0 ||
                        reconciliation.inventoryLedger.varianceCount > 0
                          ? 'orange'
                          : 'green'
                      }
                      size="sm"
                    >
                      {reconciliation.inventoryLedger.reconciledCount} reconciled
                    </Badge>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    Variances: <strong>{reconciliation.inventoryLedger.varianceCount}</strong> • Unverifiable:{' '}
                    <strong>{reconciliation.inventoryLedger.unverifiableCount}</strong>
                  </div>
                  {reconciliation.inventoryLedger.unverifiableCount > 0 && (
                    <div className="text-[11px] text-amber-800 flex items-center gap-1">
                      <ShieldAlert className="w-3.5 h-3.5 shrink-0" />
                      Unsupported movement types flagged as unverifiable.
                    </div>
                  )}
                </div>

                {/* 2. In-Transit Stock */}
                <div className="p-3 rounded-lg border border-[var(--border-line)] flex flex-col gap-1.5">
                  <div className="font-bold flex items-center justify-between">
                    <span>In-Transit Stock</span>
                    <Badge
                      variant={
                        reconciliation.inTransit.varianceCount > 0 || reconciliation.inTransit.unverifiableCount > 0
                          ? 'orange'
                          : 'green'
                      }
                      size="sm"
                    >
                      {reconciliation.inTransit.reconciledCount} reconciled
                    </Badge>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    Stock In-Transit: <strong>{reconciliation.inTransit.totalStockInTransitQty}</strong> • Expected
                    Transfers: <strong>{reconciliation.inTransit.totalExpectedTransferInTransitQty}</strong>
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Variances: {reconciliation.inTransit.varianceCount} • Unverifiable:{' '}
                    {reconciliation.inTransit.unverifiableCount}
                  </div>
                </div>

                {/* 3. Hard vs Soft Reservations */}
                <div className="p-3 rounded-lg border border-[var(--border-line)] flex flex-col gap-1.5">
                  <div className="font-bold flex items-center justify-between">
                    <span>Reservations (Hard vs Soft)</span>
                    <Badge variant={reconciliation.reservations.mismatchCount > 0 ? 'red' : 'green'} size="sm">
                      {reconciliation.reservations.mismatchCount} mismatches
                    </Badge>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    Hard Reserved: <strong>{reconciliation.reservations.totalHardReservedQty}</strong> (
                    {reconciliation.reservations.matchedCount} matched)
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Soft Commitments: {reconciliation.reservations.totalSoftReservedQty} (
                    {reconciliation.reservations.softReservationCount} records)
                  </div>
                </div>

                {/* 4. PO vs GRN */}
                <div className="p-3 rounded-lg border border-[var(--border-line)] flex flex-col gap-1.5">
                  <div className="font-bold flex items-center justify-between">
                    <span>Inbound PO vs GRN</span>
                    <Badge variant={reconciliation.inboundPoGrn.overReceivedCount > 0 ? 'orange' : 'blue'} size="sm">
                      {reconciliation.inboundPoGrn.totalPoLines} PO lines
                    </Badge>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    Ordered: <strong>{reconciliation.inboundPoGrn.totals.orderedQty}</strong> • Received:{' '}
                    <strong>{reconciliation.inboundPoGrn.totals.receivedQty}</strong>
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Accepted: {reconciliation.inboundPoGrn.totals.acceptedQty} • Rejected:{' '}
                    {reconciliation.inboundPoGrn.totals.rejectedQty} • Quarantined:{' '}
                    {reconciliation.inboundPoGrn.totals.quarantinedQty}
                  </div>
                </div>

                {/* 5. Order -> Shipment -> POD */}
                <div className="p-3 rounded-lg border border-[var(--border-line)] flex flex-col gap-1.5">
                  <div className="font-bold flex items-center justify-between">
                    <span>Order → Shipment → POD</span>
                    <Badge
                      variant={
                        reconciliation.outboundOrderShipment.overShippedCount > 0 ||
                        reconciliation.outboundOrderShipment.deliveredWithoutVerifiedPod.length > 0
                          ? 'red'
                          : 'green'
                      }
                      size="sm"
                    >
                      {reconciliation.outboundOrderShipment.disputedPodsCount} disputed PODs
                    </Badge>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    Under-shipped: <strong>{reconciliation.outboundOrderShipment.underShippedCount}</strong> •
                    Over-shipped: <strong>{reconciliation.outboundOrderShipment.overShippedCount}</strong>
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Cancelled Shp: {reconciliation.outboundOrderShipment.cancelledShipmentsCount} • Delivered w/o POD:{' '}
                    {reconciliation.outboundOrderShipment.deliveredWithoutVerifiedPod.length}
                  </div>
                </div>

                {/* 6. Cycle Counts & Budgets */}
                <div className="p-3 rounded-lg border border-[var(--border-line)] flex flex-col gap-1.5">
                  <div className="font-bold flex items-center justify-between">
                    <span>Cycle Counts & Budgets</span>
                    <Badge
                      variant={
                        reconciliation.cycleCountsAndBudgets.budgetBalanceMismatchCount > 0 ? 'red' : 'green'
                      }
                      size="sm"
                    >
                      {reconciliation.cycleCountsAndBudgets.budgetBalanceMismatchCount} budget mismatches
                    </Badge>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    Unadjusted Cycle Counts:{' '}
                    <strong>{reconciliation.cycleCountsAndBudgets.unadjustedCycleCountCount}</strong>
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Generated: {reconciliation.generatedAt}
                  </div>
                </div>
              </div>
            ) : (
              <div className="text-xs text-[var(--text-muted)]">No reconciliation data available.</div>
            )}
          </Card>
        </>
      )}
    </div>
  );
};
