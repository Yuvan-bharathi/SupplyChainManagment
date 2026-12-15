import React, { useCallback, useEffect, useState } from 'react';
import {
  FileText,
  FileSpreadsheet,
  ShoppingCart,
  AlertTriangle,
  RefreshCw,
  ArrowRight,
  Clock,
  Sparkles,
  CheckCircle2,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { agentTriggersApi, inventoryApi, procurementApi } from '@/services/api/supplyChainApi';
import type { PurchaseRequisitionDto, RfqDto, ShortageDto } from '@/services/api/types';

export const ProcurementDashboardView: React.FC<{ onNavigate?: (route: string) => void }> = ({ onNavigate }) => {
  const { currentPlant, currentUser } = useAuth();
  const [prs, setPrs] = useState<PurchaseRequisitionDto[]>([]);
  const [rfqs, setRfqs] = useState<RfqDto[]>([]);
  const [pos, setPos] = useState<any[]>([]);
  const [shortages, setShortages] = useState<ShortageDto[]>([]);
  const [totalPrs, setTotalPrs] = useState(0);
  const [totalRfqs, setTotalRfqs] = useState(0);
  const [totalPos, setTotalPos] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [scanning, setScanning] = useState(false);
  const [scanMsg, setScanMsg] = useState<string | null>(null);

  const canScan =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('rfq.create') ||
    currentUser.permissions.includes('inventory.view');

  const loadAll = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [prRes, rfqRes, poRes, shRes] = await Promise.all([
        procurementApi.listRequisitions({ plantId: currentPlant, page: 1, limit: 10 }),
        procurementApi.listRfqs({ plantId: currentPlant, page: 1, limit: 10 }),
        procurementApi.listPurchaseOrders({ plantId: currentPlant, page: 1, limit: 10 }),
        inventoryApi.getShortages(currentPlant),
      ]);
      setPrs(prRes.items || []);
      setTotalPrs(prRes.pagination?.total || 0);
      setRfqs(rfqRes.items || []);
      setTotalRfqs(rfqRes.pagination?.total || 0);
      setPos(poRes.items || []);
      setTotalPos(poRes.pagination?.total || 0);
      setShortages(Array.isArray(shRes) ? shRes : []);
    } catch (err) {
      setLoadError(classifyApiError(err, 'Unable to load procurement dashboard.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const openPrCount = prs.filter((p) => p.status.toUpperCase() === 'OPEN').length;
  const openRfqCount = rfqs.filter((r) => r.status.toUpperCase() === 'OPEN').length;
  const pendingPoCount = pos.filter((p) => String(p.status || '').toLowerCase() === 'pending_approval').length;
  const openShortages = shortages.filter((s) => s.status === 'OPEN' || s.status === 'SOURCING_INITIATED');

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Procurement Command Center</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Live PR → RFQ → Supplier Quote → PO workload for Plant {currentPlant}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" icon={<RefreshCw className="w-3.5 h-3.5" />} onClick={() => void loadAll()} loading={loading}>
            Refresh
          </Button>
          {canScan && (
            <Button
              variant="secondary"
              size="sm"
              icon={<Sparkles className="w-3.5 h-3.5" />}
              loading={scanning}
              onClick={() => {
                setScanning(true);
                setScanMsg(null);
                void agentTriggersApi
                  .triggerShortageScan({ plantId: currentPlant, limit: 10 })
                  .then((res) => {
                    setScanMsg(
                      `AI Shortage Scan (${res.scanId}): ${res.shortagesDetected} shortage(s) detected, ${res.proposalsCreated} replenishment proposal(s) queued for human review.`,
                    );
                    return loadAll();
                  })
                  .catch((err: any) => {
                    setScanMsg(err?.message || 'Unable to run AI shortage scan.');
                  })
                  .finally(() => setScanning(false));
              }}
            >
              Detect Shortages &amp; Draft PRs
            </Button>
          )}
          <Button variant="primary" size="sm" onClick={() => onNavigate?.('/app/procurement/requisitions')}>
            Open Requisitions
          </Button>
        </div>
      </div>

      {scanMsg && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{scanMsg}</span>
        </div>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => void loadAll()} />
      ) : (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <Card className="cursor-pointer hover:border-[var(--brand-purple)]" onClick={() => onNavigate?.('/app/procurement/requisitions')}>
              <div className="flex items-center justify-between">
                <span className="text-xs text-[var(--text-secondary)]">Purchase Requisitions</span>
                <FileText className="w-4 h-4 text-[var(--brand-purple)]" />
              </div>
              <div className="text-2xl font-bold font-mono text-[var(--text-primary)] mt-1">{loading ? '...' : totalPrs}</div>
              <div className="text-[11px] text-[var(--text-muted)] mt-1">{openPrCount} open in recent page</div>
            </Card>

            <Card className="cursor-pointer hover:border-[var(--brand-purple)]" onClick={() => onNavigate?.('/app/procurement/rfqs')}>
              <div className="flex items-center justify-between">
                <span className="text-xs text-[var(--text-secondary)]">Active RFQs</span>
                <FileSpreadsheet className="w-4 h-4 text-[var(--brand-blue)]" />
              </div>
              <div className="text-2xl font-bold font-mono text-[var(--text-primary)] mt-1">{loading ? '...' : totalRfqs}</div>
              <div className="text-[11px] text-[var(--text-muted)] mt-1">{openRfqCount} open for quotes</div>
            </Card>

            <Card className="cursor-pointer hover:border-[var(--brand-purple)]" onClick={() => onNavigate?.('/app/procurement/purchase-orders')}>
              <div className="flex items-center justify-between">
                <span className="text-xs text-[var(--text-secondary)]">Purchase Orders</span>
                <ShoppingCart className="w-4 h-4 text-emerald-600" />
              </div>
              <div className="text-2xl font-bold font-mono text-[var(--text-primary)] mt-1">{loading ? '...' : totalPos}</div>
              <div className="text-[11px] text-amber-700 mt-1">{pendingPoCount} pending approval</div>
            </Card>

            <Card className="cursor-pointer hover:border-[var(--brand-purple)]" onClick={() => onNavigate?.('/app/inventory/shortages')}>
              <div className="flex items-center justify-between">
                <span className="text-xs text-[var(--text-secondary)]">Material Shortages</span>
                <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
              </div>
              <div className="text-2xl font-bold font-mono text-[var(--text-primary)] mt-1">{loading ? '...' : openShortages.length}</div>
              <div className="text-[11px] text-[var(--text-muted)] mt-1">{shortages.length} total alerts in Plant {currentPlant}</div>
            </Card>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card className="flex flex-col gap-3">
              <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2">
                <span className="text-sm font-bold text-[var(--text-primary)]">Recent Requisitions &amp; RFQs</span>
                <button
                  type="button"
                  onClick={() => onNavigate?.('/app/procurement/rfqs')}
                  className="text-xs text-[var(--brand-purple)] font-semibold inline-flex items-center gap-1 cursor-pointer"
                >
                  View RFQs <ArrowRight className="w-3 h-3" />
                </button>
              </div>
              {rfqs.length === 0 ? (
                <div className="text-xs text-[var(--text-muted)] py-4 text-center">No RFQs found for Plant {currentPlant}.</div>
              ) : (
                rfqs.slice(0, 5).map((r) => (
                  <div
                    key={r.id}
                    onClick={() => onNavigate?.(`/app/procurement/rfqs/${encodeURIComponent(r.id)}`)}
                    className="p-2.5 rounded-lg border border-[var(--border-line)] hover:bg-[var(--kg-bg-2)] flex items-center justify-between gap-2 cursor-pointer text-xs"
                  >
                    <div>
                      <div className="font-mono font-bold text-[var(--brand-purple)]">{r.rfqNumber}</div>
                      <div className="text-[11px] text-[var(--text-secondary)]">{r.materialName} ({r.targetQuantity.toLocaleString()} units)</div>
                    </div>
                    <Badge variant={r.status.toUpperCase() === 'AWARDED' ? 'green' : 'blue'} size="sm">
                      {r.status}
                    </Badge>
                  </div>
                ))
              )}
            </Card>

            <Card className="flex flex-col gap-3">
              <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2">
                <span className="text-sm font-bold text-[var(--text-primary)]">Urgent Material Shortages</span>
                <button
                  type="button"
                  onClick={() => onNavigate?.('/app/inventory/shortages')}
                  className="text-xs text-[var(--brand-purple)] font-semibold inline-flex items-center gap-1 cursor-pointer"
                >
                  All Shortages <ArrowRight className="w-3 h-3" />
                </button>
              </div>
              {openShortages.length === 0 ? (
                <div className="text-xs text-[var(--text-muted)] py-4 text-center">No open material shortages in Plant {currentPlant}.</div>
              ) : (
                openShortages.slice(0, 5).map((s) => (
                  <div key={s.id} className="p-2.5 rounded-lg border border-[var(--border-line)] flex items-center justify-between gap-2 text-xs">
                    <div>
                      <div className="font-semibold text-[var(--text-primary)]">{s.materialName}</div>
                      <div className="text-[11px] text-[var(--text-muted)] inline-flex items-center gap-1">
                        <Clock className="w-3 h-3" /> Need by {s.shortageDate} &bull; Order {s.orderId}
                      </div>
                    </div>
                    <Badge variant="orange" size="sm">
                      -{s.deficitQuantity.toLocaleString()} {s.uom}
                    </Badge>
                  </div>
                ))
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
};
