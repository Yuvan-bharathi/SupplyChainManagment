import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BarChart3,
  Bell,
  Bot,
  Box,
  Building2,
  Calendar,
  CheckCircle2,
  ChevronRight,
  ClipboardList,
  Clock,
  FileText,
  Flag,
  Lightbulb,
  Loader2,
  Package,
  Play,
  RefreshCw,
  Send,
  Truck,
  Users,
  Warehouse,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { DocumentCenterPanel } from '@/components/documents/DocumentCenterPanel';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { apiClient } from '@/services/api/client';
import { INITIAL_ORDERS } from './salesService';

type ExecStatus = 'Waiting' | 'Running' | 'Completed' | 'Failed';

interface AgentCardData {
  name: string;
  status: ExecStatus;
  summary: string;
  confidence: string;
  warning: string;
}

interface FgComparisonItem {
  sku: string;
  description: string;
  requestedQty: number;
  uom: string;
  fgAvailable: number;
  l2Reallocatable?: number;
  l3RmBuildable?: number;
  l5NetShortfall?: number;
  resolutionPath?: string;
  shortage: number;
  status: 'Available' | 'Shortage';
}

const AGENT_TEMPLATES: AgentCardData[] = [
  { name: 'Inventory Agent', status: 'Waiting', summary: 'Checking FG & raw material stock...', confidence: '—', warning: '' },
  { name: 'Transportation Agent', status: 'Waiting', summary: 'Awaiting Inventory approval...', confidence: '—', warning: '' },
];

export const FeasibilityWorkspaceView: React.FC = () => {
  const { navigate } = useRouter();
  const [ordersList, setOrdersList] = useState<
    Array<{
      id: string;
      poNumber: string;
      customerName: string;
      materialCode: string;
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
    }>
  >(
    INITIAL_ORDERS.map((o) => ({
      ...o,
      materialCode: 'MAT-PCB-001',
    })),
  );
  const [orderId, setOrderId] = useState(INITIAL_ORDERS[1].id);
  const order = ordersList.find((o) => o.id === orderId) ?? ordersList[0] ?? { ...INITIAL_ORDERS[1], materialCode: 'MAT-PCB-001' };
  const [execStatus, setExecStatus] = useState<ExecStatus>('Completed');
  const [agents, setAgents] = useState<AgentCardData[]>(AGENT_TEMPLATES);
  const [livePlan, setLivePlan] = useState<any | null>(null);
  const [deptAlerts, setDeptAlerts] = useState<any[]>([]);
  const [generatingSo, setGeneratingSo] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [showAgentDetails, setShowAgentDetails] = useState(false);
  const runTokenRef = useRef(0);

  const loadDeptGate = async (targetId: string) => {
    try {
      const [alertsRes, orderRes] = await Promise.all([
        apiClient.get<{ items?: any[] }>(`/sales/department-alerts?orderId=${encodeURIComponent(targetId)}`),
        apiClient.get<{ order?: any; feasibility?: any[] }>(`/sales/orders/${encodeURIComponent(targetId)}`),
      ]);
      setDeptAlerts(alertsRes.items ?? []);
      if (orderRes?.feasibility && orderRes.feasibility.length > 0) {
        const latestPlan = orderRes.feasibility[orderRes.feasibility.length - 1];
        setLivePlan(latestPlan);
        if (latestPlan.agents) {
          setAgents(
            latestPlan.agents.map((a: any) => ({
              name: a.name,
              status: 'Completed' as ExecStatus,
              summary: a.summary || '',
              confidence: a.confidence || '90%',
              warning: a.warning || '',
            })),
          );
        }
      }
      if (orderRes?.order) {
        setOrdersList((prev) =>
          prev.map((o) =>
            o.id === targetId
              ? {
                  ...o,
                  status: orderRes.order.status ?? o.status,
                  proposedDate: orderRes.order.promisedDate ?? o.proposedDate,
                }
              : o,
          ),
        );
      }
    } catch {
      // Ignore transient poll errors
    }
  };

  const runFeasibilityAgent = async (targetId: string, plantOverride?: string) => {
    const token = ++runTokenRef.current;
    setExecStatus('Running');
    setBanner(null);
    setAgents(
      AGENT_TEMPLATES.map((a, idx) => ({
        ...a,
        status: idx === 0 ? 'Running' : 'Waiting',
      })),
    );
    try {
      const qs = plantOverride ? `?plantId=${encodeURIComponent(plantOverride)}` : '';
      const res = await apiClient.post<{ ok: boolean; plan?: any; source?: string }>(
        `/sales/orders/${encodeURIComponent(targetId)}/feasibility${qs}`,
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
          await new Promise((r) => setTimeout(r, 140));
        }
        if (runTokenRef.current !== token) return;
        setExecStatus('Completed');
        await loadDeptGate(targetId);
        const isDirectFlow = res.plan.flowType === 'FG_DIRECT';
        setBanner(
          isDirectFlow
            ? `FG Stock available for ${targetId}: Inventory approval alert sent. Once Inventory approves, Transportation Agent will calculate schedule and notify Logistics.`
            : `FG Shortfall detected for ${targetId}: Replenishment plan prepared and sent for department approvals.`,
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
          materialCode: o.materialCode || 'MAT-PCB-001',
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
          const targetId = mapped[0].id;
          setOrderId(targetId);
          // Load existing plan if already run, otherwise run feasibility
          const detail = await apiClient
            .get<{ feasibility?: any[] }>(`/sales/orders/${encodeURIComponent(targetId)}`)
            .catch(() => null);
          if (!active) return;
          if (detail?.feasibility && detail.feasibility.length > 0) {
            await loadDeptGate(targetId);
            setExecStatus('Completed');
          } else {
            await runFeasibilityAgent(targetId);
          }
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
  const riskLevel = livePlan?.risk ?? order.riskLevel;
  const isDirectFlow = livePlan?.flowType === 'FG_DIRECT';

  const fgItems: FgComparisonItem[] =
    Array.isArray(livePlan?.items) && livePlan.items.length > 0
      ? livePlan.items
      : [
          {
            sku: order.materialCode || 'MAT-PCB-001',
            description: order.material,
            requestedQty: order.quantity,
            uom: order.uom,
            fgAvailable: Number(livePlan?.fgAvailable ?? order.quantity),
            shortage: Number(livePlan?.shortfall ?? 0),
            status: Number(livePlan?.shortfall ?? 0) > 0 ? 'Shortage' : 'Available',
          },
        ];

  const shortageItemsCount = fgItems.filter((i) => i.shortage > 0).length;
  const totalShortageQty = fgItems.reduce((sum, i) => sum + i.shortage, 0);

  const deptOnlyAlerts = deptAlerts.filter(
    (a) => a.department !== 'Plant Head' && a.department !== 'Sales Notification',
  );
  const invAlert = deptAlerts.find((a) => a.department === 'Inventory & Warehouse');
  const procAlert = deptAlerts.find((a) => a.department === 'Procurement');
  const prodAlert = deptAlerts.find((a) => a.department === 'Production');
  const logAlert = deptAlerts.find((a) => a.department === 'Logistics');
  const phAlert = deptAlerts.find((a) => a.department === 'Plant Head');
  const salesNotif = deptAlerts.find((a) => a.department === 'Sales Notification');

  const requiresProcurement =
    Boolean(livePlan?.ladderSummary?.requiresProcurement) ||
    Number(livePlan?.ladderSummary?.l5NetShortfall ?? 0) > 0 ||
    Boolean(procAlert);
  const requiresProduction =
    Boolean(livePlan?.ladderSummary?.requiresProduction) ||
    Number(livePlan?.ladderSummary?.l3FreeRmBuildable ?? 0) + Number(livePlan?.ladderSummary?.l5NetShortfall ?? 0) > 0 ||
    Boolean(prodAlert);

  const invApproved = invAlert?.status === 'Approved';
  const invRejected = invAlert?.status === 'Rejected';
  const procApproved = procAlert?.status === 'Approved';
  const procRejected = procAlert?.status === 'Rejected';
  const prodApproved = prodAlert?.status === 'Approved';
  const prodRejected = prodAlert?.status === 'Rejected';
  const logApproved = logAlert?.status === 'Approved';
  const logRejected = logAlert?.status === 'Rejected';
  const allDeptsApproved = deptOnlyAlerts.length > 0 && deptOnlyAlerts.every((a) => a.status === 'Approved');
  const plantHeadApproved =
    phAlert?.status === 'Approved' ||
    salesNotif?.status === 'Approved' ||
    order.status === 'PLANT_HEAD_APPROVED' ||
    order.status === 'CONFIRMED';
  const plantHeadRejected = phAlert?.status === 'Rejected' || order.status === 'ON_HOLD';
  const canGenerateSalesOrder = allDeptsApproved && plantHeadApproved;

  // 5-Step Progress Stepper state
  const step1Done = execStatus === 'Completed' && Boolean(livePlan);
  const step2Status = invApproved ? 'Approved' : invRejected ? 'Rejected' : invAlert ? 'Pending' : 'Pending';
  const step3Status = logApproved
    ? 'Approved'
    : logRejected
      ? 'Rejected'
      : logAlert
        ? 'Pending'
        : invApproved
          ? 'Pending'
          : 'Waiting';
  const step4Status = plantHeadApproved
    ? 'Approved'
    : plantHeadRejected
      ? 'Rejected'
      : allDeptsApproved
        ? 'Pending'
        : 'Waiting';
  const step5Status = order.status === 'CONFIRMED' ? 'Completed' : canGenerateSalesOrder ? 'Ready' : 'Pending';

  const stepperItems = [
    { num: 1, title: '1. Check FG Availability', sub: execStatus === 'Running' ? 'In Progress...' : step1Done ? 'Completed' : 'Pending', active: execStatus === 'Running', done: step1Done, icon: Box },
    { num: 2, title: '2. Inventory Approval', sub: step2Status, active: step1Done && !invApproved && !invRejected, done: invApproved, icon: Users },
    { num: 3, title: '3. Transportation Approval', sub: step3Status === 'Waiting' ? 'Pending' : step3Status, active: invApproved && !logApproved && !logRejected, done: logApproved, icon: Truck },
    { num: 4, title: '4. Plant Head Approval', sub: step4Status === 'Waiting' ? 'Pending' : step4Status, active: allDeptsApproved && !plantHeadApproved && !plantHeadRejected, done: plantHeadApproved, icon: Building2 },
    { num: 5, title: '5. Final Commitment', sub: step5Status, active: canGenerateSalesOrder && order.status !== 'CONFIRMED', done: order.status === 'CONFIRMED', icon: Flag },
  ];

  const workflowBadgeLabel = livePlan?.flowStage || order.status || 'FEASIBILITY_PENDING';

  return (
    <div className="space-y-5">
      {/* Top Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => navigate('/app/sales/validation')}
            className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] bg-white flex items-center justify-center text-[var(--text-secondary)] hover:bg-slate-50 cursor-pointer"
            title="Back to Order Validation"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-xl font-bold text-[var(--text-primary)]">Feasibility Workspace</h1>
              <select
                className="px-2.5 py-1 text-xs rounded-lg border border-[var(--border-subtle)] bg-white font-mono"
                value={orderId}
                onChange={(e) => {
                  const id = e.target.value;
                  setOrderId(id);
                  void loadDeptGate(id);
                }}
              >
                {ordersList.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.poNumber} ({o.id})
                  </option>
                ))}
              </select>
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              Real-time feasibility check and approval workflow
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={execStatus === 'Running'}
            onClick={() => void runFeasibilityAgent(order.id)}
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1 ${execStatus === 'Running' ? 'animate-spin' : ''}`} />
            {execStatus === 'Running' ? 'Checking Stock...' : 'Re-run Feasibility'}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => void loadDeptGate(order.id)}
          >
            Refresh Status
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={execStatus === 'Running' || !canGenerateSalesOrder || generatingSo}
            title={
              canGenerateSalesOrder
                ? 'Convert PO to Sales Order'
                : 'Locked until Inventory, Transportation/Department, and Plant Head approvals are completed'
            }
            onClick={async () => {
              setGeneratingSo(true);
              try {
                const res = await apiClient.post<{ ok: boolean; salesOrderNumber: string }>(
                  `/sales/orders/${encodeURIComponent(order.id)}/generate-sales-order`,
                );
                setBanner(`Sales Order ${res.salesOrderNumber} created from PO ${order.poNumber}! Opening Order Book...`);
                await loadDeptGate(order.id);
                setTimeout(() => navigate('/app/sales/orders'), 600);
              } catch (err) {
                setBanner(err instanceof Error ? err.message : 'Cannot convert to Sales Order yet.');
              } finally {
                setGeneratingSo(false);
              }
            }}
          >
            <Send className="w-3.5 h-3.5 mr-1" />
            {generatingSo
              ? 'Converting...'
              : canGenerateSalesOrder
                ? 'Convert to Sales Order'
                : 'Convert to Sales Order (Locked)'}
          </Button>
        </div>
      </div>

      {banner && (
        <Card className="p-3 border border-purple-200 bg-purple-50/70 text-xs text-purple-900 flex items-center justify-between gap-2">
          <span>{banner}</span>
          <button
            type="button"
            className="text-[11px] font-semibold underline cursor-pointer shrink-0"
            onClick={() => setBanner(null)}
          >
            Dismiss
          </button>
        </Card>
      )}

      {/* PO Summary Strip */}
      <Card className="p-4 flex flex-wrap items-center justify-between gap-4 bg-white border border-[var(--border-subtle)] rounded-2xl">
        <div className="flex items-center gap-3 min-w-[220px]">
          <div className="w-10 h-10 rounded-xl bg-purple-100 text-purple-700 flex items-center justify-center shrink-0">
            <FileText className="w-5 h-5" />
          </div>
          <div>
            <div className="text-sm font-bold text-[var(--text-primary)]">
              Customer PO #{order.poNumber}
            </div>
            <div className="text-xs text-[var(--text-muted)]">
              {order.customerName} | Plant: {order.plant}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2.5 text-xs">
          <Calendar className="w-4 h-4 text-slate-400 shrink-0" />
          <div>
            <div className="text-[var(--text-muted)]">Requested Delivery Date</div>
            <div className="font-bold text-[var(--text-primary)]">{order.requestedDate}</div>
          </div>
        </div>

        <div className="flex items-center gap-2.5 text-xs">
          <Package className="w-4 h-4 text-slate-400 shrink-0" />
          <div>
            <div className="text-[var(--text-muted)]">Total Items</div>
            <div className="font-bold text-[var(--text-primary)]">{fgItems.length}</div>
          </div>
        </div>

        <div className="flex items-center gap-2.5 text-xs">
          <ClipboardList className="w-4 h-4 text-slate-400 shrink-0" />
          <div>
            <div className="text-[var(--text-muted)]">Total Quantity</div>
            <div className="font-bold text-[var(--text-primary)]">
              {order.quantity.toLocaleString()} {order.uom}
            </div>
          </div>
        </div>

        <div className="text-right">
          <div className="text-[11px] text-[var(--text-muted)] mb-0.5">Status</div>
          <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-purple-50 border border-purple-200 text-xs font-semibold text-purple-800">
            {workflowBadgeLabel}
            <span className="w-2 h-2 rounded-full bg-purple-600" />
          </span>
        </div>
      </Card>

      {/* 5-Step Horizontal Progress Stepper */}
      <div className="px-2 py-1 overflow-x-auto">
        <div className="min-w-[720px] grid grid-cols-5 items-start gap-2">
          {stepperItems.map((step, idx) => {
            const Icon = step.icon;
            const isHighlighted = step.active || step.done;
            return (
              <div key={step.num} className="relative flex flex-col items-center text-center">
                {idx < stepperItems.length - 1 && (
                  <div className="hidden md:flex items-center justify-center absolute top-5 left-[calc(50%+24px)] right-[calc(-50%+24px)] h-px bg-slate-200 z-0">
                    <ArrowRight className="w-3.5 h-3.5 text-slate-300 bg-[var(--bg-page)] px-0.5" />
                  </div>
                )}
                <div
                  className={`relative z-10 w-10 h-10 rounded-full flex items-center justify-center border-2 transition-all ${
                    step.active
                      ? 'bg-purple-600 border-purple-300 text-white ring-4 ring-purple-100 shadow-sm'
                      : step.done
                        ? 'bg-emerald-500 border-emerald-200 text-white'
                        : 'bg-white border-slate-200 text-slate-400'
                  }`}
                >
                  {step.done ? <CheckCircle2 className="w-5 h-5" /> : <Icon className="w-4 h-4" />}
                </div>
                <div
                  className={`mt-2 text-xs font-semibold ${
                    isHighlighted ? 'text-purple-900' : 'text-[var(--text-secondary)]'
                  }`}
                >
                  {step.title}
                </div>
                <div className="text-[11px] text-[var(--text-muted)]">({step.sub})</div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Main Split: Finished Goods Availability Check (8 cols) + Inventory Decision (4 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch">
        <div className="lg:col-span-8 rounded-2xl border border-purple-200/80 bg-white overflow-hidden shadow-xs flex flex-col">
          {/* Gradient Header */}
          <div className="bg-gradient-to-r from-indigo-600 via-purple-600 to-purple-500 px-5 py-3.5 text-white flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold flex items-center gap-2">
                <Bot className="w-4 h-4" />
                Finished Goods Availability Check
              </h2>
              <p className="text-[11px] text-purple-100">
                Comparing customer request with available finished goods...
              </p>
            </div>
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-white/95 text-purple-800 text-xs font-semibold shadow-xs">
              {execStatus === 'Running' ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin text-purple-600" />
                  Checking Stock...
                </>
              ) : shortageItemsCount > 0 ? (
                <>
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />
                  Shortage Detected
                </>
              ) : (
                <>
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                  FG Stock Available
                </>
              )}
            </div>
          </div>

          {/* Comparison Table */}
          <div className="overflow-x-auto flex-1">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="border-b border-slate-100 bg-slate-50/70 text-[var(--text-secondary)]">
                  <th className="py-2.5 px-4 text-left font-semibold">Product / SKU</th>
                  <th className="py-2.5 px-3 text-center font-semibold">Customer Requested</th>
                  <th className="py-2.5 px-3 text-center font-semibold">FG Available</th>
                  <th className="py-2.5 px-3 text-center font-semibold">Shortage</th>
                  <th className="py-2.5 px-4 text-center font-semibold">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {fgItems.map((item) => {
                  const isShort = item.shortage > 0;
                  return (
                    <tr key={item.sku} className="hover:bg-slate-50/60">
                      <td className="py-3.5 px-4">
                        <div className="flex items-center gap-3">
                          <div className="w-9 h-9 rounded-lg bg-slate-100 border border-slate-200 flex items-center justify-center text-slate-500 shrink-0">
                            <Package className="w-4 h-4" />
                          </div>
                          <div>
                            <div className="font-bold text-[var(--text-primary)] font-mono">{item.sku}</div>
                            <div className="text-[11px] text-[var(--text-muted)] line-clamp-1">{item.description}</div>
                            {item.resolutionPath && (
                              <div className="text-[10px] font-medium text-purple-700 mt-0.5">
                                {item.resolutionPath}
                              </div>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="py-3.5 px-3 text-center">
                        <div className="text-sm font-bold text-[var(--text-primary)]">
                          {item.requestedQty.toLocaleString()}
                        </div>
                        <div className="text-[11px] text-[var(--text-muted)]">{item.uom}</div>
                      </td>
                      <td className="py-3.5 px-3 text-center bg-emerald-50/50">
                        <div className="text-sm font-bold text-emerald-700">
                          {item.fgAvailable.toLocaleString()}
                        </div>
                        <div className="text-[11px] text-emerald-600">{item.uom}</div>
                      </td>
                      <td className={`py-3.5 px-3 text-center ${isShort ? 'bg-rose-50/60' : ''}`}>
                        <div className={`text-sm font-bold ${isShort ? 'text-rose-600' : 'text-[var(--text-primary)]'}`}>
                          {item.shortage.toLocaleString()}
                        </div>
                        <div className={`text-[11px] ${isShort ? 'text-rose-500' : 'text-[var(--text-muted)]'}`}>
                          {item.uom}
                        </div>
                      </td>
                      <td className="py-3.5 px-4 text-center">
                        <span
                          className={`inline-flex items-center gap-1 px-3 py-1 rounded-full text-xs font-semibold ${
                            isShort
                              ? 'bg-rose-50 text-rose-700 border border-rose-200'
                              : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                          }`}
                        >
                          {isShort ? (
                            <AlertTriangle className="w-3.5 h-3.5" />
                          ) : (
                            <CheckCircle2 className="w-3.5 h-3.5" />
                          )}
                          {item.status}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Right: Inventory Decision */}
        <Card className="lg:col-span-4 p-4 rounded-2xl border border-[var(--border-subtle)] bg-white flex flex-col justify-between gap-3 text-xs">
          <div className="space-y-3">
            <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
              <Lightbulb className="w-4 h-4 text-purple-600" />
              Inventory Decision
            </h2>

            {shortageItemsCount > 0 ? (
              <>
                <p className="text-[var(--text-secondary)] leading-relaxed">
                  <strong>{fgItems.length - shortageItemsCount}</strong> of <strong>{fgItems.length}</strong> item(s) available in FG;{' '}
                  <strong>{shortageItemsCount}</strong> item(s) short. Inventory Agent built an{' '}
                  <span className="text-purple-700 font-semibold">L1 → L5 Ladder Plan</span>:
                </p>
                <div className="p-3 rounded-xl border border-purple-200/80 bg-purple-50/40 space-y-1.5">
                  <div className="font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
                    <ClipboardList className="w-3.5 h-3.5 text-purple-600" />
                    Allocation Ladder Plan
                  </div>
                  <div className="flex justify-between text-[var(--text-secondary)]">
                    <span>L1 · Free Finished Goods</span>
                    <span className="font-semibold text-emerald-700">
                      {Number(livePlan?.ladderSummary?.l1FreeFg ?? livePlan?.fgAvailable ?? 0).toLocaleString()} {order.uom}
                    </span>
                  </div>
                  <div className="flex justify-between text-[var(--text-secondary)]">
                    <span>L2 · Donor Order Reallocation</span>
                    <span className="font-semibold text-purple-700">
                      {Number(livePlan?.ladderSummary?.l2ReallocatableFg ?? 0).toLocaleString()} {order.uom}
                    </span>
                  </div>
                  {Array.isArray(livePlan?.ladderSummary?.donorMoves) && livePlan.ladderSummary.donorMoves.length > 0 && (
                    <div className="text-[10px] text-purple-800 bg-white/80 rounded px-2 py-1 border border-purple-100">
                      Donors:{' '}
                      {livePlan.ladderSummary.donorMoves
                        .slice(0, 2)
                        .map((m: any) => `${m.donorPoNumber} (${m.takeQty} ${m.uom})`)
                        .join(', ')}
                    </div>
                  )}
                  <div className="flex justify-between text-[var(--text-secondary)]">
                    <span>L3 · Raw Material BOM Build</span>
                    <span className="font-semibold text-indigo-700">
                      {Number(livePlan?.ladderSummary?.l3FreeRmBuildable ?? 0).toLocaleString()} {order.uom}
                    </span>
                  </div>
                  <div className="flex justify-between text-[var(--text-secondary)]">
                    <span>L5 · Supplier RFQ Shortfall</span>
                    <span className="font-semibold text-rose-700">
                      {Number(livePlan?.ladderSummary?.l5NetShortfall ?? totalShortageQty).toLocaleString()} {order.uom}
                    </span>
                  </div>
                  <div className="pt-1 border-t border-purple-200/60 text-[11px] text-[var(--text-muted)]">
                    Expected Arrival: {proposedDate} · Bharat Forge (96% OTIF)
                  </div>
                </div>
              </>
            ) : (
              <>
                <p className="text-[var(--text-secondary)] leading-relaxed">
                  Full requested quantity (<strong>{order.quantity.toLocaleString()} {order.uom}</strong>) is available in Finished Goods at <strong>{order.plant}</strong>.
                </p>
                <div className="p-3 rounded-xl border border-emerald-200 bg-emerald-50/50 space-y-1">
                  <div className="font-semibold text-emerald-900 flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                    Direct FG Allocation Ready
                  </div>
                  <div className="text-emerald-800">
                    Waiting for Inventory role verification. Once approved, Transportation Agent will calculate schedule.
                  </div>
                </div>
              </>
            )}
          </div>

          <Button
            size="sm"
            variant="primary"
            className="w-full justify-center"
            disabled={execStatus === 'Running'}
            onClick={() => void runFeasibilityAgent(order.id)}
          >
            <Send className="w-3.5 h-3.5 mr-1.5" />
            {invAlert ? 'Resend Inventory Approval Alert' : 'Send for Inventory Approval'}
          </Button>
        </Card>
      </div>

      {/* Multi-Plant Evaluation (Inventory Agent compares plants & picks best) */}
      {Array.isArray(livePlan?.plantOptions) && livePlan.plantOptions.length > 0 && (
        <div className="space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
              <Building2 className="w-4 h-4 text-purple-600" />
              Multi-Plant Plan Comparison (Inventory Agent)
            </h2>
            <span className="text-[11px] text-[var(--text-muted)]">
              Evaluated {livePlan.plantOptions.length} plants — selected optimal plan:{' '}
              <strong className="text-purple-700">{livePlan.plant}</strong>
            </span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3.5">
            {livePlan.plantOptions.map((po: any) => (
              <Card
                key={po.plantId}
                className={`p-3.5 rounded-2xl border text-xs flex flex-col justify-between gap-2.5 transition-all ${
                  po.isSelected
                    ? 'border-2 border-purple-500 bg-purple-50/40 ring-2 ring-purple-100'
                    : 'border-[var(--border-subtle)] bg-white'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="font-bold text-[var(--text-primary)]">{po.plantName}</div>
                    <div className="text-[11px] text-[var(--text-muted)]">
                      Est. Delivery: <strong>{po.proposedDate}</strong> ({po.transitDays}d transit)
                    </div>
                  </div>
                  <div className="flex flex-col items-end gap-1">
                    {po.isBest && <Badge variant="green">BEST PLAN</Badge>}
                    {po.isSelected && <Badge variant="blue">ACTIVE</Badge>}
                  </div>
                </div>
                <div className="grid grid-cols-3 gap-2 pt-1 border-t border-slate-100 text-center">
                  <div>
                    <div className="text-[10px] text-[var(--text-muted)]">FG Stock</div>
                    <div className="font-bold text-emerald-700">{po.fgAvailable}</div>
                  </div>
                  <div>
                    <div className="text-[10px] text-[var(--text-muted)]">RM Build</div>
                    <div className="font-bold text-indigo-700">{po.rmBuildable}</div>
                  </div>
                  <div>
                    <div className="text-[10px] text-[var(--text-muted)]">RFQ Short</div>
                    <div className={`font-bold ${po.netShortfall > 0 ? 'text-rose-600' : 'text-emerald-700'}`}>
                      {po.netShortfall}
                    </div>
                  </div>
                </div>
                {!po.isSelected && (
                  <Button
                    size="sm"
                    variant="secondary"
                    className="w-full justify-center"
                    disabled={execStatus === 'Running'}
                    onClick={() => void runFeasibilityAgent(order.id, po.plantId)}
                  >
                    Switch to {po.plantId} Plan
                  </Button>
                )}
              </Card>
            ))}
          </div>
        </div>
      )}

      {/* Approval Workflow (Full Width for Clean Card Alignment) */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
            <ClipboardList className="w-4 h-4 text-purple-600" />
            Approval Workflow
          </h2>
          <button
            type="button"
            onClick={() => setShowAgentDetails((v) => !v)}
            className="text-xs font-semibold text-purple-700 hover:underline cursor-pointer"
          >
            {showAgentDetails ? 'Hide Agent Execution Details' : 'View Agent Execution Details'}
          </button>
        </div>

        <div
          className={`grid grid-cols-1 sm:grid-cols-2 ${
            requiresProcurement && requiresProduction
              ? 'lg:grid-cols-3 xl:grid-cols-5'
              : requiresProcurement || requiresProduction
                ? 'lg:grid-cols-4'
                : 'lg:grid-cols-3'
          } gap-3.5 items-stretch`}
        >
            {/* Step 1: Inventory Manager Approval */}
            <Card className="p-3.5 rounded-2xl border border-[var(--border-subtle)] bg-white flex flex-col justify-between gap-3 text-xs relative">
              <div className="space-y-2">
                <div className="flex items-start gap-2.5">
                  <div className="w-8 h-8 rounded-lg bg-blue-50 text-blue-600 flex items-center justify-center shrink-0">
                    <Warehouse className="w-4 h-4" />
                  </div>
                  <div className="min-w-0">
                    <div className="font-bold text-[var(--text-primary)]">Inventory Manager</div>
                    <div className="text-[11px] text-[var(--text-muted)]">Check FG &amp; L1-L5 plan</div>
                  </div>
                </div>
                <Badge variant={invApproved ? 'green' : invRejected ? 'red' : 'orange'}>
                  {invAlert?.status ?? 'Pending'}
                </Badge>
                <div className="flex items-center gap-2 pt-1">
                  <div className="w-7 h-7 rounded-full bg-purple-100 text-purple-800 font-bold flex items-center justify-center text-[10px]">
                    PS
                  </div>
                  <div>
                    <div className="font-semibold text-[var(--text-primary)]">Priya Sharma</div>
                    <div className="text-[10px] text-[var(--text-muted)]">Inventory Manager</div>
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap gap-1.5">
                <Button
                  size="sm"
                  variant="primary"
                  className="flex-1 min-w-[84px] justify-center px-2"
                  disabled={invApproved}
                  onClick={() => void runFeasibilityAgent(order.id)}
                >
                  <Bell className="w-3 h-3 mr-1 shrink-0" />
                  <span className="truncate">{invApproved ? 'Approved' : 'Notify'}</span>
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  className="px-2.5 shrink-0"
                  onClick={() => setShowAgentDetails((v) => !v)}
                >
                  Details
                </Button>
              </div>
            </Card>

            {/* Conditional Step: Procurement (RFQ & Supplier) */}
            {requiresProcurement && (
              <Card className="p-3.5 rounded-2xl border border-[var(--border-subtle)] bg-white flex flex-col justify-between gap-3 text-xs">
                <div className="space-y-2">
                  <div className="flex items-start gap-2.5">
                    <div className="w-8 h-8 rounded-lg bg-amber-50 text-amber-600 flex items-center justify-center shrink-0">
                      <Package className="w-4 h-4" />
                    </div>
                    <div className="min-w-0">
                      <div className="font-bold text-[var(--text-primary)]">Procurement (RFQ)</div>
                      <div className="text-[11px] text-[var(--text-muted)]">Supplier &amp; RM ETA</div>
                    </div>
                  </div>
                  <Badge variant={procApproved ? 'green' : procRejected ? 'red' : procAlert ? 'orange' : 'neutral'}>
                    {procAlert?.status ?? (invApproved ? 'Calling RFQ...' : 'Waiting')}
                  </Badge>
                  <div className="flex items-center gap-2 pt-1">
                    <div className="w-7 h-7 rounded-full bg-amber-100 text-amber-800 font-bold flex items-center justify-center text-[10px]">
                      PR
                    </div>
                    <div>
                      <div className="font-semibold text-[var(--text-primary)]">Procurement Team</div>
                      <div className="text-[10px] text-[var(--text-muted)]">Buyer / Supplier Mgr</div>
                    </div>
                  </div>
                </div>
                <div className="px-3 py-1.5 rounded-lg bg-slate-100 text-center text-[11px] font-medium text-slate-600">
                  {procApproved
                    ? `Approved (${procAlert?.proposedDate || proposedDate})`
                    : procAlert
                      ? 'Awaiting Procurement'
                      : 'Awaiting Inventory'}
                </div>
              </Card>
            )}

            {/* Conditional Step: Production Planning */}
            {requiresProduction && (
              <Card className="p-3.5 rounded-2xl border border-[var(--border-subtle)] bg-white flex flex-col justify-between gap-3 text-xs">
                <div className="space-y-2">
                  <div className="flex items-start gap-2.5">
                    <div className="w-8 h-8 rounded-lg bg-purple-50 text-purple-600 flex items-center justify-center shrink-0">
                      <ClipboardList className="w-4 h-4" />
                    </div>
                    <div className="min-w-0">
                      <div className="font-bold text-[var(--text-primary)]">Production Planning</div>
                      <div className="text-[11px] text-[var(--text-muted)]">Work center feasibility</div>
                    </div>
                  </div>
                  <Badge variant={prodApproved ? 'green' : prodRejected ? 'red' : prodAlert ? 'orange' : 'neutral'}>
                    {prodAlert?.status ?? 'Waiting'}
                  </Badge>
                  <div className="flex items-center gap-2 pt-1">
                    <div className="w-7 h-7 rounded-full bg-purple-100 text-purple-800 font-bold flex items-center justify-center text-[10px]">
                      PP
                    </div>
                    <div>
                      <div className="font-semibold text-[var(--text-primary)]">Production Planner</div>
                      <div className="text-[10px] text-[var(--text-muted)]">Capacity &amp; Routing</div>
                    </div>
                  </div>
                </div>
                <div className="px-3 py-1.5 rounded-lg bg-slate-100 text-center text-[11px] font-medium text-slate-600">
                  {prodApproved
                    ? `Feasible (${prodAlert?.proposedDate || proposedDate})`
                    : prodAlert
                      ? 'Awaiting Production'
                      : requiresProcurement
                        ? 'Awaiting Procurement'
                        : 'Awaiting Inventory'}
                </div>
              </Card>
            )}

            {/* Step: Transportation Approval */}
            <Card className="p-3.5 rounded-2xl border border-[var(--border-subtle)] bg-white flex flex-col justify-between gap-3 text-xs">
              <div className="space-y-2">
                <div className="flex items-start gap-2.5">
                  <div className="w-8 h-8 rounded-lg bg-sky-50 text-sky-600 flex items-center justify-center shrink-0">
                    <Truck className="w-4 h-4" />
                  </div>
                  <div className="min-w-0">
                    <div className="font-bold text-[var(--text-primary)]">Transportation</div>
                    <div className="text-[11px] text-[var(--text-muted)]">Approve transport schedule</div>
                  </div>
                </div>
                <Badge variant={logApproved ? 'green' : logRejected ? 'red' : logAlert ? 'orange' : 'neutral'}>
                  {logAlert?.status ?? 'Waiting'}
                </Badge>
                <div className="flex items-center gap-2 pt-1">
                  <div className="w-7 h-7 rounded-full bg-sky-100 text-sky-800 font-bold flex items-center justify-center text-[10px]">
                    RM
                  </div>
                  <div>
                    <div className="font-semibold text-[var(--text-primary)]">Rohan Mehta</div>
                    <div className="text-[10px] text-[var(--text-muted)]">Logistics Manager</div>
                  </div>
                </div>
              </div>
              <div className="px-3 py-1.5 rounded-lg bg-slate-100 text-center text-[11px] font-medium text-slate-600">
                {logApproved
                  ? `Approved (${proposedDate})`
                  : logAlert
                    ? 'Awaiting Logistics'
                    : requiresProduction
                      ? 'Awaiting Production'
                      : 'Awaiting Inventory'}
              </div>
            </Card>

            {/* Final Step: Plant Head Approval */}
            <Card className="p-3.5 rounded-2xl border border-[var(--border-subtle)] bg-white flex flex-col justify-between gap-3 text-xs">
              <div className="space-y-2">
                <div className="flex items-start gap-2.5">
                  <div className="w-8 h-8 rounded-lg bg-indigo-50 text-indigo-600 flex items-center justify-center shrink-0">
                    <Building2 className="w-4 h-4" />
                  </div>
                  <div className="min-w-0">
                    <div className="font-bold text-[var(--text-primary)]">Plant Head</div>
                    <div className="text-[11px] text-[var(--text-muted)]">Final commitment</div>
                  </div>
                </div>
                <Badge variant={plantHeadApproved ? 'green' : plantHeadRejected ? 'red' : allDeptsApproved ? 'orange' : 'neutral'}>
                  {plantHeadApproved ? 'Approved' : plantHeadRejected ? 'Rejected' : allDeptsApproved ? 'Pending Review' : 'Waiting'}
                </Badge>
                <div className="flex items-center gap-2 pt-1">
                  <div className="w-7 h-7 rounded-full bg-indigo-100 text-indigo-800 font-bold flex items-center justify-center text-[10px]">
                    AV
                  </div>
                  <div>
                    <div className="font-semibold text-[var(--text-primary)]">Anita Verma</div>
                    <div className="text-[10px] text-[var(--text-muted)]">Plant Head</div>
                  </div>
                </div>
              </div>
              <div className="px-3 py-1.5 rounded-lg bg-slate-100 text-center text-[11px] font-medium text-slate-600">
                {plantHeadApproved
                  ? 'Commitment Approved'
                  : allDeptsApproved
                    ? 'Ready for Plant Head'
                    : 'Awaiting Logistics'}
              </div>
            </Card>
        </div>
      </div>

      {/* Order Summary Strip */}
      <Card className="p-4 rounded-2xl border border-[var(--border-subtle)] bg-white text-xs">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-2">
            <BarChart3 className="w-4 h-4 text-purple-600" />
            <span className="text-sm font-bold text-[var(--text-primary)]">Order Summary</span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 sm:gap-8 flex-1 max-w-3xl">
            <div>
              <div className="text-[11px] text-[var(--text-muted)]">Requested Date</div>
              <div className="font-bold text-[var(--text-primary)]">{order.requestedDate}</div>
            </div>
            <div>
              <div className="text-[11px] text-[var(--text-muted)]">Proposed Date</div>
              <div className="font-bold text-purple-700">{proposedDate}</div>
            </div>
            <div>
              <div className="text-[11px] text-[var(--text-muted)]">Risk Level</div>
              <Badge variant={riskLevel === 'High' || riskLevel === 'Critical' ? 'red' : riskLevel === 'Medium' ? 'orange' : 'green'}>
                {riskLevel}
              </Badge>
            </div>
            <div>
              <div className="text-[11px] text-[var(--text-muted)]">Feasibility</div>
              <div className="font-semibold text-purple-700 flex items-center gap-1">
                {execStatus === 'Running' ? (
                  <>
                    <Loader2 className="w-3.5 h-3.5 animate-spin" /> In Progress...
                  </>
                ) : (
                  livePlan?.status || 'Awaiting Approvals'
                )}
              </div>
            </div>
          </div>
        </div>
      </Card>

      {/* Expandable Agent Execution Pipeline Details */}
      {showAgentDetails && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {agents.map((a) => (
            <Card key={a.name} className="p-3.5 space-y-1.5 text-xs border border-[var(--border-subtle)]">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[var(--text-primary)]">{a.name}</span>
                <Badge variant={a.status === 'Completed' ? 'green' : a.status === 'Running' ? 'blue' : 'neutral'}>
                  {a.status}
                </Badge>
              </div>
              <div className="text-[var(--text-secondary)]">{a.summary}</div>
              <div className="text-[11px] text-[var(--text-muted)]">Confidence: {a.confidence}</div>
            </Card>
          ))}
        </div>
      )}

      {/* Info Footer */}
      <div className="px-4 py-2.5 rounded-xl border border-indigo-200/80 bg-indigo-50/70 text-xs text-indigo-900 flex items-center gap-2">
        <span className="w-4 h-4 rounded-full bg-indigo-600 text-white text-[10px] font-bold flex items-center justify-center shrink-0">
          i
        </span>
        <span>
          {isDirectFlow
            ? 'Once all items are available, the request is sent to Inventory for approval. After Inventory approval, Transportation is scheduled and sent for approval, and finally to Plant Head for commitment.'
            : 'Shortfall detected: Inventory Agent prepared a replenishment plan and routed department approvals. Once all departments and Plant Head approve, Convert to Sales Order and Document Generation unlock.'}
        </span>
      </div>

      {/* Document Generation (Unlocked only after final approval) */}
      {canGenerateSalesOrder ? (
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
      ) : (
        <Card className="p-4 border border-dashed border-[var(--border-subtle)] bg-slate-50/60 text-xs text-[var(--text-secondary)]">
          <div className="font-semibold text-[var(--text-primary)] mb-1">
            Sales Order Conversion &amp; Document Generation Locked
          </div>
          PO <span className="font-mono font-semibold">{order.poNumber}</span> stays in pre-order status until Inventory, Transportation/Logistics, and Plant Head approvals are completed.
        </Card>
      )}
    </div>
  );
};
