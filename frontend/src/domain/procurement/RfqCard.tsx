import React, { useState } from 'react';
import { Award, CheckCircle2, FileSpreadsheet, ShieldCheck } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { procurementApi } from '@/services/api/supplyChainApi';
import type { RfqDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { QuoteComparison } from './QuoteComparison';
import { QuoteDetailPanel } from './QuoteDetailPanel';
import { formatNumber, formatStatus, NOT_AVAILABLE } from './format';

export const RfqCard: React.FC<{ rfq: RfqDto; onChanged: (message: string) => void | Promise<void> }> = ({
  rfq,
  onChanged,
}) => {
  const { currentUser } = useAuth();
  const { navigate } = useRouter();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [awarding, setAwarding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selected = rfq.quotes.find((q) => q.quoteId === selectedId);
  const isOpen = rfq.status === 'OPEN';
  // With no recorded recommendation the buyer chooses by selecting a quote.
  const target = selected ?? rfq.quotes.find((q) => q.isRecommended);
  const canAward =
    currentUser.permissions.includes('system.all') || currentUser.permissions.includes('supplier.award.approve');

  const award = async () => {
    if (!target) return;
    setAwarding(true);
    setError(null);
    try {
      const res = await procurementApi.createAward({
        rfqId: rfq.id,
        quoteId: target.quoteId,
        reason: `Buyer selected ${target.supplierName} (${target.quoteId})`,
      });
      await onChanged(`Award ${res.awardId} recorded and draft PO ${res.poId} created.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to record the award.');
    } finally {
      setAwarding(false);
    }
  };

  const awaiting = rfq.invitedSuppliers.filter((s) => !rfq.quotes.some((q) => q.supplierId === s.supplierId));

  return (
    <Card depth={2} className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-3">
        <div className="flex items-center gap-3">
          <FileSpreadsheet className="w-5 h-5 text-[var(--brand-purple)]" />
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                <button
                  type="button"
                  className="hover:underline cursor-pointer"
                  onClick={() => navigate(`/app/procurement/rfqs/${encodeURIComponent(rfq.id)}`)}
                >
                  {rfq.rfqNumber}
                </button>
                : {rfq.materialName ?? 'Material not recorded'}
              </h2>
              <Badge variant="blue" size="sm">{formatStatus(rfq.status)}</Badge>
              {rfq.linkedPoId && (
                <button
                  type="button"
                  className="cursor-pointer"
                  onClick={() => navigate(`/app/procurement/purchase-orders/${encodeURIComponent(rfq.linkedPoId!)}`)}
                >
                  <Badge variant="green" size="sm">PO: {rfq.linkedPoId}</Badge>
                </button>
              )}
            </div>
            <p className="text-xs text-[var(--text-muted)] mt-0.5">
              Target: {formatNumber(rfq.targetQuantity)} {rfq.unitOfMeasure ?? ''} &bull; Required by {rfq.requiredDate} &bull; Plant{' '}
              {rfq.plantId}
            </p>
          </div>
        </div>
        <span className="text-xs text-[var(--text-muted)]">
          {rfq.quotes.length} quotes &bull; {rfq.invitedSuppliers.length} suppliers invited
        </span>
      </div>

      {rfq.quotes.length === 0 ? (
        <p className="text-xs text-[var(--text-secondary)]">
          Awaiting supplier quotes
          {awaiting.length > 0 ? ` from ${awaiting.map((s) => s.supplierName).join(', ')}` : ''}.
        </p>
      ) : (
        // On wide screens the selected supplier's attachment sits beside the comparison; narrow screens stack them.
        <div className={`grid grid-cols-1 gap-4 items-start ${selected ? 'xl:grid-cols-2' : ''}`}>
          <div className="min-w-0">
            <QuoteComparison quotes={rfq.quotes} selectedId={selectedId} onSelect={setSelectedId} />
          </div>
          {selected && (
            <div className="min-w-0">
              <QuoteDetailPanel rfq={rfq} quote={selected} onClose={() => setSelectedId(null)} />
            </div>
          )}
        </div>
      )}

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
                ? `Decided by ${rfq.awardDecision.decidedBy ?? NOT_AVAILABLE}: ${rfq.awardDecision.reason}`
                : 'All PO awards require human Buyer approval before issuance to ERP.'}
            </span>
            {rfq.status === 'CLOSED_NO_AWARD' && rfq.awardDecision && (
              <span className="text-xs text-amber-700">
                This RFQ is closed with no award and no PO, although a recommendation record exists.
              </span>
            )}
            {error && <span className="text-xs text-rose-700">{error}</span>}
          </div>
        </div>

        {rfq.status === 'AWARDED' ? (
          <div className="flex items-center gap-2 text-emerald-700 font-bold text-xs">
            <CheckCircle2 className="w-4 h-4" /> Award recorded{rfq.linkedPoId ? ` • ${rfq.linkedPoId}` : ''}
          </div>
        ) : isOpen ? (
          <Button
            variant="primary"
            size="sm"
            loading={awarding}
            disabled={!canAward || !target}
            icon={<ShieldCheck className="w-4 h-4" />}
            onClick={award}
          >
            {target ? `Award ${target.supplierName} & Draft PO` : 'Select a quote to award'}
          </Button>
        ) : null}
      </div>
    </Card>
  );
};
