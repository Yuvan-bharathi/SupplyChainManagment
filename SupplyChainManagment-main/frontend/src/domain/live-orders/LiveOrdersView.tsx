import React, { useState } from 'react';
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Clock,
  Loader2,
  Mail,
  Play,
  RefreshCw,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { agentLiveApi, newIdempotencyKey } from '@/services/api/agentLiveApi';
import { useAgentLive } from '@/domain/agent-flow/useAgentLive';

export const LiveOrdersView: React.FC = () => {
  const {
    status,
    statusError,
    orders,
    ordersError,
    emailsByOrder,
    selectedId,
    select,
    trace,
    bundleLoading,
    feed,
    stream,
  } = useAgentLive(true);

  const [runningOrderId, setRunningOrderId] = useState<string | null>(null);
  const [runMessage, setRunMessage] = useState<string | null>(null);
  const [runError, setRunError] = useState<string | null>(null);

  const handleRunAgent = async (orderId: string) => {
    setRunningOrderId(orderId);
    setRunMessage(null);
    setRunError(null);
    try {
      await agentLiveApi.reprocessOrder(orderId, newIdempotencyKey());
      setRunMessage(`Agent pipeline triggered for ${orderId}. Watching live responses...`);
      select(orderId);
    } catch (err) {
      setRunError(err instanceof Error ? err.message : 'Failed to run agent pipeline.');
    } finally {
      setRunningOrderId(null);
    }
  };

  const isConfigured = status?.configured ?? false;
  const isReachable = status?.reachable ?? false;
  const error = statusError || ordersError;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Mail className="w-5 h-5 text-[var(--accent-primary)]" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">
            Incoming Mail Orders &amp; Live Agents
          </h1>
          <Badge variant={stream === 'live' ? 'green' : 'neutral'}>
            {stream === 'live' ? 'Live Stream Connected' : `Stream: ${stream}`}
          </Badge>
        </div>
        <Button variant="secondary" size="sm" onClick={() => select(selectedId || '')} disabled={bundleLoading}>
          <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${bundleLoading ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      {(!isConfigured || !isReachable || error) && (
        <Card className="p-4 border border-amber-300 bg-amber-50/70">
          <div className="flex items-start gap-2.5 text-sm text-amber-900">
            <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0 text-amber-600" />
            <div>
              {error
                ? error
                : 'The live agent is not configured or reachable on this server. Set AGENT_API_BASE_URL and AGENT_API_JWT_SECRET in backend/.env and start the agent API.'}
            </div>
          </div>
        </Card>
      )}

      {runMessage && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-sm text-emerald-900">
          {runMessage}
        </Card>
      )}
      {runError && (
        <Card className="p-3 border border-rose-300 bg-rose-50 text-sm text-rose-900">
          {runError}
        </Card>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Left: Incoming Mail Orders */}
        <Card className="lg:col-span-5 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              Incoming Mail Orders ({orders.length})
            </h2>
          </div>

          <div className="space-y-2 max-h-[540px] overflow-y-auto pr-1">
            {orders.length === 0 ? (
              <div className="text-sm text-[var(--text-muted)] py-8 text-center">
                No incoming mail orders found yet.
              </div>
            ) : (
              orders.map((order) => {
                const email = emailsByOrder[order.order_id];
                const subject = email?.subject || order.order_id;
                const sender = email?.sender;
                const statusLabel = order.status || 'received';
                const isSelected = selectedId === order.order_id;
                const isRunning = runningOrderId === order.order_id;

                return (
                  <div
                    key={order.order_id}
                    onClick={() => select(order.order_id)}
                    className={`p-3 rounded-lg border cursor-pointer transition-colors ${
                      isSelected
                        ? 'border-[var(--accent-primary)] bg-[var(--accent-primary)]/5'
                        : 'border-[var(--border-subtle)] hover:bg-[var(--bg-surface-hover)]'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-sm font-medium text-[var(--text-primary)] truncate">
                          {subject}
                        </div>
                        <div className="text-xs text-[var(--text-muted)] truncate">
                          {sender ? `${sender} • ` : ''}
                          {order.order_id}
                        </div>
                      </div>
                      <Badge variant="neutral">{String(statusLabel)}</Badge>
                    </div>

                    <div className="mt-2.5 flex justify-end">
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={isRunning || !isReachable}
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleRunAgent(order.order_id);
                        }}
                      >
                        {isRunning ? (
                          <Loader2 className="w-3.5 h-3.5 mr-1 animate-spin" />
                        ) : (
                          <Play className="w-3.5 h-3.5 mr-1" />
                        )}
                        Run Agent
                      </Button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </Card>

        {/* Right: Running Agents & Individual Agent Responses */}
        <Card className="lg:col-span-7 p-4 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)] flex items-center gap-2">
              <Bot className="w-4 h-4 text-[var(--accent-primary)]" />
              Agent Execution &amp; Responses
              {selectedId && (
                <span className="font-mono text-xs text-[var(--text-muted)]">({selectedId})</span>
              )}
            </h2>
            {bundleLoading && <Loader2 className="w-4 h-4 animate-spin text-[var(--accent-primary)]" />}
          </div>

          {!selectedId ? (
            <div className="text-sm text-[var(--text-muted)] py-10 text-center">
              Select an incoming mail order on the left and click <strong>Run Agent</strong> to
              watch each agent run and inspect its response.
            </div>
          ) : trace ? (
            <div className="space-y-2.5">
              {trace.steps.map((step) => (
                <div
                  key={step.node}
                  className="p-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)]"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {step.tone === 'ok' ? (
                        <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                      ) : step.tone === 'warn' ? (
                        <Loader2 className="w-4 h-4 text-[var(--accent-primary)] animate-spin" />
                      ) : (
                        <Clock className="w-4 h-4 text-slate-400" />
                      )}
                      <span className="text-sm font-medium text-[var(--text-primary)]">
                        {step.node}
                      </span>
                    </div>
                    <Badge
                      variant={
                        step.tone === 'ok'
                          ? 'green'
                          : step.tone === 'warn'
                            ? 'orange'
                            : step.tone === 'error'
                              ? 'red'
                              : 'neutral'
                      }
                    >
                      {step.tone ?? 'wait'}
                    </Badge>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-sm text-[var(--text-muted)] py-8 text-center">
              Loading agent trace for {selectedId}...
            </div>
          )}

          {feed.length > 0 && (
            <div className="pt-3 border-t border-[var(--border-subtle)]">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-2">
                Live Agent Event Stream ({feed.length})
              </h3>
              <div className="space-y-1.5 max-h-40 overflow-y-auto text-xs">
                {feed.slice(0, 12).map((ev, idx) => (
                  <div
                    key={ev.event_id ?? idx}
                    className="flex items-center justify-between gap-2 text-[var(--text-secondary)]"
                  >
                    <span className="font-mono">{ev.event_type}</span>
                    <span className="text-[var(--text-muted)]">{ev.created_at ?? ''}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
};
