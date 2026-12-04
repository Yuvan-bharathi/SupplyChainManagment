import React, { useCallback, useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { RecordLink } from '@/components/navigation/RecordLink';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { procurementApi } from '@/services/api/supplyChainApi';
import type { ProcurementHistoryDto, RfqHistoryRowDto } from '@/services/api/types';
import { formatNumber, formatStatus, NOT_AVAILABLE } from './format';

const PAGE_SIZE = 15;
const NO_FILTERS = { dateFrom: '', dateTo: '', materialId: '', supplierId: '' };

const CSV_COLUMNS: Array<[string, (r: RfqHistoryRowDto) => string | number | null]> = [
  ['RFQ', (r) => r.rfqId],
  ['Created', (r) => r.createdOn],
  ['Plant', (r) => r.plantId],
  ['Material', (r) => r.materialId],
  ['Material name', (r) => r.materialName],
  ['Quantity', (r) => r.quantity],
  ['Status', (r) => r.status],
  ['Invited', (r) => r.invitedCount],
  ['Quotes', (r) => r.quoteCount],
  ['Awarded to', (r) => r.awardedSupplier],
  ['Award approval', (r) => r.awardApproval],
  ['Days to award', (r) => r.daysToAward],
  ['Purchase order', (r) => r.poId],
];

function csvCell(value: string | number | null): string {
  let text = value === null ? '' : String(value);
  // A leading formula character would be executed by spreadsheet programs.
  if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return `"${text.replace(/"/g, '""')}"`;
}

function downloadCsv(rows: RfqHistoryRowDto[], plant: string) {
  const lines = [
    CSV_COLUMNS.map(([header]) => csvCell(header)).join(','),
    ...rows.map((row) => CSV_COLUMNS.map(([, read]) => csvCell(read(row))).join(',')),
  ];
  const url = URL.createObjectURL(new Blob([`﻿${lines.join('\r\n')}`], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `rfq-history-${plant}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const Figure: React.FC<{ label: string; value: string; detail: string }> = ({ label, value, detail }) => (
  <Card className="flex flex-col gap-1 !p-4">
    <span className="text-xs font-medium text-[var(--text-secondary)]">{label}</span>
    <span className="text-2xl font-bold text-[var(--text-primary)]">{value}</span>
    <span className="text-[11px] text-[var(--text-muted)]">{detail}</span>
  </Card>
);

const inputClass = 'mt-1 w-full px-2.5 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-normal';

export const RfqHistory: React.FC = () => {
  const { currentUser, currentPlant } = useAuth();
  const [filters, setFilters] = useState(NO_FILTERS);
  const [data, setData] = useState<ProcurementHistoryDto | null>(null);
  const [error, setError] = useState<ClassifiedApiError | null>(null);
  const [page, setPage] = useState(1);

  const load = useCallback(async () => {
    setError(null);
    try {
      setData(await procurementApi.getHistory({ plantId: currentPlant, ...filters }));
      setPage(1);
    } catch (err) {
      setData(null);
      setError(classifyApiError(err, 'Unable to load RFQ history.'));
    }
  }, [currentPlant, filters]);

  useEffect(() => {
    load();
  }, [load, currentUser.id]);

  const set = (key: keyof typeof NO_FILTERS) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setFilters((f) => ({ ...f, [key]: e.target.value }));

  const summary = data?.summary;
  const totalPages = Math.max(1, Math.ceil((data?.rows.length ?? 0) / PAGE_SIZE));
  const rows = data?.rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE) ?? [];
  const isFiltered = Object.values(filters).some(Boolean);
  const approvals = (counts: Record<string, number>) =>
    `${formatNumber(counts.rejected ?? 0)} rejected, ${formatNumber(counts.pending ?? 0)} pending`;

  return (
    <div className="flex flex-col gap-4">
      {/* Filters apply to the figures and the table together. */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3 items-end text-xs font-semibold text-[var(--text-secondary)]">
        <label>
          Created from
          <input type="date" value={filters.dateFrom} onChange={set('dateFrom')} className={inputClass} />
        </label>
        <label>
          Created to
          <input type="date" value={filters.dateTo} onChange={set('dateTo')} className={inputClass} />
        </label>
        <label>
          Material
          <select value={filters.materialId} onChange={set('materialId')} className={inputClass}>
            <option value="">All materials</option>
            {data?.materials.map((m) => (
              <option key={m.id} value={m.id}>{m.id} {m.name}</option>
            ))}
          </select>
        </label>
        <label>
          Supplier
          <select value={filters.supplierId} onChange={set('supplierId')} className={inputClass}>
            <option value="">All suppliers</option>
            {data?.suppliers.map((s) => (
              <option key={s.id} value={s.id}>{s.name}</option>
            ))}
          </select>
        </label>
        <div className="flex gap-2">
          <Button size="sm" variant="ghost" disabled={!isFiltered} onClick={() => setFilters(NO_FILTERS)}>
            Clear
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={!data?.rows.length}
            icon={<Download className="w-3.5 h-3.5" />}
            onClick={() => downloadCsv(data!.rows, currentPlant)}
          >
            CSV
          </Button>
        </div>
      </div>

      {error ? (
        <ApiErrorState error={error} onRetry={load} />
      ) : !data || !summary ? (
        <div className="h-48 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      ) : (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            <Figure
              label="Total RFQs"
              value={formatNumber(summary.totalRfqs)}
              detail={
                Object.entries(summary.byStatus)
                  .map(([status, count]) => `${formatNumber(count)} ${status.replace(/_/g, ' ').toLowerCase()}`)
                  .join(', ') || 'None'
              }
            />
            <Figure label="Award approvals" value={formatNumber(summary.awardApprovals.approved)} detail={approvals(summary.awardApprovals)} />
            <Figure label="PO approvals" value={formatNumber(summary.poApprovals.approved)} detail={approvals(summary.poApprovals)} />
            <Figure
              label={filters.supplierId ? 'This supplier quoted' : 'Supplier response rate'}
              value={summary.responseRatePct === null ? NOT_AVAILABLE : `${summary.responseRatePct}%`}
              detail={`${formatNumber(summary.responses.quoted ?? 0)} of ${formatNumber(summary.invitations)} invitations quoted`}
            />
            <Figure
              label="Average days to award"
              value={summary.avgDaysToAward === null ? NOT_AVAILABLE : String(summary.avgDaysToAward)}
              detail="RFQ created to award decision"
            />
          </div>

          <Card className="flex flex-col gap-3">
            {rows.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">No RFQs match these filters.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs text-left border-collapse">
                  <thead>
                    <tr className="border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                      {['RFQ', 'Created', 'Material', 'Quantity', 'Status', 'Quotes', 'Awarded to', 'Approval', 'Days', 'PO'].map((h) => (
                        <th key={h} className="px-2.5 py-2">{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-line)]">
                    {rows.map((r) => (
                      <tr key={r.rfqId}>
                        <td className="px-2.5 py-2 whitespace-nowrap"><RecordLink to="/app/procurement/rfqs" id={r.rfqId} /></td>
                        <td className="px-2.5 py-2 whitespace-nowrap">{r.createdOn ?? NOT_AVAILABLE}</td>
                        <td className="px-2.5 py-2">{r.materialName ?? NOT_AVAILABLE}</td>
                        <td className="px-2.5 py-2 tabular-nums">{formatNumber(r.quantity)}</td>
                        <td className="px-2.5 py-2">{formatStatus(r.status)}</td>
                        <td className="px-2.5 py-2 tabular-nums whitespace-nowrap">{r.quoteCount} of {r.invitedCount}</td>
                        <td className="px-2.5 py-2">{r.awardedSupplier ?? NOT_AVAILABLE}</td>
                        <td className="px-2.5 py-2 capitalize">{r.awardApproval ?? NOT_AVAILABLE}</td>
                        <td className="px-2.5 py-2 tabular-nums">{r.daysToAward ?? NOT_AVAILABLE}</td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <RecordLink to="/app/procurement/purchase-orders" id={r.poId} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {data.truncated && (
              <p className="text-[11px] text-[var(--text-muted)]">Only the latest {data.rows.length} are listed. Narrow the filters to see older ones.</p>
            )}
            {totalPages > 1 && (
              <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
                <span>Page {page} of {totalPages}</span>
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</Button>
                  <Button size="sm" variant="outline" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)}>Next</Button>
                </div>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
};
