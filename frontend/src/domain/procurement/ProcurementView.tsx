import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { inventoryApi, procurementApi } from '@/services/api/supplyChainApi';
import type { InventorySummaryDto, RfqDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import {
  classifyApiError,
  formatMutationError,
  type ClassifiedApiError,
} from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  FileSpreadsheet,
  BadgeCheck,
  ShieldCheck,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Plus,
} from 'lucide-react';

export const ProcurementView: React.FC<{
  initialTab?: 'rfqs' | 'purchase_orders' | 'awards';
  initialCreateRfq?: boolean;
}> = ({ initialTab = 'rfqs', initialCreateRfq = false }) => {
  const { currentUser, currentPlant } = useAuth();
  const [rfqs, setRfqs] = useState<RfqDto[]>([]);
  const [pos, setPos] = useState<any[]>([]);
  const [materials, setMaterials] = useState<InventorySummaryDto[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalRfqs, setTotalRfqs] = useState(0);
  const [selectedQuotes, setSelectedQuotes] = useState<Record<string, string>>({});
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const [showNewRfq, setShowNewRfq] = useState(initialCreateRfq || initialTab === 'rfqs');
  const [newMatId, setNewMatId] = useState('MAT-0001');
  const [newQty, setNewQty] = useState(1000);
  const [newDeadline, setNewDeadline] = useState('2026-12-20');
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);

  useEffect(() => {
    setPage(1);
  }, [currentPlant]);

  const loadData = async () => {
    setLoadingList(true);
    setLoadError(null);
    try {
      const [rfqRes, poRes, matRes] = await Promise.all([
        procurementApi.listRfqs({ plantId: currentPlant, page, limit: 6 }),
        procurementApi.listPurchaseOrders({ plantId: currentPlant, page: 1, limit: 15 }),
        inventoryApi.getSummary(currentPlant, true).catch(() => [] as InventorySummaryDto[]),
      ]);
      setRfqs(rfqRes.items);
      setTotalPages(rfqRes.pagination.totalPages);
      setTotalRfqs(rfqRes.pagination.total);
      setPos(poRes.items);
      if (matRes.length > 0) setMaterials(matRes);
    } catch (err) {
      setRfqs([]);
      setPos([]);
      setTotalPages(1);
      setTotalRfqs(0);
      setLoadError(classifyApiError(err, 'Unable to load procurement data.'));
    } finally {
      setLoadingList(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [currentPlant, page, currentUser.id]);

  const handleBuyerAwardApproval = async (rfq: RfqDto) => {
    setLoadingId(rfq.id);
    setActionMsg(null);
    setActionErr(null);
    const chosenId = selectedQuotes[rfq.id];
    const winningQuote =
      rfq.quotes.find((q) => q.quoteId === chosenId) ||
      rfq.quotes.find((q) => q.isRecommended) ||
      rfq.quotes[0];
    try {
      if (!winningQuote) {
        setActionErr('No supplier quote available to award.');
        return;
      }
      const res = await procurementApi.createAward({
        rfqId: rfq.id,
        quoteId: winningQuote.quoteId,
        reason: `Buyer L1 awarded ${winningQuote.supplierName} (Landed ₹${winningQuote.landedCostInr})`,
      });
      setActionMsg(`Award ${res.awardId} recorded and Draft PO ${res.poId} created.`);
      await loadData();
    } catch (err: unknown) {
      setActionErr(formatMutationError(err, 'Unable to approve supplier award.'));
    } finally {
      setLoadingId(null);
    }
  };

  const handleCreateRfq = async (e: React.FormEvent) => {
    e.preventDefault();
    setActionMsg(null);
    setActionErr(null);
    try {
      const created = await procurementApi.createRfq({
        materialId: newMatId,
        quantity: Number(newQty),
        deadline: newDeadline,
        plantId: currentPlant,
      });
      setActionMsg(`Created ${created.rfqNumber} with ${created.quotesCount} supplier bids.`);
      setShowNewRfq(false);
      await loadData();
    } catch (err: unknown) {
      setActionErr(formatMutationError(err, 'Unable to create RFQ.'));
    }
  };

  const handleApprovePo = async (poId: string) => {
    setLoadingId(poId);
    setActionMsg(null);
    setActionErr(null);
    try {
      await procurementApi.approvePurchaseOrder(poId);
      setActionMsg(`Purchase Order ${poId} approved by Buyer L1.`);
      await loadData();
    } catch (err: unknown) {
      setActionErr(formatMutationError(err, 'Unable to approve PO.'));
    } finally {
      setLoadingId(null);
    }
  };

  const isBuyer =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('supplier.award.approve') ||
    currentUser.role === 'Buyer / Procurement User' ||
    currentUser.role === 'Supply Chain Manager';

  const canCreateRfq =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('rfq.create');

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">RFQ &amp; Sourcing</h1>
        <div className="flex flex-wrap items-center gap-2">
          {canCreateRfq && (
            <Button
              variant={showNewRfq ? 'outline' : 'primary'}
              size="sm"
              icon={<Plus className="w-3.5 h-3.5" />}
              onClick={() => setShowNewRfq((v) => !v)}
            >
              {showNewRfq ? 'Hide New RFQ' : 'New RFQ'}
            </Button>
          )}
        </div>
      </div>

      {/* Summary Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-6 py-2.5 border-y border-[var(--border-line)] text-xs">
        <div>
          <span className="text-[var(--text-secondary)] uppercase text-[11px] font-semibold block">
            Open RFQs ({currentPlant})
          </span>
          <span className="font-mono text-lg font-bold text-[var(--text-primary)]">
            {totalRfqs.toLocaleString()}
          </span>
        </div>
        <div>
          <span className="text-[var(--text-secondary)] uppercase text-[11px] font-semibold block">
            Purchase Orders Loaded
          </span>
          <span className="font-mono text-lg font-bold text-[var(--brand-purple)]">
            {pos.length} ({pos.filter((p) => p.status === 'pending_approval' || p.status === 'draft').length} pending Buyer L1)
          </span>
        </div>
        <div>
          <span className="text-[var(--text-secondary)] uppercase text-[11px] font-semibold block">
            Mandatory Gate (AGT-11)
          </span>
          <span className="font-semibold text-[var(--text-primary)]">
            Human Buyer Award &rarr; Draft PO Approval &rarr; ERP PO
          </span>
        </div>
      </div>

      {actionMsg && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionMsg}</span>
        </div>
      )}

      {actionErr && (
        <div className="py-2 px-3 bg-rose-50 border-l-4 border-rose-600 text-xs text-rose-800">
          {actionErr}
        </div>
      )}

      {/* Inline Issue RFQ Form */}
      {showNewRfq && canCreateRfq && (
        <div className="flex flex-col gap-3 border-b border-[var(--border-line)] pb-4">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Issue New RFQ (AGT-11 Sourcing)</h2>
          <form onSubmit={handleCreateRfq} className="grid grid-cols-1 sm:grid-cols-4 gap-3 text-xs items-end">
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Material</label>
              {materials.length > 0 ? (
                <select
                  value={newMatId}
                  onChange={(e) => setNewMatId(e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                >
                  {materials.map((m) => (
                    <option key={m.materialId} value={m.materialId}>
                      {m.materialId} — {m.materialName}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  value={newMatId}
                  onChange={(e) => setNewMatId(e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                />
              )}
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Target Qty</label>
              <input
                type="number"
                min={1}
                value={newQty}
                onChange={(e) => setNewQty(Number(e.target.value))}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
              />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Quote Deadline</label>
              <input
                type="date"
                value={newDeadline}
                onChange={(e) => setNewDeadline(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              />
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm">Issue RFQ</Button>
              <Button type="button" variant="outline" size="sm" onClick={() => setShowNewRfq(false)}>Cancel</Button>
            </div>
          </form>
        </div>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={loadData} />
      ) : loadingList ? (
        <div className="h-48 animate-pulse" />
      ) : (
        <>
          {/* Section 1: Purchase Orders Buyer Gate */}
          <section className="flex flex-col gap-3">
            <h2 className="text-sm font-bold text-[var(--text-primary)] border-b border-[var(--border-line)] pb-2">
              Draft &amp; Official Purchase Orders ({pos.length})
            </h2>
            <div className="overflow-x-auto border-b border-[var(--border-line)]">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                    <th className="py-2 pr-4">PO Number</th>
                    <th className="py-2 pr-4">RFQ Ref</th>
                    <th className="py-2 pr-4">Supplier</th>
                    <th className="py-2 pr-4">Total Cost</th>
                    <th className="py-2 pr-4">Status</th>
                    <th className="py-2 text-right">Buyer L1 Gate</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {pos.slice(0, 8).map((po) => (
                    <tr key={po.po_id}>
                      <td className="py-2.5 pr-4 font-mono font-bold text-[var(--brand-purple)]">{po.po_id}</td>
                      <td className="py-2.5 pr-4 font-mono">{po.rfq_id}</td>
                      <td className="py-2.5 pr-4">{po.supplierName}</td>
                      <td className="py-2.5 pr-4 font-mono font-semibold">₹{Number(po.totalCost || 0).toLocaleString()}</td>
                      <td className="py-2.5 pr-4">
                        <Badge variant={po.status === 'pending_approval' || po.status === 'draft' ? 'orange' : 'green'} size="sm">
                          {String(po.status).toUpperCase()}
                        </Badge>
                      </td>
                      <td className="py-2.5 text-right">
                        {po.status === 'pending_approval' || po.status === 'draft' ? (
                          <Button
                            variant="primary"
                            size="sm"
                            disabled={!isBuyer}
                            loading={loadingId === po.po_id}
                            onClick={() => handleApprovePo(po.po_id)}
                          >
                            Approve PO
                          </Button>
                        ) : (
                          <span className="text-emerald-700 font-semibold">ERP Issued</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Section 2: Multi-Vendor RFQs & Award Recommendations */}
          <section className="flex flex-col gap-5">
            <h2 className="text-sm font-bold text-[var(--text-primary)] border-b border-[var(--border-line)] pb-2">
              Active RFQs &amp; Supplier Quote Comparison ({rfqs.length} of {totalRfqs})
            </h2>
            {rfqs.map((rfq) => {
              const chosenId =
                selectedQuotes[rfq.id] ||
                rfq.quotes.find((q) => q.isRecommended)?.quoteId ||
                rfq.quotes[0]?.quoteId ||
                '';
              return (
                <div key={rfq.id} className="flex flex-col gap-3 border-b border-[var(--border-line)] pb-5">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2.5">
                      <FileSpreadsheet className="w-4 h-4 text-[var(--brand-purple)]" />
                      <span className="text-sm font-bold text-[var(--text-primary)]">
                        {rfq.rfqNumber}: {rfq.materialName}
                      </span>
                      <Badge variant="blue" size="sm">{rfq.status}</Badge>
                      {rfq.linkedPoId && (
                        <Badge variant="green" size="sm">PO: {rfq.linkedPoId}</Badge>
                      )}
                    </div>
                    <span className="text-xs font-mono text-[var(--text-muted)]">
                      Target: {rfq.targetQuantity.toLocaleString()} PCS &bull; Due: {rfq.requiredDate}
                    </span>
                  </div>

                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-left border-collapse">
                      <thead>
                        <tr className="border-b border-[var(--border-line)] text-[var(--text-secondary)] uppercase text-[11px]">
                          <th className="py-2 pr-3">Select</th>
                          <th className="py-2 pr-4">Supplier Name</th>
                          <th className="py-2 pr-4">Unit Price</th>
                          <th className="py-2 pr-4">Landed Cost</th>
                          <th className="py-2 pr-4">Lead Time</th>
                          <th className="py-2 pr-4">Quality</th>
                          <th className="py-2 pr-4">ESG</th>
                          <th className="py-2 text-right">Match</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-line)]">
                        {rfq.quotes.map((q) => (
                          <tr
                            key={q.quoteId}
                            onClick={() =>
                              !rfq.awardDecision &&
                              setSelectedQuotes((prev) => ({ ...prev, [rfq.id]: q.quoteId }))
                            }
                            className={`cursor-pointer ${
                              q.quoteId === chosenId
                                ? 'bg-[var(--brand-purple-soft)]/50 font-medium'
                                : 'hover:bg-[var(--muted-fill)]/40'
                            }`}
                          >
                            <td className="py-2.5 pr-3">
                              <input
                                type="radio"
                                name={`rfq-${rfq.id}`}
                                checked={q.quoteId === chosenId}
                                disabled={Boolean(rfq.awardDecision)}
                                onChange={() =>
                                  setSelectedQuotes((prev) => ({ ...prev, [rfq.id]: q.quoteId }))
                                }
                              />
                            </td>
                            <td className="py-2.5 pr-4 font-semibold text-[var(--text-primary)]">
                              <span className="inline-flex items-center gap-2">
                                {q.supplierName}
                                {q.isRecommended && <Badge variant="purple" size="sm">Recommended</Badge>}
                              </span>
                            </td>
                            <td className="py-2.5 pr-4 font-mono">₹{q.unitPriceInr.toLocaleString()}</td>
                            <td className="py-2.5 pr-4 font-mono font-bold text-[var(--brand-purple)]">
                              ₹{q.landedCostInr.toLocaleString()}
                            </td>
                            <td className="py-2.5 pr-4 font-mono">{q.leadTimeDays} days</td>
                            <td className="py-2.5 pr-4 font-mono">{q.qualityRating}%</td>
                            <td className="py-2.5 pr-4 font-mono">{q.esgScore}%</td>
                            <td className="py-2.5 text-right">
                              {q.isRecommended ? (
                                <span className="inline-flex items-center gap-1 text-[var(--brand-purple)] font-bold">
                                  <BadgeCheck className="w-4 h-4" /> AGT-11 Top
                                </span>
                              ) : (
                                <span className="text-[var(--text-muted)]">—</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-xs">
                    <span className="text-[var(--text-secondary)]">
                      {rfq.awardDecision ? `Approved by ${rfq.awardDecision.decidedBy}` : 'Pending Buyer Award Decision'}
                    </span>
                    {rfq.awardDecision ? (
                      <span className="flex items-center gap-1.5 text-emerald-700 font-bold">
                        <CheckCircle2 className="w-4 h-4" /> Awarded ({rfq.awardDecision.awardId})
                      </span>
                    ) : (
                      <Button
                        variant="primary"
                        size="sm"
                        loading={loadingId === rfq.id}
                        disabled={!isBuyer}
                        icon={<ShieldCheck className="w-4 h-4" />}
                        onClick={() => handleBuyerAwardApproval(rfq)}
                      >
                        Approve Selected Award &amp; Draft PO
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </section>
        </>
      )}

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
          <span>
            Page {page} of {totalPages} ({totalRfqs.toLocaleString()} RFQs)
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
    </div>
  );
};
