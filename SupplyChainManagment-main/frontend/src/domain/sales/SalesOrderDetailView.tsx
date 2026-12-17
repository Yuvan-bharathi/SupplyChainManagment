import React from 'react';
import { CheckCircle2, ClipboardList } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { DocumentCenterPanel } from '@/components/documents/DocumentCenterPanel';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { INITIAL_COMMUNICATIONS, INITIAL_ORDERS } from './salesService';

const TIMELINE = [
  'PO Received',
  'PO Extracted',
  'Order Validated',
  'Order Registered',
  'Feasibility Started',
  'Inventory Checked',
  'Procurement Checked',
  'PPC Planning Completed',
  'Transport Checked',
  'Date Proposal Generated',
  'Plant Head Approval',
  'Customer Confirmation',
];

export const SalesOrderDetailView: React.FC = () => {
  const { params, navigate } = useRouter();
  const order = INITIAL_ORDERS.find((o) => o.id === params.orderId) ?? INITIAL_ORDERS[0];
  const comms = INITIAL_COMMUNICATIONS.filter((c) => c.orderId === order.id);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/orders')}>
            ← Order Book
          </Button>
          <ClipboardList className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">
            Order {order.id} — {order.customerName}
          </h1>
          <Badge variant={order.status === 'Confirmed' ? 'green' : 'orange'}>{order.status}</Badge>
        </div>
        <div className="flex gap-2 text-xs">
          <Badge variant="neutral">Req: {order.requestedDate}</Badge>
          <Badge variant="blue">Prop: {order.proposedDate ?? '—'}</Badge>
          <Badge variant="green">Appr: {order.approvedDate ?? 'Pending'}</Badge>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 text-xs">
        {/* Left Column (8 cols) */}
        <div className="lg:col-span-8 space-y-4">
          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Order Details</h2>
            <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
              <div><div className="text-[var(--text-muted)]">Customer PO</div><div className="font-mono font-medium">{order.poNumber}</div></div>
              <div><div className="text-[var(--text-muted)]">Plant &amp; Terms</div><div className="font-medium">{order.plant} • {order.paymentTerms} ({order.currency})</div></div>
              <div><div className="text-[var(--text-muted)]">Confidence</div><div className="font-medium">{Math.round(order.confidence * 100)}%</div></div>
              <div><div className="text-[var(--text-muted)]">Requested Date</div><div className="font-medium">{order.requestedDate}</div></div>
              <div><div className="text-[var(--text-muted)]">Proposed Date</div><div className="font-medium text-purple-700">{order.proposedDate ?? 'Pending'}</div></div>
              <div><div className="text-[var(--text-muted)]">Approved Date</div><div className="font-medium text-emerald-700">{order.approvedDate ?? 'Not yet approved'}</div></div>
              <div className="col-span-2 md:col-span-3"><div className="text-[var(--text-muted)]">Ship-to Address</div><div className="font-medium">{order.shipTo}</div></div>
            </div>
          </Card>

          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Line Items &amp; Fulfillment</h2>
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
                <tr>
                  <th className="py-2 pr-2">#</th>
                  <th className="py-2 pr-2">Material</th>
                  <th className="py-2 pr-2">Ordered</th>
                  <th className="py-2 pr-2">Confirmed</th>
                  <th className="py-2">Status</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td className="py-2 pr-2 font-mono">10</td>
                  <td className="py-2 pr-2 font-medium">{order.material}</td>
                  <td className="py-2 pr-2">{order.quantity.toLocaleString()} {order.uom}</td>
                  <td className="py-2 pr-2">{order.approvedDate ? order.quantity.toLocaleString() : '0'} {order.uom}</td>
                  <td className="py-2"><Badge variant="neutral">{order.status}</Badge></td>
                </tr>
              </tbody>
            </table>
          </Card>

          <Card className="p-4 space-y-2">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Feasibility &amp; Agent Activity</h2>
            <div>• <strong>Intake Agent:</strong> Extracted PO {order.poNumber} (94% confidence)</div>
            <div>• <strong>Inventory Agent:</strong> FG &amp; BOM checked at Plant {order.plant}</div>
            <div>• <strong>PPC &amp; Transport Agents:</strong> Proposed date {order.proposedDate ?? 'Pending'}</div>
            <div className="pt-1">
              <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/feasibility')}>
                Open Feasibility Workspace
              </Button>
            </div>
          </Card>

          <DocumentCenterPanel
            docType="order_confirmation"
            entityId={order.id}
            orderId={order.id}
            title="Order Confirmation & Invoices (Document Agent)"
            extraDocTypes={[
              { docType: 'proforma_invoice', label: 'Generate Proforma Invoice' },
              { docType: 'tax_invoice', label: 'Generate Tax Invoice' },
            ]}
          />
        </div>

        {/* Right Column (4 cols) */}
        <div className="lg:col-span-4 space-y-4">
          <Card className="p-4 space-y-2">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Approvals &amp; Risk</h2>
            <div className="flex justify-between"><span>Risk Level</span><Badge variant={order.riskLevel === 'Low' ? 'green' : 'red'}>{order.riskLevel}</Badge></div>
            <div><strong>Plant Head Approval:</strong> {order.approvedDate ? `Approved (${order.approvedDate})` : 'Awaiting sign-off'}</div>
          </Card>

          <Card className="p-4 space-y-2">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Order Lifecycle Timeline</h2>
            <div className="space-y-1.5">
              {TIMELINE.map((step, i) => {
                const done = order.status === 'Confirmed' ? true : i < 10;
                return (
                  <div key={step} className="flex items-center gap-2">
                    <CheckCircle2 className={`w-3.5 h-3.5 shrink-0 ${done ? 'text-emerald-600' : 'text-slate-300'}`} />
                    <span className={done ? 'text-[var(--text-primary)]' : 'text-[var(--text-muted)]'}>{step}</span>
                  </div>
                );
              })}
            </div>
          </Card>

          <Card className="p-4 space-y-2">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Documents &amp; Communications</h2>
            <div>• Customer PO: {order.poNumber}.pdf</div>
            <div>• Confirmation Draft: SO_{order.id}_Confirmation.pdf</div>
            {comms.map((c) => (
              <div key={c.id} className="p-2 rounded border border-[var(--border-subtle)] flex justify-between">
                <span className="truncate">{c.type}</span>
                <Badge variant={c.draftStatus === 'Sent' ? 'green' : 'neutral'}>{c.draftStatus}</Badge>
              </div>
            ))}
          </Card>
        </div>
      </div>
    </div>
  );
};
