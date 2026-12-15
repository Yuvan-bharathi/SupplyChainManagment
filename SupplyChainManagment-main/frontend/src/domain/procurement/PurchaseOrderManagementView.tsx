import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { DocumentCenterPanel } from '@/components/documents/DocumentCenterPanel';
import {
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  FileText,
  ArrowRight,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { procurementApi } from '@/services/api/supplyChainApi';

interface PoRecord {
  po_id: string;
  rfq_id: string;
  supplier_id: string;
  supplierName: string;
  approval_id?: string;
  totalCost: number;
  currency_code?: string;
  status: string;
  plant_id: string;
  created_at?: string;
  linesCount?: number;
  lines?: Array<{
    po_line_id: string;
    material_id: string;
    quantity: string;
    unit_price: string;
    promised_date: string;
  }>;
}

export const PurchaseOrderManagementView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const { params, navigate } = useRouter();
  const [pos, setPos] = useState<PoRecord[]>([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [search, setSearch] = useState('');
  const [selectedPoId, setSelectedPoId] = useState<string>(params.poId || '');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const canApprovePo =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('purchase_order.draft.approve');

  const loadPos = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await procurementApi.listPurchaseOrders({ plantId: currentPlant, page, limit: 15 });
      const items: PoRecord[] = res.items || [];
      setPos(items);
      setTotalPages(res.pagination?.totalPages || 1);
      setTotalCount(res.pagination?.total || items.length);
      const target = params.poId || selectedPoId;
      if (target && items.some((p) => p.po_id === target)) {
        setSelectedPoId(target);
      } else if (items.length > 0 && (!selectedPoId || !items.some((p) => p.po_id === selectedPoId))) {
        setSelectedPoId(items[0].po_id);
      }
    } catch (err) {
      setPos([]);
      setLoadError(classifyApiError(err, 'Unable to load purchase orders.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant, page, params.poId, selectedPoId]);

  useEffect(() => {
    void loadPos();
  }, [loadPos]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return pos.filter((p) => {
      if (statusFilter !== 'ALL' && p.status.toLowerCase() !== statusFilter.toLowerCase()) return false;
      if (q && !`${p.po_id} ${p.rfq_id} ${p.supplierName} ${p.supplier_id}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [pos, statusFilter, search]);

  const selectedPo = useMemo(
    () => pos.find((p) => p.po_id === selectedPoId) || null,
    [pos, selectedPoId],
  );

  const handleApprovePo = async (poId: string) => {
    setBusyId(poId);
    setActionMsg(null);
    setActionError(null);
    try {
      const res = await procurementApi.approvePurchaseOrder(poId);
      setActionMsg(
        res?.alreadyApproved
          ? `PO ${poId} is already approved.`
          : `PO ${poId} approved (${res?.approvalLevel || 'L1'}) — status: ${String(res?.status || 'approved').toUpperCase()}.`,
      );
      await loadPos();
    } catch (err: any) {
      setActionError(err?.message || `Unable to approve PO ${poId}.`);
    } finally {
      setBusyId(null);
    }
  };

  const badgeVariant = (status: string): 'green' | 'orange' | 'blue' | 'red' | 'neutral' => {
    const s = status.toLowerCase();
    if (s === 'approved' || s === 'closed' || s === 'received') return 'green';
    if (s === 'pending_approval' || s === 'draft') return 'orange';
    if (s === 'sent' || s === 'open') return 'blue';
    if (s === 'rejected' || s === 'cancelled') return 'red';
    return 'neutral';
  };

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Purchase Orders</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Live purchase orders generated from RFQ awards for Plant {currentPlant} ({totalCount} total)
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search PO, RFQ, supplier..."
            className="h-8 px-3 rounded-lg border border-[var(--border-line)] text-xs bg-[var(--surface)]"
          />
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="h-8 px-2.5 rounded-lg border border-[var(--border-line)] text-xs bg-[var(--surface)]"
          >
            <option value="ALL">All Statuses</option>
            <option value="pending_approval">Pending Approval</option>
            <option value="approved">Approved</option>
            <option value="closed">Closed</option>
          </select>
          <Button variant="outline" size="sm" icon={<RefreshCw className="w-3.5 h-3.5" />} onClick={() => void loadPos()} loading={loading}>
            Refresh
          </Button>
        </div>
      </div>

      {actionMsg && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionMsg}</span>
        </div>
      )}
      {actionError && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{actionError}</span>
        </div>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => void loadPos()} />
      ) : loading ? (
        <GearLoader label="Loading purchase orders..." />
      ) : filtered.length === 0 ? (
        <Card className="p-8 text-center text-xs text-[var(--text-muted)]">
          No purchase orders match your filters in Plant {currentPlant}. Award an RFQ quote to generate a PO.
        </Card>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <Card className="lg:col-span-2 flex flex-col gap-3 overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-[var(--kg-bg-2)] border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                  <th className="px-3 py-2">PO Number</th>
                  <th className="px-3 py-2">RFQ Ref</th>
                  <th className="px-3 py-2">Supplier</th>
                  <th className="px-3 py-2">Total Cost</th>
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2 text-right">Approval</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-line)]">
                {filtered.map((po) => {
                  const st = po.status.toLowerCase();
                  const isSel = po.po_id === selectedPo?.po_id;
                  return (
                    <tr
                      key={po.po_id}
                      onClick={() => setSelectedPoId(po.po_id)}
                      className={`cursor-pointer ${isSel ? 'bg-[var(--brand-purple-soft)]' : 'hover:bg-[var(--kg-bg-2)]'}`}
                    >
                      <td className="px-3 py-2.5 font-mono font-bold text-[var(--brand-purple)]">{po.po_id}</td>
                      <td className="px-3 py-2.5 font-mono">
                        {po.rfq_id ? (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              navigate(`/app/procurement/rfqs/${encodeURIComponent(po.rfq_id)}`);
                            }}
                            className="text-[var(--brand-purple)] underline inline-flex items-center gap-1 cursor-pointer"
                          >
                            {po.rfq_id} <ArrowRight className="w-3 h-3" />
                          </button>
                        ) : (
                          '-'
                        )}
                      </td>
                      <td className="px-3 py-2.5">{po.supplierName}</td>
                      <td className="px-3 py-2.5 font-mono font-semibold">
                        {po.currency_code || 'INR'} {Number(po.totalCost || 0).toLocaleString()}
                      </td>
                      <td className="px-3 py-2.5">
                        <Badge variant={badgeVariant(po.status)} size="sm">
                          {po.status.toUpperCase()}
                        </Badge>
                      </td>
                      <td className="px-3 py-2.5 text-right" onClick={(e) => e.stopPropagation()}>
                        {st === 'pending_approval' || st === 'draft' ? (
                          <Button
                            size="sm"
                            variant="primary"
                            disabled={!canApprovePo}
                            loading={busyId === po.po_id}
                            onClick={() => void handleApprovePo(po.po_id)}
                          >
                            Approve PO
                          </Button>
                        ) : (
                          <span className="text-emerald-700 font-semibold">Authorized</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>

            <div className="flex items-center justify-between pt-2 border-t border-[var(--border-line)] text-xs text-[var(--text-muted)]">
              <span>Page {page} of {totalPages}</span>
              <div className="flex gap-1">
                <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} icon={<ChevronLeft className="w-3.5 h-3.5" />} />
                <Button size="sm" variant="ghost" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} icon={<ChevronRight className="w-3.5 h-3.5" />} />
              </div>
            </div>
          </Card>

          <Card className="flex flex-col gap-3">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
              <FileText className="w-4 h-4 text-[var(--brand-purple)]" />
              <span className="text-xs font-bold text-[var(--text-primary)]">
                {selectedPo ? `PO Detail: ${selectedPo.po_id}` : 'Select a Purchase Order'}
              </span>
            </div>
            {!selectedPo ? (
              <p className="text-xs text-[var(--text-muted)]">Click any row to inspect line items and approval details.</p>
            ) : (
              <>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div>
                    <span className="text-[var(--text-muted)]">Supplier:</span>
                    <div className="font-semibold">{selectedPo.supplierName}</div>
                  </div>
                  <div>
                    <span className="text-[var(--text-muted)]">Total Value:</span>
                    <div className="font-mono font-bold">
                      {selectedPo.currency_code || 'INR'} {Number(selectedPo.totalCost || 0).toLocaleString()}
                    </div>
                  </div>
                </div>
                <div className="text-xs font-semibold text-[var(--text-secondary)] pt-1">
                  Line Items ({selectedPo.lines?.length ?? selectedPo.linesCount ?? 0})
                </div>
                <div className="flex flex-col gap-2">
                  {(selectedPo.lines || []).length === 0 ? (
                    <div className="text-xs text-[var(--text-muted)]">No PO line items recorded.</div>
                  ) : (
                    (selectedPo.lines || []).map((l) => (
                      <div key={l.po_line_id} className="p-2.5 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] text-xs font-mono">
                        <div className="flex justify-between font-bold text-[var(--text-primary)]">
                          <span>{l.material_id}</span>
                          <span>Qty {Number(l.quantity).toLocaleString()}</span>
                        </div>
                        <div className="flex justify-between text-[11px] text-[var(--text-muted)] mt-0.5">
                          <span>Unit: {Number(l.unit_price).toLocaleString()}</span>
                          <span>Promised: {l.promised_date || '-'}</span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </>
            )}
          </Card>
        </div>
      )}
      {selectedPo && (
        <DocumentCenterPanel
          docType="purchase_order"
          entityId={selectedPo.po_id}
          title={`Purchase Order Documents (${selectedPo.po_id})`}
        />
      )}
    </div>
  );
};
