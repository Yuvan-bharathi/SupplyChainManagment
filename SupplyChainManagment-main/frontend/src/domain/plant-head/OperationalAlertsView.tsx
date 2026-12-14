import React from 'react';
import { BellRing } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { INITIAL_RISKS } from './plantHeadService';

export const OperationalAlertsView: React.FC = () => {
  return (
    <div className="space-y-5">
      <div className="flex items-center gap-2.5">
        <BellRing className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Operational Alerts</h1>
        <Badge variant="red">{INITIAL_RISKS.length} Active</Badge>
      </div>

      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Alert ID</th>
                <th className="py-2 pr-3">Alert Type</th>
                <th className="py-2 pr-3">Severity</th>
                <th className="py-2 pr-3">Affected Order</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Description</th>
                <th className="py-2 pr-3">Created At</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {INITIAL_RISKS.map((a) => (
                <tr key={a.id}>
                  <td className="py-2.5 pr-3 font-mono">{a.id}</td>
                  <td className="py-2.5 pr-3">{a.category}</td>
                  <td className="py-2.5 pr-3">
                    <Badge variant={a.severity === 'Critical' ? 'red' : 'orange'}>{a.severity}</Badge>
                  </td>
                  <td className="py-2.5 pr-3 font-mono">{a.orderId}</td>
                  <td className="py-2.5 pr-3">{a.plant}</td>
                  <td className="py-2.5 pr-3">{a.description}</td>
                  <td className="py-2.5 pr-3">{a.detectedAt}</td>
                  <td className="py-2.5">
                    <Badge variant="neutral">{a.status}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
