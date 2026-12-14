import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useAuth } from '@/core/auth/AuthContext';
import { poIntakeApi } from '@/services/api/supplyChainApi';
import { agentLiveApi, newIdempotencyKey, type IntakeEmail } from '@/services/api/agentLiveApi';
import {
  Mail,
  Upload,
  Play,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  FileText,
  UserCheck,
  PackageSearch,
} from 'lucide-react';

type IntakeTab = 'documents' | 'emails' | 'review';

export const MailIntakeView: React.FC<{ onNavigate?: (route: string) => void }> = ({ onNavigate }) => {
  const { currentPlant, currentUser } = useAuth();
  const [tab, setTab] = useState<IntakeTab>('documents');
  const [documents, setDocuments] = useState<any[]>([]);
  const [emails, setEmails] = useState<IntakeEmail[]>([]);
  const [reviewItems, setReviewItems] = useState<any[]>([]);
  const [unmappedProducts, setUnmappedProducts] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [bannerMsg, setBannerMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Upload & correction state
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [extractionDetail, setExtractionDetail] = useState<any | null>(null);
  const [corrPoNo, setCorrPoNo] = useState('');
  const [corrCustomerId, setCorrCustomerId] = useState('');
  const [corrReqDate, setCorrReqDate] = useState('');
  const [mappingValues, setMappingValues] = useState<Record<string, string>>({});

  const canMutate =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('order.create') ||
    ['Supply Chain Manager', 'Order Manager', 'Order Commitment Approver'].includes(currentUser.role);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [docsRes, emailsRes, reviewRes, unmappedRes] = await Promise.allSettled([
        poIntakeApi.listDocuments(),
        agentLiveApi.intakeEmails({ limit: 30 }),
        agentLiveApi.reviewQueue(),
        agentLiveApi.unmappedProducts(),
      ]);
      if (docsRes.status === 'fulfilled') setDocuments(Array.isArray(docsRes.value) ? docsRes.value : []);
      if (emailsRes.status === 'fulfilled') setEmails(Array.isArray(emailsRes.value) ? emailsRes.value : []);
      if (reviewRes.status === 'fulfilled') setReviewItems(Array.isArray(reviewRes.value) ? reviewRes.value : []);
      if (unmappedRes.status === 'fulfilled') setUnmappedProducts(Array.isArray(unmappedRes.value) ? unmappedRes.value : []);
    } catch (err: any) {
      setErrorMsg(err?.message || 'Unable to load intake queues.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll, currentPlant]);

  const queuedCount = useMemo(
    () => documents.filter((d) => ['QUEUED', 'PROCESSING'].includes(String(d.status || '').toUpperCase())).length,
    [documents],
  );
  const reviewDocsCount = useMemo(
    () =>
      documents.filter((d) => ['NEEDS_INFORMATION', 'FAILED', 'ERROR'].includes(String(d.status || '').toUpperCase())).length +
      reviewItems.length +
      unmappedProducts.length,
    [documents, reviewItems, unmappedProducts],
  );

  const handleUploadPo = async () => {
    if (!selectedFile) return;
    setBusyAction('upload');
    setBannerMsg(null);
    setErrorMsg(null);
    try {
      const res = await poIntakeApi.uploadDocument(selectedFile, currentPlant);
      setSelectedFile(null);
      setBannerMsg(
        `Queued ${res?.filename || selectedFile.name} (${res?.documentId || 'PO'}) — sequential worker processes 1 PO at a time.`,
      );
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || 'Failed to upload PO document.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleProcessNext = async () => {
    setBusyAction('process-next');
    setBannerMsg(null);
    setErrorMsg(null);
    try {
      const res = await poIntakeApi.processOutboxNext();
      setBannerMsg(
        `Sequential outbox step complete: claimed ${res?.claimed ?? 0}, processed ${res?.processed ?? 0}, failed ${res?.failed ?? 0}.`,
      );
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || 'Failed to process next queued PO.');
    } finally {
      setBusyAction(null);
    }
  };

  const openDocumentExtraction = async (documentId: string) => {
    setBusyAction(`inspect-${documentId}`);
    setErrorMsg(null);
    try {
      const detail = await poIntakeApi.getExtraction(documentId);
      setSelectedDocId(documentId);
      setExtractionDetail(detail);
      const fields = detail?.extractedFields || {};
      setCorrPoNo(String(fields.customerPoNo || ''));
      setCorrCustomerId(String(fields.customerId || ''));
      setCorrReqDate(String(fields.requestedDate || ''));
    } catch (err: any) {
      setErrorMsg(err?.message || `Unable to load extraction for ${documentId}.`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveCorrections = async () => {
    if (!selectedDocId) return;
    setBusyAction('save-corrections');
    setErrorMsg(null);
    try {
      await poIntakeApi.submitCorrections(selectedDocId, {
        customerPoNo: corrPoNo || undefined,
        customerId: corrCustomerId || undefined,
        requestedDate: corrReqDate || undefined,
      });
      setBannerMsg(`Saved human corrections for ${selectedDocId}. Ready for order handoff.`);
      await openDocumentExtraction(selectedDocId);
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || 'Failed to save corrections.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleHandoff = async (documentId: string) => {
    setBusyAction(`handoff-${documentId}`);
    setErrorMsg(null);
    try {
      const res = await poIntakeApi.handoffToOrder(documentId);
      setBannerMsg(`PO ${documentId} handed off to Customer Order ${res?.orderId || res?.order?.id || ''}.`);
      setSelectedDocId(null);
      setExtractionDetail(null);
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || 'Order handoff failed. Check missing fields or corrections.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleReclassify = async (messageId: string, classification: string) => {
    setBusyAction(`reclassify-${messageId}`);
    setErrorMsg(null);
    try {
      await agentLiveApi.reclassifyEmail(messageId, classification, 'Reclassified from Mail Intake Queue');
      setBannerMsg(`Email ${messageId} reclassified as ${classification}.`);
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || 'Unable to reclassify email.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleApproveReviewOrder = async (orderId: string) => {
    setBusyAction(`approve-${orderId}`);
    setErrorMsg(null);
    try {
      await agentLiveApi.approveIntake(orderId, 'Approved from Mail Intake Human-in-the-Loop Queue', newIdempotencyKey());
      setBannerMsg(`Order ${orderId} approved and released to orchestrator.`);
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || `Unable to approve order ${orderId}.`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleMapProduct = async (item: any, idx: number) => {
    const key = String(item.queue_id || item.id || idx);
    const productId = (mappingValues[key] || '').trim();
    if (!productId) return;
    setBusyAction(`map-${key}`);
    setErrorMsg(null);
    try {
      await agentLiveApi.mapUnmappedProduct({
        queue_id: item.queue_id || item.id,
        raw_text: item.raw_text || item.product_text,
        product_id: productId,
        note: 'Mapped via Mail Intake HITL Queue',
      });
      setBannerMsg(`Mapped "${item.raw_text || item.product_text || key}" → ${productId}.`);
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || 'Unable to map product.');
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)] flex items-center gap-2">
            <Mail className="w-5 h-5 text-[var(--brand-purple)]" />
            Mail &amp; PO Intake Queue (Sequential + Human-in-the-Loop)
          </h1>
          <p className="text-xs text-[var(--text-secondary)] mt-1">
            Incoming PO emails and documents are processed strictly one at a time in FIFO order. Failed or low-confidence extractions pause for human review.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant={queuedCount > 0 ? 'purple' : 'neutral'} size="sm" dot>
            {queuedCount > 0 ? `Sequential Queue: ${queuedCount} pending (1 at a time)` : 'Sequential Queue: Idle'}
          </Badge>
          <Badge variant={reviewDocsCount > 0 ? 'orange' : 'green'} size="sm">
            Human Review: {reviewDocsCount}
          </Badge>
          <Button variant="outline" size="sm" icon={<RefreshCw className="w-3.5 h-3.5" />} onClick={() => void loadAll()} loading={loading}>
            Refresh
          </Button>
        </div>
      </div>

      {bannerMsg && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{bannerMsg}</span>
        </div>
      )}
      {errorMsg && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {canMutate && (
        <Card className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-xs font-semibold text-[var(--text-primary)]">Upload PO (PDF / XLSX / JSON):</label>
            <input
              type="file"
              accept=".pdf,.xlsx,.xls,.json,.txt"
              onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
              className="text-xs text-[var(--text-secondary)]"
            />
            <Button
              size="sm"
              variant="primary"
              disabled={!selectedFile}
              loading={busyAction === 'upload'}
              icon={<Upload className="w-3.5 h-3.5" />}
              onClick={() => void handleUploadPo()}
            >
              Enqueue PO
            </Button>
          </div>
          <Button
            size="sm"
            variant="secondary"
            loading={busyAction === 'process-next'}
            icon={<Play className="w-3.5 h-3.5" />}
            onClick={() => void handleProcessNext()}
          >
            Process Next Queued PO (1 at a time)
          </Button>
        </Card>
      )}

      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant={tab === 'documents' ? 'primary' : 'outline'} onClick={() => setTab('documents')} icon={<FileText className="w-3.5 h-3.5" />}>
          PO Outbox &amp; Extraction ({documents.length})
        </Button>
        <Button size="sm" variant={tab === 'emails' ? 'primary' : 'outline'} onClick={() => setTab('emails')} icon={<Mail className="w-3.5 h-3.5" />}>
          Incoming Mail Agent ({emails.length})
        </Button>
        <Button size="sm" variant={tab === 'review' ? 'primary' : 'outline'} onClick={() => setTab('review')} icon={<UserCheck className="w-3.5 h-3.5" />}>
          Human-in-the-Loop Review ({reviewItems.length + unmappedProducts.length})
        </Button>
      </div>

      {tab === 'documents' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <Card className="lg:col-span-2 overflow-x-auto">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="text-left text-[var(--text-secondary)] border-b border-[var(--border-line)]">
                  <th className="py-2 pr-3 font-semibold">Document</th>
                  <th className="py-2 pr-3 font-semibold">Plant</th>
                  <th className="py-2 pr-3 font-semibold">Status</th>
                  <th className="py-2 pr-3 font-semibold">Order</th>
                  <th className="py-2 font-semibold">Actions</th>
                </tr>
              </thead>
              <tbody>
                {documents.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-6 text-center text-[var(--text-muted)]">
                      No PO documents queued yet. Upload a PO file above to test sequential FIFO extraction.
                    </td>
                  </tr>
                ) : (
                  documents.map((doc) => {
                    const st = String(doc.status || '').toUpperCase();
                    const variant =
                      st === 'HANDED_OFF' || st === 'EXTRACTED'
                        ? 'green'
                        : st === 'NEEDS_INFORMATION' || st === 'FAILED'
                          ? 'orange'
                          : 'purple';
                    return (
                      <tr key={doc.documentId} className="border-b border-[var(--border-line)]">
                        <td className="py-2 pr-3">
                          <div className="font-mono font-semibold text-[var(--text-primary)]">{doc.documentId}</div>
                          <div className="text-[11px] text-[var(--text-muted)]">{doc.filename}</div>
                        </td>
                        <td className="py-2 pr-3 font-mono">{doc.plantId || currentPlant}</td>
                        <td className="py-2 pr-3">
                          <Badge variant={variant} size="sm">{st || 'QUEUED'}</Badge>
                        </td>
                        <td className="py-2 pr-3 font-mono">
                          {doc.handedOffOrderId ? (
                            <button
                              type="button"
                              className="text-[var(--brand-purple)] underline cursor-pointer"
                              onClick={() => onNavigate?.(`/app/orders/${doc.handedOffOrderId}`)}
                            >
                              {doc.handedOffOrderId}
                            </button>
                          ) : (
                            '-'
                          )}
                        </td>
                        <td className="py-2 flex flex-wrap gap-1.5">
                          <Button
                            size="sm"
                            variant="outline"
                            loading={busyAction === `inspect-${doc.documentId}`}
                            onClick={() => void openDocumentExtraction(doc.documentId)}
                          >
                            Review / Correct
                          </Button>
                          {canMutate && !doc.handedOffOrderId && ['EXTRACTED', 'CORRECTED'].includes(st) && (
                            <Button
                              size="sm"
                              variant="primary"
                              loading={busyAction === `handoff-${doc.documentId}`}
                              onClick={() => void handleHandoff(doc.documentId)}
                            >
                              Handoff Order
                            </Button>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </Card>

          <Card className="flex flex-col gap-3">
            <div className="text-xs font-bold text-[var(--text-primary)]">Human Correction Inspector</div>
            {!extractionDetail ? (
              <p className="text-xs text-[var(--text-muted)]">
                Select any PO document to inspect extracted fields, resolve missing/low-confidence values, and hand off to Customer Orders.
              </p>
            ) : (
              <>
                <div className="text-[11px] font-mono text-[var(--text-muted)]">{selectedDocId}</div>
                <label className="text-xs font-semibold text-[var(--text-secondary)]">
                  Customer PO No
                  <input
                    value={corrPoNo}
                    onChange={(e) => setCorrPoNo(e.target.value)}
                    disabled={!canMutate}
                    className="mt-1 w-full rounded border border-[var(--border-line)] px-2 py-1 text-xs bg-[var(--surface)]"
                  />
                </label>
                <label className="text-xs font-semibold text-[var(--text-secondary)]">
                  Customer ID
                  <input
                    value={corrCustomerId}
                    onChange={(e) => setCorrCustomerId(e.target.value)}
                    disabled={!canMutate}
                    className="mt-1 w-full rounded border border-[var(--border-line)] px-2 py-1 text-xs bg-[var(--surface)]"
                  />
                </label>
                <label className="text-xs font-semibold text-[var(--text-secondary)]">
                  Requested Delivery Date
                  <input
                    value={corrReqDate}
                    onChange={(e) => setCorrReqDate(e.target.value)}
                    disabled={!canMutate}
                    className="mt-1 w-full rounded border border-[var(--border-line)] px-2 py-1 text-xs bg-[var(--surface)]"
                  />
                </label>
                {canMutate && (
                  <div className="flex flex-wrap gap-2 pt-1">
                    <Button size="sm" variant="outline" loading={busyAction === 'save-corrections'} onClick={() => void handleSaveCorrections()}>
                      Save Corrections
                    </Button>
                    {selectedDocId && (
                      <Button size="sm" variant="primary" loading={busyAction === `handoff-${selectedDocId}`} onClick={() => void handleHandoff(selectedDocId)}>
                        Approve &amp; Create Order
                      </Button>
                    )}
                  </div>
                )}
              </>
            )}
          </Card>
        </div>
      )}

      {tab === 'emails' && (
        <Card className="overflow-x-auto">
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="text-left text-[var(--text-secondary)] border-b border-[var(--border-line)]">
                <th className="py-2 pr-3 font-semibold">Message ID</th>
                <th className="py-2 pr-3 font-semibold">Sender &amp; Subject</th>
                <th className="py-2 pr-3 font-semibold">Classification</th>
                <th className="py-2 pr-3 font-semibold">Order / Status</th>
                <th className="py-2 font-semibold">Human Triage</th>
              </tr>
            </thead>
            <tbody>
              {emails.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-6 text-center text-[var(--text-muted)]">
                    No incoming agent emails returned for this tenant.
                  </td>
                </tr>
              ) : (
                emails.map((em) => (
                  <tr key={em.message_id} className="border-b border-[var(--border-line)]">
                    <td className="py-2 pr-3 font-mono">{em.message_id}</td>
                    <td className="py-2 pr-3">
                      <div className="font-semibold text-[var(--text-primary)]">{em.subject || '(No Subject)'}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">{em.sender || '-'}</div>
                    </td>
                    <td className="py-2 pr-3">
                      <Badge variant="purple" size="sm">{em.classification || 'unclassified'}</Badge>
                    </td>
                    <td className="py-2 pr-3 font-mono">
                      {em.order_id ? `${em.order_id} (${em.order_status || 'unknown'})` : '-'}
                    </td>
                    <td className="py-2 flex flex-wrap gap-1.5">
                      {canMutate && (
                        <>
                          <Button size="sm" variant="outline" loading={busyAction === `reclassify-${em.message_id}`} onClick={() => void handleReclassify(em.message_id, 'purchase_order')}>
                            Mark PO
                          </Button>
                          <Button size="sm" variant="ghost" loading={busyAction === `reclassify-${em.message_id}`} onClick={() => void handleReclassify(em.message_id, 'non_order')}>
                            Ignore
                          </Button>
                        </>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </Card>
      )}

      {tab === 'review' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <Card className="flex flex-col gap-3">
            <div className="text-xs font-bold text-[var(--text-primary)] flex items-center gap-1.5">
              <UserCheck className="w-4 h-4 text-[var(--brand-orange)]" />
              Orders Waiting for Human Review ({reviewItems.length})
            </div>
            {reviewItems.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">No orders currently paused in the agent review queue.</p>
            ) : (
              reviewItems.map((item, idx) => {
                const oid = String(item.order_id || item.id || `item-${idx}`);
                return (
                  <div key={oid} className="rounded-lg border border-[var(--border-line)] p-3 flex items-center justify-between gap-2">
                    <div>
                      <div className="text-xs font-mono font-bold text-[var(--text-primary)]">{oid}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">{item.reason || item.summary || item.status || 'Needs review'}</div>
                    </div>
                    {canMutate && (
                      <Button size="sm" variant="primary" loading={busyAction === `approve-${oid}`} onClick={() => void handleApproveReviewOrder(oid)}>
                        Approve &amp; Resume
                      </Button>
                    )}
                  </div>
                );
              })
            )}
          </Card>

          <Card className="flex flex-col gap-3">
            <div className="text-xs font-bold text-[var(--text-primary)] flex items-center gap-1.5">
              <PackageSearch className="w-4 h-4 text-[var(--brand-purple)]" />
              Unmapped Products Queue ({unmappedProducts.length})
            </div>
            {unmappedProducts.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">All extracted product lines are mapped to canonical catalog SKUs.</p>
            ) : (
              unmappedProducts.map((item, idx) => {
                const key = String(item.queue_id || item.id || idx);
                return (
                  <div key={key} className="rounded-lg border border-[var(--border-line)] p-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-xs font-semibold text-[var(--text-primary)]">{item.raw_text || item.product_text || key}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">Order: {item.order_id || '-'}</div>
                    </div>
                    {canMutate && (
                      <div className="flex items-center gap-1.5">
                        <input
                          placeholder="e.g. PRD-001"
                          value={mappingValues[key] || ''}
                          onChange={(e) => setMappingValues((prev) => ({ ...prev, [key]: e.target.value }))}
                          className="rounded border border-[var(--border-line)] px-2 py-1 text-xs w-28"
                        />
                        <Button size="sm" variant="primary" loading={busyAction === `map-${key}`} onClick={() => void handleMapProduct(item, idx)}>
                          Map SKU
                        </Button>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </Card>
        </div>
      )}
    </div>
  );
};
