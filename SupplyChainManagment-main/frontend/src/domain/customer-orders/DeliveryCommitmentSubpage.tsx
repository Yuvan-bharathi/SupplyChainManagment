import React, { useMemo, useState } from 'react';
import { CalendarCheck, CheckCircle2, AlertTriangle, ArrowLeft } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { calculateDeliverySchedule, CustomerOrder } from './customerOrderStore';
import { CustomerOrderTab } from './OrderBookSubpage';

interface DeliveryCommitmentSubpageProps {
  orders: CustomerOrder[];
  selectedOrderId: string;
  onSelectOrderId: (id: string) => void;
  onUpdateOrder: (orderId: string, patch: Partial<CustomerOrder>) => void;
  onNavigateTab: (tab: CustomerOrderTab, orderId?: string) => void;
}

export const DeliveryCommitmentSubpage: React.FC<DeliveryCommitmentSubpageProps> = ({
  orders,
  selectedOrderId,
  onSelectOrderId,
  onUpdateOrder,
  onNavigateTab,
}) => {
  const order = orders.find((o) => o.id === selectedOrderId) || orders[0];
  const schedule = useMemo(() => calculateDeliverySchedule(order), [order]);

  const [proposedDate, setProposedDate] = useState(
    order.proposedDeliveryDate || schedule.earliestDate
  );
  const [approver, setApprover] = useState('Marcus Vance (Plant Head)');
  const [notes, setNotes] = useState('');
  const [approvedBanner, setApprovedBanner] = useState(false);

  const commitmentStatus =
    schedule.delayDays === 0 ? 'On Time' : schedule.delayDays <= 4 ? 'At Risk' : 'Delayed';

  const handleApprove = () => {
    onUpdateOrder(order.id, {
      proposedDeliveryDate: proposedDate,
      committedDeliveryDate: proposedDate,
      estimatedDeliveryDate: proposedDate,
      confirmedQuantity: order.orderQuantity,
      status: 'Confirmed',
      approvedBy: approver,
      approvedAt: '2026-12-10 14:25',
      approvalNotes: notes,
    });
    setApprovedBanner(true);
    setTimeout(() => setApprovedBanner(false), 3000);
  };

  const handleReturnForReview = () => {
    onUpdateOrder(order.id, {
      status: 'Feasibility Pending',
      approvalNotes: notes || 'Returned for feasibility re-evaluation.',
    });
  };

  return (
    <div className="space-y-4 text-xs">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">Delivery Commitment</h2>
          <p className="text-xs text-slate-500">
            Review the earliest achievable delivery date and approve a realistic customer delivery commitment.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={order.id}
            onChange={(e) => {
              onSelectOrderId(e.target.value);
              const next = orders.find((o) => o.id === e.target.value);
              if (next) setProposedDate(next.proposedDeliveryDate || calculateDeliverySchedule(next).earliestDate);
            }}
            className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white font-medium"
          >
            {orders.map((o) => (
              <option key={o.id} value={o.id}>
                {o.poNumber} — {o.customerName}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => onNavigateTab('feasibility', order.id)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-medium hover:bg-slate-50"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            View Feasibility
          </button>
        </div>
      </div>

      {approvedBanner && (
        <div className="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 font-medium flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4" />
          Delivery commitment ({proposedDate}) approved for {order.poNumber}. Order Book & Tracking updated.
        </div>
      )}

      {/* Date Comparison */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
        <Card className="p-3.5">
          <div className="text-[11px] text-slate-500">Customer Requested Date</div>
          <div className="text-lg font-bold text-slate-900 mt-1">{order.requestedDeliveryDate}</div>
        </Card>
        <Card className="p-3.5">
          <div className="text-[11px] text-slate-500">Earliest Achievable Date</div>
          <div className="text-lg font-bold text-sky-700 mt-1">{schedule.earliestDate}</div>
        </Card>
        <Card className="p-3.5">
          <div className="text-[11px] text-slate-500">Proposed Committed Date</div>
          <div className="text-lg font-bold text-violet-700 mt-1">{proposedDate}</div>
        </Card>
        <Card className="p-3.5 flex items-center justify-between">
          <div>
            <div className="text-[11px] text-slate-500">Schedule Variance</div>
            <div className="text-lg font-bold text-slate-900 mt-1">
              {schedule.delayDays === 0 ? 'On Time' : `+${schedule.delayDays} days`}
            </div>
          </div>
          <Badge variant={commitmentStatus === 'On Time' ? 'green' : commitmentStatus === 'At Risk' ? 'orange' : 'red'}>
            {commitmentStatus}
          </Badge>
        </Card>
      </div>

      {/* Step-by-Step Schedule & Timeline */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-7 p-4 overflow-x-auto">
          <h3 className="text-sm font-bold text-slate-800 mb-3">Delivery Date Calculation Schedule</h3>
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">Activity</th>
                <th className="py-2 pr-3">Start Date</th>
                <th className="py-2 pr-3">End Date</th>
                <th className="py-2">Duration</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {schedule.activities.map((act) => (
                <tr key={act.activity}>
                  <td className="py-2 pr-3 font-medium text-slate-800">{act.activity}</td>
                  <td className="py-2 pr-3">{act.startDate}</td>
                  <td className="py-2 pr-3">{act.endDate}</td>
                  <td className="py-2 font-semibold">{act.durationDays} {act.durationDays === 1 ? 'day' : 'days'}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {/* Horizontal Milestone Visualization */}
          <div className="mt-4 pt-3 border-t border-slate-100">
            <div className="text-[11px] font-semibold text-slate-500 mb-2">Delivery Timeline Milestones</div>
            <div className="flex flex-wrap items-center gap-2">
              {['Material Availability', 'Production', 'Quality', 'Packaging', 'Dispatch', 'Customer Delivery'].map((m, i) => (
                <div key={m} className="flex items-center gap-1.5">
                  <span className="px-2.5 py-1 rounded-full bg-violet-50 border border-violet-200 text-violet-700 font-medium text-[11px]">
                    {m}
                  </span>
                  {i < 5 && <span className="text-slate-300">→</span>}
                </div>
              ))}
            </div>
          </div>
        </Card>

        {/* Approval Workflow */}
        <Card className="lg:col-span-5 p-4 space-y-3">
          <div className="flex items-center gap-2">
            <CalendarCheck className="w-4 h-4 text-violet-600" />
            <h3 className="text-sm font-bold text-slate-800">Approval Workflow</h3>
          </div>

          <div className="space-y-2.5">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Proposed Delivery Date</label>
              <input
                type="date"
                value={proposedDate}
                onChange={(e) => setProposedDate(e.target.value)}
                className="w-full h-8 px-2.5 rounded-lg border border-slate-200"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Authorized Approver</label>
              <input
                type="text"
                value={approver}
                onChange={(e) => setApprover(e.target.value)}
                className="w-full h-8 px-2.5 rounded-lg border border-slate-200"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Approval Notes</label>
              <textarea
                rows={3}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Enter commitment notes or risk mitigation instructions..."
                className="w-full p-2 rounded-lg border border-slate-200"
              />
            </div>
          </div>

          {order.riskLevel !== 'Low' && (
            <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <div>
                <div className="font-semibold">Risk Factor: {order.riskLevel}</div>
                <div className="text-[11px]">{order.feasibilitySummary}</div>
              </div>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
            <button
              type="button"
              onClick={handleReturnForReview}
              className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-semibold hover:bg-slate-50"
            >
              Return for Review
            </button>
            <button
              type="button"
              onClick={handleApprove}
              className="px-4 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold hover:bg-emerald-700"
            >
              Approve Commitment
            </button>
          </div>
        </Card>
      </div>
    </div>
  );
};
