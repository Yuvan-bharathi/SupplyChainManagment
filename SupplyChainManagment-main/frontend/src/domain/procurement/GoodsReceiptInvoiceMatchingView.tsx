import React, { useMemo, useState } from 'react';
import {
  PackageCheck,
  FileSpreadsheet,
  AlertTriangle,
  Clock,
  CheckCircle2,
  XCircle,
  Search,
  Download,
  RefreshCw,
  Plus,
  X,
  ChevronLeft,
  ChevronRight,
  Send,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

type InspectionStatus = 'Pending Inspection' | 'Under Inspection' | 'Accepted' | 'Partially Accepted' | 'Rejected' | 'Quality Hold';
type GRNStatus = 'Draft' | 'Submitted' | 'Pending Inspection' | 'Partially Accepted' | 'Accepted' | 'Rejected' | 'Closed';
type MatchingStatus = 'Fully Matched' | 'Quantity Mismatch' | 'Price Mismatch' | 'Missing Goods Receipt' | 'Duplicate Invoice' | 'Partial Match';

interface GRNRecord {
  grnNumber: string;
  poNumber: string;
  supplierName: string;
  deliveryNote: string;
  materialName: string;
  materialCode: string;
  plant: 'Chennai' | 'Bengaluru' | 'Hosur';
  orderedQty: number;
  prevReceivedQty: number;
  currentReceivedQty: number;
  acceptedQty: number;
  rejectedQty: number;
  receiptDate: string;
  inspectionStatus: InspectionStatus;
  grnStatus: GRNStatus;
  unitPriceInr: number;
}

interface InvoiceRecord {
  invoiceNumber: string;
  supplierName: string;
  poNumber: string;
  grnNumber: string;
  plant: 'Chennai' | 'Bengaluru' | 'Hosur';
  invoiceDate: string;
  dueDate: string;
  poAmount: number;
  grnAmount: number;
  invoiceAmount: number;
  poQty: number;
  acceptedQty: number;
  invoicedQty: number;
  poUnitPrice: number;
  invoiceUnitPrice: number;
  matchingStatus: MatchingStatus;
  approvalStatus: 'Pending Matching' | 'Mismatch' | 'Ready for Finance' | 'Sent to Finance' | 'On Hold';
  mismatchReason?: string;
}

const INITIAL_GRNS: GRNRecord[] = Array.from({ length: 20 }, (_, i) => {
  const plants: Array<'Chennai' | 'Bengaluru' | 'Hosur'> = ['Chennai', 'Bengaluru', 'Hosur'];
  const suppliers = ['OptoTech Displays Ltd', 'NexGen Circuits Pvt Ltd', 'VoltCore Energy Systems', 'Lumina Optics India', 'Precision Enclosures Co'];
  const materials = [
    { code: 'MAT-1001', name: 'OLED Display Module', price: 450 },
    { code: 'MAT-1002', name: 'PCB Assembly', price: 320 },
    { code: 'MAT-1003', name: 'Battery Cell 48V', price: 680 },
    { code: 'MAT-1004', name: 'Camera Module HDR', price: 540 },
    { code: 'MAT-1005', name: 'Aluminum Housing', price: 210 },
  ];
  const inspStatuses: InspectionStatus[] = ['Accepted', 'Partially Accepted', 'Pending Inspection', 'Under Inspection', 'Rejected', 'Quality Hold'];
  const grnStatuses: GRNStatus[] = ['Accepted', 'Partially Accepted', 'Pending Inspection', 'Submitted', 'Rejected', 'Closed'];
  const mat = materials[i % materials.length];
  const orderedQty = 1000 + (i % 4) * 500;
  const prevReceivedQty = i % 3 === 0 ? 400 : 0;
  const currentReceivedQty = i % 3 === 0 ? 350 : orderedQty;
  const insp = inspStatuses[i % inspStatuses.length];
  const rejectedQty = insp === 'Rejected' ? 120 : insp === 'Partially Accepted' ? 50 : 0;
  const acceptedQty = insp === 'Pending Inspection' || insp === 'Under Inspection' ? 0 : Math.max(0, currentReceivedQty - rejectedQty);

  return {
    grnNumber: `GRN-2026-${501 + i}`,
    poNumber: `PO-2026-${1031 + i}`,
    supplierName: suppliers[i % suppliers.length],
    deliveryNote: `DN-${8801 + i}`,
    materialName: mat.name,
    materialCode: mat.code,
    plant: plants[i % plants.length],
    orderedQty,
    prevReceivedQty,
    currentReceivedQty,
    acceptedQty,
    rejectedQty,
    receiptDate: `2026-12-${String(1 + (i % 10)).padStart(2, '0')}`,
    inspectionStatus: insp,
    grnStatus: grnStatuses[i % grnStatuses.length],
    unitPriceInr: mat.price,
  };
});

const INITIAL_INVOICES: InvoiceRecord[] = Array.from({ length: 20 }, (_, i) => {
  const grn = INITIAL_GRNS[i];
  const statuses: MatchingStatus[] = ['Fully Matched', 'Quantity Mismatch', 'Price Mismatch', 'Missing Goods Receipt', 'Fully Matched', 'Partial Match'];
  const mStatus = statuses[i % statuses.length];
  const poQty = grn.orderedQty;
  const acceptedQty = mStatus === 'Missing Goods Receipt' ? 0 : grn.acceptedQty || grn.currentReceivedQty;
  const invoicedQty = mStatus === 'Quantity Mismatch' ? acceptedQty + 50 : poQty;
  const poUnitPrice = grn.unitPriceInr;
  const invoiceUnitPrice = mStatus === 'Price Mismatch' ? poUnitPrice + 25 : poUnitPrice;

  return {
    invoiceNumber: `INV-SUP-${9001 + i}`,
    supplierName: grn.supplierName,
    poNumber: grn.poNumber,
    grnNumber: mStatus === 'Missing Goods Receipt' ? '-' : grn.grnNumber,
    plant: grn.plant,
    invoiceDate: grn.receiptDate,
    dueDate: '2027-01-10',
    poAmount: poQty * poUnitPrice,
    grnAmount: acceptedQty * poUnitPrice,
    invoiceAmount: invoicedQty * invoiceUnitPrice,
    poQty,
    acceptedQty,
    invoicedQty,
    poUnitPrice,
    invoiceUnitPrice,
    matchingStatus: mStatus,
    approvalStatus: mStatus === 'Fully Matched' ? 'Ready for Finance' : 'Mismatch',
    mismatchReason:
      mStatus === 'Quantity Mismatch'
        ? 'Invoiced quantity exceeds accepted GRN quantity by 50 units.'
        : mStatus === 'Price Mismatch'
        ? 'Invoice unit price exceeds PO unit price by ₹25.'
        : mStatus === 'Missing Goods Receipt'
        ? 'No accepted GRN found for this PO.'
        : undefined,
  };
});

export const GoodsReceiptInvoiceMatchingView: React.FC = () => {
  const [grns, setGrns] = useState<GRNRecord[]>(INITIAL_GRNS);
  const [invoices, setInvoices] = useState<InvoiceRecord[]>(INITIAL_INVOICES);
  const [plant, setPlant] = useState<'All Plants' | 'Chennai' | 'Bengaluru' | 'Hosur'>('All Plants');
  const [search, setSearch] = useState('');
  const [activeSection, setActiveSection] = useState<'grn' | 'invoices' | 'matching'>('grn');
  const [page, setPage] = useState(1);
  const pageSize = 8;

  const [selectedGrn, setSelectedGrn] = useState<GRNRecord | null>(null);
  const [selectedInvoice, setSelectedInvoice] = useState<InvoiceRecord | null>(INITIAL_INVOICES[1]);
  const [aiMatchOpen, setAiMatchOpen] = useState(false);

  // Record GRN Modal
  const [grnModalOpen, setGrnModalOpen] = useState(false);
  const [newPo, setNewPo] = useState('PO-2026-1031');
  const [newDn, setNewDn] = useState('');
  const [newRecQty, setNewRecQty] = useState(500);
  const [newRejQty, setNewRejQty] = useState(0);

  // Register Invoice Modal
  const [invModalOpen, setInvModalOpen] = useState(false);
  const [newInvNo, setNewInvNo] = useState('');
  const [newInvPo, setNewInvPo] = useState('PO-2026-1031');
  const [newInvQty, setNewInvQty] = useState(1000);
  const [newInvPrice, setNewInvPrice] = useState(450);

  const [toast, setToast] = useState<string | null>(null);
  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2800);
  };

  const kpis = useMemo(() => ({
    pendingReceipts: grns.filter((g) => g.grnStatus === 'Pending Inspection' || g.grnStatus === 'Submitted').length,
    partialPos: grns.filter((g) => g.prevReceivedQty + g.currentReceivedQty < g.orderedQty).length,
    damagedRejected: grns.filter((g) => g.rejectedQty > 0).length,
    pendingGrn: grns.filter((g) => g.inspectionStatus === 'Pending Inspection' || g.inspectionStatus === 'Under Inspection').length,
    awaitingMatch: invoices.filter((i) => i.approvalStatus === 'Pending Matching' || i.approvalStatus === 'Ready for Finance').length,
    discrepancies: invoices.filter((i) => i.matchingStatus !== 'Fully Matched').length,
  }), [grns, invoices]);

  const filteredGrns = useMemo(() => {
    const q = search.trim().toLowerCase();
    return grns.filter((g) => {
      if (plant !== 'All Plants' && g.plant !== plant) return false;
      if (q && !`${g.grnNumber} ${g.poNumber} ${g.supplierName} ${g.materialName} ${g.deliveryNote}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [grns, plant, search]);

  const filteredInvoices = useMemo(() => {
    const q = search.trim().toLowerCase();
    return invoices.filter((i) => {
      if (plant !== 'All Plants' && i.plant !== plant) return false;
      if (q && !`${i.invoiceNumber} ${i.poNumber} ${i.supplierName} ${i.grnNumber}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [invoices, plant, search]);

  const currentList = activeSection === 'grn' ? filteredGrns : filteredInvoices;
  const totalPages = Math.max(1, Math.ceil(currentList.length / pageSize));
  const pagedGrns = filteredGrns.slice((page - 1) * pageSize, page * pageSize);
  const pagedInvoices = filteredInvoices.slice((page - 1) * pageSize, page * pageSize);

  const handleCreateGRN = () => {
    if (!newDn.trim() || newRecQty <= 0) return;
    const created: GRNRecord = {
      grnNumber: `GRN-2026-${501 + grns.length}`,
      poNumber: newPo,
      supplierName: 'OptoTech Displays Ltd',
      deliveryNote: newDn.trim(),
      materialName: 'OLED Display Module',
      materialCode: 'MAT-1001',
      plant: plant === 'All Plants' ? 'Chennai' : plant,
      orderedQty: 1000,
      prevReceivedQty: 0,
      currentReceivedQty: newRecQty,
      acceptedQty: 0,
      rejectedQty: newRejQty,
      receiptDate: '2026-12-10',
      inspectionStatus: 'Pending Inspection',
      grnStatus: 'Pending Inspection',
      unitPriceInr: 450,
    };
    setGrns((prev) => [created, ...prev]);
    setGrnModalOpen(false);
    setNewDn('');
    showToast(`${created.grnNumber} recorded (Pending Inspection).`);
  };

  const handleRegisterInvoice = () => {
    if (!newInvNo.trim()) return;
    if (invoices.some((i) => i.invoiceNumber.toLowerCase() === newInvNo.trim().toLowerCase())) {
      showToast(`Duplicate invoice ${newInvNo} detected!`);
      return;
    }
    const created: InvoiceRecord = {
      invoiceNumber: newInvNo.trim(),
      supplierName: 'OptoTech Displays Ltd',
      poNumber: newInvPo,
      grnNumber: 'GRN-2026-501',
      plant: plant === 'All Plants' ? 'Chennai' : plant,
      invoiceDate: '2026-12-10',
      dueDate: '2027-01-10',
      poAmount: 1000 * 450,
      grnAmount: 1000 * 450,
      invoiceAmount: newInvQty * newInvPrice,
      poQty: 1000,
      acceptedQty: 1000,
      invoicedQty: newInvQty,
      poUnitPrice: 450,
      invoiceUnitPrice: newInvPrice,
      matchingStatus: newInvQty === 1000 && newInvPrice === 450 ? 'Fully Matched' : 'Quantity Mismatch',
      approvalStatus: newInvQty === 1000 && newInvPrice === 450 ? 'Ready for Finance' : 'Mismatch',
    };
    setInvoices((prev) => [created, ...prev]);
    setInvModalOpen(false);
    setNewInvNo('');
    showToast(`Invoice ${created.invoiceNumber} registered & three-way matched.`);
  };

      if (activeSection === 'matching' && selectedInvoice) { return (
        <div className="space-y-4">
          {/* Top Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => setActiveSection('invoices')}
                className="px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-slate-700 font-medium hover:bg-slate-50"
              >
                ← Back to List
              </button>
              <h2 className="text-lg font-bold text-slate-900">Invoice Details - {selectedInvoice.invoiceNumber}</h2>
              <Badge variant="blue">Purchase Order Matching</Badge>
              <Badge variant={selectedInvoice.matchingStatus === 'Fully Matched' ? 'green' : 'orange'}>
                {selectedInvoice.matchingStatus === 'Fully Matched' ? 'Matched' : 'Review Required'}
              </Badge>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setAiMatchOpen(true)}
                className="px-3 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700"
              >
                Matching Agent
              </button>
            </div>
          </div>

          {/* Split-Screen: Invoice Header & Lines vs. PO / GRN Search */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            <div className="lg:col-span-7 space-y-4">
              <Card className="p-4 space-y-3">
                <h3 className="text-sm font-bold text-slate-900">Header Information</h3>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
                  <div><div className="text-[10px] text-slate-400">Supplier</div><div className="font-semibold text-slate-800">{selectedInvoice.supplierName}</div></div>
                  <div><div className="text-[10px] text-slate-400">Invoice #</div><div className="font-mono font-semibold text-violet-700">{selectedInvoice.invoiceNumber}</div></div>
                  <div><div className="text-[10px] text-slate-400">Company Code</div><div className="font-medium">M360 / {selectedInvoice.plant}</div></div>
                  <div><div className="text-[10px] text-slate-400">PO Number</div><div className="font-mono font-semibold">{selectedInvoice.poNumber}</div></div>
                  <div><div className="text-[10px] text-slate-400">Invoice Date</div><div className="font-medium">{selectedInvoice.invoiceDate}</div></div>
                  <div><div className="text-[10px] text-slate-400">Due Date</div><div className="font-medium">{selectedInvoice.dueDate}</div></div>
                  <div><div className="text-[10px] text-slate-400">Net Sum</div><div className="font-semibold">₹{selectedInvoice.invoiceAmount.toLocaleString()}</div></div>
                  <div><div className="text-[10px] text-slate-400">Gross Total (incl. 18% GST)</div><div className="font-bold text-violet-700">₹{Math.round(selectedInvoice.invoiceAmount * 1.18).toLocaleString()}</div></div>
                </div>
              </Card>

              <Card className="p-4 space-y-2.5 overflow-x-auto">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-bold text-slate-900">Invoice Lines</h3>
                  <span className="text-[11px] text-slate-400">Click line to inspect AI Matching</span>
                </div>
                <table className="w-full text-left text-xs whitespace-nowrap">
                  <thead className="border-b border-slate-200 text-slate-500">
                    <tr>
                      <th className="py-2 pr-2">Line</th>
                      <th className="py-2 pr-2">Product Code</th>
                      <th className="py-2 pr-2">Qty</th>
                      <th className="py-2 pr-2">Unit Price</th>
                      <th className="py-2 pr-2">Total</th>
                      <th className="py-2">Match Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr onClick={() => setAiMatchOpen(true)} className="cursor-pointer hover:bg-slate-50">
                      <td className="py-2.5 pr-2">1</td>
                      <td className="py-2.5 pr-2 font-mono">MAT-1001</td>
                      <td className="py-2.5 pr-2">{selectedInvoice.invoicedQty.toLocaleString()}</td>
                      <td className="py-2.5 pr-2">₹{selectedInvoice.invoiceUnitPrice}</td>
                      <td className="py-2.5 pr-2 font-semibold">₹{selectedInvoice.invoiceAmount.toLocaleString()}</td>
                      <td className="py-2.5">
                        <Badge variant={selectedInvoice.matchingStatus === 'Fully Matched' ? 'green' : 'red'}>
                          {selectedInvoice.matchingStatus}
                        </Badge>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </Card>
            </div>

            <div className="lg:col-span-5 space-y-4">
              <Card className="p-4 space-y-3">
                <h3 className="text-sm font-bold text-slate-900">Purchase Order &amp; GRN Reference</h3>
                <div className="p-3 rounded-lg border border-slate-200 bg-slate-50 space-y-1.5">
                  <div className="flex justify-between font-semibold">
                    <span className="font-mono text-violet-700">{selectedInvoice.poNumber}</span>
                    <Badge variant="green">GRN: {selectedInvoice.grnNumber}</Badge>
                  </div>
                  <div className="flex justify-between text-slate-600"><span>PO Qty / Accepted GRN Qty</span><span className="font-bold">{selectedInvoice.poQty} / {selectedInvoice.acceptedQty}</span></div>
                  <div className="flex justify-between text-slate-600"><span>PO Unit Price</span><span className="font-bold">₹{selectedInvoice.poUnitPrice}</span></div>
                  <div className="flex justify-between text-slate-600"><span>PO Total</span><span className="font-bold">₹{selectedInvoice.poAmount.toLocaleString()}</span></div>
                </div>
                {selectedInvoice.mismatchReason && (
                  <div className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs font-medium">
                    {selectedInvoice.mismatchReason}
                  </div>
                )}
              </Card>
            </div>
          </div>

          {/* AI Matching Details Modal */}
          {aiMatchOpen && (
            <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
              <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-lg p-5 space-y-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-bold text-slate-900">AI Matching Details — Line 1</h3>
                  <button type="button" onClick={() => setAiMatchOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
                </div>
                <div className="space-y-1.5">
                  <div className="flex justify-between text-xs font-semibold">
                    <span>Overall Match Confidence</span>
                    <span className={selectedInvoice.matchingStatus === 'Fully Matched' ? 'text-emerald-600' : 'text-amber-600'}>
                      {selectedInvoice.matchingStatus === 'Fully Matched' ? '96%' : '74%'}
                    </span>
                  </div>
                  <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                    <div
                      className={`h-full rounded-full ${selectedInvoice.matchingStatus === 'Fully Matched' ? 'bg-emerald-500' : 'bg-amber-500'}`}
                      style={{ width: selectedInvoice.matchingStatus === 'Fully Matched' ? '96%' : '74%' }}
                    />
                  </div>
                  <div className="flex justify-between text-[10px] text-slate-400">
                    <span>Method: AI Matching</span>
                    <span>Matched: Just now</span>
                  </div>
                </div>

                <div className="space-y-2.5">
                  <div className="text-xs font-bold text-slate-800">Field Comparison</div>
                  {[
                    { field: 'Product Code', inv: 'MAT-1001', po: 'MAT-1001', pct: '100%', ok: true },
                    { field: 'Quantity', inv: String(selectedInvoice.invoicedQty), po: String(selectedInvoice.acceptedQty), pct: selectedInvoice.invoicedQty === selectedInvoice.acceptedQty ? '100%' : 'Mismatch', ok: selectedInvoice.invoicedQty === selectedInvoice.acceptedQty },
                    { field: 'Unit Price', inv: `₹${selectedInvoice.invoiceUnitPrice}`, po: `₹${selectedInvoice.poUnitPrice}`, pct: selectedInvoice.invoiceUnitPrice === selectedInvoice.poUnitPrice ? '100%' : 'Mismatch', ok: selectedInvoice.invoiceUnitPrice === selectedInvoice.poUnitPrice },
                  ].map((c) => (
                    <div key={c.field} className="p-2.5 rounded-lg border border-slate-200 bg-slate-50 space-y-1.5">
                      <div className="flex justify-between text-xs font-semibold">
                        <span>{c.field}</span>
                        <span className={c.ok ? 'text-emerald-600' : 'text-rose-600'}>{c.pct}</span>
                      </div>
                      <div className="grid grid-cols-2 gap-2 text-[11px]">
                        <div className="p-1.5 bg-white rounded border border-slate-200"><span className="text-slate-400">Invoice:</span> <span className="font-semibold">{c.inv}</span></div>
                        <div className="p-1.5 bg-white rounded border border-slate-200"><span className="text-slate-400">PO / GRN:</span> <span className="font-semibold">{c.po}</span></div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      );
    }
  if (selectedGrn) {
    const cumReceived = selectedGrn.prevReceivedQty + selectedGrn.currentReceivedQty;
    const pendingQty = Math.max(0, selectedGrn.orderedQty - cumReceived);
    const accPct = Math.round((selectedGrn.acceptedQty / Math.max(1, selectedGrn.orderedQty)) * 100);
    const rejPct = Math.round((selectedGrn.rejectedQty / Math.max(1, selectedGrn.orderedQty)) * 100);
    const pendPct = Math.max(0, 100 - accPct - rejPct);

    return (
      <div className="space-y-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSelectedGrn(null)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 font-medium"
            >
              ← Back to Goods Receipt Register
            </button>
            <div>
              <div className="text-[11px] font-mono text-violet-700 font-semibold">{selectedGrn.grnNumber} · {selectedGrn.poNumber}</div>
              <h1 className="text-lg font-bold text-slate-900">{selectedGrn.supplierName} — {selectedGrn.materialName}</h1>
            </div>
            <Badge variant={selectedGrn.inspectionStatus === 'Accepted' ? 'green' : selectedGrn.inspectionStatus === 'Rejected' ? 'red' : 'orange'}>
              {selectedGrn.inspectionStatus}
            </Badge>
          </div>
        </div>

        {/* Graphical Quantity Breakdown */}
        <Card className="p-4 space-y-4">
          <h2 className="text-sm font-bold text-slate-900">Quantity &amp; Inspection Breakdown</h2>
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <div className="p-3 rounded-lg border border-slate-200 bg-slate-50"><div className="text-[11px] text-slate-500">Ordered Qty</div><div className="text-xl font-bold text-slate-900">{selectedGrn.orderedQty.toLocaleString()}</div></div>
            <div className="p-3 rounded-lg border border-slate-200 bg-slate-50"><div className="text-[11px] text-slate-500">Current Received</div><div className="text-xl font-bold text-slate-900">{selectedGrn.currentReceivedQty.toLocaleString()}</div></div>
            <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50"><div className="text-[11px] text-emerald-700">Accepted Qty</div><div className="text-xl font-bold text-emerald-700">{selectedGrn.acceptedQty.toLocaleString()}</div></div>
            <div className="p-3 rounded-lg border border-rose-200 bg-rose-50"><div className="text-[11px] text-rose-700">Rejected Qty</div><div className="text-xl font-bold text-rose-600">{selectedGrn.rejectedQty.toLocaleString()}</div></div>
            <div className="p-3 rounded-lg border border-violet-200 bg-violet-50"><div className="text-[11px] text-violet-700">Pending Balance</div><div className="text-xl font-bold text-violet-700">{pendingQty.toLocaleString()}</div></div>
          </div>

          <div className="space-y-1.5">
            <div className="flex justify-between text-[11px] text-slate-500">
              <span>Receipt Fulfillment Progress</span>
              <span>{accPct}% Accepted · {rejPct}% Rejected · {pendPct}% Pending</span>
            </div>
            <div className="h-3.5 w-full bg-slate-100 rounded-full overflow-hidden flex">
              <div className="bg-emerald-500 h-full" style={{ width: `${accPct}%` }} />
              <div className="bg-rose-500 h-full" style={{ width: `${rejPct}%` }} />
            </div>
          </div>
        </Card>

        {/* Visual Receipt & Handover Timeline */}
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Receipt &amp; Quality Handover Flow</h2>
          <div className="grid grid-cols-1 md:grid-cols-5 gap-3">
            {[
              { step: '1. PO Issued', done: true, meta: selectedGrn.poNumber },
              { step: '2. Goods Arrived', done: true, meta: `DN: ${selectedGrn.deliveryNote}` },
              { step: '3. QA Inspection', done: selectedGrn.inspectionStatus !== 'Pending Inspection', meta: selectedGrn.inspectionStatus },
              { step: '4. GRN Posted', done: selectedGrn.acceptedQty > 0, meta: `${selectedGrn.acceptedQty} accepted` },
              { step: '5. Inventory Handover', done: selectedGrn.grnStatus === 'Accepted' || selectedGrn.grnStatus === 'Closed', meta: selectedGrn.plant },
            ].map((node) => (
              <div key={node.step} className={`p-3 rounded-xl border ${node.done ? 'border-emerald-300 bg-emerald-50/50' : 'border-slate-200 bg-slate-50'}`}>
                <div className={`font-bold ${node.done ? 'text-emerald-800' : 'text-slate-600'}`}>{node.step}</div>
                <div className="text-[10px] text-slate-500 mt-1">{node.meta}</div>
              </div>
            ))}
          </div>
        </Card>
      </div>
    );
  }
  return (
    <div className="space-y-4 text-xs">
      {/* Header */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Goods Receipt &amp; Invoice Matching</h1>
          <p className="text-xs text-slate-500 mt-0.5">Verify incoming materials, manage receipt discrepancies, and validate supplier invoices against purchase orders.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select value={plant} onChange={(e) => { setPlant(e.target.value as 'All Plants' | 'Chennai' | 'Bengaluru' | 'Hosur'); setPage(1); }} className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white font-medium">
            <option value="All Plants">All Plants</option>
            <option value="Chennai">Chennai</option>
            <option value="Bengaluru">Bengaluru</option>
            <option value="Hosur">Hosur</option>
          </select>
          <button type="button" onClick={() => showToast('Refreshed GRN & Invoice registers.')} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          <button type="button" onClick={() => showToast('Exported Goods Receipt & Invoice CSV.')} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <Download className="w-3.5 h-3.5" /> Export
          </button>
          <button type="button" onClick={() => setInvModalOpen(true)} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-violet-300 bg-violet-50 text-violet-700 font-semibold hover:bg-violet-100">
            <FileSpreadsheet className="w-3.5 h-3.5" /> Register Supplier Invoice
          </button>
          <button type="button" onClick={() => setGrnModalOpen(true)} className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">
            <Plus className="w-3.5 h-3.5" /> Record Goods Receipt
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
          { label: 'Pending Goods Receipts', val: kpis.pendingReceipts, sub: 'Awaiting QA/GRN', icon: Clock, tab: 'grn' as const },
          { label: 'Partially Received POs', val: kpis.partialPos, sub: 'Open balance qty', icon: PackageCheck, tab: 'grn' as const },
          { label: 'Damaged / Rejected', val: kpis.damagedRejected, sub: 'Discrepancy logged', icon: XCircle, tab: 'grn' as const },
          { label: 'Pending Inspection', val: kpis.pendingGrn, sub: 'Quality hold', icon: AlertTriangle, tab: 'grn' as const },
          { label: 'Invoices Awaiting Match', val: kpis.awaitingMatch, sub: 'Ready for Finance', icon: FileSpreadsheet, tab: 'invoices' as const },
          { label: 'Invoice Discrepancies', val: kpis.discrepancies, sub: 'Qty / Price mismatch', icon: AlertTriangle, tab: 'matching' as const },
        ].map((k) => {
          const Icon = k.icon;
          return (
            <button
              key={k.label}
              type="button"
              onClick={() => { setActiveSection(k.tab); setPage(1); }}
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

      {/* Section Switcher + Search */}
      <Card className="p-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1.5">
          {[
            { id: 'grn' as const, label: 'Goods Receipt Register (GRN)' },
            { id: 'invoices' as const, label: 'Supplier Invoice Register' },
            { id: 'matching' as const, label: 'Three-Way Matching Center' },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => { setActiveSection(t.id); setPage(1); }}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${
                activeSection === t.id ? 'bg-violet-600 text-white' : 'text-slate-600 hover:bg-slate-100'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="relative w-64">
          <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
          <input
            value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }}
            placeholder="Search GRN, PO, Supplier, Invoice..."
            className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-slate-200 text-xs"
          />
        </div>
      </Card>

      {/* Section 1: Goods Receipt Register */}
      {activeSection === 'grn' && (
        <Card className="p-4">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs whitespace-nowrap">
              <thead className="border-b border-slate-200 text-slate-500">
                <tr>
                  <th className="py-2 pr-3">GRN #</th>
                  <th className="py-2 pr-3">PO #</th>
                  <th className="py-2 pr-3">Supplier</th>
                  <th className="py-2 pr-3">Material</th>
                  <th className="py-2 pr-3">Plant</th>
                  <th className="py-2 pr-3">Ordered</th>
                  <th className="py-2 pr-3">Received</th>
                  <th className="py-2 pr-3">Accepted</th>
                  <th className="py-2 pr-3">Rejected</th>
                  <th className="py-2 pr-3">Pending</th>
                  <th className="py-2 pr-3">Inspection</th>
                  <th className="py-2">GRN Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {pagedGrns.map((g) => {
                  const pending = Math.max(0, g.orderedQty - (g.prevReceivedQty + g.currentReceivedQty));
                  return (
                    <tr key={g.grnNumber} onClick={() => setSelectedGrn(g)} className="cursor-pointer hover:bg-slate-50">
                      <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">{g.grnNumber}</td>
                      <td className="py-2.5 pr-3 font-mono">{g.poNumber}</td>
                      <td className="py-2.5 pr-3 font-medium text-slate-800">{g.supplierName}</td>
                      <td className="py-2.5 pr-3">{g.materialName}</td>
                      <td className="py-2.5 pr-3">{g.plant}</td>
                      <td className="py-2.5 pr-3">{g.orderedQty.toLocaleString()}</td>
                      <td className="py-2.5 pr-3">{g.currentReceivedQty.toLocaleString()}</td>
                      <td className="py-2.5 pr-3 text-emerald-700 font-semibold">{g.acceptedQty.toLocaleString()}</td>
                      <td className="py-2.5 pr-3 text-rose-600 font-semibold">{g.rejectedQty}</td>
                      <td className="py-2.5 pr-3 font-semibold">{pending.toLocaleString()}</td>
                      <td className="py-2.5 pr-3"><Badge variant={g.inspectionStatus === 'Accepted' ? 'green' : g.inspectionStatus === 'Rejected' ? 'red' : 'orange'}>{g.inspectionStatus}</Badge></td>
                      <td className="py-2.5"><Badge variant={g.grnStatus === 'Accepted' ? 'green' : 'blue'}>{g.grnStatus}</Badge></td>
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
      )}

      {/* Section 2: Supplier Invoice Register */}
      {activeSection === 'invoices' && (
        <Card className="p-4 overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">Invoice #</th>
                <th className="py-2 pr-3">Supplier</th>
                <th className="py-2 pr-3">PO #</th>
                <th className="py-2 pr-3">GRN #</th>
                <th className="py-2 pr-3">PO Amount</th>
                <th className="py-2 pr-3">Invoice Amount</th>
                <th className="py-2 pr-3">Matching</th>
                <th className="py-2 pr-3">Approval</th>
                <th className="py-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {pagedInvoices.map((inv) => (
                <tr key={inv.invoiceNumber} onClick={() => { setSelectedInvoice(inv); setActiveSection('matching'); }} className="cursor-pointer hover:bg-slate-50">
                  <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">{inv.invoiceNumber}</td>
                  <td className="py-2.5 pr-3 font-medium">{inv.supplierName}</td>
                  <td className="py-2.5 pr-3 font-mono">{inv.poNumber}</td>
                  <td className="py-2.5 pr-3 font-mono">{inv.grnNumber}</td>
                  <td className="py-2.5 pr-3">₹{inv.poAmount.toLocaleString()}</td>
                  <td className="py-2.5 pr-3 font-semibold">₹{inv.invoiceAmount.toLocaleString()}</td>
                  <td className="py-2.5 pr-3"><Badge variant={inv.matchingStatus === 'Fully Matched' ? 'green' : 'red'}>{inv.matchingStatus}</Badge></td>
                  <td className="py-2.5 pr-3"><Badge variant={inv.approvalStatus === 'Sent to Finance' || inv.approvalStatus === 'Ready for Finance' ? 'green' : 'orange'}>{inv.approvalStatus}</Badge></td>
                  <td className="py-2.5" onClick={(e) => e.stopPropagation()}>
                    {inv.approvalStatus === 'Ready for Finance' && (
                      <button
                        type="button"
                        onClick={() => {
                          setInvoices((prev) => prev.map((x) => (x.invoiceNumber === inv.invoiceNumber ? { ...x, approvalStatus: 'Sent to Finance' } : x)));
                          showToast(`${inv.invoiceNumber} handed over to Finance / AP.`);
                        }}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded bg-emerald-600 text-white font-semibold"
                      >
                        <Send className="w-3 h-3" /> Send to Finance
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {/* Record Goods Receipt Modal */}
      {grnModalOpen && (
        <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-md p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">Record Goods Receipt (GRN)</h3>
              <button type="button" onClick={() => setGrnModalOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
            </div>
            <input value={newPo} onChange={(e) => setNewPo(e.target.value)} placeholder="PO Number" className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
            <input value={newDn} onChange={(e) => setNewDn(e.target.value)} placeholder="Delivery Note Number *" className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
            <div className="grid grid-cols-2 gap-2">
              <input type="number" value={newRecQty} onChange={(e) => setNewRecQty(Number(e.target.value))} placeholder="Received Qty" className="h-8 px-2.5 rounded-lg border border-slate-200" />
              <input type="number" value={newRejQty} onChange={(e) => setNewRejQty(Number(e.target.value))} placeholder="Rejected Qty" className="h-8 px-2.5 rounded-lg border border-slate-200" />
            </div>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setGrnModalOpen(false)} className="px-3 py-1.5 rounded-lg border border-slate-200">Cancel</button>
              <button type="button" onClick={handleCreateGRN} className="px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Create GRN</button>
            </div>
          </div>
        </div>
      )}

      {/* Register Supplier Invoice Modal */}
      {invModalOpen && (
        <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-md p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">Register Supplier Invoice</h3>
              <button type="button" onClick={() => setInvModalOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
            </div>
            <input value={newInvNo} onChange={(e) => setNewInvNo(e.target.value)} placeholder="Invoice Number *" className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
            <input value={newInvPo} onChange={(e) => setNewInvPo(e.target.value)} placeholder="Linked PO Number" className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
            <div className="grid grid-cols-2 gap-2">
              <input type="number" value={newInvQty} onChange={(e) => setNewInvQty(Number(e.target.value))} placeholder="Invoiced Qty" className="h-8 px-2.5 rounded-lg border border-slate-200" />
              <input type="number" value={newInvPrice} onChange={(e) => setNewInvPrice(Number(e.target.value))} placeholder="Unit Price (INR)" className="h-8 px-2.5 rounded-lg border border-slate-200" />
            </div>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setInvModalOpen(false)} className="px-3 py-1.5 rounded-lg border border-slate-200">Cancel</button>
              <button type="button" onClick={handleRegisterInvoice} className="px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Register &amp; Match</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
