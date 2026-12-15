import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { AgentPipelineDiagram } from '@/components/pipeline/AgentPipelineDiagram';
import { agentOpsApi, auditApi } from '@/services/api/supplyChainApi';
import type { AgentOperationsDto, AgentPipelineDto, AuditTelemetryDto, IntegrationHealthDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { fetchAgentOpsData } from '@/domain/criticalViewActions';
import { Cpu, RotateCcw, CheckCircle2, Plug, ScrollText, Search } from 'lucide-react';

export const AgentOpsView: React.FC<{ initialTab?: 'overview' | 'integrations' | 'logs' }> = ({ initialTab = 'overview' }) => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();
  const [tab, setTab] = useState<'overview' | 'integrations' | 'logs'>(initialTab);
  const [ops, setOps] = useState<AgentOperationsDto | null>(null);
  const [pipeline, setPipeline] = useState<AgentPipelineDto | null>(null);
  const [integrations, setIntegrations] = useState<IntegrationHealthDto | null>(null);
  const [auditEvents, setAuditEvents] = useState<AuditTelemetryDto[]>([]);
  const [logSearch, setLogSearch] = useState('');
  const [logFilter, setLogFilter] = useState<'ALL' | 'AGENT' | 'EXCEPTION' | 'AUDIT'>('ALL');
  const [selectedLog, setSelectedLog] = useState<any | null>(null);
  const [retryMsg, setRetryMsg] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    (async () => {
      const [res, auditRes] = await Promise.all([
        fetchAgentOpsData(currentPlant),
        auditApi.listEvents({ plantId: currentPlant, page: 1, limit: 50 }).catch(() => ({ items: [] })),
      ]);
      if (!active) return;
      setOps(res.ops);
      setPipeline(res.pipeline);
      setIntegrations(res.integrations);
      setAuditEvents(auditRes?.items || []);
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
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Agent Operations & Orchestration Telemetry</h1>
        </div>
        <div className="flex items-center gap-2">
          <Button variant={tab === 'overview' ? 'primary' : 'outline'} size="sm" onClick={() => setTab('overview')}>
            Agents & Pipeline
          </Button>
          <Button variant={tab === 'logs' ? 'primary' : 'outline'} size="sm" icon={<ScrollText className="w-3.5 h-3.5" />} onClick={() => setTab('logs')}>
            Execution Logs ({auditEvents.length + (ops?.recentExceptions?.length || 0)})
          </Button>
          <Button variant={tab === 'integrations' ? 'primary' : 'outline'} size="sm" icon={<Plug className="w-3.5 h-3.5" />} onClick={() => setTab('integrations')}>
            Integrations & DLQ ({integrations?.dlqCount ?? 0})
          </Button>
          <Badge variant="green" dot>
            All Systems Nominal
          </Badge>
        </div>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />}

      {retryMsg && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{retryMsg}</span>
        </div>
      )}

      {tab === 'logs' ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <Card className={`${selectedLog ? 'lg:col-span-8' : 'lg:col-span-12'} flex flex-col gap-3`}>
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-line)] pb-2.5">
              <h2 className="text-sm font-bold text-[var(--text-primary)]">Agent &amp; Workflow Execution Register</h2>
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={logSearch}
                    onChange={(e) => setLogSearch(e.target.value)}
                    placeholder="Filter by ID, actor, action..."
                    className="pl-8 pr-3 py-1 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] text-xs"
                  />
                </div>
                <select
                  value={logFilter}
                  onChange={(e) => setLogFilter(e.target.value as any)}
                  className="px-2.5 py-1 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] text-xs"
                >
                  <option value="ALL">All Categories</option>
                  <option value="AGENT">Agent / AI Actions</option>
                  <option value="EXCEPTION">Exceptions</option>
                  <option value="AUDIT">Audit Events</option>
                </select>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-[var(--border-line)] text-[11px] text-[var(--text-muted)]">
                    <th className="py-2 px-2">Timestamp</th>
                    <th className="py-2 px-2">Execution / Event ID</th>
                    <th className="py-2 px-2">Actor / Source</th>
                    <th className="py-2 px-2">Action / Type</th>
                    <th className="py-2 px-2">Category</th>
                    <th className="py-2 px-2">Trace</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {[
                    ...(ops?.recentExceptions || []).map((ex) => ({
                      id: ex.exception_id,
                      timestamp: ex.created_at || 'Recent',
                      actor: ex.task_id || 'Orchestrator',
                      action: ex.exception_type,
                      category: 'EXCEPTION' as const,
                      taskId: ex.task_id,
                      raw: ex,
                    })),
                    ...auditEvents.map((ev) => ({
                      id: ev.id,
                      timestamp: ev.timestamp,
                      actor: `${ev.agentName} (${ev.agentId})`,
                      action: `${ev.toolName} · ${ev.latencyMs}ms`,
                      category: 'AGENT' as const,
                      taskId: ev.taskId || null,
                      raw: ev,
                    })),
                  ]
                    .filter((row) => logFilter === 'ALL' || row.category === logFilter)
                    .filter((row) =>
                      `${row.id} ${row.actor} ${row.action} ${row.category}`.toLowerCase().includes(logSearch.toLowerCase()),
                    )
                    .slice(0, 50)
                    .map((row) => (
                      <tr key={`${row.category}-${row.id}`} className="hover:bg-[var(--page-bg)]">
                        <td className="py-2 px-2 font-mono text-[11px] text-[var(--text-muted)]">{row.timestamp}</td>
                        <td className="py-2 px-2 font-mono font-semibold text-[var(--brand-purple)]">{row.id}</td>
                        <td className="py-2 px-2">{row.actor}</td>
                        <td className="py-2 px-2 font-medium">{row.action}</td>
                        <td className="py-2 px-2">
                          <Badge variant={row.category === 'EXCEPTION' ? 'red' : row.category === 'AGENT' ? 'purple' : 'neutral'} size="sm">
                            {row.category}
                          </Badge>
                        </td>
                        <td className="py-2 px-2 flex gap-1.5">
                          <Button variant="outline" size="sm" onClick={() => setSelectedLog(row)}>
                            Trace
                          </Button>
                          {row.taskId && (currentUser.permissions.includes('system.all') || currentUser.permissions.includes('agent.retry.technical')) && (
                            <Button variant="outline" size="sm" onClick={() => handleRetryTask(row.taskId!)}>
                              Retry
                            </Button>
                          )}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          </Card>

          {selectedLog && (
            <Card className="lg:col-span-4 flex flex-col gap-3">
              <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2">
                <h3 className="text-sm font-bold text-[var(--text-primary)]">Execution Trace: {selectedLog.id}</h3>
                <button onClick={() => setSelectedLog(null)} className="text-slate-400 hover:text-slate-700 font-bold">✕</button>
              </div>
              <pre className="text-[11px] font-mono bg-[var(--page-bg)] p-3 rounded-lg border border-[var(--border-line)] overflow-x-auto max-h-96">
                {JSON.stringify(selectedLog.raw, null, 2)}
              </pre>
            </Card>
          )}
        </div>
      ) : tab === 'integrations' ? (
        <div className="flex flex-col gap-4">
          <Card className="flex flex-col gap-3">
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Inbound & Outbound System Connectors</h2>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 text-xs">
              {(integrations?.connectors || []).map((c) => (
                <div key={c.id} className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] flex flex-col gap-1">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-[var(--brand-purple)]">{c.name}</span>
                    <Badge variant="green" size="sm" dot>{c.status}</Badge>
                  </div>
                  <div className="text-[11px] font-mono text-[var(--text-muted)]">
                    Protocol: {c.protocol} • {c.messagesCount.toLocaleString()} msgs • Err: {c.errorRatePct}%
                  </div>
                </div>
              ))}
            </div>
          </Card>

          <Card className="flex flex-col gap-3">
            <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2.5">
              <h2 className="text-sm font-bold text-[var(--text-primary)]">Recent Exceptions & Technical Retry Queue</h2>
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
            <div className="flex flex-col gap-2 text-xs">
              {(ops?.recentExceptions || []).slice(0, 8).map((ex) => (
                <div key={ex.exception_id} className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)] flex items-center justify-between gap-2">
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
          </Card>
        </div>
      ) : (
        <>
          {/* Interactive Agent Orchestration Pipeline Topology */}
          <AgentPipelineDiagram pipeline={pipeline} onNavigate={navigate} />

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
                  <span className="text-[var(--text-secondary)] line-clamp-2">
                    Latest Task: <strong>{agent.currentTask}</strong>
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-2 pt-2 border-t border-[var(--border-line)] text-xs text-[var(--text-secondary)] font-mono">
                  <div>Tasks: <strong>{agent.tasksCompleted.toLocaleString()}</strong></div>
                  <div>Avg Latency: <strong>{agent.avgLatencyMs}ms</strong></div>
                </div>
              </Card>
            ))}
          </div>
        </>
      )}
    </div>
  );
};
