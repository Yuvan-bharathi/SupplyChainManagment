import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { mockRepository, type TelemetryEvent } from '@/services/mock/MockRepository';
import {
  ShieldCheck,
  Cpu,
  Coins,
  Clock,
  Sparkles,
} from 'lucide-react';

export const AuditView: React.FC = () => {
  const [telemetry, setTelemetry] = useState<TelemetryEvent[]>([]);

  useEffect(() => {
    mockRepository.getTelemetry().then(setTelemetry);
  }, []);

  const columns: Column<TelemetryEvent>[] = [
    {
      key: 'workflowId',
      header: 'Workflow ID',
      sortable: true,
      render: (row) => <span className="font-mono text-xs font-bold text-[var(--brand-purple)]">{row.workflowId}</span>,
    },
    {
      key: 'agentName',
      header: 'Agent & Tool Call',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-semibold text-xs text-[var(--text-primary)]">{row.agentName}</span>
          <span className="font-mono text-[11px] text-[var(--brand-blue)]">tool: {row.toolName}</span>
        </div>
      ),
    },
    {
      key: 'model',
      header: 'Model / Gateway',
      sortable: true,
      render: (row) => <span className="font-mono text-[11px] text-[var(--text-secondary)]">{row.model}</span>,
    },
    {
      key: 'groundingScore',
      header: 'Grounding Score',
      sortable: true,
      render: (row) => (
        <div className="flex items-center gap-1.5">
          <Sparkles className="w-3.5 h-3.5 text-emerald-500" />
          <span className="font-bold text-xs text-emerald-600">
            {(row.groundingScore * 100).toFixed(0)}% Verified
          </span>
        </div>
      ),
    },
    {
      key: 'tokensUsed',
      header: 'Tokens & Cost',
      render: (row) => (
        <div className="flex flex-col text-[11px] font-mono">
          <span>{row.tokensUsed.toLocaleString()} tokens</span>
          <span className="text-[var(--text-muted)]">₹{row.costInr.toFixed(2)} INR</span>
        </div>
      ),
    },
    {
      key: 'latencyMs',
      header: 'Latency',
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{row.latencyMs}ms</span>,
    },
    {
      key: 'timestamp',
      header: 'Timestamp',
      sortable: true,
      render: (row) => <span className="text-[11px] text-[var(--text-muted)] font-mono">{row.timestamp}</span>,
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Audit Trail & AI Model Telemetry</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Immutable causal audit logs, model latency, token cost tracking and RAG hallucination grounding checks
          </p>
        </div>
        <Badge variant="green" dot>
          Strict Grounding Verification Active
        </Badge>
      </div>

      <Card className="flex flex-col gap-4">
        <DataTable
          data={telemetry}
          columns={columns}
          keyExtractor={(item) => item.id}
        />
      </Card>
    </div>
  );
};
