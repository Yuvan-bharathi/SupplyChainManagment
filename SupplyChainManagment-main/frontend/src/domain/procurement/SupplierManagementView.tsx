import React, { useMemo, useState } from 'react';
import {
  Plus,
  Download,
  RefreshCw,
  Search,
  Users2,
  CheckCircle2,
  Clock,
  ShieldAlert,
  Award,
  AlertTriangle,
  ArrowLeft,
  X,
  ChevronLeft,
  ChevronRight,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

type RegistrationStatus = 'Pending Registration' | 'Under Review' | 'Active' | 'Approved' | 'Conditional' | 'Suspended' | 'Inactive';
type QualificationStatus = 'Not Started' | 'Pending' | 'Qualified' | 'Conditional' | 'Disqualified' | 'Requalification Required';
type CertificationStatus = 'Valid' | 'Expiring Soon' | 'Expired' | 'Missing Documents';

interface CertificateRecord {
  name: string;
  number: string;
  authority: string;
  issueDate: string;
  expiryDate: string;
  verified: boolean;
}

interface SupplierProfile {
  id: string;
  name: string;
  legalName: string;
  type: string;
  category: string;
  contact: string;
  email: string;
  phone: string;
  location: string;
  plant: string;
  gstin: string;
  pan: string;
  materials: string;
  regStatus: RegistrationStatus;
  qualStatus: QualificationStatus;
  certStatus: CertificationStatus;
  rating: number;
  preferred: boolean;
  lastReviewed: string;
  totalPOs: number;
  totalValueInr: number;
  otdPct: number;
  qualityPct: number;
  leadTimeDays: number;
  paymentTerms: string;
  certificates: CertificateRecord[];
  auditLog: Array<{ action: string; user: string; time: string }>;
}

const INITIAL_SUPPLIER_PROFILES: SupplierProfile[] = Array.from({ length: 15 }, (_, i) => {
  const names = [
    'OptoTech Displays Ltd', 'NexGen Circuits Pvt Ltd', 'VoltCore Energy Systems',
    'Lumina Optics India', 'Precision Enclosures Co', 'ABC Components India',
    'ThermoShield Materials', 'Apex PackCorp', 'MetalWorks Forgings',
    'MotionDrive Controls', 'Surya Fasteners Pvt Ltd', 'Kaveri Polymers',
    'Deccan Sheet Metal', 'Vanguard PCB Tech', 'Crescent Logistics & Pack',
  ];
  const cats = [
    'Electronic Components', 'PCB Assemblies', 'Electronic Components',
    'Electronic Components', 'Precision Machined Parts', 'Connectors',
    'Raw Materials', 'Packaging Materials', 'Raw Materials',
    'Industrial Equipment', 'Precision Machined Parts', 'Raw Materials',
    'Precision Machined Parts', 'PCB Assemblies', 'Packaging Materials',
  ];
  const cities = ['Chennai, TN', 'Bengaluru, KA', 'Pune, MH', 'Hyderabad, TG', 'Coimbatore, TN'];
  const plants = ['Chennai Plant', 'Bengaluru Plant', 'Hosur Plant'];
  const regStatuses: RegistrationStatus[] = ['Active', 'Active', 'Approved', 'Under Review', 'Pending Registration', 'Conditional', 'Suspended'];
  const qualStatuses: QualificationStatus[] = ['Qualified', 'Qualified', 'Qualified', 'Pending', 'Not Started', 'Conditional', 'Requalification Required'];
  const certStatuses: CertificationStatus[] = ['Valid', 'Valid', 'Valid', 'Expiring Soon', 'Expired', 'Expiring Soon', 'Missing Documents'];

  const regStatus = regStatuses[i % regStatuses.length];
  const qualStatus = qualStatuses[i % qualStatuses.length];
  const certStatus = certStatuses[i % certStatuses.length];

  return {
    id: `SUP-${String(101 + i)}`,
    name: names[i],
    legalName: `${names[i]} (India)`,
    type: i % 3 === 0 ? 'Manufacturer' : 'Component Supplier',
    category: cats[i],
    contact: ['S. Krishnan', 'R. Mehta', 'A. Verma', 'P. Nair', 'K. Rao'][i % 5],
    email: `procurement@${names[i].toLowerCase().replace(/[^a-z0-9]/g, '')}.com`,
    phone: `+91 98400 ${11200 + i}`,
    location: cities[i % cities.length],
    plant: plants[i % plants.length],
    gstin: `33AABCO${1234 + i}F1Z${(i % 9) + 1}`,
    pan: `AABCO${1234 + i}F`,
    materials: cats[i],
    regStatus,
    qualStatus,
    certStatus,
    rating: Number((4.8 - (i % 5) * 0.3).toFixed(1)),
    preferred: i < 5,
    lastReviewed: `2026-12-0${(i % 8) + 1}`,
    totalPOs: 12 + (i % 8) * 3,
    totalValueInr: 1850000 + i * 420000,
    otdPct: 96 - (i % 5) * 4,
    qualityPct: 99 - (i % 4) * 1.5,
    leadTimeDays: 5 + (i % 6),
    paymentTerms: i % 2 === 0 ? 'Net 30' : 'Net 45',
    certificates: [
      {
        name: 'ISO 9001:2015',
        number: `ISO-9001-${8800 + i}`,
        authority: 'TUV SUD',
        issueDate: '2024-01-15',
        expiryDate: certStatus === 'Expired' ? '2026-11-30' : certStatus === 'Expiring Soon' ? '2026-12-28' : '2027-06-30',
        verified: certStatus === 'Valid',
      },
      {
        name: 'GST Registration',
        number: `GST-${3300 + i}`,
        authority: 'GSTN India',
        issueDate: '2022-04-01',
        expiryDate: '2030-03-31',
        verified: true,
      },
    ],
    auditLog: [
      { action: 'Supplier profile synced', user: 'System', time: '2026-12-08 10:00' },
      { action: `Qualification status: ${qualStatus}`, user: 'Devin Patel', time: '2026-12-05 15:20' },
    ],
  };
});

const regBadge = (s: RegistrationStatus): 'green' | 'blue' | 'orange' | 'red' | 'neutral' => {
  if (s === 'Active' || s === 'Approved') return 'green';
  if (s === 'Under Review' || s === 'Conditional') return 'orange';
  if (s === 'Suspended') return 'red';
  return 'neutral';
};

export const SupplierManagementView: React.FC = () => {
  const [suppliers, setSuppliers] = useState<SupplierProfile[]>(INITIAL_SUPPLIER_PROFILES);
  const [search, setSearch] = useState('');
  const [plantFilter, setPlantFilter] = useState('All');
  const [regFilter, setRegFilter] = useState('All');
  const [qualFilter, setQualFilter] = useState('All');
  const [kpiFilter, setKpiFilter] = useState<'all' | 'active' | 'pending-reg' | 'qual-pending' | 'expiring' | 'review'>('all');
  const [page, setPage] = useState(1);
  const pageSize = 8;

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [regOpen, setRegOpen] = useState(false);
  const [regStep, setRegStep] = useState<1 | 2 | 3 | 4 | 5 | 6>(1);

  // New Supplier Form State
  const [newName, setNewName] = useState('');
  const [newLegal, setNewLegal] = useState('');
  const [newType, setNewType] = useState('Manufacturer');
  const [newCategory, setNewCategory] = useState('Electronic Components');
  const [newGstin, setNewGstin] = useState('');
  const [newContact, setNewContact] = useState('');
  const [newEmail, setNewEmail] = useState('');
  const [newPhone, setNewPhone] = useState('');
  const [newCity, setNewCity] = useState('Chennai, TN');
  const [newPlant, setNewPlant] = useState('Chennai Plant');
  const [newTerms, setNewTerms] = useState('Net 30');

  const [toast, setToast] = useState<string | null>(null);
  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2800);
  };

  const kpis = useMemo(() => ({
    total: suppliers.length,
    active: suppliers.filter((s) => s.regStatus === 'Active' || s.regStatus === 'Approved').length,
    pendingReg: suppliers.filter((s) => s.regStatus === 'Pending Registration').length,
    qualPending: suppliers.filter((s) => s.qualStatus === 'Pending' || s.qualStatus === 'Not Started').length,
    expiring: suppliers.filter((s) => s.certStatus === 'Expiring Soon' || s.certStatus === 'Expired').length,
    underReview: suppliers.filter((s) => s.regStatus === 'Under Review').length,
  }), [suppliers]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return suppliers.filter((s) => {
      if (kpiFilter === 'active' && s.regStatus !== 'Active' && s.regStatus !== 'Approved') return false;
      if (kpiFilter === 'pending-reg' && s.regStatus !== 'Pending Registration') return false;
      if (kpiFilter === 'qual-pending' && s.qualStatus !== 'Pending' && s.qualStatus !== 'Not Started') return false;
      if (kpiFilter === 'expiring' && s.certStatus !== 'Expiring Soon' && s.certStatus !== 'Expired') return false;
      if (kpiFilter === 'review' && s.regStatus !== 'Under Review') return false;

      if (plantFilter !== 'All' && s.plant !== plantFilter) return false;
      if (regFilter !== 'All' && s.regStatus !== regFilter) return false;
      if (qualFilter !== 'All' && s.qualStatus !== qualFilter) return false;
      if (q && !`${s.id} ${s.name} ${s.gstin} ${s.contact} ${s.category}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [suppliers, kpiFilter, plantFilter, regFilter, qualFilter, search]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const paged = filtered.slice((page - 1) * pageSize, page * pageSize);
  const selectedSupplier = suppliers.find((s) => s.id === selectedId) || null;

  const updateSupplier = (id: string, patch: Partial<SupplierProfile>, logAction?: string) => {
    setSuppliers((prev) =>
      prev.map((s) => {
        if (s.id !== id) return s;
        const nextLog = logAction
          ? [{ action: logAction, user: 'Devin Patel', time: '2026-12-10 17:30' }, ...s.auditLog]
          : s.auditLog;
        return { ...s, ...patch, auditLog: nextLog };
      })
    );
    if (logAction) showToast(logAction);
  };

  const handleExport = () => {
    const headers = ['ID', 'Name', 'Category', 'Location', 'GSTIN', 'Registration', 'Qualification', 'Certification', 'Rating'];
    const rows = filtered.map((s) => [s.id, s.name, s.category, s.location, s.gstin, s.regStatus, s.qualStatus, s.certStatus, s.rating]);
    const csv = [headers, ...rows].map((r) => r.join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'supplier-directory.csv';
    a.click();
    URL.revokeObjectURL(url);
    showToast('Exported Supplier Directory CSV.');
  };

  const handleRegisterSubmit = (asDraft: boolean) => {
    const nextId = `SUP-${101 + suppliers.length}`;
    const created: SupplierProfile = {
      id: nextId,
      name: newName.trim() || `New Supplier ${nextId}`,
      legalName: newLegal.trim() || newName.trim() || `New Supplier ${nextId} Pvt Ltd`,
      type: newType,
      category: newCategory,
      contact: newContact || 'Primary Contact',
      email: newEmail || 'contact@supplier.com',
      phone: newPhone || '+91 98000 00000',
      location: newCity,
      plant: newPlant,
      gstin: newGstin || '33AABCN0000F1Z5',
      pan: 'AABCN0000F',
      materials: newCategory,
      regStatus: asDraft ? 'Pending Registration' : 'Under Review',
      qualStatus: 'Not Started',
      certStatus: 'Missing Documents',
      rating: 0,
      preferred: false,
      lastReviewed: '2026-12-10',
      totalPOs: 0,
      totalValueInr: 0,
      otdPct: 0,
      qualityPct: 0,
      leadTimeDays: 7,
      paymentTerms: newTerms,
      certificates: [],
      auditLog: [{ action: asDraft ? 'Saved as Draft' : 'Submitted for Review', user: 'Devin Patel', time: '2026-12-10 17:30' }],
    };
    setSuppliers((prev) => [created, ...prev]);
    setRegOpen(false);
    setRegStep(1);
    showToast(`${created.name} (${created.id}) ${asDraft ? 'saved as draft' : 'submitted for review'}.`);
  };

  // Supplier 360 Profile View
  if (selectedSupplier) {
    return (
      <div className="space-y-4 text-xs">
        {/* Top Header */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSelectedId(null)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 font-medium"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back
            </button>
            <h1 className="text-lg font-bold text-slate-900">
              Supplier: {selectedSupplier.id} - {selectedSupplier.name}
            </h1>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={() => { updateSupplier(selectedSupplier.id, {}, 'Saved & closed profile'); setSelectedId(null); }} className="px-3 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">SAVE &amp; CLOSE</button>
            <button type="button" onClick={() => updateSupplier(selectedSupplier.id, {}, 'Profile changes saved')} className="px-3 py-1.5 rounded-lg bg-violet-100 text-violet-800 font-semibold hover:bg-violet-200">SAVE</button>
            <button type="button" onClick={() => updateSupplier(selectedSupplier.id, { regStatus: 'Under Review' }, 'Information change requested')} className="px-3 py-1.5 rounded-lg bg-slate-900 text-white font-semibold hover:bg-slate-800">REQUEST INFORMATION CHANGE</button>
            <button type="button" onClick={() => showToast(`RFI initiated for ${selectedSupplier.name}`)} className="px-3 py-1.5 rounded-lg bg-slate-800 text-white font-semibold hover:bg-slate-700">CREATE RFI</button>
          </div>
        </div>

        {/* Main 2-Column Layout */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
          {/* Left / Center Main Column */}
          <div className="lg:col-span-8 space-y-4">
            {/* Identity & Onboarding Card */}
            <Card className="p-4 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="text-lg font-bold text-slate-900">{selectedSupplier.name}</div>
                  <div className="text-amber-500 text-xs font-semibold">★★★★☆ <span className="text-violet-600 underline ml-1">Reviews</span></div>
                  <div className="text-[11px] text-slate-400">www.{selectedSupplier.name.toLowerCase().replace(/[^a-z0-9]/g, '')}.com</div>
                </div>
                <Badge variant={regBadge(selectedSupplier.regStatus)}>{selectedSupplier.regStatus}</Badge>
              </div>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-3 pt-2 border-t border-slate-100">
                <div><div className="text-[10px] text-slate-400">Gov&apos;t I.D. # (GSTIN)</div><div className="font-mono font-semibold text-slate-800">{selectedSupplier.gstin}</div></div>
                <div><div className="text-[10px] text-slate-400">Location</div><div className="font-semibold text-slate-800">{selectedSupplier.location}</div></div>
                <div><div className="text-[10px] text-slate-400">Type</div><div className="font-semibold text-slate-800">{selectedSupplier.type}</div></div>
                <div><div className="text-[10px] text-slate-400">Legal Form</div><div className="font-semibold text-slate-800">Private Limited (PVT LTD)</div></div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-2 border-t border-slate-100 items-center">
                <div>
                  <div className="text-xl font-bold text-slate-900">₹{(selectedSupplier.totalValueInr / 100000).toFixed(2)}L</div>
                  <div className="text-[10px] text-violet-600 font-medium">Spend Year-to-Date</div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-500">Overall Risk Level</div>
                  <div className="flex items-center gap-1.5 mt-0.5">
                    <span className={`w-2.5 h-2.5 rounded-full ${selectedSupplier.otdPct >= 90 ? 'bg-emerald-500' : 'bg-amber-500'}`} />
                    <span className="font-semibold text-slate-800">{selectedSupplier.otdPct >= 90 ? 'Low' : 'Medium'}</span>
                  </div>
                </div>
                <div>
                  <div className="flex justify-between text-[10px] text-slate-500 mb-1">
                    <span>Performance</span>
                    <span className="font-bold text-slate-800">{(selectedSupplier.rating * 2).toFixed(1)} / 10</span>
                  </div>
                  <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                    <div className="h-full bg-emerald-500 rounded-full" style={{ width: `${selectedSupplier.rating * 20}%` }} />
                  </div>
                </div>
              </div>

              {/* 4-Step Onboarding / Qualification Checkmarks */}
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3 pt-3 border-t border-slate-100">
                {[
                  { title: 'Registration', sub: 'Onboard Verified', done: true },
                  { title: 'Preparation', sub: 'Gather Information', done: true },
                  { title: 'Qualification', sub: selectedSupplier.qualStatus, done: selectedSupplier.qualStatus === 'Qualified' },
                  { title: 'Active Supplier', sub: 'Onboard Complete', done: selectedSupplier.regStatus === 'Active' || selectedSupplier.regStatus === 'Approved' },
                ].map((st) => (
                  <div key={st.title} className="flex items-start gap-2">
                    <span className={`w-4 h-4 rounded-full flex items-center justify-center text-[10px] font-bold shrink-0 mt-0.5 ${st.done ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-400'}`}>
                      ✓
                    </span>
                    <div>
                      <div className="font-semibold text-slate-800">{st.title}</div>
                      <div className="text-[10px] text-slate-400">{st.sub}</div>
                    </div>
                  </div>
                ))}
              </div>
            </Card>

            {/* 7 Circular KPI Badges */}
            <Card className="p-4">
              <div className="grid grid-cols-4 md:grid-cols-7 gap-3 text-center">
                {[
                  { label: 'Sourcing In Progress', val: 0 },
                  { label: 'Active Contracts', val: 4 },
                  { label: 'Active Items', val: 2 },
                  { label: 'Active Orders', val: selectedSupplier.totalPOs },
                  { label: 'Invoices', val: 2 },
                  { label: 'Exceptions', val: 1 },
                  { label: 'Improvements', val: 1 },
                ].map((c) => (
                  <div key={c.label} className="flex flex-col items-center">
                    <div className="w-11 h-11 rounded-full border-2 border-violet-200 bg-violet-50/40 flex items-center justify-center text-sm font-bold text-slate-900">
                      {c.val}
                    </div>
                    <span className="text-[10px] text-slate-500 mt-1.5 leading-tight">{c.label}</span>
                  </div>
                ))}
              </div>
            </Card>

            {/* Bottom 2 Contact Cards */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Card className="p-4 space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-bold text-slate-900">Supplier Contact(s)</h3>
                  <Badge variant="blue">Primary</Badge>
                </div>
                <div className="text-xs font-semibold text-slate-800">{selectedSupplier.contact}</div>
                <div className="text-[11px] text-slate-500">{selectedSupplier.email}</div>
                <div className="text-[11px] text-slate-500">{selectedSupplier.phone}</div>
              </Card>

              <Card className="p-4 space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-bold text-slate-900">Internal Contact(s)</h3>
                  <Badge variant="neutral">Owner</Badge>
                </div>
                <div className="text-xs font-semibold text-slate-800">Devin Patel</div>
                <div className="text-[11px] text-slate-500">devin.patel@platform.internal</div>
                <div className="text-[11px] text-slate-500">Buyer / Procurement User · {selectedSupplier.plant}</div>
              </Card>
            </div>
          </div>

          {/* Right Analytics Column */}
          <div className="lg:col-span-4 space-y-4">
            <Card className="p-4 space-y-2">
              <h3 className="text-sm font-bold text-slate-900">Spend by Regions</h3>
              <div className="grid grid-cols-12 gap-1 h-24 text-white text-[10px] font-semibold">
                <div className="col-span-6 bg-violet-700 p-2 rounded-sm flex items-center justify-center">South India (58%)</div>
                <div className="col-span-6 grid grid-rows-2 gap-1">
                  <div className="bg-violet-500 p-1.5 rounded-sm flex items-center justify-center">West (26%)</div>
                  <div className="bg-violet-400 p-1.5 rounded-sm flex items-center justify-center">North (16%)</div>
                </div>
              </div>
            </Card>

            <Card className="p-4 space-y-2">
              <h3 className="text-sm font-bold text-slate-900">Spend by Commodity</h3>
              <div className="flex items-center justify-center py-1">
                <svg viewBox="0 0 100 100" className="w-24 h-24 -rotate-90">
                  <circle cx="50" cy="50" r="36" fill="none" stroke="#7C3AED" strokeWidth="16" strokeDasharray="135 226" />
                  <circle cx="50" cy="50" r="36" fill="none" stroke="#A78BFA" strokeWidth="16" strokeDasharray="60 226" strokeDashoffset="-135" />
                  <circle cx="50" cy="50" r="36" fill="none" stroke="#DDD6FE" strokeWidth="16" strokeDasharray="31 226" strokeDashoffset="-195" />
                </svg>
              </div>
              <div className="flex justify-center gap-3 text-[10px] text-slate-500">
                <span>● Electronics</span>
                <span>● PCB</span>
                <span>● Packaging</span>
              </div>
            </Card>

            <Card className="p-4 space-y-2">
              <h3 className="text-sm font-bold text-slate-900">Top Items</h3>
              <div className="h-24 flex items-end gap-4 pt-2 border-b border-slate-200 px-4">
                <div className="flex-1 bg-violet-500 rounded-t-sm h-[65%]" title="OLED Module" />
                <div className="flex-1 bg-violet-700 rounded-t-sm h-[92%]" title="PCB Assembly" />
              </div>
              <div className="flex justify-around text-[10px] text-slate-500">
                <span>OLED Module</span>
                <span>PCB Assembly</span>
              </div>
            </Card>
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className="space-y-4 text-xs">
      {/* Header */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Supplier Management</h1>
          <p className="text-xs text-slate-500 mt-0.5">Manage supplier registration, qualifications, compliance, and performance.</p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => showToast('Supplier directory refreshed.')} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          <button type="button" onClick={handleExport} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <Download className="w-3.5 h-3.5" /> Export Suppliers
          </button>
          <button type="button" onClick={() => { setRegOpen(true); setRegStep(1); }} className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">
            <Plus className="w-3.5 h-3.5" /> Register New Supplier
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
          { key: 'all' as const, label: 'Total Suppliers', val: kpis.total, sub: 'Registered vendors', icon: Users2 },
          { key: 'active' as const, label: 'Active / Approved', val: kpis.active, sub: 'Eligible for POs', icon: CheckCircle2 },
          { key: 'pending-reg' as const, label: 'Pending Registration', val: kpis.pendingReg, sub: 'Draft / incomplete', icon: Clock },
          { key: 'qual-pending' as const, label: 'Qualification Pending', val: kpis.qualPending, sub: 'Awaiting audit', icon: Award },
          { key: 'expiring' as const, label: 'Certs Expiring Soon', val: kpis.expiring, sub: 'Renewal required', icon: ShieldAlert },
          { key: 'review' as const, label: 'Under Review', val: kpis.underReview, sub: 'Compliance check', icon: AlertTriangle },
        ].map((k) => {
          const Icon = k.icon;
          const active = kpiFilter === k.key;
          return (
            <button
              key={k.key}
              type="button"
              onClick={() => { setKpiFilter(active ? 'all' : k.key); setPage(1); }}
              className={`text-left bg-white rounded-xl border p-3.5 shadow-sm transition-all ${
                active ? 'border-violet-600 ring-2 ring-violet-100' : 'border-slate-200 hover:border-slate-300'
              }`}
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
        <div className="grid grid-cols-1 md:grid-cols-5 gap-2.5">
          <div className="md:col-span-2 relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
            <input
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              placeholder="Search supplier name, ID, GSTIN, contact, category..."
              className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-slate-200 text-xs"
            />
          </div>
          <select value={plantFilter} onChange={(e) => { setPlantFilter(e.target.value); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            <option value="All">All Plants</option>
            <option value="Chennai Plant">Chennai Plant</option>
            <option value="Bengaluru Plant">Bengaluru Plant</option>
            <option value="Hosur Plant">Hosur Plant</option>
          </select>
          <select value={regFilter} onChange={(e) => { setRegFilter(e.target.value); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            <option value="All">All Registration Status</option>
            <option value="Active">Active</option>
            <option value="Approved">Approved</option>
            <option value="Under Review">Under Review</option>
            <option value="Pending Registration">Pending Registration</option>
            <option value="Conditional">Conditional</option>
            <option value="Suspended">Suspended</option>
          </select>
          <button
            type="button"
            onClick={() => { setSearch(''); setPlantFilter('All'); setRegFilter('All'); setQualFilter('All'); setKpiFilter('all'); setPage(1); }}
            className="h-8 px-3 rounded-lg border border-slate-200 text-slate-600 font-medium hover:bg-slate-50"
          >
            Clear Filters
          </button>
        </div>
      </Card>

      {/* Supplier Directory Table */}
      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">Supplier ID</th>
                <th className="py-2 pr-3">Supplier Name</th>
                <th className="py-2 pr-3">Category</th>
                <th className="py-2 pr-3">Primary Contact</th>
                <th className="py-2 pr-3">Location</th>
                <th className="py-2 pr-3">GSTIN</th>
                <th className="py-2 pr-3">Registration</th>
                <th className="py-2 pr-3">Qualification</th>
                <th className="py-2 pr-3">Certification</th>
                <th className="py-2">Rating</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {paged.map((s) => (
                <tr key={s.id} onClick={() => setSelectedId(s.id)} className="cursor-pointer hover:bg-slate-50">
                  <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">{s.id}</td>
                  <td className="py-2.5 pr-3 font-medium text-slate-800">{s.name}</td>
                  <td className="py-2.5 pr-3">{s.category}</td>
                  <td className="py-2.5 pr-3">{s.contact}</td>
                  <td className="py-2.5 pr-3 text-slate-600">{s.location}</td>
                  <td className="py-2.5 pr-3 font-mono text-[11px]">{s.gstin}</td>
                  <td className="py-2.5 pr-3"><Badge variant={regBadge(s.regStatus)}>{s.regStatus}</Badge></td>
                  <td className="py-2.5 pr-3"><Badge variant={s.qualStatus === 'Qualified' ? 'green' : 'orange'}>{s.qualStatus}</Badge></td>
                  <td className="py-2.5 pr-3"><Badge variant={s.certStatus === 'Valid' ? 'green' : s.certStatus === 'Expiring Soon' ? 'orange' : 'red'}>{s.certStatus}</Badge></td>
                  <td className="py-2.5 font-semibold">{s.rating > 0 ? `${s.rating} ★` : '-'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="flex items-center justify-between pt-3 mt-3 border-t border-slate-100 text-xs text-slate-500">
          <span>Showing {filtered.length === 0 ? 0 : (page - 1) * pageSize + 1}–{Math.min(page * pageSize, filtered.length)} of {filtered.length} suppliers</span>
          <div className="flex items-center gap-1.5">
            <button type="button" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronLeft className="w-4 h-4" /></button>
            <span className="px-2 font-medium text-slate-700">Page {page} of {totalPages}</span>
            <button type="button" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronRight className="w-4 h-4" /></button>
          </div>
        </div>
      </Card>

      {/* Register New Supplier 6-Step Modal */}
      {regOpen && (
        <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-lg p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-slate-900">Register New Supplier (Step {regStep} of 6)</h3>
              <button type="button" onClick={() => setRegOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
            </div>

            {regStep === 1 && (
              <div className="grid grid-cols-2 gap-3">
                <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="Supplier Name *" className="col-span-2 h-8 px-2.5 rounded-lg border border-slate-200" />
                <input value={newLegal} onChange={(e) => setNewLegal(e.target.value)} placeholder="Legal Business Name" className="col-span-2 h-8 px-2.5 rounded-lg border border-slate-200" />
                <select value={newType} onChange={(e) => setNewType(e.target.value)} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
                  <option value="Manufacturer">Manufacturer</option>
                  <option value="Component Supplier">Component Supplier</option>
                  <option value="Raw Material Supplier">Raw Material Supplier</option>
                </select>
                <input value={newGstin} onChange={(e) => setNewGstin(e.target.value)} placeholder="GSTIN" className="h-8 px-2.5 rounded-lg border border-slate-200" />
              </div>
            )}

            {regStep === 2 && (
              <div className="grid grid-cols-2 gap-3">
                <input value={newContact} onChange={(e) => setNewContact(e.target.value)} placeholder="Primary Contact Name" className="col-span-2 h-8 px-2.5 rounded-lg border border-slate-200" />
                <input value={newEmail} onChange={(e) => setNewEmail(e.target.value)} placeholder="Email" className="h-8 px-2.5 rounded-lg border border-slate-200" />
                <input value={newPhone} onChange={(e) => setNewPhone(e.target.value)} placeholder="Phone" className="h-8 px-2.5 rounded-lg border border-slate-200" />
              </div>
            )}

            {regStep === 3 && (
              <div className="grid grid-cols-2 gap-3">
                <select value={newCategory} onChange={(e) => setNewCategory(e.target.value)} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
                  <option value="Electronic Components">Electronic Components</option>
                  <option value="PCB Assemblies">PCB Assemblies</option>
                  <option value="Precision Machined Parts">Precision Machined Parts</option>
                  <option value="Packaging Materials">Packaging Materials</option>
                </select>
                <select value={newPlant} onChange={(e) => setNewPlant(e.target.value)} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
                  <option value="Chennai Plant">Chennai Plant</option>
                  <option value="Bengaluru Plant">Bengaluru Plant</option>
                  <option value="Hosur Plant">Hosur Plant</option>
                </select>
              </div>
            )}

            {regStep === 4 && (
              <div className="grid grid-cols-2 gap-3">
                <select value={newTerms} onChange={(e) => setNewTerms(e.target.value)} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
                  <option value="Net 30">Net 30</option>
                  <option value="Net 45">Net 45</option>
                  <option value="Net 60">Net 60</option>
                </select>
                <input value={newCity} onChange={(e) => setNewCity(e.target.value)} placeholder="City, State" className="h-8 px-2.5 rounded-lg border border-slate-200" />
              </div>
            )}

            {regStep === 5 && (
              <div className="p-3 rounded-lg border border-dashed border-slate-300 bg-slate-50 text-center text-slate-500">
                GST Certificate, PAN, and ISO 9001 documents can be uploaded after draft creation.
              </div>
            )}

            {regStep === 6 && (
              <div className="rounded-lg border border-slate-200 p-3 bg-slate-50 space-y-1">
                <div><span className="text-slate-500">Supplier:</span> <span className="font-semibold">{newName || 'New Supplier'}</span></div>
                <div><span className="text-slate-500">Category:</span> <span className="font-semibold">{newCategory}</span></div>
                <div><span className="text-slate-500">Plant:</span> <span className="font-semibold">{newPlant}</span></div>
              </div>
            )}

            <div className="flex justify-between pt-2 border-t border-slate-100">
              <button type="button" disabled={regStep === 1} onClick={() => setRegStep((s) => (s - 1) as 1 | 2 | 3 | 4 | 5 | 6)} className="px-3 py-1.5 rounded-lg border border-slate-200 disabled:opacity-40">Previous</button>
              <div className="flex gap-2">
                {regStep < 6 ? (
                  <button type="button" onClick={() => setRegStep((s) => (s + 1) as 1 | 2 | 3 | 4 | 5 | 6)} className="px-4 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Next</button>
                ) : (
                  <>
                    <button type="button" onClick={() => handleRegisterSubmit(true)} className="px-3 py-1.5 rounded-lg border border-slate-200 font-semibold">Save Draft</button>
                    <button type="button" onClick={() => handleRegisterSubmit(false)} className="px-4 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold">Submit for Review</button>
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
