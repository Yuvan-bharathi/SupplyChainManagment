import React, { useMemo, useState } from 'react';
import {
  FileCheck2,
  CheckCircle2,
  Clock,
  AlertTriangle,
  IndianRupee,
  TrendingUp,
  Search,
  Download,
  RefreshCw,
  Plus,
  X,
  ChevronLeft,
  ChevronRight,
  ShoppingCart,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

type ContractStatus =
  | 'Draft'
  | 'Pending Approval'
  | 'Active'
  | 'On Hold'
  | 'Expiring Soon'
  | 'Expired'
  | 'Closed';

type ContractType =
  | 'Fixed Price'
  | 'Blanket Purchase Agreement'
  | 'Quantity Agreement'
  | 'Value Agreement'
  | 'Framework Agreement';

interface ContractRecord {
  contractNumber: string;
  name: string;
  supplierName: string;
  type: ContractType;
  materialName: string;
  materialCode: string;
  plant: 'Chennai' | 'Bengaluru' | 'Hosur';
  startDate: string;
  endDate: string;
  daysRemaining: number;
  unitPriceInr: number;
  contractValueInr: number;
  releasedValueInr: number;
  status: ContractStatus;
  owner: string;
  paymentTerms: string;
  deliveryTerms: string;
  poReleases: Array<{ poNumber: string; date: string; qty: number; valueInr: number; status: string }>;
  auditLog: Array<{ action: string; user: string; date: string }>;
}

const INITIAL_CONTRACTS: ContractRecord[] = Array.from({ length: 20 }, (_, i) => {
  const suppliers = ['OptoTech Displays Ltd', 'NexGen Circuits Pvt Ltd', 'VoltCore Energy Systems', 'Lumina Optics India', 'Precision Enclosures Co'];
  const materials = [
    { code: 'MAT-1001', name: 'OLED Display Module', price: 450 },
    { code: 'MAT-1002', name: 'PCB Assembly', price: 320 },
    { code: 'MAT-1003', name: 'Battery Cell 48V', price: 680 },
    { code: 'MAT-1004', name: 'Camera Module HDR', price: 540 },
    { code: 'MAT-1005', name: 'Aluminum Housing', price: 210 },
  ];
  const types: ContractType[] = ['Fixed Price', 'Blanket Purchase Agreement', 'Quantity Agreement', 'Value Agreement', 'Framework Agreement'];
  const plants: Array<'Chennai' | 'Bengaluru' | 'Hosur'> = ['Chennai', 'Bengaluru', 'Hosur'];
  const statuses: ContractStatus[] = ['Active', 'Active', 'Active', 'Pending Approval', 'Expiring Soon', 'Draft', 'Expired'];
  const mat = materials[i % materials.length];
  const status = statuses[i % statuses.length];
  const contractValueInr = 2500000 + (i % 5) * 1200000;
  const utilPct = status === 'Draft' || status === 'Pending Approval' ? 0 : 0.25 + (i % 6) * 0.12;
  const releasedValueInr = Math.round(contractValueInr * Math.min(0.95, utilPct));
  const daysRemaining = status === 'Expired' ? -15 : status === 'Expiring Soon' ? 22 : 120 + (i % 6) * 30;

  return {
    contractNumber: `CTR-2026-${101 + i}`,
    name: `${mat.name} Annual Supply Agreement`,
    supplierName: suppliers[i % suppliers.length],
    type: types[i % types.length],
    materialName: mat.name,
    materialCode: mat.code,
    plant: plants[i % plants.length],
    startDate: '2026-01-01',
    endDate: status === 'Expired' ? '2026-11-25' : status === 'Expiring Soon' ? '2027-01-02' : '2027-06-30',
    daysRemaining,
    unitPriceInr: mat.price,
    contractValueInr,
    releasedValueInr,
    status,
    owner: ['Devin Patel', 'R. Iyer', 'K. Subramanian'][i % 3],
    paymentTerms: i % 2 === 0 ? 'Net 30' : 'Net 45',
    deliveryTerms: 'DDP Plant',
    poReleases:
      releasedValueInr > 0
        ? [{ poNumber: `PO-2026-${1031 + i}`, date: '2026-12-05', qty: Math.round(releasedValueInr / mat.price), valueInr: releasedValueInr, status: 'Issued' }]
        : [],
    auditLog: [{ action: `Contract initialized (${status})`, user: 'Devin Patel', date: '2026-12-01' }],
  };
});

const statusBadge = (s: ContractStatus): 'green' | 'blue' | 'orange' | 'red' | 'neutral' => {
  if (s === 'Active') return 'green';
  if (s === 'Pending Approval' || s === 'Expiring Soon') return 'orange';
  if (s === 'Expired') return 'red';
  return 'neutral';
};

export const ContractsAgreementsView: React.FC = () => {
  const [contracts, setContracts] = useState<ContractRecord[]>(INITIAL_CONTRACTS);
  const [plant, setPlant] = useState<'All Plants' | 'Chennai' | 'Bengaluru' | 'Hosur'>('All Plants');
  const [statusFilter, setStatusFilter] = useState('All');
  const [search, setSearch] = useState('');
  const [kpiFilter, setKpiFilter] = useState<'all' | 'active' | 'pending' | 'expiring'>('all');
  const [page, setPage] = useState(1);
  const pageSize = 8;

  const [selectedContractNum, setSelectedContractNum] = useState<string | null>(null);
  const [drawerTab, setDrawerTab] = useState<'overview' | 'items' | 'releases' | 'terms' | 'audit'>('overview');

  // Create Contract 4-Step Modal
  const [createOpen, setCreateOpen] = useState(false);
  const [createStep, setCreateStep] = useState<1 | 2 | 3 | 4>(1);
  const [newTitle, setNewTitle] = useState('');
  const [newSupplier, setNewSupplier] = useState('OptoTech Displays Ltd');
  const [newType, setNewType] = useState<ContractType>('Fixed Price');
  const [newPlant, setNewPlant] = useState<'Chennai' | 'Bengaluru' | 'Hosur'>('Chennai');
  const [newMaterial, setNewMaterial] = useState('OLED Display Module');
  const [newPrice, setNewPrice] = useState(450);
  const [newValue, setNewValue] = useState(3000000);

  // PO Release Simulation Modal
  const [releaseOpen, setReleaseOpen] = useState(false);
  const [releaseQty, setReleaseQty] = useState(500);

  const [toast, setToast] = useState<string | null>(null);
  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2800);
  };

  const kpis = useMemo(() => {
    const totalVal = contracts.reduce((s, c) => s + c.contractValueInr, 0);
    const totalRel = contracts.reduce((s, c) => s + c.releasedValueInr, 0);
    return {
      total: contracts.length,
      active: contracts.filter((c) => c.status === 'Active').length,
      pending: contracts.filter((c) => c.status === 'Pending Approval').length,
      expiring: contracts.filter((c) => c.status === 'Expiring Soon' || c.status === 'Expired').length,
      valueCr: (totalVal / 10000000).toFixed(2),
      utilPct: totalVal > 0 ? Math.round((totalRel / totalVal) * 100) : 0,
    };
  }, [contracts]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return contracts.filter((c) => {
      if (kpiFilter === 'active' && c.status !== 'Active') return false;
      if (kpiFilter === 'pending' && c.status !== 'Pending Approval') return false;
      if (kpiFilter === 'expiring' && c.status !== 'Expiring Soon' && c.status !== 'Expired') return false;
      if (plant !== 'All Plants' && c.plant !== plant) return false;
      if (statusFilter !== 'All' && c.status !== statusFilter) return false;
      if (q && !`${c.contractNumber} ${c.name} ${c.supplierName} ${c.materialName}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [contracts, kpiFilter, plant, statusFilter, search]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const paged = filtered.slice((page - 1) * pageSize, page * pageSize);
  const selectedContract = contracts.find((c) => c.contractNumber === selectedContractNum) || null;

  const updateContract = (num: string, patch: Partial<ContractRecord>, logAction?: string) => {
    setContracts((prev) =>
      prev.map((c) => {
        if (c.contractNumber !== num) return c;
        const nextLog = logAction ? [{ action: logAction, user: 'Devin Patel', date: '2026-12-11' }, ...c.auditLog] : c.auditLog;
        return { ...c, ...patch, auditLog: nextLog };
      })
    );
    if (logAction) showToast(logAction);
  };

  const handleCreateContract = (asDraft: boolean) => {
    const nextNum = `CTR-2026-${101 + contracts.length}`;
    const created: ContractRecord = {
      contractNumber: nextNum,
      name: newTitle.trim() || `${newMaterial} Agreement`,
      supplierName: newSupplier,
      type: newType,
      materialName: newMaterial,
      materialCode: 'MAT-1001',
      plant: newPlant,
      startDate: '2026-12-11',
      endDate: '2027-12-10',
      daysRemaining: 365,
      unitPriceInr: newPrice,
      contractValueInr: newValue,
      releasedValueInr: 0,
      status: asDraft ? 'Draft' : 'Pending Approval',
      owner: 'Devin Patel',
      paymentTerms: 'Net 30',
      deliveryTerms: 'DDP Plant',
      poReleases: [],
      auditLog: [{ action: asDraft ? 'Saved as Draft' : 'Submitted for Approval', user: 'Devin Patel', date: '2026-12-11' }],
    };
    setContracts((prev) => [created, ...prev]);
    setCreateOpen(false);
    setCreateStep(1);
    showToast(`${created.contractNumber} ${asDraft ? 'saved as Draft' : 'submitted for Approval'}.`);
  };

  const handleReleasePO = () => {
    if (!selectedContract || releaseQty <= 0) return;
    const relVal = releaseQty * selectedContract.unitPriceInr;
    const remaining = selectedContract.contractValueInr - selectedContract.releasedValueInr;
    if (relVal > remaining) {
      showToast('PO value exceeds remaining contract commitment!');
      return;
    }
    const newPoNum = `PO-2026-${1060 + selectedContract.poReleases.length}`;
    updateContract(
      selectedContract.contractNumber,
      {
        releasedValueInr: selectedContract.releasedValueInr + relVal,
        poReleases: [
          { poNumber: newPoNum, date: '2026-12-11', qty: releaseQty, valueInr: relVal, status: 'Issued' },
          ...selectedContract.poReleases,
        ],
      },
      `Released ${newPoNum} (₹${relVal.toLocaleString()}) against ${selectedContract.contractNumber}`
    );
    setReleaseOpen(false);
  };

  if (selectedContract) {
    const util = Math.round((selectedContract.releasedValueInr / Math.max(1, selectedContract.contractValueInr)) * 100);
    const remaining = selectedContract.contractValueInr - selectedContract.releasedValueInr;
    return (
      <div className="space-y-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSelectedContractNum(null)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 font-medium"
            >
              ← Back to Contracts
            </button>
            <div>
              <div className="text-[11px] font-mono text-violet-700 font-semibold">{selectedContract.contractNumber} · {selectedContract.type}</div>
              <h1 className="text-lg font-bold text-slate-900">{selectedContract.supplierName} — {selectedContract.name}</h1>
            </div>
            <Badge variant={statusBadge(selectedContract.status)}>{selectedContract.status}</Badge>
          </div>
          <div className="flex items-center gap-2">
            {selectedContract.status === 'Pending Approval' && (
              <button type="button" onClick={() => updateContract(selectedContract.contractNumber, { status: 'Active' }, `Approved & Activated ${selectedContract.contractNumber}`)} className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold">Approve &amp; Activate</button>
            )}
            {selectedContract.status === 'Active' && (
              <button type="button" onClick={() => setReleaseOpen(true)} className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">
                <ShoppingCart className="w-3.5 h-3.5" /> Release PO
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <Card className="lg:col-span-6 p-4 space-y-2.5">
            <h2 className="text-sm font-bold text-slate-900">Contract Overview &amp; Utilization</h2>
            <div className="grid grid-cols-2 gap-2.5">
              <div><span className="text-slate-500">Validity:</span> <span className="font-semibold">{selectedContract.startDate} → {selectedContract.endDate}</span></div>
              <div><span className="text-slate-500">Plant / Owner:</span> <span className="font-semibold">{selectedContract.plant} · {selectedContract.owner}</span></div>
              <div><span className="text-slate-500">Contract Value:</span> <span className="font-bold">₹{selectedContract.contractValueInr.toLocaleString()}</span></div>
              <div><span className="text-slate-500">Released Value:</span> <span className="font-bold text-violet-700">₹{selectedContract.releasedValueInr.toLocaleString()}</span></div>
              <div><span className="text-slate-500">Remaining:</span> <span className="font-bold text-emerald-700">₹{remaining.toLocaleString()}</span></div>
              <div><span className="text-slate-500">Utilization:</span> <span className="font-bold">{util}%</span></div>
            </div>
            <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
              <div className="h-full bg-violet-600 rounded-full" style={{ width: `${util}%` }} />
            </div>
          </Card>

          <Card className="lg:col-span-6 p-4 space-y-2.5">
            <h2 className="text-sm font-bold text-slate-900">Contract Items &amp; Commercial Terms</h2>
            <div className="grid grid-cols-2 gap-2.5">
              <div><span className="text-slate-500">Material:</span> <span className="font-semibold">{selectedContract.materialName} ({selectedContract.materialCode})</span></div>
              <div><span className="text-slate-500">Agreed Unit Price:</span> <span className="font-bold">₹{selectedContract.unitPriceInr}</span></div>
              <div><span className="text-slate-500">Payment Terms:</span> <span className="font-medium">{selectedContract.paymentTerms}</span></div>
              <div><span className="text-slate-500">Delivery Terms:</span> <span className="font-medium">{selectedContract.deliveryTerms}</span></div>
            </div>
          </Card>

          <Card className="lg:col-span-6 p-4 space-y-2">
            <h2 className="text-sm font-bold text-slate-900">Purchase Order Releases</h2>
            {selectedContract.poReleases.length === 0 ? (
              <p className="text-slate-400 py-3">No PO releases yet.</p>
            ) : (
              selectedContract.poReleases.map((r) => (
                <div key={r.poNumber} className="p-2.5 rounded-lg border border-slate-200 bg-slate-50 flex justify-between">
                  <div>
                    <div className="font-mono font-semibold text-violet-700">{r.poNumber}</div>
                    <div className="text-[10px] text-slate-400">{r.date} · {r.qty} units</div>
                  </div>
                  <div className="font-bold">₹{r.valueInr.toLocaleString()}</div>
                </div>
              ))
            )}
          </Card>

          <Card className="lg:col-span-6 p-4 space-y-2">
            <h2 className="text-sm font-bold text-slate-900">Activity &amp; Audit History</h2>
            {selectedContract.auditLog.map((a, i) => (
              <div key={i} className="p-2 rounded-lg border border-slate-200 bg-slate-50">
                <div className="font-semibold text-slate-800">{a.action}</div>
                <div className="text-[10px] text-slate-400">{a.user} · {a.date}</div>
              </div>
            ))}
          </Card>
        </div>

        {releaseOpen && (
          <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
            <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-sm p-4 space-y-3">
              <h3 className="text-sm font-bold text-slate-900">Release PO — {selectedContract.contractNumber}</h3>
              <div className="text-xs text-slate-500">Agreed Price: ₹{selectedContract.unitPriceInr} / unit</div>
              <input type="number" min={1} value={releaseQty} onChange={(e) => setReleaseQty(Number(e.target.value))} className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
              <div className="text-xs font-bold text-violet-700">PO Value: ₹{(releaseQty * selectedContract.unitPriceInr).toLocaleString()}</div>
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setReleaseOpen(false)} className="px-3 py-1.5 rounded-lg border border-slate-200">Cancel</button>
                <button type="button" onClick={handleReleasePO} className="px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Create PO Release</button>
              </div>
            </div>
          </div>
        )}
      </div>
    );
  }
  return (
    <div className="space-y-4 text-xs">
      {/* Header */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Contracts &amp; Purchase Agreements</h1>
          <p className="text-xs text-slate-500 mt-0.5">Manage supplier agreements, commercial terms, contract commitments, and renewals.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select value={plant} onChange={(e) => { setPlant(e.target.value as 'All Plants' | 'Chennai' | 'Bengaluru' | 'Hosur'); setPage(1); }} className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white font-medium">
            <option value="All Plants">All Plants</option>
            <option value="Chennai">Chennai</option>
            <option value="Bengaluru">Bengaluru</option>
            <option value="Hosur">Hosur</option>
          </select>
          <button type="button" onClick={() => showToast('Contract register refreshed.')} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          <button type="button" onClick={() => showToast('Exported Contracts CSV.')} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <Download className="w-3.5 h-3.5" /> Export
          </button>
          <button type="button" onClick={() => { setCreateOpen(true); setCreateStep(1); }} className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">
            <Plus className="w-3.5 h-3.5" /> Create Contract
          </button>
        </div>
      </div>

      {toast && (
        <div className="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 font-medium flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4" />
          {toast}
        </div>
      )}

      {/* 6 KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { key: 'all' as const, label: 'Total Contracts', val: kpis.total, sub: 'All agreements', icon: FileCheck2 },
          { key: 'active' as const, label: 'Active Contracts', val: kpis.active, sub: 'Eligible for PO release', icon: CheckCircle2 },
          { key: 'pending' as const, label: 'Pending Approval', val: kpis.pending, sub: 'Awaiting sign-off', icon: Clock },
          { key: 'expiring' as const, label: 'Expiring / Expired', val: kpis.expiring, sub: 'Renewal attention', icon: AlertTriangle },
          { key: 'all' as const, label: 'Contract Value', val: `₹${kpis.valueCr} Cr`, sub: 'Total committed', icon: IndianRupee },
          { key: 'all' as const, label: 'Contract Utilization', val: `${kpis.utilPct}%`, sub: 'Released vs committed', icon: TrendingUp },
        ].map((k) => {
          const Icon = k.icon;
          return (
            <button
              key={k.label}
              type="button"
              onClick={() => { setKpiFilter(k.key); setPage(1); }}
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

      {/* Filters */}
      <Card className="p-3">
        <div className="grid grid-cols-1 md:grid-cols-4 gap-2.5">
          <div className="md:col-span-2 relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
            <input
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              placeholder="Search contract number, supplier, material, or name..."
              className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-slate-200 text-xs"
            />
          </div>
          <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            <option value="All">All Contract Statuses</option>
            <option value="Active">Active</option>
            <option value="Pending Approval">Pending Approval</option>
            <option value="Expiring Soon">Expiring Soon</option>
            <option value="Expired">Expired</option>
            <option value="Draft">Draft</option>
          </select>
          <button
            type="button"
            onClick={() => { setSearch(''); setPlant('All Plants'); setStatusFilter('All'); setKpiFilter('all'); setPage(1); }}
            className="h-8 px-3 rounded-lg border border-slate-200 text-slate-600 font-medium hover:bg-slate-50"
          >
            Clear Filters
          </button>
        </div>
      </Card>

      {/* Contract Register Table */}
      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">Contract #</th>
                <th className="py-2 pr-3">Supplier</th>
                <th className="py-2 pr-3">Type</th>
                <th className="py-2 pr-3">Material</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">End Date</th>
                <th className="py-2 pr-3">Contract Value</th>
                <th className="py-2 pr-3">Utilization</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2">Owner</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {paged.map((c) => {
                const util = Math.round((c.releasedValueInr / Math.max(1, c.contractValueInr)) * 100);
                return (
                  <tr key={c.contractNumber} onClick={() => { setSelectedContractNum(c.contractNumber); setDrawerTab('overview'); }} className="cursor-pointer hover:bg-slate-50">
                    <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">{c.contractNumber}</td>
                    <td className="py-2.5 pr-3 font-medium text-slate-800">{c.supplierName}</td>
                    <td className="py-2.5 pr-3">{c.type}</td>
                    <td className="py-2.5 pr-3">{c.materialName}</td>
                    <td className="py-2.5 pr-3">{c.plant}</td>
                    <td className="py-2.5 pr-3">{c.endDate}</td>
                    <td className="py-2.5 pr-3 font-semibold">₹{(c.contractValueInr / 100000).toFixed(1)}L</td>
                    <td className="py-2.5 pr-3 w-28">
                      <div className="flex items-center gap-1.5">
                        <div className="flex-1 h-1.5 bg-slate-100 rounded-full overflow-hidden">
                          <div className="h-full bg-violet-600" style={{ width: `${util}%` }} />
                        </div>
                        <span className="text-[11px] font-semibold">{util}%</span>
                      </div>
                    </td>
                    <td className="py-2.5 pr-3"><Badge variant={statusBadge(c.status)}>{c.status}</Badge></td>
                    <td className="py-2.5 text-slate-600">{c.owner}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="flex items-center justify-between pt-3 mt-3 border-t border-slate-100 text-xs text-slate-500">
          <span>Page {page} of {totalPages}</span>
          <div className="flex gap-1.5">
            <button type="button" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronLeft className="w-4 h-4" /></button>
            <button type="button" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronRight className="w-4 h-4" /></button>
          </div>
        </div>
      </Card>

      {/* Expiry & Renewal Monitoring */}
      <Card className="p-4 space-y-3">
        <h2 className="text-sm font-bold text-slate-900">Expiry &amp; Renewal Monitoring</h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {contracts.filter((c) => c.daysRemaining <= 90).slice(0, 3).map((c) => (
            <div key={c.contractNumber} className="p-3 rounded-lg border border-slate-200 bg-slate-50 space-y-1.5">
              <div className="flex justify-between items-center">
                <span className="font-mono font-bold text-violet-700">{c.contractNumber}</span>
                <Badge variant={c.daysRemaining < 0 ? 'red' : 'orange'}>
                  {c.daysRemaining < 0 ? 'Expired' : `${c.daysRemaining}d left`}
                </Badge>
              </div>
              <div className="font-semibold text-slate-800">{c.supplierName} — {c.materialName}</div>
              <div className="flex justify-between items-center pt-1">
                <span className="text-[10px] text-slate-400">Owner: {c.owner}</span>
                <button
                  type="button"
                  onClick={() => updateContract(c.contractNumber, { status: 'Active', daysRemaining: 365, endDate: '2027-12-31' }, `Renewed ${c.contractNumber} for 12 months`)}
                  className="px-2 py-0.5 rounded bg-violet-600 text-white text-[11px] font-semibold"
                >
                  Start Renewal
                </button>
              </div>
            </div>
          ))}
        </div>
      </Card>

      {/* Create Contract 4-Step Modal */}
      {createOpen && (
        <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-lg p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-slate-900">Create Contract (Step {createStep} of 4)</h3>
              <button type="button" onClick={() => setCreateOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
            </div>
            {createStep === 1 && (
              <div className="space-y-2.5">
                <input value={newTitle} onChange={(e) => setNewTitle(e.target.value)} placeholder="Contract Title *" className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
                <select value={newType} onChange={(e) => setNewType(e.target.value as ContractType)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                  <option value="Fixed Price">Fixed Price</option>
                  <option value="Blanket Purchase Agreement">Blanket Purchase Agreement</option>
                  <option value="Quantity Agreement">Quantity Agreement</option>
                  <option value="Value Agreement">Value Agreement</option>
                </select>
                <select value={newPlant} onChange={(e) => setNewPlant(e.target.value as 'Chennai' | 'Bengaluru' | 'Hosur')} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                  <option value="Chennai">Chennai</option>
                  <option value="Bengaluru">Bengaluru</option>
                  <option value="Hosur">Hosur</option>
                </select>
              </div>
            )}
            {createStep === 2 && (
              <div className="grid grid-cols-2 gap-2.5">
                <input value={newMaterial} onChange={(e) => setNewMaterial(e.target.value)} placeholder="Material" className="col-span-2 h-8 px-2.5 rounded-lg border border-slate-200" />
                <input type="number" value={newPrice} onChange={(e) => setNewPrice(Number(e.target.value))} placeholder="Agreed Unit Price" className="h-8 px-2.5 rounded-lg border border-slate-200" />
                <input type="number" value={newValue} onChange={(e) => setNewValue(Number(e.target.value))} placeholder="Contract Value (INR)" className="h-8 px-2.5 rounded-lg border border-slate-200" />
              </div>
            )}
            {createStep === 3 && (
              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50 text-slate-600">
                Payment Terms: Net 30 · Delivery: DDP Plant · Auto-renewal: Disabled.
              </div>
            )}
            {createStep === 4 && (
              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50 space-y-1">
                <div><span className="text-slate-500">Title:</span> <span className="font-semibold">{newTitle || `${newMaterial} Agreement`}</span></div>
                <div><span className="text-slate-500">Supplier:</span> <span className="font-semibold">{newSupplier}</span></div>
                <div><span className="text-slate-500">Value:</span> <span className="font-bold text-violet-700">₹{newValue.toLocaleString()}</span></div>
              </div>
            )}
            <div className="flex justify-between pt-2 border-t border-slate-100">
              <button type="button" disabled={createStep === 1} onClick={() => setCreateStep((s) => (s - 1) as 1 | 2 | 3 | 4)} className="px-3 py-1.5 rounded-lg border border-slate-200 disabled:opacity-40">Previous</button>
              <div className="flex gap-2">
                {createStep < 4 ? (
                  <button type="button" onClick={() => setCreateStep((s) => (s + 1) as 1 | 2 | 3 | 4)} className="px-4 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Next</button>
                ) : (
                  <>
                    <button type="button" onClick={() => handleCreateContract(true)} className="px-3 py-1.5 rounded-lg border border-slate-200 font-semibold">Save Draft</button>
                    <button type="button" onClick={() => handleCreateContract(false)} className="px-4 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold">Submit for Approval</button>
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

    </div>
  );
};
