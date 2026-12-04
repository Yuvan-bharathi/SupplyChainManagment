import React, { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, CheckCircle2 } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DecisionActionBar } from '@/components/decision/DecisionActionBar';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { approvalsApi } from '@/services/api/supplyChainApi';
import type { ApprovalEvidenceDto } from '@/services/api/types';
import { executeApprovalDecision } from '@/domain/criticalViewActions';
import { formatInr, formatMoney, formatNumber, formatStatus, NOT_AVAILABLE } from '@/domain/procurement/format';

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div className="flex flex-col">
    <span className="text-[11px] uppercase text-[var(--text-muted)] font-semibold">{label}</span>
    <span className="text-xs text-[var(--text-primary)]">{children}</span>
  </div>
);

const Recommendation: React.FC<{ data: NonNullable<ApprovalEvidenceDto['recommendation']> }> = ({ data }) => {
  const { navigate } = useRouter();
  const need = data.requirement;
  const run = data.agentRun;

  return (
    <>
      <Card depth={2} className="flex flex-col gap-3">
        <h2 className="text-sm font-bold">Why {data.recommendedSupplierName ?? data.recommendedQuoteId} was recommended</h2>
        <p className="text-sm text-[var(--text-primary)]">{data.reason ?? 'No reason was recorded.'}</p>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <Field label="Recommended by">
            {data.recommendedBy ?? NOT_AVAILABLE} {data.recommendedAt?.slice(0, 16) ?? ''}
          </Field>
          <Field label="Decided by">
            {data.decidedBy ?? NOT_AVAILABLE} {data.decidedAt?.slice(0, 16) ?? ''}
          </Field>
          <Field label="Source">
            <button
              type="button"
              className="font-semibold text-[var(--brand-purple)] hover:underline cursor-pointer"
              onClick={() => navigate(`/app/procurement/rfqs/${encodeURIComponent(data.rfqId)}`)}
            >
              {data.rfqId}
            </button>{' '}
            • {data.awardId}
          </Field>
        </div>
        {need && (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-3 border-t border-[var(--border-line)]">
            <Field label="Material">
              {need.materialId} {need.materialName}
            </Field>
            <Field label="Quantity needed">
              {formatNumber(need.quantity)} {need.unitOfMeasure} (quotes due {need.deadline ?? NOT_AVAILABLE})
            </Field>
            <Field label="Why it was needed">{need.rationale ?? NOT_AVAILABLE}</Field>
          </div>
        )}
      </Card>

      <Card className="flex flex-col gap-3">
        <h2 className="text-sm font-bold">Evidence: quote comparison ({data.quotes.length})</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left border-collapse">
            <thead>
              <tr className="border-b border-[var(--border-line)] bg-[var(--kg-bg-2)] text-[11px] uppercase text-[var(--text-secondary)]">
                <th className="px-3 py-2">Supplier</th>
                <th className="px-3 py-2">Unit price</th>
                <th className="px-3 py-2">Landed cost</th>
                <th className="px-3 py-2">Above lowest</th>
                <th className="px-3 py-2">Lead time</th>
                <th className="px-3 py-2">Terms</th>
                <th className="px-3 py-2">Latest scorecard</th>
                <th className="px-3 py-2">Latest risk review</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-line)]">
              {data.quotes.map((q) => (
                <tr key={q.quoteId} className={q.quoteId === data.recommendedQuoteId ? 'bg-[var(--brand-purple-soft)]/50' : ''}>
                  <td className="px-3 py-2 font-semibold">
                    {q.supplierName}{' '}
                    {q.quoteId === data.recommendedQuoteId && <Badge variant="purple" size="sm">Recommended</Badge>}
                  </td>
                  <td className="px-3 py-2 font-mono">{formatMoney(q.unitPrice, q.currencyCode)}</td>
                  <td className="px-3 py-2 font-mono">{formatInr(q.landedCostInr)}</td>
                  <td className="px-3 py-2">
                    {q.isLowestCost ? 'Lowest' : q.aboveLowestPct === null ? NOT_AVAILABLE : `+${q.aboveLowestPct}%`}
                  </td>
                  <td className="px-3 py-2">
                    {q.leadTimeDays === null ? NOT_AVAILABLE : `${q.leadTimeDays} days`}
                    {q.isFastest ? ' (fastest)' : ''}
                  </td>
                  <td className="px-3 py-2">{q.paymentTerms ?? NOT_AVAILABLE}</td>
                  <td className="px-3 py-2">
                    {q.scorecard
                      ? `${q.scorecard.period}: on time ${formatNumber(q.scorecard.onTimePct)}%, rejects ${formatNumber(q.scorecard.rejectRate)}%`
                      : NOT_AVAILABLE}
                  </td>
                  <td className="px-3 py-2">
                    {q.riskAssessment ? `${q.riskAssessment.level}: ${q.riskAssessment.reason}` : NOT_AVAILABLE}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-[11px] text-[var(--text-muted)]">
          Scorecards and risk reviews are the latest on record, which may be newer than the recommendation.
        </p>
        {data.invitedSuppliers.length > 0 && (
          <p className="text-xs text-[var(--text-secondary)]">
            Invited:{' '}
            {data.invitedSuppliers
              .map((s) => `${s.supplierName} (${s.responseStatus?.replace(/_/g, ' ') ?? 'unknown'})`)
              .join(', ')}
          </p>
        )}
      </Card>

      <Card className="flex flex-col gap-2">
        <h2 className="text-sm font-bold">Evidence: agent run</h2>
        {run ? (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
              <Field label="Task">{run.taskId}</Field>
              <Field label="Status">{formatStatus(run.status)}</Field>
              <Field label="Confidence">{formatNumber(run.confidence)}</Field>
              <Field label="Figures checked">
                {run.numbersChecked === null
                  ? NOT_AVAILABLE
                  : `${run.numbersChecked} checked, ${run.ungroundedCount ?? 0} ungrounded`}
              </Field>
            </div>
            {run.summary && <p className="text-xs text-[var(--text-secondary)]">{run.summary}</p>}
          </>
        ) : (
          <p className="text-xs text-[var(--text-muted)]">No agent run is recorded for this recommendation.</p>
        )}
      </Card>
    </>
  );
};

export const ApprovalEvidenceView: React.FC<{ approvalId: string }> = ({ approvalId }) => {
  const { currentUser } = useAuth();
  const { navigate } = useRouter();
  const [data, setData] = useState<ApprovalEvidenceDto | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setData(await approvalsApi.getEvidence(approvalId));
    } catch (err) {
      setData(null);
      setLoadError(classifyApiError(err, 'Unable to load the approval.'));
    }
  }, [approvalId]);

  useEffect(() => {
    load();
  }, [load, currentUser.id]);

  const approval = data?.approval;
  const canDecide =
    currentUser.permissions.includes('system.all') || currentUser.permissions.includes('approval.decide');

  return (
    <div className="flex flex-col gap-4">
      <div>
        <Button variant="ghost" size="sm" icon={<ArrowLeft className="w-3.5 h-3.5" />} onClick={() => navigate('/app/approvals')}>
          All approvals
        </Button>
      </div>

      {feedback && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}
      {actionError && <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs">{actionError}</div>}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={load} />
      ) : !data || !approval ? (
        <div className="h-64 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      ) : (
        <>
          <Card className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-lg font-bold text-[var(--text-primary)]">
                {approval.approvalId}: {formatStatus(approval.subjectType)} {approval.subjectReference}
              </h1>
              <Badge variant={approval.status === 'approved' ? 'green' : approval.status === 'rejected' ? 'red' : 'blue'} size="sm">
                {formatStatus(approval.status)}
              </Badge>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
              <Field label="Level">{approval.approvalLevel}</Field>
              <Field label="Amount">{formatInr(approval.amountInr)}</Field>
              <Field label="Assigned to">{approval.assignedTo ?? NOT_AVAILABLE}</Field>
              <Field label="Due">{approval.dueAt?.slice(0, 16) ?? NOT_AVAILABLE}</Field>
            </div>
            {approval.decisionReason && (
              <p className="text-xs text-[var(--text-secondary)]">
                <strong>Decision notes:</strong> {approval.decisionReason}
              </p>
            )}
            {approval.steps.map((step, i) => (
              <p key={i} className="text-xs text-[var(--text-secondary)] border-t border-[var(--border-line)] pt-1.5">
                Step {step.sequence ?? i + 1} ({step.approvalLevel}, {step.approverRole.replace(/_/g, ' ')}):{' '}
                {step.approver ?? NOT_AVAILABLE}, {step.status.replace(/_/g, ' ')} {step.decidedAt?.slice(0, 16) ?? ''}
              </p>
            ))}
            {approval.status === 'pending' && canDecide && (
              <DecisionActionBar
                approvalId={approval.approvalId}
                expectedVersion={approval.version}
                onDecision={async (decision, reason) => {
                  setActionError(null);
                  const res = await executeApprovalDecision({
                    approvalId: approval.approvalId,
                    expectedVersion: approval.version,
                    decision,
                    reason,
                  });
                  if (res.ok) {
                    setFeedback(res.feedback);
                    await load();
                  } else {
                    setActionError(res.error);
                  }
                }}
              />
            )}
          </Card>

          {data.recommendation ? (
            <Recommendation data={data.recommendation} />
          ) : (
            <Card className="text-xs text-[var(--text-muted)]">
              {data.restricted
                ? 'Your role cannot view the supplier quotes behind this approval.'
                : 'No supplier recommendation is linked to this approval.'}
            </Card>
          )}
        </>
      )}
    </div>
  );
};
