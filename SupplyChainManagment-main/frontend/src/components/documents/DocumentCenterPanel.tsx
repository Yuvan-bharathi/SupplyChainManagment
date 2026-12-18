import React, { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Download, Eye, FileText, Mail, RefreshCw, Send, Sparkles, XCircle } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { apiClient } from '@/services/api/client';
import { documentsApi, type DocumentRecordDto } from '@/services/api/supplyChainApi';

interface DocumentCenterPanelProps {
  docType: string;
  entityId: string;
  orderId?: string;
  title?: string;
  allowGenerate?: boolean;
  extraDocTypes?: Array<{ docType: string; label: string }>;
}

const statusVariant = (status: string): 'green' | 'blue' | 'orange' | 'red' | 'neutral' => {
  if (status === 'issued') return 'green';
  if (status === 'approved') return 'blue';
  if (status === 'rejected') return 'red';
  return 'orange';
};

export const DocumentCenterPanel: React.FC<DocumentCenterPanelProps> = ({
  docType,
  entityId,
  orderId,
  title = 'Document Preparation Agent',
  allowGenerate = true,
  extraDocTypes = [],
}) => {
  const { navigate } = useRouter();
  const [docs, setDocs] = useState<DocumentRecordDto[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [generatingType, setGeneratingType] = useState<string | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [previewTitle, setPreviewTitle] = useState<string>('');
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadDocs = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const params = entityId === '*' ? undefined : { entityId, orderId };
      const rows = await documentsApi.list(params);
      setDocs(rows);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Unable to load generated documents.');
    } finally {
      setLoading(false);
    }
  }, [entityId, orderId]);

  useEffect(() => {
    void loadDocs();
  }, [loadDocs]);

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  const handleGenerate = async (targetDocType: string) => {
    if (!entityId || entityId === '*') {
      setErrorMsg('Select a specific record before generating a document.');
      return;
    }
    setGeneratingType(targetDocType);
    setErrorMsg(null);
    setBanner(null);
    try {
      const created = await documentsApi.generate({
        docType: targetDocType,
        entityId,
        orderId,
      });
      setBanner(`Document ${created.documentId} (${created.title}) generated in ${created.status} state.`);
      await loadDocs();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to generate PDF document.');
    } finally {
      setGeneratingType(null);
    }
  };

  const handlePreview = async (doc: DocumentRecordDto) => {
    setBusyId(doc.documentId);
    setErrorMsg(null);
    try {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      const { blobUrl } = await documentsApi.fetchFileBlob(doc.documentId, false);
      setPreviewUrl(blobUrl);
      setPreviewTitle(`${doc.title} (${doc.documentNumber})`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Unable to preview PDF.');
    } finally {
      setBusyId(null);
    }
  };

  const handleDownload = async (doc: DocumentRecordDto) => {
    setBusyId(doc.documentId);
    setErrorMsg(null);
    try {
      const { blobUrl } = await documentsApi.fetchFileBlob(doc.documentId, true);
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = doc.fileName || `${doc.documentId}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(blobUrl), 2000);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Unable to download PDF.');
    } finally {
      setBusyId(null);
    }
  };

  const handleAction = async (doc: DocumentRecordDto, action: 'approve' | 'reject' | 'issue') => {
    setBusyId(doc.documentId);
    setErrorMsg(null);
    setBanner(null);
    try {
      if (action === 'approve') {
        await documentsApi.approve(doc.documentId, 'Approved via UI');
      } else if (action === 'reject') {
        await documentsApi.reject(doc.documentId, 'Rejected during review');
      } else {
        await documentsApi.issue(doc.documentId, 'Issued externally');
      }
      setBanner(`Document ${doc.documentId} updated to ${action === 'issue' ? 'issued' : action === 'approve' ? 'approved' : 'rejected'}.`);
      await loadDocs();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : `Unable to ${action} document.`);
    } finally {
      setBusyId(null);
    }
  };

  const handleSendMail = async (doc: DocumentRecordDto) => {
    setBusyId(doc.documentId);
    setErrorMsg(null);
    try {
      const res = await apiClient.post<{ ok: boolean; item?: { commId: string } }>('/sales/communications/draft', {
        orderNumber: orderId || doc.entityId,
        type: doc.title.toLowerCase().includes('confirmation') ? 'Delivery Promise Confirmation' : 'Order Acknowledgement',
        docTitle: doc.title,
        attachmentDocId: doc.documentId,
        attachmentFileName: `${doc.documentNumber || doc.documentId}.pdf`,
      });
      if (res?.item?.commId) {
        sessionStorage.setItem('m360_selected_comm_id', res.item.commId);
      }
      navigate('/app/sales/communications');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Unable to draft email for document.');
    } finally {
      setBusyId(null);
    }
  };

  const docButtons = [{ docType, label: `Generate ${docType.replace(/_/g, ' ').toUpperCase()}` }, ...extraDocTypes];

  return (
    <Card className="p-4 bg-white space-y-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <FileText className="w-4 h-4 text-purple-600" />
          <div>
            <h3 className="text-sm font-bold text-slate-900">{title}</h3>
            <p className="text-[11px] text-slate-500">
              Deterministic PDF generation, SHA-256 verification, and Draft → Approved → Issued review
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" onClick={() => void loadDocs()} disabled={loading}>
            <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
          {allowGenerate &&
            entityId !== '*' &&
            docButtons.map((btn) => (
              <Button
                key={btn.docType}
                size="sm"
                variant="primary"
                disabled={generatingType !== null}
                onClick={() => void handleGenerate(btn.docType)}
              >
                <Sparkles className="w-3.5 h-3.5 mr-1" />
                {generatingType === btn.docType ? 'Generating...' : btn.label}
              </Button>
            ))}
        </div>
      </div>

      {errorMsg && <div className="p-2.5 rounded border border-rose-200 bg-rose-50 text-rose-800">{errorMsg}</div>}
      {banner && <div className="p-2.5 rounded border border-emerald-200 bg-emerald-50 text-emerald-800">{banner}</div>}

      {docs.length === 0 ? (
        <div className="py-5 text-center text-slate-400 border border-dashed border-slate-200 rounded-lg">
          {loading ? 'Loading documents...' : 'No generated documents yet. Click Generate to create a draft PDF.'}
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500">
                <th className="py-2 pr-3">Doc ID</th>
                <th className="py-2 pr-3">Type / Number</th>
                <th className="py-2 pr-3">Entity</th>
                <th className="py-2 pr-3">SHA-256</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {docs.map((doc) => (
                <tr key={doc.documentId} className="border-b border-slate-100">
                  <td className="py-2 pr-3 font-mono font-semibold text-purple-700">{doc.documentId}</td>
                  <td className="py-2 pr-3">
                    <div className="font-semibold text-slate-900">{doc.title}</div>
                    <div className="text-[11px] text-slate-500">{doc.documentNumber}</div>
                  </td>
                  <td className="py-2 pr-3 font-mono text-slate-700">{doc.entityId}</td>
                  <td className="py-2 pr-3 font-mono text-[11px] text-slate-500">{doc.sha256.slice(0, 12)}…</td>
                  <td className="py-2 pr-3">
                    <Badge variant={statusVariant(doc.status)}>{doc.status.toUpperCase()}</Badge>
                  </td>
                  <td className="py-2 text-right">
                    <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
                      <Button size="sm" variant="secondary" disabled={busyId === doc.documentId} onClick={() => void handlePreview(doc)}>
                        <Eye className="w-3 h-3 mr-1" />
                        Preview
                      </Button>
                      <Button size="sm" variant="secondary" disabled={busyId === doc.documentId} onClick={() => void handleDownload(doc)}>
                        <Download className="w-3 h-3 mr-1" />
                        PDF
                      </Button>
                      <Button size="sm" variant="secondary" disabled={busyId === doc.documentId} onClick={() => void handleSendMail(doc)}>
                        <Mail className="w-3 h-3 mr-1" />
                        Send Mail
                      </Button>
                      {doc.status === 'draft' && (
                        <>
                          <Button size="sm" variant="primary" disabled={busyId === doc.documentId} onClick={() => void handleAction(doc, 'approve')}>
                            <CheckCircle2 className="w-3 h-3 mr-1" />
                            Approve
                          </Button>
                          <Button size="sm" variant="danger" disabled={busyId === doc.documentId} onClick={() => void handleAction(doc, 'reject')}>
                            <XCircle className="w-3 h-3 mr-1" />
                            Reject
                          </Button>
                        </>
                      )}
                      {(doc.status === 'draft' || doc.status === 'approved') && (
                        <Button size="sm" variant="secondary" disabled={busyId === doc.documentId} onClick={() => void handleAction(doc, 'issue')}>
                          <Send className="w-3 h-3 mr-1" />
                          Issue
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {previewUrl && (
        <div className="fixed inset-0 z-50 bg-slate-900/60 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-2xl w-full max-w-4xl h-[85vh] flex flex-col overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between">
              <span className="font-bold text-slate-900">{previewTitle}</span>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  URL.revokeObjectURL(previewUrl);
                  setPreviewUrl(null);
                }}
              >
                Close Preview
              </Button>
            </div>
            <iframe title={previewTitle} src={previewUrl} className="w-full flex-1 border-0" />
          </div>
        </div>
      )}
    </Card>
  );
};
