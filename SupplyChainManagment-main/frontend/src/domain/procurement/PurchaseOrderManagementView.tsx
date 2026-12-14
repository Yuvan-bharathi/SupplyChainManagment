import React, { useMemo, useState } from 'react';
import {
  Plus,
  Download,
  RefreshCw,
  Search,
  ShoppingCart,
  FileText,
  Clock,
  CheckCircle2,
  AlertTriangle,
  X,
  Send,
  Edit3,
  ChevronLeft,
  ChevronRight,
  ArrowLeft,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import {
  INITIAL_POS,
  INITIAL_REQUISITIONS,
  INITIAL_SUPPLIERS,
  PLANT_OPTIONS,
  PlantFilter,
  PurchaseOrderRecord,
} from './procurementDashboardStore';

type ExtendedPOStatus =
  | PurchaseOrderRecord['status']
  | 'Awaiting Supplier Confirmation'
  | 'Supplier Rejected'
  | 'Change Requested'
  | 'Rejected';

interface POChangeRecord {
  version: number;
  field: string;
  previousValue: string;
  newValue: string;
  changedBy: string;
  date: string;
  status: 'Approved' | 'Pending';
}

interface ManagedPO extends Omit<PurchaseOrderRecord, 'status'> {
  status: ExtendedPOStatus;
  requisitionRef: string;
  unitPriceInr: number;
  deliveryStatus: 'On Track' | 'At Risk' | 'Delayed' | 'Delivered';
  supplierEmail: string;
  supplierContact: string;
  paymentTerms: string;
  changes: POChangeRecord[];
}

const buildInitialManagedPOs = (): ManagedPO[] =>
  INITIAL_POS.map((p, idx) => ({
    ...p,
    status:
      idx % 9 === 0
        ? 'Awaiting Supplier Confirmation'
        : idx % 11 === 0
        ? 'Change Requested'
        : p.status,
    requisitionRef: INITIAL_REQUISITIONS[idx % INITIAL_REQUISITIONS.length].id,
    unitPriceInr: Math.round(p.poValueInr / Math.max(1, p.orderQty)),
    deliveryStatus:
      p.status === 'Fully Received'
        ? 'Delivered'
        : idx % 5 === 0
        ? 'Delayed'
        : idx % 4 === 0
        ? 'At Risk'
        : 'On Track',
    supplierEmail: `orders@${p.supplierName.toLowerCase().replace(/[^a-z0-9]/g, '')}.com`,
    supplierContact: ['S. Krishnan', 'R. Mehta', 'A. Verma', 'P. Nair'][idx % 4],
    paymentTerms: idx % 2 === 0 ? 'Net 30' : 'Net 45',
    changes: [],
  }));

const statusVariant = (s: ExtendedPOStatus): 'green' | 'blue' | 'orange' | 'red' | 'neutral' => {
  if (s === 'Approved' || s === 'Supplier Confirmed' || s === 'Fully Received') return 'green';
  if (s === 'Sent to Supplier' || s === 'Partially Received') return 'blue';
  if (s === 'Pending Approval' || s === 'Awaiting Supplier Confirmation' || s === 'Change Requested') return 'orange';
  if (s === 'Supplier Rejected' || s === 'Rejected' || s === 'Cancelled') return 'red';
  return 'neutral';
};

export const PurchaseOrderManagementView: React.FC = () => {
  const [pos, setPos] = useState<ManagedPO[]>(buildInitialManagedPOs);
  const [search, setSearch] = useState('');
  const [plantFilter, setPlantFilter] = useState<PlantFilter>('All Plants');
  const [supplierFilter, setSupplierFilter] = useState('All');
  const [statusFilter, setStatusFilter] = useState('All');
  const [kpiFilter, setKpiFilter] = useState<'all' | 'draft' | 'pending' | 'confirm' | 'open' | 'delayed'>('all');
  const [page, setPage] = useState(1);
  const pageSize = 8;

  const [selectedPoNumber, setSelectedPoNumber] = useState<string | null>(null);

  // Create PO Wizard
  const [createOpen, setCreateOpen] = useState(false);
  const [createStep, setCreateStep] = useState<1 | 2 | 3 | 4>(1);
  const [sourceType, setSourceType] = useState<'requisition' | 'quotation' | 'manual'>('requisition');
  const [sourceRef, setSourceRef] = useState(INITIAL_REQUISITIONS[0].id);
  const [newSupplier, setNewSupplier] = useState(INITIAL_SUPPLIERS[0].name);
  const [newPlant, setNewPlant] = useState<Exclude<PlantFilter, 'All Plants'>>('Chennai Plant');
  const [newMaterial, setNewMaterial] = useState('OLED Display Module');
  const [newQty, setNewQty] = useState(1000);
  const [newUnitPrice, setNewUnitPrice] = useState(450);
  const [newPromisedDate, setNewPromisedDate] = useState('2026-12-24');

  // Change Request Modal
  const [changeOpen, setChangeOpen] = useState(false);
  const [changeField, setChangeField] = useState('Promised Delivery Date');
  const [changeNewVal, setChangeNewVal] = useState('2026-12-28');
  const [changeReason, setChangeReason] = useState('');

  const [toast, setToast] = useState<string | null>(null);
  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2800);
  };

  const kpis = useMemo(() => {
    return {
      total: pos.length,
      draft: pos.filter((p) => p.status === 'Draft').length,
      pending: pos.filter((p) => p.status === 'Pending Approval').length,
      confirm: pos.filter((p) => p.status === 'Awaiting Supplier Confirmation' || p.status === 'Sent to Supplier').length,
      open: pos.filter((p) => !['Fully Received', 'Closed', 'Cancelled'].includes(p.status)).length,
      delayed: pos.filter((p) => p.deliveryStatus === 'Delayed').length,
    };
  }, [pos]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return pos.filter((p) => {
      if (kpiFilter === 'draft' && p.status !== 'Draft') return false;
      if (kpiFilter === 'pending' && p.status !== 'Pending Approval') return false;
      if (kpiFilter === 'confirm' && p.status !== 'Awaiting Supplier Confirmation' && p.status !== 'Sent to Supplier') return false;
      if (kpiFilter === 'open' && ['Fully Received', 'Closed', 'Cancelled'].includes(p.status)) return false;
      if (kpiFilter === 'delayed' && p.deliveryStatus !== 'Delayed') return false;

      if (plantFilter !== 'All Plants' && p.plant !== plantFilter) return false;
      if (supplierFilter !== 'All' && p.supplierName !== supplierFilter) return false;
      if (statusFilter !== 'All' && p.status !== statusFilter) return false;
      if (q && !`${p.poNumber} ${p.supplierName} ${p.materialName} ${p.requisitionRef}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [pos, kpiFilter, plantFilter, supplierFilter, statusFilter, search]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const paged = filtered.slice((page - 1) * pageSize, page * pageSize);
  const selectedPO = pos.find((p) => p.poNumber === selectedPoNumber) || null;

  const updatePO = (poNumber: string, patch: Partial<ManagedPO>, msg?: string) => {
    setPos((prev) => prev.map((p) => (p.poNumber === poNumber ? { ...p, ...patch } : p)));
    if (msg) showToast(msg);
  };

  const handleExport = () => {
    const headers = ['PO Number', 'Requisition', 'Supplier', 'Material', 'Plant', 'Ordered', 'Received', 'Total INR', 'Status'];
    const rows = filtered.map((p) => [p.poNumber, p.requisitionRef, p.supplierName, p.materialName, p.plant, p.orderQty, p.receivedQty, p.poValueInr, p.status]);
    const csv = [headers, ...rows].map((r) => r.join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'purchase-orders.csv';
    a.click();
    URL.revokeObjectURL(url);
    showToast('Exported Purchase Orders CSV.');
  };

  const handleCreatePO = (asDraft: boolean) => {
    const nextNum = 1056 + pos.length;
    const total = Math.max(1, newQty) * Math.max(0, newUnitPrice);
    const created: ManagedPO = {
      poNumber: `PO-2026-${nextNum}`,
      supplierCode: 'SUP-01',
      supplierName: newSupplier,
      plant: newPlant,
      materialCode: 'MAT-1001',
      materialName: newMaterial,
      category: 'Electronics Components',
      poValueInr: total,
      orderQty: newQty,
      receivedQty: 0,
      poDate: '2026-12-10',
      expectedDeliveryDate: newPromisedDate,
      status: asDraft ? 'Draft' : 'Pending Approval',
      supplierConfirmation: 'Pending',
      risk: 'Low',
      requisitionRef: sourceType === 'requisition' ? sourceRef : 'MANUAL',
      unitPriceInr: newUnitPrice,
      deliveryStatus: 'On Track',
      supplierEmail: `orders@${newSupplier.toLowerCase().replace(/[^a-z0-9]/g, '')}.com`,
      supplierContact: 'S. Krishnan',
      paymentTerms: 'Net 30',
      changes: [],
    };
    setPos((prev) => [created, ...prev]);
    setCreateOpen(false);
    setCreateStep(1);
    showToast(`${created.poNumber} ${asDraft ? 'saved as Draft' : 'submitted for Approval'}.`);
  };

  const handleSubmitChange = () => {
    if (!selectedPO || !changeReason.trim()) return;
    const nextVersion = selectedPO.changes.length + 1;
    const newChange: POChangeRecord = {
      version: nextVersion,
      field: changeField,
      previousValue: changeField === 'Promised Delivery Date' ? selectedPO.expectedDeliveryDate : String(selectedPO.orderQty),
      newValue: changeNewVal,
      changedBy: 'Devin Patel (Buyer)',
      date: '2026-12-10 16:55',
      status: 'Pending',
    };
    updatePO(
      selectedPO.poNumber,
      { status: 'Change Requested', changes: [newChange, ...selectedPO.changes] },
      `Change Request v${nextVersion} logged for ${selectedPO.poNumber}.`
    );
    setChangeOpen(false);
    setChangeReason('');
  };

  if (selectedPO) {
    const pendingQty = Math.max(0, selectedPO.orderQty - selectedPO.receivedQty);
    return (
      <div className="space-y-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSelectedPoNumber(null)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 font-medium"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back to Purchase Orders
            </button>
            <div>
              <div className="text-[11px] font-mono text-violet-700 font-semibold">{selectedPO.poNumber} · {selectedPO.requisitionRef}</div>
              <h1 className="text-lg font-bold text-slate-900">{selectedPO.supplierName}</h1>
            </div>
            <Badge variant={statusVariant(selectedPO.status)}>{selectedPO.status}</Badge>
            <Badge variant={selectedPO.deliveryStatus === 'Delayed' ? 'red' : 'green'}>{selectedPO.deliveryStatus}</Badge>
          </div>
          <div className="flex items-center gap-2">
            {selectedPO.status === 'Pending Approval' && (
              <>
                <button type="button" onClick={() => updatePO(selectedPO.poNumber, { status: 'Approved' }, `${selectedPO.poNumber} approved.`)} className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold">Approve</button>
                <button type="button" onClick={() => updatePO(selectedPO.poNumber, { status: 'Rejected' }, `${selectedPO.poNumber} rejected.`)} className="px-3 py-1.5 rounded-lg bg-rose-50 text-rose-700 font-semibold">Reject</button>
              </>
            )}
            {selectedPO.status === 'Approved' && (
              <button type="button" onClick={() => updatePO(selectedPO.poNumber, { status: 'Awaiting Supplier Confirmation' }, `${selectedPO.poNumber} sent to supplier.`)} className="px-3 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Send to Supplier</button>
            )}
            <button type="button" onClick={() => setChangeOpen(true)} className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 font-semibold">
              <Edit3 className="w-3.5 h-3.5" /> Request Change
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <Card className="lg:col-span-6 p-4 space-y-2.5">
            <h2 className="text-sm font-bold text-slate-900">PO Overview &amp; Order Lines</h2>
            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <div><span className="text-slate-500">Material:</span> <span className="font-semibold text-slate-900">{selectedPO.materialName}</span></div>
              <div><span className="text-slate-500">Plant:</span> <span className="font-semibold text-slate-900">{selectedPO.plant}</span></div>
              <div><span className="text-slate-500">Ordered Qty:</span> <span className="font-semibold">{selectedPO.orderQty.toLocaleString()}</span></div>
              <div><span className="text-slate-500">Received / Pending:</span> <span className="font-semibold">{selectedPO.receivedQty.toLocaleString()} / {pendingQty.toLocaleString()}</span></div>
              <div><span className="text-slate-500">Unit Price:</span> <span className="font-semibold">₹{selectedPO.unitPriceInr.toLocaleString()}</span></div>
              <div><span className="text-slate-500">Total PO Value:</span> <span className="font-bold text-violet-700">₹{selectedPO.poValueInr.toLocaleString()}</span></div>
              <div><span className="text-slate-500">PO Date:</span> <span className="font-medium">{selectedPO.poDate}</span></div>
              <div><span className="text-slate-500">Promised Delivery:</span> <span className="font-medium">{selectedPO.expectedDeliveryDate}</span></div>
            </div>
          </Card>

          <Card className="lg:col-span-6 p-4 space-y-2.5">
            <h2 className="text-sm font-bold text-slate-900">Supplier Communication</h2>
            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <div><span className="text-slate-500">Contact:</span> <span className="font-semibold">{selectedPO.supplierContact}</span></div>
              <div><span className="text-slate-500">Email:</span> <span className="font-medium">{selectedPO.supplierEmail}</span></div>
              <div><span className="text-slate-500">Payment Terms:</span> <span className="font-medium">{selectedPO.paymentTerms}</span></div>
              <div><span className="text-slate-500">Confirmation:</span> <span className="font-semibold">{selectedPO.supplierConfirmation}</span></div>
            </div>
          </Card>

          <Card className="lg:col-span-4 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-slate-900">Lifecycle Timeline</h2>
              <span className="text-[11px] font-semibold text-violet-700 bg-violet-50 px-2 py-0.5 rounded-full">
                {selectedPO.status === 'Fully Received' ? '100%' : selectedPO.status === 'Supplier Confirmed' ? '83%' : selectedPO.status === 'Awaiting Supplier Confirmation' || selectedPO.status === 'Sent to Supplier' ? '67%' : '50%'} Complete
              </span>
            </div>
            <div className="h-1.5 w-full bg-slate-100 rounded-full overflow-hidden">
              <div
                className="h-full bg-violet-600 rounded-full transition-all"
                style={{
                  width:
                    selectedPO.status === 'Fully Received'
                      ? '100%'
                      : selectedPO.status === 'Supplier Confirmed'
                      ? '83%'
                      : selectedPO.status === 'Awaiting Supplier Confirmation' || selectedPO.status === 'Sent to Supplier'
                      ? '67%'
                      : '50%',
                }}
              />
            </div>
            <div className="relative pl-5 space-y-3 before:content-[''] before:absolute before:left-[9px] before:top-2 before:bottom-2 before:w-0.5 before:bg-slate-200">
              {[
                { label: 'Draft Created', done: true, meta: `${selectedPO.poDate} · Buyer` },
                { label: 'Submitted for Approval', done: selectedPO.status !== 'Draft', meta: `${selectedPO.poDate} · Buyer` },
                { label: 'Internal Approval', done: !['Draft', 'Pending Approval', 'Rejected'].includes(selectedPO.status), meta: 'Marcus Vance' },
                { label: 'Sent to Supplier', done: ['Sent to Supplier', 'Awaiting Supplier Confirmation', 'Supplier Confirmed', 'Partially Received', 'Fully Received'].includes(selectedPO.status), meta: selectedPO.supplierEmail },
                { label: 'Supplier Confirmed', done: ['Supplier Confirmed', 'Partially Received', 'Fully Received'].includes(selectedPO.status), meta: selectedPO.supplierContact },
                { label: 'Delivery in Progress', done: ['Partially Received', 'Fully Received'].includes(selectedPO.status), meta: `ETA ${selectedPO.expectedDeliveryDate}` },
              ].map((step) => (
                <div key={step.label} className="relative flex items-start justify-between gap-2">
                  <span
                    className={`absolute -left-5 top-0.5 w-4 h-4 rounded-full border-2 flex items-center justify-center text-[9px] font-bold ${
                      step.done
                        ? 'bg-emerald-500 border-emerald-500 text-white'
                        : 'bg-white border-slate-300 text-slate-400'
                    }`}
                  >
                    {step.done ? '✓' : '•'}
                  </span>
                  <div>
                    <div className={`font-semibold ${step.done ? 'text-slate-900' : 'text-slate-400'}`}>{step.label}</div>
                    <div className="text-[10px] text-slate-400">{step.meta}</div>
                  </div>
                  <span className={`text-[10px] font-semibold px-1.5 py-0.5 rounded ${step.done ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'}`}>
                    {step.done ? 'Done' : 'Pending'}
                  </span>
                </div>
              ))}
            </div>
          </Card>

          <Card className="lg:col-span-4 p-4 space-y-2">
            <h2 className="text-sm font-bold text-slate-900">Change History</h2>
            {selectedPO.changes.length === 0 ? (
              <p className="text-slate-400 py-4">No change requests recorded for this PO.</p>
            ) : (
              selectedPO.changes.map((c) => (
                <div key={c.version} className="p-2 rounded-lg border border-slate-200 bg-slate-50 space-y-0.5">
                  <div className="flex justify-between font-semibold"><span>v{c.version} · {c.field}</span><Badge variant="orange">{c.status}</Badge></div>
                  <div className="text-slate-600">{c.previousValue} → <span className="font-bold text-slate-900">{c.newValue}</span></div>
                </div>
              ))
            )}
          </Card>

          <Card className="lg:col-span-4 p-4 space-y-2">
            <h2 className="text-sm font-bold text-slate-900">Documents</h2>
            {[`${selectedPO.poNumber}.pdf`, 'Supplier_Quotation_Signed.pdf', 'Technical_Spec_RevC.pdf'].map((doc) => (
              <div key={doc} className="p-2 rounded-lg border border-slate-200 bg-slate-50 flex justify-between">
                <span className="font-medium text-slate-800">{doc}</span>
                <span className="text-violet-600 font-semibold">Available</span>
              </div>
            ))}
          </Card>
        </div>

        {changeOpen && (
          <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
            <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-md p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold text-slate-900">Request PO Change — {selectedPO.poNumber}</h3>
                <button type="button" onClick={() => setChangeOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
              </div>
              <select value={changeField} onChange={(e) => setChangeField(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                <option value="Promised Delivery Date">Delivery Date Change</option>
                <option value="Order Quantity">Quantity Change</option>
                <option value="Unit Price">Price Change</option>
              </select>
              <input value={changeNewVal} onChange={(e) => setChangeNewVal(e.target.value)} placeholder="Proposed new value" className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
              <textarea rows={3} value={changeReason} onChange={(e) => setChangeReason(e.target.value)} placeholder="Reason for change..." className="w-full p-2 rounded-lg border border-slate-200" />
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setChangeOpen(false)} className="px-3 py-1.5 rounded-lg border border-slate-200">Cancel</button>
                <button type="button" onClick={handleSubmitChange} className="px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Submit Change</button>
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
          <h1 className="text-xl font-bold text-slate-900">Purchase Order Management</h1>
          <p className="text-xs text-slate-500 mt-0.5">Create, approve, issue, and monitor supplier purchase orders.</p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => showToast('Purchase Order register refreshed.')} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          <button type="button" onClick={handleExport} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <Download className="w-3.5 h-3.5" /> Export
          </button>
          <button type="button" onClick={() => { setCreateOpen(true); setCreateStep(1); }} className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">
            <Plus className="w-3.5 h-3.5" /> Create Purchase Order
          </button>
        </div>
      </div>

      {toast && (
        <div className="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 font-medium flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4" />
          {toast}
        </div>
      )}

      {/* 6 Clickable KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { key: 'all' as const, label: 'Total Purchase Orders', val: kpis.total, sub: 'All POs', icon: ShoppingCart },
          { key: 'draft' as const, label: 'Draft POs', val: kpis.draft, sub: 'Not submitted', icon: FileText },
          { key: 'pending' as const, label: 'Pending Approval', val: kpis.pending, sub: 'Internal review', icon: Clock },
          { key: 'confirm' as const, label: 'Awaiting Confirmation', val: kpis.confirm, sub: 'Supplier response', icon: Send },
          { key: 'open' as const, label: 'Open Orders', val: kpis.open, sub: 'Active pipeline', icon: CheckCircle2 },
          { key: 'delayed' as const, label: 'Delayed POs', val: kpis.delayed, sub: 'Past promised date', icon: AlertTriangle },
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
              placeholder="Search PO Number, Supplier, Material..."
              className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-slate-200 text-xs"
            />
          </div>
          <select value={plantFilter} onChange={(e) => { setPlantFilter(e.target.value as PlantFilter); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            {PLANT_OPTIONS.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <select value={supplierFilter} onChange={(e) => { setSupplierFilter(e.target.value); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            <option value="All">All Suppliers</option>
            {INITIAL_SUPPLIERS.map((s) => <option key={s.code} value={s.name}>{s.name}</option>)}
          </select>
          <button
            type="button"
            onClick={() => { setSearch(''); setPlantFilter('All Plants'); setSupplierFilter('All'); setStatusFilter('All'); setKpiFilter('all'); setPage(1); }}
            className="h-8 px-3 rounded-lg border border-slate-200 text-slate-600 font-medium hover:bg-slate-50"
          >
            Clear Filters
          </button>
        </div>
      </Card>

      {/* Main PO Register */}
      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">PO Number</th>
                <th className="py-2 pr-3">Req. Ref</th>
                <th className="py-2 pr-3">Supplier</th>
                <th className="py-2 pr-3">Material</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Ordered</th>
                <th className="py-2 pr-3">Received</th>
                <th className="py-2 pr-3">Pending</th>
                <th className="py-2 pr-3">Total Value</th>
                <th className="py-2 pr-3">Promised Date</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {paged.map((p) => {
                const pendingQty = Math.max(0, p.orderQty - p.receivedQty);
                return (
                  <tr
                    key={p.poNumber}
                    onClick={() => setSelectedPoNumber(p.poNumber)}
                    className="cursor-pointer hover:bg-slate-50"
                  >
                    <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">{p.poNumber}</td>
                    <td className="py-2.5 pr-3 font-mono text-slate-500">{p.requisitionRef}</td>
                    <td className="py-2.5 pr-3 font-medium text-slate-800">{p.supplierName}</td>
                    <td className="py-2.5 pr-3">{p.materialName}</td>
                    <td className="py-2.5 pr-3 text-slate-600">{p.plant.replace(' Plant', '')}</td>
                    <td className="py-2.5 pr-3">{p.orderQty.toLocaleString()}</td>
                    <td className="py-2.5 pr-3">{p.receivedQty.toLocaleString()}</td>
                    <td className="py-2.5 pr-3 font-semibold">{pendingQty.toLocaleString()}</td>
                    <td className="py-2.5 pr-3 font-semibold">₹{(p.poValueInr / 100000).toFixed(2)}L</td>
                    <td className="py-2.5 pr-3">{p.expectedDeliveryDate}</td>
                    <td className="py-2.5 pr-3"><Badge variant={statusVariant(p.status)}>{p.status}</Badge></td>
                    <td className="py-2.5" onClick={(e) => e.stopPropagation()}>
                      {p.status === 'Draft' && (
                        <button type="button" onClick={() => updatePO(p.poNumber, { status: 'Pending Approval' }, `${p.poNumber} submitted for approval.`)} className="px-2 py-1 rounded bg-violet-600 text-white font-medium">Submit</button>
                      )}
                      {p.status === 'Pending Approval' && (
                        <button type="button" onClick={() => updatePO(p.poNumber, { status: 'Approved' }, `${p.poNumber} approved.`)} className="px-2 py-1 rounded bg-emerald-600 text-white font-medium">Approve</button>
                      )}
                      {p.status === 'Approved' && (
                        <button type="button" onClick={() => updatePO(p.poNumber, { status: 'Awaiting Supplier Confirmation' }, `${p.poNumber} issued to supplier.`)} className="px-2 py-1 rounded bg-sky-600 text-white font-medium">Send</button>
                      )}
                      {(p.status === 'Awaiting Supplier Confirmation' || p.status === 'Sent to Supplier') && (
                        <button type="button" onClick={() => updatePO(p.poNumber, { status: 'Supplier Confirmed', supplierConfirmation: 'Confirmed' }, `${p.poNumber} confirmed by supplier.`)} className="px-2 py-1 rounded bg-emerald-50 text-emerald-700 font-medium">Confirm</button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="flex items-center justify-between pt-3 mt-3 border-t border-slate-100 text-xs text-slate-500">
          <span>Showing {filtered.length === 0 ? 0 : (page - 1) * pageSize + 1}–{Math.min(page * pageSize, filtered.length)} of {filtered.length} POs</span>
          <div className="flex items-center gap-1.5">
            <button type="button" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronLeft className="w-4 h-4" /></button>
            <span className="px-2 font-medium text-slate-700">Page {page} of {totalPages}</span>
            <button type="button" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronRight className="w-4 h-4" /></button>
          </div>
        </div>
      </Card>

      {/* Create PO Modal */}
      {createOpen && (
        <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-lg p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-slate-900">Create Purchase Order (Step {createStep} of 4)</h3>
              <button type="button" onClick={() => setCreateOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
            </div>

            {createStep === 1 && (
              <div className="space-y-3">
                <div className="text-xs font-semibold text-slate-700">Select PO Source</div>
                <select value={sourceType} onChange={(e) => setSourceType(e.target.value as 'requisition' | 'quotation' | 'manual')} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                  <option value="requisition">Approved Purchase Requisition</option>
                  <option value="quotation">Approved Supplier Quotation</option>
                  <option value="manual">Manual PO Creation</option>
                </select>
                {sourceType === 'requisition' && (
                  <select value={sourceRef} onChange={(e) => setSourceRef(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                    {INITIAL_REQUISITIONS.slice(0, 6).map((r) => <option key={r.id} value={r.id}>{r.id} — {r.materialName}</option>)}
                  </select>
                )}
              </div>
            )}

            {createStep === 2 && (
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-[11px] text-slate-500">Supplier</label>
                  <select value={newSupplier} onChange={(e) => setNewSupplier(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                    {INITIAL_SUPPLIERS.map((s) => <option key={s.code} value={s.name}>{s.name}</option>)}
                  </select>
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-slate-500">Plant</label>
                  <select value={newPlant} onChange={(e) => setNewPlant(e.target.value as Exclude<PlantFilter, 'All Plants'>)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                    <option value="Chennai Plant">Chennai Plant</option>
                    <option value="Bengaluru Plant">Bengaluru Plant</option>
                    <option value="Hosur Plant">Hosur Plant</option>
                  </select>
                </div>
                <div className="col-span-2 space-y-1">
                  <label className="text-[11px] text-slate-500">Promised Delivery Date</label>
                  <input type="date" value={newPromisedDate} onChange={(e) => setNewPromisedDate(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200" />
                </div>
              </div>
            )}

            {createStep === 3 && (
              <div className="grid grid-cols-3 gap-3">
                <div className="col-span-3 space-y-1">
                  <label className="text-[11px] text-slate-500">Material</label>
                  <input value={newMaterial} onChange={(e) => setNewMaterial(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200" />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-slate-500">Quantity</label>
                  <input type="number" min={1} value={newQty} onChange={(e) => setNewQty(Number(e.target.value))} className="w-full h-8 px-2 rounded-lg border border-slate-200" />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-slate-500">Unit Price (INR)</label>
                  <input type="number" min={0} value={newUnitPrice} onChange={(e) => setNewUnitPrice(Number(e.target.value))} className="w-full h-8 px-2 rounded-lg border border-slate-200" />
                </div>
                <div className="space-y-1">
                  <label className="text-[11px] text-slate-500">Line Total</label>
                  <div className="h-8 px-2 bg-slate-100 rounded-lg flex items-center font-bold">₹{(newQty * newUnitPrice).toLocaleString()}</div>
                </div>
              </div>
            )}

            {createStep === 4 && (
              <div className="rounded-lg border border-slate-200 p-3 bg-slate-50 space-y-1.5">
                <div className="flex justify-between"><span className="text-slate-500">Supplier</span><span className="font-semibold">{newSupplier}</span></div>
                <div className="flex justify-between"><span className="text-slate-500">Material</span><span className="font-semibold">{newMaterial}</span></div>
                <div className="flex justify-between"><span className="text-slate-500">Quantity</span><span className="font-semibold">{newQty.toLocaleString()}</span></div>
                <div className="flex justify-between"><span className="text-slate-500">Total Amount</span><span className="font-bold text-violet-700">₹{(newQty * newUnitPrice).toLocaleString()}</span></div>
              </div>
            )}

            <div className="flex justify-between pt-2 border-t border-slate-100">
              <button type="button" disabled={createStep === 1} onClick={() => setCreateStep((s) => (s - 1) as 1 | 2 | 3 | 4)} className="px-3 py-1.5 rounded-lg border border-slate-200 disabled:opacity-40">Previous</button>
              <div className="flex gap-2">
                {createStep < 4 ? (
                  <button type="button" onClick={() => setCreateStep((s) => (s + 1) as 1 | 2 | 3 | 4)} className="px-4 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Next</button>
                ) : (
                  <>
                    <button type="button" onClick={() => handleCreatePO(true)} className="px-3 py-1.5 rounded-lg border border-slate-200 font-semibold">Save Draft</button>
                    <button type="button" onClick={() => handleCreatePO(false)} className="px-4 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold">Submit for Approval</button>
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Change Request Modal */}
      {changeOpen && selectedPO && (
        <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-md p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">Request PO Change — {(selectedPO as ManagedPO).poNumber}</h3>
              <button type="button" onClick={() => setChangeOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
            </div>
            <select value={changeField} onChange={(e) => setChangeField(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
              <option value="Promised Delivery Date">Delivery Date Change</option>
              <option value="Order Quantity">Quantity Change</option>
              <option value="Unit Price">Price Change</option>
            </select>
            <input value={changeNewVal} onChange={(e) => setChangeNewVal(e.target.value)} placeholder="Proposed new value" className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
            <textarea rows={3} value={changeReason} onChange={(e) => setChangeReason(e.target.value)} placeholder="Reason for change..." className="w-full p-2 rounded-lg border border-slate-200" />
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setChangeOpen(false)} className="px-3 py-1.5 rounded-lg border border-slate-200">Cancel</button>
              <button type="button" onClick={handleSubmitChange} className="px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Submit Change</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
