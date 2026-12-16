import React, { useEffect, useRef, useState } from 'react';
import { Bot, CheckCircle2, Clock, Loader2, Play, Send, ShieldAlert } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { DocumentCenterPanel } from '@/components/documents/DocumentCenterPanel';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { apiClient } from '@/services/api/client';
import { manufacturingPluginApi } from '@/services/api/supplyChainApi';
import { INITIAL_ORDERS } from './salesService';

type ExecStatus = 'Waiting' | 'Running' | 'Completed' | 'Failed';

interface AgentCardData {
  name: string;
  status: ExecStatus;
  summary: string;
  confidence: string;
  warning: string;
}

const AGENT_TEMPLATES: AgentCardData[] = [
  { name: 'Inventory Agent', status: 'Waiting', summary: 'Checking FG & raw material stock...', confidence: '—', warning: '' },
  { name: 'Allocation Agent', status: 'Waiting', summary: 'Evaluating lot reservation...', confidence: '—', warning: '' },
  { name: 'RFQ Agent', status: 'Waiting', summary: 'Checking supplier lead times...', confidence: '—', warning: '' },
  { name: 'Planning Agent', status: 'Waiting', summary: 'Checking work center capacity...', confidence: '—', warning: '' },
  { name: 'Transportation Agent', status: 'Waiting', summary: 'Estimating carrier transit...', confidence: '—', warning: '' },
  { name: 'Date Validator', status: 'Waiting', summary: 'Validating commitment date...', confidence: '—', warning: '' },
];

export const FeasibilityWorkspaceView: React.FC = () => {
  const { navigate } = useRouter();
  const [ordersList, setOrdersList] = useState<Array<{
    id: string;
    poNumber: string;
    customerName: string;
    material: string;
    quantity: number;
    uom: string;
    requestedDate: string;
    proposedDate?: string | null;
    plant: string;
    status: string;
    riskLevel: string;
    confidence: number;
    shipTo: string;
  }>>(INITIAL_ORDERS.map((o) => ({ ...o })));
  const [orderId, setOrderId] = useState(INITIAL_ORDERS[1].id);
  const order = ordersList.find((o) => o.id === orderId) ?? ordersList[0] ?? INITIAL_ORDERS[1];
  const [execStatus, setExecStatus] = useState<ExecStatus>('Completed');
  const [agents, setAgents] = useState<AgentCardData[]>(AGENT_TEMPLATES);
  const [livePlan, setLivePlan] = useState<any | null>(null);
  const [mtoQuote, setMtoQuote] = useState<any | null>(null);
  const [deptAlerts, setDeptAlerts] = useState<any[]>([]);
  const [generatingSo, setGeneratingSo] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const runTokenRef = useRef(0);

  const loadDeptGate = async (targetId: string) => {
    try {
      const res = await apiClient.get<{ items?: any[] }>(
        `/sales/department-alerts?orderId=${encodeURIComponent(targetId)}`,
      );
      setDeptAlerts(res.items ?? []);
    } catch {
      // Ignore transient poll errors
    }
  };

  const runFeasibilityAgent = async (targetId: string) => {
    const token = ++runTokenRef.current;
    setExecStatus('Running');
    setBanner(`Running Feasibility Agents dynamically for ${targetId}...`);
    setAgents(
      AGENT_TEMPLATES.map((a, idx) => ({
        ...a,
        status: idx === 0 ? 'Running' : 'Waiting',
      })),
    );
    try {
      const res = await apiClient.post<{ ok: boolean; plan?: any; source?: string }>(
        `/sales/orders/${encodeURIComponent(targetId)}/feasibility`,
      );
      if (runTokenRef.current !== token) return;
      if (res?.plan) {
        setLivePlan(res.plan);
        const finalAgents: AgentCardData[] = (res.plan.agents ?? AGENT_TEMPLATES).map((a: any) => ({
          name: a.name,
          status: 'Completed' as ExecStatus,
          summary: a.summary || '',
          confidence: a.confidence || '90%',
          warning: a.warning || '',
        }));

        for (let i = 0; i < finalAgents.length; i++) {
          if (runTokenRef.current !== token) return;
          setAgents(
            finalAgents.map((fa, idx) => {
              if (idx <= i) return fa;
              if (idx === i + 1) {
                return { ...fa, status: 'Running', summary: 'Executing step...' };
              }
              return { ...fa, status: 'Waiting', summary: 'Waiting...' };
            }),
          );
          await new Promise((r) => setTimeout(r, 160));
        }
        if (runTokenRef.current !== token) return;
        setExecStatus('Completed');
        await loadDeptGate(targetId);
        const isDirectFlow = res.plan.flowType === 'FG_DIRECT';
        const mfgPluginEnabled = import.meta.env.VITE_ENABLE_MFG_PLUGIN_ENDPOINTS === 'true';
        if (!isDirectFlow && mfgPluginEnabled) {
          manufacturingPluginApi
            .runQuoteBuildup({ orderId: targetId, quantity: order.quantity })
            .then((q) => setMtoQuote(q))
            .catch(() => setMtoQuote(null));
        } else {
          setMtoQuote(null);
        }
        setBanner(
          isDirectFlow
            ? `Flow 1 completed for ${targetId}: FG available -> Transportation Agent calculated delivery date (${res.plan.proposedCommitment}). Alerts sent to Inventory & Transportation logins.`
            : `Flow 2 completed for ${targetId}: FG shortfall detected -> Replenishment plan created and alerts sent to appropriate departments.`,
        );
      }
    } catch (err) {
      if (runTokenRef.current !== token) return;
      setExecStatus('Failed');
      setAgents((prev) => prev.map((a) => (a.status === 'Running' ? { ...a, status: 'Failed' } : a)));
      setBanner(err instanceof Error ? err.message : `Feasibility run failed for ${targetId}.`);
    }
  };

  useEffect(() => {
    let active = true;
    const init = async () => {
      try {
        const res = await apiClient.get<{ items?: any[] }>('/sales/orders?includeDrafts=true');
        if (!active) return;
        const mapped = (res.items ?? []).map((o) => ({
          id: o.order_id || o.id,
          poNumber: o.poNumber || o.order_id,
          customerName: o.customerName || 'Customer',
          material: o.material || o.materialCode || 'Component Assembly',
          quantity: Number(o.totalQty ?? 100),
          uom: o.uom || 'PCS',
          requestedDate: o.requestedDate || '2026-12-30',
          proposedDate: o.promisedDate || o.requestedDate || '2026-12-30',
          plant: o.plant_id || 'P01',
          status: o.status || 'FEASIBILITY_PENDING',
          riskLevel: o.risk || 'Medium',
          confidence: 0.88,
          shipTo: o.shipTo || 'Chennai Plant (P01)',
        }));
        if (mapped.length > 0) setOrdersList(mapped);

        const pendingId = sessionStorage.getItem('m360_feasibility_order_id');
        if (pendingId) {
          sessionStorage.removeItem('m360_feasibility_order_id');
          setOrderId(pendingId);
          await runFeasibilityAgent(pendingId);
        } else if (mapped.length > 0) {
          setOrderId(mapped[0].id);
          await runFeasibilityAgent(mapped[0].id);
        }
      } catch {
        // Keep fallback orders if backend unavailable
      }
    };
    void init();
    return () => {
      active = false;
    };
  }, []);

  const proposedDate = livePlan?.proposedCommitment ?? order.proposedDate ?? order.requestedDate;
  const varianceDays = Number(livePlan?.dateVarianceDays ?? 0);
  const riskLevel = livePlan?.risk ?? order.riskLevel;
  const confidencePct = livePlan?.confidence
    ? Number(livePlan.confidence) > 1
      ? Math.round(Number(livePlan.confidence))
      : Math.round(Number(livePlan.confidence) * 100)
    : Math.round(order.confidence * 100);
  const delayReason = livePlan?.delayReason ?? 'Evaluating inventory, production, and logistics...';
  const completedAgents = agents.filter((a) => a.status === 'Completed').length;
  const deptOnlyAlerts = deptAlerts.filter(
    (a) => a.department !== 'Plant Head' && a.department !== 'Sales Notification',
  );
  const phAlert = deptAlerts.find((a) => a.department === 'Plant Head');
  const salesNotif = deptAlerts.find((a) => a.department === 'Sales Notification');
  const allDeptsApproved = deptOnlyAlerts.length > 0 && deptOnlyAlerts.every((a) => a.status === 'Approved');
  const plantHeadApproved =
    phAlert?.status === 'Approved' ||
    salesNotif?.status === 'Approved' ||
    order.status === 'PLANT_HEAD_APPROVED' ||
    order.status === 'CONFIRMED';
  const canGenerateSalesOrder = allDeptsApproved && plantHeadApproved;
  const isDirectFlow = livePlan?.flowType === 'FG_DIRECT';

  return (
    <div className="space-y-5">
      {/* Header + F. Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Bot className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Feasibility Workspace</h1>
          {livePlan?.flowType && (
            <Badge variant={isDirectFlow ? 'green' : 'blue'}>
              {isDirectFlow ? 'Flow 1: FG Available -> Direct Transportation' : 'Flow 2: FG Shortfall -> Replenishment Plan'}
            </Badge>
          )}
          <select
            className="px-2.5 py-1 text-xs rounded-lg border border-[var(--border-subtle)] font-mono"
            value={orderId}
            onChange={(e) => {
              const id = e.target.value;
              setOrderId(id);
              void runFeasibilityAgent(id);
            }}
          >
            {ordersList.map((o) => (
              <option key={o.id} value={o.id}>
                {o.id} ({o.poNumber})
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={execStatus === 'Running'}
            onClick={() => void runFeasibilityAgent(order.id)}
          >
            <Play className="w-3.5 h-3.5 mr-1" />
            {execStatus === 'Running' ? 'Running Agents...' : 'Run Feasibility Again'}
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={execStatus === 'Running' || !canGenerateSalesOrder || generatingSo}
            title={
              canGenerateSalesOrder
                ? 'Generate Final Sales Order'
                : 'Blocked until all 4 departments and Plant Head approve'
            }
            onClick={async () => {
              setGeneratingSo(true);
              try {
                const res = await apiClient.post<{ ok: boolean; salesOrderNumber: string }>(
                  `/sales/orders/${encodeURIComponent(order.id)}/generate-sales-order`,
                );
                setBanner(`Final Sales Order ${res.salesOrderNumber} generated!`);
              } catch (err) {
                setBanner(err instanceof Error ? err.message : 'Cannot generate Sales Order yet.');
              } finally {
                setGeneratingSo(false);
              }
            }}
          >
            <Send className="w-3.5 h-3.5 mr-1" />
            {generatingSo ? 'Generating...' : canGenerateSalesOrder ? 'Generate Sales Order' : 'Sales Order Locked (Awaiting Approvals)'}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => navigate(`/app/sales/orders/${order.id}`)}>
            View Approval History
          </Button>
        </div>
      </div>

      {banner && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-xs text-emerald-900">
          {banner}
        </Card>
      )}

      {/* A. Order Summary */}
      <Card className="p-4 grid grid-cols-2 md:grid-cols-7 gap-3 text-xs">
        <div><div className="text-[var(--text-muted)]">Order No.</div><div className="font-mono font-semibold">{order.id}</div></div>
        <div><div className="text-[var(--text-muted)]">Customer</div><div className="font-semibold">{order.customerName}</div></div>
        <div><div className="text-[var(--text-muted)]">Material</div><div className="font-semibold">{order.material}</div></div>
        <div><div className="text-[var(--text-muted)]">Quantity</div><div className="font-semibold">{order.quantity.toLocaleString()} {order.uom}</div></div>
        <div><div className="text-[var(--text-muted)]">Requested Date</div><div className="font-semibold">{order.requestedDate}</div></div>
        <div><div className="text-[var(--text-muted)]">Plant</div><div className="font-semibold">{order.plant}</div></div>
        <div><div className="text-[var(--text-muted)]">Feasibility Status</div><Badge variant="orange">{order.status}</Badge></div>
      </Card>

      {/* C. Feasibility Results + E. Date Proposal */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-7 p-4 space-y-2 text-xs">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Feasibility Results</h2>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div><div className="text-[var(--text-muted)]">Date Variance</div><Badge variant={varianceDays > 0 ? 'orange' : 'green'}>{varianceDays > 0 ? `+${varianceDays} days later` : 'On Time (0d)'}</Badge></div>
            <div><div className="text-[var(--text-muted)]">Feasibility</div><div className="font-semibold">{livePlan?.status ?? (varianceDays > 0 ? 'Feasible with delay' : 'Feasible')}</div></div>
            <div><div className="text-[var(--text-muted)]">Risk</div><Badge variant={riskLevel === 'High' || riskLevel === 'Critical' ? 'red' : riskLevel === 'Medium' ? 'orange' : 'green'}>{riskLevel}</Badge></div>
            <div><div className="text-[var(--text-muted)]">Confidence</div><div className="font-semibold">{confidencePct}%</div></div>
          </div>
          <div className="pt-2 border-t border-[var(--border-subtle)] text-[var(--text-secondary)]">
            <strong>Assessment:</strong> {delayReason}
          </div>
        </Card>

        <Card className="lg:col-span-5 p-4 space-y-2 text-xs">
          <h2 className="text-sm font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4 text-emerald-600" />
            Date Proposal (Read-Only)
          </h2>
          <div className="grid grid-cols-3 gap-2">
            <div className="p-2 rounded border border-[var(--border-subtle)]">
              <div className="text-[var(--text-muted)]">Requested Date</div>
              <div className="font-semibold">{order.requestedDate}</div>
            </div>
            <div className="p-2 rounded border border-[var(--border-subtle)]">
              <div className="text-[var(--text-muted)]">Earliest Feasible</div>
              <div className="font-semibold">{proposedDate}</div>
            </div>
            <div className="p-2 rounded border border-purple-300 bg-purple-50/50">
              <div className="text-purple-800">Proposed Commitment</div>
              <div className="font-semibold text-purple-900">{proposedDate}</div>
            </div>
          </div>
        </Card>
      </div>

      {/* B. Agent Pipeline Progress + Dynamic Highlighted Cards */}
      <Card className="p-3.5 space-y-2 text-xs">
        <div className="flex items-center justify-between">
          <span className="font-semibold text-[var(--text-primary)]">
            Agent Execution Pipeline ({completedAgents} / {agents.length} completed)
          </span>
          <Badge variant={execStatus === 'Running' ? 'blue' : execStatus === 'Failed' ? 'red' : 'green'}>
            {execStatus}
          </Badge>
        </div>
        <div className="w-full h-2 rounded-full bg-slate-100 overflow-hidden">
          <div
            className={`h-full transition-all duration-300 ${execStatus === 'Failed' ? 'bg-rose-500' : 'bg-purple-600'}`}
            style={{ width: `${Math.round((completedAgents / Math.max(1, agents.length)) * 100)}%` }}
          />
        </div>
      </Card>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {agents.map((a) => {
          const isRunning = a.status === 'Running';
          const isCompleted = a.status === 'Completed';
          const isFailed = a.status === 'Failed';
          const cardClass = isRunning
            ? 'p-4 space-y-2 text-xs border-2 border-purple-500 bg-purple-50/60 ring-2 ring-purple-200 transition-all'
            : isCompleted
              ? 'p-4 space-y-2 text-xs border border-emerald-200 bg-white transition-all'
              : isFailed
                ? 'p-4 space-y-2 text-xs border border-rose-300 bg-rose-50/40 transition-all'
                : 'p-4 space-y-2 text-xs border border-[var(--border-subtle)] bg-slate-50/50 opacity-75 transition-all';
          return (
            <Card key={a.name} className={cardClass}>
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  {isRunning && <Loader2 className="w-4 h-4 text-purple-600 animate-spin shrink-0" />}
                  {isCompleted && <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />}
                  {a.status === 'Waiting' && <Clock className="w-4 h-4 text-slate-400 shrink-0" />}
                  <h3 className="text-sm font-semibold text-[var(--text-primary)]">{a.name}</h3>
                </div>
                <Badge
                  variant={
                    isCompleted ? 'green' : isRunning ? 'blue' : isFailed ? 'red' : 'neutral'
                  }
                >
                  {a.status}
                </Badge>
              </div>
              <div className="font-medium text-[var(--text-primary)]">{a.summary}</div>
              <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                <span>Confidence: {a.confidence}</span>
                {isRunning && <span className="text-purple-700 font-semibold">Executing...</span>}
              </div>
              {a.warning && (
                <div className="text-[11px] text-amber-800 flex items-center gap-1 pt-0.5">
                  <ShieldAlert className="w-3.5 h-3.5 text-amber-600 shrink-0" />
                  {a.warning}
                </div>
              )}
            </Card>
          );
        })}
      </div>
      {mtoQuote && !isDirectFlow && (
        <Card className="p-4 border border-purple-200 bg-purple-50/40 space-y-2 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-purple-900">MTO Quote Buildup (Recommendation Only)</h2>
            <Badge variant="purple">{mtoQuote.bidRecommendation}</Badge>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
            <div><span className="text-slate-500">Material:</span> <strong>INR {Number(mtoQuote.costBuildup?.materialCost || 0).toLocaleString()}</strong></div>
            <div><span className="text-slate-500">Machining:</span> <strong>INR {Number(mtoQuote.costBuildup?.machiningAndSetupCost || 0).toLocaleString()}</strong></div>
            <div><span className="text-slate-500">QC/Pack:</span> <strong>INR {Number(mtoQuote.costBuildup?.qcAndPackagingCost || 0).toLocaleString()}</strong></div>
            <div><span className="text-slate-500">Margin:</span> <strong>{mtoQuote.costBuildup?.estimatedMargin != null ? `INR ${Number(mtoQuote.costBuildup.estimatedMargin).toLocaleString()}` : mtoQuote.costBuildup?.marginStatus}</strong></div>
            <div><span className="text-purple-800">Total Quote:</span> <strong className="text-purple-900">{mtoQuote.costBuildup?.recommendedQuoteTotal != null ? `INR ${Number(mtoQuote.costBuildup.recommendedQuoteTotal).toLocaleString()}` : 'Blocked (unconfigured margin)'}</strong></div>
          </div>
        </Card>
      )}

      {/* C. Multi-Department & Plant Head Approval Gate */}
      <Card className="p-4 space-y-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              Department &amp; Plant Head Approval Gate (Required Before Sales Order Generation)
            </h2>
            <p className="text-[11px] text-[var(--text-muted)]">
              {isDirectFlow
                ? 'Flow 1: Alerts routed to Inventory & Transportation logins. Once both approve, it moves to Plant Head; Plant Head approval notifies Sales to create the Sales Order.'
                : 'Flow 2: Alerts routed to appropriate departments. Once all departments approve, it moves to Plant Head; Plant Head approval notifies Sales to create the Sales Order.'}
            </p>
          </div>
          <Button size="sm" variant="secondary" onClick={() => void loadDeptGate(order.id)}>
            Refresh Approvals
          </Button>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
          {deptOnlyAlerts.map((a) => (
            <div key={a.alertId} className="p-2.5 rounded-lg border border-[var(--border-subtle)] space-y-1">
              <div className="flex items-center justify-between gap-1">
                <span className="font-semibold text-[var(--text-primary)] truncate">{a.department}</span>
                <Badge variant={a.status === 'Approved' ? 'green' : a.status === 'Rejected' ? 'red' : 'orange'}>
                  {a.status}
                </Badge>
              </div>
              <div className="text-[11px] text-[var(--text-muted)] truncate">{a.targetRoles?.join(', ')}</div>
            </div>
          ))}
          <div className="p-2.5 rounded-lg border border-purple-200 bg-purple-50/40 space-y-1">
            <div className="flex items-center justify-between gap-1">
              <span className="font-semibold text-purple-900">Plant Head</span>
              <Badge variant={plantHeadApproved ? 'green' : allDeptsApproved ? 'orange' : 'neutral'}>
                {plantHeadApproved ? 'Approved' : allDeptsApproved ? 'Pending Review' : 'Locked'}
              </Badge>
            </div>
            <div className="text-[11px] text-purple-800">
              {plantHeadApproved
                ? 'Sales notified · SO unlocked'
                : allDeptsApproved
                  ? 'Ready for Plant Head'
                  : `Awaiting ${deptOnlyAlerts.filter((a) => a.status !== 'Approved').length || deptOnlyAlerts.length} approval(s)`}
            </div>
          </div>
        </div>
      </Card>

      <DocumentCenterPanel
        docType="order_confirmation"
        entityId={order.id}
        orderId={order.id}
        title="Sales Order & Invoice Documents (Document Agent)"
        extraDocTypes={[
          { docType: 'proforma_invoice', label: 'Generate Proforma Invoice' },
          { docType: 'tax_invoice', label: 'Generate Tax Invoice' },
        ]}
      />
    </div>
  );
};
