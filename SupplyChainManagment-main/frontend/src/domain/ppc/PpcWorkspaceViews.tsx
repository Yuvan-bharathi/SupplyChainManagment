import React, { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Bell,
  Bot,
  Calendar,
  CheckCircle2,
  ClipboardList,
  Clock,
  Cpu,
  Factory,
  Gauge,
  Inbox,
  Layers,
  Loader2,
  Package,
  Play,
  RefreshCw,
  Save,
  Search,
  Send,
  Sparkles,
  Wrench,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { ppcService } from './ppcService';

const KpiBox: React.FC<{ label: string; value: string | number; sub?: string; tone?: 'purple' | 'green' | 'orange' | 'red' }> = ({
  label,
  value,
  sub,
  tone = 'purple',
}) => {
  const accent =
    tone === 'green'
      ? 'text-emerald-700'
      : tone === 'orange'
        ? 'text-amber-700'
        : tone === 'red'
          ? 'text-rose-700'
          : 'text-purple-700';
  return (
    <Card className="p-3.5 rounded-2xl border border-[var(--border-subtle)] bg-white space-y-1">
      <div className="text-[11px] font-medium text-[var(--text-muted)]">{label}</div>
      <div className={`text-xl font-bold ${accent}`}>{value}</div>
      {sub && <div className="text-[11px] text-[var(--text-secondary)]">{sub}</div>}
    </Card>
  );
};

// ============================================================================
// PAGE 1 — PPC DASHBOARD
// ============================================================================
export const PpcDashboardView: React.FC = () => {
  const { currentPlant } = useAuth();
  const { navigate } = useRouter();
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setErr(null);
    try {
      const res = await ppcService.getDashboard(currentPlant || '');
      setData(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Failed to load PPC Dashboard.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, [currentPlant]);

  if (loading) return <GearLoader label="Loading PPC Control Center..." />;
  if (err) return <Card className="p-4 text-xs text-rose-700 bg-rose-50 border border-rose-200">{err}</Card>;

  const k = data?.kpis || {};
  const ov = data?.overview || {};

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Factory className="w-5 h-5 text-purple-600" />
          <div>
            <h1 className="text-xl font-bold text-[var(--text-primary)]">PPC Control Center</h1>
            <p className="text-xs text-[var(--text-muted)]">Production Planning &amp; Control — Plant {currentPlant || 'All'}</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" onClick={() => void load()}>
            <RefreshCw className="w-3.5 h-3.5 mr-1" /> Refresh
          </Button>
          <Button size="sm" variant="primary" onClick={() => navigate('/app/production/requirements')}>
            <Inbox className="w-3.5 h-3.5 mr-1" /> Requirements Inbox ({k.awaitingPlanning ?? 0})
          </Button>
        </div>
      </div>

      {/* 8 KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3.5">
        <KpiBox label="Total Production Orders" value={k.totalProductionOrders ?? 0} />
        <KpiBox label="Planned Production" value={k.plannedProduction ?? 0} />
        <KpiBox label="In Progress" value={k.inProgress ?? 0} tone="green" />
        <KpiBox label="Orders Awaiting Planning" value={k.awaitingPlanning ?? 0} tone="orange" />
        <KpiBox label="Material Shortages" value={k.materialShortages ?? 0} tone={k.materialShortages > 0 ? 'red' : 'green'} />
        <KpiBox label="Capacity Constraints" value={k.capacityConstraints ?? 0} tone={k.capacityConstraints > 0 ? 'orange' : 'green'} />
        <KpiBox label="Delayed Production Orders" value={k.delayedOrders ?? 0} tone={k.delayedOrders > 0 ? 'red' : 'green'} />
        <KpiBox label="Schedule Adherence" value={`${k.scheduleAdherencePct ?? 100}%`} tone="green" />
      </div>

      {/* A. Production Overview & C. Line Utilization */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-5 p-4 rounded-2xl border border-[var(--border-subtle)] bg-white space-y-3 text-xs">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Production Overview</h2>
          <div className="grid grid-cols-2 gap-3">
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-100">
              <div className="text-[var(--text-muted)]">Planned Quantity</div>
              <div className="text-base font-bold">{(ov.plannedQty ?? 0).toLocaleString()}</div>
            </div>
            <div className="p-3 rounded-xl bg-emerald-50/60 border border-emerald-100">
              <div className="text-emerald-700">Actual Quantity</div>
              <div className="text-base font-bold text-emerald-800">{(ov.actualQty ?? 0).toLocaleString()}</div>
            </div>
            <div className="p-3 rounded-xl bg-amber-50/60 border border-amber-100">
              <div className="text-amber-700">Remaining Quantity</div>
              <div className="text-base font-bold text-amber-800">{(ov.remainingQty ?? 0).toLocaleString()}</div>
            </div>
            <div className="p-3 rounded-xl bg-purple-50/60 border border-purple-100">
              <div className="text-purple-700">Completion %</div>
              <div className="text-base font-bold text-purple-800">{ov.completionPct ?? 0}%</div>
            </div>
          </div>
          <div className="w-full h-2.5 rounded-full bg-slate-100 overflow-hidden">
            <div className="h-full bg-purple-600" style={{ width: `${Math.min(100, ov.completionPct ?? 0)}%` }} />
          </div>
        </Card>

        <Card className="lg:col-span-7 p-4 rounded-2xl border border-[var(--border-subtle)] bg-white space-y-3 text-xs">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Production Line Utilization</h2>
          <div className="space-y-2">
            {(data?.utilization ?? []).map((u: any) => (
              <div key={u.workCenterId} className="space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-[var(--text-primary)]">
                    {u.line} <span className="text-[var(--text-muted)] font-normal">({u.plant})</span>
                  </span>
                  <span className="text-[var(--text-secondary)]">
                    {u.allocatedHours}h / {u.availableHours}h ({u.utilizationPct}%) · {u.remainingHours}h free
                  </span>
                </div>
                <div className="w-full h-2 rounded-full bg-slate-100 overflow-hidden">
                  <div
                    className={`h-full ${u.status === 'Maintenance' ? 'bg-amber-500' : u.utilizationPct >= 85 ? 'bg-rose-500' : 'bg-purple-600'}`}
                    style={{ width: `${u.utilizationPct}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {/* D. Critical Alerts & E. AI Agent Insights */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-7 p-4 rounded-2xl border border-[var(--border-subtle)] bg-white space-y-2.5 text-xs">
          <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-600" /> Critical Alerts
          </h2>
          {(data?.criticalAlerts ?? []).length === 0 ? (
            <div className="text-[var(--text-muted)] py-3">No critical production alerts detected.</div>
          ) : (
            <div className="space-y-2">
              {(data?.criticalAlerts ?? []).map((a: any, i: number) => (
                <div key={i} className="p-2.5 rounded-xl border border-slate-100 bg-slate-50/70 flex items-center justify-between gap-2">
                  <div>
                    <span className="font-semibold text-[var(--text-primary)]">{a.type}:</span> {a.message}
                  </div>
                  <Badge variant={a.severity === 'High' ? 'red' : 'orange'}>{a.severity}</Badge>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card className="lg:col-span-5 p-4 rounded-2xl border border-purple-200 bg-purple-50/40 space-y-2.5 text-xs">
          <h2 className="text-sm font-bold text-purple-900 flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-purple-600" /> AI Agent Insights
          </h2>
          <ul className="space-y-2 text-purple-900 list-disc pl-4">
            {(data?.aiInsights ?? []).map((ins: string, i: number) => (
              <li key={i}>{ins}</li>
            ))}
          </ul>
          <Button size="sm" variant="primary" onClick={() => navigate('/app/production/planning')}>
            Open Planning Workspace
          </Button>
        </Card>
      </div>
    </div>
  );
};

// ============================================================================
// PAGE 2 — PRODUCTION REQUIREMENTS INBOX
// ============================================================================
export const PpcRequirementsView: React.FC = () => {
  const { currentPlant } = useAuth();
  const { navigate } = useRouter();
  const [items, setItems] = useState<any[]>([]);
  const [q, setQ] = useState('');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const res = await ppcService.getRequirements(currentPlant || '', q, statusFilter);
      setItems(res.items ?? []);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, [currentPlant, statusFilter]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Inbox className="w-5 h-5 text-purple-600" />
          <div>
            <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Requirements Inbox</h1>
            <p className="text-xs text-[var(--text-muted)]">Shortage &amp; build requirements routed from Order Feasibility</p>
          </div>
        </div>
        <Button size="sm" variant="secondary" onClick={() => void load()}>
          <RefreshCw className="w-3.5 h-3.5 mr-1" /> Refresh
        </Button>
      </div>

      <Card className="p-4 rounded-2xl border border-[var(--border-subtle)] bg-white space-y-3 text-xs">
        <div className="flex flex-wrap gap-2">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" />
            <input
              className="w-full pl-8 pr-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
              placeholder="Search requirement ID, PO #, customer, or SKU..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void load()}
            />
          </div>
          <select
            className="px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="ALL">All Statuses</option>
            <option value="READY_FOR_PLANNING">Ready for Planning</option>
            <option value="IN_PLANNING">In Planning</option>
            <option value="SUBMITTED">Submitted</option>
            <option value="AWAITING_UPSTREAM_APPROVAL">Awaiting Upstream</option>
          </select>
          <Button size="sm" variant="secondary" onClick={() => void load()}>Search</Button>
        </div>

        {loading ? (
          <GearLoader compact label="Loading production requirements..." />
        ) : items.length === 0 ? (
          <div className="py-6 text-center text-[var(--text-muted)]">
            No production requirements in queue yet. Requirements appear here when Feasibility detects an FG shortage or build requirement.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 text-[var(--text-muted)]">
                  <th className="py-2 pr-3">Req ID</th>
                  <th className="py-2 pr-3">Order / PO</th>
                  <th className="py-2 pr-3">Customer</th>
                  <th className="py-2 pr-3">Product / SKU</th>
                  <th className="py-2 pr-3">FG Avail</th>
                  <th className="py-2 pr-3">Prod Qty</th>
                  <th className="py-2 pr-3">Req Date</th>
                  <th className="py-2 pr-3">Plant</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {items.map((r) => (
                  <tr key={r.requirementId} className="hover:bg-slate-50/70">
                    <td className="py-2.5 pr-3 font-mono font-semibold text-purple-700">{r.requirementId}</td>
                    <td className="py-2.5 pr-3 font-mono">{r.poNumber}</td>
                    <td className="py-2.5 pr-3">{r.customerName}</td>
                    <td className="py-2.5 pr-3">
                      <div className="font-medium">{r.sku}</div>
                      <div className="text-[11px] text-[var(--text-muted)] truncate max-w-[180px]">{r.product}</div>
                    </td>
                    <td className="py-2.5 pr-3">{r.fgAvailable} {r.uom}</td>
                    <td className="py-2.5 pr-3 font-bold text-purple-700">{r.requiredProductionQty} {r.uom}</td>
                    <td className="py-2.5 pr-3">{r.requiredCompletionDate}</td>
                    <td className="py-2.5 pr-3">{r.plant}</td>
                    <td className="py-2.5 pr-3">
                      <Badge variant={r.status === 'SUBMITTED' || r.status === 'APPROVED' ? 'green' : r.materialDependent ? 'orange' : 'blue'}>
                        {r.status}
                      </Badge>
                    </td>
                    <td className="py-2.5 text-right whitespace-nowrap">
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={busyId === r.requirementId}
                        onClick={async () => {
                          setBusyId(r.requirementId);
                          try {
                            await ppcService.acceptRequirement(r.requirementId);
                            sessionStorage.setItem('m360_ppc_req_id', r.requirementId);
                            navigate('/app/production/planning');
                          } finally {
                            setBusyId(null);
                          }
                        }}
                      >
                        Plan Production
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
};

// ============================================================================
// PAGE 3 — PRODUCTION PLANNING WORKSPACE
// ============================================================================
export const PpcPlanningWorkspaceView: React.FC = () => {
  const { currentPlant } = useAuth();
  const { navigate } = useRouter();
  const [reqs, setReqs] = useState<any[]>([]);
  const [reqId, setReqId] = useState('');
  const [capacity, setCapacity] = useState<any[]>([]);
  const [readiness, setReadiness] = useState<any[]>([]);
  const [execResult, setExecResult] = useState<any>(null);
  const [runningAgent, setRunningAgent] = useState(false);
  const [saving, setSaving] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);

  const [formLine, setFormLine] = useState('ASM-01 Assembly Line');
  const [formWc, setFormWc] = useState('WC-P01-ASM01');
  const [formMachine, setFormMachine] = useState('CNC-M101');
  const [formStart, setFormStart] = useState('2026-12-18');
  const [formEnd, setFormEnd] = useState('2026-12-20');
  const [formQty, setFormQty] = useState(100);
  const [formHours, setFormHours] = useState(8);

  useEffect(() => {
    const init = async () => {
      const [reqRes, capRes, matRes] = await Promise.all([
        ppcService.getRequirements(currentPlant || ''),
        ppcService.getCapacity(currentPlant || ''),
        ppcService.getMaterialReadiness(currentPlant || ''),
      ]);
      const list = reqRes.items ?? [];
      setReqs(list);
      setCapacity(capRes.items ?? []);
      setReadiness(matRes.items ?? []);
      const pending = sessionStorage.getItem('m360_ppc_req_id');
      if (pending) sessionStorage.removeItem('m360_ppc_req_id');
      const target = list.find((r) => r.requirementId === pending) ?? list[0];
      if (target) {
        setReqId(target.requirementId);
        setFormQty(target.requiredProductionQty || 100);
      }
    };
    void init();
  }, [currentPlant]);

  const activeReq = reqs.find((r) => r.requirementId === reqId) ?? reqs[0];

  const handleRunAgent = async () => {
    if (!activeReq) return;
    setRunningAgent(true);
    setBanner(null);
    try {
      const res = await ppcService.runPlanningAgent(activeReq.requirementId, activeReq.plant);
      setExecResult(res.execution);
      const rec = res.execution?.recommendations;
      if (rec) {
        setFormLine(rec.recommendedLine);
        setFormWc(rec.workCenterId);
        setFormMachine(rec.machine);
        setFormStart(rec.proposedStartDate);
        setFormEnd(rec.proposedCompletionDate);
        setFormQty(rec.plannedQty);
        setFormHours(rec.requiredHours);
      }
      setBanner(`Production Planning Agent completed (${res.execution?.executionId}) — recommended ${rec?.recommendedLine}.`);
    } catch (e) {
      setBanner(e instanceof Error ? e.message : 'Agent execution failed.');
    } finally {
      setRunningAgent(false);
    }
  };

  const payload = () => ({
    orderId: activeReq?.orderId || '',
    requirementId: activeReq?.requirementId || '',
    plant: activeReq?.plant || currentPlant || 'P01',
    line: formLine,
    workCenterId: formWc,
    machine: formMachine,
    startDate: formStart,
    completionDate: formEnd,
    plannedQty: Number(formQty) || 0,
    requiredHours: Number(formHours) || 8,
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Bot className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Planning Workspace</h1>
          {reqs.length > 0 && (
            <select
              className="px-2.5 py-1 text-xs rounded-lg border border-[var(--border-subtle)] bg-white font-mono"
              value={reqId}
              onChange={(e) => {
                setReqId(e.target.value);
                const next = reqs.find((r) => r.requirementId === e.target.value);
                if (next) setFormQty(next.requiredProductionQty || 100);
                setExecResult(null);
              }}
            >
              {reqs.map((r) => (
                <option key={r.requirementId} value={r.requirementId}>
                  {r.poNumber} ({r.requirementId})
                </option>
              ))}
            </select>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="primary" disabled={!activeReq || runningAgent} onClick={() => void handleRunAgent()}>
            {runningAgent ? <Loader2 className="w-3.5 h-3.5 mr-1 animate-spin" /> : <Play className="w-3.5 h-3.5 mr-1" />}
            Run Production Planning Agent
          </Button>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/production/schedule')}>
            View Schedule Board
          </Button>
        </div>
      </div>

      {banner && <Card className="p-3 border border-purple-200 bg-purple-50/70 text-xs text-purple-900">{banner}</Card>}

      {!activeReq ? (
        <Card className="p-6 text-center text-xs text-[var(--text-muted)]">
          No production requirement selected. Check the Production Requirements Inbox.
        </Card>
      ) : (
        <>
          {/* Section A: Order Requirement */}
          <Card className="p-4 grid grid-cols-2 md:grid-cols-6 gap-3 text-xs rounded-2xl bg-white">
            <div><div className="text-[var(--text-muted)]">Order / PO</div><div className="font-mono font-bold text-purple-700">{activeReq.poNumber}</div></div>
            <div><div className="text-[var(--text-muted)]">Customer</div><div className="font-semibold">{activeReq.customerName}</div></div>
            <div><div className="text-[var(--text-muted)]">Product / SKU</div><div className="font-semibold">{activeReq.sku}</div></div>
            <div><div className="text-[var(--text-muted)]">FG Available</div><div className="font-semibold text-emerald-700">{activeReq.fgAvailable} {activeReq.uom}</div></div>
            <div><div className="text-[var(--text-muted)]">Required Prod Qty</div><div className="font-bold text-purple-700">{activeReq.requiredProductionQty} {activeReq.uom}</div></div>
            <div><div className="text-[var(--text-muted)]">Req Completion</div><div className="font-semibold">{activeReq.requiredCompletionDate}</div></div>
          </Card>

          {/* Section B & C: Capacity + Material Readiness */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card className="p-4 rounded-2xl bg-white space-y-2 text-xs">
              <h2 className="text-sm font-bold text-[var(--text-primary)]">Production Capacity Check (Plant {activeReq.plant})</h2>
              <div className="space-y-1.5">
                {capacity.filter((c) => c.plant === activeReq.plant || !activeReq.plant).map((c) => (
                  <div key={c.workCenterId} className="flex items-center justify-between p-2 rounded-lg border border-slate-100">
                    <div>
                      <div className="font-semibold">{c.line} ({c.machine})</div>
                      <div className="text-[11px] text-[var(--text-muted)]">{c.shift}</div>
                    </div>
                    <div className="text-right">
                      <Badge variant={c.status === 'Available' ? 'green' : 'orange'}>{c.status}</Badge>
                      <div className="text-[11px] mt-0.5">{c.remainingHours}h free / {c.availableHours}h</div>
                    </div>
                  </div>
                ))}
              </div>
            </Card>

            <Card className="p-4 rounded-2xl bg-white space-y-2 text-xs">
              <h2 className="text-sm font-bold text-[var(--text-primary)]">Material Readiness</h2>
              {readiness.filter((m) => m.orderId === activeReq.orderId).map((m) => (
                <div key={m.productionOrderId} className="p-3 rounded-xl border border-slate-100 space-y-1">
                  <div className="flex justify-between font-semibold">
                    <span>{m.component} — {m.product}</span>
                    <Badge variant={m.shortageQty > 0 ? 'orange' : 'green'}>{m.status}</Badge>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    Required: {m.requiredQty} · Available RM: {m.availableQty} · Shortage: {m.shortageQty} · Supplier: {m.supplier} (ETA {m.expectedArrival})
                  </div>
                </div>
              ))}
            </Card>
          </div>

          {/* Section D & E: Agent Execution & Editable Plan */}
          <Card className="p-4 rounded-2xl bg-white space-y-4 text-xs">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-[var(--text-primary)]">Production Plan Recommendation</h2>
              {execResult && <Badge variant="green">Agent Confidence: {execResult.confidence}</Badge>}
            </div>

            {execResult && (
              <div className="p-3 rounded-xl bg-purple-50/50 border border-purple-200 space-y-1">
                <div className="font-semibold text-purple-900">Agent Findings ({execResult.executionId}):</div>
                {(execResult.findings ?? []).map((f: string, idx: number) => (
                  <div key={idx} className="text-purple-800">• {f}</div>
                ))}
                {(execResult.risks ?? []).map((rk: string, idx: number) => (
                  <div key={idx} className="text-amber-800 font-medium">⚠ {rk}</div>
                ))}
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <div>
                <label className="block text-[var(--text-muted)] mb-1">Production Line</label>
                <select
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                  value={formLine}
                  onChange={(e) => {
                    setFormLine(e.target.value);
                    const match = capacity.find((c) => c.line === e.target.value);
                    if (match) {
                      setFormWc(match.workCenterId);
                      setFormMachine(match.machine);
                    }
                  }}
                >
                  {capacity.map((c) => (
                    <option key={c.workCenterId} value={c.line}>{c.line} ({c.plant})</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[var(--text-muted)] mb-1">Machine / Work Center</label>
                <input className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)] bg-slate-50" value={`${formMachine} (${formWc})`} readOnly />
              </div>
              <div>
                <label className="block text-[var(--text-muted)] mb-1">Planned Quantity</label>
                <input type="number" className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]" value={formQty} onChange={(e) => setFormQty(Number(e.target.value))} />
              </div>
              <div>
                <label className="block text-[var(--text-muted)] mb-1">Proposed Start Date</label>
                <input type="date" className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]" value={formStart} onChange={(e) => setFormStart(e.target.value)} />
              </div>
              <div>
                <label className="block text-[var(--text-muted)] mb-1">Proposed Completion Date</label>
                <input type="date" className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]" value={formEnd} onChange={(e) => setFormEnd(e.target.value)} />
              </div>
              <div>
                <label className="block text-[var(--text-muted)] mb-1">Required Machine Hours</label>
                <input type="number" className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]" value={formHours} onChange={(e) => setFormHours(Number(e.target.value))} />
              </div>
            </div>

            <div className="flex flex-wrap gap-2 pt-2 border-t border-slate-100">
              <Button
                size="sm"
                variant="secondary"
                disabled={saving}
                onClick={async () => {
                  setSaving(true);
                  try {
                    await ppcService.saveDraftPlan(payload());
                    setBanner('Draft production plan saved (not yet submitted/released).');
                  } finally {
                    setSaving(false);
                  }
                }}
              >
                <Save className="w-3.5 h-3.5 mr-1" /> Save Draft Plan
              </Button>
              <Button size="sm" variant="secondary" disabled={runningAgent} onClick={() => void handleRunAgent()}>
                <RefreshCw className="w-3.5 h-3.5 mr-1" /> Recalculate Plan
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={saving}
                onClick={async () => {
                  setSaving(true);
                  try {
                    const res = await ppcService.submitPlan(payload());
                    setBanner(
                      `Submitted Plan & created Production Order ${res.productionOrder?.productionOrderId}. Routed to Transportation & Logistics approval.`,
                    );
                  } finally {
                    setSaving(false);
                  }
                }}
              >
                <Send className="w-3.5 h-3.5 mr-1" /> Submit Production Plan
              </Button>
            </div>
          </Card>
        </>
      )}
    </div>
  );
};

// ============================================================================
// PAGE 4 — PRODUCTION SCHEDULE / PLANNING BOARD
// ============================================================================
export const PpcScheduleBoardView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [items, setItems] = useState<any[]>([]);
  const [wcs, setWcs] = useState<any[]>([]);
  const [lineFilter, setLineFilter] = useState('ALL');
  const [priorityFilter, setPriorityFilter] = useState('ALL');
  const [rescheduleTarget, setRescheduleTarget] = useState<any | null>(null);
  const [newStart, setNewStart] = useState('');
  const [newEnd, setNewEnd] = useState('');
  const [msg, setMsg] = useState<string | null>(null);

  const load = async () => {
    const res = await ppcService.getSchedule(currentPlant || '', lineFilter, priorityFilter);
    setItems(res.items ?? []);
    setWcs(res.workCenters ?? []);
  };

  useEffect(() => {
    void load();
  }, [currentPlant, lineFilter, priorityFilter]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Calendar className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Schedule Board</h1>
        </div>
        <div className="flex flex-wrap gap-2 text-xs">
          <select className="px-3 py-1.5 rounded-lg border border-[var(--border-subtle)] bg-white" value={lineFilter} onChange={(e) => setLineFilter(e.target.value)}>
            <option value="ALL">All Lines</option>
            {wcs.map((w) => <option key={w.workCenterId} value={w.line}>{w.line}</option>)}
          </select>
          <select className="px-3 py-1.5 rounded-lg border border-[var(--border-subtle)] bg-white" value={priorityFilter} onChange={(e) => setPriorityFilter(e.target.value)}>
            <option value="ALL">All Priorities</option>
            <option value="High">High</option>
            <option value="Normal">Normal</option>
          </select>
        </div>
      </div>

      {msg && <Card className="p-3 border border-purple-200 bg-purple-50 text-xs text-purple-900">{msg}</Card>}

      {/* Gantt-Style Timeline by Line */}
      <Card className="p-4 rounded-2xl bg-white space-y-3 text-xs">
        <h2 className="text-sm font-bold text-[var(--text-primary)]">Work Center Gantt Timeline</h2>
        {items.length === 0 ? (
          <div className="py-6 text-center text-[var(--text-muted)]">No scheduled tasks yet. Submit a plan in Planning Workspace to populate the board.</div>
        ) : (
          <div className="space-y-3">
            {items.map((s) => (
              <div key={s.scheduleId} className="p-3 rounded-xl border border-slate-200 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-semibold">
                    <span className="font-mono text-purple-700">{s.productionOrderId}</span> · {s.sku} ({s.plannedQty} units) — {s.line} ({s.machine})
                  </div>
                  <div className="flex items-center gap-2">
                    {s.hasConflict && <Badge variant="red">Schedule Conflict</Badge>}
                    <Badge variant="blue">{s.status}</Badge>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        setRescheduleTarget(s);
                        setNewStart(s.startDate);
                        setNewEnd(s.endDate);
                      }}
                    >
                      Reschedule
                    </Button>
                  </div>
                </div>
                <div className="w-full h-5 rounded-lg bg-slate-100 relative overflow-hidden flex items-center px-2">
                  <div className="h-3.5 rounded bg-gradient-to-r from-purple-600 to-indigo-500 text-[10px] text-white px-2 flex items-center" style={{ width: '65%' }}>
                    {s.startDate} → {s.endDate} ({s.hours}h)
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      {rescheduleTarget && (
        <Card className="p-4 rounded-2xl border border-purple-300 bg-purple-50/40 space-y-3 text-xs">
          <div className="font-bold text-purple-900">Reschedule {rescheduleTarget.productionOrderId}</div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <input type="date" className="px-3 py-1.5 rounded border bg-white" value={newStart} onChange={(e) => setNewStart(e.target.value)} />
            <input type="date" className="px-3 py-1.5 rounded border bg-white" value={newEnd} onChange={(e) => setNewEnd(e.target.value)} />
            <div className="flex gap-2">
              <Button
                size="sm"
                variant="primary"
                onClick={async () => {
                  const res = await ppcService.rescheduleTask({ scheduleId: rescheduleTarget.scheduleId, newStartDate: newStart, newEndDate: newEnd });
                  setMsg(res.conflicts?.length ? `Rescheduled with overlap warning: ${res.conflicts.join(', ')}` : `Rescheduled ${rescheduleTarget.productionOrderId} cleanly.`);
                  setRescheduleTarget(null);
                  await load();
                }}
              >
                Save Schedule
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setRescheduleTarget(null)}>Cancel</Button>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
};

// ============================================================================
// PAGE 5 — PRODUCTION CAPACITY MANAGEMENT
// ============================================================================
export const PpcCapacityView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [data, setData] = useState<{ kpis: any; items: any[] }>({ kpis: {}, items: [] });

  useEffect(() => {
    void ppcService.getCapacity(currentPlant || '').then(setData);
  }, [currentPlant]);

  const k = data.kpis || {};
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        <Gauge className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Capacity Management</h1>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
        <KpiBox label="Total Lines" value={k.totalLines ?? 0} />
        <KpiBox label="Available Lines" value={k.availableLines ?? 0} tone="green" />
        <KpiBox label="Active Lines" value={k.activeLines ?? 0} />
        <KpiBox label="Under Maintenance" value={k.maintenanceMachines ?? 0} tone="orange" />
        <KpiBox label="Total Capacity (h)" value={k.totalAvailableHours ?? 0} />
        <KpiBox label="Allocated (h)" value={k.allocatedHours ?? 0} />
      </div>

      <Card className="p-4 rounded-2xl bg-white text-xs overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-200 text-[var(--text-muted)]">
              <th className="py-2 pr-3">Production Line</th>
              <th className="py-2 pr-3">Work Center</th>
              <th className="py-2 pr-3">Machine</th>
              <th className="py-2 pr-3">Shift</th>
              <th className="py-2 pr-3">Available (h)</th>
              <th className="py-2 pr-3">Allocated (h)</th>
              <th className="py-2 pr-3">Remaining (h)</th>
              <th className="py-2 pr-3">Utilization</th>
              <th className="py-2">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(data.items ?? []).map((w) => (
              <tr key={w.workCenterId}>
                <td className="py-2.5 pr-3 font-semibold">{w.line}</td>
                <td className="py-2.5 pr-3 font-mono">{w.workCenterId}</td>
                <td className="py-2.5 pr-3">{w.machine}</td>
                <td className="py-2.5 pr-3">{w.shift}</td>
                <td className="py-2.5 pr-3">{w.availableHours}</td>
                <td className="py-2.5 pr-3">{w.allocatedHours}</td>
                <td className="py-2.5 pr-3 font-semibold text-emerald-700">{w.remainingHours}</td>
                <td className="py-2.5 pr-3">{w.utilizationPct}%</td>
                <td className="py-2.5"><Badge variant={w.status === 'Available' ? 'green' : 'orange'}>{w.status}</Badge></td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

// ============================================================================
// PAGE 6 — MATERIAL READINESS & COORDINATION
// ============================================================================
export const PpcMaterialReadinessView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [items, setItems] = useState<any[]>([]);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    void ppcService.getMaterialReadiness(currentPlant || '').then((r) => setItems(r.items ?? []));
  }, [currentPlant]);

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        <Package className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Material Readiness &amp; Coordination</h1>
      </div>
      {msg && <Card className="p-3 border border-purple-200 bg-purple-50 text-xs text-purple-900">{msg}</Card>}
      <Card className="p-4 rounded-2xl bg-white text-xs overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-200 text-[var(--text-muted)]">
              <th className="py-2 pr-3">Requirement / PO</th>
              <th className="py-2 pr-3">Component</th>
              <th className="py-2 pr-3">Required</th>
              <th className="py-2 pr-3">Available</th>
              <th className="py-2 pr-3">Shortage</th>
              <th className="py-2 pr-3">Expected Arrival</th>
              <th className="py-2 pr-3">Supplier</th>
              <th className="py-2 pr-3">Status</th>
              <th className="py-2 text-right">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {items.map((m) => (
              <tr key={m.productionOrderId}>
                <td className="py-2.5 pr-3 font-mono font-semibold text-purple-700">{m.poNumber}</td>
                <td className="py-2.5 pr-3">{m.component} — {m.product}</td>
                <td className="py-2.5 pr-3">{m.requiredQty}</td>
                <td className="py-2.5 pr-3 text-emerald-700 font-semibold">{m.availableQty}</td>
                <td className="py-2.5 pr-3 text-rose-600 font-semibold">{m.shortageQty}</td>
                <td className="py-2.5 pr-3">{m.expectedArrival}</td>
                <td className="py-2.5 pr-3">{m.supplier}</td>
                <td className="py-2.5 pr-3"><Badge variant={m.shortageQty > 0 ? 'orange' : 'green'}>{m.status}</Badge></td>
                <td className="py-2.5 text-right">
                  {m.shortageQty > 0 && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={async () => {
                        await ppcService.requestReplenishment(m.orderId);
                        setMsg(`Replenishment coordination alert sent for ${m.poNumber}.`);
                      }}
                    >
                      Request Replenishment
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

// ============================================================================
// PAGE 7 — PRODUCTION ORDERS
// ============================================================================
export const PpcOrdersView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [items, setItems] = useState<any[]>([]);

  useEffect(() => {
    void ppcService.getOrders(currentPlant || '').then((r) => setItems(r.items ?? []));
  }, [currentPlant]);

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        <ClipboardList className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Orders</h1>
      </div>
      <Card className="p-4 rounded-2xl bg-white text-xs overflow-x-auto">
        {items.length === 0 ? (
          <div className="py-6 text-center text-[var(--text-muted)]">No production orders yet. Submit a plan in the Planning Workspace to create a production order.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[var(--text-muted)]">
                <th className="py-2 pr-3">Prod Order ID</th>
                <th className="py-2 pr-3">Customer Order</th>
                <th className="py-2 pr-3">Product / SKU</th>
                <th className="py-2 pr-3">Planned Qty</th>
                <th className="py-2 pr-3">Line</th>
                <th className="py-2 pr-3">Planned Start</th>
                <th className="py-2 pr-3">Planned End</th>
                <th className="py-2 pr-3">Priority</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((o) => (
                <tr key={o.productionOrderId}>
                  <td className="py-2.5 pr-3 font-mono font-semibold text-purple-700">{o.productionOrderId}</td>
                  <td className="py-2.5 pr-3 font-mono">{o.poNumber || o.customerOrderId}</td>
                  <td className="py-2.5 pr-3">{o.sku}</td>
                  <td className="py-2.5 pr-3 font-semibold">{o.plannedQty}</td>
                  <td className="py-2.5 pr-3">{o.line}</td>
                  <td className="py-2.5 pr-3">{o.plannedStart}</td>
                  <td className="py-2.5 pr-3">{o.plannedCompletion}</td>
                  <td className="py-2.5 pr-3">{o.priority}</td>
                  <td className="py-2.5"><Badge variant="blue">{o.status}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
};

// ============================================================================
// PAGE 8 — PRODUCTION MONITORING
// ============================================================================
export const PpcMonitoringView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [data, setData] = useState<{ kpis: any; items: any[] }>({ kpis: {}, items: [] });

  useEffect(() => {
    void ppcService.getMonitoring(currentPlant || '').then(setData);
  }, [currentPlant]);

  const k = data.kpis || {};
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        <Activity className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Monitoring (Planned vs Actual)</h1>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <KpiBox label="Planned Qty" value={k.plannedQty ?? 0} />
        <KpiBox label="Actual Qty" value={k.actualQty ?? 0} tone="green" />
        <KpiBox label="Remaining Qty" value={k.remainingQty ?? 0} tone="orange" />
        <KpiBox label="Efficiency" value={`${k.efficiencyPct ?? 0}%`} />
        <KpiBox label="Delayed Orders" value={k.delayedOrders ?? 0} tone={k.delayedOrders > 0 ? 'red' : 'green'} />
      </div>

      <Card className="p-4 rounded-2xl bg-white text-xs overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-200 text-[var(--text-muted)]">
              <th className="py-2 pr-3">Prod Order</th>
              <th className="py-2 pr-3">SKU</th>
              <th className="py-2 pr-3">Line</th>
              <th className="py-2 pr-3">Planned</th>
              <th className="py-2 pr-3">Actual</th>
              <th className="py-2 pr-3">Remaining</th>
              <th className="py-2">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(data.items ?? []).map((o) => (
              <tr key={o.productionOrderId}>
                <td className="py-2.5 pr-3 font-mono font-semibold text-purple-700">{o.productionOrderId}</td>
                <td className="py-2.5 pr-3">{o.sku}</td>
                <td className="py-2.5 pr-3">{o.line}</td>
                <td className="py-2.5 pr-3">{o.plannedQty}</td>
                <td className="py-2.5 pr-3 text-emerald-700 font-semibold">{o.actualQty}</td>
                <td className="py-2.5 pr-3">{o.remainingQty}</td>
                <td className="py-2.5"><Badge variant="blue">{o.status}</Badge></td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

// ============================================================================
// PAGE 9 — EXCEPTIONS & RESCHEDULING
// ============================================================================
export const PpcExceptionsView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [items, setItems] = useState<any[]>([]);
  const [reschedProposal, setReschedProposal] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const load = async () => {
    const r = await ppcService.getExceptions(currentPlant || '');
    setItems(r.items ?? []);
  };

  useEffect(() => {
    void load();
  }, [currentPlant]);

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        <Wrench className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Rescheduling &amp; Exceptions</h1>
      </div>

      {msg && <Card className="p-3 border border-purple-200 bg-purple-50 text-xs text-purple-900">{msg}</Card>}

      <Card className="p-4 rounded-2xl bg-white text-xs overflow-x-auto">
        {items.length === 0 ? (
          <div className="py-6 text-center text-[var(--text-muted)]">No open production exceptions.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[var(--text-muted)]">
                <th className="py-2 pr-3">Exception ID</th>
                <th className="py-2 pr-3">Order</th>
                <th className="py-2 pr-3">Line</th>
                <th className="py-2 pr-3">Type</th>
                <th className="py-2 pr-3">Severity</th>
                <th className="py-2 pr-3">Impact</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 text-right">Rescheduling Agent</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((e) => (
                <tr key={e.exceptionId}>
                  <td className="py-2.5 pr-3 font-mono font-semibold text-purple-700">{e.exceptionId}</td>
                  <td className="py-2.5 pr-3 font-mono">{e.productionOrderId}</td>
                  <td className="py-2.5 pr-3">{e.affectedLine}</td>
                  <td className="py-2.5 pr-3">{e.exceptionType}</td>
                  <td className="py-2.5 pr-3"><Badge variant={e.severity === 'High' ? 'red' : 'orange'}>{e.severity}</Badge></td>
                  <td className="py-2.5 pr-3">{e.deliveryImpact}</td>
                  <td className="py-2.5 pr-3">{e.status}</td>
                  <td className="py-2.5 text-right whitespace-nowrap space-x-1.5">
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={async () => {
                        const res = await ppcService.runReschedulingAgent(e.productionOrderId);
                        setReschedProposal({ ...res, exceptionId: e.exceptionId });
                      }}
                    >
                      Run Rescheduling Agent
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {reschedProposal && (
        <Card className="p-4 rounded-2xl border border-purple-300 bg-purple-50/40 space-y-2 text-xs">
          <div className="font-bold text-purple-900">Rescheduling Agent Proposal ({reschedProposal.executionId})</div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="p-3 rounded-xl bg-white border">
              <div className="font-semibold">Original Schedule</div>
              <div>Line: {reschedProposal.originalSchedule?.line} · Completion: {reschedProposal.originalSchedule?.completion}</div>
            </div>
            <div className="p-3 rounded-xl bg-white border border-purple-300">
              <div className="font-semibold text-purple-800">Proposed Schedule</div>
              <div>Line: {reschedProposal.proposedSchedule?.line} · Completion: {reschedProposal.proposedSchedule?.completion}</div>
              <div className="text-[11px] text-amber-700 mt-0.5">{reschedProposal.proposedSchedule?.impact}</div>
            </div>
          </div>
          <Button
            size="sm"
            variant="primary"
            onClick={async () => {
              await ppcService.submitScheduleChange(reschedProposal.exceptionId);
              setMsg(`Schedule change submitted for Plant Head approval (${reschedProposal.exceptionId}).`);
              setReschedProposal(null);
              await load();
            }}
          >
            Submit Change for Plant Head Approval
          </Button>
        </Card>
      )}
    </div>
  );
};

// ============================================================================
// PAGE 10 — PRODUCTION REPORTS & ANALYTICS
// ============================================================================
export const PpcReportsView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [data, setData] = useState<any>(null);

  useEffect(() => {
    void ppcService.getReports(currentPlant || '').then(setData);
  }, [currentPlant]);

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        <BarChart3 className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Reports &amp; Analytics</h1>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
        <Card className="p-4 rounded-2xl bg-white space-y-2">
          <h2 className="text-sm font-bold">Line Utilization Report</h2>
          {(data?.lineUtilization ?? []).map((l: any) => (
            <div key={l.line} className="flex items-center justify-between py-1.5 border-b border-slate-100">
              <span className="font-medium">{l.line}</span>
              <span className="font-semibold text-purple-700">{l.utilizationPct}% ({l.remainingHours}h free)</span>
            </div>
          ))}
        </Card>
        <Card className="p-4 rounded-2xl bg-white space-y-2">
          <h2 className="text-sm font-bold">Plan vs Actual &amp; Shortage Summary</h2>
          <div>Total Production Orders: <strong>{data?.totalOrders ?? 0}</strong></div>
          <div>Material Shortage Impacted Orders: <strong>{data?.shortageImpactCount ?? 0}</strong></div>
          {(data?.planVsActual ?? []).map((p: any) => (
            <div key={p.order} className="flex justify-between py-1 border-b border-slate-100">
              <span className="font-mono">{p.order}</span>
              <span>Planned: {p.planned} · Actual: {p.actual}</span>
            </div>
          ))}
        </Card>
      </div>
    </div>
  );
};

// ============================================================================
// PAGE 11 — PPC NOTIFICATIONS & APPROVALS
// ============================================================================
export const PpcNotificationsView: React.FC = () => {
  const [items, setItems] = useState<any[]>([]);

  const load = async () => {
    const r = await ppcService.getNotifications();
    setItems(r.items ?? []);
  };

  useEffect(() => {
    void load();
  }, []);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <Bell className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">PPC Notifications &amp; Approvals</h1>
        </div>
        <Button size="sm" variant="secondary" onClick={() => void load()}>
          <RefreshCw className="w-3.5 h-3.5 mr-1" /> Refresh
        </Button>
      </div>

      <Card className="p-4 rounded-2xl bg-white space-y-2 text-xs">
        {items.length === 0 ? (
          <div className="py-6 text-center text-[var(--text-muted)]">No PPC notifications yet.</div>
        ) : (
          items.map((n) => (
            <div
              key={n.notificationId}
              className={`p-3 rounded-xl border flex items-center justify-between gap-3 ${
                n.isRead ? 'border-slate-100 bg-white' : 'border-purple-200 bg-purple-50/50'
              }`}
            >
              <div>
                <div className="font-semibold text-[var(--text-primary)]">{n.title}</div>
                <div className="text-[var(--text-secondary)]">{n.message}</div>
                <div className="text-[11px] text-[var(--text-muted)] mt-0.5">{n.createdAt}</div>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <Badge variant={n.priority === 'High' ? 'orange' : 'neutral'}>{n.priority || 'Normal'}</Badge>
                {!n.isRead && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={async () => {
                      await ppcService.markNotificationRead(n.notificationId);
                      await load();
                    }}
                  >
                    Mark Read
                  </Button>
                )}
              </div>
            </div>
          ))
        )}
      </Card>
    </div>
  );
};
