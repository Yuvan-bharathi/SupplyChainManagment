import React, { useEffect, useState } from 'react';
import {
  Warehouse,
  Users,
  ClipboardCheck,
  Truck,
  Package,
  AlertTriangle,
  Cog,
} from 'lucide-react';
import { fetchOverviewCounts } from './plantHeadService';

interface GaugeProps {
  value: number;
  max: number;
  displayValue: string;
  unit: string;
  color: string;
  minLabel?: string;
  maxLabel?: string;
}

const SemiCircleGauge: React.FC<GaugeProps> = ({
  value,
  max,
  displayValue,
  unit,
  color,
  minLabel = '0',
  maxLabel = String(max),
}) => {
  const pct = Math.min(1, Math.max(0, value / max));
  const r = 34;
  const cx = 44;
  const cy = 42;
  const circumference = Math.PI * r;
  const dashOffset = circumference * (1 - pct);

  return (
    <div className="flex flex-col items-center">
      <div className="relative w-[88px] h-[52px]">
        <svg viewBox="0 0 88 52" className="w-full h-full overflow-visible">
          <path
            d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`}
            fill="none"
            stroke="#E2E8F0"
            strokeWidth="7"
            strokeLinecap="round"
          />
          <path
            d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`}
            fill="none"
            stroke={color}
            strokeWidth="7"
            strokeLinecap="round"
            strokeDasharray={circumference}
            strokeDashoffset={dashOffset}
          />
        </svg>
        <div className="absolute inset-x-0 bottom-0 flex flex-col items-center leading-none">
          <span className="text-[12px] font-bold text-slate-900">{displayValue}</span>
        </div>
      </div>
      <div className="w-[82px] flex justify-between text-[9px] font-semibold text-slate-400 mt-0.5">
        <span>{minLabel}</span>
        <span>{unit}</span>
        <span>{maxLabel}</span>
      </div>
    </div>
  );
};

interface DonutGaugeProps {
  percentage: number;
  color: string;
}

const DonutGauge: React.FC<DonutGaugeProps> = ({ percentage, color }) => {
  const r = 24;
  const c = 2 * Math.PI * r;
  const dashOffset = c * (1 - Math.min(1, Math.max(0, percentage / 100)));

  return (
    <div className="flex flex-col items-center">
      <div className="relative w-16 h-16 flex items-center justify-center">
        <svg viewBox="0 0 64 64" className="w-full h-full -rotate-90">
          <circle
            cx="32"
            cy="32"
            r={r}
            fill="none"
            stroke="#E2E8F0"
            strokeWidth="6"
          />
          <circle
            cx="32"
            cy="32"
            r={r}
            fill="none"
            stroke={color}
            strokeWidth="6"
            strokeLinecap="round"
            strokeDasharray={c}
            strokeDashoffset={dashOffset}
          />
        </svg>
        <span className="absolute text-[11px] font-bold text-slate-900">
          {percentage}%
        </span>
      </div>
      <span className="text-[9px] font-semibold text-slate-400 mt-0.5">%</span>
    </div>
  );
};

export const PlantHeadWarehouseOverviewView: React.FC = () => {
  const [showInbound, setShowInbound] = useState(true);
  const [showOutbound, setShowOutbound] = useState(true);
  const [whCounts, setWhCounts] = useState<Record<string, number> | null>(null);

  useEffect(() => {
    fetchOverviewCounts('warehouse')
      .then((res) => setWhCounts(res.counts))
      .catch(() => {});
  }, []);
  const resourceDepts = [
    { name: 'Inventory Control', count: 41, barPct: 32, color: 'bg-rose-500' },
    { name: 'Order Fulfillment', count: 134, barPct: 88, color: 'bg-indigo-600' },
    { name: 'Putaway', count: 11, barPct: 12, color: 'bg-rose-500' },
    { name: 'Receiving', count: 17, barPct: 18, color: 'bg-rose-500' },
    { name: 'Replenishment', count: 17, barPct: 18, color: 'bg-slate-400' },
  ];

  const departments = [
    {
      name: 'Putaway',
      throughput: 402.62,
      throughputMax: 300,
      throughputColor: '#10B981',
      utilization: 79.5,
      utilizationColor: '#EF4444',
      type: 'inbound',
      pendingLabel: 'Pending Pallets',
      pendingUnits: 18,
      inProgressLabel: 'In Progress',
      inProgressUnits: 94,
    },
    {
      name: 'Receiving',
      throughput: 86.21,
      throughputMax: 300,
      throughputColor: '#EF4444',
      utilization: 71.6,
      utilizationColor: '#EF4444',
      type: 'inbound',
      pendingLabel: 'Pending ASNs',
      pendingUnits: 12,
      inProgressLabel: 'In Progress',
      inProgressUnits: 45,
    },
    {
      name: 'Replenishment',
      throughput: 50.21,
      throughputMax: 300,
      throughputColor: '#EF4444',
      utilization: 84.79,
      utilizationColor: '#10B981',
      type: 'outbound',
      pendingLabel: 'Pending Tasks',
      pendingUnits: 24,
      inProgressLabel: 'In Progress',
      inProgressUnits: 118,
    },
    {
      name: 'Order Fulfillment',
      throughput: 35.15,
      throughputMax: 300,
      throughputColor: '#EF4444',
      utilization: 85.34,
      utilizationColor: '#10B981',
      type: 'outbound',
      pendingLabel: 'Pending Units',
      pendingUnits: 61,
      inProgressLabel: 'In Progress Units',
      inProgressUnits: 605,
    },
  ];

  const visibleDepartments = departments.filter(
    (d) => (d.type === 'inbound' && showInbound) || (d.type === 'outbound' && showOutbound)
  );

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-violet-100 text-violet-700 flex items-center justify-center">
            <Warehouse className="w-4 h-4" />
          </div>
          <h1 className="text-xl font-bold text-slate-900">Warehouse Overview</h1>
          <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">
            FACILITY CONSOLE · READ-ONLY
          </span>
        </div>
      </div>

      {whCounts && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
          <div className="bg-white rounded-xl border border-slate-200 p-3 shadow-sm"><div className="text-slate-500">Warehouses</div><div className="text-lg font-bold text-slate-900">{whCounts.totalWarehouses ?? 2}</div></div>
          <div className="bg-white rounded-xl border border-slate-200 p-3 shadow-sm"><div className="text-slate-500">Confirmed Ready to Ship</div><div className="text-lg font-bold text-emerald-600">{whCounts.confirmedReadyToShip ?? 0}</div></div>
          <div className="bg-white rounded-xl border border-slate-200 p-3 shadow-sm"><div className="text-slate-500">Pending Orders</div><div className="text-lg font-bold text-amber-600">{whCounts.pendingOrders ?? 0}</div></div>
          <div className="bg-white rounded-xl border border-slate-200 p-3 shadow-sm"><div className="text-slate-500">Active Shipments</div><div className="text-lg font-bold text-slate-900">{whCounts.activeShipments ?? 0}</div></div>
        </div>
      )}

      {/* Main Layout */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-stretch">
        {/* Left Column: Resources & Equipment */}
        <div className="xl:col-span-3 flex flex-col gap-4">
          {/* Resources Card */}
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
            <div className="flex items-center justify-between mb-1">
              <div className="flex items-center gap-2">
                <Users className="w-4 h-4 text-violet-600" />
                <h2 className="text-sm font-bold text-slate-800 uppercase tracking-wide">Resources</h2>
              </div>
              <span className="text-[11px] font-bold px-2 py-0.5 rounded-full bg-slate-100 text-slate-700">
                196 ACTIVE
              </span>
            </div>
            <p className="text-[10px] text-slate-400 mb-3">Viewing data for last 24 hours</p>

            <div className="grid grid-cols-2 gap-2.5 mb-3">
              <div className="rounded-lg border border-slate-200 p-2.5 text-center bg-slate-50/50">
                <p className="text-[11px] font-medium text-slate-500">Utilization %</p>
                <p className="text-2xl font-bold text-slate-900 mt-0.5">83%</p>
              </div>
              <div className="rounded-lg border border-slate-200 p-2.5 text-center bg-slate-50/50">
                <p className="text-[11px] font-medium text-slate-500">Throughput %</p>
                <p className="text-2xl font-bold text-amber-600 mt-0.5 flex items-center justify-center gap-1">
                  <AlertTriangle className="w-4 h-4 text-rose-500" />
                  87%
                </p>
              </div>
            </div>

            <p className="text-[10px] font-semibold text-slate-400 text-center mb-2">
              Below Utilization % Goal
            </p>

            <div className="space-y-2 text-xs">
              {resourceDepts.map((dept) => (
                <div key={dept.name} className="grid grid-cols-12 items-center gap-2">
                  <span className="col-span-6 text-slate-600 truncate">{dept.name}</span>
                  <span className="col-span-2 font-bold text-slate-900 text-right">{dept.count}</span>
                  <div className="col-span-4 h-2.5 bg-slate-100 rounded-sm overflow-hidden">
                    <div
                      className={`h-full ${dept.color}`}
                      style={{ width: `${dept.barPct}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Equipment Card */}
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm flex-1 flex flex-col justify-between gap-3">
            <div>
              <h2 className="text-sm font-bold text-slate-800 uppercase tracking-wide">Equipment</h2>
              <p className="text-[10px] text-slate-400">Viewing data for last 24 hours</p>
            </div>

            {/* Goods to Person */}
            <div className="rounded-lg border border-slate-200 p-3 bg-slate-50/40">
              <div className="flex items-center justify-between mb-2">
                <p className="text-[11px] font-bold text-slate-700 uppercase">Goods to Person</p>
                <Cog className="w-4 h-4 text-slate-400" />
              </div>
              <div className="grid grid-cols-2 gap-2 mb-2.5">
                <div className="rounded-md bg-emerald-600 text-white px-2.5 py-1.5 text-center">
                  <div className="text-[10px] opacity-90">Active</div>
                  <div className="text-base font-bold leading-tight">8</div>
                </div>
                <div className="rounded-md bg-slate-100 border border-slate-200 text-slate-700 px-2.5 py-1.5 text-center">
                  <div className="text-[10px] text-slate-500">Inactive</div>
                  <div className="text-base font-bold leading-tight">2</div>
                </div>
              </div>
              <div className="space-y-1 text-[11px] text-slate-600">
                <div className="flex justify-between">
                  <span>Avg. Dwell Time</span>
                  <span className="font-semibold text-slate-900">660:00 min:sec</span>
                </div>
                <div className="flex justify-between">
                  <span>Utilization %</span>
                  <span className="font-semibold text-slate-900">5.99%</span>
                </div>
              </div>
            </div>

            {/* Seedputwall */}
            <div className="rounded-lg border border-slate-200 p-3 bg-slate-50/40">
              <div className="flex items-center justify-between mb-2">
                <p className="text-[11px] font-bold text-slate-700 uppercase">Seedputwall_RG</p>
                <Cog className="w-4 h-4 text-slate-400" />
              </div>
              <div className="grid grid-cols-2 gap-2 mb-2.5">
                <div className="rounded-md bg-emerald-600 text-white px-2.5 py-1.5 text-center">
                  <div className="text-[10px] opacity-90">Active</div>
                  <div className="text-base font-bold leading-tight">4</div>
                </div>
                <div className="rounded-md bg-slate-100 border border-slate-200 text-slate-700 px-2.5 py-1.5 text-center">
                  <div className="text-[10px] text-slate-500">Inactive</div>
                  <div className="text-base font-bold leading-tight">0</div>
                </div>
              </div>
              <div className="space-y-1 text-[11px] text-slate-600">
                <div className="flex justify-between">
                  <span>Avg. Dwell Time</span>
                  <span className="font-semibold text-slate-900">00:00 min:sec</span>
                </div>
                <div className="flex justify-between">
                  <span>Utilization %</span>
                  <span className="font-semibold text-slate-900">0.00%</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Right Main Area */}
        <div className="xl:col-span-9 space-y-4">
          {/* Top 5 KPIs */}
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm flex flex-col justify-between">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>ASN Verified</span>
                <ClipboardCheck className="w-4 h-4 text-violet-600" />
              </div>
              <div className="text-2xl font-bold text-slate-900 mt-2">50</div>
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm flex flex-col justify-between">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>To Be Shipped Today</span>
                <Truck className="w-4 h-4 text-violet-600" />
              </div>
              <div className="text-2xl font-bold text-slate-900 mt-2">1,246</div>
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm flex flex-col justify-between">
              <div className="flex items-center justify-between text-xs font-medium text-slate-500">
                <span>Orders Dropped</span>
                <Package className="w-4 h-4 text-violet-600" />
              </div>
              <div className="text-2xl font-bold text-slate-900 mt-2">14,136</div>
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm flex flex-col items-center">
              <span className="text-xs font-medium text-slate-500 mb-1">Order Throughput</span>
              <SemiCircleGauge
                value={648.66}
                max={300}
                displayValue="648.66"
                unit="Orders/Hr"
                color="#10B981"
                minLabel="0"
                maxLabel="300"
              />
            </div>

            <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm flex flex-col items-center">
              <span className="text-xs font-medium text-slate-500 mb-1">Order Cycle Time</span>
              <SemiCircleGauge
                value={3}
                max={10}
                displayValue="3"
                unit="Hours"
                color="#10B981"
                minLabel="1"
                maxLabel="10"
              />
            </div>
          </div>

          {/* Inbound & Outbound */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Inbound */}
            <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
              <div className="flex items-center justify-between mb-3">
                <h2 className="text-sm font-bold text-slate-800 uppercase tracking-wide">Inbound</h2>
                <span className="text-[10px] text-slate-400">Viewing data for last 30 days</span>
              </div>
              <div className="flex items-center justify-around mb-3 text-center">
                <div>
                  <p className="text-xs text-slate-500 flex items-center justify-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-sky-500" />
                    In Transit
                  </p>
                  <p className="text-xl font-bold text-slate-900">150</p>
                </div>
                <div>
                  <p className="text-xs text-slate-500 flex items-center justify-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-sky-200" />
                    Receiving Started
                  </p>
                  <p className="text-xl font-bold text-slate-900">75</p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-medium text-slate-500 w-8">ASNs</span>
                <div className="flex-1 h-4 bg-slate-100 rounded overflow-hidden flex">
                  <div className="bg-sky-500 h-full" style={{ width: '62.5%' }} />
                  <div className="bg-sky-200 h-full" style={{ width: '31.25%' }} />
                </div>
              </div>
              <div className="flex justify-between text-[10px] text-slate-400 pl-10 mt-1">
                <span>0</span>
                <span>40</span>
                <span>80</span>
                <span>120</span>
                <span>160</span>
                <span>200</span>
                <span>240</span>
              </div>
            </div>

            {/* Outbound */}
            <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
              <div className="flex items-center justify-between mb-3">
                <h2 className="text-sm font-bold text-slate-800 uppercase tracking-wide">Outbound</h2>
                <span className="text-[10px] text-slate-400">Viewing data for last 14 days</span>
              </div>
              <div className="flex items-center justify-around mb-3 text-center">
                <div>
                  <p className="text-xs text-slate-500 flex items-center justify-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-violet-600" />
                    Unallocated Orders
                  </p>
                  <p className="text-xl font-bold text-slate-900">2,225</p>
                </div>
                <div>
                  <p className="text-xs text-slate-500 flex items-center justify-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-violet-400" />
                    Pending Orders
                  </p>
                  <p className="text-xl font-bold text-slate-900">10</p>
                </div>
                <div>
                  <p className="text-xs text-slate-500 flex items-center justify-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-violet-200" />
                    In Progress Orders
                  </p>
                  <p className="text-xl font-bold text-slate-900">62</p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-medium text-slate-500 w-8">Orders</span>
                <div className="flex-1 h-4 bg-slate-100 rounded overflow-hidden flex">
                  <div className="bg-violet-600 h-full" style={{ width: '74.2%' }} />
                  <div className="bg-violet-400 h-full" style={{ width: '0.5%' }} />
                  <div className="bg-violet-200 h-full" style={{ width: '2.1%' }} />
                </div>
              </div>
              <div className="flex justify-between text-[10px] text-slate-400 pl-10 mt-1">
                <span>0</span>
                <span>500</span>
                <span>1000</span>
                <span>1500</span>
                <span>2000</span>
                <span>2500</span>
                <span>3000</span>
              </div>
            </div>
          </div>

          {/* Departments */}
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <span className="text-[11px] text-slate-400">Viewing data for last 24 hours</span>
              <h2 className="text-sm font-bold text-slate-800 uppercase tracking-wide">
                Departments (1–{visibleDepartments.length} of 4)
              </h2>
              <div className="flex items-center gap-3 text-xs text-slate-600">
                <span className="font-medium">View:</span>
                <label className="flex items-center gap-1 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={showInbound}
                    onChange={(e) => setShowInbound(e.target.checked)}
                    className="rounded border-slate-300 text-violet-600 focus:ring-violet-500"
                  />
                  Inbound
                </label>
                <label className="flex items-center gap-1 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={showOutbound}
                    onChange={(e) => setShowOutbound(e.target.checked)}
                    className="rounded border-slate-300 text-violet-600 focus:ring-violet-500"
                  />
                  Outbound
                </label>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {visibleDepartments.map((dept) => (
                <div
                  key={dept.name}
                  className="rounded-lg border border-slate-200 p-3 bg-slate-50/40 flex flex-col justify-between"
                >
                  <p className="text-sm font-bold text-slate-900 text-center pb-2 border-b border-slate-200 mb-3">
                    {dept.name}
                  </p>

                  <div className="grid grid-cols-2 gap-2 items-center">
                    <div className="flex flex-col items-center">
                      <span className="text-[11px] font-medium text-slate-500 mb-1">Throughput</span>
                      <SemiCircleGauge
                        value={dept.throughput}
                        max={dept.throughputMax}
                        displayValue={String(dept.throughput)}
                        unit="Units/Hr"
                        color={dept.throughputColor}
                        minLabel="0"
                        maxLabel="300"
                      />
                    </div>
                    <div className="flex flex-col items-center">
                      <span className="text-[11px] font-medium text-slate-500 mb-1">Utilization %</span>
                      <DonutGauge percentage={dept.utilization} color={dept.utilizationColor} />
                    </div>
                  </div>

                  <div className="mt-2.5 pt-2 border-t border-slate-200 space-y-1.5 text-[11px]">
                    <div className="flex items-center gap-2">
                      <span className="text-slate-600 w-24 shrink-0 truncate">{dept.pendingLabel}</span>
                      <div className="flex-1 h-2 bg-slate-100 rounded-sm overflow-hidden">
                        <div className="h-full bg-violet-500" style={{ width: '24%' }} />
                      </div>
                      <span className="font-bold text-slate-900 w-7 text-right">{dept.pendingUnits}</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-slate-600 w-24 shrink-0 truncate">{dept.inProgressLabel}</span>
                      <div className="flex-1 h-2 bg-slate-100 rounded-sm overflow-hidden">
                        <div className="h-full bg-violet-300" style={{ width: '78%' }} />
                      </div>
                      <span className="font-bold text-slate-900 w-7 text-right">{dept.inProgressUnits}</span>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Dock & Wave Activity */}
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-sm font-bold text-slate-800 uppercase tracking-wide">Dock & Wave Activity</h2>
              <span className="text-[10px] text-slate-400">Live Facility Feed</span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
              <div className="rounded-lg border border-slate-200 p-3 bg-slate-50/40">
                <div className="text-[11px] font-medium text-slate-500">Active Waves</div>
                <div className="text-lg font-bold text-slate-900 mt-0.5">14</div>
                <div className="text-[10px] text-emerald-600 font-medium mt-0.5">12 on schedule · 2 priority</div>
              </div>
              <div className="rounded-lg border border-slate-200 p-3 bg-slate-50/40">
                <div className="text-[11px] font-medium text-slate-500">Dock Doors Occupied</div>
                <div className="text-lg font-bold text-slate-900 mt-0.5">18 / 24</div>
                <div className="text-[10px] text-slate-500 mt-0.5">10 Inbound · 8 Outbound</div>
              </div>
              <div className="rounded-lg border border-slate-200 p-3 bg-slate-50/40">
                <div className="text-[11px] font-medium text-slate-500">Open Exceptions</div>
                <div className="text-lg font-bold text-amber-600 mt-0.5">3</div>
                <div className="text-[10px] text-slate-500 mt-0.5">2 Putaway holds · 1 ASN mismatch</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};