import React, { useState } from 'react';
import { Bot, CheckCircle2, Play, RefreshCw, Send, ShieldAlert } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { INITIAL_ORDERS } from './salesService';

type ExecStatus = 'Waiting' | 'Running' | 'Completed' | 'Failed';

export const FeasibilityWorkspaceView: React.FC = () => {
  const { navigate } = useRouter();
  const [orderId, setOrderId] = useState(INITIAL_ORDERS[1].id);
  const order = INITIAL_ORDERS.find((o) => o.id === orderId) ?? INITIAL_ORDERS[1];
  const [execStatus, setExecStatus] = useState<ExecStatus>('Completed');
  const [banner, setBanner] = useState<string | null>(null);

  const agents = [
    {
      name: 'Inventory Agent',
      status: execStatus,
      timestamp: '2026-12-09 16:40:12',
      duration: '1.2s',
      inputs: 'scm.finished_goods_stock, scm.inventory_stock',
      summary: 'FG Available: 250 PCS • Shortfall: 350 PCS',
      detail: 'Reserved 250 PCS FG; 350 PCS routed to production with 85% BOM ready.',
      confidence: '94%',
      warning: 'Alloy Steel Bar short by 120 KG',
    },
    {
      name: 'Allocation Agent',
      status: execStatus,
      timestamp: '2026-12-09 16:40:14',
      duration: '1.8s',
      inputs: 'scm.allocation_proposals, scm.fg_reservations',
      summary: 'Lot A (250 FG) + Lot B (350 Prod)',
      detail: 'No donor preemption required; planner approval pending.',
      confidence: '91%',
      warning: '',
    },
    {
      name: 'RFQ Agent',
      status: execStatus,
      timestamp: '2026-12-09 16:40:16',
      duration: '1.5s',
      inputs: 'scm.rfq_recommendations, scm.supplier_lead_time_stats',
      summary: 'Recommended: Bharat Forge (Arrival: 2026-12-18)',
      detail: 'P80 lead time 4 days; 96% on-time reliability.',
      confidence: '88%',
      warning: 'Material arrives 2 days after requested date',
    },
    {
      name: 'Planning Agent',
      status: execStatus,
      timestamp: '2026-12-09 16:40:18',
      duration: '2.1s',
      inputs: 'scm.work_centers, scm.planning_results',
      summary: 'CNC-02 • Completion: 2026-12-20 (PLN-4091)',
      detail: '80% utilized; 350 PCS scheduled 2026-12-19 to 2026-12-20.',
      confidence: '86%',
      warning: '',
    },
    {
      name: 'Transportation Agent',
      status: execStatus,
      timestamp: '2026-12-09 16:40:20',
      duration: '0.9s',
      inputs: 'scm.transport_stats, scm.carriers',
      summary: 'BlueDart Surface • P50: 1d, P80: 2d',
      detail: 'Estimated delivery 2026-12-21 to Chakan MIDC, Pune.',
      confidence: '90%',
      warning: '',
    },
    {
      name: 'Date Validator',
      status: execStatus,
      timestamp: '2026-12-09 16:40:21',
      duration: '0.4s',
      inputs: 'scm.order_date_proposals, CAL-STD',
      summary: 'Proposed: 2026-12-21 (Validated)',
      detail: 'Passed all 6 deterministic chronology & working-day rules.',
      confidence: '95%',
      warning: '+5 days variance vs customer requested date',
    },
  ];

  return (
    <div className="space-y-5">
      {/* Header + F. Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Bot className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Feasibility Workspace</h1>
          <select
            className="px-2.5 py-1 text-xs rounded-lg border border-[var(--border-subtle)] font-mono"
            value={orderId}
            onChange={(e) => setOrderId(e.target.value)}
          >
            {INITIAL_ORDERS.map((o) => (
              <option key={o.id} value={o.id}>
                {o.id} ({o.poNumber})
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setExecStatus('Running');
              setTimeout(() => {
                setExecStatus('Completed');
                setBanner(`Re-ran all 6 feasibility agents for ${order.id}.`);
              }, 350);
            }}
          >
            <Play className="w-3.5 h-3.5 mr-1" />
            Run Feasibility Again
          </Button>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/live-orders')}>
            View Agent Details
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => setBanner('Risk Explanation: Alloy Steel Bar shortage + 4d supplier lead time.')}
          >
            View Risk Explanation
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => setBanner(`Recalculation requested for ${order.id}.`)}
          >
            <RefreshCw className="w-3.5 h-3.5 mr-1" />
            Request Recalculation
          </Button>
          <Button
            size="sm"
            variant="primary"
            onClick={() =>
              setBanner(`Submitted proposed date (${order.proposedDate ?? '2026-12-21'}) for Plant Head Approval.`)
            }
          >
            <Send className="w-3.5 h-3.5 mr-1" />
            Submit for Plant Head Approval
          </Button>
          <Button size="sm" variant="ghost" onClick={() => navigate(`/app/sales/orders/${order.id}`)}>
            View Approval History
          </Button>
        </div>
      </div>

      {banner && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-xs text-emerald-900">
          {banner}
        </Card>
      )}

      {/* A. Order Summary */}
      <Card className="p-4 grid grid-cols-2 md:grid-cols-7 gap-3 text-xs">
        <div><div className="text-[var(--text-muted)]">Order No.</div><div className="font-mono font-semibold">{order.id}</div></div>
        <div><div className="text-[var(--text-muted)]">Customer</div><div className="font-semibold">{order.customerName}</div></div>
        <div><div className="text-[var(--text-muted)]">Material</div><div className="font-semibold">{order.material}</div></div>
        <div><div className="text-[var(--text-muted)]">Quantity</div><div className="font-semibold">{order.quantity.toLocaleString()} {order.uom}</div></div>
        <div><div className="text-[var(--text-muted)]">Requested Date</div><div className="font-semibold">{order.requestedDate}</div></div>
        <div><div className="text-[var(--text-muted)]">Plant</div><div className="font-semibold">{order.plant}</div></div>
        <div><div className="text-[var(--text-muted)]">Feasibility Status</div><Badge variant="orange">{order.status}</Badge></div>
      </Card>

      {/* C. Feasibility Results + E. Date Proposal */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <Card className="lg:col-span-7 p-4 space-y-2 text-xs">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Feasibility Results</h2>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div><div className="text-[var(--text-muted)]">Date Variance</div><Badge variant="orange">+5 days later</Badge></div>
            <div><div className="text-[var(--text-muted)]">Feasibility</div><div className="font-semibold">Feasible with delay</div></div>
            <div><div className="text-[var(--text-muted)]">Risk</div><Badge variant="red">{order.riskLevel}</Badge></div>
            <div><div className="text-[var(--text-muted)]">Confidence</div><div className="font-semibold">{Math.round(order.confidence * 100)}%</div></div>
          </div>
          <div className="pt-2 border-t border-[var(--border-subtle)] text-[var(--text-secondary)]">
            <strong>Reason for delay:</strong> Raw material shortage (Alloy Steel Bar) • Supplier arrival 2026-12-18 • Production completion 2026-12-20 • Transit 1–2 days.
          </div>
        </Card>

        <Card className="lg:col-span-5 p-4 space-y-2 text-xs">
          <h2 className="text-sm font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4 text-emerald-600" />
            Date Proposal (Read-Only)
          </h2>
          <div className="grid grid-cols-3 gap-2">
            <div className="p-2 rounded border border-[var(--border-subtle)]">
              <div className="text-[var(--text-muted)]">Requested Date</div>
              <div className="font-semibold">{order.requestedDate}</div>
            </div>
            <div className="p-2 rounded border border-[var(--border-subtle)]">
              <div className="text-[var(--text-muted)]">Earliest Feasible</div>
              <div className="font-semibold">{order.proposedDate ?? '2026-12-21'}</div>
            </div>
            <div className="p-2 rounded border border-purple-300 bg-purple-50/50">
              <div className="text-purple-800">Proposed Commitment</div>
              <div className="font-semibold text-purple-900">{order.proposedDate ?? '2026-12-21'}</div>
            </div>
          </div>
        </Card>
      </div>

      {/* B. Agent Execution Panel (6 Agents) */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {agents.map((a) => (
          <Card key={a.name} className="p-4 space-y-1.5 text-xs">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-[var(--text-primary)]">{a.name}</h3>
              <Badge variant={a.status === 'Completed' ? 'green' : 'blue'}>{a.status}</Badge>
            </div>
            <div className="text-[11px] text-[var(--text-muted)]">
              {a.timestamp} • {a.duration} • Confidence: {a.confidence}
            </div>
            <div className="font-medium text-[var(--text-primary)]">{a.summary}</div>
            <div className="text-[var(--text-secondary)]">{a.detail}</div>
            <div className="text-[11px] text-[var(--text-muted)]">Inputs: {a.inputs}</div>
            {a.warning && (
              <div className="text-[11px] text-amber-800 flex items-center gap-1 pt-0.5">
                <ShieldAlert className="w-3.5 h-3.5 text-amber-600 shrink-0" />
                {a.warning}
              </div>
            )}
          </Card>
        ))}
      </div>

      {/* D. Feasibility Breakdown (4 Sections) */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
        <Card className="p-4 space-y-1">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">1. Inventory Feasibility</h3>
          <div>FG Required: 600 PCS • FG Available: 250 PCS • Reserved: 250 PCS</div>
          <div>Remaining Production: 350 PCS • RM Shortage: Alloy Steel Bar (120 KG)</div>
        </Card>
        <Card className="p-4 space-y-1">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">2. Procurement Feasibility</h3>
          <div>Shortage: 120 KG • Recommended Supplier: Bharat Forge</div>
          <div>Expected Arrival: 2026-12-18 • Lead Time: 4 days • Reliability: 96%</div>
        </Card>
        <Card className="p-4 space-y-1">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">3. Production Feasibility</h3>
          <div>Work Center: CNC-02 • Available Capacity: 20% free (80% workload)</div>
          <div>Proposed Start: 2026-12-19 • Expected Completion: 2026-12-20</div>
        </Card>
        <Card className="p-4 space-y-1">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">4. Logistics Feasibility</h3>
          <div>Origin: Plant {order.plant} • Destination: {order.shipTo}</div>
          <div>Carrier: BlueDart Surface • Transit: 1–2 days • Est. Arrival: 2026-12-21</div>
        </Card>
      </div>
    </div>
  );
};
