import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { Drawer } from '@/components/drawer/Drawer';
import { exceptionsApi } from '@/services/api/supplyChainApi';
import { agentLiveApi } from '@/services/api/agentLiveApi';
import { AgentActionPanel, type AgentPanelStatus } from '@/components/agents/AgentActionPanel';
import type { WorkflowExceptionDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useAuthorization } from '@/core/auth/AuthorizationGuard';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { AlertTriangle, CheckCircle2, ArrowRight } from 'lucide-react';

export const ExceptionsView: React.FC<{ focusExceptionId?: string }> = ({ focusExceptionId }) => {
  const { currentPlant, currentUser } = useAuth();
  const { canExecuteAction } = useAuthorization();
  const { navigate } = useRouter();
  const [items, setItems] = useState<WorkflowExceptionDto[]>([]);
  const [filterStatus, setFilterStatus] = useState<'ALL' | 'open' | 'resolved'>('ALL');
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<WorkflowExceptionDto | null>(null);
  const [resolutionNote, setResolutionNote] = useState('');
  const [msg, setMsg] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [riskStatus, setRiskStatus] = useState<AgentPanelStatus>('idle');
  const [riskSummary, setRiskSummary] = useState<string | null>(null);
  const [riskError, setRiskError] = useState<string | null>(null);
  const [riskRanAt, setRiskRanAt] = useState<string | null>(null);

  const handleRunRiskScan = async () => {
    setRiskStatus('running');
    setRiskError(null);
    try {
      const res = await agentLiveApi.triggerRiskScan();
      setRiskStatus('completed');
      setRiskRanAt(new Date().toLocaleTimeString());
      setRiskSummary(
        `Risk scan completed: ${res?.opened ?? 0} opened, ${res?.refreshed ?? 0} refreshed, ${res?.auto_resolved ?? 0} auto-resolved.`,
      );
    } catch (err: any) {
      setRiskStatus(err?.statusCode === 503 || err?.code === 'AGENT_NOT_CONFIGURED' ? 'unavailable' : 'failed');
      setRiskError(err?.message || 'Risk Monitor agent unavailable.');
    }
  };

  const loadData = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await exceptionsApi.list({
        plantId: currentPlant,
        status: filterStatus,
        limit: 100,
      });
      setItems(res.items);
      if (focusExceptionId) {
        const match = res.items.find((x) => x.exceptionId === focusExceptionId);
        if (match) setSelected(match);
      }
    } catch (err) {
      setItems([]);
      setLoadError(classifyApiError(err, 'Unable to load workflow exceptions.'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [currentPlant, currentUser.id, filterStatus, focusExceptionId]);

  const canResolve = canExecuteAction('resolve_exception') || currentUser.permissions.includes('exception.resolve') || currentUser.permissions.includes('system.all');

  const handleResolve = async () => {
    if (!selected) return;
    setMsg(null);
    try {
      await exceptionsApi.resolve(selected.exceptionId, resolutionNote);
      setMsg(`Exception ${selected.exceptionId} marked RESOLVED.`);
      setSelected(null);
      setResolutionNote('');
      await loadData();
    } catch (err: any) {
      setMsg(err?.message || 'Unable to resolve exception.');
    }
  };

  const columns: Column<WorkflowExceptionDto>[] = [
    {
      key: 'exceptionId',
      header: 'Exception #',
      sortable: true,
      render: (r) => <span className="font-mono font-bold text-[var(--brand-purple)]">{r.exceptionId}</span>,
    },
    {
      key: 'exceptionType',
      header: 'Type',
      sortable: true,
      render: (r) => <Badge variant="orange" size="sm">{r.exceptionType}</Badge>,
    },
    {
      key: 'workflowId',
      header: 'Workflow / Order',
      render: (r) => (
        <div className="text-xs font-mono">
          <div>{r.workflowId}</div>
          {r.orderId && <div className="text-[10px] text-[var(--brand-blue)]">{r.orderId}</div>}
        </div>
      ),
    },
    {
      key: 'recommendation',
      header: 'Agent Recommendation',
      render: (r) => <span className="line-clamp-2 max-w-md">{r.recommendation}</span>,
    },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      render: (r) => (
        <Badge variant={r.status === 'resolved' ? 'green' : 'red'} size="sm" dot>
          {r.status.toUpperCase()}
        </Badge>
      ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Workflow Exceptions Queue</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Human triage and root-cause resolution across Plant {currentPlant} escalations
          </p>
        </div>
        <div className="flex items-center gap-2">
          {(['ALL', 'open', 'resolved'] as const).map((st) => (
            <Button
              key={st}
              variant={filterStatus === st ? 'primary' : 'outline'}
              size="sm"
              onClick={() => setFilterStatus(st)}
            >
              {st.toUpperCase()}
            </Button>
          ))}
        </div>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={loadData} />}

      <AgentActionPanel
        agentName="Risk Monitor Agent"
        triggerType="Manual + Automatic"
        status={riskStatus}
        referenceId={`Plant ${currentPlant}`}
        executedAt={riskRanAt}
        actionLabel="Run Risk Scan"
        canTrigger={canResolve}
        onTrigger={handleRunRiskScan}
        summary={riskSummary}
        errorMessage={riskError}
        approvalNote="Delay alert drafts generated by Risk Monitor require human approval before sending."
      />

      {msg && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      <Card>
        <DataTable
          data={items}
          columns={columns}
          keyExtractor={(r) => r.id}
          loading={loading}
          searchPlaceholder="Filter exceptions by ID, workflow, type or text..."
          onRowClick={(r) => setSelected(r)}
          exportFilename={`exceptions-${currentPlant}.csv`}
        />
      </Card>

      <Drawer
        isOpen={Boolean(selected)}
        onClose={() => setSelected(null)}
        title={selected ? `Exception Triage: ${selected.exceptionId}` : ''}
        subtitle={selected ? `${selected.exceptionType} • Workflow ${selected.workflowId}` : ''}
        width="md"
      >
        {selected && (
          <div className="flex flex-col gap-4 text-xs">
            <div className="p-3 rounded-lg bg-[var(--brand-peach-soft)] border border-[var(--brand-orange)]/30 flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)] shrink-0 mt-0.5" />
              <div>
                <div className="font-bold text-[#9a3412]">Recommended Corrective Action</div>
                <p className="text-[#c2410c] mt-1">{selected.recommendation}</p>
              </div>
            </div>

            {selected.orderId && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => navigate(`/app/orders/${selected.orderId}/workflow`)}
                icon={<ArrowRight className="w-3.5 h-3.5" />}
              >
                Inspect Linked Order {selected.orderId}
              </Button>
            )}

            {selected.status !== 'resolved' && canResolve && (
              <div className="flex flex-col gap-2 pt-3 border-t border-[var(--border-line)]">
                <label className="font-semibold text-[var(--text-primary)]">Resolution Summary</label>
                <textarea
                  rows={3}
                  value={resolutionNote}
                  onChange={(e) => setResolutionNote(e.target.value)}
                  placeholder="Enter root cause confirmed & corrective action applied..."
                  className="w-full p-2.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] text-xs focus:outline-none focus:ring-1 focus:ring-[var(--brand-purple)]"
                />
                <Button variant="primary" size="sm" onClick={handleResolve}>
                  Mark Exception Resolved
                </Button>
              </div>
            )}
          </div>
        )}
      </Drawer>
    </div>
  );
};
