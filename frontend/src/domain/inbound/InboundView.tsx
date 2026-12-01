import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { QmsDispositionBadge } from '@/components/status/StatusBadge';
import { inboundApi } from '@/services/api/supplyChainApi';
import type { InboundReceiptDto } from '@/services/api/types';
import { mockRepository } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  CheckCircle2,
  FileCheck,
  ChevronLeft,
  ChevronRight,
} from 'lucide-react';

export const InboundView: React.FC = () => {
  const { currentUser, currentPlant } = useAuth();
  const [receipts, setReceipts] = useState<InboundReceiptDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [releasingId, setReleasingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const loadReceipts = async () => {
    setLoading(true);
    try {
      const res = await inboundApi.listReceipts({ plantId: currentPlant, page, limit: 20 });
      setReceipts(res.items);
      setTotalPages(res.pagination.totalPages);
      setTotalCount(res.pagination.total);
    } catch {
      const fallback = await mockRepository.getInboundReceipts();
      setReceipts(
        fallback.map((r) => ({
          ...r,
          plantId: currentPlant,
          status: r.qmsDisposition === 'PASS' ? 'accepted' : 'partially_accepted',
        }))
      );
      setTotalPages(1);
      setTotalCount(fallback.length);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setPage(1);
  }, [currentPlant]);

  useEffect(() => {
    loadReceipts();
  }, [currentPlant, page]);

  const handleQmsRelease = async (grnId: string) => {
    setReleasingId(grnId);
    try {
      await inboundApi.releaseQuarantine(grnId);
      setFeedback('QMS Release Authorized: Stock moved from Quality-Held to Usable in single WMS/ERP inventory ledger update.');
      await loadReceipts();
      setTimeout(() => setFeedback(null), 5000);
    } catch {
      await mockRepository.releaseQuarantine(grnId);
      setFeedback('QMS Release Authorized (Offline): Stock moved from Quality-Held to Usable.');
      await loadReceipts();
    } finally {
      setReleasingId(null);
    }
  };

  const isQualityUser =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('quality_handoff.request') ||
    currentUser.role === 'Quality User' ||
    currentUser.role === 'Supply Chain Manager';

  const columns: Column<InboundReceiptDto>[] = [
    {
      key: 'grnNumber',
      header: 'GRN Number',
      sortable: true,
      render: (row) => (
        <span className="font-bold text-[var(--brand-purple)]">{row.grnNumber}</span>
      ),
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
    {
      key: 'supplierName',
      header: 'Supplier',
      sortable: true,
    },
    {
      key: 'receivedQty',
      header: 'Received Qty',
      sortable: true,
      render: (row) => (
        <span className="font-mono font-semibold">
          {row.receivedQty.toLocaleString()} PCS
        </span>
      ),
    },
    {
      key: 'discrepancyQty',
      header: 'Rejected / Short',
      render: (row) =>
        row.discrepancyQty > 0 ? (
          <span className="font-mono text-rose-700 font-bold">
            -{row.discrepancyQty} PCS
          </span>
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
      header: 'Quality Disposition Action',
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
            <CheckCircle2 className="w-3.5 h-3.5" /> Released & Ledger Updated
          </span>
        ) : (
          <span className="text-[11px] text-[var(--text-muted)]">—</span>
        ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Inbound Receiving & Goods Receipt Notes</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {totalCount.toLocaleString()} GRN receipts in Plant {currentPlant} &bull; Physical receiving & QMS handoff
          </p>
        </div>
        <Badge variant="blue" dot>
          Specialist Agent: AGT-10 Monitoring
        </Badge>
      </div>

      {feedback && (
        <div className="p-3.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      {/* Receipts Table */}
      <Card className="flex flex-col gap-4">
        <DataTable
          data={receipts}
          columns={columns}
          loading={loading}
          pageSize={20}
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
      </Card>
    </div>
  );
};
