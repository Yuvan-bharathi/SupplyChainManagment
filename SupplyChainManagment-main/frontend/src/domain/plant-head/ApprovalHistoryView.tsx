import React, { useState } from 'react';
import { History } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { INITIAL_HISTORY } from './plantHeadService';

export const ApprovalHistoryView: React.FC = () => {
  const [plant, setPlant] = useState('ALL');
  const rows = INITIAL_HISTORY.filter((h) => plant === 'ALL' || h.plant === plant);

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-2.5">
        <History className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Approval History</h1>
        <Badge variant="neutral">Read-Only Audit</Badge>
      </div>

      <Card className="p-4 space-y-4">
        <select
          className="px-3 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]"
          value={plant}
          onChange={(e) => setPlant(e.target.value)}
        >
          <option value="ALL">All Plants</option>
          <option value="P01">Plant P01</option>
          <option value="P02">Plant P02</option>
        </select>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Proposal ID</th>
                <th className="py-2 pr-3">Sales Order ID</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Proposed Date</th>
                <th className="py-2 pr-3">Decision</th>
                <th className="py-2 pr-3">Approved Date</th>
                <th className="py-2 pr-3">Decision By</th>
                <th className="py-2 pr-3">Timestamp</th>
                <th className="py-2">Comments</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {rows.map((h) => (
                <tr key={h.proposalId}>
                  <td className="py-2.5 pr-3 font-mono">{h.proposalId}</td>
                  <td className="py-2.5 pr-3 font-mono">{h.orderId}</td>
                  <td className="py-2.5 pr-3">{h.customer}</td>
                  <td className="py-2.5 pr-3">{h.plant}</td>
                  <td className="py-2.5 pr-3">{h.proposedDate}</td>
                  <td className="py-2.5 pr-3">
                    <Badge variant={h.decision === 'Approved' ? 'green' : 'red'}>
                      {h.decision}
                    </Badge>
                  </td>
                  <td className="py-2.5 pr-3">{h.approvedDate ?? '—'}</td>
                  <td className="py-2.5 pr-3">{h.decidedBy}</td>
                  <td className="py-2.5 pr-3">{h.decidedAt}</td>
                  <td className="py-2.5">{h.comments}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
