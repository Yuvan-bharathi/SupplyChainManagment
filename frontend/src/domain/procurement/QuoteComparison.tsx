import React from 'react';
import { BadgeCheck, Paperclip } from 'lucide-react';
import type { QuoteDto } from '@/services/api/types';
import { formatInr, formatMoney, NOT_AVAILABLE } from './format';

const MEASURES: Array<{ label: string; render: (q: QuoteDto) => React.ReactNode }> = [
  { label: 'Unit price', render: (q) => <span className="font-mono">{formatMoney(q.unitPrice, q.currencyCode)}</span> },
  {
    label: 'Landed cost',
    render: (q) => <span className="font-mono font-bold text-[var(--brand-purple)]">{formatInr(q.landedCostInr)}</span>,
  },
  { label: 'Lead time', render: (q) => (q.leadTimeDays === null ? NOT_AVAILABLE : `${q.leadTimeDays} days`) },
  { label: 'Quality score', render: (q) => (q.qualityRating === null ? NOT_AVAILABLE : `${q.qualityRating}%`) },
  { label: 'Risk tier', render: (q) => q.riskTier ?? NOT_AVAILABLE },
  { label: 'Payment terms', render: (q) => q.paymentTerms ?? NOT_AVAILABLE },
  {
    label: 'Files',
    render: (q) => (
      <span className="inline-flex items-center gap-1">
        <Paperclip className="w-3.5 h-3.5 text-[var(--text-muted)]" />
        {q.attachmentCount ?? NOT_AVAILABLE}
      </span>
    ),
  },
];

/** Suppliers side by side: one column per quote, one row per measure. */
export const QuoteComparison: React.FC<{
  quotes: QuoteDto[];
  selectedId: string | null;
  onSelect: (quoteId: string) => void;
}> = ({ quotes, selectedId, onSelect }) => {
  const cellClass = (q: QuoteDto) =>
    `px-4 py-2.5 border-l border-[var(--border-line)] cursor-pointer ${
      q.quoteId === selectedId
        ? 'bg-[var(--brand-purple-soft)] font-medium'
        : q.isRecommended
          ? 'bg-[var(--brand-purple-soft)]/50'
          : ''
    }`;

  return (
    <div className="overflow-x-auto">
      {/* Fixed layout keeps the supplier columns equal, so they read as a comparison. */}
      <table
        className="w-full table-fixed text-xs text-left border-collapse"
        style={{ minWidth: `${8 + quotes.length * 9}rem` }}
      >
        <thead>
          <tr className="border-b border-[var(--border-line)]">
            <th className="w-32 sticky left-0 bg-[var(--surface)] px-4 py-3 text-[11px] uppercase font-semibold text-[var(--text-secondary)]">
              Supplier
            </th>
            {quotes.map((q) => (
              <th key={q.quoteId} scope="col" className={`align-top ${cellClass(q)}`} onClick={() => onSelect(q.quoteId)}>
                {/* The button gives keyboard users the same access as a click. */}
                <button
                  type="button"
                  aria-pressed={q.quoteId === selectedId}
                  className="text-left text-sm font-bold text-[var(--text-primary)] hover:underline cursor-pointer"
                  onClick={() => onSelect(q.quoteId)}
                >
                  {q.supplierName}
                </button>
                <div className="mt-1 h-4 text-[11px]">
                  {q.isRecommended && (
                    <span className="inline-flex items-center gap-1 text-[var(--brand-purple)] font-bold">
                      <BadgeCheck className="w-3.5 h-3.5" /> Recommended
                    </span>
                  )}
                </div>
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--border-line)]">
          {MEASURES.map((measure) => (
            <tr key={measure.label}>
              <th
                scope="row"
                className="sticky left-0 bg-[var(--kg-bg-2)] px-4 py-2.5 text-[11px] uppercase font-semibold text-[var(--text-secondary)]"
              >
                {measure.label}
              </th>
              {quotes.map((q) => (
                <td key={q.quoteId} className={cellClass(q)} onClick={() => onSelect(q.quoteId)}>
                  {measure.render(q)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-[11px] text-[var(--text-muted)] mt-1.5">Select a supplier to open its attachment and recommendation.</p>
    </div>
  );
};
