import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { DecisionActionBar } from '@/components/decision/DecisionActionBar';
import { mockRepository, type ApprovalRecord } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  CheckSquare,
  Clock,
  ShieldAlert,
  CheckCircle2,
  XCircle,
  HelpCircle,
} from 'lucide-react';

export const ApprovalsView: React.FC = () => {
  const { currentUser } = useAuth();
  const [approvals, setApprovals] = useState<ApprovalRecord[]>([]);
  const [filterRole, setFilterRole] = useState<string>('ALL');
  const [feedbackMessage, setFeedbackMessage] = useState<string | null>(null);

  const loadApprovals = async () => {
    const data = await mockRepository.getApprovals();
    setApprovals(data);
  };

  useEffect(() => {
    loadApprovals();
  }, []);

  const handleDecision = async (
    approvalId: string,
    expectedVersion: number,
    decision: 'APPROVE' | 'REJECT' | 'REQUEST_INFO',
    reason: string
  ) => {
    try {
      await mockRepository.decideApproval(approvalId, decision, reason, expectedVersion);
      setFeedbackMessage(`Successfully recorded decision: ${decision} for ${approvalId}`);
      await loadApprovals();
      setTimeout(() => setFeedbackMessage(null), 4000);
    } catch (err: any) {
      alert(err.message || 'Error recording decision');
    }
  };

  const filtered = approvals.filter((a) => {
    if (filterRole === 'MINE') return a.assignedRole === currentUser.role;
    return true;
  });

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Assigned Approvals & DoA Governance</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Personal actionable decision queue, multi-tier sequential DoA stages, SLA timers and audit evidence
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setFilterRole('MINE')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${
              filterRole === 'MINE'
                ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                : 'bg-[var(--surface)] text-[var(--text-secondary)] border-[var(--border-line)]'
            }`}
          >
            My Assigned ({approvals.filter((a) => a.assignedRole === currentUser.role).length})
          </button>
          <button
            onClick={() => setFilterRole('ALL')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${
              filterRole === 'ALL'
                ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                : 'bg-[var(--surface)] text-[var(--text-secondary)] border-[var(--border-line)]'
            }`}
          >
            Department Queue ({approvals.length})
          </button>
        </div>
      </div>

      {feedbackMessage && (
        <div className="p-3 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-500/30 text-emerald-800 dark:text-emerald-200 text-xs flex items-center gap-2 animate-in fade-in">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedbackMessage}</span>
        </div>
      )}

      {/* Approval List */}
      <div className="flex flex-col gap-4">
        {filtered.length === 0 ? (
          <Card className="p-8 text-center text-xs text-[var(--text-muted)]">
            No pending approval tasks in this queue.
          </Card>
        ) : (
          filtered.map((item) => (
            <Card key={item.id} depth={item.status === 'ACTIONABLE' ? 2 : 1} className="flex flex-col gap-4">
              <div className="flex items-start justify-between">
                <div className="flex items-start gap-3">
                  <div className="p-2 rounded-lg bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] mt-0.5">
                    <CheckSquare className="w-5 h-5" />
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-sm text-[var(--text-primary)]">
                        {item.title}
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
                      Ref: {item.subjectReference}
                    </p>
                  </div>
                </div>

                <div className="flex flex-col items-end gap-1">
                  <span className="text-[11px] text-[var(--text-muted)] flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5" /> Due: {item.dueAt.slice(0, 10)}
                  </span>
                  <span className="text-[10px] uppercase font-bold text-[var(--brand-purple)] bg-[var(--brand-purple-soft)] px-2 py-0.5 rounded">
                    Assigned: {item.assignedRole}
                  </span>
                </div>
              </div>

              {item.amountInr && (
                <div className="text-xs text-[var(--text-secondary)] font-medium">
                  Transaction Amount: <strong className="font-mono text-[var(--text-primary)]">₹{(item.amountInr / 100000).toFixed(2)} Lakh</strong>
                </div>
              )}

              {item.reason && (
                <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)] text-xs text-[var(--text-secondary)]">
                  <strong>Decision Notes:</strong> {item.reason}
                </div>
              )}

              {/* Actionable Decision Bar */}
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
    </div>
  );
};
