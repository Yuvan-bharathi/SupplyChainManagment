import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  RefreshCw,
  Plus,
  Send,
  XCircle,
  CheckCircle2,
  AlertTriangle,
  ArrowRight,
  Trash2,
  Sparkles,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { agentTriggersApi, procurementApi } from '@/services/api/supplyChainApi';
import type { PurchaseRequisitionDto } from '@/services/api/types';

export const PurchaseRequisitionsView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();
  const [items, setItems] = useState<PurchaseRequisitionDto[]>([]);
  const [proposals, setProposals] = useState<
    Array<{
      proposalId: string;
      materialId: string;
      materialCode: string;
      materialName: string;
      plantId: string;
      qtyNeeded: number;
      rationale: string;
      status: string;
      runId: string;
      createdAt: string;
    }>
  >([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>('ALL');
  const [search, setSearch] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  // Create Requisition state
  const [showCreate, setShowCreate] = useState(false);
  const [justification, setJustification] = useState('');
  const [requiredDate, setRequiredDate] = useState('2026-12-30');
  const [lines, setLines] = useState<Array<{ materialId: string; quantity: number }>>([
    { materialId: 'MAT-0001', quantity: 100 },
  ]);

  // Convert to RFQ modal/inline state
  const [convertingPr, setConvertingPr] = useState<PurchaseRequisitionDto | null>(null);
  const [rfqDeadline, setRfqDeadline] = useState('2026-12-30');
  const [supplierIdsText, setSupplierIdsText] = useState('SUP-0001,SUP-0002');

  const canMutate =
    currentUser.permissions.includes('system.all') || currentUser.permissions.includes('rfq.create');

  const loadRequisitions = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [res, propRes] = await Promise.all([
        procurementApi.listRequisitions({
          plantId: currentPlant,
          status: statusFilter === 'ALL' ? undefined : statusFilter,
          page: 1,
          limit: 50,
        }),
        procurementApi.listReplenishmentProposals({
          plantId: currentPlant,
          status: 'pending_approval',
        }).catch(() => []),
      ]);
      setItems(res.items || []);
      setProposals(Array.isArray(propRes) ? propRes : []);
    } catch (err) {
      setItems([]);
      setLoadError(classifyApiError(err, 'Unable to load purchase requisitions.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant, statusFilter]);

  useEffect(() => {
    void loadRequisitions();
  }, [loadRequisitions]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return items;
    return items.filter((pr) =>
      `${pr.id} ${pr.materialId} ${pr.materialName} ${pr.justification} ${pr.requester} ${pr.rfqId || ''}`
        .toLowerCase()
        .includes(q),
    );
  }, [items, search]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyId('create');
    setActionMsg(null);
    setActionError(null);
    try {
      const created = await procurementApi.createRequisition({
        plantId: currentPlant,
        justification: justification.trim(),
        requiredDate,
        lines: lines.map((l) => ({ materialId: l.materialId.trim(), quantity: Number(l.quantity) })),
      });
      setActionMsg(`Created Purchase Requisition ${created.id} (${created.totalQuantity} units across ${created.lines.length} line(s)).`);
      setShowCreate(false);
      setJustification('');
      setLines([{ materialId: 'MAT-0001', quantity: 100 }]);
      await loadRequisitions();
    } catch (err: any) {
      setActionError(err?.message || 'Unable to create purchase requisition.');
    } finally {
      setBusyId(null);
    }
  };

  const handleConvert = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!convertingPr) return;
    setBusyId(convertingPr.id);
    setActionMsg(null);
    setActionError(null);
    try {
      const supIds = supplierIdsText
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await procurementApi.convertRequisitionToRfq(convertingPr.id, {
        deadline: rfqDeadline || undefined,
        supplierIds: supIds.length > 0 ? supIds : undefined,
      });
      setActionMsg(`Converted ${res.requisition.id} into RFQ ${res.rfq.id}.`);
      setConvertingPr(null);
      await loadRequisitions();
    } catch (err: any) {
      setActionError(err?.message || `Unable to convert ${convertingPr.id} to RFQ.`);
    } finally {
      setBusyId(null);
    }
  };

  const handleCancelPr = async (prId: string) => {
    setBusyId(prId);
    setActionMsg(null);
    setActionError(null);
    try {
      await procurementApi.updateRequisition(prId, { status: 'cancelled' });
      setActionMsg(`Requisition ${prId} cancelled.`);
      await loadRequisitions();
    } catch (err: any) {
      setActionError(err?.message || `Unable to cancel ${prId}.`);
    } finally {
      setBusyId(null);
    }
  };

  const handleRunShortageScan = async () => {
    setBusyId('ai-shortage-scan');
    setActionMsg(null);
    setActionError(null);
    try {
      const res = await agentTriggersApi.triggerShortageScan({ plantId: currentPlant, limit: 10 });
      setActionMsg(
        `AI Shortage Scan (${res.scanId}) scanned ${res.scannedMaterialsCount} materials: ${res.shortagesDetected} shortage(s) detected, ${res.proposalsCreated} replenishment proposal(s) queued for human review.`,
      );
      await loadRequisitions();
    } catch (err: any) {
      setActionError(err?.message || 'Unable to run AI shortage scan.');
    } finally {
      setBusyId(null);
    }
  };

  const handleConvertProposalToPr = async (proposalId: string) => {
    setBusyId(proposalId);
    setActionMsg(null);
    setActionError(null);
    try {
      const res = await procurementApi.convertProposalToPr(proposalId, { requiredDate });
      setActionMsg(`Converted proposal ${proposalId} into Purchase Requisition ${res.requisition.id}.`);
      await loadRequisitions();
    } catch (err: any) {
      setActionError(err?.message || `Unable to convert proposal ${proposalId}.`);
    } finally {
      setBusyId(null);
    }
  };

  const statusBadgeVariant = (status: string): 'green' | 'purple' | 'orange' | 'red' | 'neutral' => {
    const u = status.toUpperCase();
    if (u === 'CONVERTED_TO_RFQ') return 'green';
    if (u === 'OPEN') return 'purple';
    if (u === 'DRAFT') return 'orange';
    if (u === 'CANCELLED') return 'red';
    return 'neutral';
  };

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Purchase Requisitions</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Create multi-line material requisitions and convert them into supplier RFQs for Plant {currentPlant}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search PR, material, RFQ..."
            className="h-8 px-3 rounded-lg border border-[var(--border-line)] text-xs bg-[var(--surface)]"
          />
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="h-8 px-2.5 rounded-lg border border-[var(--border-line)] text-xs bg-[var(--surface)]"
          >
            <option value="ALL">All Statuses</option>
            <option value="OPEN">OPEN</option>
            <option value="DRAFT">DRAFT</option>
            <option value="CONVERTED_TO_RFQ">CONVERTED_TO_RFQ</option>
            <option value="CANCELLED">CANCELLED</option>
          </select>
          <Button variant="outline" size="sm" icon={<RefreshCw className="w-3.5 h-3.5" />} onClick={() => void loadRequisitions()} loading={loading}>
            Refresh
          </Button>
          {canMutate && (
            <Button
              variant="secondary"
              size="sm"
              icon={<Sparkles className="w-3.5 h-3.5" />}
              onClick={() => void handleRunShortageScan()}
              loading={busyId === 'ai-shortage-scan'}
            >
              AI Shortage Scan
            </Button>
          )}
          {canMutate && (
            <Button variant="primary" size="sm" icon={<Plus className="w-3.5 h-3.5" />} onClick={() => setShowCreate((v) => !v)}>
              New Requisition
            </Button>
          )}
        </div>
      </div>

      {actionMsg && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionMsg}</span>
        </div>
      )}
      {actionError && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{actionError}</span>
        </div>
      )}

      {proposals.length > 0 && (
        <Card className="flex flex-col gap-3 border border-violet-200 bg-violet-50/30">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-violet-700" />
              <h2 className="text-sm font-bold text-slate-900">AI Replenishment Proposals (Pending Human Review)</h2>
            </div>
            <Badge variant="purple">{proposals.length} pending</Badge>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-violet-200 text-[11px] text-slate-500">
                  <th className="py-1.5 px-2">Proposal ID</th>
                  <th className="py-1.5 px-2">Material</th>
                  <th className="py-1.5 px-2">Qty Needed</th>
                  <th className="py-1.5 px-2">Rationale</th>
                  <th className="py-1.5 px-2">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-violet-100">
                {proposals.map((p) => (
                  <tr key={p.proposalId}>
                    <td className="py-2 px-2 font-mono font-semibold text-violet-700">{p.proposalId}</td>
                    <td className="py-2 px-2 font-medium">{p.materialCode} · {p.materialName}</td>
                    <td className="py-2 px-2 font-semibold">{p.qtyNeeded}</td>
                    <td className="py-2 px-2 text-slate-600">{p.rationale}</td>
                    <td className="py-2 px-2">
                      {canMutate && (
                        <Button
                          variant="primary"
                          size="sm"
                          loading={busyId === p.proposalId}
                          onClick={() => void handleConvertProposalToPr(p.proposalId)}
                        >
                          Convert to PR
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {showCreate && canMutate && (
        <Card className="flex flex-col gap-3 border-2 border-[var(--brand-purple)]/30">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Create Purchase Requisition (Plant {currentPlant})</h2>
          <form onSubmit={handleCreate} className="flex flex-col gap-3 text-xs">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <div className="md:col-span-2">
                <label className="font-semibold text-[var(--text-secondary)]">Business Justification</label>
                <input
                  required
                  value={justification}
                  onChange={(e) => setJustification(e.target.value)}
                  placeholder="e.g. BOM replenishment for Q4 customer orders"
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                />
              </div>
              <div>
                <label className="font-semibold text-[var(--text-secondary)]">Required-By Date</label>
                <input
                  required
                  type="date"
                  value={requiredDate}
                  onChange={(e) => setRequiredDate(e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                />
              </div>
            </div>

            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-[var(--text-secondary)]">Material Lines</span>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  icon={<Plus className="w-3 h-3" />}
                  onClick={() => setLines((prev) => [...prev, { materialId: 'MAT-0002', quantity: 50 }])}
                >
                  Add Line
                </Button>
              </div>
              {lines.map((line, idx) => (
                <div key={idx} className="grid grid-cols-1 sm:grid-cols-3 gap-2 items-center">
                  <input
                    required
                    value={line.materialId}
                    onChange={(e) =>
                      setLines((prev) => prev.map((l, i) => (i === idx ? { ...l, materialId: e.target.value } : l)))
                    }
                    placeholder="Material ID (e.g. MAT-0001)"
                    className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                  />
                  <input
                    required
                    type="number"
                    min={1}
                    value={line.quantity}
                    onChange={(e) =>
                      setLines((prev) => prev.map((l, i) => (i === idx ? { ...l, quantity: Number(e.target.value) } : l)))
                    }
                    className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                  />
                  {lines.length > 1 && (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      icon={<Trash2 className="w-3.5 h-3.5" />}
                      onClick={() => setLines((prev) => prev.filter((_, i) => i !== idx))}
                    >
                      Remove
                    </Button>
                  )}
                </div>
              ))}
            </div>

            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm" loading={busyId === 'create'}>
                Submit Requisition
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={() => setShowCreate(false)}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      )}

      {convertingPr && canMutate && (
        <Card className="flex flex-col gap-3 border-2 border-[var(--brand-blue)]/30">
          <h2 className="text-sm font-bold text-[var(--text-primary)]">
            Convert {convertingPr.id} to RFQ ({convertingPr.lines.length} material line(s), {convertingPr.totalQuantity} units)
          </h2>
          <form onSubmit={handleConvert} className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs items-end">
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Quote Deadline</label>
              <input
                required
                type="date"
                value={rfqDeadline}
                onChange={(e) => setRfqDeadline(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Invited Supplier IDs (comma-separated)</label>
              <input
                value={supplierIdsText}
                onChange={(e) => setSupplierIdsText(e.target.value)}
                placeholder="SUP-0001,SUP-0002"
                className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
              />
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm" loading={busyId === convertingPr.id} icon={<Send className="w-3.5 h-3.5" />}>
                Convert to RFQ
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={() => setConvertingPr(null)}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => void loadRequisitions()} />
      ) : loading ? (
        <GearLoader label="Loading purchase requisitions..." />
      ) : filtered.length === 0 ? (
        <Card className="p-8 text-center text-xs text-[var(--text-muted)]">
          No purchase requisitions found for Plant {currentPlant}. Create a new requisition above to begin the PR → RFQ → PO flow.
        </Card>
      ) : (
        <Card className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="bg-[var(--kg-bg-2)] border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                <th className="px-4 py-2.5">Requisition</th>
                <th className="px-4 py-2.5">Materials &amp; Quantities</th>
                <th className="px-4 py-2.5">Justification</th>
                <th className="px-4 py-2.5">Required Date</th>
                <th className="px-4 py-2.5">Status</th>
                <th className="px-4 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-line)]">
              {filtered.map((pr) => {
                const st = pr.status.toUpperCase();
                return (
                  <tr key={pr.id}>
                    <td className="px-4 py-3">
                      <div className="font-mono font-bold text-[var(--brand-purple)]">{pr.id}</div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {pr.requester} &bull; Plant {pr.plantId}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-semibold text-[var(--text-primary)]">
                        Total: {pr.totalQuantity.toLocaleString()} units ({pr.lines.length} line{pr.lines.length === 1 ? '' : 's'})
                      </div>
                      <div className="text-[11px] font-mono text-[var(--text-secondary)]">
                        {pr.lines.map((l) => `${l.materialId}: ${l.quantity}`).join(' | ')}
                      </div>
                    </td>
                    <td className="px-4 py-3 max-w-xs truncate">{pr.justification || '-'}</td>
                    <td className="px-4 py-3 font-mono">{pr.requiredDate || '-'}</td>
                    <td className="px-4 py-3">
                      <div className="flex flex-col gap-1 items-start">
                        <Badge variant={statusBadgeVariant(pr.status)} size="sm">
                          {st}
                        </Badge>
                        {pr.rfqId && (
                          <button
                            type="button"
                            onClick={() => navigate(`/app/procurement/rfqs/${encodeURIComponent(pr.rfqId!)}`)}
                            className="text-[11px] font-mono text-[var(--brand-purple)] underline inline-flex items-center gap-1 cursor-pointer"
                          >
                            {pr.rfqId} <ArrowRight className="w-3 h-3" />
                          </button>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="flex justify-end gap-1.5">
                        {canMutate && (st === 'OPEN' || st === 'DRAFT') && !pr.rfqId && (
                          <>
                            <Button
                              size="sm"
                              variant="primary"
                              onClick={() => {
                                setConvertingPr(pr);
                                setRfqDeadline(pr.requiredDate || '2026-12-30');
                              }}
                            >
                              Convert to RFQ
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              loading={busyId === pr.id}
                              icon={<XCircle className="w-3.5 h-3.5" />}
                              onClick={() => void handleCancelPr(pr.id)}
                            >
                              Cancel
                            </Button>
                          </>
                        )}
                        {pr.rfqId && (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => navigate(`/app/procurement/rfqs/${encodeURIComponent(pr.rfqId!)}`)}
                          >
                            Open RFQ
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
};
