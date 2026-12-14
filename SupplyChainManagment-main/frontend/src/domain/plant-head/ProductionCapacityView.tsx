import React from 'react';
import { Gauge } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

export const ProductionCapacityView: React.FC = () => {
  const plants = [
    { plant: 'P01 — Chennai', available: '12,000 hrs', allocated: '8,160 hrs', remaining: '3,840 hrs', util: '68%', status: 'Healthy' },
    { plant: 'P02 — Noida', available: '8,500 hrs', allocated: '6,800 hrs', remaining: '1,700 hrs', util: '80%', status: 'Watch' },
  ];

  const workCenters = [
    { wc: 'CNC-02', plant: 'P02', util: '92%', constraint: 'High queue', orders: 'SO-2026-0512' },
    { wc: 'ASM-01', plant: 'P01', util: '71%', constraint: 'None', orders: 'SO-2026-0511' },
  ];

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-2.5">
        <Gauge className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">
          Production &amp; Capacity Overview
        </h1>
        <Badge variant="neutral">Read-Only</Badge>
      </div>

      <Card className="p-4 space-y-3">
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">Plant Capacity Summary</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Available Capacity</th>
                <th className="py-2 pr-3">Allocated Capacity</th>
                <th className="py-2 pr-3">Remaining</th>
                <th className="py-2 pr-3">Utilization</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {plants.map((p) => (
                <tr key={p.plant}>
                  <td className="py-2 pr-3 font-medium">{p.plant}</td>
                  <td className="py-2 pr-3">{p.available}</td>
                  <td className="py-2 pr-3">{p.allocated}</td>
                  <td className="py-2 pr-3">{p.remaining}</td>
                  <td className="py-2 pr-3">{p.util}</td>
                  <td className="py-2">
                    <Badge variant={p.status === 'Healthy' ? 'green' : 'orange'}>{p.status}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card className="p-4 space-y-3">
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">Critical Work Centers</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Work Center</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Utilization</th>
                <th className="py-2 pr-3">Constraint</th>
                <th className="py-2">Affected Orders</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {workCenters.map((w) => (
                <tr key={w.wc}>
                  <td className="py-2 pr-3 font-mono">{w.wc}</td>
                  <td className="py-2 pr-3">{w.plant}</td>
                  <td className="py-2 pr-3">{w.util}</td>
                  <td className="py-2 pr-3">{w.constraint}</td>
                  <td className="py-2 font-mono">{w.orders}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
