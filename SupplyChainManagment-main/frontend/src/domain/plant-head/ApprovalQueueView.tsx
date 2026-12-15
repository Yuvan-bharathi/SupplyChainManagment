import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  CheckSquare,
  Clock,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { Drawer } from '@/components/drawer/Drawer';
import { fetchApprovalQueue, submitApprovalDecision } from './plantHeadService';

interface QueueItem {
  approvalId: string;
  orderId: string;
  customerPo: string;
  customer: string;
  product: string;
  plant: 'P01' | 'P02';
  qty: number;
  uom: string;
  requestedDate: string;
  proposedDate: string;
  approvedDate: string | null;
  risk: 'Low' | 'Medium' | 'High' | 'Critical';
  urgency: 'Urgent' | 'Standard';
  approvalType: string;
  submittedOn: string;
  deadline: string;
  status: 'Pending' | 'Under Review' | 'Approved' | 'Rejected';
  comments?: string;
}

const INITIAL_QUEUE: QueueItem[] = [
  {
    approvalId: 'APR-1024',
    orderId: 'SO-2026-0512',
    customerPo: 'ORN/2026/4402',
    customer: 'Orion Heavy Engineering',
    product: 'Hydraulic Manifold Block (SKU-HMB-120)',
    plant: 'P02',
    qty: 600,
    uom: 'PCS',
    requestedDate: '2026-12-16',
    proposedDate: '2026-12-21',
    approvedDate: null,
    risk: 'High',
    urgency: 'Urgent',
    approvalType: 'Delivery Commitment',
    submittedOn: '2026-12-09 14:10',
    deadline: '2026-12-10 12:00',
    status: 'Pending',
  },
  {
    approvalId: 'APR-1025',
    orderId: 'SO-2026-0513',
    customerPo: 'VAN/2026/1190',
    customer: 'Vanguard Aerospace Systems',
    product: 'Titanium Mounting Bracket (SKU-TMB-90)',
    plant: 'P01',
    qty: 120,
    uom: 'PCS',
    requestedDate: '2026-12-28',
    proposedDate: '2026-12-28',
    approvedDate: null,
    risk: 'Low',
    urgency: 'Standard',
    approvalType: 'Delivery Commitment',
    submittedOn: '2026-12-09 15:05',
    deadline: '2026-12-12 18:00',
    status: 'Pending',
  },
];

export const ApprovalQueueView: React.FC = () => {
  const [items, setItems] = useState<QueueItem[]>(INITIAL_QUEUE);
  const [search, setSearch] = useState('');
  const [plant, setPlant] = useState('ALL');
  const [risk, setRisk] = useState('ALL');
  const [urgency, setUrgency] = useState('ALL');
  const [status, setStatus] = useState('ALL');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [confirmApprove, setConfirmApprove] = useState(false);
  const [confirmReject, setConfirmReject] = useState(false);
  const [reason, setReason] = useState('');
  const [lastUpdated, setLastUpdated] = useState(new Date().toTimeString().slice(0, 8));
  const [submitting, setSubmitting] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [dataSource, setDataSource] = useState<string>('Live Data');

  const loadQueue = async () => {
    try {
      const live = await fetchApprovalQueue();
      if (live.length > 0) {
        setItems(
          live.map((x) => ({
            approvalId: x.approvalId,
            orderId: x.orderId,
            customerPo: x.customerPo,
            customer: x.customer,
            product: x.product,
            plant: x.plant,
            qty: x.qty,
            uom: x.uom,
            requestedDate: x.requestedDate,
            proposedDate: x.proposedDate,
            approvedDate: x.approvedDate,
            risk: x.risk,
            urgency: x.urgency,
            approvalType: x.approvalType,
            submittedOn: x.submittedOn,
            deadline: x.deadline,
            status: x.status,
            comments: x.comments,
          })),
        );
        setDataSource('Live Data');
      }
      setLastUpdated(new Date().toTimeString().slice(0, 8));
    } catch (err) {
      setDataSource('Fallback');
      setBanner(err instanceof Error ? err.message : 'Failed to load approval queue.');
    }
  };

  useEffect(() => {
    void loadQueue();
  }, []);

  const selected = items.find((i) => i.approvalId === selectedId) ?? null;

  const filtered = useMemo(() => {
    return items.filter((i) => {
      const mSearch =
        !search ||
        i.orderId.toLowerCase().includes(search.toLowerCase()) ||
        i.customerPo.toLowerCase().includes(search.toLowerCase()) ||
        i.customer.toLowerCase().includes(search.toLowerCase()) ||
        i.product.toLowerCase().includes(search.toLowerCase());
      const mPlant = plant === 'ALL' || i.plant === plant;
      const mRisk = risk === 'ALL' || i.risk === risk;
      const mUrg = urgency === 'ALL' || i.urgency === urgency;
      const mStatus = status === 'ALL' || i.status === status;
      return mSearch && mPlant && mRisk && mUrg && mStatus;
    });
  }, [items, search, plant, risk, urgency, status]);

  const clearFilters = () => {
    setSearch('');
    setPlant('ALL');
    setRisk('ALL');
    setUrgency('ALL');
    setStatus('ALL');
  };

  const kpis = [
    { label: 'Pending Approvals', value: items.filter((i) => i.status === 'Pending').length, icon: Clock, onClick: () => setStatus('Pending') },
    { label: 'High-Risk Approvals', value: items.filter((i) => i.risk === 'High' || i.risk === 'Critical').length, icon: AlertTriangle, onClick: () => setRisk('High') },
    { label: 'Urgent Approvals', value: items.filter((i) => i.urgency === 'Urgent').length, icon: ShieldAlert, onClick: () => setUrgency('Urgent') },
    { label: 'Standard Approvals', value: items.filter((i) => i.urgency === 'Standard').length, icon: CheckSquare, onClick: () => setUrgency('Standard') },
    { label: 'Approved Today', value: items.filter((i) => i.status === 'Approved').length, icon: CheckCircle2, onClick: () => setStatus('Approved') },
    { label: 'Rejected Today', value: items.filter((i) => i.status === 'Rejected').length, icon: XCircle, onClick: () => setStatus('Rejected') },
  ];

  const handleApprove = async () => {
    if (!selected || selected.status !== 'Pending' || submitting) return;
    setSubmitting(true);
    try {
      const res = await submitApprovalDecision(
        selected.approvalId,
        'approved',
        reason || 'Approved by Plant Head.',
        selected.proposedDate,
      );
      setItems((prev) =>
        prev.map((i) =>
          i.approvalId === selected.approvalId
            ? { ...i, status: 'Approved', approvedDate: i.proposedDate, comments: reason || 'Approved.' }
            : i,
        ),
      );
      setBanner(
        res.salesOrderNumber
          ? `Approved ${selected.approvalId} — Final Sales Order ${res.salesOrderNumber} generated (${res.orderStatus}).`
          : `Approved ${selected.approvalId} — Order ${res.orderId} updated to ${res.orderStatus} (${res.source}).`,
      );
      setConfirmApprove(false);
      setReason('');
    } catch (err) {
      setBanner(err instanceof Error ? err.message : 'Failed to approve commitment.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleReject = async () => {
    if (!selected || selected.status !== 'Pending' || !reason.trim() || submitting) return;
    setSubmitting(true);
    try {
      const res = await submitApprovalDecision(
        selected.approvalId,
        'rejected',
        reason.trim(),
      );
      setItems((prev) =>
        prev.map((i) =>
          i.approvalId === selected.approvalId
            ? { ...i, status: 'Rejected', comments: reason.trim() }
            : i,
        ),
      );
      setBanner(`Rejected ${selected.approvalId} — Order ${res.orderId} updated to ${res.orderStatus} (${res.source}).`);
      setConfirmReject(false);
      setReason('');
    } catch (err) {
      setBanner(err instanceof Error ? err.message : 'Failed to reject commitment.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <CheckSquare className="w-5 h-5 text-purple-600" />
            <h1 className="text-xl font-bold text-[var(--text-primary)]">Approval Queue</h1>
            <Badge variant={dataSource === 'Live Data' ? 'green' : 'neutral'}>{dataSource}</Badge>
          </div>
          <p className="text-xs text-[var(--text-muted)] mt-0.5">
            Review and approve pending order commitments and operational decisions.
          </p>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <Button size="sm" variant="secondary" onClick={() => void loadQueue()}>
            <RefreshCw className="w-3.5 h-3.5 mr-1" />
            Refresh
          </Button>
          <span className="text-[11px] text-[var(--text-muted)]">Updated {lastUpdated}</span>
        </div>
      </div>

      {banner && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-xs text-emerald-900">
          {banner}
        </Card>
      )}

      {/* 6 Clickable KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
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

      {/* Search, Filters & Table */}
      <Card className="p-4 space-y-4">
        <div className="flex flex-wrap gap-2.5 items-center">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="w-4 h-4 absolute left-3 top-2.5 text-[var(--text-muted)]" />
            <input
              placeholder="Search Order ID, PO, Customer, Product..."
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
          <select className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]" value={risk} onChange={(e) => setRisk(e.target.value)}>
            <option value="ALL">All Risks</option>
            <option value="Low">Low</option>
            <option value="High">High</option>
          </select>
          <select className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]" value={urgency} onChange={(e) => setUrgency(e.target.value)}>
            <option value="ALL">All Urgencies</option>
            <option value="Urgent">Urgent</option>
            <option value="Standard">Standard</option>
          </select>
          <select className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)]" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="ALL">All Statuses</option>
            <option value="Pending">Pending</option>
            <option value="Approved">Approved</option>
            <option value="Rejected">Rejected</option>
          </select>
          <Button size="sm" variant="ghost" onClick={clearFilters}>
            <RotateCcw className="w-3.5 h-3.5 mr-1" />
            Clear Filters
          </Button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Approval ID</th>
                <th className="py-2 pr-3">Order ID</th>
                <th className="py-2 pr-3">Customer PO</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Product</th>
                <th className="py-2 pr-3">Plant</th>
                <th className="py-2 pr-3">Qty</th>
                <th className="py-2 pr-3">Requested</th>
                <th className="py-2 pr-3">Proposed</th>
                <th className="py-2 pr-3">Risk</th>
                <th className="py-2 pr-3">Urgency</th>
                <th className="py-2 pr-3">Deadline</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {filtered.map((i) => (
                <tr
                  key={i.approvalId}
                  onClick={() => setSelectedId(i.approvalId)}
                  className={`cursor-pointer hover:bg-[var(--bg-surface-hover)] ${
                    i.urgency === 'Urgent' ? 'bg-amber-50/40' : ''
                  }`}
                >
                  <td className="py-2.5 pr-3 font-mono font-medium text-purple-700">{i.approvalId}</td>
                  <td className="py-2.5 pr-3 font-mono">{i.orderId}</td>
                  <td className="py-2.5 pr-3 font-mono">{i.customerPo}</td>
                  <td className="py-2.5 pr-3">{i.customer}</td>
                  <td className="py-2.5 pr-3">{i.product}</td>
                  <td className="py-2.5 pr-3">{i.plant}</td>
                  <td className="py-2.5 pr-3">{i.qty.toLocaleString()} {i.uom}</td>
                  <td className="py-2.5 pr-3">{i.requestedDate}</td>
                  <td className="py-2.5 pr-3 font-medium">{i.proposedDate}</td>
                  <td className="py-2.5 pr-3"><Badge variant={i.risk === 'Low' ? 'green' : 'red'}>{i.risk}</Badge></td>
                  <td className="py-2.5 pr-3"><Badge variant={i.urgency === 'Urgent' ? 'orange' : 'neutral'}>{i.urgency}</Badge></td>
                  <td className="py-2.5 pr-3">{i.deadline}</td>
                  <td className="py-2.5 pr-3"><Badge variant={i.status === 'Approved' ? 'green' : i.status === 'Rejected' ? 'red' : 'orange'}>{i.status}</Badge></td>
                  <td className="py-2.5">
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedId(i.approvalId);
                      }}
                    >
                      Review
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {/* Approval Detail Drawer */}
      <Drawer
        isOpen={Boolean(selected)}
        onClose={() => {
          setSelectedId(null);
          setConfirmApprove(false);
          setConfirmReject(false);
        }}
        title={selected ? `${selected.approvalId} — ${selected.orderId}` : 'Approval Review'}
      >
        {selected && (
          <div className="space-y-4 text-xs">
            <div className="space-y-1">
              <div className="font-semibold text-[var(--text-primary)]">A. Approval Summary</div>
              <div>{selected.customer} • {selected.product} ({selected.qty} {selected.uom}) • Plant {selected.plant}</div>
              <div>Submitted: {selected.submittedOn} • Status: <strong>{selected.status}</strong></div>
            </div>

            <div className="grid grid-cols-3 gap-2">
              <div className="p-2 rounded border border-[var(--border-subtle)]">
                <div className="text-[var(--text-muted)]">Requested</div>
                <div className="font-semibold">{selected.requestedDate}</div>
              </div>
              <div className="p-2 rounded border border-purple-300 bg-purple-50/40">
                <div className="text-purple-800">Proposed</div>
                <div className="font-semibold">{selected.proposedDate}</div>
              </div>
              <div className="p-2 rounded border border-emerald-300 bg-emerald-50/40">
                <div className="text-emerald-800">Approved</div>
                <div className="font-semibold">{selected.approvedDate ?? 'Not yet approved'}</div>
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="font-semibold text-[var(--text-primary)]">C. Feasibility Assessment</div>
              <div>• <strong>Inventory Agent:</strong> FG checked; shortfall routed to production.</div>
              <div>• <strong>Procurement Agent:</strong> Supplier ETA 2026-12-18 (Bharat Forge).</div>
              <div>• <strong>Planning Agent:</strong> CNC-02 completion 2026-12-20.</div>
              <div>• <strong>Transport Agent:</strong> BlueDart Surface P80 2 days.</div>
            </div>

            {selected.status === 'Pending' ? (
              <div className="pt-3 border-t border-[var(--border-subtle)] space-y-2">
                {!confirmApprove && !confirmReject && (
                  <div className="flex gap-2">
                    <Button size="sm" variant="primary" onClick={() => setConfirmApprove(true)}>
                      Approve
                    </Button>
                    <Button size="sm" variant="secondary" onClick={() => setConfirmReject(true)}>
                      Reject
                    </Button>
                  </div>
                )}
                {confirmApprove && (
                  <div className="p-3 rounded border border-emerald-300 bg-emerald-50 space-y-2">
                    <div>Confirm approval of <strong>{selected.proposedDate}</strong> for {selected.orderId}?</div>
                    <input
                      placeholder="Optional approval comment..."
                      className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)] bg-white"
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                    />
                    <div className="flex gap-2">
                      <Button size="sm" variant="primary" onClick={handleApprove}>Confirm Approve</Button>
                      <Button size="sm" variant="ghost" onClick={() => setConfirmApprove(false)}>Cancel</Button>
                    </div>
                  </div>
                )}
                {confirmReject && (
                  <div className="p-3 rounded border border-rose-300 bg-rose-50 space-y-2">
                    <div>Provide required rejection reason for {selected.orderId}:</div>
                    <input
                      placeholder="Required rejection reason..."
                      className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)] bg-white"
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                    />
                    <div className="flex gap-2">
                      <Button size="sm" variant="secondary" disabled={!reason.trim()} onClick={handleReject}>Confirm Reject</Button>
                      <Button size="sm" variant="ghost" onClick={() => setConfirmReject(false)}>Cancel</Button>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="p-3 rounded border border-[var(--border-subtle)] bg-slate-50">
                Decision: <strong>{selected.status}</strong> • {selected.comments}
              </div>
            )}
          </div>
        )}
      </Drawer>
    </div>
  );
};
