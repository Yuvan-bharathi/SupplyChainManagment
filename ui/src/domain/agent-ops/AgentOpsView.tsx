import React from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import {
  Activity,
  Cpu,
  CheckCircle2,
  AlertCircle,
  Clock,
  Layers,
} from 'lucide-react';

export const AgentOpsView: React.FC = () => {
  const agents = [
    {
      id: 'AGT-18',
      name: 'Order Management Agent',
      domain: 'CUSTOMER_ORDER',
      tasksCompleted: 9105,
      avgLatencyMs: 420,
      status: 'HEALTHY',
      currentTask: 'Monitoring EDI inbound queue (Chennai P01)',
    },
    {
      id: 'AGT-09',
      name: 'Inventory Management Agent',
      domain: 'INVENTORY',
      tasksCompleted: 14209,
      avgLatencyMs: 65,
      status: 'HEALTHY',
      currentTask: 'Running Decision 11 BOM availability recalculation',
    },
    {
      id: 'AGT-11',
      name: 'Agentic RFQ Management Agent',
      domain: 'RFQ_MGMT',
      tasksCompleted: 3382,
      avgLatencyMs: 780,
      status: 'HEALTHY',
      currentTask: 'Scoring battery quotes for RFQ-2026-088',
    },
    {
      id: 'AGT-10',
      name: 'Supplier Performance Agent',
      domain: 'SUPPLIER_PERFORMANCE',
      tasksCompleted: 6770,
      avgLatencyMs: 310,
      status: 'HEALTHY',
      currentTask: 'Tracking ASN-8820 delivery milestone',
    },
    {
      id: 'AGT-12',
      name: 'Logistics & Dispatch Agent',
      domain: 'LOGISTICS',
      tasksCompleted: 2425,
      avgLatencyMs: 510,
      status: 'HEALTHY',
      currentTask: 'Matching 32ft container carrier rates',
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Agent Operations & Orchestration Telemetry</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Real-time health, task execution throughput, latency and dead-letter queue (DLQ) monitoring
          </p>
        </div>
        <Badge variant="green" dot>
          Central Orchestrator: All Systems Nominal
        </Badge>
      </div>

      {/* Specialist Agents Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {agents.map((agent) => (
          <Card key={agent.id} depth={1} className="flex flex-col gap-3">
            <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2.5">
              <div className="flex items-center gap-2">
                <Cpu className="w-4 h-4 text-[var(--brand-purple)]" />
                <span className="font-bold text-xs text-[var(--text-primary)]">
                  {agent.id}: {agent.name}
                </span>
              </div>
              <Badge variant="green" size="sm" dot>
                {agent.status}
              </Badge>
            </div>

            <div className="flex flex-col gap-1 text-xs">
              <span className="text-[11px] text-[var(--text-muted)] font-mono uppercase">
                Domain: {agent.domain}
              </span>
              <span className="text-[var(--text-secondary)]">
                Active Task: <strong>{agent.currentTask}</strong>
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2 pt-2 border-t border-[var(--border-line)] text-xs text-[var(--text-secondary)] font-mono">
              <div>Tasks: <strong>{agent.tasksCompleted.toLocaleString()}</strong></div>
              <div>Avg Latency: <strong>{agent.avgLatencyMs}ms</strong></div>
            </div>
          </Card>
        ))}
      </div>
    </div>
  );
};
