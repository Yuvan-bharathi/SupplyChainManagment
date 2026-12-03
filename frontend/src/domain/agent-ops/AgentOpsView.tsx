import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { AgentPipelineDiagram } from '@/components/pipeline/AgentPipelineDiagram';
import { agentOpsApi } from '@/services/api/supplyChainApi';
import type { AgentOperationsDto, AgentPipelineDto, IntegrationHealthDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { fetchAgentOpsData } from '@/domain/criticalViewActions';
import { Cpu, RotateCcw, CheckCircle2, Plug } from 'lucide-react';

export const AgentOpsView: React.FC<{ initialTab?: 'overview' | 'integrations' }> = ({ initialTab = 'overview' }) => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();
  const [tab, setTab] = useState<'overview' | 'integrations'>(initialTab);
  const [ops, setOps] = useState<AgentOperationsDto | null>(null);
  const [pipeline, setPipeline] = useState<AgentPipelineDto | null>(null);
  const [integrations, setIntegrations] = useState<IntegrationHealthDto | null>(null);
  const [retryMsg, setRetryMsg] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    (async () => {
      const res = await fetchAgentOpsData(currentPlant);
      if (!active) return;
      setOps(res.ops);
      setPipeline(res.pipeline);
      setIntegrations(res.integrations);
      setLoadError(res.error);
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, currentUser.id, currentUser.role, reloadSeq]);

  const agents = ops?.agents || [];

  const handleRetryTask = async (taskId: string) => {
    setRetryMsg(null);
    try {
      const r = await agentOpsApi.retryRun(taskId);
      setRetryMsg(`Technical retry completed for task ${r.taskId} (workflow ${r.workflowId}).`);
    } catch (err: unknown) {
      setRetryMsg(formatMutationError(err, 'Unable to trigger technical retry.'));
    }
  };

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Agent Operations</h1>
        <div className="flex items-center gap-2">
          <Button variant={tab === 'overview' ? 'primary' : 'outline'} size="sm" onClick={() => setTab('overview')}>
            Agents & Pipeline
          </Button>
          <Button variant={tab === 'integrations' ? 'primary' : 'outline'} size="sm" icon={<Plug className="w-3.5 h-3.5" />} onClick={() => setTab('integrations')}>
            Integrations ({integrations?.dlqCount ?? 0})
          </Button>
        </div>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />}

      {retryMsg && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{retryMsg}</span>
        </div>
      )}

      {tab === 'integrations' ? (
        <div className="flex flex-col gap-6">
          <div className="flex flex-col gap-3">
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Inbound &amp; Outbound System Connectors</h2>
            <div className="divide-y divide-[var(--border-line)] border-y border-[var(--border-line)] text-xs">
              {(integrations?.connectors || []).map((c) => (
                <div key={c.id} className="py-2.5 flex items-center justify-between gap-4">
                  <span className="font-bold text-[var(--brand-purple)]">{c.name}</span>
                  <div className="flex items-center gap-4">
                    <span className="text-[11px] font-mono text-[var(--text-muted)]">
                      {c.protocol} • {c.messagesCount.toLocaleString()} msgs • {c.errorRatePct}% err
                    </span>
                    <Badge variant="green" size="sm" dot>{c.status}</Badge>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="flex flex-col gap-3">
            <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2.5">
              <h2 className="text-sm font-bold text-[var(--text-primary)]">Recent Exceptions &amp; Technical Retry Queue</h2>
              {(currentUser.permissions.includes('system.all') || currentUser.permissions.includes('agent.retry.technical')) && (
                <Button
                  variant="outline"
                  size="sm"
                  icon={<RotateCcw className="w-3.5 h-3.5" />}
                  onClick={() => handleRetryTask('TSK-000001')}
                >
                  Retry Latest Task
                </Button>
              )}
            </div>
            <div className="divide-y divide-[var(--border-line)] border-y border-[var(--border-line)] text-xs">
              {(ops?.recentExceptions || []).slice(0, 8).map((ex) => (
                <div key={ex.exception_id} className="py-2 flex items-center justify-between gap-2">
                  <div>
                    <span className="font-mono font-bold text-[var(--brand-purple)]">{ex.exception_id}</span>
                    <span className="ml-2 font-semibold">{ex.exception_type}</span>
                    <span className="ml-2 text-[var(--text-muted)]">({ex.task_id})</span>
                  </div>
                  {(currentUser.permissions.includes('system.all') || currentUser.permissions.includes('agent.retry.technical')) && (
                    <Button variant="outline" size="sm" onClick={() => handleRetryTask(ex.task_id)}>
                      Retry Task
                    </Button>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      ) : (
        <>
          {/* Interactive Agent Orchestration Pipeline Topology */}
          <AgentPipelineDiagram pipeline={pipeline} onNavigate={navigate} />

          {/* Specialist Agents Table/List */}
          <div className="divide-y divide-[var(--border-line)] border-y border-[var(--border-line)]">
            {agents.map((agent) => (
              <div key={agent.id} className="py-3 flex flex-wrap items-center justify-between gap-4 text-xs">
                <div className="flex items-center gap-2">
                  <Cpu className="w-4 h-4 text-[var(--brand-purple)]" />
                  <span className="font-bold text-[var(--text-primary)]">
                    {agent.id}: {agent.name}
                  </span>
                  <Badge variant="green" size="sm" dot>
                    {agent.status}
                  </Badge>
                </div>

                <div className="flex items-center gap-6 font-mono text-[var(--text-secondary)]">
                  <span>{agent.domain}</span>
                  <span>Tasks: <strong>{agent.tasksCompleted.toLocaleString()}</strong></span>
                  <span>Latency: <strong>{agent.avgLatencyMs}ms</strong></span>
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
};
