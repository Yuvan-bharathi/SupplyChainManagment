import React, { useState } from 'react';
import { clsx } from 'clsx';
import { AlertTriangle, CheckCircle2, Inbox, Mail, Radio, RefreshCw, ShieldAlert, UserCheck } from 'lucide-react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { Card } from '@/components/primitives/Card';
import { agentLiveApi, newIdempotencyKey, type LiveOrderDetail, type ProposalDetail } from '@/services/api/agentLiveApi';
import { NODES, type NodeId } from './flowModel';
import { liveActionsFor, orderChip, timeAgo, type LiveStep } from './liveModel';
import { errorText, type AgentLive } from './useAgentLive';

const PLANNER_ROLES = 'Supply Chain Manager, Order Commitment Approver or Inventory Manager';

const TONE_DOT: Record<NonNullable<LiveStep['tone']>, string> = {
  ok: 'bg-[var(--status-success)]',
  warn: 'bg-[var(--status-warning)]',
  error: 'bg-[var(--status-danger)]',
  wait: 'bg-[var(--brand-orange)]',
};

// ---------------------------------------------------------------------------
// Status
// ---------------------------------------------------------------------------

const StatusBar: React.FC<{ live: AgentLive }> = ({ live }) => {
  const { status, statusError, stream } = live;
  if (statusError) {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-soft)] px-3 py-2 text-sm">
        <AlertTriangle className="w-4 h-4 text-[var(--status-danger)] mt-0.5 shrink-0" />
        <span>Could not reach this app's agent integration: {statusError}</span>
      </div>
    );
  }
  if (!status) return <p className="text-sm text-[var(--text-secondary)] m-0">Connecting to the agent…</p>;
  if (!status.configured) {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-[var(--status-warning)]/40 bg-[var(--brand-orange-soft)] px-3 py-2 text-sm">
        <AlertTriangle className="w-4 h-4 text-[var(--status-warning)] mt-0.5 shrink-0" />
        <span>
          The live agent is not configured on this server. Set <code>AGENT_API_BASE_URL</code> and <code>AGENT_API_JWT_SECRET</code> in{' '}
          <code>backend/.env</code>, start the agent API with <code>backend/scripts/run_agent_api.ps1</code>, and restart the backend.
        </span>
      </div>
    );
  }
  if (!status.reachable) {
    return (
      <div className="flex items-start gap-2 rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-soft)] px-3 py-2 text-sm">
        <AlertTriangle className="w-4 h-4 text-[var(--status-danger)] mt-0.5 shrink-0" />
        <span>
          The agent API is not answering{status.error ? ` (${status.error.code})` : ''}. Start it with <code>backend/scripts/run_agent_api.ps1</code>.
        </span>
      </div>
    );
  }
  const beat = status.health?.dispatcher_heartbeat_age_s;
  const beatOk = typeof beat === 'number' && beat < 180;
  const sys = status.system ?? {};
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <Badge variant="green" size="sm" dot>
        Agent connected
      </Badge>
      <Badge variant={beatOk ? 'green' : 'orange'} size="sm">
        {typeof beat === 'number' ? `Pipeline heartbeat ${Math.round(beat)} s ago` : 'No pipeline heartbeat'}
      </Badge>
      <Badge variant={stream === 'live' ? 'purple' : stream === 'polling' ? 'orange' : 'gray'} size="sm">
        <Radio className="w-3 h-3" />
        {stream === 'live' ? 'Event stream live' : stream === 'polling' ? 'Polling every 10 s' : 'Connecting stream'}
      </Badge>
      {sys.degraded_mode && <Badge variant="red" size="sm">Degraded mode</Badge>}
      {sys.planning_is_indicative && <Badge variant="gray" size="sm">Indicative planner ({String(sys.planning_provider ?? 'dummy')})</Badge>}
      {sys.policy_version && <span className="text-[var(--text-muted)]">policy {String(sys.policy_version)}</span>}
      {!beatOk && (
        <span className="text-[var(--status-warning)]">
          The mail poller and orchestrator report no recent heartbeat; new emails may not be picked up.
        </span>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Orders list
// ---------------------------------------------------------------------------

const OrderList: React.FC<{ live: AgentLive }> = ({ live }) => (
  <div className="flex flex-col gap-1.5 min-w-0">
    <div className="flex items-center justify-between">
      <h3 className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-secondary)] flex items-center gap-1.5 m-0">
        <Inbox className="w-3.5 h-3.5" /> Orders from email
      </h3>
      <Button size="sm" variant="ghost" aria-label="Refresh" onClick={live.refreshAll} icon={<RefreshCw className="w-3.5 h-3.5" />} />
    </div>
    {live.ordersError && <p className="text-xs text-[var(--status-danger)] m-0">{live.ordersError}</p>}
    {!live.ordersError && live.orders.length === 0 && <p className="text-xs text-[var(--text-muted)] m-0">No email orders yet. New ones appear here as soon as the agent reads them.</p>}
    <ul className="flex flex-col gap-1 max-h-[360px] overflow-auto pr-1 m-0 p-0 list-none" aria-label="Email orders">
      {live.orders.map((o) => {
        const chip = orderChip(o);
        const mail = live.emailsByOrder[o.order_id];
        const sel = live.selectedId === o.order_id;
        return (
          <li key={o.order_id}>
            <button
              type="button"
              aria-current={sel ? 'true' : undefined}
              onClick={() => live.select(o.order_id)}
              className={clsx(
                'w-full text-left rounded-lg border px-2.5 py-2 transition-colors',
                sel ? 'border-[var(--brand-purple)] bg-[var(--brand-purple-soft)]' : 'border-[var(--border-line)] bg-[var(--page-bg)] hover:border-[var(--brand-purple)]',
              )}
            >
              <div className="flex items-center gap-2">
                <span className="font-mono text-[12px] font-semibold text-[var(--text-primary)]">{o.order_id}</span>
                {live.freshOrderIds.has(o.order_id) && (
                  <Badge variant="purple" size="sm">
                    new
                  </Badge>
                )}
                <span className="ml-auto text-[11px] text-[var(--text-muted)] whitespace-nowrap">{timeAgo(o.created_at)}</span>
              </div>
              <div className="text-[12.5px] text-[var(--text-primary)] truncate">{o.client_name ?? 'Unknown customer'}</div>
              {mail?.subject && (
                <div className="text-[11.5px] text-[var(--text-secondary)] truncate flex items-center gap-1">
                  <Mail className="w-3 h-3 shrink-0" />
                  {mail.subject}
                </div>
              )}
              <div className="mt-1">
                <Badge variant={chip.variant} size="sm">
                  {chip.label}
                </Badge>
              </div>
            </button>
          </li>
        );
      })}
    </ul>
  </div>
);

// ---------------------------------------------------------------------------
// Planner actions
// ---------------------------------------------------------------------------

const field =
  'w-full rounded-md border border-[var(--border-line)] bg-[var(--surface)] px-2 py-1.5 text-[13px] text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-[var(--brand-purple)]';

type Form =
  | { kind: 'intake' }
  | { kind: 'confirm' }
  | { kind: 'reject' }
  | { kind: 'override' }
  | { kind: 'proposal'; proposalId: string; detail: ProposalDetail | null; loadError?: string };

const LiveActions: React.FC<{ detail: LiveOrderDetail; canDecide: boolean; role: string; onDone: () => void }> = ({ detail, canDecide, role, onDone }) => {
  const [form, setForm] = useState<Form | null>(null);
  const [key, setKey] = useState('');
  const [note, setNote] = useState('');
  const [date, setDate] = useState('');
  const [option, setOption] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const acts = liveActionsFor(detail, canDecide);

  const open = (f: Form) => {
    setForm(f);
    setKey(newIdempotencyKey()); // one key per decision: a double click or retry cannot apply it twice
    setNote('');
    setDate(detail.complete_delivery_date ?? '');
    setResult(null);
    if (f.kind === 'proposal') {
      agentLiveApi
        .proposal(f.proposalId)
        .then((p) => {
          setForm({ ...f, detail: p });
          setOption(p.recommended_option ?? p.options?.[0]?.option_id ?? '');
        })
        .catch((e) => setForm({ ...f, loadError: errorText(e) }));
    }
  };

  if (!canDecide) {
    const anything = detail.available_actions?.some((a) => ['confirm_date', 'decide_allocation'].includes(a)) || (detail.status === 'needs_review' && !detail.run_id);
    return anything ? (
      <p className="text-xs text-[var(--text-secondary)] m-0 flex items-start gap-1.5">
        <ShieldAlert className="w-3.5 h-3.5 mt-0.5 shrink-0" />
        This order is waiting for a planner. Your role ({role}) can watch but not decide; decisions need {PLANNER_ROLES}.
      </p>
    ) : null;
  }
  if (!acts.intakeApprove && !acts.date && !acts.allocation) return null;

  const submit = async () => {
    if (!form) return;
    setBusy(true);
    setResult(null);
    try {
      if (form.kind === 'intake') await agentLiveApi.approveIntake(detail.order_id, note.trim(), key);
      else if (form.kind === 'confirm') await agentLiveApi.decideDate(detail.order_id, { action: 'confirm', note: note.trim() }, key);
      else if (form.kind === 'reject') await agentLiveApi.decideDate(detail.order_id, { action: 'reject', note: note.trim() }, key);
      else if (form.kind === 'override') await agentLiveApi.decideDate(detail.order_id, { action: 'override', deliveryDate: date, reason: note.trim() }, key);
      else if (option === '__reject') await agentLiveApi.rejectProposal(form.proposalId, note.trim(), key);
      else await agentLiveApi.approveProposal(form.proposalId, option, note.trim(), key);
      setResult({ ok: true, text: 'Sent. The agent has recorded the decision; the flow updates as its events arrive.' });
      setForm(null);
      onDone();
    } catch (e) {
      setResult({ ok: false, text: errorText(e) });
    } finally {
      setBusy(false);
    }
  };

  const invalid =
    !form ||
    (form.kind === 'reject' && note.trim().length < 3) ||
    (form.kind === 'override' && (!date || note.trim().length < 5)) ||
    (form.kind === 'proposal' && (!option || (option === '__reject' && note.trim().length < 3)));

  const title: Record<Form['kind'], string> = {
    intake: 'Approve the extracted order into the pipeline',
    confirm: 'Confirm the proposed delivery date',
    reject: 'Reject the date and re-run the order',
    override: 'Confirm with a different delivery date',
    proposal: 'Decide the reallocation proposal',
  };

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-dashed border-[var(--brand-orange)] bg-[var(--brand-orange-soft)] px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <UserCheck className="w-4 h-4 text-[var(--status-warning)] shrink-0" />
        <span className="text-sm font-semibold text-[var(--text-primary)] mr-auto">Your decision</span>
        {acts.intakeApprove && (
          <Button size="sm" variant="primary" onClick={() => open({ kind: 'intake' })}>
            Approve order
          </Button>
        )}
        {acts.date && (
          <>
            <Button size="sm" variant="primary" onClick={() => open({ kind: 'confirm' })}>
              Confirm date
            </Button>
            <Button size="sm" variant="outline" onClick={() => open({ kind: 'override' })}>
              Override date
            </Button>
            <Button size="sm" variant="danger" onClick={() => open({ kind: 'reject' })}>
              Reject date
            </Button>
          </>
        )}
        {acts.allocation &&
          detail.pending_allocation_proposals.map((p) => (
            <Button key={p.proposal_id} size="sm" variant="primary" onClick={() => open({ kind: 'proposal', proposalId: p.proposal_id, detail: null })}>
              Decide {p.proposal_id}
            </Button>
          ))}
      </div>

      {form && (
        <div className="flex flex-col gap-2 rounded-md border border-[var(--border-line)] bg-[var(--surface)] p-2.5">
          <div className="text-[13px] font-semibold text-[var(--text-primary)]">{title[form.kind]}</div>
          {form.kind === 'override' && (
            <label className="flex flex-col gap-1 text-xs text-[var(--text-secondary)]">
              Delivery date
              <input type="date" className={field} value={date} onChange={(e) => setDate(e.target.value)} />
            </label>
          )}
          {form.kind === 'proposal' && (
            <div className="flex flex-col gap-1 text-xs text-[var(--text-secondary)]">
              {form.loadError && <span className="text-[var(--status-danger)]">{form.loadError}</span>}
              {!form.detail && !form.loadError && <span>Loading options…</span>}
              {form.detail && (
                <>
                  {form.detail.rationale && <span className="text-[var(--text-primary)]">{String(form.detail.rationale)}</span>}
                  <select className={field} value={option} onChange={(e) => setOption(e.target.value)} aria-label="Option">
                    {(form.detail.options ?? []).map((o) => (
                      <option key={o.option_id} value={o.option_id}>
                        {o.option_id}
                        {o.option_id === form.detail?.recommended_option ? ' (recommended)' : ''}
                        {o.label ? ` · ${o.label}` : ''}
                      </option>
                    ))}
                    <option value="__reject">Reject the proposal</option>
                  </select>
                </>
              )}
            </div>
          )}
          <label className="flex flex-col gap-1 text-xs text-[var(--text-secondary)]">
            {form.kind === 'override' ? 'Reason (at least 5 characters)' : form.kind === 'reject' || option === '__reject' ? 'Note (at least 3 characters)' : 'Note (optional)'}
            <textarea className={clsx(field, 'min-h-[56px]')} value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
          </label>
          <p className="text-[11.5px] text-[var(--status-warning)] m-0 flex items-start gap-1">
            <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
            This changes the real order in the agent's database. It is recorded under your user.
          </p>
          <div className="flex gap-2">
            <Button size="sm" variant={form.kind === 'reject' || option === '__reject' ? 'danger' : 'primary'} disabled={invalid} loading={busy} onClick={submit}>
              Send to agent
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setForm(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {result && (
        <p className={clsx('text-xs m-0 flex items-start gap-1.5', result.ok ? 'text-[var(--status-success)]' : 'text-[var(--status-danger)]')} role="status">
          {result.ok ? <CheckCircle2 className="w-3.5 h-3.5 mt-0.5 shrink-0" /> : <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />}
          {result.text}
        </p>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Selected order
// ---------------------------------------------------------------------------

const OrderTrace: React.FC<{ live: AgentLive; selectedNode: NodeId | 'orch'; onSelectNode: (n: NodeId) => void }> = ({ live, selectedNode, onSelectNode }) => {
  const { trace, bundle, bundleLoading, bundleError, status } = live;
  if (bundleError) return <p className="text-xs text-[var(--status-danger)] m-0">{bundleError}</p>;
  if (!trace || !bundle) return <p className="text-xs text-[var(--text-muted)] m-0">{bundleLoading ? 'Loading the order…' : 'Pick an order to see its path through the agents.'}</p>;
  const o = bundle.order as LiveOrderDetail;
  const chip = orderChip(o);
  return (
    <div className="flex flex-col gap-2.5 min-w-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm font-bold text-[var(--text-primary)]">{o.order_id}</span>
        <Badge variant={chip.variant} size="sm">
          {chip.label}
        </Badge>
        {o.run_id && <span className="font-mono text-[11px] text-[var(--text-muted)]">run {o.run_id}</span>}
        {bundleLoading && <RefreshCw className="w-3.5 h-3.5 animate-spin text-[var(--text-muted)]" />}
      </div>
      <p className="text-[13px] text-[var(--text-primary)] m-0 leading-relaxed">{trace.headline}</p>
      {o.first_delivery_date && (
        <p className="text-xs text-[var(--text-secondary)] m-0">
          Proposed: first delivery <b>{o.first_delivery_date}</b>, complete <b>{o.complete_delivery_date}</b>
          {o.requested_date ? ` (requested ${o.requested_date})` : ''} · confidence {o.date_confidence ?? 'n/a'}
        </p>
      )}

      <ol className="flex flex-col gap-0.5 m-0 p-0 list-none max-h-[300px] overflow-auto pr-1" aria-label="What the agents did">
        {trace.steps.map((s, i) => (
          <li key={`${s.node}-${i}`}>
            <button
              type="button"
              onClick={() => onSelectNode(s.node)}
              className={clsx(
                'w-full text-left flex gap-2 rounded-md px-2 py-1.5 transition-colors',
                selectedNode === s.node ? 'bg-[var(--brand-purple-soft)]' : 'hover:bg-[var(--page-bg)]',
              )}
            >
              <span className={clsx('mt-1.5 w-2 h-2 rounded-full shrink-0', TONE_DOT[s.tone ?? 'ok'])} />
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2">
                  <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">{s.title}</span>
                  <span className="text-[10.5px] text-[var(--text-muted)]">{NODES[s.node].title}</span>
                  {s.at && <span className="ml-auto text-[10.5px] text-[var(--text-muted)] whitespace-nowrap">{timeAgo(s.at)}</span>}
                </span>
                <span className="block text-[12px] text-[var(--text-secondary)] leading-snug">{s.text}</span>
              </span>
            </button>
          </li>
        ))}
      </ol>
      {trace.unmapped.length > 0 && (
        <p className="text-[11px] text-[var(--text-muted)] m-0">
          Also recorded: {trace.unmapped.map((u) => u.action).join(', ')}
        </p>
      )}

      <LiveActions detail={o} canDecide={Boolean(status?.capabilities.canDecide)} role={status?.capabilities.role ?? 'unknown'} onDone={live.refreshSelected} />
    </div>
  );
};

// ---------------------------------------------------------------------------
// Panel
// ---------------------------------------------------------------------------

export const LivePanel: React.FC<{ live: AgentLive; selectedNode: NodeId | 'orch'; onSelectNode: (n: NodeId) => void }> = ({ live, selectedNode, onSelectNode }) => (
  <Card className="!p-4 flex flex-col gap-3" aria-live="polite">
    <StatusBar live={live} />
    {live.status?.reachable && (
      <>
        <div className="grid grid-cols-1 md:grid-cols-[minmax(0,280px)_minmax(0,1fr)] gap-4">
          <OrderList live={live} />
          <OrderTrace live={live} selectedNode={selectedNode} onSelectNode={onSelectNode} />
        </div>
        {live.feed.length > 0 && (
          <div className="flex flex-col gap-1 border-t border-[var(--border-line)] pt-2">
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-secondary)] m-0">Live events</h3>
            <ul className="flex flex-wrap gap-1.5 m-0 p-0 list-none">
              {live.feed.map((e) => (
                <li key={e.event_id} className="font-mono text-[11px] rounded-md border border-[var(--border-line)] bg-[var(--page-bg)] px-1.5 py-0.5 text-[var(--text-secondary)]">
                  #{e.event_id} {e.event_type}
                  {e.order_id ? ` · ${e.order_id}` : ''}
                  <span className="text-[var(--text-muted)]"> · {timeAgo(e.created_at)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </>
    )}
  </Card>
);
