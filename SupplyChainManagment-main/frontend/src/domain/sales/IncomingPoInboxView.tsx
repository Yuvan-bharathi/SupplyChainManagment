import React, { useEffect, useMemo, useState } from 'react';
import { apiClient } from '@/services/api/client';
import {
  CheckCircle2,
  Edit3,
  FileText,
  Inbox,
  RefreshCw,
  ShieldAlert,
  Upload,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';

type InboxSection =
  | 'All Incoming POs'
  | 'Needs Review'
  | 'Approved'
  | 'Rejected'
  | 'Extraction Completed'
  | 'Failed Processing';

interface PoRecord {
  emailId: string;
  sender: string;
  subject: string;
  attachment: string;
  fileUrl?: string;
  receivedDate: string;
  customerId: string;
  customerName: string;
  poNumber: string;
  materialCode: string;
  productDescription: string;
  quantity: number;
  uom: string;
  requestedDate: string;
  shipTo: string;
  unitPrice: number;
  currency: string;
  paymentTerms: string;
  extractionStatus: 'Pending' | 'Completed' | 'Failed' | 'Rejected';
  reviewStatus: 'Pending Review' | 'Approved' | 'Rejected';
  section: Exclude<InboxSection, 'All Incoming POs'>;
  confidence: number;
  missingFields: string[];
  humanVerified: boolean;
}

const INITIAL_RECORDS: PoRecord[] = [
  {
    emailId: 'EML-2026-901',
    sender: 'procurement@apexmotors.in',
    subject: 'PO APX/PO/2026/8841 — Back-Case Panel Assembly',
    attachment: 'APX_PO_8841.pdf',
    receivedDate: '2026-12-09 09:14',
    customerId: 'CUST-1001',
    customerName: 'Apex Precision Motors Ltd',
    poNumber: 'APX/PO/2026/8841',
    materialCode: 'SKU-BCP-400',
    productDescription: 'Back-Case Panel Assembly',
    quantity: 5000,
    uom: 'PCS',
    requestedDate: '2026-12-22',
    shipTo: 'Plot 14, SIPCOT Industrial Park, Sriperumbudur, TN',
    unitPrice: 420,
    currency: 'INR',
    paymentTerms: 'Net 45',
    extractionStatus: 'Completed',
    reviewStatus: 'Pending Review',
    section: 'Extraction Completed',
    confidence: 0.94,
    missingFields: [],
    humanVerified: false,
  },
  {
    emailId: 'EML-2026-902',
    sender: 'orders@orionheavy.co.in',
    subject: 'Purchase Order ORN/2026/4419',
    attachment: 'ORN_4419_scan.pdf',
    receivedDate: '2026-12-09 10:02',
    customerId: 'CUST-1002',
    customerName: 'Orion Heavy Engineering',
    poNumber: 'ORN/2026/4419',
    materialCode: 'SKU-HMB-120',
    productDescription: 'Hydraulic Manifold Block',
    quantity: 450,
    uom: 'PCS',
    requestedDate: '2026-12-18',
    shipTo: 'Gate 3, Chakan MIDC Phase II, Pune, MH',
    unitPrice: 1850,
    currency: 'INR',
    paymentTerms: '',
    extractionStatus: 'Completed',
    reviewStatus: 'Pending Review',
    section: 'Needs Review',
    confidence: 0.68,
    missingFields: ['Payment Terms'],
    humanVerified: false,
  },
];

const SECTIONS: InboxSection[] = [
  'All Incoming POs',
  'Needs Review',
  'Approved',
  'Rejected',
  'Extraction Completed',
  'Failed Processing',
];

export const IncomingPoInboxView: React.FC = () => {
  const { navigate } = useRouter();
  const [records, setRecords] = useState<PoRecord[]>([]);
  const [section, setSection] = useState<InboxSection>('All Incoming POs');
  const [selectedId, setSelectedId] = useState<string>('');
  const [searchQuery, setSearchQuery] = useState('');
  const [customerFilter, setCustomerFilter] = useState('All');
  const [reviewFilter, setReviewFilter] = useState<'All' | 'Pending Review' | 'Approved' | 'Rejected'>('All');
  const [confidenceFilter, setConfidenceFilter] = useState<'All' | 'High' | 'Low'>('All');
  const [deciding, setDeciding] = useState(false);
  const [missingInfoOpen, setMissingInfoOpen] = useState(false);
  const [missingInfoText, setMissingInfoText] = useState('');
  const [draftingComm, setDraftingComm] = useState(false);

  const loadInbox = async () => {
    try {
      const res = await apiClient.get<{ items?: any[] }>('/sales/po-inbox');
      const mapped: PoRecord[] = (res.items ?? []).map((r) => {
        const reviewStatus: 'Pending Review' | 'Approved' | 'Rejected' =
          r.reviewStatus === 'Approved' || r.humanVerified === true
            ? 'Approved'
            : r.reviewStatus === 'Rejected' || r.extractionStatus === 'Rejected'
              ? 'Rejected'
              : 'Pending Review';
        const extractionStatus: PoRecord['extractionStatus'] =
          r.extractionStatus === 'Rejected'
            ? 'Rejected'
            : r.extractionStatus === 'Failed'
              ? 'Failed'
              : r.extractionStatus === 'Pending'
                ? 'Pending'
                : 'Completed';
        const conf = Number(r.confidence ?? 0.94);
        const derivedSection: Exclude<InboxSection, 'All Incoming POs'> =
          reviewStatus === 'Approved'
            ? 'Approved'
            : reviewStatus === 'Rejected'
              ? 'Rejected'
              : extractionStatus === 'Failed'
                ? 'Failed Processing'
                : conf < 0.75 || extractionStatus === 'Pending'
                  ? 'Needs Review'
                  : 'Extraction Completed';
        return {
          emailId: r.emailId ?? r.id ?? 'EML-NEW',
          sender: r.sender ?? 'unknown@sender.com',
          subject: r.subject ?? 'Purchase Order',
          attachment: r.attachment ?? 'PO.pdf',
          fileUrl: r.attachmentFile ? `/api/v1/sales/po-inbox/${encodeURIComponent(r.emailId ?? r.id ?? '')}/attachment` : undefined,
          receivedDate: r.receivedDate ?? '',
          customerId: r.customerId ?? 'CUST-1001',
          customerName: r.customer ?? r.customerName ?? 'Customer',
          poNumber: r.poNumber ?? 'PO-NEW',
          materialCode: r.materialCode ?? 'MAT-PCB-001',
          productDescription: r.material ?? r.productDescription ?? 'Component Assembly',
          quantity: Number(r.quantity ?? 100),
          uom: r.uom ?? 'PCS',
          requestedDate: r.requestedDate ?? '2026-12-30',
          shipTo: r.shipTo ?? 'Chennai Plant (P01)',
          unitPrice: Number(r.unitPrice ?? 420),
          currency: r.currency ?? 'INR',
          paymentTerms: r.paymentTerms ?? 'Net 30',
          extractionStatus,
          reviewStatus,
          section: derivedSection,
          confidence: conf,
          missingFields: [],
          humanVerified: reviewStatus === 'Approved',
        };
      });
      setRecords(mapped);
      setBanner((prev) => (prev && prev.includes('API request failed') ? null : prev));
      if (mapped.length > 0) setSelectedId((prev) => prev || mapped[0].emailId);
    } catch (err) {
      setBanner(err instanceof Error ? err.message : 'Failed to load PO Inbox from backend.');
    }
  };

  useEffect(() => {
    void loadInbox();
    const timer = setInterval(() => void loadInbox(), 15000);
    return () => clearInterval(timer);
  }, []);
  const [viewMode, setViewMode] = useState<'list' | 'detail'>('list');
  const [editing, setEditing] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);

  const customers = useMemo(
    () => Array.from(new Set(records.map((r) => r.customerName).filter(Boolean))).sort(),
    [records],
  );

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return records.filter((r) => {
      if (section !== 'All Incoming POs' && r.section !== section) return false;
      if (customerFilter !== 'All' && r.customerName !== customerFilter) return false;
      if (reviewFilter !== 'All' && r.reviewStatus !== reviewFilter) return false;
      if (confidenceFilter === 'High' && r.confidence < 0.75) return false;
      if (confidenceFilter === 'Low' && r.confidence >= 0.75) return false;
      if (
        q &&
        !r.poNumber.toLowerCase().includes(q) &&
        !r.customerName.toLowerCase().includes(q) &&
        !r.attachment.toLowerCase().includes(q) &&
        !r.sender.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [records, section, customerFilter, reviewFilter, confidenceFilter, searchQuery]);

  const hasActiveFilters =
    section !== 'All Incoming POs' ||
    customerFilter !== 'All' ||
    reviewFilter !== 'All' ||
    confidenceFilter !== 'All' ||
    searchQuery.trim() !== '';

  const handleDecision = async (decision: 'approved' | 'rejected') => {
    if (!selected || deciding) return;
    setDeciding(true);
    try {
      await apiClient.post(
        `/sales/po-inbox/${encodeURIComponent(selected.emailId)}/decision`,
        {
          decision,
          reason: decision === 'rejected' ? 'Rejected by Order Manager' : undefined,
        },
      );
      await loadInbox();
      setBanner(
        decision === 'approved'
          ? `Approved extracted information for ${selected.poNumber}.`
          : `Rejected PO ${selected.poNumber}.`,
      );
    } catch (err) {
      setBanner(err instanceof Error ? err.message : `Failed to ${decision} PO.`);
    } finally {
      setDeciding(false);
    }
  };

  const selected = records.find((r) => r.emailId === selectedId) ?? filtered[0] ?? null;

  const updateSelected = (patch: Partial<PoRecord>, msg: string) => {
    if (!selected) return;
    setRecords((prev) => prev.map((r) => (r.emailId === selected.emailId ? { ...r, ...patch } : r)));
    setBanner(msg);
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Inbox className="w-5 h-5 text-[var(--accent-primary)]" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Incoming PO Inbox</h1>
          <Badge variant="neutral">{filtered.length} POs</Badge>
        </div>
        <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--border-subtle)] text-xs font-medium cursor-pointer hover:bg-[var(--bg-surface-hover)]">
          <Upload className="w-3.5 h-3.5" />
          Upload Customer PO
          <input
            type="file"
            accept=".pdf,.docx,.xlsx,.txt"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              const url = URL.createObjectURL(file);
              const id = `EML-2026-${900 + records.length + 1}`;
              const created: PoRecord = {
                ...INITIAL_RECORDS[0],
                emailId: id,
                sender: 'Manual Upload',
                subject: `Uploaded PO: ${file.name}`,
                attachment: file.name,
                fileUrl: url,
                receivedDate: '2026-12-09 16:25',
                poNumber: `UPL/2026/${900 + records.length + 1}`,
                extractionStatus: 'Pending',
                reviewStatus: 'Pending Review',
                section: 'Needs Review',
                confidence: 0.92,
                missingFields: [],
                humanVerified: false,
              };
              setRecords((prev) => [created, ...prev]);
              setSelectedId(id);
              setBanner(`Uploaded ${file.name}. Click "Retry extraction" to run Intake Agent.`);
            }}
          />
        </label>
      </div>

      {banner && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-xs text-emerald-900">
          {banner}
        </Card>
      )}

      {/* A & B: Inbox List View */}
      {viewMode === 'list' && (
        <>
          <div className="flex flex-wrap gap-1.5">
        {SECTIONS.map((s) => (
          <button
            key={s}
            onClick={() => setSection(s)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium ${
              section === s
                ? 'bg-purple-600 text-white'
                : 'border border-[var(--border-subtle)] text-[var(--text-secondary)] hover:bg-[var(--bg-surface-hover)]'
            }`}
          >
            {s}
          </button>
        ))}
      </div>

      {/* B. Filters & Essential PO Inbox Table */}
      <Card className="p-4 space-y-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search PO #, customer, attachment..."
            className="flex-1 min-w-[200px] px-3 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--accent-primary)]"
          />
          <select
            value={customerFilter}
            onChange={(e) => setCustomerFilter(e.target.value)}
            className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)]"
          >
            <option value="All">All Customers</option>
            {customers.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <select
            value={reviewFilter}
            onChange={(e) => setReviewFilter(e.target.value as any)}
            className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)]"
          >
            <option value="All">All Approval Status</option>
            <option value="Pending Review">Pending Review</option>
            <option value="Approved">Approved</option>
            <option value="Rejected">Rejected</option>
          </select>
          <select
            value={confidenceFilter}
            onChange={(e) => setConfidenceFilter(e.target.value as any)}
            className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)]"
          >
            <option value="All">All Confidence</option>
            <option value="High">High (&ge;75%)</option>
            <option value="Low">Needs Review (&lt;75%)</option>
          </select>
          {hasActiveFilters && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setSection('All Incoming POs');
                setSearchQuery('');
                setCustomerFilter('All');
                setReviewFilter('All');
                setConfidenceFilter('All');
              }}
            >
              Clear Filters
            </Button>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">PO Number</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Attachment</th>
                <th className="py-2 pr-3">Received</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Confidence</th>
                <th className="py-2 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-6 text-center text-[var(--text-muted)]">
                    No incoming POs match the current filters.
                  </td>
                </tr>
              ) : (
                filtered.map((r) => (
                  <tr
                    key={r.emailId}
                    onClick={() => {
                      setSelectedId(r.emailId);
                      setEditing(false);
                      setViewMode('detail');
                    }}
                    className={`cursor-pointer hover:bg-[var(--bg-surface-hover)] ${
                      selected?.emailId === r.emailId ? 'bg-purple-50/50' : ''
                    }`}
                  >
                    <td className="py-2.5 pr-3 font-mono font-semibold text-[var(--text-primary)] whitespace-nowrap">
                      {r.poNumber}
                    </td>
                    <td className="py-2.5 pr-3 max-w-[200px] truncate">{r.customerName}</td>
                    <td className="py-2.5 pr-3 font-mono max-w-[200px] truncate text-[var(--text-secondary)]">
                      {r.attachment}
                    </td>
                    <td className="py-2.5 pr-3 whitespace-nowrap text-[var(--text-secondary)]">
                      {r.receivedDate}
                    </td>
                    <td className="py-2.5 pr-3 whitespace-nowrap">
                      <Badge
                        variant={
                          r.reviewStatus === 'Approved'
                            ? 'green'
                            : r.reviewStatus === 'Rejected' || r.extractionStatus === 'Failed'
                              ? 'red'
                              : 'orange'
                        }
                      >
                        {r.reviewStatus === 'Approved'
                          ? 'Approved'
                          : r.reviewStatus === 'Rejected'
                            ? 'Rejected'
                            : r.extractionStatus === 'Failed'
                              ? 'Failed'
                              : 'Pending Review'}
                      </Badge>
                    </td>
                    <td className="py-2.5 pr-3 whitespace-nowrap">
                      <Badge variant={r.confidence >= 0.75 ? 'green' : 'orange'}>
                        {Math.round(r.confidence * 100)}%
                      </Badge>
                    </td>
                    <td className="py-2.5 text-right whitespace-nowrap">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={(e) => {
                          e.stopPropagation();
                          setSelectedId(r.emailId);
                          setEditing(false);
                          setViewMode('detail');
                        }}
                      >
                        Review
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>
        </>
      )}

      {/* C. Drill-Through Split-Screen Detail View */}
      {viewMode === 'detail' && selected && (
        <div className="space-y-4">
          <Button size="sm" variant="secondary" onClick={() => setViewMode('list')}>
            ← Back to Incoming PO Inbox
          </Button>
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Left: Original Document */}
          <Card className="lg:col-span-5 p-4 space-y-3">
            <h2 className="text-sm font-semibold text-[var(--text-primary)] flex items-center gap-2">
              <FileText className="w-4 h-4 text-[var(--accent-primary)]" />
              Original Document ({selected.attachment})
            </h2>
            {selected.fileUrl ? (
              <iframe
                src={selected.fileUrl}
                title={selected.attachment}
                className="w-full h-[380px] rounded border border-[var(--border-subtle)]"
              />
            ) : (
              <div className="p-4 rounded border border-[var(--border-subtle)] bg-slate-50 text-xs space-y-2 h-[380px] overflow-y-auto">
                <div className="font-semibold text-[var(--text-primary)]">
                  PURCHASE ORDER: {selected.poNumber}
                </div>
                <div>From: {selected.customerName} ({selected.sender})</div>
                <div>Ship To: {selected.shipTo}</div>
                <hr />
                <div>
                  Line 1: {selected.materialCode} — {selected.productDescription}
                </div>
                <div>
                  Qty: {selected.quantity.toLocaleString()} {selected.uom} @ {selected.currency}{' '}
                  {selected.unitPrice}
                </div>
                <div>Requested Delivery: {selected.requestedDate}</div>
                <div>Payment Terms: {selected.paymentTerms || 'Not specified'}</div>
              </div>
            )}
          </Card>

          {/* Right: Extracted Information & Actions */}
          <Card className="lg:col-span-7 p-4 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Extracted Information
              </h2>
              <Badge variant={selected.humanVerified ? 'green' : 'orange'}>
                {selected.humanVerified ? 'Human Verified' : 'AI Extracted'}
              </Badge>
            </div>

            {(selected.confidence < 0.75 || selected.missingFields.length > 0) && (
              <div className="p-3 rounded-lg border border-amber-300 bg-amber-50/70 text-xs text-amber-900 flex items-start gap-2">
                <ShieldAlert className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                <div>
                  Sent to manual review: confidence is {Math.round(selected.confidence * 100)}%
                  {selected.missingFields.length > 0
                    ? ` and missing: ${selected.missingFields.join(', ')}`
                    : '.'}
                </div>
              </div>
            )}

            <div className="grid grid-cols-2 gap-3 text-xs">
              <div>
                <div className="text-[var(--text-muted)]">Customer Name &amp; ID</div>
                <div className="font-medium">
                  {selected.customerName} ({selected.customerId})
                </div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Customer PO Number</div>
                {editing ? (
                  <input
                    className="w-full px-2 py-1 rounded border border-[var(--border-subtle)]"
                    value={selected.poNumber}
                    onChange={(e) => updateSelected({ poNumber: e.target.value }, 'Updated PO Number.')}
                  />
                ) : (
                  <div className="font-mono font-medium">{selected.poNumber}</div>
                )}
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Material / Product</div>
                <div className="font-medium">
                  {selected.materialCode} — {selected.productDescription}
                </div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Quantity &amp; UOM</div>
                {editing ? (
                  <input
                    type="number"
                    className="w-full px-2 py-1 rounded border border-[var(--border-subtle)]"
                    value={selected.quantity}
                    onChange={(e) =>
                      updateSelected({ quantity: Number(e.target.value) || 0 }, 'Updated Quantity.')
                    }
                  />
                ) : (
                  <div className="font-medium">
                    {selected.quantity.toLocaleString()} {selected.uom}
                  </div>
                )}
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Requested Delivery Date</div>
                <div className="font-medium">{selected.requestedDate}</div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Unit Price &amp; Currency</div>
                <div className="font-medium">
                  {selected.currency} {selected.unitPrice.toLocaleString()}
                </div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Payment Terms</div>
                <div className="font-medium">{selected.paymentTerms || 'Missing'}</div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Ship-to Address</div>
                <div className="font-medium">{selected.shipTo}</div>
              </div>
            </div>

            {/* E. Actions */}
            <div className="flex flex-wrap gap-2 pt-2 border-t border-[var(--border-subtle)]">
              <Button
                size="sm"
                variant="secondary"
                disabled={deciding || selected.reviewStatus === 'Approved'}
                onClick={() => void handleDecision('approved')}
              >
                <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
                {selected.reviewStatus === 'Approved' ? 'Approved' : 'Accept extracted information'}
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setEditing((v) => !v)}>
                <Edit3 className="w-3.5 h-3.5 mr-1" />
                {editing ? 'Done editing' : 'Edit extracted fields'}
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={deciding}
                onClick={async () => {
                  if (!selected) return;
                  setDeciding(true);
                  try {
                    const res = await apiClient.post<{ ok: boolean; order?: { order_id: string } }>(
                      `/sales/po-inbox/${encodeURIComponent(selected.emailId)}/convert-to-order`,
                    );
                    if (res?.order?.order_id) {
                      sessionStorage.setItem('m360_selected_order_id', res.order.order_id);
                    }
                    navigate('/app/sales/validation');
                  } catch (err) {
                    setBanner(err instanceof Error ? err.message : 'Failed to convert PO to Sales Order.');
                  } finally {
                    setDeciding(false);
                  }
                }}
              >
                {deciding ? 'Converting...' : 'Convert to Sales Order'}
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  setMissingInfoOpen((prev) => !prev);
                  if (!missingInfoText && selected.missingFields?.length) {
                    setMissingInfoText(`Please confirm missing fields: ${selected.missingFields.join(', ')}.`);
                  }
                }}
              >
                Request missing information
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={async () => {
                  if (!selected) return;
                  try {
                    setBanner(`Running Intake OCR Agent on ${selected.poNumber}...`);
                    await apiClient.post(`/sales/po-inbox/${encodeURIComponent(selected.emailId)}/extract`);
                    await loadInbox();
                    setBanner(`Re-ran Intake OCR Agent extraction for ${selected.poNumber}.`);
                  } catch (err) {
                    setBanner(err instanceof Error ? err.message : 'Extraction failed.');
                  }
                }}
              >
                <RefreshCw className="w-3.5 h-3.5 mr-1" />
                Retry extraction
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={deciding || selected.reviewStatus === 'Rejected'}
                onClick={() => void handleDecision('rejected')}
              >
                {selected.reviewStatus === 'Rejected' ? 'Rejected' : 'Reject invalid PO'}
              </Button>
            </div>
            {missingInfoOpen && (
              <div className="mt-3 p-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface-hover)] space-y-2">
                <label className="block text-xs font-medium text-[var(--text-primary)]">
                  What missing information do you want to request from {selected.customerName}?
                </label>
                <textarea
                  rows={3}
                  value={missingInfoText}
                  onChange={(e) => setMissingInfoText(e.target.value)}
                  placeholder="e.g., Please confirm payment terms, exact delivery dock address, and updated unit price..."
                  className="w-full px-3 py-2 text-xs rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--accent-primary)]"
                />
                <div className="flex items-center justify-end gap-2">
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => setMissingInfoOpen(false)}
                    disabled={draftingComm}
                  >
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={draftingComm || !missingInfoText.trim()}
                    onClick={async () => {
                      setDraftingComm(true);
                      try {
                        const res = await apiClient.post<{ ok: boolean; item: { commId: string } }>(
                          '/sales/communications/draft',
                          {
                            orderNumber: selected.poNumber,
                            poNumber: selected.poNumber,
                            customer: selected.customerName,
                            recipient: selected.sender,
                            type: 'Missing Information Request',
                            missingInfoRequest: missingInfoText.trim(),
                            poDetails: {
                              emailId: selected.emailId,
                              customer: selected.customerName,
                              material: `${selected.materialCode} — ${selected.productDescription}`,
                              quantity: `${selected.quantity} ${selected.uom}`,
                              deliveryDate: selected.requestedDate,
                              unitPrice: `${selected.currency} ${selected.unitPrice}`,
                              paymentTerms: selected.paymentTerms || 'Not specified',
                              shipTo: selected.shipTo,
                            },
                          },
                        );
                        if (res?.item?.commId) {
                          sessionStorage.setItem('m360_selected_comm_id', res.item.commId);
                        }
                        setMissingInfoOpen(false);
                        setMissingInfoText('');
                        navigate('/app/sales/communications');
                      } catch (err: any) {
                        setBanner(`Failed to compose draft: ${err?.message || 'Unknown error'}`);
                      } finally {
                        setDraftingComm(false);
                      }
                    }}
                  >
                    {draftingComm ? 'Composing with AI...' : 'Compose Draft with AI'}
                  </Button>
                </div>
              </div>
            )}
          </Card>
        </div>
        </div>
      )}
    </div>
  );
};
