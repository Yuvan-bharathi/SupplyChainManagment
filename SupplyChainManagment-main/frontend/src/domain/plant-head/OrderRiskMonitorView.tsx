import React, { useMemo, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Drawer } from '@/components/drawer/Drawer';
import { INITIAL_RISKS, type RiskItem } from './plantHeadService';

export const OrderRiskMonitorView: React.FC = () => {
  const [plant, setPlant] = useState('ALL');
  const [severity, setSeverity] = useState('ALL');
  const [selected, setSelected] = useState<RiskItem | null>(null);

  const filtered = useMemo(
    () =>
      INITIAL_RISKS.filter(
        (r) =>
          (plant === 'ALL' || r.plant === plant) &&
          (severity === 'ALL' || r.severity === severity),
      ),
    [plant, severity],
  );

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-2.5">
        <AlertTriangle className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Order Risk Monitor</h1>
        <Badge variant="red">{filtered.length} Risks</Badge>
      </div>

      <Card className="p-4 space-y-4">
        <div className="flex flex-wrap gap-3">
          <select
            className="px-3 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]"
            value={plant}
            onChange={(e) => setPlant(e.target.value)}
          >
            <option value="ALL">All Plants</option>
            <option value="P01">Plant P01</option>
            <option value="P02">Plant P02</option>
          </select>
          <select
            className="px-3 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]"
            value={severity}
            onChange={(e) => setSeverity(e.target.value)}
          >
            <option value="ALL">All Severities</option>
            <option value="Critical">Critical</option>
            <option value="High">High</option>
            <option value="Medium">Medium</option>
            <option value="Low">Low</option>
          </select>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Risk ID</th>
                <th className="py-2 pr-3">Order ID</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Category</th>
                <th className="py-2 pr-3">Severity</th>
                <th className="py-2 pr-3">Description</th>
                <th className="py-2 pr-3">Impact</th>
                <th className="py-2 pr-3">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {filtered.map((r) => (
                <tr
                  key={r.id}
                  onClick={() => setSelected(r)}
                  className="hover:bg-[var(--bg-surface-hover)] cursor-pointer"
                >
                  <td className="py-2.5 pr-3 font-mono">{r.id}</td>
                  <td className="py-2.5 pr-3 font-mono">{r.orderId}</td>
                  <td className="py-2.5 pr-3">{r.customer}</td>
                  <td className="py-2.5 pr-3">{r.plant}</td>
                  <td className="py-2.5 pr-3">{r.category}</td>
                  <td className="py-2.5 pr-3">
                    <Badge variant={r.severity === 'Critical' ? 'red' : 'orange'}>{r.severity}</Badge>
                  </td>
                  <td className="py-2.5 pr-3">{r.description}</td>
                  <td className="py-2.5 pr-3">{r.impact}</td>
                  <td className="py-2.5 pr-3">
                    <Badge variant="neutral">{r.status}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Drawer
        isOpen={Boolean(selected)}
        onClose={() => setSelected(null)}
        title={selected ? `Risk ${selected.id} — ${selected.orderId}` : 'Risk Details'}
      >
        {selected && (
          <div className="space-y-2 text-xs">
            <div><strong>Category:</strong> {selected.category}</div>
            <div><strong>Severity:</strong> {selected.severity}</div>
            <div><strong>Related Agent:</strong> {selected.agent}</div>
            <div><strong>Expected Impact:</strong> {selected.impact}</div>
            <div><strong>Detected At:</strong> {selected.detectedAt}</div>
            <div><strong>Status:</strong> {selected.status}</div>
          </div>
        )}
      </Drawer>
    </div>
  );
};
