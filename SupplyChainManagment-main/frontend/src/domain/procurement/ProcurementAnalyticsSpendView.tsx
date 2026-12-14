import React, { useMemo, useState } from 'react';
import {
  IndianRupee,
  ShoppingCart,
  FileCheck2,
  AlertTriangle,
  Truck,
  TrendingUp,
  Sparkles,
  ShieldAlert,
  Download,
  RefreshCw,
  Search,
  ChevronLeft,
  ChevronRight,
  X,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

type PlantName = 'Chennai' | 'Bengaluru' | 'Hosur';
type PurchaseType = 'Contract' | 'Standard' | 'Emergency' | 'Off-Contract';
type SavingsStatus = 'Identified' | 'Under Review' | 'Approved' | 'Implemented' | 'Realized';

interface ProcurementTx {
  poNumber: string;
  reqNumber: string;
  supplier: string;
  material: string;
  materialCode: string;
  category: string;
  plant: PlantName;
  contractRef: string;
  purchaseType: PurchaseType;
  qty: number;
  prevUnitPrice: number;
  unitPrice: number;
  poValue: number;
  orderDate: string;
  monthIndex: number; // 0..11
  promisedDate: string;
  deliveryStatus: 'On Time' | 'Delayed' | 'Pending';
  qualityPct: number;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const CATEGORIES = ['Electronic Components', 'Raw Materials', 'PCB Assemblies', 'Packaging Materials', 'Machine Spare Parts', 'Consumables'];
const SUPPLIERS = [
  'OptoTech Displays Ltd', 'NexGen Circuits Pvt Ltd', 'VoltCore Energy Systems',
  'Lumina Optics India', 'Precision Enclosures Co', 'ABC Components India',
  'ThermoShield Materials', 'Apex PackCorp', 'MetalWorks Forgings', 'MotionDrive Controls',
];

const INITIAL_TXS: ProcurementTx[] = Array.from({ length: 100 }, (_, i) => {
  const plants: PlantName[] = ['Chennai', 'Bengaluru', 'Hosur'];
  const pTypes: PurchaseType[] = ['Contract', 'Contract', 'Contract', 'Standard', 'Off-Contract', 'Emergency'];
  const purchaseType = pTypes[i % pTypes.length];
  const cat = CATEGORIES[i % CATEGORIES.length];
  const sup = SUPPLIERS[i % SUPPLIERS.length];
  const qty = 200 + (i % 8) * 150;
  const prevUnitPrice = 250 + (i % 6) * 80;
  const varianceFactor = i % 5 === 0 ? 1.08 : i % 7 === 0 ? 0.96 : 1.0;
  const unitPrice = Math.round(prevUnitPrice * varianceFactor);
  const monthIndex = i % 12;

  return {
    poNumber: `PO-2026-${1001 + i}`,
    reqNumber: `PR-2026-${301 + (i % 40)}`,
    supplier: sup,
    material: `${cat.split(' ')[0]} Module ${10 + (i % 15)}`,
    materialCode: `MAT-${1001 + (i % 50)}`,
    category: cat,
    plant: plants[i % plants.length],
    contractRef: purchaseType === 'Contract' ? `CTR-2026-${101 + (i % 20)}` : '-',
    purchaseType,
    qty,
    prevUnitPrice,
    unitPrice,
    poValue: qty * unitPrice,
    orderDate: `2026-${String(monthIndex + 1).padStart(2, '0')}-${String(5 + (i % 20)).padStart(2, '0')}`,
    monthIndex,
    promisedDate: `2026-${String(monthIndex + 1).padStart(2, '0')}-${String(15 + (i % 12)).padStart(2, '0')}`,
    deliveryStatus: i % 6 === 0 ? 'Delayed' : i % 9 === 0 ? 'Pending' : 'On Time',
    qualityPct: i % 5 === 0 ? 94 : 99,
  };
});

interface SavingsOpp {
  id: string;
  type: string;
  supplier: string;
  material: string;
  plant: PlantName;
  currentSpend: number;
  potentialSavings: number;
  priority: 'High' | 'Medium' | 'Low';
  status: SavingsStatus;
}

const INITIAL_SAVINGS: SavingsOpp[] = [
  { id: 'SAV-01', type: 'Off-Contract Consolidation', supplier: 'ABC Components India', material: 'Connectors', plant: 'Chennai', currentSpend: 1850000, potentialSavings: 240000, priority: 'High', status: 'Identified' },
  { id: 'SAV-02', type: 'Price Renegotiation', supplier: 'VoltCore Energy Systems', material: 'Battery Cell 48V', plant: 'Bengaluru', currentSpend: 3200000, potentialSavings: 380000, priority: 'High', status: 'Under Review' },
  { id: 'SAV-03', type: 'Multi-Plant Volume Tier', supplier: 'OptoTech Displays Ltd', material: 'OLED Display Module', plant: 'Hosur', currentSpend: 4100000, potentialSavings: 310000, priority: 'Medium', status: 'Approved' },
];

export const ProcurementAnalyticsSpendView: React.FC = () => {
  const [plant, setPlant] = useState<'All Plants' | PlantName>('All Plants');
  const [category, setCategory] = useState('All');
  const [supplierFilter, setSupplierFilter] = useState('All');
  const [purchaseType, setPurchaseType] = useState<'All' | PurchaseType>('All');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const pageSize = 8;

  const [savings, setSavings] = useState<SavingsOpp[]>(INITIAL_SAVINGS);
  const [selectedSupplierDrawer, setSelectedSupplierDrawer] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2600);
  };

  const filteredTxs = useMemo(() => {
    const q = search.trim().toLowerCase();
    return INITIAL_TXS.filter((t) => {
      if (plant !== 'All Plants' && t.plant !== plant) return false;
      if (category !== 'All' && t.category !== category) return false;
      if (supplierFilter !== 'All' && t.supplier !== supplierFilter) return false;
      if (purchaseType !== 'All' && t.purchaseType !== purchaseType) return false;
      if (q && !`${t.poNumber} ${t.supplier} ${t.material} ${t.materialCode} ${t.contractRef}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [plant, category, supplierFilter, purchaseType, search]);

  const kpis = useMemo(() => {
    const totalSpend = filteredTxs.reduce((s, t) => s + t.poValue, 0);
    const contractSpend = filteredTxs.filter((t) => t.purchaseType === 'Contract').reduce((s, t) => s + t.poValue, 0);
    const offContractSpend = filteredTxs.filter((t) => t.purchaseType === 'Off-Contract' || t.purchaseType === 'Emergency').reduce((s, t) => s + t.poValue, 0);
    const onTimeCount = filteredTxs.filter((t) => t.deliveryStatus === 'On Time').length;
    const otdPct = filteredTxs.length > 0 ? ((onTimeCount / filteredTxs.length) * 100).toFixed(1) : '0.0';
    const priceImpact = filteredTxs.reduce((s, t) => s + (t.unitPrice - t.prevUnitPrice) * t.qty, 0);
    const potentialSav = savings.reduce((s, x) => s + x.potentialSavings, 0);
    const delayedCount = filteredTxs.filter((t) => t.deliveryStatus === 'Delayed').length;

    return {
      totalSpendCr: (totalSpend / 10000000).toFixed(2),
      poCount: filteredTxs.length,
      contractPct: totalSpend > 0 ? Math.round((contractSpend / totalSpend) * 100) : 0,
      offContractPct: totalSpend > 0 ? Math.round((offContractSpend / totalSpend) * 100) : 0,
      otdPct,
      priceImpactL: (priceImpact / 100000).toFixed(1),
      potentialSavL: (potentialSav / 100000).toFixed(1),
      delayedCount,
    };
  }, [filteredTxs, savings]);

  const monthlySpend = useMemo(() => {
    const totals = Array(12).fill(0);
    filteredTxs.forEach((t) => {
      totals[t.monthIndex] += t.poValue;
    });
    const max = Math.max(1, ...totals);
    return MONTHS.map((m, idx) => ({
      month: m,
      valL: (totals[idx] / 100000).toFixed(1),
      pct: Math.round((totals[idx] / max) * 100),
    }));
  }, [filteredTxs]);

  const categorySpend = useMemo(() => {
    const map: Record<string, number> = {};
    filteredTxs.forEach((t) => {
      map[t.category] = (map[t.category] || 0) + t.poValue;
    });
    const max = Math.max(1, ...Object.values(map));
    return Object.entries(map)
      .sort((a, b) => b[1] - a[1])
      .map(([cat, val]) => ({
        cat,
        valL: (val / 100000).toFixed(1),
        pct: Math.round((val / max) * 100),
      }));
  }, [filteredTxs]);

  const supplierScorecard = useMemo(() => {
    const map: Record<string, { spend: number; pos: number; onTime: number; qualSum: number }> = {};
    filteredTxs.forEach((t) => {
      if (!map[t.supplier]) map[t.supplier] = { spend: 0, pos: 0, onTime: 0, qualSum: 0 };
      map[t.supplier].spend += t.poValue;
      map[t.supplier].pos += 1;
      if (t.deliveryStatus === 'On Time') map[t.supplier].onTime += 1;
      map[t.supplier].qualSum += t.qualityPct;
    });
    return Object.entries(map)
      .map(([name, d]) => {
        const otd = Math.round((d.onTime / Math.max(1, d.pos)) * 100);
        const qual = Math.round(d.qualSum / Math.max(1, d.pos));
        const score = Math.round(otd * 0.5 + qual * 0.5);
        return { name, spend: d.spend, pos: d.pos, otd, qual, score };
      })
      .sort((a, b) => b.spend - a.spend);
  }, [filteredTxs]);

  const totalPages = Math.max(1, Math.ceil(filteredTxs.length / pageSize));
  const pagedTxs = filteredTxs.slice((page - 1) * pageSize, page * pageSize);

  const handleExport = () => {
    const headers = ['PO Number', 'Supplier', 'Material', 'Category', 'Plant', 'Purchase Type', 'PO Value', 'Status'];
    const rows = filteredTxs.map((t) => [t.poNumber, t.supplier, t.material, t.category, t.plant, t.purchaseType, t.poValue, t.deliveryStatus]);
    const csv = [headers, ...rows].map((r) => r.join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'procurement-analytics-spend.csv';
    a.click();
    URL.revokeObjectURL(url);
    showToast('Exported Procurement Analytics & Spend CSV.');
  };

  return (
    <div className="space-y-4 text-xs">
      {/* Header & Global Filters */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold text-slate-900">Procurement Analytics &amp; Spend</h1>
            <p className="text-xs text-slate-500 mt-0.5">Analyze purchasing costs, supplier performance, contract utilization, and procurement savings.</p>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={() => showToast('Analytics recalculated from 100 PO transactions.')} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
              <RefreshCw className="w-3.5 h-3.5" /> Refresh
            </button>
            <button type="button" onClick={handleExport} className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">
              <Download className="w-3.5 h-3.5" /> Export Report
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-6 gap-2.5 pt-2 border-t border-slate-100">
          <div className="md:col-span-2 relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
            <input value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} placeholder="Search PO, supplier, material, contract..." className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-slate-200 text-xs" />
          </div>
          <select value={plant} onChange={(e) => { setPlant(e.target.value as 'All Plants' | PlantName); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            <option value="All Plants">All Plants</option>
            <option value="Chennai">Chennai</option>
            <option value="Bengaluru">Bengaluru</option>
            <option value="Hosur">Hosur</option>
          </select>
          <select value={category} onChange={(e) => { setCategory(e.target.value); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            <option value="All">All Categories</option>
            {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <select value={purchaseType} onChange={(e) => { setPurchaseType(e.target.value as 'All' | PurchaseType); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            <option value="All">All Purchase Types</option>
            <option value="Contract">Contract</option>
            <option value="Standard">Standard</option>
            <option value="Off-Contract">Off-Contract</option>
            <option value="Emergency">Emergency</option>
          </select>
          <button type="button" onClick={() => { setPlant('All Plants'); setCategory('All'); setSupplierFilter('All'); setPurchaseType('All'); setSearch(''); setPage(1); }} className="h-8 px-3 rounded-lg border border-slate-200 text-slate-600 font-medium hover:bg-slate-50">
            Clear All Filters
          </button>
        </div>
      </div>

      {toast && (
        <div className="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 font-medium">
          {toast}
        </div>
      )}

      {/* 8 KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {[
          { label: 'Total Procurement Spend', val: `₹${kpis.totalSpendCr} Cr`, sub: `${kpis.poCount} filtered POs`, icon: IndianRupee },
          { label: 'Contract-Based Spend %', val: `${kpis.contractPct}%`, sub: 'Linked to active contracts', icon: FileCheck2 },
          { label: 'Off-Contract Spend %', val: `${kpis.offContractPct}%`, sub: 'Standard / Emergency POs', icon: AlertTriangle },
          { label: 'Supplier Delivery OTD %', val: `${kpis.otdPct}%`, sub: 'On-time delivery rate', icon: Truck },
          { label: 'Purchase Price Variance', val: `₹${kpis.priceImpactL}L`, sub: 'Net unit price impact', icon: TrendingUp },
          { label: 'Savings Opportunities', val: `₹${kpis.potentialSavL}L`, sub: `${savings.length} active opportunities`, icon: Sparkles },
          { label: 'Active PO Count', val: kpis.poCount, sub: 'In selected scope', icon: ShoppingCart },
          { label: 'Risk Exposure (Delayed)', val: kpis.delayedCount, sub: 'Delayed PO commitments', icon: ShieldAlert },
        ].map((k) => {
          const Icon = k.icon;
          return (
            <Card key={k.label} className="p-3.5">
              <div className="flex items-center justify-between text-[11px] text-slate-500">
                <span>{k.label}</span>
                <Icon className="w-4 h-4 text-violet-600" />
              </div>
              <div className="text-2xl font-bold text-slate-900 mt-1">{k.val}</div>
              <div className="text-[10px] text-slate-400 mt-0.5">{k.sub}</div>
            </Card>
          );
        })}
      </div>

      {/* Spend Overview Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-7 p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Monthly Procurement Spend Trend (₹ Lakhs)</h2>
          <div className="h-44 flex items-end gap-2 pt-4 border-b border-slate-200">
            {monthlySpend.map((m) => (
              <div key={m.month} className="flex-1 flex flex-col items-center gap-1 h-full justify-end">
                <div className="w-full bg-violet-600 rounded-t-sm transition-all" style={{ height: `${Math.max(6, m.pct)}%` }} title={`${m.month}: ₹${m.valL}L`} />
                <span className="text-[10px] text-slate-500">{m.month}</span>
              </div>
            ))}
          </div>
        </Card>

        <Card className="lg:col-span-5 p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Spend by Material Category</h2>
          <div className="space-y-2.5">
            {categorySpend.map((c) => (
              <div key={c.cat} className="space-y-1">
                <div className="flex justify-between text-xs">
                  <span className="font-medium text-slate-700">{c.cat}</span>
                  <span className="font-bold text-slate-900">₹{c.valL}L</span>
                </div>
                <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                  <div className="h-full bg-violet-600 rounded-full" style={{ width: `${c.pct}%` }} />
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {/* Supplier Spend & Scorecard + Savings Opportunities */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-7 p-4 space-y-3 overflow-x-auto">
          <h2 className="text-sm font-bold text-slate-900">Supplier Spend &amp; Performance Scorecard</h2>
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">Supplier</th>
                <th className="py-2 pr-3">Spend</th>
                <th className="py-2 pr-3">POs</th>
                <th className="py-2 pr-3">OTD %</th>
                <th className="py-2 pr-3">Quality %</th>
                <th className="py-2">Score</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {supplierScorecard.slice(0, 6).map((s) => (
                <tr key={s.name} onClick={() => setSelectedSupplierDrawer(s.name)} className="cursor-pointer hover:bg-slate-50">
                  <td className="py-2 pr-3 font-medium text-violet-700">{s.name}</td>
                  <td className="py-2 pr-3 font-semibold">₹{(s.spend / 100000).toFixed(1)}L</td>
                  <td className="py-2 pr-3">{s.pos}</td>
                  <td className="py-2 pr-3">{s.otd}%</td>
                  <td className="py-2 pr-3">{s.qual}%</td>
                  <td className="py-2"><Badge variant={s.score >= 90 ? 'green' : 'orange'}>{s.score}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card className="lg:col-span-5 p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Savings &amp; Opportunity Analysis</h2>
          <div className="space-y-2.5">
            {savings.map((sav) => (
              <div key={sav.id} className="p-2.5 rounded-lg border border-slate-200 bg-slate-50 space-y-1">
                <div className="flex justify-between items-center">
                  <span className="font-semibold text-slate-800">{sav.type}</span>
                  <Badge variant={sav.status === 'Approved' || sav.status === 'Realized' ? 'green' : 'blue'}>{sav.status}</Badge>
                </div>
                <div className="text-[11px] text-slate-600">{sav.supplier} · {sav.material} ({sav.plant})</div>
                <div className="flex justify-between items-center pt-1">
                  <span className="font-bold text-emerald-700">Est. Savings: ₹{(sav.potentialSavings / 100000).toFixed(2)}L</span>
                  {sav.status !== 'Realized' && (
                    <button
                      type="button"
                      onClick={() => {
                        const next: SavingsStatus = sav.status === 'Identified' ? 'Under Review' : sav.status === 'Under Review' ? 'Approved' : 'Realized';
                        setSavings((prev) => prev.map((x) => (x.id === sav.id ? { ...x, status: next } : x)));
                        showToast(`${sav.id} moved to ${next}.`);
                      }}
                      className="px-2 py-0.5 rounded bg-violet-600 text-white text-[10px] font-semibold"
                    >
                      Advance Stage
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {/* Detailed Procurement Transaction Register */}
      <Card className="p-4 space-y-3">
        <h2 className="text-sm font-bold text-slate-900">Procurement Transaction Register ({filteredTxs.length})</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">PO Number</th>
                <th className="py-2 pr-3">Supplier</th>
                <th className="py-2 pr-3">Material</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Contract</th>
                <th className="py-2 pr-3">Type</th>
                <th className="py-2 pr-3">PO Value</th>
                <th className="py-2">Delivery</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {pagedTxs.map((t) => (
                <tr key={t.poNumber} className="hover:bg-slate-50">
                  <td className="py-2 pr-3 font-mono font-semibold text-violet-700">{t.poNumber}</td>
                  <td className="py-2 pr-3 font-medium text-slate-800">{t.supplier}</td>
                  <td className="py-2 pr-3">{t.material}</td>
                  <td className="py-2 pr-3">{t.plant}</td>
                  <td className="py-2 pr-3 font-mono text-slate-500">{t.contractRef}</td>
                  <td className="py-2 pr-3"><Badge variant={t.purchaseType === 'Contract' ? 'green' : t.purchaseType === 'Emergency' ? 'red' : 'neutral'}>{t.purchaseType}</Badge></td>
                  <td className="py-2 pr-3 font-semibold">₹{t.poValue.toLocaleString()}</td>
                  <td className="py-2"><Badge variant={t.deliveryStatus === 'On Time' ? 'green' : t.deliveryStatus === 'Delayed' ? 'red' : 'orange'}>{t.deliveryStatus}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-xs text-slate-500">
          <span>Page {page} of {totalPages}</span>
          <div className="flex gap-1.5">
            <button type="button" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronLeft className="w-4 h-4" /></button>
            <button type="button" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronRight className="w-4 h-4" /></button>
          </div>
        </div>
      </Card>

      {/* Supplier Analytics Drawer */}
      {selectedSupplierDrawer && (
        <div className="fixed inset-y-0 right-0 w-full max-w-md bg-white border-l border-slate-200 shadow-2xl z-50 flex flex-col">
          <div className="p-4 border-b border-slate-200 flex items-center justify-between">
            <h3 className="text-base font-bold text-slate-900">{selectedSupplierDrawer}</h3>
            <button type="button" onClick={() => setSelectedSupplierDrawer(null)} className="p-1.5 rounded-lg hover:bg-slate-100"><X className="w-4 h-4" /></button>
          </div>
          <div className="p-4 space-y-3 text-xs">
            <p className="text-slate-600">Filtered POs for this supplier: {filteredTxs.filter((t) => t.supplier === selectedSupplierDrawer).length}</p>
            <button
              type="button"
              onClick={() => {
                setSupplierFilter(selectedSupplierDrawer);
                setSelectedSupplierDrawer(null);
                setPage(1);
              }}
              className="px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold"
            >
              Filter Dashboard by Supplier
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
