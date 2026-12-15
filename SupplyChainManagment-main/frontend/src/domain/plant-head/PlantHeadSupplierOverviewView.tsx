import React, { useEffect, useState } from 'react';
import { AlertTriangle, BarChart3, CheckCircle2, Clock, PackageX, RefreshCw, Users2 } from 'lucide-react';
import { ComposableMap, Geographies, Geography, Marker } from 'react-simple-maps';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { fetchOverviewCounts } from './plantHeadService';

interface SupplierRow {
  id: string;
  name: string;
  region: string;
  materials: string;
  risk: 'Low' | 'Medium' | 'High';
  leadTimeDays: number;
  reliabilityPct: number;
  otifPct: number;
  latePct: number;
  revRiskPct: number;
  stockoutPct: number;
  score: number;
  openDeliveries: number;
  eta: string;
}

const SUPPLIERS: SupplierRow[] = [
  { id: 'SUP-101', name: 'Bharat Forge', region: 'West India', materials: 'Alloy Steel Bar', risk: 'Low', leadTimeDays: 4, reliabilityPct: 96, otifPct: 96.98, latePct: 3.0, revRiskPct: 4.2, stockoutPct: 1.5, score: 97.5, openDeliveries: 3, eta: '2026-12-18' },
  { id: 'SUP-102', name: 'Precision Fasteners Ltd', region: 'South India', materials: 'Titanium Fasteners', risk: 'High', leadTimeDays: 11, reliabilityPct: 83, otifPct: 85.9, latePct: 14.1, revRiskPct: 18.4, stockoutPct: 6.2, score: 88.9, openDeliveries: 2, eta: '2026-12-21' },
  { id: 'SUP-103', name: 'Apex Castings Co', region: 'North India', materials: 'Aluminum Housing', risk: 'Low', leadTimeDays: 5, reliabilityPct: 95, otifPct: 95.57, latePct: 4.4, revRiskPct: 5.1, stockoutPct: 2.0, score: 96.7, openDeliveries: 4, eta: '2026-12-17' },
  { id: 'SUP-104', name: 'Metro Polymers', region: 'West India', materials: 'Polymer Seals', risk: 'Medium', leadTimeDays: 7, reliabilityPct: 91, otifPct: 94.23, latePct: 5.8, revRiskPct: 8.9, stockoutPct: 3.1, score: 95.4, openDeliveries: 1, eta: '2026-12-19' },
];

type KpiKey = 'otifPct' | 'latePct' | 'revRiskPct' | 'stockoutPct';

export const PlantHeadSupplierOverviewView: React.FC = () => {
  const [kpi, setKpi] = useState<KpiKey>('otifPct');
  const [selected, setSelected] = useState<SupplierRow | null>(null);
  const [counts, setCounts] = useState<Record<string, number> | null>(null);

  useEffect(() => {
    fetchOverviewCounts('suppliers')
      .then((res) => setCounts(res.counts))
      .catch(() => {});
  }, []);

  const kpiCards = [
    { label: 'OTIF Rate', value: counts ? `${counts.otifPct ?? 93.6}%` : '93.6%', sub: 'Read-only aggregate', tone: 'text-rose-600' },
    { label: 'Active Suppliers', value: counts ? String(counts.totalSuppliers ?? 4) : '4', sub: 'Registered vendors', tone: 'text-emerald-600' },
    { label: 'Open POs', value: counts ? String(counts.openPurchaseOrders ?? 0) : '0', sub: 'From live PO stream', tone: 'text-[var(--text-primary)]' },
    { label: 'Delayed / At Risk', value: counts ? String(counts.delayedSuppliers ?? 0) : '0', sub: 'High-risk feasibility', tone: 'text-rose-600' },
    { label: 'Avg Lead Time', value: counts ? `${counts.avgLeadTimeDays ?? 6}d` : '6d', sub: 'Across plants', tone: 'text-[var(--text-muted)]' },
    { label: 'Waste Revenue', value: '₹918.5', sub: 'Waste Qty 368', tone: 'text-[var(--text-muted)]' },
  ];

  if (selected) {
    const scoreVal = Math.round(selected.score);
    const otdVal = selected.reliabilityPct;
    const deliveries = [
      { due: '01/08/26', trans: '20260109_36195_001_235617', ncr: '', delta: -19, mat: '' },
      { due: '01/08/26', trans: '20260109_36196_001_234041', ncr: '', delta: 50, mat: '' },
      { due: '01/08/26', trans: '20260109_36197_002_234665', ncr: '', delta: 17, mat: 'CERT' },
      { due: '01/29/26', trans: '20260130_36265_001_236224', ncr: '', delta: -12, mat: '' },
      { due: '02/09/26', trans: '20260210_36291_001_236065', ncr: '', delta: 1, mat: '' },
      { due: '02/12/26', trans: '20260213_36311_001_236220', ncr: '', delta: 2, mat: '' },
      { due: '02/26/26', trans: '20260227_36336_001_236904', ncr: '', delta: -4, mat: '' },
      { due: '03/19/26', trans: '20260320_36429_001_237685', ncr: '', delta: 0, mat: '' },
    ];
    return (
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Button size="sm" variant="secondary" onClick={() => setSelected(null)}>
              ← Back to Supplier Overview
            </Button>
            <h1 className="text-xl font-bold text-[var(--text-primary)]">
              Supplier Report Card: {selected.name} ({selected.id})
            </h1>
          </div>
          <Button size="sm" variant="primary" onClick={() => window.print()}>
            Print Report Card
          </Button>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 text-xs">
          {/* Left Column (4 cols) */}
          <div className="lg:col-span-4 space-y-4">
            <Card className="p-4 space-y-2.5">
              <div className="flex flex-wrap gap-1.5">
                {['All Years', '2024', '2025', '2026'].map((yr) => (
                  <span
                    key={yr}
                    className={`px-2.5 py-1 rounded text-xs font-medium ${
                      yr === '2026' ? 'bg-purple-600 text-white' : 'border border-[var(--border-subtle)]'
                    }`}
                  >
                    {yr}
                  </span>
                ))}
              </div>
              <div className="text-[11px] text-[var(--text-muted)]">OT Tolerance: <strong>7</strong> days grace period</div>
              <div className="divide-y divide-[var(--border-subtle)]">
                <div className="py-1.5 flex justify-between"><span>Supplier</span><strong>{selected.name}</strong></div>
                <div className="py-1.5 flex justify-between"><span>Period</span><strong>2026</strong></div>
                <div className="py-1.5 flex justify-between"><span>Number of Orders</span><strong>23 (of 76 total)</strong></div>
                <div className="py-1.5 flex justify-between"><span>On-Time %</span><strong className="text-emerald-700">{otdVal}.0%</strong></div>
                <div className="py-1.5 flex justify-between"><span>Non-Conformances</span><strong>0</strong></div>
                <div className="py-1.5 flex justify-between"><span>Rework Lines</span><strong>0</strong></div>
                <div className="py-1.5 flex justify-between"><span>Supplier Risk</span><Badge variant={selected.risk === 'Low' ? 'green' : 'red'}>{selected.risk}</Badge></div>
                <div className="py-1.5 flex justify-between"><span>Material Type</span><strong>{selected.materials}</strong></div>
              </div>
            </Card>

            <Card className="p-4 text-center space-y-1 bg-emerald-50/60 border border-emerald-200">
              <div className="text-[11px] font-semibold uppercase text-emerald-900">Composite Score</div>
              <div className="text-3xl font-bold text-emerald-700">{scoreVal}</div>
              <div className="text-[11px] text-emerald-800">OTD (50) + NCR (30 minus penalty) + Approval (20)</div>
            </Card>

            <Card className="p-4 text-center space-y-2">
              <svg viewBox="0 0 160 90" className="w-40 mx-auto">
                <path d="M 15 80 A 65 65 0 0 1 145 80" fill="none" stroke="#e2e8f0" strokeWidth="14" />
                <path d="M 15 80 A 65 65 0 0 1 55 24" fill="none" stroke="#dc2626" strokeWidth="14" />
                <path d="M 55 24 A 65 65 0 0 1 105 24" fill="none" stroke="#f59e0b" strokeWidth="14" />
                <path d="M 105 24 A 65 65 0 0 1 145 80" fill="none" stroke="#16a34a" strokeWidth="14" />
              </svg>
              <div className="text-2xl font-bold text-emerald-700">{otdVal}.0%</div>
              <div className="text-xs font-medium text-[var(--text-muted)]">On-Time Gauge</div>
            </Card>
          </div>

          {/* Right Column (8 cols): Delivery Details Table */}
          <Card className="lg:col-span-8 p-4 space-y-3">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              Delivery Details (8 recent of 76 total)
            </h2>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs whitespace-nowrap">
                <thead className="border-b border-[var(--border-subtle)] bg-emerald-900 text-white">
                  <tr>
                    <th className="py-2 px-3">DUEDATE</th>
                    <th className="py-2 px-3">PO LINE RECEIPT TRANS</th>
                    <th className="py-2 px-3">NCR</th>
                    <th className="py-2 px-3">DELTAOT</th>
                    <th className="py-2 px-3">MATERIAL/REWORK</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {deliveries.map((d, i) => (
                    <tr key={i} className="hover:bg-[var(--bg-surface-hover)]">
                      <td className="py-2 px-3">{d.due}</td>
                      <td className="py-2 px-3 font-mono">{d.trans}</td>
                      <td className="py-2 px-3">{d.ncr}</td>
                      <td className={`py-2 px-3 font-medium ${d.delta < 0 ? 'bg-rose-100 text-rose-900' : ''}`}>
                        {d.delta}
                      </td>
                      <td className="py-2 px-3">{d.mat}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <Users2 className="w-5 h-5 text-purple-600" />
            <h1 className="text-xl font-bold text-[var(--text-primary)]">Supplier Performance</h1>
            <Badge variant="neutral">Read-Only</Badge>
          </div>
          <p className="text-xs text-[var(--text-muted)] mt-0.5">
            Real-time insights and trends analysis into key supply chain KPIs.
          </p>
        </div>
        <Button size="sm" variant="secondary" onClick={() => setKpi('otifPct')}>
          <RefreshCw className="w-3.5 h-3.5 mr-1" />
          Reset
        </Button>
      </div>

      {/* 6 Top KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        {kpiCards.map((c) => (
          <Card key={c.label} className="p-3.5 text-center space-y-1">
            <div className="text-xs text-[var(--text-muted)]">{c.label}</div>
            <div className="text-xl font-bold text-[var(--text-primary)]">{c.value}</div>
            <div className={`text-[11px] font-medium ${c.tone}`}>{c.sub}</div>
          </Card>
        ))}
      </div>

      {/* Main 2-Column Layout */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 text-xs">
        {/* Left: Select KPI + Horizontal Bar Chart */}
        <Card className="lg:col-span-5 p-4 space-y-4">
          <div>
            <div className="font-semibold text-[var(--text-primary)] mb-2">Select KPI</div>
            <div className="flex flex-wrap gap-1.5">
              {(
                [
                  ['otifPct', 'OTIF Rate'],
                  ['latePct', 'Late Orders'],
                  ['revRiskPct', 'Rev. Risk %'],
                  ['stockoutPct', 'StockOut R.'],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  onClick={() => setKpi(key)}
                  className={`px-2.5 py-1 rounded text-xs font-medium ${
                    kpi === key
                      ? 'bg-purple-600 text-white'
                      : 'border border-[var(--border-subtle)] text-[var(--text-secondary)]'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="space-y-2.5">
            <div className="font-semibold text-[var(--text-primary)]">
              {kpi === 'otifPct' ? 'OTIF Rate vs Target by Supplier' : 'KPI Value by Supplier'}
            </div>
            {SUPPLIERS.map((s) => {
              const val = s[kpi];
              const width = Math.min(100, Math.round(val));
              return (
                <div key={s.id} className="space-y-1">
                  <div className="flex justify-between">
                    <span className="truncate">{s.name}</span>
                    <span className="font-semibold">{val}%</span>
                  </div>
                  <div className="h-3 rounded bg-slate-100 overflow-hidden">
                    <div className="h-full bg-teal-600 rounded" style={{ width: `${width}%` }} />
                  </div>
                </div>
              );
            })}
          </div>
        </Card>

        {/* Right: Supply Score Legend + Scorecard Table */}
        <div className="lg:col-span-7 space-y-4">
          <Card className="p-3 flex flex-wrap items-center gap-3 text-xs">
            <span className="font-semibold text-[var(--text-primary)] inline-flex items-center gap-1.5">
              <BarChart3 className="w-4 h-4 text-purple-600" />
              Supply Score:
            </span>
            <span className="inline-flex items-center gap-1"><CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />OTIF 40%</span>
            <span className="inline-flex items-center gap-1"><Clock className="w-3.5 h-3.5 text-purple-600" />Late Delivery 25%</span>
            <span className="inline-flex items-center gap-1"><PackageX className="w-3.5 h-3.5 text-amber-600" />Stockout 20%</span>
            <span className="inline-flex items-center gap-1"><AlertTriangle className="w-3.5 h-3.5 text-rose-600" />Defect 15%</span>
          </Card>

          <Card className="p-4 space-y-3">
            <div>
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Supplier Performance Scorecard
              </h2>
              <p className="text-[11px] text-[var(--text-muted)]">
                Weighted ranking by OTIF, delivery, stockout, and quality metrics
              </p>
            </div>
            <div>
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
                  <tr>
                    <th className="py-2 pr-2">Supplier</th>
                    <th className="py-2 pr-2">Region</th>
                    <th className="py-2 pr-2">Risk</th>
                    <th className="py-2 pr-2">Lead</th>
                    <th className="py-2 pr-2">Rel. %</th>
                    <th className="py-2 pr-2">Score</th>
                    <th className="py-2">Bar</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {SUPPLIERS.map((s) => (
                    <tr
                      key={s.id}
                      onClick={() => setSelected(s)}
                      className="hover:bg-[var(--bg-surface-hover)] cursor-pointer"
                    >
                      <td className="py-2.5 pr-3 font-medium text-purple-700">{s.name}</td>
                      <td className="py-2.5 pr-3">{s.region}</td>
                      <td className="py-2.5 pr-3">
                        <Badge variant={s.risk === 'Low' ? 'green' : s.risk === 'High' ? 'red' : 'orange'}>
                          {s.risk}
                        </Badge>
                      </td>
                      <td className="py-2.5 pr-3">{s.leadTimeDays}</td>
                      <td className="py-2.5 pr-3">{s.reliabilityPct}%</td>
                      <td className="py-2.5 pr-3 font-semibold">{s.score.toFixed(2)}</td>
                      <td className="py-2.5 w-24">
                        <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                          <div
                            className={`h-full rounded-full ${s.score >= 90 ? 'bg-emerald-600' : 'bg-amber-500'}`}
                            style={{ width: `${Math.min(100, s.score)}%` }}
                          />
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      </div>

      {/* Bottom 2 Charts: Late Deliveries Over Time + Total Orders by Supplier Location */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 text-xs">
        <Card className="lg:col-span-7 p-4 space-y-3">
          <div>
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Late Deliveries Over Time</h2>
            <p className="text-[11px] text-[var(--text-muted)]">Total Late days &amp; No Quality Issues by quarter</p>
          </div>
          <div className="grid grid-cols-4 gap-3 pt-2 items-end h-32">
            {[
              { q: 'Q1 2026', late: 32, noIssues: 5 },
              { q: 'Q2 2026', late: 18, noIssues: 2 },
              { q: 'Q3 2026', late: 44, noIssues: 3 },
              { q: 'Q4 2026', late: 38, noIssues: 6 },
            ].map((d) => (
              <div key={d.q} className="flex flex-col items-center gap-1">
                <span className="text-[11px] text-orange-600 font-medium">{d.noIssues} issues</span>
                <div className="w-10 bg-amber-800 rounded-t" style={{ height: `${d.late * 1.4}px` }} />
                <span className="text-[11px] text-[var(--text-muted)]">{d.q}</span>
              </div>
            ))}
          </div>
          <div className="flex gap-4 text-[11px] text-[var(--text-muted)]">
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-full bg-amber-800" />Total Late days</span>
            <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-full bg-orange-500" />No Quality Issues</span>
          </div>
        </Card>

        <Card className="lg:col-span-5 p-4 space-y-3">
          <div>
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Total Orders</h2>
            <p className="text-[11px] text-[var(--text-muted)]">By supplier location</p>
          </div>
          <div className="relative rounded-lg border border-[var(--border-subtle)] bg-sky-50/70 overflow-hidden h-64">
            <ComposableMap
              projection="geoMercator"
              projectionConfig={{ center: [79, 21.5], scale: 420 }}
              width={360}
              height={240}
              style={{ width: '100%', height: '100%' }}
            >
              <Geographies geography="https://cdn.jsdelivr.net/npm/world-atlas@2/countries-110m.json">
                {({ geographies }) =>
                  geographies.map((geo) => (
                    <Geography
                      key={geo.rsmKey}
                      geography={geo}
                      fill="#f8fafc"
                      stroke="#cbd5e1"
                      strokeWidth={0.75}
                    />
                  ))
                }
              </Geographies>
              {[
                { name: 'West (49%)', coords: [72.8777, 19.076] as [number, number], label: '114K', r: 16 },
                { name: 'North (39%)', coords: [77.209, 28.6139] as [number, number], label: '90K', r: 14 },
                { name: 'South (12%)', coords: [80.2707, 13.0827] as [number, number], label: '27K', r: 11 },
              ].map((m) => (
                <Marker key={m.name} coordinates={m.coords}>
                  <circle r={m.r} fill="#7c2d12" fillOpacity={0.9} stroke="#ea580c" strokeWidth={3} />
                  <text textAnchor="middle" dy={3.5} fill="#ffffff" fontSize={8.5} fontWeight={700}>
                    {m.label}
                  </text>
                  <text textAnchor="middle" y={m.r + 10} fill="#334155" fontSize={8} fontWeight={600}>
                    {m.name}
                  </text>
                </Marker>
              ))}
            </ComposableMap>
          </div>
        </Card>
      </div>
    </div>
  );
};
