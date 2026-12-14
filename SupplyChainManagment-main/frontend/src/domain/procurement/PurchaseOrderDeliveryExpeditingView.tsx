import React, { useMemo, useState } from 'react';
import {
  Truck,
  Clock,
  CheckCircle2,
  AlertTriangle,
  PackageCheck,
  Search,
  Download,
  RefreshCw,
  Plus,
  X,
  Send,
  ChevronLeft,
  ChevronRight,
  ArrowLeft,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

type ShipmentStatus =
  | 'Awaiting Confirmation'
  | 'Confirmed'
  | 'Not Dispatched'
  | 'Dispatched'
  | 'In Transit'
  | 'Delayed in Transit'
  | 'Arrived at Plant'
  | 'Partially Delivered';

type DeliveryRisk = 'Critical' | 'High' | 'Medium' | 'Low';

interface DeliveryScheduleRecord {
  id: string;
  poNumber: string;
  supplierName: string;
  supplierContact: string;
  materialName: string;
  materialCode: string;
  plant: 'Chennai' | 'Bengaluru' | 'Hosur';
  orderedQty: number;
  confirmedQty: number;
  dispatchedQty: number;
  receivedQty: number;
  poIssueDate: string;
  originalRequestedDate: string;
  supplierConfirmedDate: string;
  latestRevisedEta: string;
  shipmentStatus: ShipmentStatus;
  deliveryRisk: DeliveryRisk;
  lastUpdate: string;
  delayReason?: string;
  productionImpact?: string;
  owner: string;
  recommendedAction: string;
  shipmentId?: string;
  carrier?: string;
  trackingNo?: string;
  etaHistory: Array<{ date: string; note: string; by: string }>;
  commsLog: Array<{ date: string; method: string; note: string }>;
}

const INITIAL_DELIVERIES: DeliveryScheduleRecord[] = Array.from({ length: 30 }, (_, i) => {
  const plants: Array<'Chennai' | 'Bengaluru' | 'Hosur'> = ['Chennai', 'Bengaluru', 'Hosur'];
  const suppliers = [
    'OptoTech Displays Ltd', 'NexGen Circuits Pvt Ltd', 'VoltCore Energy Systems',
    'Lumina Optics India', 'Precision Enclosures Co', 'ABC Components India',
  ];
  const materials = [
    { code: 'MAT-1001', name: 'OLED Display Module' },
    { code: 'MAT-1002', name: 'PCB Assembly' },
    { code: 'MAT-1003', name: 'Battery Cell 48V' },
    { code: 'MAT-1004', name: 'Camera Module HDR' },
    { code: 'MAT-1005', name: 'Aluminum Housing' },
    { code: 'MAT-1006', name: 'CAN-Bus Harness' },
  ];
  const statuses: ShipmentStatus[] = [
    'Awaiting Confirmation',
    'Confirmed',
    'In Transit',
    'Delayed in Transit',
    'Arrived at Plant',
    'Partially Delivered',
    'Dispatched',
  ];
  const status = statuses[i % statuses.length];
  const mat = materials[i % materials.length];
  const sup = suppliers[i % suppliers.length];
  const orderedQty = 1000 + (i % 4) * 500;
  const confirmedQty = status === 'Awaiting Confirmation' ? 0 : status === 'Partially Delivered' ? Math.round(orderedQty * 0.6) : orderedQty;
  const dispatchedQty = ['In Transit', 'Delayed in Transit', 'Arrived at Plant', 'Dispatched'].includes(status) ? confirmedQty : 0;
  const risk: DeliveryRisk =
    status === 'Delayed in Transit' ? 'Critical' : status === 'Awaiting Confirmation' && i % 2 === 0 ? 'High' : status === 'Partially Delivered' ? 'Medium' : 'Low';

  return {
    id: `DEL-SCH-${201 + i}`,
    poNumber: `PO-2026-${1031 + (i % 25)}`,
    supplierName: sup,
    supplierContact: ['S. Krishnan', 'R. Mehta', 'A. Verma', 'P. Nair'][i % 4],
    materialName: mat.name,
    materialCode: mat.code,
    plant: plants[i % plants.length],
    orderedQty,
    confirmedQty,
    dispatchedQty,
    receivedQty: status === 'Partially Delivered' ? Math.round(orderedQty * 0.4) : 0,
    poIssueDate: `2026-12-0${(i % 8) + 1}`,
    originalRequestedDate: `2026-12-${String(10 + (i % 12)).padStart(2, '0')}`,
    supplierConfirmedDate: status === 'Awaiting Confirmation' ? '' : `2026-12-${String(11 + (i % 12)).padStart(2, '0')}`,
    latestRevisedEta: status === 'Delayed in Transit' ? `2026-12-${String(18 + (i % 8)).padStart(2, '0')}` : `2026-12-${String(11 + (i % 12)).padStart(2, '0')}`,
    shipmentStatus: status,
    deliveryRisk: risk,
    lastUpdate: i % 3 === 0 ? '2h ago' : '1d ago',
    delayReason: status === 'Delayed in Transit' ? 'Transport delay / Customs hold' : status === 'Awaiting Confirmation' ? 'Supplier confirmation overdue' : undefined,
    productionImpact: risk === 'Critical' || risk === 'High' ? 'Line 2 SMT schedule at risk' : 'No immediate impact',
    owner: ['Devin Patel', 'R. Iyer', 'K. Subramanian'][i % 3],
    recommendedAction:
      status === 'Awaiting Confirmation'
        ? 'Contact supplier for immediate commitment'
        : status === 'Delayed in Transit'
        ? 'Request expedited transportation'
        : 'Monitor transit milestone',
    shipmentId: dispatchedQty > 0 ? `INB-SHP-${701 + i}` : undefined,
    carrier: dispatchedQty > 0 ? ['BlueDart Freight', 'DHL Supply Chain', 'TCI Express'][i % 3] : undefined,
    trackingNo: dispatchedQty > 0 ? `TRK-${88400 + i}` : undefined,
    etaHistory: [
      { date: `2026-12-${String(10 + (i % 12)).padStart(2, '0')}`, note: 'Original Requested Date', by: 'System' },
    ],
    commsLog: [
      { date: '2026-12-08 11:30', method: 'Portal (Simulated)', note: 'PO issued to supplier.' },
    ],
  };
});

const riskBadge = (r: DeliveryRisk): 'red' | 'orange' | 'blue' | 'green' => {
  if (r === 'Critical') return 'red';
  if (r === 'High') return 'orange';
  if (r === 'Medium') return 'blue';
  return 'green';
};

const statusBadge = (s: ShipmentStatus): 'green' | 'blue' | 'orange' | 'red' | 'neutral' => {
  if (s === 'Arrived at Plant' || s === 'Confirmed') return 'green';
  if (s === 'In Transit' || s === 'Dispatched') return 'blue';
  if (s === 'Awaiting Confirmation' || s === 'Partially Delivered') return 'orange';
  if (s === 'Delayed in Transit') return 'red';
  return 'neutral';
};

export const PurchaseOrderDeliveryExpeditingView: React.FC = () => {
  const [deliveries, setDeliveries] = useState<DeliveryScheduleRecord[]>(INITIAL_DELIVERIES);
  const [plant, setPlant] = useState<'All Plants' | 'Chennai' | 'Bengaluru' | 'Hosur'>('All Plants');
  const [statusFilter, setStatusFilter] = useState<string>('All');
  const [search, setSearch] = useState('');
  const [kpiFilter, setKpiFilter] = useState<'all' | 'awaiting' | 'confirmed' | 'delayed' | 'at-risk' | 'transit' | 'today'>('all');
  const [page, setPage] = useState(1);
  const pageSize = 8;

  const [selectedId, setSelectedId] = useState<string | null>(null);

  // Record Supplier Update Modal
  const [updateOpen, setUpdateOpen] = useState(false);
  const [updateTargetId, setUpdateTargetId] = useState(INITIAL_DELIVERIES[0].id);
  const [updateType, setUpdateType] = useState('Delivery Confirmation');
  const [updateQty, setUpdateQty] = useState(1000);
  const [updateEta, setUpdateEta] = useState('2026-12-18');
  const [updateNote, setUpdateNote] = useState('');

  const [toast, setToast] = useState<string | null>(null);
  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2800);
  };

  const kpis = useMemo(() => ({
    awaiting: deliveries.filter((d) => d.shipmentStatus === 'Awaiting Confirmation').length,
    confirmed: deliveries.filter((d) => d.shipmentStatus === 'Confirmed').length,
    delayed: deliveries.filter((d) => d.shipmentStatus === 'Delayed in Transit').length,
    atRisk: deliveries.filter((d) => d.deliveryRisk === 'Critical' || d.deliveryRisk === 'High').length,
    transit: deliveries.filter((d) => d.shipmentStatus === 'In Transit' || d.shipmentStatus === 'Dispatched').length,
    today: deliveries.filter((d) => d.latestRevisedEta === '2026-12-10' || d.latestRevisedEta === '2026-12-11').length,
  }), [deliveries]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return deliveries.filter((d) => {
      if (kpiFilter === 'awaiting' && d.shipmentStatus !== 'Awaiting Confirmation') return false;
      if (kpiFilter === 'confirmed' && d.shipmentStatus !== 'Confirmed') return false;
      if (kpiFilter === 'delayed' && d.shipmentStatus !== 'Delayed in Transit') return false;
      if (kpiFilter === 'at-risk' && d.deliveryRisk !== 'Critical' && d.deliveryRisk !== 'High') return false;
      if (kpiFilter === 'transit' && d.shipmentStatus !== 'In Transit' && d.shipmentStatus !== 'Dispatched') return false;
      if (kpiFilter === 'today' && d.latestRevisedEta !== '2026-12-10' && d.latestRevisedEta !== '2026-12-11') return false;

      if (plant !== 'All Plants' && d.plant !== plant) return false;
      if (statusFilter !== 'All' && d.shipmentStatus !== statusFilter) return false;
      if (q && !`${d.poNumber} ${d.supplierName} ${d.materialName} ${d.materialCode}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [deliveries, kpiFilter, plant, statusFilter, search]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const paged = filtered.slice((page - 1) * pageSize, page * pageSize);
  const selectedDelivery = deliveries.find((d) => d.id === selectedId) || null;

  const handleExport = () => {
    const headers = ['Schedule ID', 'PO Number', 'Supplier', 'Material', 'Plant', 'Ordered', 'Confirmed', 'ETA', 'Status', 'Risk'];
    const rows = filtered.map((d) => [d.id, d.poNumber, d.supplierName, d.materialName, d.plant, d.orderedQty, d.confirmedQty, d.latestRevisedEta, d.shipmentStatus, d.deliveryRisk]);
    const csv = [headers, ...rows].map((r) => r.join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'po-delivery-expediting.csv';
    a.click();
    URL.revokeObjectURL(url);
    showToast('Exported Delivery & Expediting CSV.');
  };

  const handleRecordUpdate = () => {
    setDeliveries((prev) =>
      prev.map((d) => {
        if (d.id !== updateTargetId) return d;
        const nextStatus: ShipmentStatus =
          updateType === 'Delivery Confirmation'
            ? 'Confirmed'
            : updateType === 'Shipment Dispatched'
            ? 'In Transit'
            : updateType === 'Delivery Delay'
            ? 'Delayed in Transit'
            : d.shipmentStatus;
        return {
          ...d,
          confirmedQty: updateQty,
          latestRevisedEta: updateEta,
          supplierConfirmedDate: d.supplierConfirmedDate || updateEta,
          shipmentStatus: nextStatus,
          lastUpdate: 'Just now',
          etaHistory: [{ date: updateEta, note: `${updateType}: ${updateNote || 'Updated by buyer'}`, by: 'Devin Patel' }, ...d.etaHistory],
          commsLog: [{ date: '2026-12-10 18:15', method: 'Supplier Update (Simulated)', note: `${updateType} — Qty ${updateQty}, ETA ${updateEta}` }, ...d.commsLog],
        };
      })
    );
    setUpdateOpen(false);
    setUpdateNote('');
    showToast(`Recorded ${updateType} for ${updateTargetId}.`);
  };

  if (selectedDelivery) {
    const confPct = Math.round((selectedDelivery.confirmedQty / Math.max(1, selectedDelivery.orderedQty)) * 100);
    const shipPct = Math.round((selectedDelivery.dispatchedQty / Math.max(1, selectedDelivery.orderedQty)) * 100);
    const recPct = Math.round((selectedDelivery.receivedQty / Math.max(1, selectedDelivery.orderedQty)) * 100);
    const Ring = ({ pct, label, sub }: { pct: number; label: string; sub: string }) => {
      const r = 22;
      const c = 2 * Math.PI * r;
      return (
        <div className="flex items-center gap-3">
          <div className="relative w-14 h-14 flex items-center justify-center">
            <svg viewBox="0 0 56 56" className="w-full h-full -rotate-90">
              <circle cx="28" cy="28" r={r} fill="none" stroke="#E2E8F0" strokeWidth="5" />
              <circle cx="28" cy="28" r={r} fill="none" stroke="#7C3AED" strokeWidth="5" strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - pct / 100)} />
            </svg>
            <span className="absolute text-[11px] font-bold text-slate-900">{pct}%</span>
          </div>
          <div>
            <div className="text-xs font-bold text-slate-900">{label}</div>
            <div className="text-[11px] text-slate-500">{sub}</div>
          </div>
        </div>
      );
    };

    return (
      <div className="space-y-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSelectedId(null)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 font-medium"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back to Delivery &amp; Expediting
            </button>
            <div>
              <div className="text-[11px] font-mono text-violet-700 font-semibold">{selectedDelivery.poNumber} / {selectedDelivery.id}</div>
              <h1 className="text-lg font-bold text-slate-900">{selectedDelivery.supplierName} — {selectedDelivery.materialName}</h1>
            </div>
            <Badge variant={statusBadge(selectedDelivery.shipmentStatus)}>{selectedDelivery.shipmentStatus}</Badge>
            <Badge variant={riskBadge(selectedDelivery.deliveryRisk)}>{selectedDelivery.deliveryRisk} Risk</Badge>
          </div>
          <button
            type="button"
            onClick={() => { setUpdateTargetId(selectedDelivery.id); setUpdateQty(selectedDelivery.orderedQty); setUpdateEta(selectedDelivery.latestRevisedEta); setUpdateOpen(true); }}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700"
          >
            <Plus className="w-3.5 h-3.5" /> Record Supplier Update
          </button>
        </div>

        {/* SAP Ariba-style Receiving & Progress Card */}
        <Card className="p-4 space-y-4">
          <div className="text-sm font-bold text-emerald-700">Receiving &amp; Commitment Summary</div>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-4 items-center pb-4 border-b border-slate-100">
            <Ring pct={confPct} label="Confirmed" sub={`${selectedDelivery.confirmedQty.toLocaleString()} / ${selectedDelivery.orderedQty.toLocaleString()}`} />
            <Ring pct={shipPct} label="Shipped" sub={`${selectedDelivery.dispatchedQty.toLocaleString()} / ${selectedDelivery.orderedQty.toLocaleString()}`} />
            <Ring pct={recPct} label="Received" sub={`${selectedDelivery.receivedQty.toLocaleString()} / ${selectedDelivery.orderedQty.toLocaleString()}`} />
            <div className="rounded-lg border border-slate-200 p-3 bg-slate-50">
              <div className="text-[11px] text-slate-500">Estimated Delivery</div>
              <div className="text-lg font-bold text-violet-700 mt-0.5">{selectedDelivery.latestRevisedEta}</div>
              <div className="text-[10px] text-slate-400">Requested: {selectedDelivery.originalRequestedDate}</div>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pb-3 border-b border-slate-100">
            <div>
              <div className="text-[11px] font-bold text-slate-700 mb-1">Supplier</div>
              <div className="font-semibold text-slate-900">{selectedDelivery.supplierName}</div>
              <div className="text-slate-500">Contact: {selectedDelivery.supplierContact}</div>
            </div>
            <div>
              <div className="text-[11px] font-bold text-slate-700 mb-1">Bill to</div>
              <div className="text-slate-600">Manufacturing 360 Corporate HQ</div>
              <div className="text-slate-500">Chennai, Tamil Nadu 600032</div>
            </div>
            <div>
              <div className="text-[11px] font-bold text-slate-700 mb-1">Ship to / Deliver to</div>
              <div className="font-semibold text-slate-900">{selectedDelivery.plant} Plant</div>
              <div className="text-slate-500">Inbound Receiving Dock 2</div>
            </div>
          </div>

          <div className="flex flex-wrap justify-between items-center text-xs">
            <div><span className="font-semibold text-slate-700">Payment terms:</span> <span className="text-slate-500">Net 30 · 2% discount if paid in 15 days</span></div>
            <div><span className="text-slate-500">Material Code:</span> <span className="font-mono font-bold text-slate-900">{selectedDelivery.materialCode}</span></div>
          </div>
        </Card>

        {/* Graphical Schedule-Line / Goods Receipt Flow */}
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Purchase Order &amp; Schedule Line Flow</h2>
          <div className="flex flex-col md:flex-row items-start md:items-center gap-6 py-2">
            <div className="p-3 rounded-xl border-2 border-violet-500 bg-violet-50/50 w-56 shrink-0 space-y-1">
              <div className="font-mono font-bold text-violet-700">{selectedDelivery.poNumber}</div>
              <div className="text-[11px] text-emerald-700 font-semibold">✓ Ordering Completed</div>
              <div className="text-[10px] text-slate-500">Issued: {selectedDelivery.poIssueDate}</div>
              <div className="text-[10px] text-slate-500">Supplier: {selectedDelivery.supplierName}</div>
            </div>

            <div className="hidden md:block text-slate-300 font-bold text-lg">→</div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3 flex-1 w-full">
              {[
                { title: 'Schedule Line 1', status: 'Confirmed', date: selectedDelivery.supplierConfirmedDate || selectedDelivery.originalRequestedDate, qty: Math.round(selectedDelivery.orderedQty * 0.5) },
                { title: 'Schedule Line 2', status: selectedDelivery.shipmentStatus, date: selectedDelivery.latestRevisedEta, qty: Math.round(selectedDelivery.orderedQty * 0.5) },
                { title: 'Goods Receipt', status: selectedDelivery.receivedQty > 0 ? 'Partially Posted' : 'Awaiting Arrival', date: selectedDelivery.latestRevisedEta, qty: selectedDelivery.receivedQty },
              ].map((node) => (
                <div key={node.title} className="p-3 rounded-xl border border-slate-200 bg-slate-50 space-y-1">
                  <div className="font-bold text-slate-800">{node.title}</div>
                  <div className="text-[11px] text-emerald-700 font-semibold">● {node.status}</div>
                  <div className="text-[10px] text-slate-500">Date: {node.date}</div>
                  <div className="text-[10px] text-slate-500">Qty: {node.qty.toLocaleString()}</div>
                </div>
              ))}
            </div>
          </div>
        </Card>

        {/* Commitment History & Communication */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <Card className="p-4 space-y-2">
            <h3 className="text-sm font-bold text-slate-900">Commitment History</h3>
            {selectedDelivery.etaHistory.map((h, i) => (
              <div key={i} className="p-2 rounded-lg border border-slate-200 bg-slate-50">
                <div className="font-semibold text-slate-800">{h.date} — {h.note}</div>
                <div className="text-[10px] text-slate-400">Recorded by {h.by}</div>
              </div>
            ))}
          </Card>

          <Card className="p-4 space-y-2">
            <h3 className="text-sm font-bold text-slate-900">Supplier Communication</h3>
            {selectedDelivery.commsLog.map((c, i) => (
              <div key={i} className="p-2 rounded-lg border border-slate-200 bg-slate-50">
                <div className="font-semibold text-slate-800">{c.method}</div>
                <div className="text-slate-600">{c.note}</div>
                <div className="text-[10px] text-slate-400">{c.date}</div>
              </div>
            ))}
          </Card>
        </div>
      </div>
    );
  }
  return (
    <div className="space-y-4 text-xs">
      {/* Header */}
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Purchase Order Delivery &amp; Expediting</h1>
          <p className="text-xs text-slate-500 mt-0.5">Monitor supplier commitments, track inbound shipments, and proactively resolve delivery delays.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select value={plant} onChange={(e) => { setPlant(e.target.value as 'All Plants' | 'Chennai' | 'Bengaluru' | 'Hosur'); setPage(1); }} className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white font-medium">
            <option value="All Plants">All Plants</option>
            <option value="Chennai">Chennai</option>
            <option value="Bengaluru">Bengaluru</option>
            <option value="Hosur">Hosur</option>
          </select>
          <button type="button" onClick={() => showToast('Delivery tracker refreshed.')} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          <button type="button" onClick={handleExport} className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
            <Download className="w-3.5 h-3.5" /> Export
          </button>
          <button type="button" onClick={() => setUpdateOpen(true)} className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">
            <Plus className="w-3.5 h-3.5" /> Record Supplier Update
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
          { key: 'awaiting' as const, label: 'Awaiting Confirmation', val: kpis.awaiting, sub: 'Needs follow-up', icon: Clock },
          { key: 'confirmed' as const, label: 'Confirmed Deliveries', val: kpis.confirmed, sub: 'Committed by supplier', icon: CheckCircle2 },
          { key: 'delayed' as const, label: 'Delayed Deliveries', val: kpis.delayed, sub: 'Past promised ETA', icon: AlertTriangle },
          { key: 'at-risk' as const, label: 'At-Risk Deliveries', val: kpis.atRisk, sub: 'High / Critical impact', icon: AlertTriangle },
          { key: 'transit' as const, label: 'Shipments In Transit', val: kpis.transit, sub: 'Dispatched to plant', icon: Truck },
          { key: 'today' as const, label: 'Expected Today', val: kpis.today, sub: 'Inbound dock schedule', icon: PackageCheck },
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
        <div className="grid grid-cols-1 md:grid-cols-4 gap-2.5">
          <div className="md:col-span-2 relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
            <input
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              placeholder="Search PO number, supplier, material, or code..."
              className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-slate-200 text-xs"
            />
          </div>
          <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }} className="h-8 px-2 rounded-lg border border-slate-200 bg-white">
            <option value="All">All Shipment Statuses</option>
            <option value="Awaiting Confirmation">Awaiting Confirmation</option>
            <option value="Confirmed">Confirmed</option>
            <option value="In Transit">In Transit</option>
            <option value="Delayed in Transit">Delayed in Transit</option>
            <option value="Arrived at Plant">Arrived at Plant</option>
            <option value="Partially Delivered">Partially Delivered</option>
          </select>
          <button
            type="button"
            onClick={() => { setSearch(''); setPlant('All Plants'); setStatusFilter('All'); setKpiFilter('all'); setPage(1); }}
            className="h-8 px-3 rounded-lg border border-slate-200 text-slate-600 font-medium hover:bg-slate-50"
          >
            Clear All Filters
          </button>
        </div>
      </Card>

      {/* Main Delivery Tracker */}
      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">PO Number</th>
                <th className="py-2 pr-3">Supplier</th>
                <th className="py-2 pr-3">Material</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Ordered / Confirmed</th>
                <th className="py-2 pr-3">Pending</th>
                <th className="py-2 pr-3">Requested</th>
                <th className="py-2 pr-3">Latest ETA</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Risk</th>
                <th className="py-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {paged.map((d) => {
                const pending = Math.max(0, d.orderedQty - d.receivedQty);
                return (
                  <tr
                    key={d.id}
                    onClick={() => setSelectedId(d.id)}
                    className="cursor-pointer hover:bg-slate-50"
                  >
                    <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">{d.poNumber}</td>
                    <td className="py-2.5 pr-3 font-medium text-slate-800">{d.supplierName}</td>
                    <td className="py-2.5 pr-3">
                      <div>{d.materialName}</div>
                      <div className="text-[10px] text-slate-400 font-mono">{d.materialCode}</div>
                    </td>
                    <td className="py-2.5 pr-3">{d.plant}</td>
                    <td className="py-2.5 pr-3">{d.orderedQty.toLocaleString()} / {d.confirmedQty.toLocaleString()}</td>
                    <td className="py-2.5 pr-3 font-semibold">{pending.toLocaleString()}</td>
                    <td className="py-2.5 pr-3">{d.originalRequestedDate}</td>
                    <td className="py-2.5 pr-3 font-semibold">{d.latestRevisedEta}</td>
                    <td className="py-2.5 pr-3"><Badge variant={statusBadge(d.shipmentStatus)}>{d.shipmentStatus}</Badge></td>
                    <td className="py-2.5 pr-3"><Badge variant={riskBadge(d.deliveryRisk)}>{d.deliveryRisk}</Badge></td>
                    <td className="py-2.5" onClick={(e) => e.stopPropagation()}>
                      <button
                        type="button"
                        onClick={() => { setUpdateTargetId(d.id); setUpdateQty(d.orderedQty); setUpdateEta(d.latestRevisedEta); setUpdateOpen(true); }}
                        className="px-2 py-1 rounded bg-violet-50 text-violet-700 font-medium hover:bg-violet-100"
                      >
                        Update
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="flex items-center justify-between pt-3 mt-3 border-t border-slate-100 text-xs text-slate-500">
          <span>Showing {filtered.length === 0 ? 0 : (page - 1) * pageSize + 1}–{Math.min(page * pageSize, filtered.length)} of {filtered.length} schedules</span>
          <div className="flex items-center gap-1.5">
            <button type="button" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronLeft className="w-4 h-4" /></button>
            <span className="px-2 font-medium text-slate-700">Page {page} of {totalPages}</span>
            <button type="button" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="p-1 rounded border border-slate-200 disabled:opacity-40"><ChevronRight className="w-4 h-4" /></button>
          </div>
        </div>
      </Card>

      {/* Delay & Expediting Center */}
      <Card className="p-4 space-y-3">
        <h2 className="text-sm font-bold text-slate-900">Delay &amp; Expediting Center</h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {deliveries.filter((d) => d.deliveryRisk === 'Critical' || d.deliveryRisk === 'High').slice(0, 3).map((d) => (
            <div key={d.id} className="p-3 rounded-lg border border-slate-200 bg-slate-50 space-y-1.5">
              <div className="flex justify-between items-center">
                <span className="font-mono font-bold text-violet-700">{d.poNumber}</span>
                <Badge variant={riskBadge(d.deliveryRisk)}>{d.deliveryRisk}</Badge>
              </div>
              <div className="font-semibold text-slate-800">{d.supplierName} — {d.materialName}</div>
              <div className="text-[11px] text-slate-500">{d.delayReason || 'Confirmation overdue'} · {d.productionImpact}</div>
              <div className="flex justify-between items-center pt-1">
                <span className="text-[10px] text-slate-400">Owner: {d.owner}</span>
                <button type="button" onClick={() => showToast(`Reminder sent (Simulated) for ${d.poNumber}.`)} className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-violet-600 text-white text-[11px] font-semibold">
                  <Send className="w-3 h-3" /> Expedite
                </button>
              </div>
            </div>
          ))}
        </div>
      </Card>
      {/* Record Supplier Update Modal */}
      {updateOpen && (
        <div className="fixed inset-0 bg-slate-900/40 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-md p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">Record Supplier Update</h3>
              <button type="button" onClick={() => setUpdateOpen(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
            </div>
            <select value={updateTargetId} onChange={(e) => setUpdateTargetId(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
              {deliveries.slice(0, 10).map((d) => <option key={d.id} value={d.id}>{d.poNumber} — {d.supplierName}</option>)}
            </select>
            <select value={updateType} onChange={(e) => setUpdateType(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
              <option value="Delivery Confirmation">Delivery Confirmation</option>
              <option value="ETA Revision">ETA Revision</option>
              <option value="Shipment Dispatched">Shipment Dispatched</option>
              <option value="Delivery Delay">Delivery Delay</option>
            </select>
            <div className="grid grid-cols-2 gap-2">
              <input type="number" value={updateQty} onChange={(e) => setUpdateQty(Number(e.target.value))} placeholder="Confirmed Qty" className="h-8 px-2.5 rounded-lg border border-slate-200" />
              <input type="date" value={updateEta} onChange={(e) => setUpdateEta(e.target.value)} className="h-8 px-2.5 rounded-lg border border-slate-200" />
            </div>
            <textarea rows={3} value={updateNote} onChange={(e) => setUpdateNote(e.target.value)} placeholder="Supplier remarks..." className="w-full p-2 rounded-lg border border-slate-200" />
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setUpdateOpen(false)} className="px-3 py-1.5 rounded-lg border border-slate-200">Cancel</button>
              <button type="button" onClick={handleRecordUpdate} className="px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold">Save Update</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
