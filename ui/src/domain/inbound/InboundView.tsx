import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { QmsDispositionBadge } from '@/components/status/StatusBadge';
import { mockRepository, type InboundReceipt } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  ArrowDownToLine,
  CheckCircle2,
  AlertOctagon,
  FileCheck,
  ShieldAlert,
} from 'lucide-react';

export const InboundView: React.FC = () => {
  const { currentUser } = useAuth();
  const [receipts, setReceipts] = useState<InboundReceipt[]>([]);
  const [releasing, setReleasing] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const loadReceipts = async () => {
    const data = await mockRepository.getInboundReceipts();
    setReceipts(data);
  };

  useEffect(() => {
    loadReceipts();
  }, []);

  const handleQmsRelease = async (grnId: string) => {
    setReleasing(true);
    try {
      await mockRepository.releaseQuarantine(grnId);
      setFeedback('QMS Release Authorized: Stock moved from Quality-Held to Usable in WMS/ERP inventory ledger.');
      await loadReceipts();
      setTimeout(() => setFeedback(null), 5000);
    } catch (err: any) {
      alert(err.message);
    } finally {
      setReleasing(false);
    }
  };

  const isQualityUser =
    currentUser.role === 'Quality User' ||
    currentUser.role === 'Supply Chain Manager' ||
    currentUser.role === 'Platform Administrator';

  const columns: Column<InboundReceipt>[] = [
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
      header: 'Discrepancy',
      render: (row) =>
        row.discrepancyQty > 0 ? (
          <span className="font-mono text-rose-600 font-bold">
            -{row.discrepancyQty} PCS
          </span>
        ) : (
          <span className="text-emerald-600">None</span>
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
            loading={releasing}
            disabled={!isQualityUser}
            icon={<FileCheck className="w-3.5 h-3.5" />}
            onClick={() => handleQmsRelease(row.id)}
          >
            Authorize QMS Release
          </Button>
        ) : row.quarantineReleased ? (
          <span className="text-[11px] text-emerald-600 font-semibold flex items-center gap-1">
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
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Inbound Receiving & Goods Receipt Notes</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Physical receiving, PO/ASN discrepancy reconciliation and QMS inspection handoff
          </p>
        </div>
        <Badge variant="blue" dot>
          Specialist Agent: AGT-10 Monitoring
        </Badge>
      </div>

      {feedback && (
        <div className="p-3.5 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-500/30 text-emerald-800 dark:text-emerald-200 text-xs flex items-center gap-2 animate-in fade-in">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      {/* Receipts Table */}
      <Card className="flex flex-col gap-4">
        <DataTable
          data={receipts}
          columns={columns}
          keyExtractor={(item) => item.id}
        />
      </Card>
    </div>
  );
};
