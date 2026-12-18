import React, { useEffect, useMemo, useState } from 'react';
import { Eye, Mail, Plus, Send, ShieldAlert } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { apiClient } from '@/services/api/client';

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
  createdBy: string;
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
  {
    id: 'COM-503',
    orderNumber: 'NPM/PO/2026/0148',
    poNumber: 'NPM/PO/2026/0148',
    customer: 'Nexus Precision Manufacturing Pvt. Ltd.',
    type: 'Missing Information Request',
    createdBy: 'AI Agent (domo-llm)',
    status: 'Draft',
    plantHeadApproved: true,
    createdDate: '2026-12-14 14:40',
    to: 'chithragreen2603@gmail.com',
    subject: 'Action Required: Missing Information for Purchase Order NPM/PO/2026/0148',
    body: 'Dear Nexus Precision Manufacturing Pvt. Ltd. Team,\n\nThank you for submitting Purchase Order NPM/PO/2026/0148.\n\nPO Summary:\n- PO Number: NPM/PO/2026/0148\n- Material: AL-HSG-204 — Precision CNC-machined aluminum housing\n- Quantity: 1,000 PCS\n- Requested Delivery Date: 2027-01-05\n\nInformation Requested:\nPlease confirm your GSTIN and receiving bay dock contact details so we can finalize order validation.\n\nBest regards,\nOrder Management Team\nManufacturing 360',
    deliveryDate: '2027-01-05',
    attachments: [],
  },
];

export const CustomerCommunicationView: React.FC = () => {
  const [items, setItems] = useState<CommItem[]>(INITIAL_ITEMS);
  const [category, setCategory] = useState<'All' | CommCategory>('All');
  const [selectedId, setSelectedId] = useState(INITIAL_ITEMS[0].id);
  const [viewMode, setViewMode] = useState<'list' | 'detail'>('list');
  const [preview, setPreview] = useState(false);
  const [sending, setSending] = useState(false);
  const [historyOnly, setHistoryOnly] = useState(false);
  const [draftOpen, setDraftOpen] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [orderOptions, setOrderOptions] = useState<Array<{
    orderNumber: string;
    poNumber: string;
    customer: string;
    email: string;
    deliveryDate: string;
  }>>([]);
  const [draftForm, setDraftForm] = useState({
    orderNumber: 'NPM/PO/2026/0148',
    poNumber: 'NPM/PO/2026/0148',
    customer: 'Nexus Precision Manufacturing Pvt. Ltd.',
    recipient: 'chithragreen2603@gmail.com',
    type: 'Missing Information Request' as CommCategory,
    missingInfoRequest: '',
    deliveryDate: '2027-01-05',
  });
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const loadCommunications = async () => {
      try {
        const res = await apiClient.get<{ items?: any[] }>('/sales/communications');
        if (!active) return;
        const remoteItems: CommItem[] = (res.items ?? []).map((r: any) => ({
          id: r.commId || r.id,
          orderNumber: r.orderNumber || r.poNumber || '',
          poNumber: r.poNumber || r.orderNumber || '',
          customer: r.customer || 'Customer',
          type: (r.type as CommCategory) || 'Missing Information Request',
          createdBy: r.createdBy || 'Agent',
          status: (r.status as 'Draft' | 'Approved' | 'Sent') || 'Draft',
          plantHeadApproved: r.plantHeadApproved ?? r.type !== 'Delivery Promise Confirmation',
          createdDate: r.createdDate || '',
          to: r.recipient || r.to || '',
          subject: r.subject || '',
          body: r.body || '',
          deliveryDate: r.poDetails?.deliveryDate || r.deliveryDate || 'N/A',
          attachments: r.attachments || [],
        }));
        if (remoteItems.length > 0) {
          const remoteIds = new Set(remoteItems.map((x) => x.id));
          setItems([...remoteItems.reverse(), ...INITIAL_ITEMS.filter((x) => !remoteIds.has(x.id))]);
        }
        const pendingId = sessionStorage.getItem('m360_selected_comm_id');
        if (pendingId) {
          sessionStorage.removeItem('m360_selected_comm_id');
          setSelectedId(pendingId);
          setViewMode('detail');
          setMsg(`Loaded AI-composed draft ${pendingId}. Review details and click Send Email to send.`);
        }

        const [ordRes, poRes] = await Promise.all([
          apiClient.get<{ items?: any[] }>('/sales/orders').catch(() => ({ items: [] })),
          apiClient.get<{ items?: any[] }>('/sales/po-inbox').catch(() => ({ items: [] })),
        ]);
        if (!active) return;
        const opts: Array<{
          orderNumber: string;
          poNumber: string;
          customer: string;
          email: string;
          deliveryDate: string;
        }> = [];
        for (const o of ordRes.items ?? []) {
          opts.push({
            orderNumber: o.order_id,
            poNumber: o.poNumber || o.order_id,
            customer: o.customerName || 'Customer',
            email: '',
            deliveryDate: o.requestedDate || '2026-12-30',
          });
        }
        for (const p of poRes.items ?? []) {
          opts.push({
            orderNumber: p.poNumber || p.emailId,
            poNumber: p.poNumber || p.emailId,
            customer: p.customer || 'Customer',
            email: p.sender || '',
            deliveryDate: p.requestedDate || '2026-12-30',
          });
        }
        if (opts.length > 0) {
          setOrderOptions(opts);
        }
      } catch {
        // Keep initial items if backend list fails
      }
    };
    loadCommunications();
    return () => {
      active = false;
    };
  }, []);

  const filtered = useMemo(() => {
    return items.filter((i) => {
      if (historyOnly && i.status === 'Draft') return false;
      if (category !== 'All' && i.type !== category) return false;
      return true;
    });
  }, [items, category, historyOnly]);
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
              setDraftOpen((v) => !v);
              setViewMode('list');
            }}
          >
            <Plus className="w-3.5 h-3.5 mr-1" />
            Generate Draft
          </Button>
          <Button
            size="sm"
            variant={historyOnly ? 'primary' : 'secondary'}
            onClick={() => {
              const next = !historyOnly;
              setHistoryOnly(next);
              setViewMode('list');
              apiClient
                .get<{ items?: any[] }>('/sales/communications')
                .then((res) => {
                  const remoteItems: CommItem[] = (res.items ?? []).map((r: any) => ({
                    id: r.commId || r.id,
                    orderNumber: r.orderNumber || r.poNumber || '',
                    poNumber: r.poNumber || r.orderNumber || '',
                    customer: r.customer || 'Customer',
                    type: (r.type as CommCategory) || 'Missing Information Request',
                    createdBy: r.createdBy || 'Agent',
                    status: (r.status as 'Draft' | 'Approved' | 'Sent') || 'Draft',
                    plantHeadApproved: r.plantHeadApproved ?? r.type !== 'Delivery Promise Confirmation',
                    createdDate: r.createdDate || '',
                    to: r.recipient || r.to || '',
                    subject: r.subject || '',
                    body: r.body || '',
                    deliveryDate: r.poDetails?.deliveryDate || r.deliveryDate || 'N/A',
                    attachments: r.attachments || [],
                  }));
                  if (remoteItems.length > 0) {
                    const remoteIds = new Set(remoteItems.map((x) => x.id));
                    setItems([...remoteItems.reverse(), ...INITIAL_ITEMS.filter((x) => !remoteIds.has(x.id))]);
                  }
                })
                .catch(() => {});
              setMsg(next ? 'Showing sent & approved communication history.' : 'Showing all customer communications.');
            }}
          >
            {historyOnly ? 'Show All Messages' : 'View Communication History'}
          </Button>
        </div>
      </div>

      {msg && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-xs text-emerald-900">
          {msg}
        </Card>
      )}

      {draftOpen && (
        <Card className="p-4 space-y-3 text-xs border border-purple-200 bg-purple-50/30">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Compose New Customer Email Draft with AI</h2>
            <Button size="sm" variant="ghost" onClick={() => setDraftOpen(false)}>Close</Button>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Order / PO</label>
              <select
                className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)] bg-white"
                value={draftForm.orderNumber}
                onChange={(e) => {
                  const chosen = orderOptions.find((o) => o.orderNumber === e.target.value);
                  if (chosen) {
                    setDraftForm((f) => ({
                      ...f,
                      orderNumber: chosen.orderNumber,
                      poNumber: chosen.poNumber,
                      customer: chosen.customer,
                      recipient: chosen.email || f.recipient,
                      deliveryDate: chosen.deliveryDate,
                    }));
                  }
                }}
              >
                {orderOptions.length === 0 ? (
                  <option value={draftForm.orderNumber}>{draftForm.orderNumber} — {draftForm.customer}</option>
                ) : (
                  orderOptions.map((o, idx) => (
                    <option key={`${o.orderNumber}-${idx}`} value={o.orderNumber}>
                      {o.orderNumber} — {o.customer}
                    </option>
                  ))
                )}
              </select>
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Communication Type</label>
              <select
                className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)] bg-white"
                value={draftForm.type}
                onChange={(e) => setDraftForm((f) => ({ ...f, type: e.target.value as CommCategory }))}
              >
                {CATEGORIES.filter((c) => c !== 'All').map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Customer Email</label>
              <input
                className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)] bg-white"
                value={draftForm.recipient}
                onChange={(e) => setDraftForm((f) => ({ ...f, recipient: e.target.value }))}
                placeholder="customer@company.com"
              />
            </div>
          </div>
          <div>
            <label className="block text-[var(--text-muted)] mb-1">Missing Information / Message Instructions</label>
            <textarea
              rows={2}
              className="w-full px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-white"
              value={draftForm.missingInfoRequest}
              onChange={(e) => setDraftForm((f) => ({ ...f, missingInfoRequest: e.target.value }))}
              placeholder="e.g., Please confirm payment terms, GSTIN, and receiving dock contact..."
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button
              size="sm"
              variant="primary"
              disabled={drafting || !draftForm.recipient.trim()}
              onClick={async () => {
                setDrafting(true);
                try {
                  const res = await apiClient.post<{ ok: boolean; item: any }>('/sales/communications/draft', {
                    orderNumber: draftForm.orderNumber,
                    poNumber: draftForm.poNumber,
                    customer: draftForm.customer,
                    recipient: draftForm.recipient,
                    type: draftForm.type,
                    missingInfoRequest: draftForm.missingInfoRequest || `Provide update for ${draftForm.type}`,
                    poDetails: { deliveryDate: draftForm.deliveryDate },
                  });
                  if (res?.item) {
                    const r = res.item;
                    const created: CommItem = {
                      id: r.commId,
                      orderNumber: r.orderNumber || draftForm.orderNumber,
                      poNumber: r.poNumber || draftForm.poNumber,
                      customer: r.customer || draftForm.customer,
                      type: (r.type as CommCategory) || draftForm.type,
                      createdBy: r.createdBy || 'AI Agent',
                      status: 'Draft',
                      plantHeadApproved: r.plantHeadApproved ?? true,
                      createdDate: r.createdDate || '',
                      to: r.recipient || draftForm.recipient,
                      subject: r.subject || '',
                      body: r.body || '',
                      deliveryDate: draftForm.deliveryDate,
                      attachments: [],
                    };
                    setItems((prev) => [created, ...prev]);
                    setSelectedId(created.id);
                    setDraftOpen(false);
                    setHistoryOnly(false);
                    setViewMode('detail');
                    setMsg(`AI generated draft ${created.id} for ${created.to}. Review and click Send Email.`);
                  }
                } catch (err) {
                  setMsg(err instanceof Error ? err.message : 'Failed to generate draft.');
                } finally {
                  setDrafting(false);
                }
              }}
            >
              {drafting ? 'Composing with AI...' : 'Compose Draft with AI'}
            </Button>
          </div>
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
                <th className="py-2 pr-3">Order / PO</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Customer Email</th>
                <th className="py-2 pr-3">Communication Type</th>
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
                  <td className="py-2 pr-3 font-mono text-[11px] text-purple-700">{i.to || '—'}</td>
                  <td className="py-2 pr-3">{i.type}</td>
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
              disabled={isBlocked || selected.status === 'Sent' || sending}
              onClick={async () => {
                setSending(true);
                try {
                  const res = await apiClient.post<{ ok: boolean; smtpSent?: boolean }>(
                    `/sales/communications/${encodeURIComponent(selected.id)}/send`,
                    {
                      recipient: selected.to,
                      subject: selected.subject,
                      body: selected.body,
                    },
                  );
                  if (res?.ok) {
                    updateSelected(
                      { status: 'Sent' },
                      `Email ${selected.id} sent via SMTP to ${selected.to}.`,
                    );
                  }
                } catch (err: any) {
                  setMsg(`Send failed: ${err?.message || 'Unable to send email.'}`);
                } finally {
                  setSending(false);
                }
              }}
            >
              <Send className="w-3.5 h-3.5 mr-1" />
              {sending ? 'Sending...' : 'Send Email'}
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

        {selected.attachments.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-[var(--text-muted)]">Attached Document(s):</span>
            {selected.attachments.map((att) => (
              <span
                key={att}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-purple-50 border border-purple-200 text-purple-800 font-mono text-[11px]"
              >
                📎 {att}
              </span>
            ))}
          </div>
        )}

        {preview ? (
          <div className="p-4 rounded border border-[var(--border-subtle)] bg-slate-50 whitespace-pre-wrap leading-relaxed font-sans text-xs">
            <div className="pb-2 mb-3 border-b border-slate-200 text-[11px] text-slate-600 space-y-0.5">
              <div><strong>To:</strong> {selected.to}</div>
              <div><strong>Subject:</strong> {selected.subject}</div>
              {selected.attachments.length > 0 && (
                <div><strong>Attachments:</strong> {selected.attachments.join(', ')}</div>
              )}
            </div>
            {selected.body}
          </div>
        ) : (
          <textarea
            rows={11}
            className="w-full p-3 rounded border border-[var(--border-subtle)] font-sans leading-relaxed"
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
