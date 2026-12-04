import React, { useEffect, useState } from 'react';
import { Download, Eye, FileSearch, FileSpreadsheet, FileText, X } from 'lucide-react';
import { Button } from '@/components/primitives/Button';
import { Badge } from '@/components/primitives/Badge';
import { procurementApi } from '@/services/api/supplyChainApi';
import type { QuoteAttachmentDto, QuoteDto, RfqDto, SpreadsheetPreviewDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { formatInr, formatNumber } from './format';

type OpenFile =
  | { kind: 'pdf'; attachmentId: string; url: string; fileName: string }
  | { kind: 'excel'; attachmentId: string; preview: SpreadsheetPreviewDto };

const message = (err: unknown, fallback: string) => (err instanceof Error && err.message ? err.message : fallback);

const SpreadsheetPreview: React.FC<{ preview: SpreadsheetPreviewDto }> = ({ preview }) => {
  const [sheetIndex, setSheetIndex] = useState(0);
  const sheet = preview.sheets[sheetIndex];
  if (!sheet) return <p className="text-xs text-[var(--text-muted)]">The workbook has no sheets.</p>;

  return (
    <div className="flex flex-col gap-2">
      {preview.sheets.length > 1 && (
        <div className="flex flex-wrap gap-1.5">
          {preview.sheets.map((s, i) => (
            <Button key={s.name} size="sm" variant={i === sheetIndex ? 'primary' : 'outline'} onClick={() => setSheetIndex(i)}>
              {s.name}
            </Button>
          ))}
        </div>
      )}
      <div className="max-h-96 overflow-auto border border-[var(--border-line)] rounded-lg">
        <table className="text-xs border-collapse min-w-full">
          <tbody>
            {sheet.rows.map((row, r) => (
              <tr key={r} className="border-b border-[var(--border-line)]">
                {row.map((cell, c) => (
                  <td key={c} className="px-2.5 py-1 border-r border-[var(--border-line)] whitespace-nowrap">
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {(sheet.truncated || preview.moreSheets) && (
        <p className="text-[11px] text-[var(--text-muted)]">Preview is shortened. Download the file to see everything.</p>
      )}
    </div>
  );
};

const Attachments: React.FC<{ quoteId: string }> = ({ quoteId }) => {
  const [items, setItems] = useState<QuoteAttachmentDto[] | null>(null);
  const [storageAvailable, setStorageAvailable] = useState(true);
  const [open, setOpen] = useState<OpenFile | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    procurementApi
      .listQuoteAttachments(quoteId)
      .then((res) => {
        if (cancelled) return;
        setStorageAvailable(res.storageAvailable);
        setItems(res.items);
      })
      .catch((err) => {
        if (cancelled) return;
        setItems([]);
        setError(message(err, 'Unable to load attachments.'));
      });
    return () => {
      cancelled = true;
    };
  }, [quoteId]);

  // Release the blob URL when the viewer closes or switches file.
  useEffect(() => {
    if (open?.kind !== 'pdf') return;
    return () => URL.revokeObjectURL(open.url);
  }, [open]);

  const view = async (item: QuoteAttachmentDto) => {
    setBusyId(item.attachmentId);
    setError(null);
    try {
      if (item.kind === 'pdf') {
        const blob = await procurementApi.getAttachmentFile(item.attachmentId);
        setOpen({
          kind: 'pdf',
          attachmentId: item.attachmentId,
          url: URL.createObjectURL(new Blob([blob], { type: 'application/pdf' })),
          fileName: item.fileName,
        });
      } else {
        const preview = await procurementApi.previewAttachment(item.attachmentId);
        setOpen({ kind: 'excel', attachmentId: item.attachmentId, preview });
      }
    } catch (err) {
      setError(message(err, 'Unable to open the attachment.'));
    } finally {
      setBusyId(null);
    }
  };

  const download = async (item: QuoteAttachmentDto) => {
    setError(null);
    try {
      const url = URL.createObjectURL(await procurementApi.getAttachmentFile(item.attachmentId));
      const link = document.createElement('a');
      link.href = url;
      link.download = item.fileName;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(message(err, 'Unable to download the attachment.'));
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <h4 className="text-xs font-bold text-[var(--text-primary)]">Supplier attachment</h4>
      {error && <p className="text-xs text-rose-700">{error}</p>}
      {items === null ? (
        <p className="text-xs text-[var(--text-muted)]">Loading attachments…</p>
      ) : !storageAvailable ? (
        <p className="text-xs text-[var(--text-muted)]">Attachment storage is not set up in this database yet.</p>
      ) : items.length === 0 ? (
        !error && <p className="text-xs text-[var(--text-muted)]">No attachment has been received for this quote.</p>
      ) : (
        items.map((item) => (
          <div
            key={item.attachmentId}
            className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
          >
            <div className="flex items-center gap-2 text-xs">
              {item.kind === 'excel' ? (
                <FileSpreadsheet className="w-4 h-4 text-emerald-700" />
              ) : (
                <FileText className="w-4 h-4 text-rose-700" />
              )}
              <span className="font-semibold text-[var(--text-primary)]">{item.fileName}</span>
              <span className="text-[var(--text-muted)]">
                {Math.max(1, Math.round(item.sizeBytes / 1024))} KB
                {item.receivedAt ? ` • received ${item.receivedAt.slice(0, 10)}` : ''}
              </span>
            </div>
            <div className="flex gap-2">
              {item.previewable && (
                <Button
                  size="sm"
                  variant="outline"
                  loading={busyId === item.attachmentId}
                  icon={<Eye className="w-3.5 h-3.5" />}
                  onClick={() => view(item)}
                >
                  View
                </Button>
              )}
              <Button size="sm" variant="ghost" icon={<Download className="w-3.5 h-3.5" />} onClick={() => download(item)}>
                Download
              </Button>
            </div>
          </div>
        ))
      )}

      {open && (
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold">{open.kind === 'pdf' ? open.fileName : open.preview.fileName}</span>
            <Button size="sm" variant="ghost" icon={<X className="w-3.5 h-3.5" />} onClick={() => setOpen(null)}>
              Close
            </Button>
          </div>
          {open.kind === 'pdf' ? (
            <iframe title={open.fileName} src={`${open.url}#view=FitH`} className="w-full h-[560px] border border-[var(--border-line)] rounded-lg" />
          ) : (
            <SpreadsheetPreview key={open.attachmentId} preview={open.preview} />
          )}
        </div>
      )}
    </div>
  );
};

export const QuoteDetailPanel: React.FC<{ rfq: RfqDto; quote: QuoteDto; onClose: () => void }> = ({
  rfq,
  quote,
  onClose,
}) => {
  const { navigate } = useRouter();
  const { currentUser } = useAuth();
  const award = rfq.awardDecision;
  const recommended = award ? rfq.quotes.find((q) => q.quoteId === award.quoteId) : undefined;
  const canViewEvidence =
    currentUser.permissions.includes('system.all') || currentUser.permissions.includes('approval.assigned.view');

  const difference =
    recommended && quote.landedCostInr !== null && recommended.landedCostInr !== null
      ? quote.landedCostInr - recommended.landedCostInr
      : null;

  return (
    <div className="flex flex-col gap-4 p-4 rounded-xl border border-[var(--brand-purple)]/30 bg-[var(--kg-bg-2)]">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-bold text-[var(--text-primary)]">
          {quote.supplierName} <span className="font-mono font-normal text-[var(--text-muted)]">{quote.quoteId}</span>
        </h3>
        <Button size="sm" variant="ghost" icon={<X className="w-3.5 h-3.5" />} onClick={onClose}>
          Close
        </Button>
      </div>

      <Attachments key={quote.quoteId} quoteId={quote.quoteId} />

      <div className="flex flex-col gap-2 pt-3 border-t border-[var(--border-line)]">
        <h4 className="text-xs font-bold text-[var(--text-primary)]">Recommendation</h4>
        {!award ? (
          <p className="text-xs text-[var(--text-muted)]">No recommendation has been recorded for this RFQ yet.</p>
        ) : quote.quoteId === award.quoteId ? (
          <p className="text-xs text-[var(--text-secondary)]">
            <Badge variant="purple" size="sm">Recommended</Badge> {award.reason}
          </p>
        ) : (
          <p className="text-xs text-[var(--text-secondary)]">
            Not the recommended quote. {recommended?.supplierName ?? award.quoteId} was recommended: {award.reason}.
            {difference !== null &&
              ` This quote's landed unit cost is ${formatInr(Math.abs(Math.round(difference * 100) / 100))} ${
                difference >= 0 ? 'higher' : 'lower'
              }`}
            {difference !== null &&
              recommended?.leadTimeDays !== null &&
              ` and its lead time is ${formatNumber(quote.leadTimeDays)} days against ${formatNumber(
                recommended?.leadTimeDays
              )}.`}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="primary"
            icon={<FileSearch className="w-3.5 h-3.5" />}
            disabled={!rfq.recommendationApprovalId || !canViewEvidence}
            onClick={() => navigate(`/app/approvals/${encodeURIComponent(rfq.recommendationApprovalId!)}`)}
          >
            Recommendation and Evidence
          </Button>
          {!rfq.recommendationApprovalId ? (
            <span className="text-[11px] text-[var(--text-muted)]">No approval record to open yet.</span>
          ) : (
            !canViewEvidence && (
              <span className="text-[11px] text-[var(--text-muted)]">Your role cannot open approval records.</span>
            )
          )}
        </div>
      </div>
    </div>
  );
};
