import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DecisionActionBar } from '@/components/decision/DecisionActionBar';
import { approvalsApi, delegationsApi } from '@/services/api/supplyChainApi';
import type { ApprovalDto, ApprovalDelegationDto } from '@/services/api/types';
import { mockRepository } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  CheckSquare,
  Clock,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
} from 'lucide-react';

export const ApprovalsView: React.FC<{ initialScope?: 'assigned' | 'department' | 'delegations' }> = ({
  initialScope = 'department',
}) => {
  const { currentUser, currentPlant } = useAuth();
  const [approvals, setApprovals] = useState<ApprovalDto[]>([]);
  const [delegations, setDelegations] = useState<ApprovalDelegationDto[]>([]);
  const [scope, setScope] = useState<'assigned' | 'department' | 'delegations'>(initialScope);
  const [delUser, setDelUser] = useState('USR-01');
  const [delFrom, setDelFrom] = useState('2026-12-01');
  const [delTo, setDelTo] = useState('2026-12-15');
  const [delReason, setDelReason] = useState('Planned PTO coverage');
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [feedbackMessage, setFeedbackMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const loadApprovals = async () => {
    setErrorMessage(null);
    try {
      if (scope === 'delegations') {
        const dels = await delegationsApi.list(currentPlant);
        setDelegations(dels);
        return;
      }
      const res = await approvalsApi.list(scope, { plantId: currentPlant, page, limit: 12 });
      setApprovals(res.items);
      setTotalPages(res.pagination.totalPages);
      setTotalCount(res.pagination.total);
    } catch {
      const fallback = await mockRepository.getApprovals();
      setApprovals(
        fallback.map((a) => ({
          id: a.id,
          taskId: 'TSK-01',
          subjectType: a.type,
          subjectReference: a.subjectReference,
          title: a.title,
          amountInr: a.amountInr || 0,
          approvalLevel: 'L1',
          status: a.status,
          assignedUserId: a.assignedUserId || 'USR-03',
          assignedUserName: a.assignedRole,
          assignedRole: a.assignedRole,
          reason: a.reason,
          requestedAt: '2026-11-30',
          responseAt: null,
          dueAt: a.dueAt,
          plantId: currentPlant,
          version: a.version,
        }))
      );
      setTotalPages(1);
      setTotalCount(fallback.length);
    }
  };

  useEffect(() => {
    setPage(1);
  }, [currentPlant, scope]);

  useEffect(() => {
    loadApprovals();
  }, [currentPlant, scope, page]);

  const handleDecision = async (
    approvalId: string,
    expectedVersion: number,
    decision: 'APPROVE' | 'REJECT' | 'REQUEST_INFO',
    reason: string
  ) => {
    setErrorMessage(null);
    try {
      await approvalsApi.decide(approvalId, { decision, reason, expectedVersion });
      setFeedbackMessage(`Successfully recorded decision: ${decision} for ${approvalId}`);
      await loadApprovals();
      setTimeout(() => setFeedbackMessage(null), 4000);
    } catch (err: any) {
      try {
        await mockRepository.decideApproval(approvalId, decision, reason, expectedVersion);
        setFeedbackMessage(`Recorded offline decision: ${decision} for ${approvalId}`);
        await loadApprovals();
      } catch (inner: any) {
        setErrorMessage(err?.message || inner?.message || 'Error recording decision');
      }
    }
  };

  const canAccessDept =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('approval.department.view') ||
    currentUser.role === 'Supply Chain Manager' ||
    currentUser.role === 'Level Approver (DoA)';

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Assigned Approvals & DoA Governance</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {totalCount.toLocaleString()} audited approval records in Plant {currentPlant}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setScope('assigned')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border cursor-pointer ${
              scope === 'assigned'
                ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                : 'bg-[var(--surface)] text-[var(--text-secondary)] border-[var(--border-line)]'
            }`}
          >
            My Assigned
          </button>
          <button
            type="button"
            disabled={!canAccessDept}
            onClick={() => setScope('department')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
              scope === 'department'
                ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                : 'bg-[var(--surface)] text-[var(--text-secondary)] border-[var(--border-line)]'
            }`}
          >
            Department Queue ({totalCount.toLocaleString()})
          </button>
          <button
            type="button"
            onClick={() => setScope('delegations')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border cursor-pointer ${
              scope === 'delegations'
                ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                : 'bg-[var(--surface)] text-[var(--text-secondary)] border-[var(--border-line)]'
            }`}
          >
            Delegations
          </button>
        </div>
      </div>

      {feedbackMessage && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedbackMessage}</span>
        </div>
      )}

      {errorMessage && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs">
          {errorMessage}
        </div>
      )}

      {/* Approval List / Delegations */}
      {scope === 'delegations' ? (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          {(currentUser.permissions.includes('system.all') || currentUser.permissions.includes('approval.delegate')) && (
            <Card className="flex flex-col gap-3">
              <h2 className="text-sm font-bold">Create Temporary Delegation</h2>
              <div className="flex flex-col gap-2 text-xs">
                <label className="font-semibold text-[var(--text-secondary)]">Delegate User ID</label>
                <input value={delUser} onChange={(e) => setDelUser(e.target.value)} className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
                <label className="font-semibold text-[var(--text-secondary)]">Valid From / To</label>
                <div className="grid grid-cols-2 gap-2">
                  <input type="date" value={delFrom} onChange={(e) => setDelFrom(e.target.value)} className="px-2 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
                  <input type="date" value={delTo} onChange={(e) => setDelTo(e.target.value)} className="px-2 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
                </div>
                <label className="font-semibold text-[var(--text-secondary)]">Reason</label>
                <input value={delReason} onChange={(e) => setDelReason(e.target.value)} className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
                <Button
                  variant="primary"
                  size="sm"
                  onClick={async () => {
                    try {
                      await delegationsApi.create({ delegateUserId: delUser, validFrom: delFrom, validTo: delTo, reason: delReason });
                      setFeedbackMessage(`Delegation to ${delUser} created.`);
                      await loadApprovals();
                    } catch (e: any) {
                      setErrorMessage(e?.message || 'Unable to create delegation.');
                    }
                  }}
                >
                  Save Delegation
                </Button>
              </div>
            </Card>
          )}
          <Card className="lg:col-span-2 flex flex-col gap-3">
            <h2 className="text-sm font-bold">Active & Historical Delegations ({delegations.length})</h2>
            {delegations.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">No delegations active in Plant {currentPlant}.</p>
            ) : (
              delegations.map((d) => (
                <div key={d.delegationId} className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] flex items-center justify-between text-xs">
                  <div>
                    <div className="font-bold text-[var(--brand-purple)]">{d.delegatorName} → {d.delegateName}</div>
                    <div className="text-[var(--text-secondary)]">{d.validFrom} to {d.validTo} • {d.reason}</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant={d.status === 'active' ? 'green' : 'neutral'} size="sm">{d.status}</Badge>
                    {d.status === 'active' && (
                      <Button variant="outline" size="sm" onClick={async () => { await delegationsApi.revoke(d.delegationId); await loadApprovals(); }}>
                        Revoke
                      </Button>
                    )}
                  </div>
                </div>
              ))
            )}
          </Card>
        </div>
      ) : (
      <div className="flex flex-col gap-4">
        {approvals.length === 0 ? (
          <Card className="p-8 text-center text-xs text-[var(--text-muted)]">
            No approval tasks in this queue.
          </Card>
        ) : (
          approvals.map((item) => (
            <Card key={item.id} depth={item.status === 'ACTIONABLE' ? 2 : 1} className="flex flex-col gap-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-start gap-3">
                  <div className="p-2 rounded-lg bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] mt-0.5">
                    <CheckSquare className="w-5 h-5" />
                  </div>
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-bold text-sm text-[var(--text-primary)]">
                        {item.id} — {item.title}
                      </span>
                      {item.status === 'APPROVED' ? (
                        <Badge variant="green" size="sm" dot>Approved</Badge>
                      ) : item.status === 'REJECTED' ? (
                        <Badge variant="red" size="sm" dot>Rejected</Badge>
                      ) : item.status === 'INFO_REQUESTED' ? (
                        <Badge variant="orange" size="sm" dot>Info Requested</Badge>
                      ) : (
                        <Badge variant="blue" size="sm" dot>Actionable</Badge>
                      )}
                    </div>
                    <p className="text-xs text-[var(--text-secondary)] mt-1 font-mono">
                      Ref: {item.subjectReference} &bull; Level: {item.approvalLevel}
                    </p>
                  </div>
                </div>

                <div className="flex flex-col items-end gap-1">
                  <span className="text-[11px] text-[var(--text-muted)] flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5" /> Due: {item.dueAt.slice(0, 10)}
                  </span>
                  <span className="text-[10px] uppercase font-bold text-[var(--brand-purple)] bg-[var(--brand-purple-soft)] px-2 py-0.5 rounded">
                    Assigned: {item.assignedUserName} ({item.assignedRole})
                  </span>
                </div>
              </div>

              {item.amountInr > 0 && (
                <div className="text-xs text-[var(--text-secondary)] font-medium">
                  Transaction Amount: <strong className="font-mono text-[var(--text-primary)]">₹{(item.amountInr / 100000).toFixed(2)} Lakh</strong>
                </div>
              )}

              {item.reason && (
                <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)] text-xs text-[var(--text-secondary)]">
                  <strong>Decision Notes:</strong> {item.reason}
                </div>
              )}

              {item.status === 'ACTIONABLE' && (
                <div className="pt-2 border-t border-[var(--border-line)]">
                  <DecisionActionBar
                    approvalId={item.id}
                    expectedVersion={item.version}
                    onDecision={(decision, reason) =>
                      handleDecision(item.id, item.version, decision, reason)
                    }
                  />
                </div>
              )}
            </Card>
          ))
        )}
      </div>
      )}

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
          <span>
            Page {page} of {totalPages} ({totalCount.toLocaleString()} approvals)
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
