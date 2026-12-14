import React, { useMemo, useState } from 'react';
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
  | 'New'
  | 'Processing'
  | 'Extraction Completed'
  | 'Needs Review'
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
  extractionStatus: 'Pending' | 'Completed' | 'Failed';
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
    section: 'Needs Review',
    confidence: 0.68,
    missingFields: ['Payment Terms'],
    humanVerified: false,
  },
];

const SECTIONS: InboxSection[] = [
  'All Incoming POs',
  'New',
  'Processing',
  'Extraction Completed',
  'Needs Review',
  'Failed Processing',
];

export const IncomingPoInboxView: React.FC = () => {
  const { navigate } = useRouter();
  const [records, setRecords] = useState<PoRecord[]>(INITIAL_RECORDS);
  const [section, setSection] = useState<InboxSection>('All Incoming POs');
  const [selectedId, setSelectedId] = useState<string>(INITIAL_RECORDS[0].emailId);
  const [viewMode, setViewMode] = useState<'list' | 'detail'>('list');
  const [editing, setEditing] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);

  const filtered = useMemo(
    () => (section === 'All Incoming POs' ? records : records.filter((r) => r.section === section)),
    [records, section],
  );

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
                section: 'New',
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

      {/* B. PO Inbox Table */}
      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Email ID</th>
                <th className="py-2 pr-3">Sender</th>
                <th className="py-2 pr-3">Subject</th>
                <th className="py-2 pr-3">Attachment</th>
                <th className="py-2 pr-3">Received Date</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">PO Number</th>
                <th className="py-2 pr-3">Extraction Status</th>
                <th className="py-2 pr-3">Confidence</th>
                <th className="py-2">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {filtered.map((r) => (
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
                  <td className="py-2 pr-3 font-mono">{r.emailId}</td>
                  <td className="py-2 pr-3">{r.sender}</td>
                  <td className="py-2 pr-3 max-w-[200px] truncate">{r.subject}</td>
                  <td className="py-2 pr-3 font-mono">{r.attachment}</td>
                  <td className="py-2 pr-3">{r.receivedDate}</td>
                  <td className="py-2 pr-3">{r.customerName}</td>
                  <td className="py-2 pr-3 font-mono">{r.poNumber}</td>
                  <td className="py-2 pr-3">
                    <Badge
                      variant={
                        r.extractionStatus === 'Completed'
                          ? 'green'
                          : r.extractionStatus === 'Failed'
                            ? 'red'
                            : 'orange'
                      }
                    >
                      {r.extractionStatus}
                    </Badge>
                  </td>
                  <td className="py-2 pr-3">
                    <Badge variant={r.confidence >= 0.75 ? 'green' : 'orange'}>
                      {Math.round(r.confidence * 100)}%
                    </Badge>
                  </td>
                  <td className="py-2">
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
              ))}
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
                onClick={() =>
                  updateSelected(
                    { humanVerified: true, section: 'Extraction Completed' },
                    `Accepted extracted information for ${selected.poNumber}.`,
                  )
                }
              >
                <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
                Accept extracted information
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setEditing((v) => !v)}>
                <Edit3 className="w-3.5 h-3.5 mr-1" />
                {editing ? 'Done editing' : 'Edit extracted fields'}
              </Button>
              <Button
                size="sm"
                variant="primary"
                onClick={() => navigate('/app/sales/validation')}
              >
                Convert to Sales Order
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => navigate('/app/sales/communications')}
              >
                Request missing information
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() =>
                  updateSelected(
                    { extractionStatus: 'Completed', confidence: 0.93, section: 'Extraction Completed' },
                    `Re-ran Intake Agent extraction for ${selected.poNumber}.`,
                  )
                }
              >
                <RefreshCw className="w-3.5 h-3.5 mr-1" />
                Retry extraction
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  updateSelected(
                    { extractionStatus: 'Failed', section: 'Failed Processing' },
                    `Rejected invalid PO ${selected.poNumber}.`,
                  )
                }
              >
                Reject invalid PO
              </Button>
            </div>
          </Card>
        </div>
        </div>
      )}
    </div>
  );
};
