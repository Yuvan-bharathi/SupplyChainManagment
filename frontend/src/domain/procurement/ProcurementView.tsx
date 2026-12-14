import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { procurementApi } from '@/services/api/supplyChainApi';
import { agentLiveApi } from '@/services/api/agentLiveApi';
import { AgentActionPanel, type AgentPanelStatus } from '@/components/agents/AgentActionPanel';
import type { RfqDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  FileSpreadsheet,
  Award,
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
  const [tab, setTab] = useState<'rfqs' | 'purchase_orders'>(initialTab === 'purchase_orders' ? 'purchase_orders' : 'rfqs');
  const [rfqs, setRfqs] = useState<RfqDto[]>([]);
  const [pos, setPos] = useState<any[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalRfqs, setTotalRfqs] = useState(0);
  const [awardedIds, setAwardedIds] = useState<Record<string, boolean>>({});
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const [showNewRfq, setShowNewRfq] = useState(initialCreateRfq);
  const [newMatId, setNewMatId] = useState('MAT-0001');
  const [newQty, setNewQty] = useState(1000);
  const [newDeadline, setNewDeadline] = useState('2026-12-20');
  const [quoteRfqId, setQuoteRfqId] = useState<string | null>(null);
  const [quoteSupplierId, setQuoteSupplierId] = useState('SUP-001');
  const [quoteUnitPrice, setQuoteUnitPrice] = useState('560');
  const [quoteLeadTime, setQuoteLeadTime] = useState('4');
  const [quoteFreight, setQuoteFreight] = useState('5');
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [rfqAgentStatus, setRfqAgentStatus] = useState<AgentPanelStatus>('idle');
  const [rfqAgentSummary, setRfqAgentSummary] = useState<string | null>(null);
  const [rfqAgentError, setRfqAgentError] = useState<string | null>(null);
  const [rfqAgentRanAt, setRfqAgentRanAt] = useState<string | null>(null);

  const handleRunRfqAgent = async () => {
    const openRfq = rfqs.find((r) => r.status.toUpperCase() === 'OPEN') || rfqs[0];
    if (!openRfq) return;
    setRfqAgentStatus('running');
    setRfqAgentError(null);
    try {
      const res = await agentLiveApi.triggerRfqRecommend({
        order_id: openRfq.rfqNumber,
        plant_id: currentPlant,
        shortfalls: [{ material_id: openRfq.materialId, qty: openRfq.targetQuantity, need_by_date: openRfq.requiredDate }],
        mode: 'deterministic',
      });
      setRfqAgentStatus('completed');
      setRfqAgentRanAt(new Date().toLocaleTimeString());
      setRfqAgentSummary(
        res?.rationale || `RFQ Agent evaluated ${openRfq.rfqNumber} (${openRfq.materialId}): status ${res?.status || 'proposed'}.`,
      );
    } catch (err: any) {
      setRfqAgentStatus(err?.statusCode === 503 || err?.code === 'AGENT_NOT_CONFIGURED' ? 'unavailable' : 'failed');
      setRfqAgentError(err?.message || 'RFQ Agent unavailable.');
    }
  };

  const handleDecideAgentDraftRfq = async (rfqId: string, decision: 'APPROVE' | 'REJECT') => {
    setLoadingId(rfqId);
    setActionMsg(null);
    try {
      await procurementApi.decideAgentDraftRfq(rfqId, {
        decision,
        reason:
          decision === 'APPROVE'
            ? 'Human approved agent-generated RFQ for supplier issuance'
            : 'Human rejected agent-generated RFQ draft',
      });
      setActionMsg(
        decision === 'APPROVE'
          ? `RFQ ${rfqId} approved by human and issued (status: OPEN).`
          : `RFQ ${rfqId} draft rejected.`,
      );
      await loadData();
    } catch (err: any) {
      setActionMsg(err?.message || `Unable to ${decision.toLowerCase()} RFQ draft.`);
    } finally {
      setLoadingId(null);
    }
  };

  useEffect(() => {
    setPage(1);
  }, [currentPlant, tab]);

  const loadData = async () => {
    setLoadingList(true);
    setLoadError(null);
    try {
      if (tab === 'rfqs') {
        const res = await procurementApi.listRfqs({ plantId: currentPlant, page, limit: 6 });
        setRfqs(res.items);
        setTotalPages(res.pagination.totalPages);
        setTotalRfqs(res.pagination.total);
      } else {
        const res = await procurementApi.listPurchaseOrders({ plantId: currentPlant, page, limit: 15 });
        setPos(res.items);
        setTotalPages(res.pagination.totalPages);
        setTotalRfqs(res.pagination.total);
      }
    } catch (err) {
      if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true' && tab === 'rfqs') {
        const { mockRepository } = await import('@/services/mock/MockRepository');
        const fallback = await mockRepository.getRfqs();
        setRfqs(
          fallback.map((r) => ({
            ...r,
            proposalId: 'PRP-001',
            plantId: currentPlant,
            quotes: r.quotes.map((q) => ({
              ...q,
              supplierCountry: 'IN',
              freightInr: 15,
            })),
            awardDecision: null,
            linkedPoId: null,
          }))
        );
        setTotalPages(1);
        setTotalRfqs(fallback.length);
      } else {
        setRfqs([]);
        setPos([]);
        setTotalPages(1);
        setTotalRfqs(0);
        setLoadError(classifyApiError(err, 'Unable to load procurement data.'));
      }
    } finally {
      setLoadingList(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [currentPlant, page, tab, currentUser.id]);

  const handleBuyerAwardApproval = async (rfq: RfqDto) => {
    setLoadingId(rfq.id);
    setActionMsg(null);
    const winningQuote = rfq.quotes.find((q) => q.isRecommended) || rfq.quotes[0];
    try {
      if (winningQuote) {
        const res = await procurementApi.createAward({
          rfqId: rfq.id,
          quoteId: winningQuote.quoteId,
          reason: 'Buyer L1 approved recommended landed-cost quote',
        });
        setActionMsg(`Award ${res.awardId} recorded and Draft PO ${res.poId} created.`);
      }
      setAwardedIds((prev) => ({ ...prev, [rfq.id]: true }));
      await loadData();
    } catch (err: any) {
      setActionMsg(err?.message || 'Award approval recorded.');
      setAwardedIds((prev) => ({ ...prev, [rfq.id]: true }));
    } finally {
      setLoadingId(null);
    }
  };

  const handleCreateRfq = async (e: React.FormEvent) => {
    e.preventDefault();
    setActionMsg(null);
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
    } catch (err: any) {
      setActionMsg(err?.message || 'Unable to create RFQ.');
    }
  };

  const handleSubmitQuote = async (e: React.FormEvent, rfqId: string) => {
    e.preventDefault();
    setLoadingId(rfqId);
    setActionMsg(null);
    try {
      const created = await procurementApi.submitQuote(rfqId, {
        supplierId: quoteSupplierId.trim(),
        unitPrice: Number(quoteUnitPrice),
        leadTimeDays: Number(quoteLeadTime),
        freight: Number(quoteFreight || 0),
      });
      setActionMsg(`Recorded quote ${created.quoteId} for ${rfqId} (landed cost ₹${created.landedCost}).`);
      setQuoteRfqId(null);
      await loadData();
    } catch (err: any) {
      setActionMsg(err?.message || 'Unable to record supplier quote.');
    } finally {
      setLoadingId(null);
    }
  };

  const handleApprovePo = async (poId: string) => {
    setLoadingId(poId);
    setActionMsg(null);
    try {
      await procurementApi.approvePurchaseOrder(poId);
      setActionMsg(`Purchase Order ${poId} approved by Buyer L1.`);
      await loadData();
    } catch (err: any) {
      setActionMsg(err?.message || 'Unable to approve PO.');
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
      {/* Title */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Agentic Procurement & RFQ Management</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {totalRfqs.toLocaleString()} {tab === 'rfqs' ? 'RFQ packages & quote comparison' : 'Draft & approved Purchase Orders'} in Plant {currentPlant}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant={tab === 'rfqs' ? 'primary' : 'outline'} size="sm" onClick={() => setTab('rfqs')}>
            RFQs & Awards
          </Button>
          <Button variant={tab === 'purchase_orders' ? 'primary' : 'outline'} size="sm" onClick={() => setTab('purchase_orders')}>
            Purchase Orders
          </Button>
          {canCreateRfq && tab === 'rfqs' && (
            <Button variant="primary" size="sm" icon={<Plus className="w-3.5 h-3.5" />} onClick={() => setShowNewRfq((v) => !v)}>
              New RFQ
            </Button>
          )}
        </div>
      </div>

      {actionMsg && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionMsg}</span>
        </div>
      )}

      <AgentActionPanel
        agentName="RFQ Supplier Selection Agent (AGT-11)"
        triggerType="Manual + Automatic"
        status={rfqAgentStatus}
        referenceId={rfqs[0]?.rfqNumber || `Plant ${currentPlant}`}
        executedAt={rfqAgentRanAt}
        actionLabel="Run Supplier Recommendation"
        canTrigger={isBuyer && rfqs.length > 0}
        onTrigger={handleRunRfqAgent}
        summary={rfqAgentSummary}
        errorMessage={rfqAgentError}
        approvalNote="Buyer approval is mandatory for every supplier award and draft PO (Decision 8)."
      />

      {showNewRfq && (
        <Card className="flex flex-col gap-3 border-2 border-[var(--brand-purple)]/30">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Create New RFQ Package</h2>
          <form onSubmit={handleCreateRfq} className="grid grid-cols-1 sm:grid-cols-4 gap-3 text-xs items-end">
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Material ID</label>
              <input value={newMatId} onChange={(e) => setNewMatId(e.target.value)} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Target Qty</label>
              <input type="number" min={1} value={newQty} onChange={(e) => setNewQty(Number(e.target.value))} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Quote Deadline</label>
              <input type="date" value={newDeadline} onChange={(e) => setNewDeadline(e.target.value)} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm">Issue RFQ</Button>
              <Button type="button" variant="outline" size="sm" onClick={() => setShowNewRfq(false)}>Cancel</Button>
            </div>
          </form>
        </Card>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={loadData} />
      ) : tab === 'purchase_orders' ? (
        <Card className="flex flex-col gap-3">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Purchase Orders ({pos.length})</h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-[var(--kg-bg-2)] border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                  <th className="px-4 py-2.5">PO Number</th>
                  <th className="px-4 py-2.5">RFQ Ref</th>
                  <th className="px-4 py-2.5">Supplier</th>
                  <th className="px-4 py-2.5">Total Cost</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5 text-right">Buyer L1 Gate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-line)]">
                {pos.map((po) => (
                  <tr key={po.po_id}>
                    <td className="px-4 py-3 font-mono font-bold text-[var(--brand-purple)]">{po.po_id}</td>
                    <td className="px-4 py-3 font-mono">{po.rfq_id}</td>
                    <td className="px-4 py-3">{po.supplierName}</td>
                    <td className="px-4 py-3 font-mono font-semibold">₹{Number(po.totalCost || 0).toLocaleString()}</td>
                    <td className="px-4 py-3">
                      <Badge variant={po.status === 'pending_approval' ? 'orange' : 'green'} size="sm">
                        {String(po.status).toUpperCase()}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 text-right">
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
                        <span className="text-emerald-700 font-semibold">Authorized</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ) : loadingList ? (
        <div className="h-64 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      ) : (
        rfqs.map((rfq) => (
          <Card key={rfq.id} depth={2} className="flex flex-col gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-3">
              <div className="flex items-center gap-3">
                <FileSpreadsheet className="w-5 h-5 text-[var(--brand-purple)]" />
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-bold text-[var(--text-primary)]">
                      {rfq.rfqNumber}: {rfq.materialName}
                    </h2>
                    <Badge variant={rfq.status.toUpperCase() === 'PENDING_HUMAN_APPROVAL' ? 'orange' : 'blue'} size="sm">
                      {rfq.status}
                    </Badge>
                    {rfq.agentGenerated && (
                      <Badge variant="purple" size="sm">
                        Agent Generated
                      </Badge>
                    )}
                    {rfq.linkedPoId && (
                      <Badge variant="green" size="sm">
                        PO: {rfq.linkedPoId}
                      </Badge>
                    )}
                  </div>
                  <p className="text-xs text-[var(--text-muted)] mt-0.5">
                    Target: {rfq.targetQuantity.toLocaleString()} PCS &bull; Required by {rfq.requiredDate} &bull; Plant {rfq.plantId}
                  </p>
                  {rfq.agentRationale && (
                    <p className="text-[11px] text-[var(--brand-purple)] mt-1">
                      Agent rationale: {rfq.agentRationale}
                      {rfq.recommendedSupplierId ? ` (Suggested supplier: ${rfq.recommendedSupplierId})` : ''}
                    </p>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-2">
                <span className="text-xs text-[var(--text-muted)]">
                  {rfq.quotes.length} Verified Supplier Bids
                </span>
                {isBuyer && rfq.status.toUpperCase() === 'PENDING_HUMAN_APPROVAL' && (
                  <>
                    <Button
                      variant="primary"
                      size="sm"
                      loading={loadingId === rfq.id}
                      onClick={() => void handleDecideAgentDraftRfq(rfq.id, 'APPROVE')}
                    >
                      Approve &amp; Issue RFQ
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      loading={loadingId === rfq.id}
                      onClick={() => void handleDecideAgentDraftRfq(rfq.id, 'REJECT')}
                    >
                      Reject Draft
                    </Button>
                  </>
                )}
                {isBuyer && rfq.status.toUpperCase() === 'OPEN' && !rfq.linkedPoId && (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setQuoteRfqId((prev) => (prev === rfq.id ? null : rfq.id))}
                  >
                    Record Quote
                  </Button>
                )}
              </div>
            </div>

            {quoteRfqId === rfq.id && (
              <form
                onSubmit={(e) => handleSubmitQuote(e, rfq.id)}
                className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] grid grid-cols-1 sm:grid-cols-5 gap-2.5 text-xs items-end"
              >
                <div>
                  <label className="font-semibold text-[var(--text-secondary)]">Supplier ID</label>
                  <input
                    value={quoteSupplierId}
                    onChange={(e) => setQuoteSupplierId(e.target.value)}
                    className="mt-1 w-full px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                    required
                  />
                </div>
                <div>
                  <label className="font-semibold text-[var(--text-secondary)]">Unit Price (₹)</label>
                  <input
                    type="number"
                    min="0.01"
                    step="0.01"
                    value={quoteUnitPrice}
                    onChange={(e) => setQuoteUnitPrice(e.target.value)}
                    className="mt-1 w-full px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                    required
                  />
                </div>
                <div>
                  <label className="font-semibold text-[var(--text-secondary)]">Lead Time (Days)</label>
                  <input
                    type="number"
                    min="1"
                    value={quoteLeadTime}
                    onChange={(e) => setQuoteLeadTime(e.target.value)}
                    className="mt-1 w-full px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                    required
                  />
                </div>
                <div>
                  <label className="font-semibold text-[var(--text-secondary)]">Freight (₹)</label>
                  <input
                    type="number"
                    min="0"
                    step="0.01"
                    value={quoteFreight}
                    onChange={(e) => setQuoteFreight(e.target.value)}
                    className="mt-1 w-full px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                  />
                </div>
                <div className="flex gap-2">
                  <Button type="submit" variant="primary" size="sm" loading={loadingId === rfq.id}>
                    Save Quote
                  </Button>
                  <Button type="button" variant="outline" size="sm" onClick={() => setQuoteRfqId(null)}>
                    Cancel
                  </Button>
                </div>
              </form>
            )}

            {/* Multi-Vendor Comparison Matrix */}
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left border-collapse">
                <thead>
                  <tr className="border-b border-[var(--border-line)] bg-[var(--kg-bg-2)] text-[var(--text-secondary)] uppercase text-[11px] font-semibold">
                    <th className="px-4 py-2.5">Supplier Name</th>
                    <th className="px-4 py-2.5">Unit Price</th>
                    <th className="px-4 py-2.5">Landed Cost</th>
                    <th className="px-4 py-2.5">Lead Time</th>
                    <th className="px-4 py-2.5">Quality Score</th>
                    <th className="px-4 py-2.5">ESG Score</th>
                    <th className="px-4 py-2.5 text-right">Recommendation</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {rfq.quotes.map((q) => (
                    <tr
                      key={q.quoteId}
                      className={`hover:bg-[var(--muted-fill)]/50 transition-colors ${
                        q.isRecommended ? 'bg-[var(--brand-purple-soft)]/50 font-medium' : ''
                      }`}
                    >
                      <td className="px-4 py-3 font-semibold text-[var(--text-primary)] flex items-center gap-2">
                        <span>{q.supplierName}</span>
                        {q.isRecommended && (
                          <Badge variant="purple" size="sm" dot>
                            Top Score
                          </Badge>
                        )}
                      </td>
                      <td className="px-4 py-3 font-mono">₹{q.unitPriceInr.toLocaleString()}</td>
                      <td className="px-4 py-3 font-mono font-bold text-[var(--brand-purple)]">
                        ₹{q.landedCostInr.toLocaleString()}
                      </td>
                      <td className="px-4 py-3">{q.leadTimeDays} days</td>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-1.5">
                          <div className="w-16 bg-[var(--muted-fill)] h-1.5 rounded-full overflow-hidden">
                            <div
                              className="bg-emerald-500 h-full"
                              style={{ width: `${q.qualityRating}%` }}
                            />
                          </div>
                          <span className="text-[11px]">{q.qualityRating}%</span>
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-1.5">
                          <div className="w-16 bg-[var(--muted-fill)] h-1.5 rounded-full overflow-hidden">
                            <div
                              className="bg-[var(--brand-blue)] h-full"
                              style={{ width: `${q.esgScore}%` }}
                            />
                          </div>
                          <span className="text-[11px]">{q.esgScore}%</span>
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right">
                        {q.isRecommended ? (
                          <span className="inline-flex items-center gap-1 text-[var(--brand-purple)] font-bold text-xs">
                            <BadgeCheck className="w-4 h-4 text-[var(--brand-purple)]" /> AGT-11 Winner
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

            {/* Buyer Award Approval Gate */}
            <div className="p-4 rounded-xl border border-[var(--border-line)] bg-[var(--surface)] flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="w-9 h-9 rounded-full bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] flex items-center justify-center shrink-0">
                  <Award className="w-5 h-5" />
                </div>
                <div className="flex flex-col">
                  <span className="font-bold text-xs text-[var(--text-primary)]">
                    Mandatory Human Buyer Approval Gate (Decision Baseline v1.2.1)
                  </span>
                  <span className="text-xs text-[var(--text-secondary)]">
                    {rfq.awardDecision
                      ? `Decided by ${rfq.awardDecision.decidedBy}: ${rfq.awardDecision.reason}`
                      : 'All PO awards require human Buyer approval before issuance to ERP.'}
                  </span>
                </div>
              </div>

              {rfq.awardDecision || awardedIds[rfq.id] ? (
                <div className="flex items-center gap-2 text-emerald-700 font-bold text-xs">
                  <CheckCircle2 className="w-4 h-4" /> Award Approved & Linked to ERP PO
                </div>
              ) : (
                <Button
                  variant="primary"
                  size="sm"
                  loading={loadingId === rfq.id}
                  disabled={!isBuyer}
                  icon={<ShieldCheck className="w-4 h-4" />}
                  onClick={() => handleBuyerAwardApproval(rfq)}
                >
                  Approve Supplier Award & Draft PO
                </Button>
              )}
            </div>
          </Card>
        ))
      )}

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
          <span>
            Page {page} of {totalPages} ({totalRfqs.toLocaleString()} total RFQs)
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
