import React, { useCallback, useEffect, useState } from 'react';
import { DocumentCenterPanel } from '@/components/documents/DocumentCenterPanel';
import {
  PackageCheck,
  Boxes,
  ClipboardList,
  ArrowLeftRight,
  ClipboardCheck,
  Package,
  AlertTriangle,
  BarChart3,
  RefreshCw,
  Search,
  CheckCircle2,
  Clock,
  Plus,
  Sparkles,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { agentTriggersApi, inboundApi, inventoryApi, logisticsApi, procurementApi, warehouseApi } from '@/services/api/supplyChainApi';
import type { InboundReceiptDto, InventorySummaryDto, ShortageDto } from '@/services/api/types';

function useWarehouseInventory(plantId?: string) {
  const [items, setItems] = useState<InventorySummaryDto[]>([]);
  const [shortages, setShortages] = useState<ShortageDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [inv, sh] = await Promise.all([
        inventoryApi.getSummary(plantId, true),
        inventoryApi.getShortages(plantId),
      ]);
      setItems(Array.isArray(inv) ? inv : []);
      setShortages(Array.isArray(sh) ? sh : []);
    } catch (err) {
      setItems([]);
      setShortages([]);
      setError(classifyApiError(err, 'Unable to load warehouse inventory.'));
    } finally {
      setLoading(false);
    }
  }, [plantId]);

  useEffect(() => {
    void load();
  }, [load]);

  return { items, shortages, loading, error, reload: load };
}

function stockStatusLabel(item: InventorySummaryDto): string {
  if (item.currentNetAvailable <= 0) return 'Critical';
  if (item.reorderPoint > 0 && item.currentNetAvailable < item.reorderPoint) return 'Low Stock';
  return 'Healthy';
}

/* ============================================================================
 * PAGE 1: WAREHOUSE COMMAND CENTER
 * ==========================================================================*/
export const WarehouseCommandCenterView: React.FC = () => {
  const { currentPlant } = useAuth();
  const { items, shortages, loading, error, reload } = useWarehouseInventory(currentPlant);
  const [pendingReceiptsCount, setPendingReceiptsCount] = useState<number>(0);
  const [receiptsLoading, setReceiptsLoading] = useState<boolean>(true);

  const loadPendingReceipts = useCallback(async () => {
    setReceiptsLoading(true);
    try {
      const res = await inboundApi.listReceipts({ plantId: currentPlant, page: 1, limit: 50 });
      const list = res?.items || [];
      setPendingReceiptsCount(
        list.filter((r) => r.qmsDisposition === 'QUARANTINE' && !r.quarantineReleased).length,
      );
    } catch {
      setPendingReceiptsCount(0);
    } finally {
      setReceiptsLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    void loadPendingReceipts();
  }, [loadPendingReceipts]);

  const availableUnits = items.reduce((s, i) => s + i.currentNetAvailable, 0);
  const reservedUnits = items.reduce((s, i) => s + i.buckets.reserved, 0);
  const qualityHoldUnits = items.reduce((s, i) => s + i.buckets.qualityHeld, 0);
  const lowStockCount = items.filter((i) => i.currentNetAvailable > 0 && i.reorderPoint > 0 && i.currentNetAvailable < i.reorderPoint).length;
  const stockoutCount = items.filter((i) => i.currentNetAvailable <= 0).length;

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Warehouse Command Center</h1>
          <p className="text-xs text-slate-500">Live inventory availability, inbound quarantine holds, and shortage readiness for {currentPlant || 'All Plants'}</p>
        </div>
        <button
          onClick={() => {
            void reload();
            void loadPendingReceipts();
          }}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-semibold hover:bg-slate-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading || receiptsLoading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {error && <ApiErrorState error={error} onRetry={reload} />}

      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3">
        {[
          { label: 'Total Inventory Items', value: items.length, icon: Boxes, color: 'text-violet-700 bg-violet-50' },
          { label: 'Net Available', value: availableUnits.toLocaleString(), icon: CheckCircle2, color: 'text-emerald-700 bg-emerald-50' },
          { label: 'Low Stock Items', value: lowStockCount, icon: AlertTriangle, color: 'text-amber-700 bg-amber-50' },
          { label: 'Quarantined GRNs', value: pendingReceiptsCount, icon: PackageCheck, color: 'text-blue-700 bg-blue-50' },
          { label: 'Reserved Stock', value: reservedUnits.toLocaleString(), icon: ClipboardList, color: 'text-indigo-700 bg-indigo-50' },
          { label: 'Stockout Risk', value: stockoutCount, icon: AlertTriangle, color: 'text-rose-700 bg-rose-50' },
          { label: 'Quality Hold Stock', value: qualityHoldUnits.toLocaleString(), icon: Clock, color: 'text-slate-700 bg-slate-100' },
        ].map((kpi) => {
          const Icon = kpi.icon;
          return (
            <Card key={kpi.label} className="p-3 bg-white space-y-1.5">
              <div className={`w-7 h-7 rounded-lg flex items-center justify-center ${kpi.color}`}><Icon className="w-4 h-4" /></div>
              <div className="text-[11px] text-slate-500">{kpi.label}</div>
              <div className="text-lg font-bold text-slate-900">{loading ? '...' : kpi.value}</div>
            </Card>
          );
        })}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-8 p-4 bg-white space-y-3 overflow-x-auto">
          <h2 className="text-sm font-bold text-slate-900">Live Warehouse Inventory Snapshot</h2>
          {loading ? (
            <GearLoader compact label="Loading live inventory..." />
          ) : items.length === 0 ? (
            <div className="py-8 text-center text-slate-400">No inventory stock records found for this plant.</div>
          ) : (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                  <th className="py-2 px-2">Code</th>
                  <th className="py-2 px-2">Material</th>
                  <th className="py-2 px-2">Plant</th>
                  <th className="py-2 px-2">Net Available</th>
                  <th className="py-2 px-2">Reserved</th>
                  <th className="py-2 px-2">Quality Hold</th>
                  <th className="py-2 px-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {items.map((item) => {
                  const status = stockStatusLabel(item);
                  return (
                    <tr key={`${item.plantId}:${item.materialId}`} className="hover:bg-slate-50">
                      <td className="py-2 px-2 font-mono font-semibold text-violet-700">{item.materialCode}</td>
                      <td className="py-2 px-2 font-medium text-slate-800">{item.materialName}</td>
                      <td className="py-2 px-2 text-slate-600">{item.plantId}</td>
                      <td className="py-2 px-2 font-semibold text-slate-900">{item.currentNetAvailable} {item.unit}</td>
                      <td className="py-2 px-2 text-slate-600">{item.buckets.reserved} {item.unit}</td>
                      <td className="py-2 px-2 text-slate-600">{item.buckets.qualityHeld} {item.unit}</td>
                      <td className="py-2 px-2">
                        <Badge variant={status === 'Critical' ? 'red' : status === 'Low Stock' ? 'orange' : 'green'}>{status}</Badge>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </Card>

        <Card className="lg:col-span-4 p-4 bg-white space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Live Shortage &amp; Hold Alerts</h2>
          {shortages.length === 0 && items.every((i) => i.buckets.qualityHeld === 0) ? (
            <div className="py-6 text-center text-slate-400">No active shortages or quality holds.</div>
          ) : (
            <div className="space-y-2.5">
              {shortages.slice(0, 4).map((sh) => (
                <div key={sh.id} className="p-3 rounded-lg border border-rose-200 bg-rose-50/60 space-y-1">
                  <div className="font-semibold text-rose-900">{sh.alertType.toUpperCase()} · {sh.materialId}</div>
                  <p className="text-rose-700">
                    {sh.materialName} — Deficit {sh.deficitQuantity} {sh.uom} (Order {sh.orderId}, Plant {sh.plantId}).
                  </p>
                </div>
              ))}
              {items
                .filter((i) => i.buckets.qualityHeld > 0)
                .slice(0, 3)
                .map((i) => (
                  <div key={`qh-${i.plantId}-${i.materialId}`} className="p-3 rounded-lg border border-amber-200 bg-amber-50/60 space-y-1">
                    <div className="font-semibold text-amber-900">Quality Hold · {i.materialCode}</div>
                    <p className="text-amber-700">
                      {i.materialName} has {i.buckets.qualityHeld} {i.unit} in QC quarantine at {i.plantId}.
                    </p>
                  </div>
                ))}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
};

/* ============================================================================
 * PAGE 2: MATERIAL RECEIVING & GRN
 * ==========================================================================*/
export const MaterialReceivingGRNView: React.FC = () => {
  const { currentUser, currentPlant } = useAuth();
  const [receipts, setReceipts] = useState<InboundReceiptDto[]>([]);
  const [poOptions, setPoOptions] = useState<Array<{ poId: string; supplierName: string; plantId: string; status: string }>>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [releasingId, setReleasingId] = useState<string | null>(null);
  const [ncrSummary, setNcrSummary] = useState<{ failedQcCount: number; openCapaCount: number; ncrs: any[] } | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [poId, setPoId] = useState('');
  const [receivedQty, setReceivedQty] = useState('100');
  const [rejectedQty, setRejectedQty] = useState('0');
  const [qcResult, setQcResult] = useState<'pass' | 'conditional' | 'fail'>('pass');

  const canRecordGrn =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('grn.record') ||
    currentUser.role === 'Warehouse / Receiving User' ||
    currentUser.role === 'Supply Chain Manager';

  const canReleaseQms =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('quality_handoff.request') ||
    currentUser.role === 'Quality User' ||
    currentUser.role === 'Supply Chain Manager';

  const loadData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [recRes, poRes] = await Promise.all([
        inboundApi.listReceipts({ plantId: currentPlant, page, limit: 20 }),
        procurementApi.listPurchaseOrders({ plantId: currentPlant, page: 1, limit: 50 }).catch(() => ({ items: [] })),
      ]);
      setReceipts(recRes?.items || []);
      setTotalPages(Math.max(1, recRes?.pagination?.totalPages || 1));
      const pos = (poRes?.items || []).map((po: any) => ({
        poId: String(po.po_id || po.id || ''),
        supplierName: String(po.supplierName || po.supplier_id || ''),
        plantId: String(po.plant_id || ''),
        status: String(po.status || ''),
      })).filter((p: any) => p.poId);
      setPoOptions(pos);
      setPoId((prev) => prev || pos[0]?.poId || '');
      inboundApi
        .listNcrDrafts(currentPlant)
        .then((res) => {
          const drafts = (res?.ncrs || []).filter((n) => n.status === 'DRAFT');
          setNcrSummary({ failedQcCount: 0, openCapaCount: 0, ncrs: drafts });
        })
        .catch(() => setNcrSummary(null));
    } catch (err) {
      setReceipts([]);
      setLoadError(classifyApiError(err, 'Unable to load inbound GRN receipts.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant, page]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleRecordGrn = async (e: React.FormEvent) => {
    e.preventDefault();
    setActionError(null);
    setFeedback(null);
    const qty = Number(receivedQty);
    const rej = Number(rejectedQty || 0);
    if (!poId.trim() || !Number.isFinite(qty) || qty <= 0) {
      setActionError('Valid Purchase Order ID and positive received quantity are required.');
      return;
    }
    setSubmitting(true);
    try {
      const created = await inboundApi.recordReceipt({
        poId: poId.trim(),
        plantId: currentPlant,
        receivedQty: qty,
        rejectedQty: rej,
        qcResult,
      });
      setFeedback(`Recorded ${created.grnNumber} for ${created.poNumber} (QMS: ${created.qmsDisposition}).`);
      setShowCreateForm(false);
      await loadData();
    } catch (err) {
      setActionError(formatMutationError(err, 'Unable to record GRN receipt.'));
    } finally {
      setSubmitting(false);
    }
  };

  const handleReleaseQuarantine = async (grnId: string) => {
    setReleasingId(grnId);
    setActionError(null);
    setFeedback(null);
    try {
      const res = await inboundApi.releaseQuarantine(grnId);
      setFeedback(`Quarantine released for ${grnId} (${res?.releasedQty ?? 0} units moved to usable stock).`);
      await loadData();
    } catch (err) {
      setActionError(formatMutationError(err, 'Unable to release quarantine hold.'));
    } finally {
      setReleasingId(null);
    }
  };

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Material Receiving &amp; GRN</h1>
          <p className="text-xs text-slate-500">Record Purchase Order receipts, inspect QC dispositions, and release QMS quarantine holds</p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void loadData()}>
            <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          {canRecordGrn && (
            <Button variant="primary" size="sm" onClick={() => setShowCreateForm((v) => !v)}>
              <Plus className="w-3.5 h-3.5 mr-1" />
              Record GRN
            </Button>
          )}
        </div>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={loadData} />}
      {actionError && <div className="p-3 rounded-lg border border-rose-200 bg-rose-50 text-rose-800">{actionError}</div>}
      {feedback && <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-800">{feedback}</div>}

      {ncrSummary && ncrSummary.ncrs.length > 0 && (
        <div className="p-3 rounded-lg border border-amber-200 bg-amber-50 flex flex-wrap items-center justify-between gap-2 text-amber-900">
          <div>
            <strong>Quality NCR Drafts:</strong> {ncrSummary.ncrs.length} DRAFT NCR(s) assigned to Quality User for rejected GRN lines (awaiting Quality verdict; nothing sent to supplier).
          </div>
        </div>
      )}

      {showCreateForm && (
        <Card className="p-4 bg-white space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Post Goods Receipt Note (GRN)</h2>
          <form onSubmit={handleRecordGrn} className="grid grid-cols-1 sm:grid-cols-5 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Purchase Order</label>
              {poOptions.length > 0 ? (
                <select value={poId} onChange={(e) => setPoId(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200 bg-white">
                  {poOptions.map((po) => (
                    <option key={po.poId} value={po.poId}>
                      {po.poId} · {po.supplierName} ({po.status})
                    </option>
                  ))}
                </select>
              ) : (
                <input type="text" value={poId} onChange={(e) => setPoId(e.target.value)} placeholder="PO-000001" className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
              )}
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Received Qty</label>
              <input type="number" min="1" step="any" value={receivedQty} onChange={(e) => setReceivedQty(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Rejected Qty</label>
              <input type="number" min="0" step="any" value={rejectedQty} onChange={(e) => setRejectedQty(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">QC Result</label>
              <select value={qcResult} onChange={(e) => setQcResult(e.target.value as 'pass' | 'conditional' | 'fail')} className="w-full px-2.5 py-1.5 rounded border border-slate-200 bg-white">
                <option value="pass">Pass (Usable Stock)</option>
                <option value="conditional">Conditional (Quarantine Hold)</option>
                <option value="fail">Fail (Rejected)</option>
              </select>
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm" disabled={submitting}>
                {submitting ? 'Posting...' : 'Submit GRN'}
              </Button>
              <Button type="button" variant="secondary" size="sm" onClick={() => setShowCreateForm(false)}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        {[
          { label: 'Total GRNs Loaded', value: receipts.length },
          { label: 'QMS Pass', value: receipts.filter((r) => r.qmsDisposition === 'PASS').length },
          { label: 'In Quarantine', value: receipts.filter((r) => r.qmsDisposition === 'QUARANTINE' && !r.quarantineReleased).length },
          { label: 'Discrepancy / Fail', value: receipts.filter((r) => r.qmsDisposition === 'FAIL' || r.discrepancyQty > 0).length },
        ].map((k) => (
          <Card key={k.label} className="p-3 bg-white">
            <div className="text-slate-500">{k.label}</div>
            <div className="text-xl font-bold text-slate-900 mt-1">{loading ? '...' : k.value}</div>
          </Card>
        ))}
      </div>

      <Card className="p-4 bg-white overflow-x-auto">
        {loading ? (
          <GearLoader compact label="Loading GRN receipts..." />
        ) : receipts.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No Goods Receipt Notes recorded for {currentPlant || 'this plant'} yet.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">GRN #</th>
                <th className="py-2 px-2">PO Number</th>
                <th className="py-2 px-2">Supplier</th>
                <th className="py-2 px-2">Received Qty</th>
                <th className="py-2 px-2">Discrepancy</th>
                <th className="py-2 px-2">Plant</th>
                <th className="py-2 px-2">QMS</th>
                <th className="py-2 px-2">Status</th>
                <th className="py-2 px-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {receipts.map((r) => (
                <tr key={r.id} className="hover:bg-slate-50">
                  <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{r.grnNumber}</td>
                  <td className="py-2.5 px-2 font-semibold">{r.poNumber}</td>
                  <td className="py-2.5 px-2">{r.supplierName}</td>
                  <td className="py-2.5 px-2 font-semibold">{r.receivedQty}</td>
                  <td className="py-2.5 px-2">{r.discrepancyQty}</td>
                  <td className="py-2.5 px-2">{r.plantId}</td>
                  <td className="py-2.5 px-2">
                    <Badge variant={r.qmsDisposition === 'PASS' ? 'green' : r.qmsDisposition === 'FAIL' ? 'red' : 'orange'}>
                      {r.qmsDisposition}
                    </Badge>
                  </td>
                  <td className="py-2.5 px-2 text-slate-600">{r.status}</td>
                  <td className="py-2.5 px-2">
                    {r.qmsDisposition === 'QUARANTINE' && !r.quarantineReleased && canReleaseQms ? (
                      <button
                        onClick={() => void handleReleaseQuarantine(r.id)}
                        disabled={releasingId === r.id}
                        className="px-2.5 py-1 rounded bg-emerald-600 text-white font-semibold hover:bg-emerald-700 disabled:opacity-50"
                      >
                        {releasingId === r.id ? 'Releasing...' : 'Release QMS'}
                      </button>
                    ) : r.quarantineReleased ? (
                      <span className="text-emerald-600 font-semibold">Released</span>
                    ) : (
                      <span className="text-slate-500">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {totalPages > 1 && (
          <div className="flex items-center justify-between pt-3 mt-3 border-t border-slate-100">
            <span className="text-slate-500">Page {page} of {totalPages}</span>
            <div className="flex gap-2">
              <Button variant="secondary" size="sm" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>Previous</Button>
              <Button variant="secondary" size="sm" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>Next</Button>
            </div>
          </div>
        )}
      </Card>

      <DocumentCenterPanel
        docType="goods_receipt_note"
        entityId="*"
        title="GRN & Rejection Debit Note Documents (Document Agent)"
        allowGenerate={false}
      />
    </div>
  );
};

/* ============================================================================
 * PAGE 3: INVENTORY & STOCK MANAGEMENT
 * ==========================================================================*/
export const WarehouseInventoryView: React.FC = () => {
  const { currentPlant } = useAuth();
  const { items, loading, error, reload } = useWarehouseInventory(currentPlant);
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<InventorySummaryDto | null>(null);

  const filtered = items.filter(
    (i) =>
      i.materialCode.toLowerCase().includes(search.toLowerCase()) ||
      i.materialName.toLowerCase().includes(search.toLowerCase()) ||
      i.plantId.toLowerCase().includes(search.toLowerCase()),
  );

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Inventory &amp; Stock Management</h1>
          <p className="text-xs text-slate-500">Monitor material availability, stock buckets, and warehouse balances</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search material code or name"
              className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs"
            />
          </div>
          <button onClick={() => void reload()} className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white font-semibold text-slate-700 hover:bg-slate-50">
            Refresh
          </button>
        </div>
      </div>

      {error && <ApiErrorState error={error} onRetry={reload} />}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className={`${selected ? 'lg:col-span-8' : 'lg:col-span-12'} p-4 bg-white overflow-x-auto`}>
          {loading ? (
            <GearLoader compact label="Loading stock balances..." />
          ) : filtered.length === 0 ? (
            <div className="py-8 text-center text-slate-400">No matching inventory records found.</div>
          ) : (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                  <th className="py-2 px-2">Material Code</th>
                  <th className="py-2 px-2">Material Name</th>
                  <th className="py-2 px-2">Category</th>
                  <th className="py-2 px-2">Plant</th>
                  <th className="py-2 px-2">Locations</th>
                  <th className="py-2 px-2">On Hand</th>
                  <th className="py-2 px-2">Reserved</th>
                  <th className="py-2 px-2">Net Available</th>
                  <th className="py-2 px-2">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filtered.map((row) => {
                  const status = stockStatusLabel(row);
                  return (
                    <tr key={`${row.plantId}:${row.materialId}`} onClick={() => setSelected(row)} className="hover:bg-slate-50 cursor-pointer">
                      <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{row.materialCode}</td>
                      <td className="py-2.5 px-2 font-medium text-slate-800">{row.materialName}</td>
                      <td className="py-2.5 px-2 text-slate-600">{row.category}</td>
                      <td className="py-2.5 px-2 text-slate-600">{row.plantId}</td>
                      <td className="py-2.5 px-2 text-slate-600">{row.locationsCount}</td>
                      <td className="py-2.5 px-2 font-semibold">{row.buckets.grossPhysicalOnHand} {row.unit}</td>
                      <td className="py-2.5 px-2 text-slate-600">{row.buckets.reserved}</td>
                      <td className="py-2.5 px-2 font-bold text-slate-900">{row.currentNetAvailable}</td>
                      <td className="py-2.5 px-2">
                        <Badge variant={status === 'Critical' ? 'red' : status === 'Low Stock' ? 'orange' : 'green'}>{status}</Badge>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </Card>

        {selected && (
          <Card className="lg:col-span-4 p-4 bg-white space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-slate-900">{selected.materialCode}</h2>
              <button onClick={() => setSelected(null)} className="text-slate-400 hover:text-slate-700 font-bold">✕</button>
            </div>
            <div className="text-sm font-semibold text-slate-800">{selected.materialName}</div>
            <div className="grid grid-cols-2 gap-2 pt-2 border-t border-slate-100">
              <div><span className="text-slate-400">Plant:</span> <span className="font-semibold">{selected.plantId}</span></div>
              <div><span className="text-slate-400">On Hand:</span> <span className="font-semibold">{selected.buckets.grossPhysicalOnHand} {selected.unit}</span></div>
              <div><span className="text-slate-400">Allocated:</span> <span className="font-semibold">{selected.buckets.allocated} {selected.unit}</span></div>
              <div><span className="text-slate-400">Reserved:</span> <span className="font-semibold">{selected.buckets.reserved} {selected.unit}</span></div>
              <div><span className="text-slate-400">Blocked:</span> <span className="font-semibold">{selected.buckets.blocked} {selected.unit}</span></div>
              <div><span className="text-slate-400">Quality Hold:</span> <span className="font-semibold">{selected.buckets.qualityHeld} {selected.unit}</span></div>
              <div><span className="text-slate-400">Safety Stock:</span> <span className="font-semibold">{selected.buckets.safetyStock} {selected.unit}</span></div>
              <div><span className="text-slate-400">Net Available:</span> <span className="font-bold text-emerald-700">{selected.currentNetAvailable} {selected.unit}</span></div>
            </div>
          </Card>
        )}
      </div>
    </div>
  );
};

/* ============================================================================
 * PAGE 4: MATERIAL ISSUE & PRODUCTION REQUESTS
 * ==========================================================================*/
export const MaterialIssueRequestsView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const { items, shortages, loading, error, reload } = useWarehouseInventory(currentPlant);
  const [materialId, setMaterialId] = useState('');
  const [quantity, setQuantity] = useState('10');
  const [workOrderId, setWorkOrderId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const canIssue =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('grn.record') ||
    currentUser.role === 'Warehouse / Receiving User' ||
    currentUser.role === 'Supply Chain Manager';

  const handleIssue = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetMat = materialId || items[0]?.materialId || '';
    const qty = Number(quantity);
    if (!targetMat || !Number.isFinite(qty) || qty <= 0) {
      setActionError('Valid material and positive issue quantity are required.');
      return;
    }
    setSubmitting(true);
    setFeedback(null);
    setActionError(null);
    try {
      const res = await warehouseApi.issueMaterial({
        materialId: targetMat,
        quantity: qty,
        plantId: currentPlant,
        workOrderId: workOrderId.trim() || undefined,
      });
      setFeedback(`Issued ${res.issuedQty} of ${res.materialId} (${res.movementId}); remaining on-hand: ${res.remainingOnHand}.`);
      await reload();
    } catch (err) {
      setActionError(formatMutationError(err, 'Unable to issue material to production.'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Material Issue &amp; Production Readiness</h1>
          <p className="text-xs text-slate-500">Issue stock to production work orders and monitor component shortages</p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void reload()}>
          <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>
      {error && <ApiErrorState error={error} onRetry={reload} />}
      {actionError && <div className="p-3 rounded-lg border border-rose-200 bg-rose-50 text-rose-800">{actionError}</div>}
      {feedback && <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-800">{feedback}</div>}

      {canIssue && items.length > 0 && (
        <Card className="p-4 bg-white">
          <form onSubmit={handleIssue} className="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Material</label>
              <select
                value={materialId || items[0]?.materialId || ''}
                onChange={(e) => setMaterialId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded border border-slate-200 bg-white"
              >
                {items.map((i) => (
                  <option key={i.materialId} value={i.materialId}>
                    {i.materialCode} · {i.materialName} (On-hand: {i.buckets.grossPhysicalOnHand})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Issue Qty</label>
              <input type="number" min="1" step="any" value={quantity} onChange={(e) => setQuantity(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Work Order Ref</label>
              <input type="text" value={workOrderId} onChange={(e) => setWorkOrderId(e.target.value)} placeholder="WO-0001 (optional)" className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <Button type="submit" variant="primary" size="sm" disabled={submitting}>
              {submitting ? 'Issuing...' : 'Issue Material'}
            </Button>
          </form>
        </Card>
      )}
      <Card className="p-4 bg-white overflow-x-auto">
        {loading ? (
          <GearLoader compact label="Loading material allocations..." />
        ) : items.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No material allocation data found.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">Material</th>
                <th className="py-2 px-2">Plant</th>
                <th className="py-2 px-2">Allocated</th>
                <th className="py-2 px-2">Net Available</th>
                <th className="py-2 px-2">Active Shortages</th>
                <th className="py-2 px-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((r) => {
                const matShortages = shortages.filter((s) => s.materialId === r.materialId);
                return (
                  <tr key={`${r.plantId}:${r.materialId}`} className="hover:bg-slate-50">
                    <td className="py-2.5 px-2 font-medium">{r.materialCode} · {r.materialName}</td>
                    <td className="py-2.5 px-2">{r.plantId}</td>
                    <td className="py-2.5 px-2 font-semibold">{r.buckets.allocated} {r.unit}</td>
                    <td className="py-2.5 px-2">{r.currentNetAvailable} {r.unit}</td>
                    <td className="py-2.5 px-2">{matShortages.length}</td>
                    <td className="py-2.5 px-2">
                      <Badge variant={matShortages.length > 0 ? 'red' : r.currentNetAvailable > 0 ? 'green' : 'orange'}>
                        {matShortages.length > 0 ? 'Shortage' : r.currentNetAvailable > 0 ? 'Ready to Issue' : 'Zero Net'}
                      </Badge>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 5: WAREHOUSE LOCATION & STOCK TRANSFERS
 * ==========================================================================*/
export const WarehouseTransfersView: React.FC = () => {
  const { currentUser, currentPlant } = useAuth();
  const [transfers, setTransfers] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const [showForm, setShowForm] = useState(false);
  const [materialId, setMaterialId] = useState('MAT-001');
  const [fromPlant, setFromPlant] = useState(currentPlant || 'P01');
  const [toPlant, setToPlant] = useState('P02');
  const [quantity, setQuantity] = useState('25');

  const canPropose =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('inventory.transfer.propose') ||
    currentUser.role === 'Supply Chain Manager';

  const canReceive =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('grn.record') ||
    currentUser.role === 'Warehouse / Receiving User' ||
    currentUser.role === 'Supply Chain Manager';

  const loadTransfers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await inventoryApi.getTransfers(currentPlant);
      setTransfers(Array.isArray(res) ? res : []);
    } catch (err) {
      setTransfers([]);
      setError(classifyApiError(err, 'Unable to load inter-plant stock transfers.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    void loadTransfers();
  }, [loadTransfers]);

  const handleCreateTransfer = async (e: React.FormEvent) => {
    e.preventDefault();
    setActionError(null);
    setFeedback(null);
    const qty = Number(quantity);
    if (!materialId.trim() || !fromPlant.trim() || !toPlant.trim() || !Number.isFinite(qty) || qty <= 0) {
      setActionError('Material, source plant, destination plant, and positive quantity are required.');
      return;
    }
    setBusyId('create');
    try {
      const created = await inventoryApi.createTransfer({
        materialId: materialId.trim(),
        fromPlant: fromPlant.trim(),
        toPlant: toPlant.trim(),
        quantity: qty,
      });
      setFeedback(`Transfer proposal ${created?.id || created?.transfer_id || ''} created.`);
      setShowForm(false);
      await loadTransfers();
    } catch (err) {
      setActionError(formatMutationError(err, 'Unable to create transfer proposal.'));
    } finally {
      setBusyId(null);
    }
  };

  const runTransferAction = async (id: string, fn: () => Promise<any>, successMsg: string) => {
    setBusyId(id);
    setActionError(null);
    setFeedback(null);
    try {
      await fn();
      setFeedback(successMsg);
      await loadTransfers();
    } catch (err) {
      setActionError(formatMutationError(err, 'Transfer action failed.'));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Warehouse Location &amp; Stock Transfers</h1>
          <p className="text-xs text-slate-500">Propose, dispatch, and receive inter-plant stock transfers</p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void loadTransfers()}>
            <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          {canPropose && (
            <Button
              variant="secondary"
              size="sm"
              onClick={() =>
                void runTransferAction(
                  'ai-rebalance',
                  async () => {
                    const res = await agentTriggersApi.proposeRebalance({ plantId: currentPlant });
                    return res;
                  },
                  'AI Rebalance scan completed (proposals require human approval).',
                )
              }
              disabled={busyId === 'ai-rebalance'}
            >
              <Sparkles className="w-3.5 h-3.5 mr-1" />
              AI Rebalance
            </Button>
          )}
          {canPropose && (
            <Button variant="primary" size="sm" onClick={() => setShowForm((v) => !v)}>
              <Plus className="w-3.5 h-3.5 mr-1" />
              Propose Transfer
            </Button>
          )}
        </div>
      </div>

      {error && <ApiErrorState error={error} onRetry={loadTransfers} />}
      {actionError && <div className="p-3 rounded-lg border border-rose-200 bg-rose-50 text-rose-800">{actionError}</div>}
      {feedback && <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-800">{feedback}</div>}

      {showForm && (
        <Card className="p-4 bg-white">
          <form onSubmit={handleCreateTransfer} className="grid grid-cols-1 sm:grid-cols-5 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Material ID</label>
              <input type="text" value={materialId} onChange={(e) => setMaterialId(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">From Plant</label>
              <input type="text" value={fromPlant} onChange={(e) => setFromPlant(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">To Plant</label>
              <input type="text" value={toPlant} onChange={(e) => setToPlant(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Quantity</label>
              <input type="number" min="1" step="any" value={quantity} onChange={(e) => setQuantity(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm" disabled={busyId === 'create'}>Submit</Button>
              <Button type="button" variant="secondary" size="sm" onClick={() => setShowForm(false)}>Cancel</Button>
            </div>
          </form>
        </Card>
      )}

      <Card className="p-4 bg-white overflow-x-auto">
        <h2 className="text-sm font-bold text-slate-900 mb-3 flex items-center gap-1.5">
          <ArrowLeftRight className="w-4 h-4 text-violet-600" /> Inter-Plant Stock Transfers
        </h2>
        {loading ? (
          <GearLoader compact label="Loading stock transfers..." />
        ) : transfers.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No inter-plant transfers found.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">Transfer ID</th>
                <th className="py-2 px-2">Material</th>
                <th className="py-2 px-2">Qty</th>
                <th className="py-2 px-2">Source</th>
                <th className="py-2 px-2">Destination</th>
                <th className="py-2 px-2">Status</th>
                <th className="py-2 px-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {transfers.map((t) => {
                const tid = String(t.id || t.transfer_id || '');
                const status = String(t.status || '').toLowerCase();
                return (
                  <tr key={tid} className="hover:bg-slate-50">
                    <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{tid}</td>
                    <td className="py-2.5 px-2">{t.materialName || t.material_id || t.materialId}</td>
                    <td className="py-2.5 px-2 font-semibold">{t.quantity}</td>
                    <td className="py-2.5 px-2">{t.fromPlant || t.from_plant}</td>
                    <td className="py-2.5 px-2">{t.toPlant || t.to_plant}</td>
                    <td className="py-2.5 px-2">
                      <Badge variant={status === 'received' || status === 'completed' ? 'green' : status === 'in_transit' || status === 'dispatched' ? 'blue' : 'orange'}>
                        {t.status}
                      </Badge>
                    </td>
                    <td className="py-2.5 px-2 flex gap-1.5">
                      {status === 'proposed' && (
                        <button
                          disabled={busyId === tid}
                          onClick={() => void runTransferAction(tid, () => inventoryApi.requestTransferExecution(tid), `Execution requested for ${tid}.`)}
                          className="px-2 py-1 rounded bg-violet-600 text-white font-semibold hover:bg-violet-700"
                        >
                          Request Execution
                        </button>
                      )}
                      {status === 'approved' && (
                        <button
                          disabled={busyId === tid}
                          onClick={() => void runTransferAction(tid, () => inventoryApi.dispatchTransfer(tid), `Transfer ${tid} dispatched.`)}
                          className="px-2 py-1 rounded bg-blue-600 text-white font-semibold hover:bg-blue-700"
                        >
                          Dispatch
                        </button>
                      )}
                      {(status === 'in_transit' || status === 'dispatched') && canReceive && (
                        <button
                          disabled={busyId === tid}
                          onClick={() => void runTransferAction(tid, () => inventoryApi.receiveTransfer(tid), `Transfer ${tid} received.`)}
                          className="px-2 py-1 rounded bg-emerald-600 text-white font-semibold hover:bg-emerald-700"
                        >
                          Confirm Receipt
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 6: STOCK AUDIT & INVENTORY RECONCILIATION
 * ==========================================================================*/
export const StockAuditReconciliationView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const { items, loading, error, reload } = useWarehouseInventory(currentPlant);
  const [materialId, setMaterialId] = useState('');
  const [countedQty, setCountedQty] = useState('');
  const [reason, setReason] = useState('Scheduled physical cycle count');
  const [submitting, setSubmitting] = useState(false);
  const [scrapMaterialId, setScrapMaterialId] = useState('');
  const [scrapQty, setScrapQty] = useState('');
  const [scrapBucket, setScrapBucket] = useState<'on_hand' | 'qc_hold'>('on_hand');
  const [scrapReason, setScrapReason] = useState('Damaged in handling / production defect');
  const [scrapWorkOrderId, setScrapWorkOrderId] = useState('');
  const [scrapSubmitting, setScrapSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const canAdjust =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('grn.record') ||
    currentUser.role === 'Warehouse / Receiving User' ||
    currentUser.role === 'Supply Chain Manager';

  const handleCycleCount = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetMat = materialId || items[0]?.materialId || '';
    const qty = Number(countedQty);
    if (!targetMat || countedQty.trim() === '' || !Number.isFinite(qty) || qty < 0) {
      setActionError('Valid material and non-negative counted quantity are required.');
      return;
    }
    setSubmitting(true);
    setFeedback(null);
    setActionError(null);
    try {
      const res = await warehouseApi.recordCycleCount({
        materialId: targetMat,
        countedQty: qty,
        plantId: currentPlant,
        reason: reason.trim() || undefined,
      });
      setFeedback(`Cycle count ${res.movementId} recorded for ${res.materialId}: system=${res.systemOnHand}, counted=${res.countedQty}, variance=${res.variance}.`);
      setCountedQty('');
      await reload();
    } catch (err) {
      setActionError(formatMutationError(err, 'Unable to record cycle count adjustment.'));
    } finally {
      setSubmitting(false);
    }
  };

  const handleRecordScrap = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetMat = scrapMaterialId || items[0]?.materialId || '';
    const qty = Number(scrapQty);
    if (!targetMat || scrapQty.trim() === '' || !Number.isFinite(qty) || qty <= 0 || !scrapReason.trim()) {
      setActionError('Valid material, positive scrap quantity, and scrap reason are required.');
      return;
    }
    setScrapSubmitting(true);
    setFeedback(null);
    setActionError(null);
    try {
      const res = await warehouseApi.recordScrap({
        materialId: targetMat,
        quantity: qty,
        sourceBucket: scrapBucket,
        reason: scrapReason.trim(),
        workOrderId: scrapWorkOrderId.trim() || undefined,
        plantId: currentPlant,
      });
      setFeedback(
        `Scrap ${res.movementId} recorded for ${res.materialId}: ${res.quantity} moved from ${res.sourceBucket} to damaged/rejected (total rejected: ${res.damagedRejected}).`,
      );
      setScrapQty('');
      setScrapWorkOrderId('');
      await reload();
    } catch (err) {
      setActionError(formatMutationError(err, 'Unable to record scrap write-off.'));
    } finally {
      setScrapSubmitting(false);
    }
  };

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Stock Audit &amp; Inventory Reconciliation</h1>
          <p className="text-xs text-slate-500">Record physical cycle counts and reconcile inventory balances</p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void reload()}>
          <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>
      {error && <ApiErrorState error={error} onRetry={reload} />}
      {actionError && <div className="p-3 rounded-lg border border-rose-200 bg-rose-50 text-rose-800">{actionError}</div>}
      {feedback && <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-800">{feedback}</div>}

      {canAdjust && items.length > 0 && (
        <Card className="p-4 bg-white">
          <form onSubmit={handleCycleCount} className="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Material</label>
              <select
                value={materialId || items[0]?.materialId || ''}
                onChange={(e) => setMaterialId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded border border-slate-200 bg-white"
              >
                {items.map((i) => (
                  <option key={i.materialId} value={i.materialId}>
                    {i.materialCode} · {i.materialName} (System: {i.buckets.grossPhysicalOnHand})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Physical Counted Qty</label>
              <input type="number" min="0" step="any" value={countedQty} onChange={(e) => setCountedQty(e.target.value)} placeholder="Enter counted qty" className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Audit Reason</label>
              <input type="text" value={reason} onChange={(e) => setReason(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <Button type="submit" variant="primary" size="sm" disabled={submitting}>
              {submitting ? 'Recording...' : 'Submit Cycle Count'}
            </Button>
          </form>
        </Card>
      )}
      {canAdjust && items.length > 0 && (
        <Card className="p-4 bg-white">
          <div className="text-xs font-bold text-slate-900 mb-2">Record Scrap / Damaged Write-Off</div>
          <form onSubmit={handleRecordScrap} className="grid grid-cols-1 sm:grid-cols-6 gap-3 items-end">
            <div className="sm:col-span-2">
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Material</label>
              <select
                value={scrapMaterialId || items[0]?.materialId || ''}
                onChange={(e) => setScrapMaterialId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded border border-slate-200 bg-white"
              >
                {items.map((i) => (
                  <option key={i.materialId} value={i.materialId}>
                    {i.materialCode} · {i.materialName} (On-hand: {i.buckets.grossPhysicalOnHand}, QC Hold: {i.buckets.qualityHeld})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Source Bucket</label>
              <select
                value={scrapBucket}
                onChange={(e) => setScrapBucket(e.target.value as 'on_hand' | 'qc_hold')}
                className="w-full px-2.5 py-1.5 rounded border border-slate-200 bg-white"
              >
                <option value="on_hand">On-Hand</option>
                <option value="qc_hold">QC Hold</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Scrap Qty</label>
              <input type="number" min="0.0001" step="any" value={scrapQty} onChange={(e) => setScrapQty(e.target.value)} placeholder="Qty" className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Reason / WO Ref</label>
              <input type="text" value={scrapReason} onChange={(e) => setScrapReason(e.target.value)} placeholder="Defect reason" className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div className="flex gap-2 items-end">
              <input type="text" value={scrapWorkOrderId} onChange={(e) => setScrapWorkOrderId(e.target.value)} placeholder="WO ID (opt)" className="w-24 px-2 py-1.5 rounded border border-slate-200" />
              <Button type="submit" variant="danger" size="sm" disabled={scrapSubmitting}>
                {scrapSubmitting ? 'Saving...' : 'Record Scrap'}
              </Button>
            </div>
          </form>
        </Card>
      )}
      <Card className="p-4 bg-white overflow-x-auto">
        <div className="flex items-center gap-2 text-sm font-bold text-slate-900 mb-3">
          <ClipboardCheck className="w-4 h-4 text-violet-600" /> Live Stock Bucket Reconciliation
        </div>
        {loading ? (
          <GearLoader compact label="Loading reconciliation data..." />
        ) : items.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No stock records found.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">Material</th>
                <th className="py-2 px-2">On Hand</th>
                <th className="py-2 px-2">Blocked / Damaged</th>
                <th className="py-2 px-2">Quality Hold</th>
                <th className="py-2 px-2">Net Available</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((item) => (
                <tr key={`${item.plantId}:${item.materialId}`} className="hover:bg-slate-50">
                  <td className="py-2 px-2 font-medium">{item.materialCode} · {item.materialName}</td>
                  <td className="py-2 px-2">{item.buckets.grossPhysicalOnHand} {item.unit}</td>
                  <td className="py-2 px-2">{item.buckets.blocked + item.buckets.damagedOrRejected} {item.unit}</td>
                  <td className="py-2 px-2">{item.buckets.qualityHeld} {item.unit}</td>
                  <td className="py-2 px-2 font-bold text-slate-900">{item.currentNetAvailable} {item.unit}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 7: FINISHED GOODS & DISPATCH READINESS
 * ==========================================================================*/
export const FinishedGoodsReadinessView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const { items, loading, error, reload } = useWarehouseInventory(currentPlant);
  const finishedGoods = items.filter((i) => i.category.toLowerCase().includes('finish') || i.category.toLowerCase().includes('product'));
  const displayItems = finishedGoods.length > 0 ? finishedGoods : items;

  const [showHandover, setShowHandover] = useState(false);
  const [showReceiveFg, setShowReceiveFg] = useState(false);
  const [fgMaterialId, setFgMaterialId] = useState('');
  const [fgQty, setFgQty] = useState('1');
  const [fgQcResult, setFgQcResult] = useState<'pass' | 'conditional' | 'fail'>('pass');
  const [fgWorkOrderId, setFgWorkOrderId] = useState('');
  const [fgSubmitting, setFgSubmitting] = useState(false);
  const [orderId, setOrderId] = useState('');
  const [orderItemId, setOrderItemId] = useState('');
  const [carrierId, setCarrierId] = useState('CAR-001');
  const [handoverQty, setHandoverQty] = useState('1');
  const [submitting, setSubmitting] = useState(false);
  const [handoverMsg, setHandoverMsg] = useState<string | null>(null);
  const [handoverErr, setHandoverErr] = useState<string | null>(null);

  const canReceiveFg =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('grn.record') ||
    currentUser.role === 'Warehouse / Receiving User' ||
    currentUser.role === 'Supply Chain Manager';

  const canHandover =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('shipment.create') ||
    currentUser.role === 'Logistics Manager' ||
    currentUser.role === 'Supply Chain Manager';

  const handleReceiveFg = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetMat = fgMaterialId || displayItems[0]?.materialId || '';
    const qty = Number(fgQty);
    if (!targetMat || !Number.isFinite(qty) || qty <= 0) {
      setHandoverErr('Valid finished good/material and positive quantity are required.');
      return;
    }
    setFgSubmitting(true);
    setHandoverMsg(null);
    setHandoverErr(null);
    try {
      const res = await warehouseApi.receiveFinishedGoods({
        materialId: targetMat,
        quantity: qty,
        qcResult: fgQcResult,
        workOrderId: fgWorkOrderId.trim() || undefined,
        plantId: currentPlant,
      });
      setHandoverMsg(
        `Finished goods receipt ${res.movementId} recorded for ${res.materialId} (${res.qcResult.toUpperCase()}): qty=${res.quantity}${res.workOrderId ? `, WO ${res.workOrderId} -> ${res.workOrderStatus}` : ''}.`,
      );
      setShowReceiveFg(false);
      setFgQty('1');
      setFgWorkOrderId('');
      await reload();
    } catch (err) {
      setHandoverErr(formatMutationError(err, 'Unable to record finished goods receipt from production.'));
    } finally {
      setFgSubmitting(false);
    }
  };

  const handleLogisticsHandover = async (e: React.FormEvent) => {
    e.preventDefault();
    const qty = Number(handoverQty);
    if (!orderId.trim() || !orderItemId.trim() || !carrierId.trim() || !Number.isFinite(qty) || qty <= 0) {
      setHandoverErr('Order ID, Order Item ID, Carrier ID, and positive quantity are required.');
      return;
    }
    setSubmitting(true);
    setHandoverMsg(null);
    setHandoverErr(null);
    try {
      const res = await logisticsApi.createShipment({
        orderId: orderId.trim(),
        carrierId: carrierId.trim(),
        packages: [{ orderItemId: orderItemId.trim(), quantity: qty }],
      });
      setHandoverMsg(`Handed over to Logistics Dispatch: Shipment ${res?.id || res?.shipmentNumber || 'created'}.`);
      setShowHandover(false);
      await reload();
    } catch (err) {
      setHandoverErr(formatMutationError(err, 'Unable to hand over finished goods to Logistics Dispatch.'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Finished Goods &amp; Dispatch Readiness</h1>
          <p className="text-xs text-slate-500">Verify available stock ready for customer dispatch and hand over to Logistics</p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void reload()}>
            <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          {canReceiveFg && (
            <Button variant="secondary" size="sm" onClick={() => setShowReceiveFg((v) => !v)}>
              Receive FG from Production
            </Button>
          )}
          {canHandover && (
            <Button variant="primary" size="sm" onClick={() => setShowHandover((v) => !v)}>
              Hand Over to Logistics Dispatch
            </Button>
          )}
        </div>
      </div>
      {error && <ApiErrorState error={error} onRetry={reload} />}
      {handoverErr && <div className="p-3 rounded-lg border border-rose-200 bg-rose-50 text-rose-800">{handoverErr}</div>}
      {handoverMsg && <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-800">{handoverMsg}</div>}

      {showReceiveFg && canReceiveFg && (
        <Card className="p-4 bg-white">
          <div className="text-xs font-bold text-slate-900 mb-2">Receive Finished Goods from Production Line</div>
          <form onSubmit={handleReceiveFg} className="grid grid-cols-1 sm:grid-cols-5 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Finished Good / Material</label>
              <select
                value={fgMaterialId || displayItems[0]?.materialId || ''}
                onChange={(e) => setFgMaterialId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded border border-slate-200 bg-white"
              >
                {displayItems.map((i) => (
                  <option key={i.materialId} value={i.materialId}>
                    {i.materialCode} · {i.materialName}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Quantity</label>
              <input type="number" min="0.0001" step="any" value={fgQty} onChange={(e) => setFgQty(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">QC Disposition</label>
              <select
                value={fgQcResult}
                onChange={(e) => setFgQcResult(e.target.value as 'pass' | 'conditional' | 'fail')}
                className="w-full px-2.5 py-1.5 rounded border border-slate-200 bg-white"
              >
                <option value="pass">Pass (Available On-Hand)</option>
                <option value="conditional">Conditional (QC Quarantine)</option>
                <option value="fail">Fail (Scrap / Rejected)</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Work Order ID (optional)</label>
              <input type="text" value={fgWorkOrderId} onChange={(e) => setFgWorkOrderId(e.target.value)} placeholder="WO-000001" className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm" disabled={fgSubmitting}>
                {fgSubmitting ? 'Receiving...' : 'Record FG Receipt'}
              </Button>
              <Button type="button" variant="secondary" size="sm" onClick={() => setShowReceiveFg(false)}>Cancel</Button>
            </div>
          </form>
        </Card>
      )}

      {showHandover && canHandover && (
        <Card className="p-4 bg-white">
          <form onSubmit={handleLogisticsHandover} className="grid grid-cols-1 sm:grid-cols-5 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Order ID</label>
              <input type="text" value={orderId} onChange={(e) => setOrderId(e.target.value)} placeholder="SO-000001" className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Order Item ID</label>
              <input type="text" value={orderItemId} onChange={(e) => setOrderItemId(e.target.value)} placeholder="SOI-000001" className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Carrier ID</label>
              <input type="text" value={carrierId} onChange={(e) => setCarrierId(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Quantity</label>
              <input type="number" min="1" step="any" value={handoverQty} onChange={(e) => setHandoverQty(e.target.value)} className="w-full px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm" disabled={submitting}>
                {submitting ? 'Handing Over...' : 'Create Shipment'}
              </Button>
              <Button type="button" variant="secondary" size="sm" onClick={() => setShowHandover(false)}>Cancel</Button>
            </div>
          </form>
        </Card>
      )}
      <Card className="p-4 bg-white overflow-x-auto">
        <div className="flex items-center gap-2 text-sm font-bold text-slate-900 mb-3">
          <Package className="w-4 h-4 text-violet-600" /> Dispatchable Stock Summary
        </div>
        {loading ? (
          <GearLoader compact label="Loading finished goods..." />
        ) : displayItems.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No finished goods inventory found.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">SKU</th>
                <th className="py-2 px-2">Name</th>
                <th className="py-2 px-2">Category</th>
                <th className="py-2 px-2">Net Available</th>
                <th className="py-2 px-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {displayItems.map((item) => (
                <tr key={`${item.plantId}:${item.materialId}`} className="hover:bg-slate-50">
                  <td className="py-2 px-2 font-mono font-semibold text-violet-700">{item.materialCode}</td>
                  <td className="py-2 px-2">{item.materialName}</td>
                  <td className="py-2 px-2 text-slate-600">{item.category}</td>
                  <td className="py-2 px-2 font-bold">{item.currentNetAvailable} {item.unit}</td>
                  <td className="py-2 px-2">
                    <Badge variant={item.currentNetAvailable > 0 ? 'green' : 'red'}>
                      {item.currentNetAvailable > 0 ? 'Ready' : 'Depleted'}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 8: INVENTORY EXCEPTIONS & ALERTS
 * ==========================================================================*/
export const InventoryExceptionsAlertsView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const { items, shortages, loading, error, reload } = useWarehouseInventory(currentPlant);
  const [rebalancing, setRebalancing] = useState(false);
  const [rebMsg, setRebMsg] = useState<string | null>(null);
  const [rebError, setRebError] = useState<string | null>(null);
  const exceptions = items.filter((i) => i.currentNetAvailable <= 0 || (i.reorderPoint > 0 && i.currentNetAvailable < i.reorderPoint) || i.buckets.qualityHeld > 0);
  const canRebalance =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('inventory.transfer.propose') ||
    currentUser.role === 'Supply Chain Manager';

  const handleRebalance = async () => {
    setRebalancing(true);
    setRebMsg(null);
    setRebError(null);
    try {
      const res = await agentTriggersApi.proposeRebalance({ plantId: currentPlant });
      setRebMsg(
        `AI Rebalance scan complete: ${res.recommendations?.length ?? 0} transfer recommendation(s) found, ${res.proposalsCreated ?? 0} transfer proposal(s) queued for human approval.`,
      );
      await reload();
    } catch (err) {
      setRebError(formatMutationError(err, 'Unable to run AI rebalance proposal.'));
    } finally {
      setRebalancing(false);
    }
  };

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Inventory Exceptions &amp; Alerts</h1>
          <p className="text-xs text-slate-500">Live stock shortages, reorder breaches, and quality quarantine exceptions</p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void reload()}>
            <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          {canRebalance && (
            <Button variant="primary" size="sm" onClick={() => void handleRebalance()} disabled={rebalancing}>
              <Sparkles className="w-3.5 h-3.5 mr-1" />
              {rebalancing ? 'Generating...' : 'Generate Transfer / Allocation Plan'}
            </Button>
          )}
        </div>
      </div>
      {error && <ApiErrorState error={error} onRetry={reload} />}
      {rebError && <div className="p-3 rounded-lg border border-rose-200 bg-rose-50 text-rose-800">{rebError}</div>}
      {rebMsg && <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-800">{rebMsg}</div>}
      <Card className="p-4 bg-white space-y-2.5">
        {loading ? (
          <GearLoader compact label="Loading inventory exceptions..." />
        ) : exceptions.length === 0 && shortages.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No active inventory exceptions for {currentPlant || 'this plant'}.</div>
        ) : (
          <>
            {shortages.map((sh) => (
              <div key={sh.id} className="p-3 rounded-lg border border-rose-200 bg-rose-50/50 flex items-center justify-between">
                <div>
                  <div className="font-bold text-slate-900">{sh.materialId} · {sh.materialName}</div>
                  <div className="text-slate-600">Order: {sh.orderId} · Plant: {sh.plantId} · Deficit: {sh.deficitQuantity} {sh.uom}</div>
                </div>
                <Badge variant="red">{sh.alertType}</Badge>
              </div>
            ))}
            {exceptions.map((ex) => (
              <div key={`${ex.plantId}:${ex.materialId}`} className="p-3 rounded-lg border border-amber-200 bg-amber-50/50 flex items-center justify-between">
                <div>
                  <div className="font-bold text-slate-900">{ex.materialCode} · {ex.materialName}</div>
                  <div className="text-slate-600">Plant: {ex.plantId} · Net Available: {ex.currentNetAvailable} {ex.unit} · Quality Hold: {ex.buckets.qualityHeld} {ex.unit}</div>
                </div>
                <Badge variant={ex.currentNetAvailable <= 0 ? 'red' : 'orange'}>
                  {ex.currentNetAvailable <= 0 ? 'Stockout' : ex.buckets.qualityHeld > 0 ? 'QC Hold' : 'Low Stock'}
                </Badge>
              </div>
            ))}
          </>
        )}
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 9: WAREHOUSE PERFORMANCE ANALYTICS
 * ==========================================================================*/
export const WarehousePerformanceAnalyticsView: React.FC = () => {
  const { currentPlant } = useAuth();
  const { items, shortages, loading, error, reload } = useWarehouseInventory(currentPlant);

  const totalOnHand = items.reduce((s, i) => s + i.buckets.grossPhysicalOnHand, 0);
  const totalReserved = items.reduce((s, i) => s + i.buckets.reserved, 0);
  const totalNet = items.reduce((s, i) => s + i.currentNetAvailable, 0);

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Warehouse Performance Analytics</h1>
          <p className="text-xs text-slate-500">Live inventory health, reservation ratio, and shortage exposure</p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void reload()}>
          <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>
      {error && <ApiErrorState error={error} onRetry={reload} />}
      <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
        <Card className="p-4 bg-white">
          <div className="text-slate-500">Tracked SKUs</div>
          <div className="text-2xl font-bold text-slate-900 mt-1">{loading ? '...' : items.length}</div>
        </Card>
        <Card className="p-4 bg-white">
          <div className="text-slate-500">Total On-Hand</div>
          <div className="text-2xl font-bold text-slate-900 mt-1">{loading ? '...' : totalOnHand.toLocaleString()}</div>
        </Card>
        <Card className="p-4 bg-white">
          <div className="text-slate-500">Total Reserved</div>
          <div className="text-2xl font-bold text-slate-900 mt-1">{loading ? '...' : totalReserved.toLocaleString()}</div>
        </Card>
        <Card className="p-4 bg-white">
          <div className="text-slate-500">Open Shortages</div>
          <div className="text-2xl font-bold text-rose-600 mt-1">{loading ? '...' : shortages.length}</div>
        </Card>
      </div>
      <Card className="p-4 bg-white space-y-3">
        <h2 className="text-sm font-bold text-slate-900 flex items-center gap-1.5">
          <BarChart3 className="w-4 h-4 text-violet-600" /> Net Availability Ratio by Material (Top 6)
        </h2>
        {items.length === 0 ? (
          <div className="py-4 text-slate-400">No inventory data available.</div>
        ) : (
          items.slice(0, 6).map((item) => {
            const pct = item.buckets.grossPhysicalOnHand > 0
              ? Math.max(0, Math.min(100, Math.round((item.currentNetAvailable / item.buckets.grossPhysicalOnHand) * 100)))
              : 0;
            return (
              <div key={`${item.plantId}:${item.materialId}`} className="space-y-1">
                <div className="flex justify-between text-slate-700 font-medium">
                  <span>{item.materialCode} · {item.materialName}</span>
                  <span>{pct}% ({item.currentNetAvailable}/{item.buckets.grossPhysicalOnHand} {item.unit})</span>
                </div>
                <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                  <div className="h-full bg-violet-600 rounded-full" style={{ width: `${pct}%` }} />
                </div>
              </div>
            );
          })
        )}
        <div className="text-[11px] text-slate-500 pt-1">
          Total Net Available across tracked SKUs: {totalNet.toLocaleString()}
        </div>
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 10: PRODUCTION ORDERS & BOM VERIFICATION
 * ==========================================================================*/
export const WarehouseProductionOrdersView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [workOrders, setWorkOrders] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);

  const loadWorkOrders = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await warehouseApi.listProductionOrders(currentPlant);
      setWorkOrders(Array.isArray(res) ? res : []);
    } catch (err) {
      setWorkOrders([]);
      setError(classifyApiError(err, 'Unable to load warehouse production orders and BOM availability.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    void loadWorkOrders();
  }, [loadWorkOrders]);

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Production Orders &amp; BOM Verification</h1>
          <p className="text-xs text-slate-500">Verify BOM component availability before issuing materials for Plant {currentPlant}</p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void loadWorkOrders()}>
          <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      {error && <ApiErrorState error={error} onRetry={loadWorkOrders} />}

      {loading ? (
        <GearLoader label="Loading production work orders..." />
      ) : workOrders.length === 0 ? (
        <Card className="p-8 text-center text-slate-400">No production work orders found for Plant {currentPlant}.</Card>
      ) : (
        <div className="space-y-3">
          {workOrders.map((wo) => (
            <Card key={wo.workOrderId} className="p-4 bg-white space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-bold text-slate-900">
                  {wo.workOrderId} · Order {wo.orderId} · Product {wo.productId} (Qty: {wo.quantity})
                </div>
                <Badge variant={wo.status === 'completed' ? 'green' : 'purple'}>{wo.status}</Badge>
              </div>
              {Array.isArray(wo.bomComponents) && wo.bomComponents.length > 0 ? (
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                      <th className="py-1.5 px-2">Component</th>
                      <th className="py-1.5 px-2">Required Qty</th>
                      <th className="py-1.5 px-2">Net Available</th>
                      <th className="py-1.5 px-2">Shortfall</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {wo.bomComponents.map((c: any) => (
                      <tr key={c.materialId}>
                        <td className="py-1.5 px-2 font-medium">{c.materialCode} · {c.materialName}</td>
                        <td className="py-1.5 px-2">{c.requiredQty}</td>
                        <td className="py-1.5 px-2">{c.netAvailable}</td>
                        <td className="py-1.5 px-2">
                          <Badge variant={c.shortfall > 0 ? 'red' : 'green'}>
                            {c.shortfall > 0 ? `Short ${c.shortfall}` : 'Ready'}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <div className="text-slate-400">No BOM items linked to {wo.bomId || wo.productId}.</div>
              )}
            </Card>
          ))}
        </div>
      )}
    </div>
  );
};
