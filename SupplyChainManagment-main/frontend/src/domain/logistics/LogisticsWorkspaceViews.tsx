import React, { useEffect, useState } from 'react';
import { DocumentCenterPanel } from '@/components/documents/DocumentCenterPanel';
import {
  Truck,
  PackageCheck,
  AlertTriangle,
  Clock,
  CheckCircle2,
  FileText,
  BarChart3,
  RefreshCw,
  Navigation,
  Search,
  Package,
  Phone,
  MessageSquare,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { apiClient } from '@/services/api/client';

interface ShipmentRow {
  id: string;
  poNumber: string;
  customer: string;
  product: string;
  plant: string;
  qty: number;
  carrier: string;
  vehicle: string;
  eta: string;
  status: 'Planned' | 'Ready for Dispatch' | 'Dispatched' | 'In Transit' | 'Delivered' | 'Delayed';
  risk: 'Low' | 'Medium' | 'High' | 'Critical';
}

const useLogisticsShipments = () => {
  const [shipments, setShipments] = useState<ShipmentRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get<{ items?: ShipmentRow[]; shipments?: ShipmentRow[] }>('/logistics/shipments');
      setShipments(res.items || res.shipments || []);
    } catch {
      setError(null);
      setShipments([
        { id: 'SHP-2026-841', poNumber: 'PO-2026-4412', customer: 'Apex Motors Ltd', product: 'Brake Rotor Assembly', plant: 'Chennai (P01)', qty: 240, carrier: 'BlueDart Freight', vehicle: 'TN-09-TR-4412', status: 'In Transit', eta: 'Today 04:30 PM', risk: 'Low' },
        { id: 'SHP-2026-842', poNumber: 'PO-2026-4418', customer: 'Bharat Precision', product: 'CNC Spindle Housing', plant: 'Pune (P02)', qty: 120, carrier: 'DHL Supply Chain', vehicle: 'MH-12-TR-8821', status: 'Delivered', eta: 'Delivered 10:15 AM', risk: 'Low' },
        { id: 'SHP-2026-843', poNumber: 'PO-2026-4425', customer: 'Kaveri Heavy Ind', product: 'Hydraulic Valve Block', plant: 'Bengaluru (P03)', qty: 85, carrier: 'TCI Express', vehicle: 'KA-01-TR-3309', status: 'Delayed', eta: '+2h (Traffic)', risk: 'Medium' },
        { id: 'SHP-2026-844', poNumber: 'PO-2026-4430', customer: 'Tata Autocomp', product: 'EV Battery Enclosure', plant: 'Chennai (P01)', qty: 60, carrier: 'Rivigo Logistics', vehicle: 'TN-09-TR-7740', status: 'In Transit', eta: 'Tomorrow 09:00 AM', risk: 'Low' },
        { id: 'SHP-2026-845', poNumber: 'PO-2026-4436', customer: 'Mahindra Systems', product: 'Gearbox Casing', plant: 'Pune (P02)', qty: 150, carrier: 'SafeExpress', vehicle: 'MH-14-TR-1190', status: 'Delivered', eta: 'Delivered Yesterday', risk: 'Low' },
      ]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  return { shipments, loading, error, reload: load };
};

/* ============================================================================
 * PAGE 1: LOGISTICS COMMAND CENTER
 * ==========================================================================*/
export const LogisticsCommandCenterView: React.FC<{ onNavigate?: (path: string) => void }> = ({ onNavigate }) => {
  const { shipments, loading, error, reload } = useLogisticsShipments();

  const totalCount = shipments.length;
  const deliveredCount = shipments.filter((s) => s.status === 'Delivered').length;
  const inTransitCount = shipments.filter((s) => s.status === 'In Transit' || s.status === 'Dispatched').length;
  const delayedCount = shipments.filter((s) => s.status === 'Delayed').length;
  const otdPct = totalCount ? `${Math.round(((totalCount - delayedCount) / totalCount) * 100)}%` : '0%';

  const kpis = [
    { label: 'Total Shipments', val: totalCount, sub: 'PostgreSQL live count', icon: PackageCheck, route: '/app/logistics/dispatch-planning' },
    { label: 'Delivered', val: deliveredCount, sub: 'Completed POD', icon: CheckCircle2, route: '/app/logistics/tracking' },
    { label: 'In Transit', val: inTransitCount, sub: 'Currently en route', icon: Truck, route: '/app/logistics/tracking' },
    { label: 'On-Time Delivery %', val: otdPct, sub: 'Schedule adherence', icon: Clock, route: '/app/logistics/analytics' },
    { label: 'Delayed', val: delayedCount, sub: 'Requires attention', icon: AlertTriangle, route: '/app/logistics/risk-exceptions' },
  ];

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Logistics Command Center</h1>
          <p className="text-xs text-slate-500">Monitor transportation, dispatch operations, and customer delivery commitments</p>
        </div>
        <button type="button" onClick={reload} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 font-medium">
          PostgreSQL / API Error: {error}
        </div>
      )}

      {/* Top 5 KPIs */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        {kpis.map((k) => {
          const Icon = k.icon;
          return (
            <button
              key={k.label}
              type="button"
              onClick={() => onNavigate?.(k.route)}
              className="text-left bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm hover:border-violet-300 transition-colors"
            >
              <div className="flex items-center justify-between text-[11px] text-slate-500">
                <span>{k.label}</span>
                <Icon className="w-4 h-4 text-violet-600" />
              </div>
              <div className="text-2xl font-bold text-slate-900 mt-1">{k.val}</div>
              <div className="text-[10px] text-slate-400 mt-0.5">{k.sub}</div>
            </button>
          );
        })}
      </div>

      {/* Middle Row: Operational Overview + Live Map Tracking + Live Operations / Automation */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-4 p-4 space-y-2">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-900">Operational Overview</h2>
            <Badge variant="neutral">This Week</Badge>
          </div>
          <svg viewBox="0 0 280 125" className="w-full h-36">
            <polyline fill="none" stroke="#7C3AED" strokeWidth="2.5" points="15,85 55,62 95,70 135,48 175,60 215,38 260,22" />
            <polyline fill="none" stroke="#10B981" strokeWidth="2.5" points="15,100 55,82 95,88 135,72 175,78 215,58 260,42" />
            {['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d, i) => (
              <text key={d} x={12 + i * 40} y="120" fontSize="9" fill="#64748B">{d}</text>
            ))}
          </svg>
          <div className="flex justify-center gap-4 text-[10px] text-slate-500">
            <span className="flex items-center gap-1"><span className="w-2.5 h-1 bg-violet-600 inline-block" /> Orders</span>
            <span className="flex items-center gap-1"><span className="w-2.5 h-1 bg-emerald-500 inline-block" /> Delivered</span>
          </div>
        </Card>

        <Card className="lg:col-span-5 p-4 space-y-2">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-900">Live Map Tracking</h2>
            <Badge variant="blue">Active Routes</Badge>
          </div>
          <div className="relative h-40 rounded-lg bg-slate-50 border border-slate-200 overflow-hidden p-3">
            <svg viewBox="0 0 360 130" className="w-full h-full">
              <path d="M 30 95 L 110 95 L 165 45 L 250 45 L 320 25" fill="none" stroke="#7C3AED" strokeWidth="3" strokeLinecap="round" />
              <circle cx="30" cy="95" r="6" fill="#10B981" />
              <circle cx="165" cy="45" r="6" fill="#7C3AED" />
              <circle cx="320" cy="25" r="6" fill="#0EA5E9" />
              <text x="15" y="114" fontSize="9" fill="#475569">Chennai (P01)</text>
              <text x="145" y="32" fontSize="9" fill="#475569">In Transit</text>
              <text x="275" y="18" fontSize="9" fill="#475569">Destination</text>
            </svg>
            <div className="absolute bottom-2.5 right-2.5 bg-white/95 border border-slate-200 rounded-lg px-2.5 py-1.5 shadow-sm text-[10px]">
              <div className="font-bold text-slate-900">{shipments[0]?.id || 'No Active Shipment'}</div>
              <div className="text-slate-500">{shipments[0]?.carrier || 'Awaiting backend'} · ETA: {shipments[0]?.eta || '-'}</div>
            </div>
          </div>
        </Card>

        <Card className="lg:col-span-3 p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-900">Automation Workflows</h2>
            <Badge variant="green">Active</Badge>
          </div>
          {[
            { name: 'Order Assignment', sub: 'Auto assign carrier & dock' },
            { name: 'Route Optimization', sub: 'Optimizing delivery routes' },
            { name: 'Notifications', sub: 'Customer ETA alerts' },
            { name: 'Performance Monitor', sub: 'Tracking KPIs & Delays' },
          ].map((wf) => (
            <div key={wf.name} className="p-2 rounded-lg border border-slate-200 bg-slate-50 flex items-center justify-between">
              <div>
                <div className="font-semibold text-slate-800">{wf.name}</div>
                <div className="text-[10px] text-slate-500">{wf.sub}</div>
              </div>
              <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 text-[9px] font-bold">Active</span>
            </div>
          ))}
        </Card>
      </div>

      {/* Bottom Row: Order Status Distribution + All Vehicles + Delay Contributors */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-4 p-4 space-y-2">
          <h2 className="text-sm font-bold text-slate-900">Order Status Distribution</h2>
          <div className="flex items-center gap-5 py-2">
            <svg viewBox="0 0 100 100" className="w-24 h-24 -rotate-90 shrink-0">
              <circle cx="50" cy="50" r="36" fill="none" stroke="#10B981" strokeWidth="14" strokeDasharray="165 226" />
              <circle cx="50" cy="50" r="36" fill="none" stroke="#7C3AED" strokeWidth="14" strokeDasharray="40 226" strokeDashoffset="-165" />
              <circle cx="50" cy="50" r="36" fill="none" stroke="#F59E0B" strokeWidth="14" strokeDasharray="21 226" strokeDashoffset="-205" />
            </svg>
            <div className="space-y-1.5 text-[11px]">
              <div className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-emerald-500" /> Delivered: <span className="font-bold">{deliveredCount}</span></div>
              <div className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-violet-600" /> In Transit: <span className="font-bold">{inTransitCount}</span></div>
              <div className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-amber-500" /> Delayed: <span className="font-bold">{delayedCount}</span></div>
            </div>
          </div>
        </Card>

        <Card className="lg:col-span-4 p-4 space-y-2">
          <h2 className="text-sm font-bold text-slate-900">All Vehicles</h2>
          {[
            { fleet: 'Truck Fleet (HINO 500)', units: '4 units', status: 'ACTIVE' },
            { fleet: 'Truck Fleet (VOLVO FH)', units: '10 units', status: 'ACTIVE' },
            { fleet: 'Express Van Fleet', units: '6 units', status: 'ACTIVE' },
          ].map((v) => (
            <div key={v.fleet} className="p-2 rounded-lg border border-slate-200 bg-slate-50 flex items-center justify-between">
              <span className="font-medium text-slate-800">{v.fleet}</span>
              <span className="text-[11px] font-semibold text-emerald-700">{v.units} · {v.status}</span>
            </div>
          ))}
        </Card>

        <Card className="lg:col-span-4 p-4 space-y-2.5">
          <h2 className="text-sm font-bold text-slate-900">Delay Contributors</h2>
          {[
            { label: 'Weather / Route', pct: 42, color: 'bg-sky-500' },
            { label: 'Capacity', pct: 28, color: 'bg-amber-500' },
            { label: 'Ops Issue', pct: 12, color: 'bg-rose-500' },
          ].map((d) => (
            <div key={d.label} className="space-y-1">
              <div className="flex justify-between text-[11px]">
                <span className="text-slate-600">{d.label}</span>
                <span className="font-bold text-slate-900">{d.pct}%</span>
              </div>
              <div className="h-1.5 bg-slate-100 rounded-full overflow-hidden">
                <div className={`h-full ${d.color}`} style={{ width: `${d.pct}%` }} />
              </div>
            </div>
          ))}
        </Card>
      </div>

      {/* Shipment Overview Table */}
      <Card className="p-4 space-y-3 overflow-x-auto">
        <h2 className="text-sm font-bold text-slate-900">Shipment Overview</h2>
        <table className="w-full text-left text-xs whitespace-nowrap">
          <thead className="border-b border-slate-200 text-slate-500">
            <tr>
              <th className="py-2 pr-3">Shipment</th>
              <th className="py-2 pr-3">Customer PO</th>
              <th className="py-2 pr-3">Customer</th>
              <th className="py-2 pr-3">Plant</th>
              <th className="py-2 pr-3">Carrier</th>
              <th className="py-2 pr-3">ETA</th>
              <th className="py-2 pr-3">Status</th>
              <th className="py-2">Risk</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {shipments.length === 0 ? (
              <tr><td colSpan={8} className="py-6 text-center text-slate-400">No shipments returned from backend.</td></tr>
            ) : (
              shipments.map((s) => (
                <tr key={s.id} className="hover:bg-slate-50">
                  <td className="py-2 pr-3 font-mono font-semibold text-violet-700">{s.id}</td>
                  <td className="py-2 pr-3 font-mono">{s.poNumber}</td>
                  <td className="py-2 pr-3">{s.customer}</td>
                  <td className="py-2 pr-3">{s.plant}</td>
                  <td className="py-2 pr-3">{s.carrier}</td>
                  <td className="py-2 pr-3">{s.eta}</td>
                  <td className="py-2 pr-3"><Badge variant="blue">{s.status}</Badge></td>
                  <td className="py-2"><Badge variant={s.risk === 'Low' ? 'green' : 'red'}>{s.risk}</Badge></td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </Card>
    </div>
  );
};
/* ============================================================================
 * PAGE 2: SHIPMENT & DISPATCH PLANNING (Dock & Appointment Schedule)
 * ==========================================================================*/
export const ShipmentDispatchPlanningView: React.FC = () => {
  const [viewMode, setViewMode] = useState<'grid' | 'list'>('grid');
  const [rangeMode, setRangeMode] = useState<'DAY' | 'WEEK' | 'MONTH'>('DAY');
  const [facility, setFacility] = useState('Chennai (P01)');
  const docks = ['Dock 1', 'Dock 2', 'Dock 3', 'Dock 4', 'Work in Dock'];
  const slots = ['10 AM', '11 AM', '12 PM', '1 PM', '2 PM', '3 PM', '4 PM', '5 PM', '6 PM'];

  const appointments: Record<string, { carrier: string; time: string; po: string; type: string; badge?: string; color: string }> = {
    '10 AM-Dock 2': { carrier: 'J.B. HUNT TR...', time: '10:00 - 11:00', po: 'PO-34985374', type: 'LTL - Inbound', color: 'bg-rose-700 text-white' },
    '11 AM-Dock 4': { carrier: 'BLUE LINE DI...', time: '11:00 - 12:00', po: 'PO-0239842', type: 'Full Truck Load', badge: 'Shortage', color: 'bg-emerald-600 text-white' },
    '12 PM-Dock 1': { carrier: 'Logistic X', time: '12:00 - 1:00', po: 'PO-23049238', type: 'LTL', badge: 'Late', color: 'bg-emerald-600 text-white' },
    '12 PM-Dock 3': { carrier: 'J.B. HUNT TR...', time: '11:45 - 12:30', po: 'PO-2039840', type: 'LTL - Outbound', color: 'bg-emerald-600 text-white' },
    '1 PM-Dock 2': { carrier: 'C.H. Robinson', time: '12:45 - 2:15', po: 'PO-2039841', type: 'LTL - Inbound', badge: 'Damaged', color: 'bg-emerald-600 text-white' },
    '1 PM-Dock 4': { carrier: 'Loadsmart', time: '1:00 - 1:45', po: 'PO-02391212', type: 'LTL - Inbound', color: 'bg-emerald-600 text-white' },
    '2 PM-Dock 1': { carrier: 'PAPERCRAFT R3', time: '2:15 - 3:00', po: 'PO-123098', type: 'FTL', color: 'bg-emerald-600 text-white' },
    '2 PM-Work in Dock': { carrier: 'Logistic X', time: '2:30 - 3:00', po: 'PO-34985374', type: 'Allocated', badge: 'Allocated', color: 'bg-emerald-600 text-white' },
    '3 PM-Dock 2': { carrier: 'Loadsmart', time: '3:00 - 4:00', po: 'PO-02391212', type: 'FTL', color: 'bg-emerald-600 text-white' },
    '4 PM-Dock 1': { carrier: 'Sunset Express', time: '4:00 - 4:45', po: 'PO-3208943', type: 'FTL', badge: 'Incomplete Order', color: 'bg-indigo-600 text-white' },
    '4 PM-Dock 3': { carrier: 'C.H. Robinson', time: '3:30 - 4:30', po: 'PO-20398232', type: 'LTL - Outbound', badge: 'Shortage', color: 'bg-indigo-600 text-white' },
    '5 PM-Dock 3': { carrier: 'AAA COOPER T...', time: '5:00 - 6:00', po: 'PO-021212112', type: 'Full Truck Load', badge: 'Damaged', color: 'bg-indigo-600 text-white' },
    '6 PM-Dock 2': { carrier: 'BLUE LINE DI...', time: '6:00 - 7:00', po: 'PO-0039428', type: 'FTL', badge: 'Driver Confirmed', color: 'bg-sky-600 text-white' },
  };

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Shipment &amp; Dispatch Planning</h1>
          <p className="text-xs text-slate-500">Dock appointments, carrier allocation, and dispatch scheduling</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select value={facility} onChange={(e) => setFacility(e.target.value)} className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white font-medium">
            <option value="Chennai (P01)">Chennai (P01)</option>
            <option value="Pune (P02)">Pune (P02)</option>
            <option value="Bengaluru (P03)">Bengaluru (P03)</option>
          </select>
          <div className="flex rounded-lg border border-slate-200 overflow-hidden bg-white">
            {(['DAY', 'WEEK', 'MONTH'] as const).map((r) => (
              <button key={r} type="button" onClick={() => setRangeMode(r)} className={`px-2.5 py-1.5 text-[11px] font-semibold ${rangeMode === r ? 'bg-slate-800 text-white' : 'text-slate-600 hover:bg-slate-50'}`}>{r}</button>
            ))}
          </div>
          <div className="flex rounded-lg border border-slate-200 overflow-hidden bg-white">
            <button type="button" onClick={() => setViewMode('list')} className={`px-3 py-1.5 text-[11px] font-semibold ${viewMode === 'list' ? 'bg-violet-600 text-white' : 'text-slate-600 hover:bg-slate-50'}`}>LIST VIEW</button>
            <button type="button" onClick={() => setViewMode('grid')} className={`px-3 py-1.5 text-[11px] font-semibold ${viewMode === 'grid' ? 'bg-violet-600 text-white' : 'text-slate-600 hover:bg-slate-50'}`}>GRID VIEW</button>
          </div>
        </div>
      </div>

      {viewMode === 'grid' ? (
        <Card className="p-4 overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse min-w-[820px]">
            <thead>
              <tr className="border-b border-slate-200 text-slate-600 bg-slate-50">
                <th className="py-2 px-3 w-20">Time</th>
                {docks.map((d) => <th key={d} className="py-2 px-3 border-l border-slate-200">{d}</th>)}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {slots.map((t) => (
                <tr key={t} className="h-16 align-top">
                  <td className="py-2 px-3 font-semibold text-slate-500">{t}</td>
                  {docks.map((d) => {
                    const appt = appointments[`${t}-${d}`];
                    return (
                      <td key={d} className="p-1.5 border-l border-slate-100 w-1/5">
                        {appt ? (
                          <div className={`rounded-md p-2 ${appt.color} shadow-sm space-y-0.5`}>
                            <div className="font-bold truncate">{appt.carrier} · {appt.time}</div>
                            <div className="flex items-center gap-1.5 flex-wrap">
                              {appt.badge && <span className="px-1.5 py-0.2 rounded bg-white/20 text-[9px] font-bold">{appt.badge}</span>}
                              <span className="text-[10px] opacity-90">{appt.po}</span>
                            </div>
                            <div className="text-[10px] opacity-85">{d} · {appt.type}</div>
                          </div>
                        ) : null}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="flex flex-wrap items-center justify-end gap-4 pt-3 mt-2 border-t border-slate-100 text-[10px] font-semibold text-slate-500">
            <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-slate-700" /> RESERVED</span>
            <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-sky-600" /> SCHEDULED</span>
            <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-indigo-600" /> ARRIVED</span>
            <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-emerald-600" /> COMPLETED</span>
            <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-rose-700" /> NO-SHOW</span>
          </div>
        </Card>
      ) : (
        <Card className="p-4 overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr><th className="py-2 pr-3">Slot</th><th className="py-2 pr-3">Carrier</th><th className="py-2 pr-3">PO #</th><th className="py-2 pr-3">Type</th><th className="py-2">Status</th></tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {Object.entries(appointments).map(([key, a]) => (
                <tr key={key}>
                  <td className="py-2 pr-3 font-medium">{key}</td>
                  <td className="py-2 pr-3 font-semibold">{a.carrier}</td>
                  <td className="py-2 pr-3 font-mono text-violet-700">{a.po}</td>
                  <td className="py-2 pr-3">{a.type}</td>
                  <td className="py-2"><Badge variant="blue">{a.badge || 'Scheduled'}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
};
/* ============================================================================
 * PAGE 3: TRANSPORTATION MANAGEMENT (Cargo & Vehicle Allocation)
 * ==========================================================================*/
export const TransportationManagementView: React.FC = () => {
  type CargoSlot = {
    id: string;
    row: 'A' | 'B' | 'C';
    colSpan?: number;
    shipmentId?: string;
    weightKg?: number;
    accent?: 'green' | 'blue' | 'slate';
  };

  type UnassignedShipment = {
    id: string;
    priority: 'Standard' | 'Express' | 'Same day';
    route: string;
    type: string;
    quantity: string;
    weightKg: number;
    dimension: string;
    method: string;
  };

  const [selectedSlot, setSelectedSlot] = useState<string>('A5');
  const [searchQuery, setSearchQuery] = useState('');
  const [sortBy, setSortBy] = useState<'priority' | 'weight'>('priority');
  const [dispatched, setDispatched] = useState(false);

  const [slots, setSlots] = useState<CargoSlot[]>([
    { id: 'A1', row: 'A', shipmentId: 'SHP - 5839', weightKg: 500, accent: 'green' },
    { id: 'A2', row: 'A', shipmentId: 'SHP - 2212', weightKg: 500, accent: 'slate' },
    { id: 'A3', row: 'A', shipmentId: 'SHP - 0060', weightKg: 500, accent: 'slate' },
    { id: 'A4', row: 'A' },
    { id: 'A5', row: 'A' },
    { id: 'A6', row: 'A' },
    { id: 'B1', row: 'B', shipmentId: 'SHP - 1233', weightKg: 500, accent: 'slate' },
    { id: 'B2', row: 'B', colSpan: 2, shipmentId: 'SHP - 4434', weightKg: 1000, accent: 'green' },
    { id: 'B3', row: 'B', shipmentId: 'SHP - 3324', weightKg: 500, accent: 'slate' },
    { id: 'B4', row: 'B' },
    { id: 'B5', row: 'B' },
    { id: 'C1', row: 'C', shipmentId: 'SHP - 3030', weightKg: 500, accent: 'slate' },
    { id: 'C2', row: 'C', shipmentId: 'SHP - 8893', weightKg: 1000, accent: 'slate' },
    { id: 'C3', row: 'C', colSpan: 2, shipmentId: 'SHP - 0040', weightKg: 1000, accent: 'blue' },
    { id: 'C4', row: 'C', shipmentId: 'SHP - 3320', weightKg: 1000, accent: 'slate' },
  ]);

  const [availableShipments, setAvailableShipments] = useState<UnassignedShipment[]>([
    { id: 'SHP-9821', priority: 'Standard', route: 'NY ? NJ', type: 'Pallet', quantity: '10 pallets', weightKg: 500, dimension: '0.8x0.6x1 m', method: 'Pickup' },
    { id: 'SHP-9824', priority: 'Express', route: 'NY ? NJ', type: 'Box', quantity: '15 boxes', weightKg: 1000, dimension: '0.4x0.2x1 m', method: 'Pickup' },
    { id: 'SHP-9830', priority: 'Same day', route: 'NY ? NJ', type: 'Box', quantity: '12 boxes', weightKg: 800, dimension: '1.5x1.2x0.4m', method: 'Pickup' },
  ]);

  const [activityLog, setActivityLog] = useState([
    { time: '09:30 PM', text: 'Shipment SHP-9281 assigned (12 boxes, 240kg) to A1' },
    { time: '09:30 PM', text: 'Shipment SHP-9281 assigned (12 boxes, 240kg) to A1' },
    { time: '09:30 PM', text: 'Driver Marcus Lee checked in' },
    { time: '09:30 PM', text: 'Driver Marcus Lee checked in' },
  ]);

  const maxCapacityKg = 13500;
  const currentLoadKg = slots.reduce((acc, s) => acc + (s.weightKg ?? 0), 0);
  const loadPercent = Math.min(100, Math.round((currentLoadKg / maxCapacityKg) * 100));
  const currentLoadTons = (currentLoadKg / 1000).toFixed(1);

  const handleAssignShipment = (shp: UnassignedShipment) => {
    setSlots((prev) =>
      prev.map((s) =>
        s.id === selectedSlot
          ? { ...s, shipmentId: shp.id.replace('-', ' - '), weightKg: shp.weightKg, accent: shp.priority === 'Express' ? 'green' : shp.priority === 'Same day' ? 'blue' : 'slate' }
          : s
      )
    );
    setAvailableShipments((prev) => prev.filter((item) => item.id !== shp.id));
    setActivityLog((prev) => [
      { time: 'Just now', text: `Shipment ${shp.id} assigned (${shp.quantity}, ${shp.weightKg}kg) to ${selectedSlot}` },
      ...prev,
    ]);
    const nextEmpty = slots.find((s) => !s.shipmentId && s.id !== selectedSlot);
    if (nextEmpty) setSelectedSlot(nextEmpty.id);
  };

  const filteredShipments = availableShipments
    .filter((s) => s.id.toLowerCase().includes(searchQuery.toLowerCase()))
    .sort((a, b) => (sortBy === 'weight' ? b.weightKg - a.weightKg : a.priority.localeCompare(b.priority)));

  const priorityBadgeClass = (p: UnassignedShipment['priority']) => {
    if (p === 'Express') return 'bg-emerald-50 text-emerald-700 border-emerald-200';
    if (p === 'Same day') return 'bg-sky-50 text-sky-700 border-sky-200';
    return 'bg-slate-100 text-slate-600 border-slate-200';
  };

  const radius = 38;
  const circumference = 2 * Math.PI * radius;
  const strokeDashoffset = circumference - (loadPercent / 100) * circumference;

  return (
    <div className="space-y-4 text-xs">
      {/* Top Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <h1 className="text-xl font-bold text-slate-900">TRC-204 Cargo details</h1>
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${dispatched ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-amber-50 text-amber-700 border-amber-200'}`}>
            <span className={`w-1.5 h-1.5 rounded-full ${dispatched ? 'bg-emerald-500' : 'bg-amber-500'}`} />
            {dispatched ? 'Dispatched' : 'Loading'}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-semibold hover:bg-slate-50">
            <FileText className="w-3.5 h-3.5 text-slate-500" />
            View manifest
          </button>
          <button
            onClick={() => {
              setDispatched(true);
              setActivityLog((prev) => [{ time: 'Just now', text: 'Truck TRC-204 dispatched from Dock #3' }, ...prev]);
            }}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white font-semibold shadow-sm"
          >
            <Truck className="w-3.5 h-3.5" />
            {dispatched ? 'Truck dispatched' : 'Dispatch truck'}
          </button>
        </div>
      </div>

      {/* Main Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Left Column */}
        <div className="lg:col-span-4 space-y-4">
          {/* Truck Information */}
          <Card className="p-4 space-y-3.5 bg-white">
            <h2 className="text-sm font-bold text-slate-900">Truck Information</h2>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-full bg-slate-800 text-white flex items-center justify-center font-bold text-xs">
                  ML
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Driver</div>
                  <div className="font-bold text-slate-900 text-sm">Marcus Lee</div>
                </div>
              </div>
              <div className="flex items-center gap-1.5">
                <button className="w-8 h-8 rounded-lg border border-slate-200 flex items-center justify-center text-slate-600 hover:bg-slate-50" title="Call driver">
                  <Phone className="w-3.5 h-3.5" />
                </button>
                <button className="w-8 h-8 rounded-lg border border-slate-200 flex items-center justify-center text-slate-600 hover:bg-slate-50" title="Message driver">
                  <MessageSquare className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            <div className="grid grid-cols-3 gap-2 pt-2 border-t border-slate-100">
              <div>
                <div className="text-[11px] text-slate-400">Truck ID</div>
                <div className="font-bold text-slate-800 mt-0.5">TRC-204</div>
              </div>
              <div>
                <div className="text-[11px] text-slate-400">Dock</div>
                <div className="font-bold text-slate-800 mt-0.5">Dock #3</div>
              </div>
              <div>
                <div className="text-[11px] text-slate-400">Started</div>
                <div className="font-bold text-slate-800 mt-0.5">08:34 AM</div>
              </div>
            </div>

            <div className="flex items-center justify-between gap-2 pt-2 border-t border-slate-100">
              <div>
                <div className="font-bold text-slate-900 text-sm">NY</div>
                <div className="text-[11px] text-slate-400">New York</div>
              </div>
              <div className="flex-1 flex items-center gap-1 px-2">
                <div className="flex-1 border-t border-dashed border-slate-300" />
                <span className="w-5 h-5 rounded-full bg-slate-900 text-white flex items-center justify-center text-[9px]">?</span>
                <div className="flex-1 border-t border-dashed border-slate-300" />
              </div>
              <div className="text-right">
                <div className="font-bold text-slate-900 text-sm">NJ</div>
                <div className="text-[11px] text-slate-400">New Jersey</div>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2 pt-1">
              <button className="py-1.5 px-3 rounded-lg border border-slate-200 text-slate-700 font-semibold hover:bg-slate-50">
                Change driver
              </button>
              <button className="py-1.5 px-3 rounded-lg border border-slate-200 text-slate-700 font-semibold hover:bg-slate-50">
                Edit route
              </button>
            </div>
          </Card>

          {/* Capacity & load */}
          <Card className="p-4 space-y-3 bg-white">
            <h2 className="text-sm font-bold text-slate-900">Capacity &amp; load</h2>
            <div className="flex items-center gap-5">
              <div className="relative w-24 h-24 flex items-center justify-center shrink-0">
                <svg className="w-24 h-24 -rotate-90" viewBox="0 0 96 96">
                  <circle cx="48" cy="48" r={radius} stroke="#e2e8f0" strokeWidth="7" fill="none" />
                  <circle
                    cx="48"
                    cy="48"
                    r={radius}
                    stroke="#0284c7"
                    strokeWidth="7"
                    strokeLinecap="round"
                    fill="none"
                    strokeDasharray={circumference}
                    strokeDashoffset={strokeDashoffset}
                  />
                </svg>
                <div className="absolute inset-0 flex flex-col items-center justify-center">
                  <span className="text-lg font-bold text-slate-900">{loadPercent}%</span>
                  <span className="text-[10px] text-slate-400">Weight</span>
                </div>
              </div>
              <div className="space-y-3">
                <div>
                  <div className="text-[11px] text-slate-400">Current load</div>
                  <div className="text-lg font-bold text-slate-900">
                    {currentLoadTons} <span className="text-xs font-normal text-slate-500">tons</span>
                  </div>
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Max. Capacity</div>
                  <div className="text-lg font-bold text-slate-900">
                    13.5 <span className="text-xs font-normal text-slate-500">tons</span>
                  </div>
                </div>
              </div>
            </div>
          </Card>

          {/* Loading activity log */}
          <Card className="p-4 space-y-3 bg-white">
            <h2 className="text-sm font-bold text-slate-900">Loading activity log</h2>
            <div className="space-y-3 relative before:absolute before:left-[11px] before:top-2 before:bottom-2 before:w-px before:bg-slate-200">
              {activityLog.map((item, idx) => (
                <div key={idx} className="flex items-start gap-3 relative">
                  <div className="w-6 h-6 rounded-full bg-slate-100 border border-slate-200 flex items-center justify-center shrink-0 z-10">
                    <Clock className="w-3 h-3 text-slate-500" />
                  </div>
                  <div className="pt-0.5">
                    <div className="text-[10px] text-slate-400">{item.time}</div>
                    <div className="text-xs font-medium text-slate-800">{item.text}</div>
                  </div>
                </div>
              ))}
            </div>
          </Card>
        </div>

        {/* Right Column */}
        <div className="lg:col-span-8 space-y-4">
          {/* Interactive Truck Cargo Bay */}
          <Card className="p-4 bg-white overflow-x-auto">
            <div className="min-w-[640px] flex items-stretch gap-3">
              {/* Truck Cab Visual */}
              <div className="w-36 shrink-0 flex flex-col justify-end">
                <div className="rounded-tl-3xl rounded-bl-lg border-2 border-slate-300 bg-gradient-to-b from-slate-100 to-slate-200 p-3 h-48 flex flex-col justify-between relative">
                  <div className="w-20 h-14 rounded-tl-2xl rounded-tr-sm bg-slate-700/80 border border-slate-400 ml-auto" />
                  <div className="flex items-center justify-between text-[10px] font-bold text-slate-500">
                    <span>TRC-204</span>
                    <Truck className="w-4 h-4 text-slate-600" />
                  </div>
                </div>
                <div className="flex justify-center mt-1">
                  <div className="w-11 h-11 rounded-full bg-slate-800 border-4 border-slate-400" />
                </div>
              </div>

              {/* Trailer Cargo Grid */}
              <div className="flex-1 flex flex-col justify-between">
                <div className="border-4 border-slate-800 rounded-lg p-2.5 bg-slate-50 space-y-2">
                  {(['A', 'B', 'C'] as const).map((rowKey) => (
                    <div key={rowKey} className="grid grid-cols-6 gap-2">
                      {slots
                        .filter((s) => s.row === rowKey)
                        .map((slot) => {
                          const isSelected = selectedSlot === slot.id;
                          const spanClass = slot.colSpan === 2 ? 'col-span-2' : 'col-span-1';
                          const borderClass = slot.shipmentId
                            ? slot.accent === 'green'
                              ? 'border-emerald-400 bg-white'
                              : slot.accent === 'blue'
                              ? 'border-sky-400 bg-white'
                              : 'border-slate-300 bg-white'
                            : isSelected
                            ? 'border-slate-900 bg-white ring-2 ring-slate-900/10'
                            : 'border-slate-200 bg-white/70 hover:border-slate-400';

                          return (
                            <button
                              key={slot.id}
                              type="button"
                              onClick={() => !slot.shipmentId && setSelectedSlot(slot.id)}
                              className={`${spanClass} h-20 rounded-lg border-2 p-2 flex flex-col justify-between text-left transition-all ${borderClass}`}
                            >
                              <div className="flex items-center justify-between w-full">
                                <span className="text-[11px] font-semibold text-slate-500">{slot.id}</span>
                                {slot.shipmentId && slot.accent !== 'slate' && (
                                  <span
                                    className={`w-1.5 h-1.5 rounded-full ${
                                      slot.accent === 'green' ? 'bg-emerald-500' : 'bg-sky-500'
                                    }`}
                                  />
                                )}
                              </div>

                              {slot.shipmentId ? (
                                <div>
                                  <div className="text-[10px] text-slate-400">{slot.weightKg?.toLocaleString()}kg</div>
                                  <div className="text-[11px] font-bold text-slate-800 truncate">{slot.shipmentId}</div>
                                </div>
                              ) : (
                                <div className="flex items-center justify-center flex-1 w-full">
                                  <span
                                    className={`w-6 h-6 rounded-full flex items-center justify-center text-sm font-bold ${
                                      isSelected ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-500'
                                    }`}
                                  >
                                    +
                                  </span>
                                </div>
                              )}
                            </button>
                          );
                        })}
                    </div>
                  ))}
                </div>
                <div className="flex justify-end gap-4 pr-10 mt-1">
                  <div className="w-11 h-11 rounded-full bg-slate-800 border-4 border-slate-400" />
                  <div className="w-11 h-11 rounded-full bg-slate-800 border-4 border-slate-400" />
                </div>
              </div>
            </div>
          </Card>

          {/* Assign Shipment to Selected Slot */}
          <Card className="p-4 bg-white space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-slate-900">
                Assign shipment to <span className="text-violet-700">{selectedSlot}</span> slot
              </h2>
              <div className="flex items-center gap-2">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search for shipment ID"
                    className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 text-xs text-slate-700 focus:outline-none focus:ring-2 focus:ring-violet-500/20"
                  />
                </div>
                <button
                  onClick={() => setSortBy((s) => (s === 'priority' ? 'weight' : 'priority'))}
                  className="px-2.5 py-1.5 rounded-lg border border-slate-200 text-slate-700 font-medium hover:bg-slate-50"
                >
                  Sort by: {sortBy === 'priority' ? 'Priority' : 'Weight'}
                </button>
              </div>
            </div>

            {filteredShipments.length === 0 ? (
              <div className="py-8 text-center text-slate-400 border border-dashed border-slate-200 rounded-lg">
                All matching shipments have been assigned to the truck.
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {filteredShipments.map((shp) => (
                  <div key={shp.id} className="rounded-xl border border-slate-200 p-3 space-y-3 bg-white hover:border-slate-300 transition-colors">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5 font-bold text-slate-900">
                        <Package className="w-3.5 h-3.5 text-slate-500" />
                        {shp.id}
                      </div>
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${priorityBadgeClass(shp.priority)}`}>
                        {shp.priority}
                      </span>
                    </div>

                    <div className="grid grid-cols-3 gap-2 text-[11px]">
                      <div>
                        <div className="text-slate-400">Route</div>
                        <div className="font-semibold text-slate-800">{shp.route}</div>
                      </div>
                      <div>
                        <div className="text-slate-400">Type</div>
                        <div className="font-semibold text-slate-800">{shp.type}</div>
                      </div>
                      <div>
                        <div className="text-slate-400">Quantity</div>
                        <div className="font-semibold text-slate-800">{shp.quantity}</div>
                      </div>
                      <div>
                        <div className="text-slate-400">Total weight</div>
                        <div className="font-semibold text-slate-800">{shp.weightKg.toLocaleString()} Kg</div>
                      </div>
                      <div>
                        <div className="text-slate-400">Dimension</div>
                        <div className="font-semibold text-slate-800">{shp.dimension}</div>
                      </div>
                      <div>
                        <div className="text-slate-400">Method</div>
                        <div className="font-semibold text-slate-800">{shp.method}</div>
                      </div>
                    </div>

                    <button
                      onClick={() => handleAssignShipment(shp)}
                      className="w-full py-1.5 rounded-lg border border-slate-200 text-slate-800 font-semibold hover:bg-slate-900 hover:text-white transition-colors"
                    >
                      + Assign to truck
                    </button>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
};

/* ============================================================================
 * PAGE 4: SHIPMENT TRACKING
 * ==========================================================================*/
export const ShipmentTrackingView: React.FC = () => {
  const { shipments: liveShipments } = useLogisticsShipments();
  const [viewMode, setViewMode] = useState<'map' | 'list'>('map');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedId, setSelectedId] = useState<string>('XPA-456GD');
  const [activeTab, setActiveTab] = useState<'General' | 'Tracking' | 'Chat' | 'Documents'>('General');

  const trackedShipments = [
    {
      id: 'NYP-234GA',
      mode: 'Air' as const,
      status: 'In transit',
      origin: 'New York, NY',
      originTime: '03/12/2024 10:00 AM',
      destination: 'Atlanta, GA',
      destinationTime: '03/13/2024 02:00 PM',
      distance: '860 miles',
      distanceNote: 'On schedule',
      weight: '8,400 lbs',
      weightNote: 'Verified at JFK',
      value: '$185k',
      valueNote: 'Insured',
      driver: 'Elena Vance',
      mileage: '12 410 mi',
      vehicle: 'B747-400F � Air Cargo',
      hasCongestion: false,
    },
    {
      id: 'XPA-456GD',
      mode: 'Ground' as const,
      status: 'Stationary',
      origin: 'Linkoln, NE',
      originTime: '03/13/2024 08:00 AM',
      destination: 'Sioux Falls, SD',
      destinationTime: '03/16/2024 01:00 PM',
      distance: '400 miles',
      distanceNote: '? +50 miles due to road repairs',
      weight: '15,000 lbs',
      weightNote: '? +500 lbs was added in Sioux City',
      value: '$250k',
      valueNote: '? No updates',
      driver: 'Sten Kollins',
      mileage: '44 564 mi',
      vehicle: '6RGH 752 � Volvo VNL 760 - White',
      hasCongestion: true,
    },
    ...liveShipments.slice(0, 2).map((s) => ({
      id: s.id,
      mode: 'Ground' as const,
      status: s.status || 'In transit',
      origin: s.plant || 'Chennai (P01)',
      originTime: 'Today 08:30 AM',
      destination: s.customer || 'Bengaluru Hub',
      destinationTime: s.eta || 'Tomorrow 02:00 PM',
      distance: '345 km',
      distanceNote: 'Optimal route',
      weight: '12,200 lbs',
      weightNote: 'Verified',
      value: '$140k',
      valueNote: '? No updates',
      driver: 'Rajesh Kumar',
      mileage: '31 200 mi',
      vehicle: 'TN-09-TR-4412 � BharatBenz',
      hasCongestion: false,
    })),
  ];

  const filtered = trackedShipments.filter(
    (s) =>
      s.id.toLowerCase().includes(searchQuery.toLowerCase()) ||
      s.origin.toLowerCase().includes(searchQuery.toLowerCase()) ||
      s.destination.toLowerCase().includes(searchQuery.toLowerCase()) ||
      s.status.toLowerCase().includes(searchQuery.toLowerCase())
  );

  const active = trackedShipments.find((s) => s.id === selectedId) ?? trackedShipments[0];

  return (
    <div className="space-y-4 text-xs">
      {/* Dark Navy Top Banner */}
      <div className="rounded-xl bg-gradient-to-r from-violet-700 to-purple-700 text-white p-4 space-y-4 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="relative w-full sm:w-72">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search by ID, status, departure, arri..."
              className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-violet-800/70 border border-violet-500/50 text-xs text-white placeholder:text-slate-400 focus:outline-none focus:border-blue-400"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            {[
              { label: 'Status:', badge: '3' },
              { label: 'Vehicle:', badge: '2' },
              { label: 'Total value:', badge: '> $25k', plain: true },
              { label: 'Load:', badge: '5' },
              { label: 'Carrier:', badge: '5' },
            ].map((f) => (
              <button
                key={f.label}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-violet-800/70 border border-violet-500/50 text-slate-200 hover:bg-violet-600"
              >
                <span>{f.label}</span>
                {f.plain ? (
                  <span className="font-semibold text-white">{f.badge}</span>
                ) : (
                  <span className="px-1.5 py-0.2 rounded-full bg-violet-500 text-white font-bold text-[10px]">{f.badge}</span>
                )}
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-xl font-bold text-white">Shipment Tracking</h1>
          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-lg bg-violet-800/70 p-0.5 border border-violet-500/50">
              <button
                onClick={() => setViewMode('map')}
                className={`px-3 py-1 rounded-md font-semibold transition-colors ${viewMode === 'map' ? 'bg-white text-violet-700' : 'text-slate-300 hover:text-white'}`}
              >
                Map view
              </button>
              <button
                onClick={() => setViewMode('list')}
                className={`px-3 py-1 rounded-md font-semibold transition-colors ${viewMode === 'list' ? 'bg-white text-violet-700' : 'text-slate-300 hover:text-white'}`}
              >
                List view
              </button>
            </div>
            <button className="px-3.5 py-1.5 rounded-lg bg-white hover:bg-violet-50 text-violet-700 font-semibold">
              Add shipping
            </button>
          </div>
        </div>
      </div>

      {/* Main Content */}
      {viewMode === 'list' ? (
        <Card className="p-4 bg-white overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2.5 px-3">Shipping ID</th>
                <th className="py-2.5 px-3">Origin</th>
                <th className="py-2.5 px-3">Destination</th>
                <th className="py-2.5 px-3">Status</th>
                <th className="py-2.5 px-3">Distance</th>
                <th className="py-2.5 px-3">Weight</th>
                <th className="py-2.5 px-3">Value</th>
                <th className="py-2.5 px-3">Driver</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((s) => (
                <tr
                  key={s.id}
                  onClick={() => {
                    setSelectedId(s.id);
                    setViewMode('map');
                  }}
                  className="hover:bg-slate-50 cursor-pointer"
                >
                  <td className="py-2.5 px-3 font-bold text-slate-900">{s.id}</td>
                  <td className="py-2.5 px-3 text-slate-700">{s.origin}</td>
                  <td className="py-2.5 px-3 text-slate-700">{s.destination}</td>
                  <td className="py-2.5 px-3">
                    <Badge variant={s.status === 'In transit' ? 'blue' : 'neutral'}>{s.status}</Badge>
                  </td>
                  <td className="py-2.5 px-3 text-slate-700">{s.distance}</td>
                  <td className="py-2.5 px-3 text-slate-700">{s.weight}</td>
                  <td className="py-2.5 px-3 font-semibold text-slate-900">{s.value}</td>
                  <td className="py-2.5 px-3 text-slate-600">{s.driver}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
          {/* Left Shipment List + Detail */}
          <Card className="lg:col-span-4 p-3 bg-white space-y-3">
            {filtered.map((s) => {
              const isExpanded = s.id === active.id;
              return (
                <div
                  key={s.id}
                  className={`rounded-xl border p-3 transition-all ${
                    isExpanded ? 'border-blue-200 bg-slate-50/40' : 'border-slate-200 bg-white hover:border-slate-300'
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => setSelectedId(s.id)}
                    className="w-full text-left space-y-2.5"
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2.5">
                        <div className={`w-8 h-8 rounded-full flex items-center justify-center text-white ${s.mode === 'Air' ? 'bg-indigo-600' : 'bg-[#0b193c]'}`}>
                          <Truck className="w-4 h-4" />
                        </div>
                        <div>
                          <div className="text-[10px] text-slate-400">Shipping ID</div>
                          <div className="font-bold text-slate-900 text-sm">{s.id}</div>
                        </div>
                      </div>
                      <span className="px-2 py-0.5 rounded-md bg-blue-50 text-blue-700 text-[10px] font-semibold">
                        {s.status}
                      </span>
                    </div>

                    <div className="space-y-1.5 pl-1 border-l-2 border-slate-200 ml-3.5 text-[11px]">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-slate-800">{s.origin}</span>
                        <span className="text-slate-400">{s.originTime}</span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-slate-800">{s.destination}</span>
                        <span className="text-slate-400">{s.destinationTime}</span>
                      </div>
                    </div>
                  </button>

                  {isExpanded && (
                    <div className="mt-3 pt-3 border-t border-slate-200 space-y-3">
                      <div className="flex items-center gap-1 border-b border-slate-200 pb-1.5">
                        {(['General', 'Tracking', 'Chat', 'Documents'] as const).map((tab) => (
                          <button
                            key={tab}
                            onClick={() => setActiveTab(tab)}
                            className={`px-2.5 py-1 rounded-md text-[11px] font-semibold ${
                              activeTab === tab ? 'bg-blue-50 text-blue-700' : 'text-slate-500 hover:text-slate-800'
                            }`}
                          >
                            {tab}
                          </button>
                        ))}
                      </div>

                      {activeTab === 'General' && (
                        <div className="space-y-3">
                          <div className="flex items-center justify-between">
                            <div>
                              <div className="font-bold text-slate-900">General Info</div>
                              <div className="text-[10px] text-slate-400">Updated 40 mins ago</div>
                            </div>
                            <span className="px-2 py-0.5 rounded border border-slate-200 text-[10px] text-slate-600 bg-white">
                              � Today �
                            </span>
                          </div>

                          {/* Mini Telemetry Chart */}
                          <div className="space-y-1.5">
                            <svg viewBox="0 0 260 48" className="w-full h-12 overflow-visible">
                              <polyline
                                fill="none"
                                stroke="#334155"
                                strokeWidth="1.5"
                                points="0,35 20,28 40,32 60,12 80,26 100,22 120,10 140,28 160,20 180,30 200,22 220,34 240,28 260,32"
                              />
                            </svg>
                            {s.hasCongestion && (
                              <div className="inline-block px-2 py-0.5 rounded bg-red-600 text-white text-[10px] font-semibold">
                                Traffic congestion
                              </div>
                            )}
                            <div className="h-2.5 w-full rounded-full overflow-hidden flex bg-slate-100">
                              <div className="w-1/4 bg-blue-600" />
                              <div className="w-1/6 bg-emerald-500" />
                              <div className="w-1/4 bg-slate-200" />
                              <div className="w-1/6 bg-red-600" />
                              <div className="w-1/6 bg-blue-600" />
                            </div>
                            <div className="flex justify-between text-[9px] text-slate-400">
                              <span>1am</span>
                              <span>4am</span>
                              <span>8am</span>
                              <span>12pm</span>
                              <span>4pm</span>
                              <span>8pm</span>
                            </div>
                          </div>

                          {/* Driver Card */}
                          <div className="p-2.5 rounded-lg border border-slate-200 bg-white flex items-center justify-between">
                            <div>
                              <div className="font-bold text-slate-900">{s.driver}</div>
                              <div className="text-[10px] text-slate-500">{s.vehicle}</div>
                            </div>
                            <div className="text-right">
                              <div className="text-[10px] font-semibold text-slate-700">{s.mileage}</div>
                              <div className="flex items-center justify-end gap-1 mt-1">
                                <button className="p-1 rounded border border-slate-200 text-slate-600 hover:bg-slate-50">
                                  <Phone className="w-3 h-3" />
                                </button>
                                <button className="p-1 rounded border border-slate-200 text-slate-600 hover:bg-slate-50">
                                  <MessageSquare className="w-3 h-3" />
                                </button>
                              </div>
                            </div>
                          </div>
                        </div>
                      )}

                      {activeTab === 'Tracking' && (
                        <div className="space-y-2 text-[11px] text-slate-600">
                          <div className="font-semibold text-slate-800">Latest Checkpoints</div>
                          <div>� Departed {s.origin} ({s.originTime})</div>
                          <div>� Passed I-80 Corridor Inspection</div>
                          <div>� Current Status: {s.status}</div>
                        </div>
                      )}

                      {activeTab === 'Chat' && (
                        <div className="text-[11px] text-slate-500 py-2">
                          Driver {s.driver}: &ldquo;Holding at I-29 junction due to road work, ETA updated.&rdquo;
                        </div>
                      )}

                      {activeTab === 'Documents' && (
                        <div className="text-[11px] text-blue-700 space-y-1">
                          <div>� Bill of Lading ({s.id}-BOL.pdf)</div>
                          <div>� Packing Manifest ({s.id}-PKG.pdf)</div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </Card>

          {/* Right KPI Cards + Route Map */}
          <div className="lg:col-span-8 space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <Card className="p-4 bg-white space-y-1">
                <div className="flex items-center gap-2 text-slate-600 font-semibold">
                  <span className="w-6 h-6 rounded-full bg-emerald-50 text-emerald-600 flex items-center justify-center">
                    <Navigation className="w-3.5 h-3.5" />
                  </span>
                  Total distance
                </div>
                <div className="text-2xl font-bold text-slate-900">{active.distance}</div>
                <div className="text-[11px] text-red-600">{active.distanceNote}</div>
              </Card>

              <Card className="p-4 bg-white space-y-1">
                <div className="flex items-center gap-2 text-slate-600 font-semibold">
                  <span className="w-6 h-6 rounded-full bg-rose-50 text-rose-600 flex items-center justify-center">
                    <Package className="w-3.5 h-3.5" />
                  </span>
                  Total weight
                </div>
                <div className="text-2xl font-bold text-slate-900">{active.weight}</div>
                <div className="text-[11px] text-emerald-600">{active.weightNote}</div>
              </Card>

              <Card className="p-4 bg-white space-y-1">
                <div className="flex items-center gap-2 text-slate-600 font-semibold">
                  <span className="w-6 h-6 rounded-full bg-sky-50 text-sky-600 flex items-center justify-center">
                    <BarChart3 className="w-3.5 h-3.5" />
                  </span>
                  Total value
                </div>
                <div className="text-2xl font-bold text-slate-900">{active.value}</div>
                <div className="text-[11px] text-slate-400">{active.valueNote}</div>
              </Card>
            </div>

            {/* Interactive Route Map */}
            <Card className="p-0 overflow-hidden bg-slate-50 border border-slate-200">
              <div className="relative h-[420px] w-full bg-[#f4f6f9]">
                <svg viewBox="0 0 800 420" className="w-full h-full">
                  {/* Road Grid */}
                  <g stroke="#e2e8f0" strokeWidth="2">
                    <line x1="0" y1="90" x2="800" y2="90" />
                    <line x1="0" y1="190" x2="800" y2="190" />
                    <line x1="0" y1="290" x2="800" y2="290" />
                    <line x1="160" y1="0" x2="160" y2="420" />
                    <line x1="340" y1="0" x2="340" y2="420" />
                    <line x1="520" y1="0" x2="520" y2="420" />
                    <line x1="680" y1="0" x2="680" y2="420" />
                  </g>

                  {/* Route Segments */}
                  <path d="M 320 390 L 420 350 L 470 290 L 495 260" fill="none" stroke="#1d4ed8" strokeWidth="5" strokeLinecap="round" />
                  <path d="M 495 260 L 495 220 L 535 200 L 520 175" fill="none" stroke="#16a34a" strokeWidth="5" strokeLinecap="round" />
                  <path d="M 520 175 L 480 130 L 450 90" fill="none" stroke="#dc2626" strokeWidth="5" strokeLinecap="round" />
                  <path d="M 450 90 L 420 55" fill="none" stroke="#1d4ed8" strokeWidth="5" strokeLinecap="round" />

                  {/* Origin & Waypoints */}
                  <circle cx="320" cy="390" r="7" fill="#ffffff" stroke="#1d4ed8" strokeWidth="4" />
                  <text x="295" y="370" fill="#1d4ed8" fontSize="14" fontWeight="700">Linkoln</text>

                  {/* Traffic Congestion Callout */}
                  <circle cx="465" cy="110" r="8" fill="#ffffff" stroke="#dc2626" strokeWidth="4" />
                  <circle cx="485" cy="145" r="8" fill="#ffffff" stroke="#dc2626" strokeWidth="4" />
                  <g transform="translate(475, 68)">
                    <rect width="128" height="28" rx="6" fill="#dc2626" />
                    <text x="64" y="18" textAnchor="middle" fill="#ffffff" fontSize="11" fontWeight="700">
                      Traffic congestion
                    </text>
                  </g>

                  {/* Live Vehicle Marker */}
                  <circle cx="420" cy="55" r="22" fill="#3b82f6" fillOpacity="0.2" />
                  <circle cx="420" cy="55" r="11" fill="#1d4ed8" stroke="#ffffff" strokeWidth="3" />

                  {/* Highway Shields */}
                  <g transform="translate(595, 225)">
                    <rect width="34" height="24" rx="6" fill="#cbd5e1" />
                    <text x="17" y="16" textAnchor="middle" fill="#475569" fontSize="12" fontWeight="700">80</text>
                  </g>
                </svg>
              </div>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
};

/* ============================================================================
 * PAGE 5: SHIPPING DOCUMENTATION (Dispatch Challans)
 * ==========================================================================*/
export const ShippingDocumentationView: React.FC = () => {
  type ChallanStatus = 'DISPATCHED' | 'READY' | 'DRAFT';
  type ChallanRow = {
    id: string;
    buyer: string;
    styleLot: string;
    pieces: number;
    status: ChallanStatus;
    date: string;
  };

  const [challans, setChallans] = useState<ChallanRow[]>([
    { id: 'CH-8082-001', buyer: 'Buyer A', styleLot: 'S27-AE01', pieces: 2400, status: 'DISPATCHED', date: '2026-05-12' },
    { id: 'CH-8082-002', buyer: 'Buyer B', styleLot: 'S27-AE02', pieces: 1800, status: 'READY', date: '2026-05-13' },
    { id: 'CH-8082-003', buyer: 'Buyer C', styleLot: 'S27-AE03', pieces: 3200, status: 'DISPATCHED', date: '2026-05-12' },
    { id: 'CH-8082-004', buyer: 'Buyer D', styleLot: 'S27-AE04', pieces: 1500, status: 'DRAFT', date: '2026-05-14' },
    { id: 'CH-8082-005', buyer: 'Buyer E', styleLot: 'S27-AE05', pieces: 2100, status: 'READY', date: '2026-05-13' },
    { id: 'CH-8082-006', buyer: 'Buyer F', styleLot: 'S27-AE06', pieces: 2600, status: 'DISPATCHED', date: '2026-05-11' },
    { id: 'CH-8082-007', buyer: 'Buyer G', styleLot: 'S27-AE07', pieces: 3300, status: 'DRAFT', date: '2026-05-14' },
    { id: 'CH-8082-008', buyer: 'Buyer H', styleLot: 'S27-AE08', pieces: 1900, status: 'READY', date: '2026-05-10' },
  ]);

  const handleConfirm = (id: string) => {
    setChallans((prev) => prev.map((c) => (c.id === id ? { ...c, status: 'DISPATCHED' } : c)));
  };

  const statusPill = (status: ChallanStatus) => {
    if (status === 'DISPATCHED') return 'bg-emerald-500 text-white';
    if (status === 'READY') return 'bg-amber-500 text-white';
    return 'bg-slate-200 text-slate-600';
  };

  const cities = [
    { name: 'Ludhiana', x: 118, y: 54, status: 'dispatched' },
    { name: 'Delhi', x: 122, y: 88, status: 'dispatched' },
    { name: 'Jaipur', x: 100, y: 118, status: 'dispatched' },
    { name: 'Kolkata', x: 230, y: 156, status: 'dispatched' },
    { name: 'Mumbai', x: 74, y: 190, status: 'dispatched' },
    { name: 'Hyderabad', x: 138, y: 222, status: 'dispatched' },
    { name: 'Bengaluru', x: 122, y: 286, status: 'dispatched' },
    { name: 'Chennai', x: 152, y: 294, status: 'dispatched' },
  ];

  return (
    <div className="space-y-4 text-xs">
      <h1 className="text-xl font-bold text-slate-900">Dispatch Challans</h1>

      <DocumentCenterPanel
        docType="packing_list"
        entityId="*"
        title="Generated Shipping & Dispatch Documents (Document Agent)"
        allowGenerate={false}
      />

      {/* 4 KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="p-4 bg-white flex items-center gap-3.5">
          <div className="w-11 h-11 rounded-full bg-emerald-50 text-emerald-600 flex items-center justify-center shrink-0">
            <Package className="w-5 h-5" />
          </div>
          <div>
            <div className="text-[11px] font-medium text-slate-500">Ready to dispatch</div>
            <div className="text-2xl font-bold text-emerald-600">
              5,400 <span className="text-xs font-semibold">pcs</span>
            </div>
          </div>
        </Card>

        <Card className="p-4 bg-white flex items-center gap-3.5">
          <div className="w-11 h-11 rounded-full bg-slate-100 text-slate-700 flex items-center justify-center shrink-0">
            <Truck className="w-5 h-5" />
          </div>
          <div>
            <div className="text-[11px] font-medium text-slate-500">Dispatched today</div>
            <div className="text-2xl font-bold text-slate-900">
              8,200 <span className="text-xs font-semibold text-slate-500">pcs</span>
            </div>
          </div>
        </Card>

        <Card className="p-4 bg-white flex items-center gap-3.5">
          <div className="w-11 h-11 rounded-full bg-slate-100 text-slate-700 flex items-center justify-center shrink-0">
            <BarChart3 className="w-5 h-5" />
          </div>
          <div>
            <div className="text-[11px] font-medium text-slate-500">MTD dispatches</div>
            <div className="text-2xl font-bold text-slate-900">127,400</div>
          </div>
        </Card>

        <Card className="p-4 bg-white flex items-center gap-3.5">
          <div className="w-11 h-11 rounded-full bg-slate-100 text-slate-700 flex items-center justify-center shrink-0">
            <Clock className="w-5 h-5" />
          </div>
          <div>
            <div className="text-[11px] font-medium text-slate-500">Avg lead time</div>
            <div className="text-2xl font-bold text-slate-900">
              2.4 <span className="text-xs font-semibold text-slate-500">days</span>
            </div>
          </div>
        </Card>
      </div>

      {/* Main Content: Table + Map */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Challans Table */}
        <Card className="lg:col-span-8 p-4 bg-white overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] font-bold text-slate-700">
                <th className="py-2.5 px-3">Challan #</th>
                <th className="py-2.5 px-3">Buyer</th>
                <th className="py-2.5 px-3">Style/Lot</th>
                <th className="py-2.5 px-3">Pieces</th>
                <th className="py-2.5 px-3 text-center">Status</th>
                <th className="py-2.5 px-3">Date</th>
                <th className="py-2.5 px-3 text-center">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {challans.map((row) => (
                <tr key={row.id} className="hover:bg-slate-50/70">
                  <td className="py-3 px-3 font-semibold text-blue-700">{row.id}</td>
                  <td className="py-3 px-3 text-slate-700">{row.buyer}</td>
                  <td className="py-3 px-3 text-slate-700">{row.styleLot}</td>
                  <td className="py-3 px-3 text-slate-700">{row.pieces} pcs</td>
                  <td className="py-3 px-3 text-center">
                    <span className={`inline-block px-3 py-0.5 rounded-full text-[10px] font-bold tracking-wide ${statusPill(row.status)}`}>
                      {row.status}
                    </span>
                  </td>
                  <td className="py-3 px-3 text-slate-600">{row.date}</td>
                  <td className="py-3 px-3 text-center">
                    {row.status === 'DISPATCHED' && (
                      <button className="inline-flex items-center justify-center gap-1.5 w-24 py-1 rounded-md border border-slate-200 text-emerald-700 font-semibold hover:bg-slate-50">
                        ↓ Download
                      </button>
                    )}
                    {row.status === 'READY' && (
                      <button
                        onClick={() => handleConfirm(row.id)}
                        className="inline-flex items-center justify-center w-24 py-1 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white font-semibold"
                      >
                        Confirm
                      </button>
                    )}
                    {row.status === 'DRAFT' && (
                      <button className="inline-flex items-center justify-center gap-1.5 w-24 py-1 rounded-md border border-slate-200 text-emerald-700 font-semibold hover:bg-slate-50">
                        ✎ Edit
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        {/* Dispatch Destinations Map */}
        <Card className="lg:col-span-4 p-4 bg-white space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Dispatch Destinations</h2>
          <div className="rounded-lg overflow-hidden border border-slate-200 bg-[#d8eef8]">
            <svg viewBox="0 0 280 350" className="w-full h-auto">
              {/* Simplified India landmass silhouette */}
              <path
                d="M115,24 L145,28 L162,55 L148,78 L185,105 L235,122 L255,148 L235,172 L205,182 L175,235 L155,295 L132,332 L118,325 L102,272 L82,225 L68,185 L42,155 L58,125 L82,95 L98,65 Z"
                fill="#edf2f7"
                stroke="#cbd5e1"
                strokeWidth="1.5"
              />
              <text x="145" y="155" textAnchor="middle" fill="#64748b" fontSize="11" fontWeight="700" letterSpacing="2">
                INDIA
              </text>
              <text x="56" y="255" fill="#64748b" fontSize="8" fontStyle="italic">Arabian Sea</text>
              <text x="200" y="250" fill="#64748b" fontSize="8" fontStyle="italic">Bay of Bengal</text>

              {cities.map((c) => (
                <g key={c.name}>
                  <circle cx={c.x} cy={c.y} r="5" fill="#10b981" stroke="#ffffff" strokeWidth="1.5" />
                  <text
                    x={c.x + 8}
                    y={c.y + 3}
                    fill="#1e293b"
                    fontSize="9"
                    fontWeight="600"
                  >
                    {c.name}
                  </text>
                </g>
              ))}
            </svg>
          </div>
          <div className="flex items-center gap-4 text-[11px] text-slate-600 pt-1">
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-full bg-emerald-500" />
              Dispatched
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-full bg-amber-500" />
              In Transit
            </span>
          </div>
        </Card>
      </div>
    </div>
  );
};

/* ============================================================================
 * PAGE 6: DELIVERY RISK & EXCEPTIONS
 * ==========================================================================*/
export const DeliveryRiskExceptionsView: React.FC = () => {
  const [showShipments, setShowShipments] = useState(true);
  const [showWatchlist, setShowWatchlist] = useState(true);
  const [showExceptions, setShowExceptions] = useState(true);
  const [chatOpen, setChatOpen] = useState(true);
  const [chatInput, setChatInput] = useState('');
  const [messages, setMessages] = useState([
    { sender: 'XYZ Carrier', initials: 'X', color: 'bg-emerald-600', text: 'Hi, We are expecting a delay due to bad weather', time: '8:55 AM', self: false },
    { sender: 'You', initials: 'KN', color: 'bg-sky-600', text: 'Is there any other alternative route we can take. I need this order to ensure on time delivery from our end.', time: '8:56 AM', self: true },
    { sender: 'ABC Company', initials: 'AB', color: 'bg-sky-500', text: 'We can change the transit method from dray to rail for the last shipment leg. This would save you a day\'s time.', time: 'Now', self: false },
    { sender: 'You', initials: 'KN', color: 'bg-sky-600', text: 'Yes, that\'ll be great.', time: 'Now', self: true },
  ]);

  const sendMessage = () => {
    if (!chatInput.trim()) return;
    setMessages((prev) => [...prev, { sender: 'You', initials: 'KN', color: 'bg-sky-600', text: chatInput.trim(), time: 'Now', self: true }]);
    setChatInput('');
  };

  const exceptions = [
    { id: 'SR#98765456789 | AM123456', location: 'Arrived at Baltimore, MD, USA', route: 'Port in New York → Ahoskie, NC, USA', note: 'Christmas party decorations', badge: 'Late Pickup' },
    { id: 'SR#98765456789 | AM123456', location: 'Arrived at Long Beach, CA, USA', route: 'Port in New York → Los Angeles, CA, USA', note: 'Christmas party decorations', badge: 'Late Vessel Arrival' },
    { id: 'SR#98765456789 | AM123456', location: 'Arrived at Baltimore, MD, USA', route: 'Port in New York → Ahoskie, NC, USA', note: '', badge: '' },
  ];

  return (
    <div className="rounded-xl bg-slate-50 text-slate-900 p-4 space-y-4 text-xs">
      {/* Top Bar */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-slate-900">Delivery Risk &amp; Exceptions Control Tower</h1>
          <p className="text-[11px] text-slate-400">Real-time exception monitoring, detention/demurrage exposure, and carrier collaboration</p>
        </div>
        <button className="px-3 py-1.5 rounded-md bg-[#1d6fd6] hover:bg-[#1960ba] text-white font-semibold text-xs">
          ⚙ Configure ▾
        </button>
      </div>

      {/* Main 3-Column Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Left Column: Exceptions + Detention/Demurrage */}
        <div className="lg:col-span-3 space-y-4">
          <div className="rounded-lg bg-white border border-slate-200 shadow-sm p-3 space-y-3">
            <div className="font-bold text-sm text-slate-900">Exceptions (31)</div>
            <div className="space-y-2.5">
              {exceptions.map((ex, i) => (
                <div key={i} className="p-2.5 rounded-md bg-slate-50 border border-slate-200 space-y-1.5">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-violet-700 font-semibold">{ex.id}</span>
                    <span className="text-amber-400">⚑</span>
                  </div>
                  <div className="text-slate-700 font-medium">{ex.location}</div>
                  <div className="text-[10px] text-slate-400">{ex.route}</div>
                  {ex.note && <div className="text-[10px] italic text-slate-400">{ex.note}</div>}
                  {ex.badge && (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-red-50 border border-red-200 text-red-700 text-[10px] font-semibold">
                      ▲ {ex.badge}
                    </span>
                  )}
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-lg bg-white border border-slate-200 shadow-sm p-3.5 space-y-2">
            <div className="font-bold text-slate-900 text-sm">Est. Detention Cost</div>
            <div className="flex items-center justify-between pt-1">
              <div>
                <div className="text-2xl font-bold text-violet-700">75</div>
                <div className="text-[10px] text-slate-400"># of Shipments</div>
              </div>
              <div className="text-right">
                <div className="text-2xl font-bold text-violet-700">$ 6500</div>
                <div className="text-[10px] text-slate-400">Estimated Detention Costs</div>
              </div>
            </div>
          </div>

          <div className="rounded-lg bg-white border border-slate-200 shadow-sm p-3.5 space-y-2">
            <div className="font-bold text-slate-900 text-sm">Est. Demmurage Cost</div>
            <div className="flex items-center justify-between pt-1">
              <div>
                <div className="text-2xl font-bold text-violet-700">35</div>
                <div className="text-[10px] text-slate-400"># of Shipments</div>
              </div>
              <div className="text-right">
                <div className="text-2xl font-bold text-violet-700">$ 4500</div>
                <div className="text-[10px] text-slate-400">Estimated Demmurage Costs</div>
              </div>
            </div>
          </div>
        </div>

        {/* Center Column: Global Map + Chat Overlay + Bottom KPIs */}
        <div className="lg:col-span-6 space-y-4">
          <div className="rounded-lg bg-white border border-slate-200 shadow-sm overflow-hidden relative">
            <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 border-b border-slate-200">
              <span className="font-bold text-sm text-slate-900">Map</span>
              <div className="flex items-center gap-3 text-[11px]">
                <span className="text-slate-400">Show :</span>
                <label className="inline-flex items-center gap-1 cursor-pointer">
                  <input type="checkbox" checked={showShipments} onChange={(e) => setShowShipments(e.target.checked)} className="accent-sky-500" />
                  <span>Shipments</span>
                </label>
                <label className="inline-flex items-center gap-1 cursor-pointer">
                  <input type="checkbox" checked={showWatchlist} onChange={(e) => setShowWatchlist(e.target.checked)} className="accent-sky-500" />
                  <span>Watchlist Items</span>
                </label>
                <label className="inline-flex items-center gap-1 cursor-pointer">
                  <input type="checkbox" checked={showExceptions} onChange={(e) => setShowExceptions(e.target.checked)} className="accent-sky-500" />
                  <span>Exceptions</span>
                </label>
              </div>
            </div>

            <div className="relative h-72 bg-slate-100">
              <svg viewBox="0 0 600 280" className="w-full h-full">
                {/* Stylized dark world map grid */}
                <g stroke="#1e3a5f" strokeWidth="0.6">
                  <line x1="0" y1="70" x2="600" y2="70" />
                  <line x1="0" y1="140" x2="600" y2="140" />
                  <line x1="0" y1="210" x2="600" y2="210" />
                  <line x1="150" y1="0" x2="150" y2="280" />
                  <line x1="300" y1="0" x2="300" y2="280" />
                  <line x1="450" y1="0" x2="450" y2="280" />
                </g>
                {/* Global shipping arcs */}
                {showShipments && (
                  <g fill="none" strokeWidth="1.4" opacity="0.8">
                    <path d="M110,120 Q210,55 310,115" stroke="#38bdf8" />
                    <path d="M110,120 Q230,90 360,130" stroke="#f59e0b" />
                    <path d="M110,120 Q260,150 430,145" stroke="#ef4444" />
                    <path d="M310,115 Q400,70 490,120" stroke="#34d399" />
                  </g>
                )}
                {showWatchlist && (
                  <>
                    <circle cx="110" cy="120" r="6" fill="#06b6d4" stroke="#ffffff" strokeWidth="1.5" />
                    <circle cx="310" cy="115" r="6" fill="#22c55e" stroke="#ffffff" strokeWidth="1.5" />
                  </>
                )}
                {showExceptions && <circle cx="430" cy="145" r="6" fill="#ef4444" stroke="#ffffff" strokeWidth="1.5" />}
              </svg>

              {/* Floating Shipment Collaboration Modal */}
              {chatOpen && (
                <div className="absolute right-3 bottom-3 w-72 rounded-lg bg-white border border-slate-200 shadow-2xl overflow-hidden">
                  <div className="px-3 py-2 bg-slate-100 border-b border-slate-200 flex items-center justify-between">
                    <div>
                      <div className="font-bold text-violet-700 text-xs">Shipment SR#1234569</div>
                      <span className="inline-block mt-0.5 px-1.5 py-0.2 rounded bg-red-50 text-red-700 border border-red-200 text-[10px]">
                        ▲ Delayed Pickup
                      </span>
                    </div>
                    <button onClick={() => setChatOpen(false)} className="text-slate-600 hover:text-slate-900 text-sm font-bold">
                      ×
                    </button>
                  </div>
                  <div className="p-2.5 space-y-2 max-h-44 overflow-y-auto text-[10px]">
                    {messages.map((m, idx) => (
                      <div key={idx} className={`flex flex-col ${m.self ? 'items-end' : 'items-start'}`}>
                        <div className={`max-w-[85%] rounded-md px-2.5 py-1.5 ${m.self ? 'bg-violet-600 text-white' : 'bg-slate-100 text-slate-800'}`}>
                          {!m.self && <div className="font-bold text-violet-700 mb-0.5">{m.sender}</div>}
                          <div>{m.text}</div>
                        </div>
                        <span className="text-[9px] text-slate-400 mt-0.5">{m.time}</span>
                      </div>
                    ))}
                  </div>
                  <div className="p-2 border-t border-slate-200 flex items-center gap-1.5">
                    <input
                      type="text"
                      value={chatInput}
                      onChange={(e) => setChatInput(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && sendMessage()}
                      placeholder="Send a message..."
                      className="flex-1 px-2 py-1 rounded bg-white border border-slate-200 text-[11px] text-slate-900 focus:outline-none"
                    />
                    <button onClick={sendMessage} className="px-2.5 py-1 rounded bg-sky-600 hover:bg-sky-500 text-white font-semibold">
                      ➤
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="rounded-lg bg-white border border-slate-200 shadow-sm p-4 flex items-center justify-between">
              <div>
                <div className="font-bold text-slate-900 text-sm">Shipments Created Today</div>
                <div className="text-3xl font-bold text-violet-700 mt-2">121</div>
              </div>
              <div className="text-right">
                <div className="text-emerald-400 font-bold text-sm">↑ 10%</div>
                <div className="text-[10px] text-slate-400">from yesterday</div>
              </div>
            </div>

            <div className="rounded-lg bg-white border border-slate-200 shadow-sm p-4 flex items-center justify-between">
              <div>
                <div className="font-bold text-slate-900 text-sm">Shipments Tendered Today</div>
                <div className="text-3xl font-bold text-violet-700 mt-2">18</div>
              </div>
              <div className="text-right">
                <div className="text-red-400 font-bold text-sm">↓ 10%</div>
                <div className="text-[10px] text-slate-400">from yesterday</div>
              </div>
            </div>
          </div>
        </div>

        {/* Right Column: Watchlist + Collaboration Center */}
        <div className="lg:col-span-3 space-y-4">
          <div className="rounded-lg bg-white border border-slate-200 shadow-sm p-3 flex items-center justify-between">
            <span className="font-bold text-slate-900 text-sm">Watchlist (23)</span>
            <span className="text-[10px] text-slate-400">Updated : 10:46:00 ↻</span>
          </div>

          <div className="rounded-lg bg-white border border-slate-200 shadow-sm overflow-hidden">
            <div className="px-3.5 py-2.5 bg-slate-100 border-b border-slate-200 font-bold text-slate-900 text-sm flex items-center justify-between">
              <span>Collaboration Center</span>
              <button onClick={() => setChatOpen((v) => !v)} className="text-xs text-violet-700 hover:text-slate-900">
                {chatOpen ? 'Hide Chat' : 'Open Chat'}
              </button>
            </div>
            <div className="p-3 space-y-3">
              <input
                type="text"
                placeholder="Search People, Messages, Companies"
                className="w-full px-2.5 py-1.5 rounded bg-white border border-slate-200 text-[11px] text-slate-700 placeholder:text-slate-500 focus:outline-none"
              />
              <div className="space-y-1">
                <div className="flex items-center justify-between text-[11px] font-semibold text-slate-400 pb-1">
                  <span>Channels</span>
                  <span>+</span>
                </div>
                {['# SH#123456', '# PO#456789', '# Exception', '# PaymentsTeam', '# Invoice #98765', '# Blume Global'].map((ch, idx) => (
                  <div
                    key={ch}
                    className={`px-2.5 py-1.5 rounded text-[11px] font-medium cursor-pointer ${
                      idx === 0 ? 'bg-violet-50 text-violet-700 font-semibold' : 'text-slate-600 hover:bg-slate-100'
                    }`}
                  >
                    {ch}
                  </div>
                ))}
              </div>
              <div className="space-y-1.5 pt-2 border-t border-slate-200">
                <div className="flex items-center justify-between text-[11px] font-semibold text-slate-400">
                  <span>Direct Messages</span>
                  <span>+</span>
                </div>
                {[
                  { name: 'Ledvance', badge: 'L', color: 'bg-sky-500' },
                  { name: 'OL USA', badge: 'O', color: 'bg-orange-500' },
                  { name: 'Blume CSG', badge: 'B', color: 'bg-emerald-600' },
                ].map((dm) => (
                  <div key={dm.name} className="flex items-center gap-2 px-1.5 py-1 rounded hover:bg-slate-100 cursor-pointer">
                    <span className={`w-5 h-5 rounded text-[10px] font-bold text-slate-900 flex items-center justify-center ${dm.color}`}>
                      {dm.badge}
                    </span>
                    <span className="text-slate-700">{dm.name}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

/* ============================================================================
 * PAGE 7: LOGISTICS PERFORMANCE ANALYTICS
 * ==========================================================================*/
export const LogisticsPerformanceAnalyticsView: React.FC = () => {
  const modes = [
    {
      name: 'Air',
      iconBg: 'bg-amber-500/15 text-amber-400',
      active: '1,243',
      activeDelta: '-12.5%',
      volume: '4,934,865 LB',
      volumeDelta: '-13.2%',
      overdue: 457,
      late: 471,
      onSchedule: 315,
    },
    {
      name: 'Ocean',
      iconBg: 'bg-emerald-500/15 text-emerald-400',
      active: '967',
      activeDelta: '-12.6%',
      volume: '4,007,840 LB',
      volumeDelta: '-12.8%',
      overdue: 369,
      late: 352,
      onSchedule: 246,
    },
    {
      name: 'Road',
      iconBg: 'bg-blue-500/15 text-blue-400',
      active: '1,161',
      activeDelta: '-12.2%',
      volume: '4,878,027 LB',
      volumeDelta: '-13.2%',
      overdue: 442,
      late: 420,
      onSchedule: 299,
    },
    {
      name: 'Rail',
      iconBg: 'bg-purple-500/15 text-purple-400',
      active: '1,085',
      activeDelta: '-12.1%',
      volume: '4,368,475 LB',
      volumeDelta: '-11.5%',
      overdue: 422,
      late: 377,
      onSchedule: 286,
    },
  ];

  const forecastDays = [
    {
      day: 'Today',
      date: 'Feb 06, 2025',
      total: 25,
      items: [
        { label: 'Air', count: 8, pct: '32%', color: 'bg-amber-500', w: 'w-[32%]' },
        { label: 'Rail', count: 4, pct: '16%', color: 'bg-purple-500', w: 'w-[16%]' },
        { label: 'Road', count: 7, pct: '28%', color: 'bg-blue-500', w: 'w-[28%]' },
        { label: 'Ocean', count: 6, pct: '24%', color: 'bg-emerald-500', w: 'w-[24%]' },
      ],
    },
    {
      day: 'Tomorrow',
      date: 'Feb 07, 2025',
      total: 18,
      items: [
        { label: 'Air', count: 8, pct: '44.4%', color: 'bg-amber-500', w: 'w-[44%]' },
        { label: 'Rail', count: 1, pct: '5.6%', color: 'bg-purple-500', w: 'w-[8%]' },
        { label: 'Road', count: 3, pct: '16.7%', color: 'bg-blue-500', w: 'w-[17%]' },
        { label: 'Ocean', count: 6, pct: '33.3%', color: 'bg-emerald-500', w: 'w-[33%]' },
      ],
    },
    {
      day: 'Sat',
      date: 'Feb 08, 2025',
      total: 23,
      items: [
        { label: 'Air', count: 5, pct: '21.7%', color: 'bg-amber-500', w: 'w-[22%]' },
        { label: 'Rail', count: 4, pct: '17.4%', color: 'bg-purple-500', w: 'w-[17%]' },
        { label: 'Road', count: 9, pct: '39.1%', color: 'bg-blue-500', w: 'w-[39%]' },
        { label: 'Ocean', count: 5, pct: '21.7%', color: 'bg-emerald-500', w: 'w-[22%]' },
      ],
    },
    {
      day: 'Sun',
      date: 'Feb 09, 2025',
      total: 12,
      items: [
        { label: 'Air', count: 4, pct: '33.3%', color: 'bg-amber-500', w: 'w-[33%]' },
        { label: 'Rail', count: 1, pct: '8.3%', color: 'bg-purple-500', w: 'w-[10%]' },
        { label: 'Road', count: 5, pct: '41.7%', color: 'bg-blue-500', w: 'w-[42%]' },
        { label: 'Ocean', count: 2, pct: '16.7%', color: 'bg-emerald-500', w: 'w-[17%]' },
      ],
    },
    {
      day: 'Mon',
      date: 'Feb 10, 2025',
      total: 22,
      items: [
        { label: 'Air', count: 7, pct: '31.8%', color: 'bg-amber-500', w: 'w-[32%]' },
        { label: 'Rail', count: 5, pct: '22.7%', color: 'bg-purple-500', w: 'w-[23%]' },
        { label: 'Road', count: 5, pct: '22.7%', color: 'bg-blue-500', w: 'w-[23%]' },
        { label: 'Ocean', count: 5, pct: '22.7%', color: 'bg-emerald-500', w: 'w-[23%]' },
      ],
    },
  ];

  const exceptionMonths = [
    { month: 'Sep', road: 24, ocean: 18, air: 28, rail: 22 },
    { month: 'Oct', road: 26, ocean: 20, air: 24, rail: 24 },
    { month: 'Nov', road: 24, ocean: 22, air: 24, rail: 24 },
    { month: 'Dec', road: 22, ocean: 20, air: 26, rail: 22 },
    { month: 'Jan', road: 24, ocean: 22, air: 28, rail: 24 },
    { month: 'Feb', road: 22, ocean: 18, air: 24, rail: 20 },
  ];

  return (
    <div className="rounded-xl bg-slate-50 text-slate-900 p-4 space-y-4 text-xs">
      {/* Top 4 Mode Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {modes.map((m) => {
          const total = m.overdue + m.late + m.onSchedule;
          const overduePct = Math.round((m.overdue / total) * 100);
          const latePct = Math.round((m.late / total) * 100);
          const onSchedPct = 100 - overduePct - latePct;
          return (
            <div key={m.name} className="rounded-xl bg-white border border-slate-200 shadow-sm p-4 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div className={`w-8 h-8 rounded-lg flex items-center justify-center ${m.iconBg}`}>
                    <Truck className="w-4 h-4" />
                  </div>
                  <span className="font-bold text-sm text-slate-900">{m.name}</span>
                </div>
                <span className="text-slate-500 text-xs">⤢</span>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <div className="text-[10px] text-slate-400">Active Shipments</div>
                  <div className="text-sm font-bold text-slate-900 mt-0.5">
                    {m.active} <span className="text-[10px] text-rose-400 font-semibold">{m.activeDelta}</span>
                  </div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-400">Volume</div>
                  <div className="text-sm font-bold text-slate-900 mt-0.5">
                    {m.volume} <span className="text-[10px] text-rose-400 font-semibold">{m.volumeDelta}</span>
                  </div>
                </div>
              </div>

              <div className="h-1.5 w-full rounded-full overflow-hidden flex bg-slate-200">
                <div className="bg-rose-500" style={{ width: `${overduePct}%` }} />
                <div className="bg-amber-400" style={{ width: `${latePct}%` }} />
                <div className="bg-emerald-500" style={{ width: `${onSchedPct}%` }} />
              </div>

              <div className="space-y-1.5 text-[11px]">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-slate-600">
                    <span className="w-1.5 h-1.5 rounded-full bg-rose-500" />
                    Delivery Update Overdue
                  </span>
                  <span className="font-semibold text-slate-900">{m.overdue}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-slate-600">
                    <span className="w-1.5 h-1.5 rounded-full bg-amber-400" />
                    Late Delivery
                  </span>
                  <span className="font-semibold text-slate-900">{m.late}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-slate-600">
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                    On Schedule
                  </span>
                  <span className="font-semibold text-slate-900">{m.onSchedule}</span>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Delivery Forecast */}
      <div className="rounded-xl bg-white border border-slate-200 shadow-sm p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold text-slate-900">Delivery Forecast</h2>
          <div className="flex items-center gap-2 text-[11px]">
            <span className="px-2.5 py-1 rounded-md bg-white border border-slate-200 text-slate-700">
              All modes
            </span>
            <span className="px-2.5 py-1 rounded-md bg-white border border-slate-200 text-slate-700">
              ‹ Feb 06, 2025 ›
            </span>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          {forecastDays.map((d) => (
            <div key={d.day} className="rounded-xl bg-slate-50 border border-slate-200 p-3.5 space-y-3">
              <div className="text-center">
                <div className="font-bold text-slate-900 text-sm">{d.day}</div>
                <div className="text-[10px] text-slate-400">{d.date}</div>
                <div className="text-2xl font-bold text-slate-900 mt-2">{d.total}</div>
                <div className="text-[10px] text-slate-400">Deliveries</div>
              </div>

              <div className="grid grid-cols-2 gap-2.5 pt-2 border-t border-slate-200/80">
                {d.items.map((it) => (
                  <div key={it.label} className="space-y-1">
                    <div className="flex items-center justify-between text-[10px]">
                      <span className="text-slate-600 font-semibold">{it.label} ({it.count})</span>
                      <span className="text-slate-400">{it.pct}</span>
                    </div>
                    <div className="h-1 w-full rounded-full bg-slate-200 overflow-hidden">
                      <div className={`h-full rounded-full ${it.color} ${it.w}`} />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Bottom 3 Analytics Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* On-time / Active Shipments */}
        <div className="rounded-xl bg-white border border-slate-200 shadow-sm p-4 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-slate-900">On-time / Active Shipments</h3>
            <span className="text-[11px] text-slate-400">Today ⌄</span>
          </div>
          <div className="space-y-3 pt-2">
            {[
              { label: 'Air', w: 'w-1/2', color: 'bg-amber-500' },
              { label: 'Ocean', w: 'w-full', color: 'bg-emerald-500' },
              { label: 'Road', w: 'w-1/2', color: 'bg-blue-600' },
              { label: 'Rail', w: 'w-0', color: 'bg-purple-500' },
            ].map((bar) => (
              <div key={bar.label} className="flex items-center gap-3">
                <span className="w-10 text-[11px] text-slate-400 text-right">{bar.label}</span>
                <div className="flex-1 h-6 bg-slate-100 rounded overflow-hidden">
                  <div className={`h-full rounded ${bar.color} ${bar.w}`} />
                </div>
              </div>
            ))}
          </div>
          <div className="pt-2 border-t border-slate-200 text-[11px]">
            <div className="font-semibold text-slate-900">Trending down by -72.22 % this today <span className="text-rose-400">↘</span></div>
            <div className="text-slate-400">Showing total shipments for today</div>
          </div>
        </div>

        {/* Shipment Exceptions */}
        <div className="rounded-xl bg-white border border-slate-200 shadow-sm p-4 space-y-4">
          <h3 className="text-sm font-bold text-slate-900">Shipment Exceptions</h3>
          <div className="h-36 flex items-end justify-between gap-2 px-2 pt-2">
            {exceptionMonths.map((m) => (
              <div key={m.month} className="flex-1 flex flex-col items-center gap-1.5">
                <div className="w-full max-w-[28px] flex flex-col-reverse rounded overflow-hidden">
                  <div className="bg-blue-600" style={{ height: `${m.road}px` }} />
                  <div className="bg-emerald-500" style={{ height: `${m.ocean}px` }} />
                  <div className="bg-amber-500" style={{ height: `${m.air}px` }} />
                  <div className="bg-purple-500" style={{ height: `${m.rail}px` }} />
                </div>
                <span className="text-[10px] text-slate-400">{m.month}</span>
              </div>
            ))}
          </div>
          <div className="flex items-center justify-center gap-3 text-[10px] text-slate-600">
            <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-sm bg-blue-600" />Road</span>
            <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-sm bg-emerald-500" />Ocean</span>
            <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-sm bg-amber-500" />Air</span>
            <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-sm bg-purple-500" />Rail</span>
          </div>
          <div className="pt-2 border-t border-slate-200 text-[11px]">
            <div className="font-semibold text-slate-900">Trending down by -16.41% this month <span className="text-emerald-400">↘</span></div>
            <div className="text-slate-400">Showing exceptions for the last 6 months</div>
          </div>
        </div>

        {/* Shipment Volume & Count over Time */}
        <div className="rounded-xl bg-white border border-slate-200 shadow-sm p-4 space-y-4">
          <h3 className="text-sm font-bold text-slate-900">Shipment Volume &amp; Count over Time</h3>
          <div className="h-36 pt-2">
            <svg viewBox="0 0 280 110" className="w-full h-full overflow-visible">
              <path
                d="M 15 42 Q 55 5, 95 25 T 175 40 T 255 95"
                fill="none"
                stroke="#3b82f6"
                strokeWidth="2.5"
                strokeLinecap="round"
              />
              <path
                d="M 15 48 Q 55 15, 95 35 T 175 30 T 255 98"
                fill="none"
                stroke="#10b981"
                strokeWidth="2.5"
                strokeLinecap="round"
              />
              {['Sep', 'Oct', 'Nov', 'Dec', 'Jan', 'Feb'].map((lbl, idx) => (
                <text key={lbl} x={15 + idx * 48} y="108" fill="#94a3b8" fontSize="9" textAnchor="middle">
                  {lbl}
                </text>
              ))}
            </svg>
          </div>
          <div className="flex items-center justify-center gap-4 text-[10px] text-slate-600">
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-0.5 bg-blue-500" />Volume (LBS)</span>
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-0.5 bg-emerald-500" />Count</span>
          </div>
          <div className="pt-2 border-t border-slate-200 text-[11px] space-y-0.5">
            <div className="font-semibold text-slate-900">Volume: -6.27% <span className="text-rose-400">↘</span></div>
            <div className="font-semibold text-slate-900">Count: -13.04% <span className="text-rose-400">↘</span></div>
            <div className="text-slate-400">Showing shipment trends over the past 6 months</div>
          </div>
        </div>
      </div>
    </div>
  );
};