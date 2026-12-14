import React, { useState } from 'react';
import { CheckCircle2, ClipboardCheck, XCircle } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { INITIAL_PROPOSALS } from './plantHeadService';

export const FeasibilityReviewView: React.FC = () => {
  const [proposal, setProposal] = useState(INITIAL_PROPOSALS[0]);
  const [comment, setComment] = useState('');
  const [rejectReason, setRejectReason] = useState('');
  const [showReject, setShowReject] = useState(false);

  const isDecided = proposal.decision !== 'Pending';

  const handleApprove = () => {
    if (isDecided || !proposal.validationPassed) return;
    setProposal((p) => ({
      ...p,
      decision: 'Approved',
      approvedDate: p.proposedDate,
      decidedBy: 'Marcus Vance (Plant Head)',
      decidedAt: '2026-12-09 17:22',
      comments: comment || 'Approved consolidated delivery proposal.',
    }));
  };

  const handleReject = () => {
    if (isDecided || !rejectReason.trim()) return;
    setProposal((p) => ({
      ...p,
      decision: 'Rejected',
      decidedBy: 'Marcus Vance (Plant Head)',
      decidedAt: '2026-12-09 17:22',
      comments: rejectReason.trim(),
    }));
    setShowReject(false);
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <ClipboardCheck className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">
            Feasibility Review — {proposal.proposalId}
          </h1>
          <Badge
            variant={
              proposal.decision === 'Approved'
                ? 'green'
                : proposal.decision === 'Rejected'
                  ? 'red'
                  : 'orange'
            }
          >
            {proposal.decision}
          </Badge>
        </div>
      </div>

      {/* Header Summary */}
      <Card className="p-4 grid grid-cols-2 md:grid-cols-6 gap-3 text-xs">
        <div><div className="text-[var(--text-muted)]">Order / Customer</div><div className="font-semibold">{proposal.orderId} • {proposal.customer}</div></div>
        <div><div className="text-[var(--text-muted)]">Product &amp; Qty</div><div className="font-semibold">{proposal.product} ({proposal.quantity} {proposal.uom})</div></div>
        <div><div className="text-[var(--text-muted)]">Plant</div><div className="font-semibold">{proposal.plant}</div></div>
        <div><div className="text-[var(--text-muted)]">Requested Date</div><div className="font-semibold">{proposal.requestedDate}</div></div>
        <div><div className="text-[var(--text-muted)]">Proposed Date</div><div className="font-semibold text-purple-700">{proposal.proposedDate} (+{proposal.varianceDays}d)</div></div>
        <div><div className="text-[var(--text-muted)]">Confidence &amp; Risk</div><div className="font-semibold">{Math.round(proposal.confidence * 100)}% • {proposal.riskLevel}</div></div>
      </Card>

      {/* Sections A, B, C, D */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
        <Card className="p-4 space-y-1">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">A. Finished Goods Availability</h2>
          <div>Required: 600 PCS • FG Available: 250 PCS • Reserved: 250 PCS</div>
          <div>Available for Order: 250 PCS • Requiring Production: 350 PCS</div>
        </Card>
        <Card className="p-4 space-y-1">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">B. Material &amp; Procurement Readiness</h2>
          <div>Shortage: Alloy Steel Bar (120 KG) • Supplier: Bharat Forge</div>
          <div>Expected Arrival: 2026-12-18 • Material Readiness: 2026-12-18</div>
        </Card>
        <Card className="p-4 space-y-1">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">C. Production Feasibility</h2>
          <div>Plant: {proposal.plant} • Qty: 350 PCS • Work Center: CNC-02 (80% utilized)</div>
          <div>Start: 2026-12-19 • Completion: 2026-12-20 • Plan ID: PLN-4091</div>
        </Card>
        <Card className="p-4 space-y-1">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">D. Transportation Feasibility</h2>
          <div>Carrier: BlueDart Surface • P50: 1d, P80: 2d</div>
          <div>Dispatch: 2026-12-20 • Expected Delivery: 2026-12-21 • Risk: Low</div>
        </Card>
      </div>

      {/* E. Consolidated Date Proposal & Dependency Timeline */}
      <Card className="p-4 space-y-3 text-xs">
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">
          E. Consolidated Date Proposal &amp; Dependency Timeline
        </h2>
        <div className="flex flex-wrap items-center gap-2">
          {[
            'Material Ready (2026-12-18)',
            'Production (2026-12-20)',
            'Dispatch (2026-12-20)',
            'Transportation (1–2d)',
            `Expected Delivery (${proposal.proposedDate})`,
          ].map((stage, i) => (
            <React.Fragment key={stage}>
              <span className="px-2.5 py-1 rounded border border-[var(--border-subtle)] bg-slate-50 font-medium">
                {stage}
              </span>
              {i < 4 && <span className="text-[var(--text-muted)]">→</span>}
            </React.Fragment>
          ))}
        </div>
      </Card>

      {/* F. Decision Panel */}
      <Card className="p-4 space-y-3 text-xs">
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">F. Decision Panel</h2>
        {isDecided ? (
          <div className="p-3 rounded-lg border border-emerald-300 bg-emerald-50 text-emerald-900 space-y-1">
            <div><strong>Status:</strong> {proposal.decision}</div>
            {proposal.approvedDate && <div><strong>Approved Date:</strong> {proposal.approvedDate}</div>}
            <div><strong>Decided By:</strong> {proposal.decidedBy} at {proposal.decidedAt}</div>
            <div><strong>Comments:</strong> {proposal.comments}</div>
          </div>
        ) : (
          <div className="space-y-3">
            <input
              className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
              placeholder="Optional approval comment..."
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
            {showReject && (
              <input
                className="w-full px-3 py-2 rounded-lg border border-rose-300"
                placeholder="Required rejection reason..."
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
              />
            )}
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="primary" onClick={handleApprove}>
                <CheckCircle2 className="w-3.5 h-3.5 mr-1.5" />
                Approve Proposal
              </Button>
              {!showReject ? (
                <Button size="sm" variant="secondary" onClick={() => setShowReject(true)}>
                  <XCircle className="w-3.5 h-3.5 mr-1.5" />
                  Reject Proposal
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={!rejectReason.trim()}
                  onClick={handleReject}
                >
                  Confirm Rejection
                </Button>
              )}
            </div>
          </div>
        )}
      </Card>
    </div>
  );
};
