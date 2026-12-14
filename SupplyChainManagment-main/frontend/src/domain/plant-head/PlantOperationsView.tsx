import React, { useState } from 'react';
import { Factory } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

const PLANTS = [
  {
    id: 'P01',
    name: 'Chennai Plant (P01)',
    activeOrders: 74,
    pendingProd: 18,
    capacity: '12,000 hrs',
    utilization: '68%',
    atRisk: 6,
    alerts: 1,
    summary: 'On-time fulfillment 97.1%. Assembly & CNC work centers balanced.',
  },
  {
    id: 'P02',
    name: 'Noida Plant (P02)',
    activeOrders: 43,
    pendingProd: 24,
    capacity: '8,500 hrs',
    utilization: '80%',
    atRisk: 8,
    alerts: 2,
    summary: 'CNC-02 at 80% load; Alloy Steel Bar shortage impacting 1 order.',
  },
];

export const PlantOperationsView: React.FC = () => {
  const [selectedId, setSelectedId] = useState('P01');
  const selected = PLANTS.find((p) => p.id === selectedId) ?? PLANTS[0];

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-2.5">
        <Factory className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Plant Operations Overview</h1>
        <Badge variant="neutral">Read-Only Visibility</Badge>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {PLANTS.map((p) => (
          <Card
            key={p.id}
            onClick={() => setSelectedId(p.id)}
            className={`p-4 space-y-2 cursor-pointer border ${
              selected.id === p.id ? 'border-purple-600' : 'border-[var(--border-subtle)]'
            }`}
          >
            <div className="flex justify-between items-center">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">{p.name}</h2>
              <Badge variant={p.id === 'P01' ? 'green' : 'orange'}>{p.utilization} Utilized</Badge>
            </div>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <div>Active Orders: <strong>{p.activeOrders}</strong></div>
              <div>Pending Prod: <strong>{p.pendingProd}</strong></div>
              <div>At Risk: <strong>{p.atRisk}</strong></div>
            </div>
          </Card>
        ))}
      </div>

      <Card className="p-4 space-y-2 text-xs">
        <h3 className="text-sm font-semibold text-[var(--text-primary)]">
          Selected Plant Summary: {selected.name}
        </h3>
        <div><strong>Production Capacity:</strong> {selected.capacity} ({selected.utilization})</div>
        <div><strong>Critical Alerts:</strong> {selected.alerts}</div>
        <div className="text-[var(--text-secondary)]">{selected.summary}</div>
      </Card>
    </div>
  );
};
