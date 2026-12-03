import React, { useEffect, useState } from 'react';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { QmsDispositionBadge } from '@/components/status/StatusBadge';
import { inboundApi } from '@/services/api/supplyChainApi';
import type { InboundReceiptDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { fetchInboundViewData, executeQmsRelease } from '@/domain/criticalViewActions';
import {
  CheckCircle2,
  FileCheck,
  ChevronLeft,
  ChevronRight,
  Plus,
} from 'lucide-react';

export const InboundView: React.FC<{ initialTab?: 'receipts' | 'asns' }> = ({ initialTab = 'receipts' }) => {
  const { currentUser, currentPlant } = useAuth();
  const [receipts, setReceipts] = useState<InboundReceiptDto[]>([]);
  const [asns, setAsns] = useState<Array<Record<string, string>>>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [releasingId, setReleasingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [showNewGrn, setShowNewGrn] = useState(initialTab === 'receipts' ? false : false);
  const [grnPoId, setGrnPoId] = useState('PO-000001');
  const [grnQty, setGrnQty] = useState(500);
  const [grnRejected, setGrnRejected] = useState(0);
  const [grnQc, setGrnQc] = useState<'pass' | 'conditional'>('conditional');

  const loadData = async () => {
    setLoading(true);
    const [recRes, asnRes] = await Promise.all([
      fetchInboundViewData({ tab: 'receipts', plantId: currentPlant, page, limit: 15 }),
      fetchInboundViewData({ tab: 'asns', plantId: currentPlant, page: 1, limit: 15 }),
    ]);
    setReceipts(recRes.receipts);
    setTotalPages(recRes.totalPages);
    setTotalCount(recRes.totalCount);
    setAsns(asnRes.asns);
    setLoadError(recRes.error || asnRes.error);
    setLoading(false);
  };

  useEffect(() => {
    setPage(1);
  }, [currentPlant]);

  useEffect(() => {
    loadData();
  }, [currentPlant, page, currentUser.id]);

  const handleRecordGrn = async (e: React.FormEvent) => {
    e.preventDefault();
    setFeedback(null);
    setActionError(null);
    try {
      const created = await inboundApi.recordReceipt({
        poId: grnPoId,
        receivedQty: Number(grnQty),
        rejectedQty: Number(grnRejected),
        qcResult: grnQc,
      });
      setFeedback(`Recorded ${created.grnNumber} (QMS: ${created.qmsDisposition}).`);
      setShowNewGrn(false);
      await loadData();
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to record GRN.'));
    }
  };

  const handleQmsRelease = async (grnId: string) => {
    setReleasingId(grnId);
    setFeedback(null);
    setActionError(null);
    const res = await executeQmsRelease(grnId);
    if (res.ok) {
      setFeedback(res.feedback);
      await loadData();
      setTimeout(() => setFeedback(null), 5000);
    } else {
      setActionError(res.error);
    }
    setReleasingId(null);
  };

  const isQualityUser =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('quality_handoff.request') ||
    currentUser.role === 'Quality User' ||
    currentUser.role === 'Supply Chain Manager';

  const canRecordGrn =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('grn.record');

  const columns: Column<InboundReceiptDto>[] = [
    {
      key: 'grnNumber',
      header: 'GRN Number',
      sortable: true,
      render: (row) => <span className="font-bold text-[var(--brand-purple)]">{row.grnNumber}</span>,
    },
    {
      key: 'poNumber',
      header: 'PO Reference',
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{row.poNumber}</span>,
    },
    {
      key: 'asnNumber',
      header: 'ASN #',
      render: (row) => <span className="font-mono text-[11px] text-[var(--text-secondary)]">{row.asnNumber}</span>,
    },
    { key: 'supplierName', header: 'Supplier', sortable: true },
    {
      key: 'receivedQty',
      header: 'Received Qty',
      sortable: true,
      render: (row) => <span className="font-mono font-semibold">{row.receivedQty.toLocaleString()} PCS</span>,
    },
    {
      key: 'discrepancyQty',
      header: 'Rejected / Short',
      render: (row) =>
        row.discrepancyQty > 0 ? (
          <span className="font-mono text-rose-700 font-bold">-{row.discrepancyQty} PCS</span>
        ) : (
          <span className="text-emerald-700">None</span>
        ),
    },
    {
      key: 'qmsDisposition',
      header: 'QMS Verdict',
      render: (row) => <QmsDispositionBadge disposition={row.qmsDisposition} />,
    },
    {
      key: 'actions',
      header: 'Quality Gate',
      render: (row) =>
        row.qmsDisposition === 'QUARANTINE' ? (
          <Button
            variant="action"
            size="sm"
            loading={releasingId === row.id}
            disabled={!isQualityUser}
            icon={<FileCheck className="w-3.5 h-3.5" />}
            onClick={() => handleQmsRelease(row.id)}
          >
            Authorize QMS Release
          </Button>
        ) : row.quarantineReleased ? (
          <span className="text-[11px] text-emerald-700 font-semibold flex items-center gap-1">
            <CheckCircle2 className="w-3.5 h-3.5" /> Released &amp; Stock Updated
          </span>
        ) : (
          <span className="text-[11px] text-[var(--text-muted)]">—</span>
        ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Inbound &amp; Receiving</h1>
        {canRecordGrn && (
          <Button
            variant={showNewGrn ? 'outline' : 'primary'}
            size="sm"
            icon={<Plus className="w-3.5 h-3.5" />}
            onClick={() => setShowNewGrn((v) => !v)}
          >
            {showNewGrn ? 'Cancel GRN' : 'Record GRN'}
          </Button>
        )}
      </div>

      {showNewGrn && (
        <div className="flex flex-col gap-3 border-b border-[var(--border-line)] pb-4">
          <h2 className="text-sm font-bold">Record Goods Receipt (GRN)</h2>
          <form onSubmit={handleRecordGrn} className="grid grid-cols-1 sm:grid-cols-5 gap-3 text-xs items-end">
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">PO Reference</label>
              <input value={grnPoId} onChange={(e) => setGrnPoId(e.target.value)} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Received Qty</label>
              <input type="number" min={1} value={grnQty} onChange={(e) => setGrnQty(Number(e.target.value))} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Short / Rejected</label>
              <input type="number" min={0} value={grnRejected} onChange={(e) => setGrnRejected(Number(e.target.value))} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Initial QMS Status</label>
              <select value={grnQc} onChange={(e) => setGrnQc(e.target.value as 'pass' | 'conditional')} className="mt-1 w-full px-2.5 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]">
                <option value="conditional">Quarantine (Conditional)</option>
                <option value="pass">Pass (Usable)</option>
              </select>
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm">Save GRN</Button>
            </div>
          </form>
        </div>
      )}

      {feedback && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      {actionError && (
        <div className="py-2 px-3 bg-rose-50 border-l-4 border-rose-600 text-rose-800 text-xs">
          {actionError}
        </div>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={loadData} />
      ) : (
        <>
          {/* Section 1: Goods Receipt Notes & QMS Gate */}
          <section className="flex flex-col gap-3">
            <h2 className="text-sm font-bold border-b border-[var(--border-line)] pb-2">
              Goods Receipt Notes &amp; Quality Inspection ({totalCount.toLocaleString()})
            </h2>
            <DataTable
              data={receipts}
              columns={columns}
              loading={loading}
              pageSize={15}
              keyExtractor={(item) => item.id}
            />

            {totalPages > 1 && (
              <div className="flex items-center justify-between pt-2 border-t border-[var(--border-line)] text-xs text-[var(--text-secondary)]">
                <span>
                  Page {page} of {totalPages} ({totalCount.toLocaleString()} total GRNs)
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={page <= 1}
                    icon={<ChevronLeft className="w-3.5 h-3.5" />}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    Prev
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={page >= totalPages}
                    icon={<ChevronRight className="w-3.5 h-3.5" />}
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
          </section>

          {/* Section 2: Advance Shipment Notices (Dock Tracker) */}
          <section className="flex flex-col gap-3">
            <h2 className="text-sm font-bold border-b border-[var(--border-line)] pb-2">
              Advance Shipment Notices / Dock Tracker ({asns.length})
            </h2>
            <div className="overflow-x-auto border-b border-[var(--border-line)]">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                    <th className="py-2 pr-4">ASN #</th>
                    <th className="py-2 pr-4">PO #</th>
                    <th className="py-2 pr-4">Supplier</th>
                    <th className="py-2 pr-4">Ship Date</th>
                    <th className="py-2 pr-4">ETA</th>
                    <th className="py-2">E-Way Bill</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {asns.slice(0, 12).map((a) => (
                    <tr key={a.asn_id}>
                      <td className="py-2.5 pr-4 font-mono font-bold text-[var(--brand-purple)]">{a.asn_id}</td>
                      <td className="py-2.5 pr-4 font-mono">{a.po_id}</td>
                      <td className="py-2.5 pr-4 font-mono">{a.supplier_id}</td>
                      <td className="py-2.5 pr-4 font-mono">{a.ship_date}</td>
                      <td className="py-2.5 pr-4 font-mono">{a.eta}</td>
                      <td className="py-2.5 font-mono">{a.eway_bill_no}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
};
