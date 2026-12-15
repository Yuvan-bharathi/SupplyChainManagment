import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { DocumentCenterPanel } from '@/components/documents/DocumentCenterPanel';
import {
  FileSpreadsheet,
  Plus,
  RefreshCw,
  Award,
  CheckCircle2,
  AlertTriangle,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Sparkles,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { agentTriggersApi, procurementApi } from '@/services/api/supplyChainApi';
import type { RfqDto, SupplierQuoteDto } from '@/services/api/types';

interface QuoteLineDraft {
  materialId: string;
  materialName: string;
  maxQty: number;
  quantity: number;
  unitPrice: number;
  freight: number;
  dutyTax: number;
}

export const SourcingRfqManagementView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const { params, pathname, navigate } = useRouter();

  const [rfqs, setRfqs] = useState<RfqDto[]>([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [selectedRfqId, setSelectedRfqId] = useState<string>(params.rfqId || '');
  const [quotes, setQuotes] = useState<SupplierQuoteDto[]>([]);
  const [loadingRfqs, setLoadingRfqs] = useState(true);
  const [loadingQuotes, setLoadingQuotes] = useState(false);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  // Create RFQ form
  const [showNewRfq, setShowNewRfq] = useState(pathname === '/app/procurement/rfqs/new');
  const [newDeadline, setNewDeadline] = useState('2026-12-30');
  const [newSupplierIds, setNewSupplierIds] = useState('SUP-0001,SUP-0002');
  const [newLines, setNewLines] = useState<Array<{ materialId: string; quantity: number }>>([
    { materialId: 'MAT-0001', quantity: 200 },
  ]);

  // Submit Quote form
  const [showQuoteForm, setShowQuoteForm] = useState(false);
  const [quoteSupplierId, setQuoteSupplierId] = useState('SUP-0001');
  const [quoteLeadTime, setQuoteLeadTime] = useState(5);
  const [quoteCurrency, setQuoteCurrency] = useState('INR');
  const [quoteValidUntil, setQuoteValidUntil] = useState('2026-12-31');
  const [quotePaymentTerms, setQuotePaymentTerms] = useState('Net 30');
  const [quoteLineDrafts, setQuoteLineDrafts] = useState<QuoteLineDraft[]>([]);

  // Award form
  const [awardReason, setAwardReason] = useState('Lowest landed cost and reliable lead time');

  const canCreateRfq =
    currentUser.permissions.includes('system.all') || currentUser.permissions.includes('rfq.create');
  const canAward =
    currentUser.permissions.includes('system.all') || currentUser.permissions.includes('supplier.award.approve');

  const loadRfqs = useCallback(async () => {
    setLoadingRfqs(true);
    setLoadError(null);
    try {
      const res = await procurementApi.listRfqs({ plantId: currentPlant, page, limit: 10 });
      const list = res.items || [];
      setRfqs(list);
      setTotalPages(res.pagination?.totalPages || 1);
      const targetId = params.rfqId || selectedRfqId;
      if (targetId && list.some((r) => r.id === targetId)) {
        setSelectedRfqId(targetId);
      } else if (list.length > 0 && (!selectedRfqId || !list.some((r) => r.id === selectedRfqId))) {
        setSelectedRfqId(list[0].id);
      }
    } catch (err) {
      setRfqs([]);
      setLoadError(classifyApiError(err, 'Unable to load RFQs.'));
    } finally {
      setLoadingRfqs(false);
    }
  }, [currentPlant, page, params.rfqId, selectedRfqId]);

  useEffect(() => {
    void loadRfqs();
  }, [loadRfqs]);

  const selectedRfq = useMemo(
    () => rfqs.find((r) => r.id === selectedRfqId) || null,
    [rfqs, selectedRfqId],
  );

  const loadQuotes = useCallback(async (rfqId: string) => {
    if (!rfqId) {
      setQuotes([]);
      return;
    }
    setLoadingQuotes(true);
    try {
      const list = await procurementApi.listRfqQuotes(rfqId);
      setQuotes(Array.isArray(list) ? list : []);
    } catch {
      setQuotes([]);
    } finally {
      setLoadingQuotes(false);
    }
  }, []);

  useEffect(() => {
    if (selectedRfq?.id) {
      void loadQuotes(selectedRfq.id);
    }
  }, [selectedRfq?.id, loadQuotes]);

  const openQuoteModal = () => {
    if (!selectedRfq) return;
    const rfqLines =
      selectedRfq.lines && selectedRfq.lines.length > 0
        ? selectedRfq.lines
        : [{ materialId: selectedRfq.materialId, materialName: selectedRfq.materialName, quantity: selectedRfq.targetQuantity }];
    setQuoteLineDrafts(
      rfqLines.map((l) => ({
        materialId: l.materialId,
        materialName: l.materialName,
        maxQty: l.quantity,
        quantity: l.quantity,
        unitPrice: 100,
        freight: 5,
        dutyTax: 0,
      })),
    );
    setShowQuoteForm(true);
  };

  const handleCreateRfq = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyKey('create-rfq');
    setActionMsg(null);
    setActionError(null);
    try {
      const supIds = newSupplierIds
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const created = await procurementApi.createRfq({
        plantId: currentPlant,
        deadline: newDeadline,
        lines: newLines.map((l) => ({ materialId: l.materialId.trim(), quantity: Number(l.quantity) })),
        supplierIds: supIds.length > 0 ? supIds : undefined,
      });
      setActionMsg(`Created RFQ ${created.id} (${created.targetQuantity} units). Ready for supplier quote submission.`);
      setShowNewRfq(false);
      setSelectedRfqId(created.id);
      await loadRfqs();
    } catch (err: any) {
      setActionError(err?.message || 'Unable to create RFQ.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleSubmitQuote = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedRfq) return;
    setBusyKey('submit-quote');
    setActionMsg(null);
    setActionError(null);
    try {
      const submitted = await procurementApi.submitRfqQuote(selectedRfq.id, {
        supplierId: quoteSupplierId.trim(),
        leadTimeDays: Number(quoteLeadTime),
        currencyCode: quoteCurrency,
        validUntil: quoteValidUntil,
        paymentTerms: quotePaymentTerms,
        lines: quoteLineDrafts.map((l) => ({
          materialId: l.materialId,
          quantity: Number(l.quantity),
          unitPrice: Number(l.unitPrice),
          freight: Number(l.freight),
          dutyTax: Number(l.dutyTax),
        })),
      });
      setActionMsg(`Submitted quote ${submitted.quoteId} from ${submitted.supplierName} (${submitted.currencyCode}).`);
      setShowQuoteForm(false);
      await loadQuotes(selectedRfq.id);
      await loadRfqs();
    } catch (err: any) {
      setActionError(err?.message || 'Unable to submit supplier quote.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleRecommendAward = async () => {
    if (!selectedRfq) return;
    setBusyKey('ai-recommend-award');
    setActionMsg(null);
    setActionError(null);
    try {
      const rec = await agentTriggersApi.recommendRfqAward(selectedRfq.id);
      setActionMsg(
        `AI Recommendation (Human Approval Required): ${rec.rationale}`,
      );
      await loadQuotes(selectedRfq.id);
      await loadRfqs();
    } catch (err: any) {
      setActionError(err?.message || 'Unable to generate AI RFQ award recommendation.');
    } finally {
      setBusyKey(null);
    }
  };

  const handleAward = async (quoteId: string) => {
    if (!selectedRfq) return;
    setBusyKey(`award-${quoteId}`);
    setActionMsg(null);
    setActionError(null);
    try {
      const awd = await procurementApi.createAward({
        rfqId: selectedRfq.id,
        quoteId,
        reason: awardReason.trim() || 'Buyer selected best landed cost / lead-time balance',
      });
      setActionMsg(
        `Award ${awd.awardId} created for ${selectedRfq.id}. Purchase Order ${awd.poId} created in ${awd.poStatus} (Total: ${awd.currencyCode || 'INR'} ${Number(awd.totalCost || 0).toLocaleString()}).`,
      );
      await loadQuotes(selectedRfq.id);
      await loadRfqs();
    } catch (err: any) {
      setActionError(err?.message || 'Unable to award quote.');
    } finally {
      setBusyKey(null);
    }
  };

  const bestQuoteId = useMemo(() => {
    if (quotes.length === 0) return null;
    const sorted = [...quotes].sort((a, b) => {
      const aTotal = a.quotedTotalAmount ?? a.landedCost;
      const bTotal = b.quotedTotalAmount ?? b.landedCost;
      return aTotal - bTotal;
    });
    return sorted[0]?.quoteId || null;
  }, [quotes]);

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">RFQ &amp; Supplier Quote Comparison</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Submit verified supplier quotes per material line, compare landed costs, and award to create Purchase Orders (Plant {currentPlant})
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" icon={<RefreshCw className="w-3.5 h-3.5" />} onClick={() => void loadRfqs()} loading={loadingRfqs}>
            Refresh
          </Button>
          {selectedRfq && quotes.length > 0 && (
            <Button
              variant="secondary"
              size="sm"
              icon={<Sparkles className="w-3.5 h-3.5" />}
              onClick={() => void handleRecommendAward()}
              loading={busyKey === 'ai-recommend-award'}
            >
              AI Recommend Award
            </Button>
          )}
          {canCreateRfq && (
            <Button variant="primary" size="sm" icon={<Plus className="w-3.5 h-3.5" />} onClick={() => setShowNewRfq((v) => !v)}>
              New RFQ
            </Button>
          )}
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

      {showNewRfq && canCreateRfq && (
        <Card className="flex flex-col gap-3 border-2 border-[var(--brand-purple)]/30">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Create New RFQ Package (Plant {currentPlant})</h2>
          <form onSubmit={handleCreateRfq} className="flex flex-col gap-3 text-xs">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div>
                <label className="font-semibold text-[var(--text-secondary)]">Quote Deadline</label>
                <input
                  required
                  type="date"
                  value={newDeadline}
                  onChange={(e) => setNewDeadline(e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                />
              </div>
              <div>
                <label className="font-semibold text-[var(--text-secondary)]">Invited Suppliers (comma-separated)</label>
                <input
                  value={newSupplierIds}
                  onChange={(e) => setNewSupplierIds(e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                />
              </div>
            </div>
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-[var(--text-secondary)]">Material Lines</span>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => setNewLines((prev) => [...prev, { materialId: 'MAT-0002', quantity: 100 }])}
                >
                  + Add Material
                </Button>
              </div>
              {newLines.map((l, idx) => (
                <div key={idx} className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <input
                    required
                    value={l.materialId}
                    onChange={(e) =>
                      setNewLines((prev) => prev.map((x, i) => (i === idx ? { ...x, materialId: e.target.value } : x)))
                    }
                    className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                  />
                  <input
                    required
                    type="number"
                    min={1}
                    value={l.quantity}
                    onChange={(e) =>
                      setNewLines((prev) => prev.map((x, i) => (i === idx ? { ...x, quantity: Number(e.target.value) } : x)))
                    }
                    className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                  />
                  {newLines.length > 1 && (
                    <Button type="button" size="sm" variant="ghost" onClick={() => setNewLines((prev) => prev.filter((_, i) => i !== idx))}>
                      Remove
                    </Button>
                  )}
                </div>
              ))}
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm" loading={busyKey === 'create-rfq'}>
                Create RFQ
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={() => setShowNewRfq(false)}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => void loadRfqs()} />
      ) : loadingRfqs ? (
        <div className="h-56 rounded-xl border border-[var(--border-line)] bg-[var(--surface)] animate-pulse" />
      ) : rfqs.length === 0 ? (
        <Card className="p-8 text-center text-xs text-[var(--text-muted)]">
          No RFQs found for Plant {currentPlant}. Convert a Purchase Requisition or create a new RFQ above.
        </Card>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          {/* Left: RFQ Register */}
          <Card className="flex flex-col gap-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-[var(--text-primary)]">RFQs ({rfqs.length})</span>
              <div className="flex items-center gap-1 text-xs">
                <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} icon={<ChevronLeft className="w-3.5 h-3.5" />} />
                <span>{page}/{totalPages}</span>
                <Button size="sm" variant="ghost" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} icon={<ChevronRight className="w-3.5 h-3.5" />} />
              </div>
            </div>
            <div className="flex flex-col gap-2">
              {rfqs.map((r) => {
                const active = r.id === selectedRfq?.id;
                return (
                  <button
                    key={r.id}
                    type="button"
                    onClick={() => {
                      setSelectedRfqId(r.id);
                      setShowQuoteForm(false);
                    }}
                    className={`text-left p-3 rounded-lg border transition-colors cursor-pointer ${
                      active
                        ? 'border-[var(--brand-purple)] bg-[var(--brand-purple-soft)]'
                        : 'border-[var(--border-line)] bg-[var(--surface)] hover:bg-[var(--kg-bg-2)]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-bold text-xs text-[var(--brand-purple)]">{r.rfqNumber}</span>
                      <Badge variant={r.status.toUpperCase() === 'AWARDED' ? 'green' : 'blue'} size="sm">
                        {r.status}
                      </Badge>
                    </div>
                    <div className="text-xs font-semibold text-[var(--text-primary)] mt-1 truncate">{r.materialName}</div>
                    <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                      Qty: {r.targetQuantity.toLocaleString()} &bull; Due: {r.requiredDate}
                    </div>
                  </button>
                );
              })}
            </div>
          </Card>

          {/* Right: Selected RFQ Quotes & Comparison */}
          <Card className="lg:col-span-2 flex flex-col gap-4">
            {!selectedRfq ? (
              <p className="text-xs text-[var(--text-muted)]">Select an RFQ to inspect lines, submit quotes, and award.</p>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-3">
                  <div className="flex items-center gap-2.5">
                    <FileSpreadsheet className="w-5 h-5 text-[var(--brand-purple)]" />
                    <div>
                      <div className="flex items-center gap-2">
                        <h2 className="text-sm font-bold text-[var(--text-primary)]">{selectedRfq.rfqNumber}</h2>
                        <Badge variant={selectedRfq.status.toUpperCase() === 'AWARDED' ? 'green' : 'blue'} size="sm">
                          {selectedRfq.status}
                        </Badge>
                        {selectedRfq.linkedPoId && (
                          <button
                            type="button"
                            onClick={() => navigate(`/app/procurement/purchase-orders/${encodeURIComponent(selectedRfq.linkedPoId!)}`)}
                            className="text-xs font-mono text-emerald-700 underline inline-flex items-center gap-1 cursor-pointer"
                          >
                            PO: {selectedRfq.linkedPoId} <ArrowRight className="w-3 h-3" />
                          </button>
                        )}
                      </div>
                      <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                        Lines:{' '}
                        {selectedRfq.lines && selectedRfq.lines.length > 0
                          ? selectedRfq.lines.map((l) => `${l.materialId} (${l.quantity})`).join(', ')
                          : `${selectedRfq.materialId} (${selectedRfq.targetQuantity})`}
                      </div>
                    </div>
                  </div>
                  {canCreateRfq && selectedRfq.status.toUpperCase() === 'OPEN' && (
                    <Button size="sm" variant="primary" icon={<Plus className="w-3.5 h-3.5" />} onClick={openQuoteModal}>
                      Submit Supplier Quote
                    </Button>
                  )}
                </div>

                {showQuoteForm && canCreateRfq && (
                  <form onSubmit={handleSubmitQuote} className="p-3 rounded-lg border border-[var(--brand-purple)]/30 bg-[var(--kg-bg-2)] flex flex-col gap-3 text-xs">
                    <div className="font-bold text-[var(--text-primary)]">Submit Supplier Quote for {selectedRfq.rfqNumber}</div>
                    <div className="grid grid-cols-1 sm:grid-cols-5 gap-2">
                      <div>
                        <label className="font-semibold text-[var(--text-secondary)]">Supplier ID</label>
                        <input
                          required
                          value={quoteSupplierId}
                          onChange={(e) => setQuoteSupplierId(e.target.value)}
                          className="mt-1 w-full px-2 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                        />
                      </div>
                      <div>
                        <label className="font-semibold text-[var(--text-secondary)]">Lead Time (Days)</label>
                        <input
                          required
                          type="number"
                          min={1}
                          value={quoteLeadTime}
                          onChange={(e) => setQuoteLeadTime(Number(e.target.value))}
                          className="mt-1 w-full px-2 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                        />
                      </div>
                      <div>
                        <label className="font-semibold text-[var(--text-secondary)]">Currency</label>
                        <select
                          value={quoteCurrency}
                          onChange={(e) => setQuoteCurrency(e.target.value)}
                          className="mt-1 w-full px-2 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                        >
                          <option value="INR">INR</option>
                          <option value="USD">USD</option>
                          <option value="EUR">EUR</option>
                          <option value="CNY">CNY</option>
                        </select>
                      </div>
                      <div>
                        <label className="font-semibold text-[var(--text-secondary)]">Valid Until</label>
                        <input
                          required
                          type="date"
                          value={quoteValidUntil}
                          onChange={(e) => setQuoteValidUntil(e.target.value)}
                          className="mt-1 w-full px-2 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                        />
                      </div>
                      <div>
                        <label className="font-semibold text-[var(--text-secondary)]">Payment Terms</label>
                        <input
                          value={quotePaymentTerms}
                          onChange={(e) => setQuotePaymentTerms(e.target.value)}
                          className="mt-1 w-full px-2 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                        />
                      </div>
                    </div>

                    <div className="flex flex-col gap-2">
                      <div className="font-semibold text-[var(--text-secondary)]">Per-Material Quote Lines</div>
                      {quoteLineDrafts.map((ql, idx) => (
                        <div key={ql.materialId} className="grid grid-cols-2 sm:grid-cols-6 gap-2 items-end">
                          <div className="sm:col-span-2">
                            <span className="text-[11px] font-mono font-bold">{ql.materialId}</span>
                            <div className="text-[10px] text-[var(--text-muted)]">Max {ql.maxQty}</div>
                          </div>
                          <div>
                            <label className="text-[10px] text-[var(--text-secondary)]">Qty</label>
                            <input
                              type="number"
                              min={1}
                              max={ql.maxQty}
                              value={ql.quantity}
                              onChange={(e) =>
                                setQuoteLineDrafts((prev) =>
                                  prev.map((x, i) => (i === idx ? { ...x, quantity: Number(e.target.value) } : x)),
                                )
                              }
                              className="w-full px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                            />
                          </div>
                          <div>
                            <label className="text-[10px] text-[var(--text-secondary)]">Unit Price</label>
                            <input
                              type="number"
                              min={0.01}
                              step="0.01"
                              value={ql.unitPrice}
                              onChange={(e) =>
                                setQuoteLineDrafts((prev) =>
                                  prev.map((x, i) => (i === idx ? { ...x, unitPrice: Number(e.target.value) } : x)),
                                )
                              }
                              className="w-full px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                            />
                          </div>
                          <div>
                            <label className="text-[10px] text-[var(--text-secondary)]">Freight / Unit</label>
                            <input
                              type="number"
                              min={0}
                              step="0.01"
                              value={ql.freight}
                              onChange={(e) =>
                                setQuoteLineDrafts((prev) =>
                                  prev.map((x, i) => (i === idx ? { ...x, freight: Number(e.target.value) } : x)),
                                )
                              }
                              className="w-full px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                            />
                          </div>
                          <div>
                            <label className="text-[10px] text-[var(--text-secondary)]">Duty/Tax / Unit</label>
                            <input
                              type="number"
                              min={0}
                              step="0.01"
                              value={ql.dutyTax}
                              onChange={(e) =>
                                setQuoteLineDrafts((prev) =>
                                  prev.map((x, i) => (i === idx ? { ...x, dutyTax: Number(e.target.value) } : x)),
                                )
                              }
                              className="w-full px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                            />
                          </div>
                        </div>
                      ))}
                    </div>

                    <div className="flex gap-2">
                      <Button type="submit" size="sm" variant="primary" loading={busyKey === 'submit-quote'}>
                        Save Quote
                      </Button>
                      <Button type="button" size="sm" variant="outline" onClick={() => setShowQuoteForm(false)}>
                        Cancel
                      </Button>
                    </div>
                  </form>
                )}

                {canAward && selectedRfq.status.toUpperCase() === 'OPEN' && quotes.length > 0 && (
                  <div className="flex items-center gap-2 text-xs">
                    <label className="font-semibold text-[var(--text-secondary)] shrink-0">Award Rationale:</label>
                    <input
                      value={awardReason}
                      onChange={(e) => setAwardReason(e.target.value)}
                      className="flex-1 px-2.5 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    />
                  </div>
                )}

                {loadingQuotes ? (
                  <div className="h-32 rounded-lg bg-[var(--kg-bg-2)] animate-pulse" />
                ) : quotes.length === 0 ? (
                  <div className="p-6 text-center text-xs text-[var(--text-muted)] border border-dashed border-[var(--border-line)] rounded-lg">
                    No supplier quotes submitted yet for {selectedRfq.rfqNumber}. Use &ldquo;Submit Supplier Quote&rdquo; to record real supplier bids.
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs border-collapse">
                      <thead>
                        <tr className="bg-[var(--kg-bg-2)] border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                          <th className="px-3 py-2">Quote / Supplier</th>
                          <th className="px-3 py-2">Unit / Landed</th>
                          <th className="px-3 py-2">Line Breakdown</th>
                          <th className="px-3 py-2">Lead Time</th>
                          <th className="px-3 py-2">Status</th>
                          <th className="px-3 py-2 text-right">Human Award</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-line)]">
                        {quotes.map((q) => (
                          <tr key={q.quoteId} className={q.quoteId === bestQuoteId ? 'bg-emerald-50/40' : ''}>
                            <td className="px-3 py-2.5">
                              <div className="font-mono font-bold text-[var(--brand-purple)]">{q.quoteId}</div>
                              <div className="font-semibold text-[var(--text-primary)]">{q.supplierName}</div>
                              <div className="text-[10px] text-[var(--text-muted)]">{q.paymentTerms} &bull; Valid {q.validUntil}</div>
                            </td>
                            <td className="px-3 py-2.5 font-mono">
                              <div className="font-bold">
                                {q.currencyCode} {(q.quotedTotalAmount ?? q.landedCost).toLocaleString()}
                              </div>
                              <div className="text-[10px] text-[var(--text-muted)]">
                                Unit avg: {q.landedCost.toLocaleString()}
                              </div>
                            </td>
                            <td className="px-3 py-2.5">
                              {q.lines && q.lines.length > 0 ? (
                                <div className="flex flex-col gap-0.5 text-[11px] font-mono">
                                  {q.lines.map((l) => (
                                    <span key={l.quoteLineId}>
                                      {l.materialId}: {l.quantity} &times; {l.landedCost} = {l.lineTotal.toLocaleString()}
                                    </span>
                                  ))}
                                </div>
                              ) : (
                                <span className="text-[11px] text-[var(--text-muted)]">Header-level quote</span>
                              )}
                            </td>
                            <td className="px-3 py-2.5 font-mono">{q.leadTimeDays}d</td>
                            <td className="px-3 py-2.5">
                              <div className="flex flex-col gap-1 items-start">
                                <Badge variant={q.isSelected ? 'green' : 'neutral'} size="sm">
                                  {q.quoteStatus}
                                </Badge>
                                {q.quoteId === bestQuoteId && (
                                  <Badge variant="green" size="sm">Lowest Cost</Badge>
                                )}
                              </div>
                            </td>
                            <td className="px-3 py-2.5 text-right">
                              {canAward && selectedRfq.status.toUpperCase() === 'OPEN' && !selectedRfq.linkedPoId ? (
                                <Button
                                  size="sm"
                                  variant="primary"
                                  icon={<Award className="w-3.5 h-3.5" />}
                                  loading={busyKey === `award-${q.quoteId}`}
                                  onClick={() => void handleAward(q.quoteId)}
                                >
                                  Award Quote
                                </Button>
                              ) : q.isSelected ? (
                                <span className="text-emerald-700 font-semibold">Awarded</span>
                              ) : (
                                <span className="text-[var(--text-muted)]">-</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}
          </Card>
        </div>
      )}
      {selectedRfq && (
        <DocumentCenterPanel
          docType="rfq"
          entityId={selectedRfq.id}
          title={`RFQ & Quote Comparison Documents (${selectedRfq.rfqNumber})`}
          extraDocTypes={[{ docType: 'quote_comparison', label: 'Generate Quote Comparison' }]}
        />
      )}
    </div>
  );
};
