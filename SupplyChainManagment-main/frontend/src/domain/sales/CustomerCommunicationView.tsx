import React, { useMemo, useState } from 'react';
import { Eye, Mail, Plus, Send, ShieldAlert } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';

type CommCategory =
  | 'Order Acknowledgement'
  | 'Missing Information Request'
  | 'Feasibility Update'
  | 'Delivery Promise Confirmation'
  | 'Delivery Delay Notification'
  | 'Order Change Confirmation';

interface CommItem {
  id: string;
  orderNumber: string;
  poNumber: string;
  customer: string;
  type: CommCategory;
  createdBy: 'Agent' | 'User';
  status: 'Draft' | 'Approved' | 'Sent';
  plantHeadApproved: boolean;
  createdDate: string;
  to: string;
  subject: string;
  body: string;
  deliveryDate: string;
  attachments: string[];
}

const CATEGORIES: ('All' | CommCategory)[] = [
  'All',
  'Order Acknowledgement',
  'Missing Information Request',
  'Feasibility Update',
  'Delivery Promise Confirmation',
  'Delivery Delay Notification',
  'Order Change Confirmation',
];

const INITIAL_ITEMS: CommItem[] = [
  {
    id: 'COM-501',
    orderNumber: 'SO-2026-0511',
    poNumber: 'APX/PO/2026/8810',
    customer: 'Apex Precision Motors Ltd',
    type: 'Delivery Promise Confirmation',
    createdBy: 'Agent',
    status: 'Approved',
    plantHeadApproved: true,
    createdDate: '2026-12-09 11:20',
    to: 'procurement@apexmotors.in',
    subject: 'Delivery Promise Confirmation — SO-2026-0511 (APX/PO/2026/8810)',
    body: 'Dear Rajesh,\n\nWe confirm your order SO-2026-0511 for 3,200 PCS. Approved Delivery Date: 2026-12-20.\n\nRegards,\nManufacturing 360',
    deliveryDate: '2026-12-20 (Confirmed)',
    attachments: ['SO-2026-0511_Confirmation.pdf'],
  },
  {
    id: 'COM-502',
    orderNumber: 'SO-2026-0512',
    poNumber: 'ORN/2026/4402',
    customer: 'Orion Heavy Engineering',
    type: 'Delivery Promise Confirmation',
    createdBy: 'Agent',
    status: 'Draft',
    plantHeadApproved: false,
    createdDate: '2026-12-09 12:05',
    to: 'orders@orionheavy.co.in',
    subject: 'Proposed Delivery Update — SO-2026-0512 (ORN/2026/4402)',
    body: 'Dear Meera,\n\nYour order SO-2026-0512 has a proposed delivery date of 2026-12-21 (pending Plant Head approval).\n\nRegards,\nManufacturing 360',
    deliveryDate: '2026-12-21 (Proposed — Unapproved)',
    attachments: [],
  },
];

export const CustomerCommunicationView: React.FC = () => {
  const [items, setItems] = useState<CommItem[]>(INITIAL_ITEMS);
  const [category, setCategory] = useState<'All' | CommCategory>('All');
  const [selectedId, setSelectedId] = useState(INITIAL_ITEMS[0].id);
  const [viewMode, setViewMode] = useState<'list' | 'detail'>('list');
  const [preview, setPreview] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const filtered = useMemo(
    () => (category === 'All' ? items : items.filter((i) => i.type === category)),
    [items, category],
  );
  const selected = items.find((i) => i.id === selectedId) ?? filtered[0] ?? items[0];

  const isBlocked =
    selected.type === 'Delivery Promise Confirmation' && !selected.plantHeadApproved;

  const updateSelected = (patch: Partial<CommItem>, banner: string) => {
    setItems((prev) => prev.map((i) => (i.id === selected.id ? { ...i, ...patch } : i)));
    setMsg(banner);
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Mail className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Customer Communication</h1>
          <Badge variant="neutral">{filtered.length} Messages</Badge>
        </div>
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              const id = `COM-${500 + items.length + 1}`;
              const created: CommItem = {
                ...INITIAL_ITEMS[0],
                id,
                type: category === 'All' ? 'Order Acknowledgement' : category,
                status: 'Draft',
                plantHeadApproved: category !== 'Delivery Promise Confirmation',
                createdBy: 'Agent',
                createdDate: '2026-12-09 16:55',
              };
              setItems((prev) => [created, ...prev]);
              setSelectedId(id);
              setMsg(`Communications Agent generated draft ${id}.`);
            }}
          >
            <Plus className="w-3.5 h-3.5 mr-1" />
            Generate Draft
          </Button>
          <Button size="sm" variant="secondary" onClick={() => setMsg('Showing communication history.')}>
            View Communication History
          </Button>
        </div>
      </div>

      {msg && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-xs text-emerald-900">
          {msg}
        </Card>
      )}

      {/* A & B: Communication List */}
      {viewMode === 'list' && (
        <>
          <div className="flex flex-wrap gap-1.5">
        {CATEGORIES.map((c) => (
          <button
            key={c}
            onClick={() => setCategory(c)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium ${
              category === c
                ? 'bg-purple-600 text-white'
                : 'border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-[var(--bg-surface-hover)]'
            }`}
          >
            {c}
          </button>
        ))}
      </div>

      {/* B. Communication Table */}
      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Comm ID</th>
                <th className="py-2 pr-3">Order Number</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Communication Type</th>
                <th className="py-2 pr-3">Created By</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Created Date</th>
                <th className="py-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {filtered.map((i) => (
                <tr
                  key={i.id}
                  onClick={() => {
                    setSelectedId(i.id);
                    setViewMode('detail');
                  }}
                  className={`cursor-pointer hover:bg-[var(--bg-surface-hover)] ${
                    selected.id === i.id ? 'bg-purple-50/50' : ''
                  }`}
                >
                  <td className="py-2 pr-3 font-mono">{i.id}</td>
                  <td className="py-2 pr-3 font-mono">{i.orderNumber}</td>
                  <td className="py-2 pr-3">{i.customer}</td>
                  <td className="py-2 pr-3">{i.type}</td>
                  <td className="py-2 pr-3">{i.createdBy}</td>
                  <td className="py-2 pr-3">
                    <Badge
                      variant={
                        i.status === 'Sent' ? 'green' : i.status === 'Approved' ? 'blue' : 'neutral'
                      }
                    >
                      {i.status}
                    </Badge>
                  </td>
                  <td className="py-2 pr-3">{i.createdDate}</td>
                  <td className="py-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedId(i.id);
                        setViewMode('detail');
                      }}
                    >
                      View / Edit
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
        </>
      )}

      {/* C & D: Drill-Through Email Editor */}
      {viewMode === 'detail' && (
        <div className="space-y-4">
          <Button size="sm" variant="secondary" onClick={() => setViewMode('list')}>
            ← Back to Customer Communication
          </Button>
          <Card className="p-4 space-y-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">
            Email Editor — {selected.id}
          </h2>
          <div className="flex gap-2">
            <Button size="sm" variant="secondary" onClick={() => setPreview((v) => !v)}>
              <Eye className="w-3.5 h-3.5 mr-1" />
              {preview ? 'Edit Draft' : 'Preview Email'}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={isBlocked || selected.status !== 'Draft'}
              onClick={() => updateSelected({ status: 'Approved' }, `Approved ${selected.id} for sending.`)}
            >
              Approve Sending
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={isBlocked || selected.status === 'Sent'}
              onClick={() => updateSelected({ status: 'Sent' }, `Sent email ${selected.id} to ${selected.to}.`)}
            >
              <Send className="w-3.5 h-3.5 mr-1" />
              Send Email
            </Button>
          </div>
        </div>

        {isBlocked && (
          <div className="p-3 rounded-lg border border-amber-300 bg-amber-50/70 text-amber-900 flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amber-600 shrink-0" />
            Delivery Promise Confirmation cannot be sent before Plant Head approval.
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div>
            <div className="text-[var(--text-muted)] mb-1">To</div>
            <input
              className="w-full px-3 py-1.5 rounded border border-[var(--border-subtle)]"
              value={selected.to}
              onChange={(e) => updateSelected({ to: e.target.value }, 'Updated recipient.')}
            />
          </div>
          <div>
            <div className="text-[var(--text-muted)] mb-1">Related PO Number</div>
            <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-slate-50 font-mono">
              {selected.poNumber}
            </div>
          </div>
          <div>
            <div className="text-[var(--text-muted)] mb-1">Proposed / Confirmed Delivery Date</div>
            <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-slate-50">
              {selected.deliveryDate}
            </div>
          </div>
        </div>

        <div>
          <div className="text-[var(--text-muted)] mb-1">Subject</div>
          <input
            className="w-full px-3 py-1.5 rounded border border-[var(--border-subtle)]"
            value={selected.subject}
            onChange={(e) => updateSelected({ subject: e.target.value }, 'Updated subject.')}
          />
        </div>

        {preview ? (
          <div className="p-4 rounded border border-[var(--border-subtle)] bg-slate-50 whitespace-pre-wrap">
            {selected.body}
          </div>
        ) : (
          <textarea
            rows={6}
            className="w-full p-3 rounded border border-[var(--border-subtle)]"
            value={selected.body}
            onChange={(e) => updateSelected({ body: e.target.value }, 'Edited draft body.')}
          />
        )}

        <div className="text-[var(--text-muted)]">
          Attached documents:{' '}
          {selected.attachments.length > 0 ? selected.attachments.join(', ') : 'None'}
        </div>
      </Card>
        </div>
      )}
    </div>
  );
};
