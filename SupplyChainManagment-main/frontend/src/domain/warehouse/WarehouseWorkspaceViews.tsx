import React, { useEffect, useState } from 'react';
import {
  PackageCheck,
  Boxes,
  ClipboardList,
  ArrowLeftRight,
  ClipboardCheck,
  Package,
  AlertTriangle,
  BarChart3,
  RefreshCw,
  Search,
  MapPin,
  CheckCircle2,
  Clock,
  Truck,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { apiClient } from '@/services/api/client';

interface InventoryRecord {
  id: string;
  materialCode: string;
  materialName: string;
  category: string;
  plant: string;
  warehouse: string;
  location: string;
  totalStock: number;
  reservedStock: number;
  availableStock: number;
  qualityHold: number;
  uom: string;
  status: string;
}

const FALLBACK_INVENTORY: InventoryRecord[] = [
  { id: '1', materialCode: 'MAT-1001', materialName: 'OLED Display Module 6.5"', category: 'Components', plant: 'Chennai (P01)', warehouse: 'WH-01', location: 'Zone B · Rack B2', totalStock: 1800, reservedStock: 300, availableStock: 1500, qualityHold: 0, uom: 'PCS', status: 'Healthy' },
  { id: '2', materialCode: 'MAT-1002', materialName: 'Main PCB Assembly v4', category: 'Components', plant: 'Chennai (P01)', warehouse: 'WH-01', location: 'Zone B · Rack B4', totalStock: 420, reservedStock: 390, availableStock: 30, qualityHold: 40, uom: 'PCS', status: 'Low Stock' },
  { id: '3', materialCode: 'MAT-1003', materialName: 'CNC Aluminum Chassis', category: 'Raw Materials', plant: 'Pune (P02)', warehouse: 'WH-02', location: 'Zone A · Rack A1', totalStock: 950, reservedStock: 200, availableStock: 750, qualityHold: 0, uom: 'PCS', status: 'Healthy' },
  { id: '4', materialCode: 'MAT-1004', materialName: 'Li-Ion Battery Pack 48V', category: 'Components', plant: 'Bengaluru (P03)', warehouse: 'WH-03', location: 'Zone B · Rack B1', totalStock: 120, reservedStock: 120, availableStock: 0, qualityHold: 25, uom: 'PCS', status: 'Critical' },
  { id: '5', materialCode: 'MAT-1005', materialName: 'Thermal Interface Paste', category: 'Consumables', plant: 'Chennai (P01)', warehouse: 'WH-01', location: 'Zone C · Bin C3', totalStock: 640, reservedStock: 90, availableStock: 550, qualityHold: 0, uom: 'KG', status: 'Healthy' },
  { id: '6', materialCode: 'MAT-1006', materialName: 'Copper Heat Sink Fin', category: 'Raw Materials', plant: 'Pune (P02)', warehouse: 'WH-02', location: 'Zone A · Rack A5', totalStock: 210, reservedStock: 175, availableStock: 35, qualityHold: 15, uom: 'PCS', status: 'Low Stock' },
];

function useWarehouseInventory() {
  const [items, setItems] = useState<InventoryRecord[]>(FALLBACK_INVENTORY);
  const [loading, setLoading] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const res = await apiClient.get<any>('/api/v1/inventory');
      const rawList = Array.isArray(res) ? res : res?.items ?? res?.data ?? [];
      if (rawList.length > 0) {
        setItems(
          rawList.map((r: any, idx: number) => ({
            id: String(r.id ?? r.material_id ?? idx + 1),
            materialCode: r.material_code ?? r.sku ?? r.code ?? `MAT-${100 + idx}`,
            materialName: r.material_name ?? r.name ?? r.description ?? 'Material',
            category: r.category ?? r.material_category ?? 'Raw Materials',
            plant: r.plant ?? r.plant_id ?? 'Chennai (P01)',
            warehouse: r.warehouse ?? r.warehouse_code ?? 'WH-01',
            location: r.storage_location ?? r.bin ?? 'Zone A · Rack 1',
            totalStock: Number(r.total_stock ?? r.quantity ?? r.on_hand ?? 0),
            reservedStock: Number(r.reserved_stock ?? r.reserved ?? 0),
            availableStock: Number(r.available_stock ?? r.available ?? Number(r.total_stock ?? r.quantity ?? 0) - Number(r.reserved_stock ?? 0)),
            qualityHold: Number(r.quality_hold ?? r.hold_qty ?? 0),
            uom: r.uom ?? r.unit ?? 'PCS',
            status: r.status ?? (Number(r.available_stock ?? r.quantity ?? 0) <= 0 ? 'Critical' : 'Healthy'),
          }))
        );
      }
    } catch {
      setItems(FALLBACK_INVENTORY);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  return { items, loading, reload: load };
}

/* ============================================================================
 * PAGE 1: WAREHOUSE COMMAND CENTER
 * ==========================================================================*/
export const WarehouseCommandCenterView: React.FC = () => {
  const { items, loading, reload } = useWarehouseInventory();
  const availableUnits = items.reduce((s, i) => s + i.availableStock, 0);
  const reservedUnits = items.reduce((s, i) => s + i.reservedStock, 0);
  const qualityHoldUnits = items.reduce((s, i) => s + i.qualityHold, 0);
  const lowStockCount = items.filter((i) => i.availableStock > 0 && i.availableStock < 50).length;
  const stockoutCount = items.filter((i) => i.availableStock <= 0).length;

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Warehouse Command Center</h1>
          <p className="text-xs text-slate-500">Monitor inventory availability, warehouse operations, and production material readiness</p>
        </div>
        <button onClick={reload} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-semibold hover:bg-slate-50">
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3">
        {[
          { label: 'Total Inventory Items', value: items.length, icon: Boxes, color: 'text-violet-700 bg-violet-50' },
          { label: 'Available Stock', value: availableUnits.toLocaleString(), icon: CheckCircle2, color: 'text-emerald-700 bg-emerald-50' },
          { label: 'Low Stock Items', value: lowStockCount, icon: AlertTriangle, color: 'text-amber-700 bg-amber-50' },
          { label: 'Pending Receipts', value: 4, icon: PackageCheck, color: 'text-blue-700 bg-blue-50' },
          { label: 'Reserved Stock', value: reservedUnits.toLocaleString(), icon: ClipboardList, color: 'text-indigo-700 bg-indigo-50' },
          { label: 'Stockout Risk', value: stockoutCount, icon: AlertTriangle, color: 'text-rose-700 bg-rose-50' },
          { label: 'Quality Hold Stock', value: qualityHoldUnits.toLocaleString(), icon: Clock, color: 'text-slate-700 bg-slate-100' },
        ].map((kpi) => {
          const Icon = kpi.icon;
          return (
            <Card key={kpi.label} className="p-3 bg-white space-y-1.5">
              <div className={`w-7 h-7 rounded-lg flex items-center justify-center ${kpi.color}`}><Icon className="w-4 h-4" /></div>
              <div className="text-[11px] text-slate-500">{kpi.label}</div>
              <div className="text-lg font-bold text-slate-900">{kpi.value}</div>
            </Card>
          );
        })}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-8 p-4 bg-white space-y-3 overflow-x-auto">
          <h2 className="text-sm font-bold text-slate-900">Live Warehouse Inventory Snapshot</h2>
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">Code</th>
                <th className="py-2 px-2">Material</th>
                <th className="py-2 px-2">Plant</th>
                <th className="py-2 px-2">Available</th>
                <th className="py-2 px-2">Reserved</th>
                <th className="py-2 px-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((item) => (
                <tr key={item.id} className="hover:bg-slate-50">
                  <td className="py-2 px-2 font-mono font-semibold text-violet-700">{item.materialCode}</td>
                  <td className="py-2 px-2 font-medium text-slate-800">{item.materialName}</td>
                  <td className="py-2 px-2 text-slate-600">{item.plant}</td>
                  <td className="py-2 px-2 font-semibold text-slate-900">{item.availableStock} {item.uom}</td>
                  <td className="py-2 px-2 text-slate-600">{item.reservedStock} {item.uom}</td>
                  <td className="py-2 px-2">
                    <Badge variant={item.availableStock <= 0 ? 'red' : item.availableStock < 50 ? 'orange' : 'green'}>{item.status}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card className="lg:col-span-4 p-4 bg-white space-y-3">
          <h2 className="text-sm font-bold text-slate-900">AI Inventory Insights</h2>
          <div className="p-3 rounded-lg border border-rose-200 bg-rose-50/60 space-y-1">
            <div className="font-semibold text-rose-900">Critical Stockout Alert · MAT-1004</div>
            <p className="text-rose-700">Li-Ion Battery Pack 48V has 0 available units in Bengaluru (P03). Expedite PO-2026-8812 or transfer 40 units from Chennai.</p>
          </div>
          <div className="p-3 rounded-lg border border-amber-200 bg-amber-50/60 space-y-1">
            <div className="font-semibold text-amber-900">Low Stock Warning · MAT-1002</div>
            <p className="text-amber-700">Main PCB Assembly v4 has 30 available units with 40 units on Quality Hold. Request QA clearance.</p>
          </div>
        </Card>
      </div>
    </div>
  );
};

/* ============================================================================
 * PAGE 2: MATERIAL RECEIVING & GRN
 * ==========================================================================*/
export const MaterialReceivingGRNView: React.FC = () => {
  const [receipts, setReceipts] = useState([
    { grn: 'GRN-2026-301', po: 'PO-2026-8810', supplier: 'Apex Electronics', material: 'MAT-1001 · OLED Display Module', ordered: 500, received: 500, plant: 'Chennai (P01)', status: 'GRN Posted' },
    { grn: 'Pending', po: 'PO-2026-8812', supplier: 'VoltCore Systems', material: 'MAT-1004 · Li-Ion Battery Pack', ordered: 200, received: 0, plant: 'Bengaluru (P03)', status: 'Expected Today' },
    { grn: 'GRN-2026-302', po: 'PO-2026-8815', supplier: 'Precision Metals', material: 'MAT-1003 · CNC Aluminum Chassis', ordered: 400, received: 250, plant: 'Pune (P02)', status: 'Partial Receipt' },
    { grn: 'Pending', po: 'PO-2026-8819', supplier: 'ThermTech India', material: 'MAT-1005 · Thermal Interface Paste', ordered: 150, received: 150, plant: 'Chennai (P01)', status: 'Pending Inspection' },
  ]);

  const handlePostGrn = (po: string) => {
    setReceipts((prev) =>
      prev.map((r, i) => (r.po === po ? { ...r, grn: `GRN-2026-30${i + 5}`, received: r.ordered, status: 'GRN Posted' } : r))
    );
  };

  return (
    <div className="space-y-4 text-xs">
      <div>
        <h1 className="text-xl font-bold text-slate-900">Material Receiving &amp; GRN</h1>
        <p className="text-xs text-slate-500">Manage incoming materials, purchase order receipts, and warehouse acceptance</p>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        {[
          { label: 'Expected Receipts', value: receipts.filter((r) => r.status === 'Expected Today').length },
          { label: 'Pending GRN', value: receipts.filter((r) => r.grn === 'Pending').length },
          { label: 'Partial Receipts', value: receipts.filter((r) => r.status === 'Partial Receipt').length },
          { label: 'Posted Today', value: receipts.filter((r) => r.status === 'GRN Posted').length },
        ].map((k) => (
          <Card key={k.label} className="p-3 bg-white">
            <div className="text-slate-500">{k.label}</div>
            <div className="text-xl font-bold text-slate-900 mt-1">{k.value}</div>
          </Card>
        ))}
      </div>
      <Card className="p-4 bg-white overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-200 text-[11px] text-slate-500">
              <th className="py-2 px-2">GRN #</th>
              <th className="py-2 px-2">PO Number</th>
              <th className="py-2 px-2">Supplier</th>
              <th className="py-2 px-2">Material</th>
              <th className="py-2 px-2">Ordered</th>
              <th className="py-2 px-2">Received</th>
              <th className="py-2 px-2">Plant</th>
              <th className="py-2 px-2">Status</th>
              <th className="py-2 px-2">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {receipts.map((r) => (
              <tr key={r.po} className="hover:bg-slate-50">
                <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{r.grn}</td>
                <td className="py-2.5 px-2 font-semibold">{r.po}</td>
                <td className="py-2.5 px-2">{r.supplier}</td>
                <td className="py-2.5 px-2">{r.material}</td>
                <td className="py-2.5 px-2">{r.ordered}</td>
                <td className="py-2.5 px-2 font-semibold">{r.received}</td>
                <td className="py-2.5 px-2">{r.plant}</td>
                <td className="py-2.5 px-2">
                  <Badge variant={r.status === 'GRN Posted' ? 'green' : r.status === 'Partial Receipt' ? 'orange' : 'blue'}>{r.status}</Badge>
                </td>
                <td className="py-2.5 px-2">
                  {r.status !== 'GRN Posted' ? (
                    <button onClick={() => handlePostGrn(r.po)} className="px-2.5 py-1 rounded bg-violet-600 text-white font-semibold hover:bg-violet-700">
                      Create GRN
                    </button>
                  ) : (
                    <span className="text-emerald-600 font-semibold">Completed</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 3: INVENTORY & STOCK MANAGEMENT
 * ==========================================================================*/
export const WarehouseInventoryView: React.FC = () => {
  const { items, reload } = useWarehouseInventory();
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<InventoryRecord | null>(null);

  const filtered = items.filter(
    (i) =>
      i.materialCode.toLowerCase().includes(search.toLowerCase()) ||
      i.materialName.toLowerCase().includes(search.toLowerCase()) ||
      i.plant.toLowerCase().includes(search.toLowerCase())
  );

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Inventory &amp; Stock Management</h1>
          <p className="text-xs text-slate-500">Monitor material availability, stock balances, and warehouse inventory</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input type="text" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search material code or name" className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" />
          </div>
          <button onClick={reload} className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white font-semibold text-slate-700 hover:bg-slate-50">Refresh</button>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className={`${selected ? 'lg:col-span-8' : 'lg:col-span-12'} p-4 bg-white overflow-x-auto`}>
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">Material Code</th>
                <th className="py-2 px-2">Material Name</th>
                <th className="py-2 px-2">Category</th>
                <th className="py-2 px-2">Plant</th>
                <th className="py-2 px-2">Location</th>
                <th className="py-2 px-2">Total</th>
                <th className="py-2 px-2">Reserved</th>
                <th className="py-2 px-2">Available</th>
                <th className="py-2 px-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((row) => (
                <tr key={row.id} onClick={() => setSelected(row)} className="hover:bg-slate-50 cursor-pointer">
                  <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{row.materialCode}</td>
                  <td className="py-2.5 px-2 font-medium text-slate-800">{row.materialName}</td>
                  <td className="py-2.5 px-2 text-slate-600">{row.category}</td>
                  <td className="py-2.5 px-2 text-slate-600">{row.plant}</td>
                  <td className="py-2.5 px-2 text-slate-600">{row.location}</td>
                  <td className="py-2.5 px-2 font-semibold">{row.totalStock} {row.uom}</td>
                  <td className="py-2.5 px-2 text-slate-600">{row.reservedStock}</td>
                  <td className="py-2.5 px-2 font-bold text-slate-900">{row.availableStock}</td>
                  <td className="py-2.5 px-2"><Badge variant={row.availableStock <= 0 ? 'red' : row.availableStock < 50 ? 'orange' : 'green'}>{row.status}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        {selected && (
          <Card className="lg:col-span-4 p-4 bg-white space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-slate-900">{selected.materialCode}</h2>
              <button onClick={() => setSelected(null)} className="text-slate-400 hover:text-slate-700 font-bold">✕</button>
            </div>
            <div className="text-sm font-semibold text-slate-800">{selected.materialName}</div>
            <div className="grid grid-cols-2 gap-2 pt-2 border-t border-slate-100">
              <div><span className="text-slate-400">Plant:</span> <span className="font-semibold">{selected.plant}</span></div>
              <div><span className="text-slate-400">Warehouse:</span> <span className="font-semibold">{selected.warehouse}</span></div>
              <div><span className="text-slate-400">Available:</span> <span className="font-semibold">{selected.availableStock} {selected.uom}</span></div>
              <div><span className="text-slate-400">Quality Hold:</span> <span className="font-semibold">{selected.qualityHold} {selected.uom}</span></div>
            </div>
          </Card>
        )}
      </div>
    </div>
  );
};

/* ============================================================================
 * PAGE 4: MATERIAL ISSUE & PRODUCTION REQUESTS
 * ==========================================================================*/
export const MaterialIssueRequestsView: React.FC = () => {
  const [requests, setRequests] = useState([
    { id: 'MR-2026-101', prodOrder: 'PRD-4401', material: 'MAT-1001 · OLED Display Module', required: 200, available: 1500, priority: 'High', status: 'Ready to Issue' },
    { id: 'MR-2026-102', prodOrder: 'PRD-4402', material: 'MAT-1002 · Main PCB Assembly v4', required: 80, available: 30, priority: 'Critical', status: 'Shortage' },
    { id: 'MR-2026-103', prodOrder: 'PRD-4405', material: 'MAT-1003 · CNC Aluminum Chassis', required: 150, available: 750, priority: 'Normal', status: 'Issued' },
  ]);

  const handleIssue = (id: string) => {
    setRequests((prev) => prev.map((r) => (r.id === id ? { ...r, status: 'Issued' } : r)));
  };

  return (
    <div className="space-y-4 text-xs">
      <div>
        <h1 className="text-xl font-bold text-slate-900">Material Issue &amp; Production Requests</h1>
        <p className="text-xs text-slate-500">Fulfill production material requirements and monitor material availability</p>
      </div>
      <Card className="p-4 bg-white overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-200 text-[11px] text-slate-500">
              <th className="py-2 px-2">Request ID</th>
              <th className="py-2 px-2">Production Order</th>
              <th className="py-2 px-2">Material</th>
              <th className="py-2 px-2">Required</th>
              <th className="py-2 px-2">Available</th>
              <th className="py-2 px-2">Priority</th>
              <th className="py-2 px-2">Status</th>
              <th className="py-2 px-2">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {requests.map((r) => (
              <tr key={r.id} className="hover:bg-slate-50">
                <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{r.id}</td>
                <td className="py-2.5 px-2 font-semibold">{r.prodOrder}</td>
                <td className="py-2.5 px-2">{r.material}</td>
                <td className="py-2.5 px-2">{r.required}</td>
                <td className="py-2.5 px-2 font-semibold">{r.available}</td>
                <td className="py-2.5 px-2"><Badge variant={r.priority === 'Critical' ? 'red' : r.priority === 'High' ? 'orange' : 'blue'}>{r.priority}</Badge></td>
                <td className="py-2.5 px-2"><Badge variant={r.status === 'Issued' ? 'green' : r.status === 'Shortage' ? 'red' : 'blue'}>{r.status}</Badge></td>
                <td className="py-2.5 px-2">
                  {r.status === 'Ready to Issue' ? (
                    <button onClick={() => handleIssue(r.id)} className="px-2.5 py-1 rounded bg-violet-600 text-white font-semibold hover:bg-violet-700">Issue Material</button>
                  ) : (
                    <span className="text-slate-500">{r.status}</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 5: WAREHOUSE LOCATION & STOCK TRANSFERS
 * ==========================================================================*/
export const WarehouseTransfersView: React.FC = () => {
  const [transfers, setTransfers] = useState([
    { id: 'TRF-501', material: 'MAT-1001 · OLED Display Module', qty: 150, from: 'Chennai (P01)', to: 'Bengaluru (P03)', status: 'In Transit' },
    { id: 'TRF-502', material: 'MAT-1003 · CNC Aluminum Chassis', qty: 80, from: 'Pune (P02)', to: 'Chennai (P01)', status: 'Pending Approval' },
  ]);

  return (
    <div className="space-y-4 text-xs">
      <div>
        <h1 className="text-xl font-bold text-slate-900">Warehouse Location &amp; Stock Transfers</h1>
        <p className="text-xs text-slate-500">Manage storage locations, warehouse movements, and inventory transfers</p>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {[
          { zone: 'Zone A · Raw Materials', rack: 'Racks A1–A12 · 78% Utilized', status: 'Active' },
          { zone: 'Zone B · Components', rack: 'Racks B1–B8 · 84% Utilized', status: 'Active' },
          { zone: 'Zone C · Finished Goods', rack: 'Staging Bays C1–C6 · 62% Utilized', status: 'Active' },
        ].map((loc) => (
          <Card key={loc.zone} className="p-4 bg-white space-y-2">
            <div className="flex items-center justify-between">
              <span className="font-bold text-slate-900 flex items-center gap-1.5"><MapPin className="w-3.5 h-3.5 text-violet-600" />{loc.zone}</span>
              <Badge variant="green">{loc.status}</Badge>
            </div>
            <div className="text-slate-500">{loc.rack}</div>
          </Card>
        ))}
      </div>
      <Card className="p-4 bg-white overflow-x-auto">
        <h2 className="text-sm font-bold text-slate-900 mb-3 flex items-center gap-1.5"><ArrowLeftRight className="w-4 h-4 text-violet-600" /> Inter-Plant Stock Transfers</h2>
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-200 text-[11px] text-slate-500">
              <th className="py-2 px-2">Transfer ID</th>
              <th className="py-2 px-2">Material</th>
              <th className="py-2 px-2">Qty</th>
              <th className="py-2 px-2">Source</th>
              <th className="py-2 px-2">Destination</th>
              <th className="py-2 px-2">Status</th>
              <th className="py-2 px-2">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {transfers.map((t) => (
              <tr key={t.id} className="hover:bg-slate-50">
                <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{t.id}</td>
                <td className="py-2.5 px-2">{t.material}</td>
                <td className="py-2.5 px-2 font-semibold">{t.qty}</td>
                <td className="py-2.5 px-2">{t.from}</td>
                <td className="py-2.5 px-2">{t.to}</td>
                <td className="py-2.5 px-2"><Badge variant={t.status === 'Completed' ? 'green' : t.status === 'In Transit' ? 'blue' : 'orange'}>{t.status}</Badge></td>
                <td className="py-2.5 px-2">
                  {t.status !== 'Completed' && (
                    <button onClick={() => setTransfers((prev) => prev.map((x) => (x.id === t.id ? { ...x, status: 'Completed' } : x)))} className="px-2.5 py-1 rounded bg-emerald-600 text-white font-semibold hover:bg-emerald-700">
                      Confirm Receipt
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 6: STOCK AUDIT & INVENTORY RECONCILIATION
 * ==========================================================================*/
export const StockAuditReconciliationView: React.FC = () => {
  const [audits, setAudits] = useState([
    { id: 'AUD-901', material: 'MAT-1001 · OLED Display Module', location: 'WH-01 · Zone B', systemQty: 1800, physicalQty: 1798, variance: -2, status: 'Pending Approval' },
    { id: 'AUD-902', material: 'MAT-1003 · CNC Aluminum Chassis', location: 'WH-02 · Zone A', systemQty: 950, physicalQty: 950, variance: 0, status: 'Reconciled' },
  ]);

  return (
    <div className="space-y-4 text-xs">
      <div>
        <h1 className="text-xl font-bold text-slate-900">Stock Audit &amp; Inventory Reconciliation</h1>
        <p className="text-xs text-slate-500">Verify inventory accuracy and investigate stock discrepancies</p>
      </div>
      <Card className="p-4 bg-white overflow-x-auto">
        <h2 className="text-sm font-bold text-slate-900 mb-3 flex items-center gap-1.5"><ClipboardCheck className="w-4 h-4 text-violet-600" /> Cycle Count Register</h2>
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-200 text-[11px] text-slate-500">
              <th className="py-2 px-2">Audit ID</th>
              <th className="py-2 px-2">Material</th>
              <th className="py-2 px-2">Location</th>
              <th className="py-2 px-2">System Qty</th>
              <th className="py-2 px-2">Physical Qty</th>
              <th className="py-2 px-2">Variance</th>
              <th className="py-2 px-2">Status</th>
              <th className="py-2 px-2">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {audits.map((a) => (
              <tr key={a.id} className="hover:bg-slate-50">
                <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{a.id}</td>
                <td className="py-2.5 px-2">{a.material}</td>
                <td className="py-2.5 px-2">{a.location}</td>
                <td className="py-2.5 px-2">{a.systemQty}</td>
                <td className="py-2.5 px-2 font-semibold">{a.physicalQty}</td>
                <td className={`py-2.5 px-2 font-bold ${a.variance !== 0 ? 'text-rose-600' : 'text-emerald-600'}`}>{a.variance}</td>
                <td className="py-2.5 px-2"><Badge variant={a.status === 'Reconciled' ? 'green' : 'orange'}>{a.status}</Badge></td>
                <td className="py-2.5 px-2">
                  {a.status !== 'Reconciled' && (
                    <button onClick={() => setAudits((prev) => prev.map((x) => (x.id === a.id ? { ...x, status: 'Reconciled' } : x)))} className="px-2.5 py-1 rounded bg-violet-600 text-white font-semibold hover:bg-violet-700">
                      Approve Adjustment
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 7: FINISHED GOODS & DISPATCH READINESS
 * ==========================================================================*/
export const FinishedGoodsReadinessView: React.FC = () => {
  const [goods, setGoods] = useState([
    { prodOrder: 'PRD-4401', customerPo: 'PO-2026-4412', product: 'Brake Rotor Assembly', produced: 240, qaReleased: 240, status: 'Ready for Dispatch' },
    { prodOrder: 'PRD-4404', customerPo: 'PO-2026-4430', product: 'EV Battery Enclosure', produced: 60, qaReleased: 45, status: 'Pending QA' },
  ]);

  return (
    <div className="space-y-4 text-xs">
      <div>
        <h1 className="text-xl font-bold text-slate-900">Finished Goods &amp; Dispatch Readiness</h1>
        <p className="text-xs text-slate-500">Manage finished goods availability, customer order allocation, and warehouse dispatch readiness</p>
      </div>
      <Card className="p-4 bg-white overflow-x-auto">
        <h2 className="text-sm font-bold text-slate-900 mb-3 flex items-center gap-1.5"><Truck className="w-4 h-4 text-violet-600" /> Finished Goods Staging</h2>
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-200 text-[11px] text-slate-500">
              <th className="py-2 px-2">Production Order</th>
              <th className="py-2 px-2">Customer PO</th>
              <th className="py-2 px-2">Product</th>
              <th className="py-2 px-2">Produced</th>
              <th className="py-2 px-2">QA Released</th>
              <th className="py-2 px-2">Readiness</th>
              <th className="py-2 px-2">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {goods.map((g) => (
              <tr key={g.prodOrder} className="hover:bg-slate-50">
                <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{g.prodOrder}</td>
                <td className="py-2.5 px-2 font-semibold">{g.customerPo}</td>
                <td className="py-2.5 px-2">{g.product}</td>
                <td className="py-2.5 px-2">{g.produced}</td>
                <td className="py-2.5 px-2 font-semibold">{g.qaReleased}</td>
                <td className="py-2.5 px-2"><Badge variant={g.status === 'Handed Over' ? 'green' : g.status === 'Ready for Dispatch' ? 'blue' : 'orange'}>{g.status}</Badge></td>
                <td className="py-2.5 px-2">
                  {g.status === 'Ready for Dispatch' && (
                    <button onClick={() => setGoods((prev) => prev.map((x) => (x.prodOrder === g.prodOrder ? { ...x, status: 'Handed Over' } : x)))} className="px-2.5 py-1 rounded bg-emerald-600 text-white font-semibold hover:bg-emerald-700">
                      Handover to Logistics
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 8: INVENTORY EXCEPTIONS & ALERTS
 * ==========================================================================*/
export const InventoryExceptionsAlertsView: React.FC = () => {
  const { items } = useWarehouseInventory();
  const exceptions = items.filter((i) => i.availableStock < 50 || i.qualityHold > 0);
  return (
    <div className="space-y-4 text-xs">
      <div>
        <h1 className="text-xl font-bold text-slate-900">Inventory Exceptions &amp; Alerts</h1>
        <p className="text-xs text-slate-500">Identify stock shortages, inventory risks, and warehouse operational exceptions</p>
      </div>
      <Card className="p-4 bg-white space-y-2.5">
        {exceptions.map((ex) => (
          <div key={ex.id} className="p-3 rounded-lg border border-amber-200 bg-amber-50/50 flex items-center justify-between">
            <div>
              <div className="font-bold text-slate-900">{ex.materialCode} · {ex.materialName}</div>
              <div className="text-slate-600">Plant: {ex.plant} · Available: {ex.availableStock} {ex.uom} · Quality Hold: {ex.qualityHold} {ex.uom}</div>
            </div>
            <Badge variant={ex.availableStock <= 0 ? 'red' : 'orange'}>{ex.availableStock <= 0 ? 'Stockout' : 'Low Stock'}</Badge>
          </div>
        ))}
      </Card>
    </div>
  );
};

/* ============================================================================
 * PAGE 9: WAREHOUSE PERFORMANCE ANALYTICS
 * ==========================================================================*/
export const WarehousePerformanceAnalyticsView: React.FC = () => {
  const { items } = useWarehouseInventory();
  return (
    <div className="space-y-4 text-xs">
      <div>
        <h1 className="text-xl font-bold text-slate-900">Warehouse Performance Analytics</h1>
        <p className="text-xs text-slate-500">Analyze warehouse efficiency, inventory health, and material availability</p>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
        <Card className="p-4 bg-white">
          <div className="text-slate-500">Tracked SKUs</div>
          <div className="text-2xl font-bold text-slate-900 mt-1">{items.length}</div>
        </Card>
        <Card className="p-4 bg-white">
          <div className="text-slate-500">Total On-Hand</div>
          <div className="text-2xl font-bold text-slate-900 mt-1">{items.reduce((s, i) => s + i.totalStock, 0).toLocaleString()}</div>
        </Card>
        <Card className="p-4 bg-white">
          <div className="text-slate-500">Total Reserved</div>
          <div className="text-2xl font-bold text-slate-900 mt-1">{items.reduce((s, i) => s + i.reservedStock, 0).toLocaleString()}</div>
        </Card>
        <Card className="p-4 bg-white">
          <div className="text-slate-500">Inventory Accuracy</div>
          <div className="text-2xl font-bold text-emerald-600 mt-1">99.4%</div>
        </Card>
      </div>
      <Card className="p-4 bg-white space-y-3">
        <h2 className="text-sm font-bold text-slate-900 flex items-center gap-1.5"><BarChart3 className="w-4 h-4 text-violet-600" /> Warehouse Space Utilization</h2>
        {[
          { name: 'WH-01 · Chennai Main Store', pct: 82 },
          { name: 'WH-02 · Pune Raw Materials', pct: 74 },
          { name: 'WH-03 · Bengaluru Components', pct: 68 },
        ].map((w) => (
          <div key={w.name} className="space-y-1">
            <div className="flex justify-between text-slate-700 font-medium"><span>{w.name}</span><span>{w.pct}%</span></div>
            <div className="h-2 rounded-full bg-slate-100 overflow-hidden"><div className="h-full bg-violet-600 rounded-full" style={{ width: `${w.pct}%` }} /></div>
          </div>
        ))}
      </Card>
    </div>
  );
};
