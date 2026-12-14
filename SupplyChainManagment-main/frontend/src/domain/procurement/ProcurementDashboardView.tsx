import React, { useMemo, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

interface ProcurementDashboardViewProps {
  onNavigate?: (path: string) => void;
}

export const ProcurementDashboardView: React.FC<ProcurementDashboardViewProps> = ({ onNavigate }) => {
  const [supplierFilter, setSupplierFilter] = useState('All');
  const [materialFilter, setMaterialFilter] = useState('All');
  const [groupFilter, setGroupFilter] = useState('All');
  const [categoryFilter, setCategoryFilter] = useState('All');

  const topKpis = [
    { label: 'On-Time Delivery %', value: '49%' },
    { label: 'Early Delivery %', value: '30%' },
    { label: 'Late Delivery %', value: '21%' },
    { label: 'Receipt Lines Returned %', value: '21%' },
    { label: 'Receipt Lines Rejected %', value: '29%' },
    { label: 'ASN Receipts %', value: '40%' },
  ];

  const monthlyOtd = [
    { month: 'Jan', otd: 92, rej: 1.2 },
    { month: 'Feb', otd: 87, rej: 0.8 },
    { month: 'Mar', otd: 87, rej: 3.1 },
    { month: 'Apr', otd: 71, rej: 1.5 },
    { month: 'May', otd: 69, rej: 1.0 },
    { month: 'Jun', otd: 68, rej: 1.6 },
    { month: 'Jul', otd: 78, rej: 2.4 },
    { month: 'Aug', otd: 88, rej: 1.4 },
    { month: 'Sep', otd: 61, rej: 2.2 },
    { month: 'Oct', otd: 72, rej: 1.8 },
    { month: 'Nov', otd: 78, rej: 0.9 },
    { month: 'Dec', otd: 67, rej: 6.8 },
  ];

  const rejectReasons = [
    { reason: 'Damaged Goods', total: 325, segments: [{ label: 'GFS Services', val: 300, color: 'bg-violet-400' }, { label: 'Grow Max', val: 25, color: 'bg-amber-500' }] },
    { reason: 'Inadequate Quantity', total: 150, segments: [{ label: 'Metal Works', val: 25, color: 'bg-rose-400' }, { label: 'Medtronic', val: 100, color: 'bg-emerald-400' }, { label: 'Hospira', val: 25, color: 'bg-cyan-500' }] },
    { reason: 'Not Ordered', total: 13, segments: [{ label: 'Grow Max', val: 13, color: 'bg-amber-500' }] },
    { reason: 'Not to Standards', total: 75, segments: [{ label: 'Howell Eng', val: 40, color: 'bg-slate-700' }, { label: 'GFS Services', val: 35, color: 'bg-violet-600' }] },
    { reason: 'Wrong Specs', total: 178, segments: [{ label: 'Grow Max', val: 178, color: 'bg-amber-500' }] },
  ];

  const tier1Suppliers = [
    { name: 'Oil Motion Inc', received: '56,250', rejected: '20,000', rejPct: 36, otd: 47, late: 20, early: 33, pos: 13, inv: 13, offSpend: '₹8M', offPct: 60 },
    { name: 'Grow Max', received: '47,850', rejected: '8,000', rejPct: 17, otd: 47, late: 23, early: 30, pos: 1, inv: 1, offSpend: '₹5M', offPct: 99 },
    { name: 'Hearing Machines LLC', received: '20,486', rejected: '5,000', rejPct: 24, otd: 54, late: 20, early: 26, pos: 1, inv: 1, offSpend: '₹0', offPct: 0 },
    { name: 'Howell Engineering Inc.', received: '60,000', rejected: '50,000', rejPct: 83, otd: 45, late: 21, early: 34, pos: 4, inv: 4, offSpend: '₹32M', offPct: 100 },
    { name: 'JGA', received: '79,950', rejected: '30,000', rejPct: 38, otd: 52, late: 20, early: 28, pos: 5, inv: 5, offSpend: '₹19M', offPct: 58 },
  ];

  const filteredSuppliers = useMemo(() => {
    if (supplierFilter === 'All') return tier1Suppliers;
    return tier1Suppliers.filter((s) => s.name === supplierFilter);
  }, [supplierFilter]);

  const contracts = [
    { id: 'sp-10300001', code: '4600000006', days: '13 Days', val: '10.0 EUR', pct: 121.0, over: true },
    { id: 'Nova Electronics03', code: '4600000012', days: '> 1 Months', val: '1.0M EUR', pct: 0.0, over: false },
    { id: 'Nova Electronics03', code: '4600000023', days: '> 3 Months', val: '4.0K EUR', pct: 0.0, over: false },
  ];

  const rfqList = [
    { id: '7000000065', status: 'In Preparation', date: '06/15/2026', val: '0 CNY' },
    { id: '7000000066', status: 'In Preparation', date: '06/15/2026', val: '0 EUR' },
    { id: '7000000067', status: 'In Preparation', date: '06/18/2026', val: '0 USD' },
  ];

  const overduePOs = [
    { supplier: 'Computer Systems (AU)', days: '102 Days', item: 'Trading Good, Reord...', po: '4500002739/10', qty: '10.0 PC', val: '6.6K EUR' },
    { supplier: 'OptoTech Displays Ltd', days: '14 Days', item: 'OLED Display Module', po: '4500002744/20', qty: '500.0 EA', val: '42.0K EUR' },
  ];

  const nonManagedSpend = [
    { supplier: 'TRIMAX World (GB)', val: '82.4M EUR', pct: 85 },
    { supplier: 'HyperCom Inc. (GB)', val: '31.6M EUR', pct: 35 },
  ];

  return (
    <div className="space-y-4 text-xs">
      {/* Top Filter Bar (from Reference 2) */}
      <Card className="p-3">
        <div className="grid grid-cols-2 md:grid-cols-6 gap-2.5">
          <div className="space-y-1">
            <label className="text-[10px] font-semibold text-slate-500 uppercase">Supplier</label>
            <select value={supplierFilter} onChange={(e) => setSupplierFilter(e.target.value)} className="w-full h-7 px-2 rounded border border-slate-200 bg-white text-xs">
              <option value="All">All Suppliers</option>
              {tier1Suppliers.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
            </select>
          </div>
          <div className="space-y-1">
            <label className="text-[10px] font-semibold text-slate-500 uppercase">Material</label>
            <select value={materialFilter} onChange={(e) => setMaterialFilter(e.target.value)} className="w-full h-7 px-2 rounded border border-slate-200 bg-white text-xs">
              <option value="All">All Materials</option>
              <option value="OLED">OLED Display Module</option>
              <option value="PCB">PCB Assembly</option>
            </select>
          </div>
          <div className="space-y-1">
            <label className="text-[10px] font-semibold text-slate-500 uppercase">Material Group</label>
            <select value={groupFilter} onChange={(e) => setGroupFilter(e.target.value)} className="w-full h-7 px-2 rounded border border-slate-200 bg-white text-xs">
              <option value="All">All Groups</option>
              <option value="Electronics">Electronics</option>
              <option value="Mechanical">Mechanical</option>
            </select>
          </div>
          <div className="space-y-1">
            <label className="text-[10px] font-semibold text-slate-500 uppercase">Purchasing Category</label>
            <select value={categoryFilter} onChange={(e) => setCategoryFilter(e.target.value)} className="w-full h-7 px-2 rounded border border-slate-200 bg-white text-xs">
              <option value="All">All Categories</option>
              <option value="Direct">Direct Materials</option>
              <option value="Indirect">Indirect</option>
            </select>
          </div>
          <div className="space-y-1">
            <label className="text-[10px] font-semibold text-slate-500 uppercase">Purchasing Group</label>
            <input readOnly value="PG-01 (Chennai)" className="w-full h-7 px-2 rounded border border-slate-200 bg-slate-50 text-slate-600 text-xs" />
          </div>
          <div className="space-y-1">
            <label className="text-[10px] font-semibold text-slate-500 uppercase">Purch. Organization</label>
            <input readOnly value="PO-IN-1000" className="w-full h-7 px-2 rounded border border-slate-200 bg-slate-50 text-slate-600 text-xs" />
          </div>
        </div>
      </Card>

      {/* Top 6 KPIs (from Reference 1) */}
      <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
        {topKpis.map((k) => (
          <Card key={k.label} className="p-3.5 text-center">
            <div className="text-[11px] font-medium text-slate-500">{k.label}</div>
            <div className="text-3xl font-bold text-slate-900 mt-1">{k.value}</div>
          </Card>
        ))}
      </div>

      {/* Row 2: Monthly OTD/Rejects Combo Chart + Top 10 Suppliers Treemap (from Reference 1) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-6 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-900">% On-Time Delivery &amp; % Rejects by Month</h2>
            <div className="flex items-center gap-3 text-[10px] text-slate-500">
              <span className="flex items-center gap-1"><span className="w-2.5 h-2.5 bg-violet-700 inline-block rounded-sm" /> % On-Time</span>
              <span className="flex items-center gap-1"><span className="w-2.5 h-0.5 bg-violet-200 inline-block" /> % Rejects</span>
            </div>
          </div>
          <div className="h-44 flex items-end gap-2 pt-4 border-b border-slate-200">
            {monthlyOtd.map((m) => (
              <div key={m.month} className="flex-1 flex flex-col items-center gap-1 h-full justify-end">
                <div className="w-full bg-violet-700 rounded-t-sm transition-all" style={{ height: `${m.otd}%` }} title={`${m.month}: ${m.otd}% OTD, ${m.rej}% Rejects`} />
                <span className="text-[10px] text-slate-500">{m.month}</span>
              </div>
            ))}
          </div>
        </Card>

        <Card className="lg:col-span-6 p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Top 10 Suppliers - On-Time Delivery</h2>
          <div className="grid grid-cols-12 gap-1 h-44 text-white text-[11px] font-semibold">
            <div className="col-span-5 bg-violet-900 p-2.5 rounded-sm flex items-center justify-center text-center">Oil Motion Inc</div>
            <div className="col-span-3 grid grid-rows-2 gap-1">
              <div className="bg-violet-700 p-2 rounded-sm flex items-center justify-center text-center">Hearing Machines LLC</div>
              <div className="bg-violet-200 text-slate-800 p-2 rounded-sm flex items-center justify-center text-center">FHS Data</div>
            </div>
            <div className="col-span-4 grid grid-rows-2 gap-1">
              <div className="grid grid-cols-2 gap-1">
                <div className="bg-violet-500 p-1.5 rounded-sm flex items-center justify-center text-center">Xgrade Delta</div>
                <div className="bg-violet-400 p-1.5 rounded-sm flex items-center justify-center text-center">Hospira</div>
              </div>
              <div className="grid grid-cols-2 gap-1">
                <div className="bg-violet-600 p-1.5 rounded-sm flex items-center justify-center text-center">Wensian Ltd</div>
                <div className="bg-slate-200 text-slate-800 p-1.5 rounded-sm flex items-center justify-center text-center">Metal Works</div>
              </div>
            </div>
          </div>
        </Card>
      </div>

      {/* Row 3: 4 Analytical Cards from Reference 2 */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Supplier Evaluation Trend */}
        <Card className="p-4 space-y-2">
          <div className="text-sm font-bold text-slate-900">Supplier Evaluation Trend</div>
          <div className="text-[10px] text-slate-400">Last 365 Days</div>
          <svg viewBox="0 0 220 110" className="w-full h-28">
            <polyline fill="none" stroke="#7C3AED" strokeWidth="2.5" points="25,75 110,45 195,25" />
            <circle cx="25" cy="75" r="4" fill="#7C3AED" />
            <circle cx="110" cy="45" r="4" fill="#7C3AED" />
            <circle cx="195" cy="25" r="4" fill="#7C3AED" />
            <text x="20" y="102" fontSize="10" fill="#64748B">Q1</text>
            <text x="105" y="102" fontSize="10" fill="#64748B">Q2</text>
            <text x="190" y="102" fontSize="10" fill="#64748B">Q3</text>
          </svg>
        </Card>

        {/* Contract Monitoring */}
        <Card className="p-4 space-y-2.5">
          <div>
            <div className="text-sm font-bold text-slate-900">Contract Monitoring</div>
            <div className="text-[10px] text-slate-400">Sorted by consumption, valid-to date</div>
          </div>
          {contracts.map((c) => (
            <div key={c.code} className="space-y-1">
              <div className="flex justify-between text-[11px]">
                <span className="font-semibold text-slate-800">{c.id}</span>
                <span className="text-slate-500">{c.days} · {c.val}</span>
              </div>
              <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                <div className={`h-full ${c.over ? 'bg-rose-600' : 'bg-slate-300'}`} style={{ width: `${Math.min(100, c.pct)}%` }} />
              </div>
            </div>
          ))}
        </Card>

        {/* Purchase Requisition Item Types */}
        <Card className="p-4 space-y-2">
          <div className="text-sm font-bold text-slate-900">Purchase Requisition Item Types</div>
          <div className="text-[10px] text-slate-400">Last 365 Days</div>
          <div className="flex items-center justify-center py-1">
            <svg viewBox="0 0 100 100" className="w-24 h-24 -rotate-90">
              <circle cx="50" cy="50" r="36" fill="none" stroke="#8B5CF6" strokeWidth="14" strokeDasharray="135 226" />
              <circle cx="50" cy="50" r="36" fill="none" stroke="#A78BFA" strokeWidth="14" strokeDasharray="55 226" strokeDashoffset="-135" />
              <circle cx="50" cy="50" r="36" fill="none" stroke="#DDD6FE" strokeWidth="14" strokeDasharray="36 226" strokeDashoffset="-190" />
            </svg>
          </div>
          <div className="grid grid-cols-2 gap-1 text-[10px] text-slate-600">
            <span className="flex items-center gap-1"><span className="w-2 h-2 bg-violet-500 inline-block" /> Material (GUI)</span>
            <span className="flex items-center gap-1"><span className="w-2 h-2 bg-violet-400 inline-block" /> Material Item</span>
            <span className="flex items-center gap-1"><span className="w-2 h-2 bg-violet-200 inline-block" /> Free-text</span>
          </div>
        </Card>

        {/* Supplier Performance Monitoring */}
        <Card className="p-4 space-y-2">
          <div className="text-sm font-bold text-slate-900">Supplier Performance Monitoring</div>
          <div className="text-[10px] text-slate-400">Operational Score vs PO Net Amount</div>
          <svg viewBox="0 0 220 110" className="w-full h-28 bg-slate-50/50 rounded">
            <circle cx="95" cy="30" r="5" fill="#0EA5E9" />
            <circle cx="115" cy="28" r="5" fill="#84CC16" />
            <circle cx="135" cy="35" r="5" fill="#F59E0B" />
            <circle cx="185" cy="24" r="5" fill="#38BDF8" />
            <text x="10" y="102" fontSize="9" fill="#64748B">0.00</text>
            <text x="95" y="102" fontSize="9" fill="#64748B">200.00M</text>
            <text x="175" y="102" fontSize="9" fill="#64748B">500.00M</text>
          </svg>
        </Card>
      </div>

      {/* Row 4: Reject Count + Tier-1 Suppliers Table (from Reference 1) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-5 p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Reject Count by Reject Reason &amp; Tier-1 Suppliers</h2>
          <div className="space-y-2.5">
            {rejectReasons.map((r) => (
              <div key={r.reason} className="grid grid-cols-12 items-center gap-2">
                <span className="col-span-4 text-[11px] text-slate-600 truncate">{r.reason}</span>
                <div className="col-span-8 h-5 bg-slate-100 rounded-sm overflow-hidden flex">
                  {r.segments.map((seg) => (
                    <div
                      key={`${r.reason}-${seg.label}`}
                      className={`${seg.color} h-full text-[9px] text-white font-bold flex items-center justify-center`}
                      style={{ width: `${Math.max(8, (seg.val / 350) * 100)}%` }}
                    >
                      {seg.val}
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card className="lg:col-span-7 p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Tier-1 Suppliers</h2>
          <table className="w-full text-left text-[11px]">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-2">Supplier</th>
                <th className="py-2 pr-2">Received</th>
                <th className="py-2 pr-2">Rejected</th>
                <th className="py-2 pr-2">Rej %</th>
                <th className="py-2 pr-2">OTD %</th>
                <th className="py-2 pr-2">Late %</th>
                <th className="py-2 pr-2"># PO</th>
                <th className="py-2">Off-Contract</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filteredSuppliers.map((s) => (
                <tr key={s.name} className="hover:bg-slate-50">
                  <td className="py-2 pr-2 font-medium text-slate-800">{s.name}</td>
                  <td className="py-2 pr-2">{s.received}</td>
                  <td className="py-2 pr-2">{s.rejected}</td>
                  <td className="py-2 pr-2 font-semibold">{s.rejPct}%</td>
                  <td className="py-2 pr-2">{s.otd}%</td>
                  <td className="py-2 pr-2">{s.late}%</td>
                  <td className="py-2 pr-2">{s.pos}</td>
                  <td className="py-2 font-medium">{s.offSpend} ({s.offPct}%)</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>

      {/* Row 5: Overdue PO Items + RFQ Monitoring + Non-Managed Spend (from Reference 2) */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <Card className="p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-900">Overdue Purchase Order Items</h2>
            <button type="button" onClick={() => onNavigate?.('/app/procurement/purchase-orders')} className="text-[11px] text-violet-600 font-semibold">View All</button>
          </div>
          {overduePOs.map((po) => (
            <div key={po.po} className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/50 space-y-1">
              <div className="flex justify-between font-semibold text-slate-800">
                <span>{po.supplier}</span>
                <Badge variant="red">{po.days}</Badge>
              </div>
              <div className="flex justify-between text-[11px] text-slate-500">
                <span>{po.item} ({po.po})</span>
                <span className="font-semibold text-slate-700">{po.val}</span>
              </div>
            </div>
          ))}
        </Card>

        <Card className="p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-900">RFQ Monitoring</h2>
            <button type="button" onClick={() => onNavigate?.('/app/procurement/rfqs')} className="text-[11px] text-violet-600 font-semibold">Open RFQs</button>
          </div>
          {rfqList.map((r) => (
            <div key={r.id} className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/50 flex items-center justify-between">
              <div>
                <div className="font-mono font-semibold text-slate-800">{r.id}</div>
                <div className="text-[10px] text-slate-500">Due: {r.date}</div>
              </div>
              <div className="text-right">
                <Badge variant="blue">{r.status}</Badge>
                <div className="text-[10px] text-slate-500 mt-0.5">{r.val}</div>
              </div>
            </div>
          ))}
        </Card>

        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-900">Non-Managed Spend by Supplier</h2>
          {nonManagedSpend.map((n) => (
            <div key={n.supplier} className="space-y-1">
              <div className="flex justify-between text-xs">
                <span className="font-medium text-slate-700">{n.supplier}</span>
                <span className="font-bold text-slate-900">{n.val}</span>
              </div>
              <div className="h-2.5 bg-slate-100 rounded-full overflow-hidden">
                <div className="h-full bg-violet-600 rounded-full" style={{ width: `${n.pct}%` }} />
              </div>
            </div>
          ))}
        </Card>
      </div>
    </div>
  );
};
