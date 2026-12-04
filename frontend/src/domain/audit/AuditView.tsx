import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { auditApi } from '@/services/api/supplyChainApi';
import type { AuditTelemetryDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { RecordLink } from '@/components/navigation/RecordLink';
import { RecordedActions } from './RecordedActions';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
} from 'lucide-react';

export const AuditView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [tab, setTab] = useState<'actions' | 'telemetry'>('actions');
  const [telemetry, setTelemetry] = useState<AuditTelemetryDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    setPage(1);
  }, [currentPlant]);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      try {
        const res = await auditApi.listEvents({ plantId: currentPlant, page, limit: 25 });
        if (active) {
          setTelemetry(res.items);
          setTotalPages(res.pagination.totalPages);
          setTotalCount(res.pagination.total);
        }
      } catch (err) {
        if (active) {
          setTelemetry([]);
          setTotalPages(1);
          setTotalCount(0);
          setLoadError(classifyApiError(err, 'Unable to load audit telemetry.'));
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, page, reloadSeq]);

  const columns: Column<AuditTelemetryDto>[] = [
    {
      key: 'id',
      header: 'Call / Task ID',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <RecordLink to="/app/audit/events" id={row.id} className="text-xs" />
          <span className="text-[10px]"><RecordLink to="/app/agent-operations/tasks" id={row.taskId} /></span>
          {row.workflowId && <span className="text-[10px]"><RecordLink to="/app/audit/workflows" id={row.workflowId} /></span>}
        </div>
      ),
    },
    {
      key: 'agentName',
      header: 'Agent & Tool Call',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-semibold text-xs text-[var(--text-primary)]">{row.agentName}</span>
          <span className="font-mono text-[11px] text-[var(--brand-blue)]">tool: {row.toolName ?? '—'}</span>
        </div>
      ),
    },
    {
      key: 'model',
      header: 'Model / Provider',
      sortable: true,
      render: (row) => <span className="font-mono text-[11px] text-[var(--text-secondary)]">{row.model}</span>,
    },
    {
      key: 'groundingPassed',
      header: 'Grounding Score',
      sortable: true,
      render: (row) => (
        <Badge variant={row.groundingPassed === null ? 'neutral' : row.groundingPassed ? 'green' : 'red'} size="sm">
          {row.groundingPassed === null ? 'Not checked' : row.groundingPassed ? 'Passed' : 'Failed'}
        </Badge>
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
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Audit Trail & AI Model Telemetry</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {totalCount.toLocaleString()} LLM calls & grounding checks in Plant {currentPlant}
          </p>
        </div>
      </div>

      <div className="flex gap-2">
        <Button size="sm" variant={tab === 'actions' ? 'primary' : 'outline'} onClick={() => setTab('actions')}>
          Recorded actions
        </Button>
        <Button size="sm" variant={tab === 'telemetry' ? 'primary' : 'outline'} onClick={() => setTab('telemetry')}>
          Model calls
        </Button>
      </div>

      {tab === 'actions' ? (
        <RecordedActions />
      ) : loadError ? (
        <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
      ) : (
        <Card className="flex flex-col gap-4">
          <DataTable
            data={telemetry}
            columns={columns}
            loading={loading}
            pageSize={25}
            keyExtractor={(item) => item.id}
          />

        {totalPages > 1 && (
          <div className="flex items-center justify-between pt-2 border-t border-[var(--border-line)] text-xs text-[var(--text-secondary)]">
            <span>
              Page {page} of {totalPages} ({totalCount.toLocaleString()} total telemetry events)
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
      )}
    </div>
  );
};
