import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { procurementApi } from '@/services/api/supplyChainApi';
import type { AwardListItemDto, RfqDto, SourcingMaterialDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { CheckCircle2, ChevronLeft, ChevronRight, Plus } from 'lucide-react';
import { RfqCard } from './RfqCard';
import { RfqHistory } from './RfqHistory';
import { formatMoney, formatNumber, formatStatus, NOT_AVAILABLE } from './format';

export const ProcurementView: React.FC<{
  initialTab?: 'rfqs' | 'purchase_orders' | 'awards';
  initialCreateRfq?: boolean;
}> = ({ initialTab = 'rfqs', initialCreateRfq = false }) => {
  const { currentUser, currentPlant } = useAuth();
  const { navigate } = useRouter();
  const [tab, setTab] = useState<'rfqs' | 'purchase_orders' | 'awards' | 'history'>(initialTab);
  const [rfqs, setRfqs] = useState<RfqDto[]>([]);
  const [pos, setPos] = useState<any[]>([]);
  const [awards, setAwards] = useState<AwardListItemDto[]>([]);
  const [materials, setMaterials] = useState<SourcingMaterialDto[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [total, setTotal] = useState(0);
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const [showNewRfq, setShowNewRfq] = useState(initialCreateRfq);
  const [newMatId, setNewMatId] = useState('');
  const [newQty, setNewQty] = useState('');
  const [newDeadline, setNewDeadline] = useState('');
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);

  useEffect(() => {
    setPage(1);
  }, [currentPlant, tab]);

  const loadData = async () => {
    // The history tab loads its own data.
    if (tab === 'history') return;
    setLoadingList(true);
    setLoadError(null);
    const query = { plantId: currentPlant, page };
    try {
      let pagination;
      if (tab === 'rfqs') {
        const res = await procurementApi.listRfqs({ ...query, limit: 6 });
        setRfqs(res.items);
        pagination = res.pagination;
      } else if (tab === 'awards') {
        const res = await procurementApi.listAwards({ ...query, limit: 15 });
        setAwards(res.items);
        pagination = res.pagination;
      } else {
        const res = await procurementApi.listPurchaseOrders({ ...query, limit: 15 });
        setPos(res.items);
        pagination = res.pagination;
      }
      setTotalPages(pagination.totalPages);
      setTotal(pagination.total);
    } catch (err) {
      setRfqs([]);
      setPos([]);
      setAwards([]);
      setTotalPages(1);
      setTotal(0);
      setLoadError(classifyApiError(err, 'Unable to load procurement data.'));
    } finally {
      setLoadingList(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [currentPlant, page, tab, currentUser.id]);

  useEffect(() => {
    if (!showNewRfq) return;
    procurementApi
      .listMaterials(currentPlant)
      .then(setMaterials)
      .catch((err) => setActionError(err?.message || 'Unable to load materials.'));
  }, [showNewRfq, currentPlant, currentUser.id]);

  const handleCreateRfq = async (e: React.FormEvent) => {
    e.preventDefault();
    setActionMsg(null);
    setActionError(null);
    try {
      const created = await procurementApi.createRfq({
        materialId: newMatId,
        quantity: Number(newQty),
        deadline: newDeadline,
        plantId: currentPlant,
      });
      setActionMsg(
        `Created ${created.rfqNumber} with ${created.invitedSupplierCount} approved suppliers listed. Quotes will appear when suppliers respond.`
      );
      setShowNewRfq(false);
      setNewMatId('');
      setNewQty('');
      setNewDeadline('');
      await loadData();
    } catch (err: any) {
      setActionError(err?.message || 'Unable to create RFQ.');
    }
  };

  const handleApprovePo = async (poId: string) => {
    setLoadingId(poId);
    setActionMsg(null);
    setActionError(null);
    try {
      await procurementApi.approvePurchaseOrder(poId);
      setActionMsg(`Purchase Order ${poId} approval recorded.`);
      await loadData();
    } catch (err: any) {
      setActionError(err?.message || 'Unable to approve PO.');
    } finally {
      setLoadingId(null);
    }
  };

  const isBuyer =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('supplier.award.approve') ||
    currentUser.role === 'Buyer / Procurement User' ||
    currentUser.role === 'Supply Chain Manager';

  const tabLabel = { rfqs: 'RFQ packages & quote comparison', awards: 'award decisions', purchase_orders: 'Draft & approved Purchase Orders', history: '' }[tab];

  const canCreateRfq =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('rfq.create');

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Agentic Procurement & RFQ Management</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {tab === 'history' ? 'Past RFQs and their outcomes' : `${total.toLocaleString()} ${tabLabel}`} in Plant {currentPlant}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant={tab === 'rfqs' ? 'primary' : 'outline'} size="sm" onClick={() => setTab('rfqs')}>
            RFQs
          </Button>
          <Button variant={tab === 'awards' ? 'primary' : 'outline'} size="sm" onClick={() => setTab('awards')}>
            Awards
          </Button>
          <Button variant={tab === 'purchase_orders' ? 'primary' : 'outline'} size="sm" onClick={() => setTab('purchase_orders')}>
            Purchase Orders
          </Button>
          <Button variant={tab === 'history' ? 'primary' : 'outline'} size="sm" onClick={() => setTab('history')}>
            History
          </Button>
          {canCreateRfq && tab === 'rfqs' && (
            <Button variant="primary" size="sm" icon={<Plus className="w-3.5 h-3.5" />} onClick={() => setShowNewRfq((v) => !v)}>
              New RFQ
            </Button>
          )}
        </div>
      </div>

      {actionMsg && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionMsg}</span>
        </div>
      )}

      {actionError && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs">{actionError}</div>
      )}

      {showNewRfq && tab === 'rfqs' && (
        <Card className="flex flex-col gap-3 border-2 border-[var(--brand-purple)]/30">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Create New RFQ Package</h2>
          <form onSubmit={handleCreateRfq} className="grid grid-cols-1 sm:grid-cols-4 gap-3 text-xs items-end">
            <label className="font-semibold text-[var(--text-secondary)]">
              Material
              <select
                required
                value={newMatId}
                onChange={(e) => setNewMatId(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              >
                <option value="">Select a material</option>
                {materials.map((m) => (
                  <option key={m.materialId} value={m.materialId} disabled={m.approvedSupplierCount === 0}>
                    {m.materialId} {m.name} ({m.approvedSupplierCount} approved suppliers)
                  </option>
                ))}
              </select>
            </label>
            <label className="font-semibold text-[var(--text-secondary)]">
              Target Qty
              <input required type="number" min={1} value={newQty} onChange={(e) => setNewQty(e.target.value)} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </label>
            <label className="font-semibold text-[var(--text-secondary)]">
              Quote Deadline
              <input required type="date" value={newDeadline} onChange={(e) => setNewDeadline(e.target.value)} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </label>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm">Create RFQ</Button>
              <Button type="button" variant="outline" size="sm" onClick={() => setShowNewRfq(false)}>Cancel</Button>
            </div>
          </form>
        </Card>
      )}

      {tab === 'history' ? (
        <RfqHistory />
      ) : loadError ? (
        <ApiErrorState error={loadError} onRetry={loadData} />
      ) : tab === 'purchase_orders' ? (
        <Card className="flex flex-col gap-3">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Purchase Orders ({pos.length})</h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="bg-[var(--kg-bg-2)] border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                  <th className="px-4 py-2.5">PO Number</th>
                  <th className="px-4 py-2.5">RFQ Ref</th>
                  <th className="px-4 py-2.5">Supplier</th>
                  <th className="px-4 py-2.5">Total Cost</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5 text-right">Buyer L1 Gate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-line)]">
                {pos.map((po) => (
                  <tr key={po.po_id}>
                    <td className="px-4 py-3 font-mono font-bold text-[var(--brand-purple)]">
                      <button type="button" className="hover:underline cursor-pointer" onClick={() => navigate(`/app/procurement/purchase-orders/${encodeURIComponent(po.po_id)}`)}>
                        {po.po_id}
                      </button>
                    </td>
                    <td className="px-4 py-3 font-mono">{po.rfq_id}</td>
                    <td className="px-4 py-3">{po.supplierName}</td>
                    <td className="px-4 py-3 font-mono font-semibold">{formatMoney(po.totalCost, po.currency_code)}</td>
                    <td className="px-4 py-3">
                      <Badge variant={po.status === 'pending_approval' ? 'orange' : 'green'} size="sm">
                        {String(po.status).toUpperCase()}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 text-right">
                      {po.status === 'pending_approval' || po.status === 'draft' ? (
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={!isBuyer}
                          loading={loadingId === po.po_id}
                          onClick={() => handleApprovePo(po.po_id)}
                        >
                          Approve PO
                        </Button>
                      ) : (
                        <span className="text-emerald-700 font-semibold">Authorized</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ) : loadingList ? (
        <div className="h-64 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      ) : tab === 'awards' ? (
        <Card className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="bg-[var(--kg-bg-2)] border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                <th className="px-4 py-2.5">Award</th>
                <th className="px-4 py-2.5">RFQ</th>
                <th className="px-4 py-2.5">Supplier</th>
                <th className="px-4 py-2.5">Quantity</th>
                <th className="px-4 py-2.5">Reason</th>
                <th className="px-4 py-2.5">Decided by</th>
                <th className="px-4 py-2.5">PO</th>
                <th className="px-4 py-2.5 text-right">Evidence</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-line)]">
              {awards.map((a) => (
                <tr key={a.awardId}>
                  <td className="px-4 py-3 font-mono">{a.awardId}</td>
                  <td className="px-4 py-3 font-mono">
                    <button type="button" className="hover:underline cursor-pointer" onClick={() => navigate(`/app/procurement/rfqs/${encodeURIComponent(a.rfqId)}`)}>
                      {a.rfqId}
                    </button>
                  </td>
                  <td className="px-4 py-3">{a.supplierName ?? NOT_AVAILABLE}</td>
                  <td className="px-4 py-3">{formatNumber(a.awardedQuantity)}</td>
                  <td className="px-4 py-3">{a.reason}</td>
                  <td className="px-4 py-3">{a.decidedBy ?? NOT_AVAILABLE}</td>
                  <td className="px-4 py-3 font-mono">
                    {a.poId ? (
                      <button type="button" className="hover:underline cursor-pointer" onClick={() => navigate(`/app/procurement/purchase-orders/${encodeURIComponent(a.poId!)}`)}>
                        {a.poId}
                      </button>
                    ) : (
                      <Badge variant="orange" size="sm">{formatStatus('no_po')}</Badge>
                    )}
                  </td>
                  <td className="px-4 py-3 text-right">
                    {a.recommendationApprovalId ? (
                      <Button variant="outline" size="sm" onClick={() => navigate(`/app/approvals/${encodeURIComponent(a.recommendationApprovalId!)}`)}>
                        View
                      </Button>
                    ) : (
                      NOT_AVAILABLE
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      ) : (
        rfqs.map((rfq) => (
          <RfqCard
            key={rfq.id}
            rfq={rfq}
            onChanged={async (message) => {
              setActionMsg(message);
              await loadData();
            }}
          />
        ))
      )}

      {tab !== 'history' && totalPages > 1 && (
        <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
          <span>
            Page {page} of {totalPages} ({total.toLocaleString()} total records)
          </span>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={page <= 1}
              icon={<ChevronLeft className="w-3.5 h-3.5" />}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              Prev
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={page >= totalPages}
              icon={<ChevronRight className="w-3.5 h-3.5" />}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              Next
            </Button>
          </div>
        </div>
      )}
    </div>
  );
};
