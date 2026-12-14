import React from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { Bot, Play, RefreshCw, AlertTriangle, CheckCircle2, Clock } from 'lucide-react';

export type AgentPanelStatus = 'idle' | 'running' | 'completed' | 'failed' | 'unavailable';

export interface AgentActionPanelProps {
  agentName: string;
  triggerType?: 'Manual' | 'Automatic' | 'Manual + Automatic';
  status: AgentPanelStatus;
  referenceId?: string;
  executedAt?: string | null;
  actionLabel?: string;
  canTrigger?: boolean;
  onTrigger?: () => void;
  summary?: string | null;
  errorMessage?: string | null;
  approvalNote?: string;
  children?: React.ReactNode;
}

export const AgentActionPanel: React.FC<AgentActionPanelProps> = ({
  agentName,
  triggerType = 'Manual',
  status,
  referenceId,
  executedAt,
  actionLabel = 'Run Agent',
  canTrigger = true,
  onTrigger,
  summary,
  errorMessage,
  approvalNote = 'Agent outputs are advisory recommendations. Restricted business actions require human approval.',
  children,
}) => {
  const badgeVariant =
    status === 'completed'
      ? 'green'
      : status === 'running'
        ? 'purple'
        : status === 'failed'
          ? 'red'
          : status === 'unavailable'
            ? 'orange'
            : 'neutral';

  return (
    <Card depth={2} className="flex flex-col gap-3 border border-[var(--brand-purple)]/25">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Bot className="w-4 h-4 text-[var(--brand-purple)]" />
          <span className="text-xs font-bold text-[var(--text-primary)]">{agentName}</span>
          <Badge variant={badgeVariant} size="sm" dot>
            {status.toUpperCase()}
          </Badge>
          <Badge variant="neutral" size="sm">
            {triggerType}
          </Badge>
        </div>

        <div className="flex items-center gap-2">
          {referenceId && (
            <span className="text-[11px] font-mono text-[var(--text-muted)]">Ref: {referenceId}</span>
          )}
          {executedAt && (
            <span className="text-[11px] text-[var(--text-muted)] inline-flex items-center gap-1">
              <Clock className="w-3 h-3" /> {executedAt}
            </span>
          )}
          {onTrigger && canTrigger && (
            <Button
              variant="outline"
              size="sm"
              loading={status === 'running'}
              icon={status === 'failed' ? <RefreshCw className="w-3 h-3" /> : <Play className="w-3 h-3" />}
              onClick={onTrigger}
            >
              {status === 'failed' ? 'Retry' : actionLabel}
            </Button>
          )}
        </div>
      </div>

      {summary && (
        <div className="text-xs text-[var(--text-primary)] flex items-start gap-2 bg-[var(--kg-bg-2)] p-2.5 rounded-lg">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
          <span>{summary}</span>
        </div>
      )}

      {errorMessage && (
        <div className="text-xs text-amber-800 bg-amber-50 border border-amber-200 p-2.5 rounded-lg flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{errorMessage}</span>
        </div>
      )}

      {children}

      <div className="text-[11px] text-[var(--text-muted)] border-t border-[var(--border-line)] pt-2">
        {approvalNote}
      </div>
    </Card>
  );
};
