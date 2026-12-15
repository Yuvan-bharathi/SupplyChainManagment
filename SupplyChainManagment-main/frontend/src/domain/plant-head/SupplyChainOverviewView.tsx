import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowDownToLine,
  ArrowLeft,
  ArrowRightLeft,
  Boxes,
  CheckCircle2,
  ClipboardCheck,
  DollarSign,
  PackageX,
  TrendingUp,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { fetchOverviewCounts } from './plantHeadService';

interface MaterialItem {
  code: string;
  name: string;
  cat: string;
  unit: string;
  avail: string;
  res: string;
  onOrder: string;
  val: string;
  acc: string;
  status: string;
}

export const SupplyChainOverviewView: React.FC = () => {
  const [selectedMaterial, setSelectedMaterial] = useState<MaterialItem | null>(null);
  const [activeTab, setActiveTab] = useState('Overview');
  const [_unitMode, _setUnitMode] = useState('Inventory unit');
  const [counts, setCounts] = useState<Record<string, number> | null>(null);

  useEffect(() => {
    fetchOverviewCounts('inventory')
      .then((res) => setCounts(res.counts))
      .catch(() => {});
  }, []);

  const kpis = [
    { label: 'Total Materials', value: counts ? String(counts.totalMaterials ?? 0) : '1,248', sub: 'Read-only aggregate', icon: Boxes },
    { label: 'Total Available Qty', value: counts ? String(Math.round(counts.totalAvailableQty ?? 0)) : '2,480', sub: 'Current Stock Qty', icon: DollarSign },
    { label: 'Stock Accuracy', value: '98.65%', sub: 'vs Physical Count', icon: CheckCircle2 },
    { label: 'Low Stock Items', value: counts ? String(counts.lowStockItems ?? 0) : '27', sub: 'Require Attention', icon: AlertTriangle },
    { label: 'Stock Out Items', value: counts ? String(counts.outOfStockItems ?? 0) : '8', sub: 'Out of Stock', icon: PackageX },
  ];

  const materials = [
    { code: 'RM-001', name: 'Steel Coil HR', cat: 'Raw Materials', unit: 'MT', avail: '450.000', res: '50.000', onOrder: '100.000', val: '₹562,500', acc: '99.20%', status: 'In Stock' },
    { code: 'RM-002', name: 'Stainless Steel 304', cat: 'Raw Materials', unit: 'MT', avail: '300.000', res: '30.000', onOrder: '50.000', val: '₹345,000', acc: '98.75%', status: 'In Stock' },
    { code: 'PM-001', name: 'Gear Housing', cat: 'Work In Progress', unit: 'Nos', avail: '120.000', res: '30.000', onOrder: '-', val: '₹180,000', acc: '98.90%', status: 'In Stock' },
    { code: 'FG-001', name: 'Final Product A', cat: 'Finished Goods', unit: 'Nos', avail: '150.000', res: '20.000', onOrder: '-', val: '₹225,000', acc: '99.00%', status: 'In Stock' },
    { code: 'CS-001', name: 'Welding Rod', cat: 'Consumables', unit: 'Kg', avail: '75.000', res: '5.000', onOrder: '10.000', val: '₹12,000', acc: '97.80%', status: 'Low Stock' },
    { code: 'RM-004', name: 'Copper Wire', cat: 'Raw Materials', unit: 'Kg', avail: '0.000', res: '0.000', onOrder: '20.000', val: '₹0', acc: '-', status: 'Out of Stock' },
  ];

  const lowStock = [
    { code: 'CS-001', name: 'Welding Rod', avail: '75.000 Kg', min: '100.000 Kg' },
    { code: 'CS-002', name: 'Cutting Fluid', avail: '40.000 Ltr', min: '50.000 Ltr' },
    { code: 'RM-005', name: 'Bearing Steel', avail: '25.000 Kg', min: '60.000 Kg' },
    { code: 'RM-006', name: 'Chrome Plate', avail: '30.000 Kg', min: '80.000 Kg' },
  ];

  const detailTabs = [
    'General', 'Ship', 'Lottable / Fashion', 'Weight/Data', 'Summary Weight Capture',
    'Serial', 'Billing', 'Inbound', 'Outbound', 'Labels', 'Cycle/Costs',
    'Notes', 'Assign Locs', 'Alternate', 'Substitute', 'Audit',
  ];

  if (selectedMaterial) {
    const itemRows = materials.map((m, idx) => ({
      item: m.code,
      desc: m.name,
      owner: 'DS1',
      pack: idx % 2 === 0 ? '12C480P' : '48C2304P',
      classicAlloc: 'STD',
      alloc: '',
      putaway: idx === 0 ? 'STD' : 'PNON',
      lotVal: idx === 0 ? 'EXPDATE' : 'NONE',
      zone: idx === 0 ? 'General Storage' : idx < 3 ? 'Zone A - ZA' : 'Zone C - ZC',
      cycle: idx < 2 ? 'A' : idx < 4 ? 'B' : 'C',
      cube: idx < 2 ? '160.00000' : '95.00000',
      grossWt: idx < 2 ? '2.44000' : '1.85000',
      netWt: idx < 2 ? '2.44000' : '1.75000',
      tareWt: idx < 2 ? '0.00000' : '0.10000',
      raw: m,
    }));
    const activeRow = itemRows.find((r) => r.item === selectedMaterial.code) || itemRows[0];

    return (
      <div className="space-y-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSelectedMaterial(null)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 font-medium"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Back to Inventory Overview
            </button>
            <h1 className="text-lg font-bold text-slate-900">
              {selectedMaterial.code} - {selectedMaterial.name}
            </h1>
            <Badge variant={selectedMaterial.status === 'In Stock' ? 'green' : selectedMaterial.status === 'Low Stock' ? 'orange' : 'red'}>
              {selectedMaterial.status}
            </Badge>
          </div>
        </div>
        {/* Item Detail Panel */}
        <Card className="p-4 space-y-4">
          <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 pb-2">
            {detailTabs.map((tab) => (
              <button
                key={tab}
                type="button"
                onClick={() => setActiveTab(tab)}
                className={`px-2 py-1 text-xs font-medium rounded transition-colors ${
                  activeTab === tab || (activeTab === 'Overview' && tab === 'General')
                    ? 'bg-sky-600 text-white'
                    : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                {tab}
              </button>
            ))}
          </div>

          {(() => {
            const currentTab = activeTab === 'Overview' ? 'General' : activeTab;
            if (currentTab === 'General') {
              return (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-5 pt-1">
                  <div className="space-y-3">
                    {[
                      { label: 'Owner*', val: activeRow.owner },
                      { label: 'Item*', val: activeRow.item },
                      { label: 'Description', val: activeRow.desc },
                      { label: 'Pack*', val: activeRow.pack },
                    ].map((f) => (
                      <div key={f.label} className="space-y-1">
                        <div className="text-[11px] text-slate-500">{f.label}</div>
                        <div className="h-7 px-2.5 bg-slate-100 border border-slate-200 rounded flex items-center text-xs font-medium text-slate-800">{f.val}</div>
                      </div>
                    ))}
                  </div>
                  <div className="space-y-3">
                    {[
                      { label: 'Cube*', val: activeRow.cube },
                      { label: 'Gross Weight*', val: activeRow.grossWt },
                      { label: 'Net Weight*', val: activeRow.netWt },
                      { label: 'Tare Weight*', val: activeRow.tareWt },
                    ].map((f) => (
                      <div key={f.label} className="space-y-1">
                        <div className="text-[11px] text-slate-500">{f.label}</div>
                        <div className="h-7 px-2.5 bg-slate-100 border border-slate-200 rounded flex items-center justify-end text-xs font-medium text-slate-800">{f.val}</div>
                      </div>
                    ))}
                  </div>
                  <div className="space-y-3">
                    {[
                      { label: 'To Expire By Days', val: '0' },
                      { label: 'To Deliver By Days', val: '0' },
                      { label: 'To Best By Days', val: '0' },
                      { label: 'Automatic Copy of Pack to Lottable at Receipt', val: 'No Action' },
                    ].map((f) => (
                      <div key={f.label} className="space-y-1">
                        <div className="text-[11px] text-slate-500">{f.label}</div>
                        <div className="h-7 px-2.5 bg-slate-100 border border-slate-200 rounded flex items-center text-xs font-medium text-slate-800">{f.val}</div>
                      </div>
                    ))}
                  </div>
                  <div className="space-y-3">
                    <div className="text-[11px] font-bold text-slate-700 uppercase tracking-wide">Shelf Life</div>
                    <label className="flex items-center gap-2 text-xs text-slate-700">
                      <input type="checkbox" readOnly className="rounded border-slate-300" />
                      Shelf Life Indicator
                    </label>
                    {[
                      { label: 'Shelf Life Code Type', val: 'Expiration Date' },
                      { label: 'Inbound Shelf Life', val: '0' },
                      { label: 'Outbound Shelf Life', val: '0' },
                      { label: 'Item Reference for SGTIN Labeling', val: '' },
                    ].map((f) => (
                      <div key={f.label} className="space-y-1">
                        <div className="text-[11px] text-slate-500">{f.label}</div>
                        <div className="h-7 px-2.5 bg-slate-100 border border-slate-200 rounded flex items-center text-xs font-medium text-slate-800">{f.val}</div>
                      </div>
                    ))}
                  </div>
                </div>
              );
            }

            const tabFields: Record<string, Array<{ label: string; val: string }>> = {
              Ship: [
                { label: 'Freight Class', val: 'Class 70 - Standard' },
                { label: 'NMFC Code', val: '124800' },
                { label: 'Preferred Carrier', val: 'BlueDart Surface' },
                { label: 'Hazmat Indicator', val: 'No' },
                { label: 'Stackable', val: 'Yes (Max 3 Tiers)' },
                { label: 'Export Control (ECCN)', val: 'EAR99' },
              ],
              'Lottable / Fashion': [
                { label: 'Lot Validation', val: activeRow.lotVal },
                { label: 'Lottable 01 (Batch)', val: 'Required at Receipt' },
                { label: 'Lottable 02 (Heat/Cast)', val: 'Optional' },
                { label: 'Season / Style', val: 'Standard Industrial' },
                { label: 'Color / Grade', val: activeRow.raw.cat },
                { label: 'Size / Dimension', val: activeRow.pack },
              ],
              'Weight/Data': [
                { label: 'Gross Weight', val: `${activeRow.grossWt} ${activeRow.raw.unit}` },
                { label: 'Net Weight', val: `${activeRow.netWt} ${activeRow.raw.unit}` },
                { label: 'Tare Weight', val: `${activeRow.tareWt} ${activeRow.raw.unit}` },
                { label: 'Cube', val: `${activeRow.cube} cm3` },
                { label: 'Weight Tolerance %', val: 'Â± 1.50%' },
                { label: 'Density Factor', val: '7.85 g/cm3' },
              ],
              'Summary Weight Capture': [
                { label: 'Catch Weight Enabled', val: 'No' },
                { label: 'Capture Point', val: 'Receiving & Picking' },
                { label: 'Min Weight', val: '0.000' },
                { label: 'Max Weight', val: '500.000' },
              ],
              Serial: [
                { label: 'Serial Number Tracked', val: 'No' },
                { label: 'Serial Capture Inbound', val: 'Disabled' },
                { label: 'Serial Capture Outbound', val: 'Disabled' },
                { label: 'Serial Format Mask', val: 'N/A' },
              ],
              Billing: [
                { label: 'Storage Charge Group', val: 'STD-BULK' },
                { label: 'Handling Charge Code', val: 'HC-01' },
                { label: 'Billing UOM', val: activeRow.raw.unit },
                { label: 'Tax / HSN Code', val: '7208.39.00' },
              ],
              Inbound: [
                { label: 'Putaway Strategy', val: activeRow.putaway },
                { label: 'Receiving UOM', val: activeRow.raw.unit },
                { label: 'QC Inspection Required', val: 'Yes - Sample 5%' },
                { label: 'Cross-Dock Eligible', val: 'Yes' },
              ],
              Outbound: [
                { label: 'Classic Allocation Strategy', val: activeRow.classicAlloc },
                { label: 'Pick Strategy', val: 'FEFO / FIFO' },
                { label: 'Replenishment Threshold', val: '20.00%' },
                { label: 'Over-Allocation Allowed', val: 'No' },
              ],
              Labels: [
                { label: 'Inbound Label Format', val: 'ZPL-LPN-4x6' },
                { label: 'Outbound Shipping Label', val: 'GS1-128' },
                { label: 'Barcode Symbology', val: 'Code 128' },
                { label: 'Auto-Print at Receipt', val: 'Enabled' },
              ],
              'Cycle/Costs': [
                { label: 'Cycle Class', val: activeRow.cycle },
                { label: 'Stock Accuracy', val: activeRow.raw.acc },
                { label: 'Total Stock Value', val: activeRow.raw.val },
                { label: 'Available Qty', val: `${activeRow.raw.avail} ${activeRow.raw.unit}` },
                { label: 'Reserved Qty', val: `${activeRow.raw.res} ${activeRow.raw.unit}` },
                { label: 'On Order Qty', val: activeRow.raw.onOrder },
              ],
              Notes: [
                { label: 'Handling Note', val: 'Keep dry; store in covered bay.' },
                { label: 'Inspection Note', val: 'Verify mill test certificate on arrival.' },
              ],
              'Assign Locs': [
                { label: 'Primary Zone', val: activeRow.zone },
                { label: 'Pick Face Location', val: 'ZA-01-A-02' },
                { label: 'Bulk Reserve Location', val: 'ZB-04-C-10' },
                { label: 'Max Pick Capacity', val: `100 ${activeRow.raw.unit}` },
              ],
              Alternate: [
                { label: 'Alternate Item Code', val: 'ALT-RM-009' },
                { label: 'Conversion Ratio', val: '1 : 1' },
                { label: 'Approval Required', val: 'Plant Head / PPC' },
              ],
              Substitute: [
                { label: 'Substitute Item', val: 'None Configured' },
                { label: 'Auto-Substitute on Shortfall', val: 'Disabled' },
              ],
              Audit: [
                { label: 'Created By', val: 'SAP_SYNC_BOT' },
                { label: 'Last Modified By', val: 'Marcus Vance (Plant Head)' },
                { label: 'Last Cycle Count', val: '2026-12-08 14:20 IST' },
                { label: 'Record Status', val: activeRow.raw.status },
              ],
            };

            const fields = tabFields[currentTab] || [];
            return (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 pt-1">
                {fields.map((f) => (
                  <div key={f.label} className="space-y-1">
                    <div className="text-[11px] text-slate-500">{f.label}</div>
                    <div className="h-8 px-2.5 bg-slate-100 border border-slate-200 rounded flex items-center text-xs font-medium text-slate-800">
                      {f.val || '-'}
                    </div>
                  </div>
                ))}
              </div>
            );
          })()}
        </Card>
      </div>
    );
  }
  return (
    <div className="space-y-4 text-xs">
      <div className="flex items-center gap-2.5">
        <Boxes className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Inventory Overview</h1>
        <Badge variant="neutral">Read-Only</Badge>
      </div>

      {/* 5 Top KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        {kpis.map((k) => {
          const Icon = k.icon;
          return (
            <Card key={k.label} className="p-3.5 flex items-start justify-between gap-2">
              <div>
                <div className="text-[var(--text-muted)]">{k.label}</div>
                <div className="text-2xl font-bold text-[var(--text-primary)] mt-1">{k.value}</div>
                <div className="text-[11px] text-[var(--text-muted)]">{k.sub}</div>
              </div>
              <Icon className="w-4 h-4 text-purple-600 shrink-0" />
            </Card>
          );
        })}
      </div>

      {/* 3 Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Inventory Value by Category</h2>
          <div className="flex items-center gap-4">
            <svg viewBox="0 0 36 36" className="w-24 h-24 shrink-0">
              <circle cx="18" cy="18" r="14" fill="none" stroke="#2563eb" strokeWidth="5.5" strokeDasharray="45 55" strokeDashoffset="25" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#16a34a" strokeWidth="5.5" strokeDasharray="27 73" strokeDashoffset="-20" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#f59e0b" strokeWidth="5.5" strokeDasharray="20 80" strokeDashoffset="-47" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#9333ea" strokeWidth="5.5" strokeDasharray="8 92" strokeDashoffset="-67" />
            </svg>
            <div className="space-y-1 flex-1 text-[11px]">
              <div className="flex justify-between"><span>Raw Materials</span><strong>₹1.12M (45.2%)</strong></div>
              <div className="flex justify-between"><span>Work In Progress</span><strong>₹0.68M (27.4%)</strong></div>
              <div className="flex justify-between"><span>Finished Goods</span><strong>₹0.48M (19.4%)</strong></div>
              <div className="flex justify-between"><span>Consumables</span><strong>₹0.20M (8.0%)</strong></div>
            </div>
          </div>
        </Card>

        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Inventory Status</h2>
          <div className="flex items-center gap-4">
            <svg viewBox="0 0 36 36" className="w-24 h-24 shrink-0">
              <circle cx="18" cy="18" r="14" fill="none" stroke="#16a34a" strokeWidth="5.5" strokeDasharray="68 32" strokeDashoffset="25" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#2563eb" strokeWidth="5.5" strokeDasharray="21 79" strokeDashoffset="-43" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#f59e0b" strokeWidth="5.5" strokeDasharray="7 93" strokeDashoffset="-64" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#dc2626" strokeWidth="5.5" strokeDasharray="4 96" strokeDashoffset="-71" />
            </svg>
            <div className="space-y-1 flex-1 text-[11px]">
              <div className="flex justify-between"><span>Available</span><strong>1,020 (68.1%)</strong></div>
              <div className="flex justify-between"><span>Reserved</span><strong>320 (21.3%)</strong></div>
              <div className="flex justify-between"><span>In Transit</span><strong>100 (6.7%)</strong></div>
              <div className="flex justify-between"><span>Blocked</span><strong>60 (4.0%)</strong></div>
            </div>
          </div>
        </Card>

        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Stock Accuracy Trend (Last 7 Days)</h2>
          <svg viewBox="0 0 240 85" className="w-full h-24">
            <polyline
              fill="none"
              stroke="#2563eb"
              strokeWidth="2.5"
              points="15,58 50,48 85,40 120,44 155,34 190,28 225,24"
            />
            {[
              [15, 58, '97.8%'],
              [50, 48, '98.1%'],
              [85, 40, '98.3%'],
              [120, 44, '98.2%'],
              [155, 34, '98.5%'],
              [190, 28, '98.6%'],
              [225, 24, '98.65%'],
            ].map(([x, y, lbl]) => (
              <g key={String(lbl)}>
                <circle cx={Number(x)} cy={Number(y)} r="3.5" fill="#2563eb" />
                <text x={Number(x)} y={Number(y) - 7} textAnchor="middle" fontSize="7.5" fill="#334155">
                  {lbl}
                </text>
              </g>
            ))}
          </svg>
        </Card>
      </div>

      {/* Top Materials Table */}
      <Card className="p-4 space-y-3">
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">Top Materials</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Material Code</th>
                <th className="py-2 pr-3">Material Name</th>
                <th className="py-2 pr-3">Category</th>
                <th className="py-2 pr-3">Unit</th>
                <th className="py-2 pr-3">Available Qty</th>
                <th className="py-2 pr-3">Reserved Qty</th>
                <th className="py-2 pr-3">On Order Qty</th>
                <th className="py-2 pr-3">Stock Value</th>
                <th className="py-2 pr-3">Stock Accuracy</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {materials.map((m) => (
                <tr
                  key={m.code}
                  onClick={() => {
                    setSelectedMaterial(m);
                    setActiveTab('Overview');
                  }}
                  className="hover:bg-[var(--bg-surface-hover)] cursor-pointer"
                >
                  <td className="py-2 pr-3 font-mono">{m.code}</td>
                  <td className="py-2 pr-3 font-medium">{m.name}</td>
                  <td className="py-2 pr-3">{m.cat}</td>
                  <td className="py-2 pr-3">{m.unit}</td>
                  <td className="py-2 pr-3">{m.avail}</td>
                  <td className="py-2 pr-3">{m.res}</td>
                  <td className="py-2 pr-3">{m.onOrder}</td>
                  <td className="py-2 pr-3 font-medium">{m.val}</td>
                  <td className="py-2 pr-3">{m.acc}</td>
                  <td className="py-2">
                    <Badge variant={m.status === 'In Stock' ? 'green' : m.status === 'Low Stock' ? 'orange' : 'red'}>
                      {m.status}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {/* Bottom Row: Low Stock Alerts + Inventory Movement */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-5 p-4 space-y-2.5">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Low Stock Alerts</h2>
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-1.5 pr-2">Code</th>
                <th className="py-1.5 pr-2">Material</th>
                <th className="py-1.5 pr-2">Available</th>
                <th className="py-1.5">Min Level</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {lowStock.map((l) => (
                <tr key={l.code}>
                  <td className="py-1.5 pr-2 font-mono">{l.code}</td>
                  <td className="py-1.5 pr-2">{l.name}</td>
                  <td className="py-1.5 pr-2 text-amber-700 font-medium">{l.avail}</td>
                  <td className="py-1.5">{l.min}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card className="lg:col-span-7 p-4 space-y-3">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Inventory Movement (This Month)</h2>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-center">
            {[
              { label: 'Material Receipts', val: '560', delta: '+12.5%', icon: ArrowDownToLine },
              { label: 'Material Issues', val: '420', delta: '+8.3%', icon: TrendingUp },
              { label: 'Stock Transfers', val: '120', delta: '-3.4%', icon: ArrowRightLeft },
              { label: 'Adjustments', val: '25', delta: '+5.6%', icon: ClipboardCheck },
            ].map((mv) => {
              const Icon = mv.icon;
              return (
                <div key={mv.label} className="p-3 rounded-lg border border-[var(--border-subtle)] space-y-1">
                  <Icon className="w-4 h-4 mx-auto text-purple-600" />
                  <div className="text-[11px] text-[var(--text-muted)]">{mv.label}</div>
                  <div className="text-lg font-bold text-[var(--text-primary)]">{mv.val}</div>
                  <div className="text-[11px] text-emerald-700">{mv.delta}</div>
                </div>
              );
            })}
          </div>
        </Card>
      </div>
    </div>
  );
};
