import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Bell,
  CheckCircle2,
  Clock,
  Factory,
  Gauge,
  Layers,
  PackageCheck,
  RefreshCw,
  TimerOff,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { manufacturingPluginApi } from '@/services/api/supplyChainApi';
import { fetchPlantHeadDashboard } from './plantHeadService';

export const PlantHeadDashboardView: React.FC = () => {
  const { navigate } = useRouter();
  const [plant, setPlant] = useState<'ALL' | 'P01' | 'P02'>('ALL');
  const [range, setRange] = useState<'today' | 'week' | 'month'>('week');
  const [lastUpdated, setLastUpdated] = useState(new Date().toTimeString().slice(0, 8));
  const [refreshing, setRefreshing] = useState(false);
  const [liveKpis, setLiveKpis] = useState<{
    totalActiveOrders: number;
    pendingApprovals: number;
    criticalApprovals: number;
    ordersAtRisk: number;
    confirmedOrders: number;
    onHoldOrders: number;
    materialShortages: number;
  } | null>(null);
  const [pulseKpis, setPulseKpis] = useState<{
    oeePct: number | null;
    availabilityPct: number | null;
    performancePct: number | null;
    qualityPct: number | null;
    delayedOrHoldWorkOrders: number;
  } | null>(null);

  const loadDashboard = async (selectedPlant: 'ALL' | 'P01' | 'P02') => {
    setRefreshing(true);
    try {
      const mfgPluginEnabled = import.meta.env.VITE_ENABLE_MFG_PLUGIN_ENDPOINTS === 'true';
      const [res, pulseRes] = await Promise.all([
        fetchPlantHeadDashboard(selectedPlant),
        mfgPluginEnabled ? manufacturingPluginApi.runMorningPulse(selectedPlant).catch(() => null) : Promise.resolve(null),
      ]);
      setLiveKpis(res.kpis);
      if (pulseRes?.kpis) setPulseKpis(pulseRes.kpis);
      else setPulseKpis(null);
      setLastUpdated(new Date().toTimeString().slice(0, 8));
    } catch {
      // Keep fallback computed KPIs if backend is unavailable
    } finally {
      setRefreshing(false);
    }
  };

  useEffect(() => {
    void loadDashboard(plant);
  }, [plant]);

  const scale = plant === 'ALL' ? 1 : plant === 'P01' ? 0.62 : 0.38;
  const rangeFactor = range === 'today' ? 0.25 : range === 'week' ? 1 : 3.6;

  const handleRefresh = () => {
    void loadDashboard(plant);
  };

  const kpis = [
    { label: 'Total Active Orders', value: String(liveKpis ? liveKpis.totalActiveOrders : Math.round(117 * scale * (range === 'today' ? 0.4 : 1))), sub: liveKpis ? `${liveKpis.confirmedOrders} confirmed • ${liveKpis.onHoldOrders} on hold` : '+6.2% vs prev', icon: PackageCheck, route: '/app/plant-head/orders' },
    { label: 'Pending Approvals', value: String(liveKpis ? liveKpis.pendingApprovals : Math.max(1, Math.round(5 * scale))), sub: liveKpis ? `${liveKpis.criticalApprovals} critical priority` : '2 critical priority', icon: Clock, route: '/app/plant-head/approvals' },
    { label: 'Orders at Risk', value: String(liveKpis ? liveKpis.ordersAtRisk : Math.max(1, Math.round(14 * scale))), sub: 'Live risk assessment', icon: AlertTriangle, route: '/app/plant-head/risks' },
    { label: 'On-Time Delivery', value: plant === 'P02' ? '93.8%' : '96.4%', sub: '398 / 413 delivered', icon: CheckCircle2, route: '/app/plant-head/orders' },
    { label: 'Production Achievement', value: plant === 'P02' ? '89.5%' : '92.8%', sub: '11,600 / 12,500 units', icon: Activity, route: '/app/plant-head/operations' },
    { label: 'Capacity Utilization', value: plant === 'P02' ? '80%' : '74%', sub: '1 overloaded WC', icon: Gauge, route: '/app/plant-head/capacity' },
    { label: 'Material Shortages', value: String(liveKpis ? liveKpis.materialShortages : Math.max(1, Math.round(3 * scale))), sub: 'From inventory & feasibility', icon: Layers, route: '/app/plant-head/supply-chain' },
    { label: 'Overdue Orders', value: String(liveKpis ? liveKpis.onHoldOrders : Math.max(1, Math.round(2 * scale))), sub: 'On hold / action needed', icon: TimerOff, route: '/app/plant-head/orders' },
  ];

  const trendPoints = [
    { label: 'W1', total: Math.round(92 * scale * rangeFactor), completed: Math.round(84 * scale * rangeFactor), delayed: Math.round(4 * scale) },
    { label: 'W2', total: Math.round(104 * scale * rangeFactor), completed: Math.round(95 * scale * rangeFactor), delayed: Math.round(5 * scale) },
    { label: 'W3', total: Math.round(110 * scale * rangeFactor), completed: Math.round(101 * scale * rangeFactor), delayed: Math.round(4 * scale) },
    { label: 'W4', total: Math.round(117 * scale * rangeFactor), completed: Math.round(108 * scale * rangeFactor), delayed: Math.round(6 * scale) },
  ];

  const workCenters = [
    { name: 'CNC-02 (P02)', util: 96, avail: '40 hrs', overloaded: true },
    { name: 'ASM-01 (P01)', util: 74, avail: '180 hrs', overloaded: false },
    { name: 'FAB-03 (P01)', util: 68, avail: '210 hrs', overloaded: false },
  ];

  const alerts = [
    { id: 'ALT-1', severity: 'Critical' as const, title: 'SO-2026-0512 delivery risk due to raw material delay', ref: 'SO-2026-0512', plant: 'P02', impact: '+5 days variance', time: '14:10', route: '/app/plant-head/risks' },
    { id: 'ALT-2', severity: 'High' as const, title: 'CNC-02 operating at 96% capacity utilization', ref: 'CNC-02', plant: 'P02', impact: 'Schedule bottleneck', time: '13:45', route: '/app/plant-head/capacity' },
    { id: 'ALT-3', severity: 'High' as const, title: 'Supplier delivery delayed for RM-204', ref: 'RM-204', plant: 'P01', impact: 'Production start delayed', time: '11:20', route: '/app/plant-head/suppliers' },
  ];

  const activities = [
    { time: '16:40', ref: 'SO-2026-0512', activity: 'Date Proposal generated (2026-12-21)', dept: 'Orchestration', agent: 'Date Validator', status: 'Completed' },
    { time: '16:38', ref: 'SO-2026-0512', activity: 'Planning Agent generated production schedule PLN-4091', dept: 'Production', agent: 'Planning Agent', status: 'Completed' },
    { time: '16:35', ref: 'SO-2026-0512', activity: 'Procurement Agent identified Alloy Steel Bar shortage', dept: 'Procurement', agent: 'RFQ Agent', status: 'Warning' },
    { time: '16:32', ref: 'SO-2026-0512', activity: 'Inventory Agent completed FG & BOM check', dept: 'Inventory', agent: 'Inventory Agent', status: 'Completed' },
  ];

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <Factory className="w-5 h-5 text-purple-600" />
            <h1 className="text-xl font-bold text-[var(--text-primary)]">Executive Dashboard</h1>
            <Badge variant={liveKpis ? 'green' : 'neutral'}>{liveKpis ? 'Live Data' : 'Sample Data'}</Badge>
          </div>
          <p className="text-xs text-[var(--text-muted)] mt-0.5">
            Real-time overview of plant operations, customer commitments, production, and supply chain performance.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            className="px-2.5 py-1.5 rounded-lg border border-[var(--border-subtle)]"
            value={plant}
            onChange={(e) => setPlant(e.target.value as 'ALL' | 'P01' | 'P02')}
          >
            <option value="ALL">All Plants</option>
            <option value="P01">Plant P01 — Chennai</option>
            <option value="P02">Plant P02 — Noida</option>
          </select>
          <select
            className="px-2.5 py-1.5 rounded-lg border border-[var(--border-subtle)]"
            value={range}
            onChange={(e) => setRange(e.target.value as 'today' | 'week' | 'month')}
          >
            <option value="today">Today</option>
            <option value="week">This Week</option>
            <option value="month">This Month</option>
          </select>
          <Button size="sm" variant="secondary" onClick={handleRefresh}>
            <RefreshCw className={`w-3.5 h-3.5 mr-1 ${refreshing ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          <button
            onClick={() => navigate('/app/plant-head/alerts')}
            className="p-1.5 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-surface-hover)]"
            title="Operational Alerts"
          >
            <Bell className="w-4 h-4 text-[var(--text-secondary)]" />
          </button>
          <span className="text-[11px] text-[var(--text-muted)]">Updated {lastUpdated}</span>
        </div>
      </div>

      {/* Morning Plant Pulse (Claude for Manufacturing Plugin) */}
      {pulseKpis && (
        <Card className="p-3.5 border border-purple-200 bg-purple-50/50 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex items-center gap-1.5 font-bold text-purple-900">
              <Factory className="w-4 h-4 text-purple-600" />
              Morning Plant Pulse (OEE)
            </div>
            <span>OEE: <strong>{pulseKpis.oeePct !== null ? `${pulseKpis.oeePct}%` : 'Absent'}</strong></span>
            <span>Availability: <strong>{pulseKpis.availabilityPct !== null ? `${pulseKpis.availabilityPct}%` : 'Absent'}</strong></span>
            <span>Performance: <strong>{pulseKpis.performancePct !== null ? `${pulseKpis.performancePct}%` : 'Absent'}</strong></span>
            <span>Quality Yield: <strong>{pulseKpis.qualityPct !== null ? `${pulseKpis.qualityPct}%` : 'Absent'}</strong></span>
            <Badge variant={pulseKpis.delayedOrHoldWorkOrders > 0 ? 'orange' : 'green'}>
              Held/Delayed WOs: {pulseKpis.delayedOrHoldWorkOrders}
            </Badge>
          </div>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/manufacturing')}>
            Open Manufacturing Plugin
          </Button>
        </Card>
      )}

      {/* 8 KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3.5">
        {kpis.map((k) => {
          const Icon = k.icon;
          return (
            <Card
              key={k.label}
              onClick={() => navigate(k.route)}
              className="p-4 cursor-pointer hover:border-purple-400 transition-colors flex flex-col justify-between gap-1.5"
            >
              <div className="flex items-start justify-between gap-2">
                <span className="text-xs font-medium text-[var(--text-muted)]">{k.label}</span>
                <Icon className="w-4 h-4 text-purple-600 shrink-0" />
              </div>
              <div className="text-2xl font-bold text-[var(--text-primary)]">{k.value}</div>
              <div className="text-[11px] text-[var(--text-muted)]">{k.sub}</div>
            </Card>
          );
        })}
      </div>

      {/* 2-Column Analytics Section (4 Charts) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
        {/* 1. Order Fulfillment Trend (Line Chart) */}
        <Card className="p-4 space-y-3">
          <div className="flex justify-between items-center">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Order Fulfillment Trend</h2>
            <span className="text-[11px] text-[var(--text-muted)]">Total / Completed / Delayed</span>
          </div>
          <div className="grid grid-cols-4 gap-2 pt-1">
            {trendPoints.map((pt) => (
              <div key={pt.label} className="p-2.5 rounded border border-[var(--border-subtle)] text-center space-y-1">
                <div className="font-semibold text-[var(--text-primary)]">{pt.label}</div>
                <div className="text-purple-700 font-bold">{pt.total} Total</div>
                <div className="text-emerald-700">{pt.completed} Done</div>
                <div className="text-rose-600">{pt.delayed} Delayed</div>
              </div>
            ))}
          </div>
        </Card>

        {/* 2. Order Status Distribution (Donut summary) */}
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Order Status Distribution</h2>
          <div className="flex items-center gap-6">
            <svg viewBox="0 0 36 36" className="w-24 h-24 shrink-0">
              <circle cx="18" cy="18" r="15.9" fill="none" stroke="#e2e8f0" strokeWidth="3.5" />
              <circle cx="18" cy="18" r="15.9" fill="none" stroke="#16a34a" strokeWidth="3.5" strokeDasharray="72 28" strokeDashoffset="25" />
              <circle cx="18" cy="18" r="15.9" fill="none" stroke="#7c3aed" strokeWidth="3.5" strokeDasharray="18 82" strokeDashoffset="-47" />
              <circle cx="18" cy="18" r="15.9" fill="none" stroke="#dc2626" strokeWidth="3.5" strokeDasharray="10 90" strokeDashoffset="-65" />
            </svg>
            <div className="space-y-1.5 flex-1">
              <div className="flex justify-between"><span>Confirmed / Delivered</span><strong>72%</strong></div>
              <div className="flex justify-between"><span>In Production / Feasibility</span><strong>18%</strong></div>
              <div className="flex justify-between"><span>Awaiting Approval / At Risk</span><strong>10%</strong></div>
            </div>
          </div>
        </Card>

        {/* 3. Production Performance (Bar Chart) */}
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Production Performance (Planned vs Actual)</h2>
          <div className="space-y-2">
            <div>
              <div className="flex justify-between mb-1"><span>Planned Quantity</span><strong>12,500 units</strong></div>
              <div className="h-2 rounded-full bg-slate-100"><div className="h-full bg-slate-400 rounded-full" style={{ width: '100%' }} /></div>
            </div>
            <div>
              <div className="flex justify-between mb-1"><span>Actual Production</span><strong>11,600 units (92.8%)</strong></div>
              <div className="h-2 rounded-full bg-slate-100"><div className="h-full bg-purple-600 rounded-full" style={{ width: '93%' }} /></div>
            </div>
          </div>
        </Card>

        {/* 4. Capacity Utilization by Work Center (Horizontal Bar Chart) */}
        <Card className="p-4 space-y-2.5">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Capacity Utilization by Work Center</h2>
          {workCenters.map((w) => (
            <div key={w.name} className="space-y-1">
              <div className="flex justify-between">
                <span className="font-medium">{w.name}</span>
                <span className={w.overloaded ? 'text-rose-600 font-semibold' : ''}>
                  {w.util}% ({w.avail} free)
                </span>
              </div>
              <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                <div
                  className={`h-full rounded-full ${w.overloaded ? 'bg-rose-600' : 'bg-emerald-600'}`}
                  style={{ width: `${w.util}%` }}
                />
              </div>
            </div>
          ))}
        </Card>
      </div>

      {/* Requires Immediate Attention (Full-Width) */}
      <Card className="p-4 space-y-3">
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">Requires Immediate Attention</h2>
        <div className="space-y-2">
          {alerts.map((a) => (
            <div
              key={a.id}
              className="p-3 rounded-lg border border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2 text-xs"
            >
              <div className="flex items-center gap-2.5">
                <Badge variant={a.severity === 'Critical' ? 'red' : 'orange'}>{a.severity}</Badge>
                <div>
                  <div className="font-medium text-[var(--text-primary)]">{a.title}</div>
                  <div className="text-[var(--text-muted)]">
                    Ref: {a.ref} • Plant {a.plant} • Impact: {a.impact} • Detected {a.time}
                  </div>
                </div>
              </div>
              <Button size="sm" variant="secondary" onClick={() => navigate(a.route)}>
                View Details
              </Button>
            </div>
          ))}
        </div>
      </Card>

      {/* Recent Operational Activity */}
      <Card className="p-4 space-y-3">
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">Recent Operational Activity</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Time</th>
                <th className="py-2 pr-3">Reference ID</th>
                <th className="py-2 pr-3">Activity</th>
                <th className="py-2 pr-3">Department</th>
                <th className="py-2 pr-3">Agent</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {activities.map((act, i) => (
                <tr
                  key={i}
                  onClick={() => navigate('/app/plant-head/orders')}
                  className="hover:bg-[var(--bg-surface-hover)] cursor-pointer"
                >
                  <td className="py-2 pr-3 font-mono">{act.time}</td>
                  <td className="py-2 pr-3 font-mono text-purple-700">{act.ref}</td>
                  <td className="py-2 pr-3">{act.activity}</td>
                  <td className="py-2 pr-3">{act.dept}</td>
                  <td className="py-2 pr-3">{act.agent}</td>
                  <td className="py-2">
                    <Badge variant={act.status === 'Completed' ? 'green' : 'orange'}>
                      {act.status}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
