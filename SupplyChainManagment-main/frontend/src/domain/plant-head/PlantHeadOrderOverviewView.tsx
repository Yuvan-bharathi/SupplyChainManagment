import React, { useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardList,
  Clock,
  Download,
  PackageCheck,
  RefreshCw,
  RotateCcw,
  Search,
  TimerOff,
  Truck,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { INITIAL_ORDERS, type SalesOrder } from '../sales/salesService';

const DETAIL_TABS = [
  'Overview',
  'Delivery Commitments',
  'Feasibility',
  'Supply Chain',
  'Documents',
  'Agent Activity',
  'Timeline',
] as const;

const LIFECYCLE = [
  'Order Received',
  'Order Validation',
  'Inventory Verification',
  'Procurement Assessment',
  'Production Feasibility',
  'Transportation Assessment',
  'Delivery Proposal Generated',
  'Plant Head Approval',
  'Customer Confirmation',
  'Production',
  'Dispatch',
  'Delivery',
];

export const PlantHeadOrderOverviewView: React.FC = () => {
  const { navigate } = useRouter();
  const [search, setSearch] = useState('');
  const [plant, setPlant] = useState('ALL');
  const [customer, setCustomer] = useState('ALL');
  const [status, setStatus] = useState('ALL');
  const [risk, setRisk] = useState('ALL');
  const [reqDate, setReqDate] = useState('');
  const [selected, setSelected] = useState<SalesOrder | null>(null);
  const [_tab, setTab] = useState<(typeof DETAIL_TABS)[number]>('Overview');
  const [lastUpdated, setLastUpdated] = useState('18:52:00');

  const clearAll = () => {
    setSearch('');
    setPlant('ALL');
    setCustomer('ALL');
    setStatus('ALL');
    setRisk('ALL');
    setReqDate('');
  };

  const filtered = useMemo(() => {
    return INITIAL_ORDERS.filter((o) => {
      const mSearch =
        !search ||
        o.id.toLowerCase().includes(search.toLowerCase()) ||
        o.poNumber.toLowerCase().includes(search.toLowerCase()) ||
        o.customerName.toLowerCase().includes(search.toLowerCase()) ||
        o.material.toLowerCase().includes(search.toLowerCase());
      const mPlant = plant === 'ALL' || o.plant === plant;
      const mCust = customer === 'ALL' || o.customerName === customer;
      const mStatus = status === 'ALL' || o.status === status;
      const mRisk = risk === 'ALL' || o.riskLevel === risk;
      const mDate = !reqDate || o.requestedDate === reqDate;
      return mSearch && mPlant && mCust && mStatus && mRisk && mDate;
    });
  }, [search, plant, customer, status, risk, reqDate]);

  const kpis = [
    { label: 'Total Orders', value: INITIAL_ORDERS.length, icon: PackageCheck, onClick: clearAll },
    { label: 'New Orders', value: INITIAL_ORDERS.filter((o) => o.status === 'Draft').length, icon: Clock, onClick: () => setStatus('Draft') },
    { label: 'Awaiting Approval', value: INITIAL_ORDERS.filter((o) => o.status === 'Awaiting Plant Head Approval').length, icon: Clock, onClick: () => setStatus('Awaiting Plant Head Approval') },
    { label: 'Confirmed Orders', value: INITIAL_ORDERS.filter((o) => o.status === 'Confirmed').length, icon: CheckCircle2, onClick: () => setStatus('Confirmed') },
    { label: 'Orders at Risk', value: INITIAL_ORDERS.filter((o) => o.riskLevel === 'High' || o.riskLevel === 'Critical').length, icon: AlertTriangle, onClick: () => setRisk('High') },
    { label: 'Overdue Orders', value: 0, icon: TimerOff, onClick: () => setStatus('Overdue') },
    { label: 'Dispatched Orders', value: 0, icon: Truck, onClick: clearAll },
    { label: 'Completed Orders', value: INITIAL_ORDERS.filter((o) => o.status === 'Confirmed').length, icon: CheckCircle2, onClick: () => setStatus('Confirmed') },
  ];

  if (selected) {
    return (
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Button size="sm" variant="secondary" onClick={() => setSelected(null)}>
              ← Back to Order Overview
            </Button>
            <h1 className="text-xl font-bold text-[var(--text-primary)]">
              Order {selected.id} — {selected.customerName}
            </h1>
            <Badge variant={selected.status === 'Confirmed' ? 'green' : 'orange'}>
              {selected.status}
            </Badge>
          </div>
          <div className="flex gap-2 text-xs">
            <Badge variant="neutral">Req: {selected.requestedDate}</Badge>
            <Badge variant="blue">Prop: {selected.proposedDate ?? '—'}</Badge>
            <Badge variant="green">Appr: {selected.approvedDate ?? 'Pending'}</Badge>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 text-xs">
          {/* Left Column (8 cols): Order Details, Line Items, Feasibility */}
          <div className="lg:col-span-8 space-y-4">
            <Card className="p-4 space-y-3">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Order Details</h2>
              <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
                <div><div className="text-[var(--text-muted)]">Customer</div><div className="font-medium">{selected.customerName}</div></div>
                <div><div className="text-[var(--text-muted)]">Customer PO</div><div className="font-mono font-medium">{selected.poNumber}</div></div>
                <div><div className="text-[var(--text-muted)]">Plant &amp; Terms</div><div className="font-medium">{selected.plant} • {selected.paymentTerms}</div></div>
                <div><div className="text-[var(--text-muted)]">Requested Date</div><div className="font-medium">{selected.requestedDate}</div></div>
                <div><div className="text-[var(--text-muted)]">Proposed Date</div><div className="font-medium text-purple-700">{selected.proposedDate ?? 'Pending'}</div></div>
                <div><div className="text-[var(--text-muted)]">Approved Date</div><div className="font-medium text-emerald-700">{selected.approvedDate ?? 'Not yet approved'}</div></div>
                <div className="col-span-2 md:col-span-3"><div className="text-[var(--text-muted)]">Ship-to Address</div><div className="font-medium">{selected.shipTo}</div></div>
              </div>
            </Card>

            <Card className="p-4 space-y-3">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Line Items &amp; Fulfillment</h2>
              <div className="grid grid-cols-3 gap-3 text-center">
                <div className="p-2.5 rounded border border-[var(--border-subtle)]"><div className="text-[var(--text-muted)]">Confirmed</div><div className="text-lg font-bold text-emerald-700">{selected.approvedDate ? '100%' : '0%'}</div></div>
                <div className="p-2.5 rounded border border-[var(--border-subtle)]"><div className="text-[var(--text-muted)]">Planned</div><div className="text-lg font-bold text-purple-700">100%</div></div>
                <div className="p-2.5 rounded border border-[var(--border-subtle)]"><div className="text-[var(--text-muted)]">Shipped</div><div className="text-lg font-bold text-[var(--text-primary)]">0%</div></div>
              </div>
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
                  <tr>
                    <th className="py-2 pr-2">#</th>
                    <th className="py-2 pr-2">Product / Material</th>
                    <th className="py-2 pr-2">Ordered</th>
                    <th className="py-2 pr-2">Confirmed</th>
                    <th className="py-2">Status</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td className="py-2 pr-2 font-mono">10</td>
                    <td className="py-2 pr-2 font-medium">{selected.material}</td>
                    <td className="py-2 pr-2">{selected.quantity.toLocaleString()} {selected.uom}</td>
                    <td className="py-2 pr-2">{selected.approvedDate ? selected.quantity.toLocaleString() : '0'} {selected.uom}</td>
                    <td className="py-2"><Badge variant="neutral">{selected.status}</Badge></td>
                  </tr>
                </tbody>
              </table>
            </Card>

            <Card className="p-4 space-y-2">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Feasibility &amp; Agent Activity</h2>
              <div>• <strong>Inventory Agent:</strong> FG &amp; BOM checked at {selected.plant} (94% confidence)</div>
              <div>• <strong>Allocation Agent:</strong> Lot allocation evaluated</div>
              <div>• <strong>Procurement Agent:</strong> {selected.riskLevel === 'High' ? 'Alloy Steel Bar short 120 KG (ETA 2026-12-18)' : 'Materials sufficient'}</div>
              <div>• <strong>Planning Agent:</strong> Capacity scheduled at {selected.plant} (86% confidence)</div>
              <div>• <strong>Transport Agent:</strong> Surface carrier P80 2 days (90% confidence)</div>
            </Card>
          </div>

          {/* Right Column (4 cols): Alerts, Lifecycle Timeline, Documents */}
          <div className="lg:col-span-4 space-y-4">
            <Card className="p-4 space-y-2.5">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Alerts &amp; Risk Summary</h2>
              <div className="flex items-center justify-between">
                <span>Risk Level</span>
                <Badge variant={selected.riskLevel === 'Low' ? 'green' : 'red'}>{selected.riskLevel}</Badge>
              </div>
              <div className="flex flex-wrap gap-2 pt-1">
                <Button size="sm" variant="secondary" onClick={() => navigate('/app/plant-head/feasibility-review')}>Feasibility Review</Button>
                <Button size="sm" variant="secondary" onClick={() => navigate('/app/plant-head/approvals')}>Approval Queue</Button>
                <Button size="sm" variant="ghost" onClick={() => navigate('/app/plant-head/risks')}>Risk &amp; Alerts</Button>
              </div>
            </Card>

            <Card className="p-4 space-y-2">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Order Lifecycle</h2>
              <div className="space-y-1.5">
                {LIFECYCLE.map((step, idx) => (
                  <div key={step} className="flex items-center gap-2">
                    <span className={`w-2 h-2 rounded-full ${idx < 8 ? 'bg-emerald-600' : 'bg-slate-300'}`} />
                    <span>{step}</span>
                  </div>
                ))}
              </div>
            </Card>

            <Card className="p-4 space-y-1.5">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Documents</h2>
              <div>• Customer PO: {selected.poNumber}.pdf</div>
              <div>• Product Spec: {selected.material.split(' ')[0]}_Spec.pdf</div>
            </Card>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <ClipboardList className="w-5 h-5 text-purple-600" />
            <h1 className="text-xl font-bold text-[var(--text-primary)]">Order Overview</h1>
            <Badge variant="neutral">Sample Data</Badge>
          </div>
          <p className="text-xs text-[var(--text-muted)] mt-0.5">
            Monitor customer orders, delivery commitments, and operational progress.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Button size="sm" variant="secondary" onClick={() => setLastUpdated(new Date().toTimeString().slice(0, 8))}>
            <RefreshCw className="w-3.5 h-3.5 mr-1" />
            Refresh
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              const csv = [
                'OrderID,CustomerPO,Customer,Product,Plant,Qty,Requested,Proposed,Approved,Status,Risk',
                ...filtered.map(
                  (o) =>
                    `${o.id},${o.poNumber},"${o.customerName}","${o.material}",${o.plant},${o.quantity},${o.requestedDate},${o.proposedDate ?? ''},${o.approvedDate ?? ''},${o.status},${o.riskLevel}`,
                ),
              ].join('\n');
              const blob = new Blob([csv], { type: 'text/csv' });
              const a = document.createElement('a');
              a.href = URL.createObjectURL(blob);
              a.download = 'plant_head_orders.csv';
              a.click();
            }}
          >
            <Download className="w-3.5 h-3.5 mr-1" />
            Export
          </Button>
          <span className="text-[11px] text-[var(--text-muted)]">Updated {lastUpdated}</span>
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {kpis.map((k) => {
          const Icon = k.icon;
          return (
            <Card
              key={k.label}
              onClick={k.onClick}
              className="p-3.5 cursor-pointer hover:border-purple-400 transition-colors flex items-start justify-between"
            >
              <div>
                <div className="text-xs text-[var(--text-muted)]">{k.label}</div>
                <div className="text-2xl font-bold text-[var(--text-primary)] mt-1">{k.value}</div>
              </div>
              <Icon className="w-4 h-4 text-purple-600 shrink-0" />
            </Card>
          );
        })}
      </div>

      <Card className="p-4 space-y-4">
        <div className="flex flex-wrap gap-2.5 items-center">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="w-4 h-4 absolute left-3 top-2.5 text-[var(--text-muted)]" />
            <input
              placeholder="Search Order ID, PO, Customer, or Product..."
              className="w-full pl-9 pr-3 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]" value={plant} onChange={(e) => setPlant(e.target.value)}>
            <option value="ALL">All Plants</option>
            <option value="P01">Plant P01</option>
            <option value="P02">Plant P02</option>
          </select>
          <select className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]" value={customer} onChange={(e) => setCustomer(e.target.value)}>
            <option value="ALL">All Customers</option>
            {Array.from(new Set(INITIAL_ORDERS.map((o) => o.customerName))).map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
          <select className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="ALL">All Statuses</option>
            <option value="Confirmed">Confirmed</option>
            <option value="Awaiting Plant Head Approval">Awaiting Plant Head Approval</option>
            <option value="Pending Feasibility">Pending Feasibility</option>
          </select>
          <select className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]" value={risk} onChange={(e) => setRisk(e.target.value)}>
            <option value="ALL">All Risks</option>
            <option value="Low">Low</option>
            <option value="Medium">Medium</option>
            <option value="High">High</option>
          </select>
          <input type="date" className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]" value={reqDate} onChange={(e) => setReqDate(e.target.value)} />
          <Button size="sm" variant="ghost" onClick={clearAll}>
            <RotateCcw className="w-3.5 h-3.5 mr-1" />
            Clear All
          </Button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Order ID</th>
                <th className="py-2 pr-3">Customer PO</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Product / Material</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Order Qty</th>
                <th className="py-2 pr-3">Confirmed Qty</th>
                <th className="py-2 pr-3">Requested</th>
                <th className="py-2 pr-3">Proposed</th>
                <th className="py-2 pr-3">Approved</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Risk</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {filtered.map((o) => (
                <tr
                  key={o.id}
                  onClick={() => {
                    setSelected(o);
                    setTab('Overview');
                  }}
                  className="hover:bg-[var(--bg-surface-hover)] cursor-pointer"
                >
                  <td className="py-2.5 pr-3 font-mono font-medium text-purple-700">{o.id}</td>
                  <td className="py-2.5 pr-3 font-mono">{o.poNumber}</td>
                  <td className="py-2.5 pr-3">{o.customerName}</td>
                  <td className="py-2.5 pr-3">{o.material}</td>
                  <td className="py-2.5 pr-3">{o.plant}</td>
                  <td className="py-2.5 pr-3">{o.quantity.toLocaleString()} {o.uom}</td>
                  <td className="py-2.5 pr-3">{o.approvedDate ? o.quantity.toLocaleString() : '0'}</td>
                  <td className="py-2.5 pr-3"><Badge variant="neutral">{o.requestedDate}</Badge></td>
                  <td className="py-2.5 pr-3">{o.proposedDate ? <Badge variant="blue">{o.proposedDate}</Badge> : '—'}</td>
                  <td className="py-2.5 pr-3">{o.approvedDate ? <Badge variant="green">{o.approvedDate}</Badge> : 'Pending'}</td>
                  <td className="py-2.5 pr-3"><Badge variant={o.status === 'Confirmed' ? 'green' : 'orange'}>{o.status}</Badge></td>
                  <td className="py-2.5 pr-3"><Badge variant={o.riskLevel === 'Low' ? 'green' : 'red'}>{o.riskLevel}</Badge></td>
                  <td className="py-2.5">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelected(o);
                        setTab('Overview');
                      }}
                    >
                      View details
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
