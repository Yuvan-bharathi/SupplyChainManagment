import React, { useState } from 'react';
import { CheckCircle2, XCircle, HelpCircle } from 'lucide-react';
import { Button } from '@/components/primitives/Button';

export interface DecisionActionBarProps {
  approvalId: string;
  expectedVersion: number;
  onDecision: (decision: 'APPROVE' | 'REJECT' | 'REQUEST_INFO', reason: string) => Promise<void>;
  loading?: boolean;
}

export const DecisionActionBar: React.FC<DecisionActionBarProps> = ({
  expectedVersion,
  onDecision,
  loading = false,
}) => {
  const [activeAction, setActiveAction] = useState<'APPROVE' | 'REJECT' | 'REQUEST_INFO' | null>(null);
  const [reason, setReason] = useState('');

  const handleConfirm = async () => {
    if (!activeAction) return;
    await onDecision(activeAction, reason);
    setActiveAction(null);
    setReason('');
  };

  return (
    <div className="rounded-xl border border-[var(--border-line)] bg-[var(--surface)] p-4 shadow-sm flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div>
          <span className="text-xs font-semibold text-[var(--text-primary)]">
            Human Decision Required (DoA Gate)
          </span>
          <span className="ml-2 text-[11px] text-[var(--text-muted)] font-mono">
            v{expectedVersion}
          </span>
        </div>
        {!activeAction && (
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              icon={<HelpCircle className="w-3.5 h-3.5 text-[var(--brand-orange)]" />}
              onClick={() => setActiveAction('REQUEST_INFO')}
            >
              Request Info
            </Button>
            <Button
              variant="danger"
              size="sm"
              icon={<XCircle className="w-3.5 h-3.5" />}
              onClick={() => setActiveAction('REJECT')}
            >
              Reject
            </Button>
            <Button
              variant="primary"
              size="sm"
              icon={<CheckCircle2 className="w-3.5 h-3.5" />}
              onClick={() => setActiveAction('APPROVE')}
            >
              Approve
            </Button>
          </div>
        )}
      </div>

      {activeAction && (
        <div className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-col gap-2.5 animate-in fade-in duration-200">
          <div className="flex items-center justify-between text-xs font-medium text-[var(--text-primary)]">
            <span>
              Confirm action: <strong className="uppercase">{activeAction}</strong>
            </span>
            <span className="text-[11px] text-[var(--text-muted)]">
              {activeAction === 'REJECT' || activeAction === 'REQUEST_INFO'
                ? 'Reason is required'
                : 'Reason is optional'}
            </span>
          </div>

          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder={
              activeAction === 'APPROVE'
                ? 'Optional approval comments or audit justification...'
                : 'Provide mandatory rationale for rejection or information request...'
            }
            className="w-full p-2.5 text-xs rounded-md border border-[var(--border-line)] bg-[var(--surface)] text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-[var(--brand-purple)]"
            rows={2}
          />

          <div className="flex items-center justify-end gap-2">
            <Button
              variant="ghost"
              size="sm"
              disabled={loading}
              onClick={() => {
                setActiveAction(null);
                setReason('');
              }}
            >
              Cancel
            </Button>
            <Button
              variant={activeAction === 'REJECT' ? 'danger' : 'primary'}
              size="sm"
              loading={loading}
              disabled={
                loading ||
                ((activeAction === 'REJECT' || activeAction === 'REQUEST_INFO') &&
                  !reason.trim())
              }
              onClick={handleConfirm}
            >
              Confirm {activeAction}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
};
