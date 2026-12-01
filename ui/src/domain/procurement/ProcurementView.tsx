import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { mockRepository, type RfqRecord } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  FileSpreadsheet,
  Award,
  Sparkles,
  ShieldCheck,
  CheckCircle2,
} from 'lucide-react';

export const ProcurementView: React.FC = () => {
  const { currentUser } = useAuth();
  const [rfqs, setRfqs] = useState<RfqRecord[]>([]);
  const [awarded, setAwarded] = useState(false);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    mockRepository.getRfqs().then(setRfqs);
  }, []);

  const handleBuyerAwardApproval = async () => {
    setLoading(true);
    try {
      await mockRepository.decideApproval(
        'APP-101',
        'APPROVE',
        'Approved Amperex quote based on lowest landed cost and highest quality rating.',
        1
      );
      setAwarded(true);
    } finally {
      setLoading(false);
    }
  };

  const isBuyer =
    currentUser.role === 'Buyer / Procurement User' ||
    currentUser.role === 'Supply Chain Manager' ||
    currentUser.role === 'Platform Administrator';

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Agentic Procurement & RFQ Management</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Automated RFQ packages, multi-vendor quote comparison, landed cost evaluation and Buyer award approval
          </p>
        </div>
        <Badge variant="purple" dot>
          Specialist Agent: AGT-11 Active
        </Badge>
      </div>

      {rfqs.map((rfq) => (
        <Card key={rfq.id} depth={2} className="flex flex-col gap-5">
          <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
            <div className="flex items-center gap-3">
              <FileSpreadsheet className="w-5 h-5 text-[var(--brand-purple)]" />
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-bold text-[var(--text-primary)]">
                    {rfq.rfqNumber}: {rfq.materialName}
                  </h2>
                  <Badge variant="blue" size="sm">
                    {rfq.status}
                  </Badge>
                </div>
                <p className="text-xs text-[var(--text-muted)] mt-0.5">
                  Target: {rfq.targetQuantity.toLocaleString()} PCS • Required by {rfq.requiredDate}
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <span className="text-xs text-[var(--text-muted)]">
                {rfq.quotes.length} Verified Supplier Bids
              </span>
            </div>
          </div>

          {/* Multi-Vendor Comparison Matrix */}
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left border-collapse">
              <thead>
                <tr className="border-b border-[var(--border-line)] bg-[var(--kg-bg-2)] text-[var(--text-secondary)] uppercase text-[11px] font-semibold">
                  <th className="px-4 py-2.5">Supplier Name</th>
                  <th className="px-4 py-2.5">Unit Price</th>
                  <th className="px-4 py-2.5">Landed Cost</th>
                  <th className="px-4 py-2.5">Lead Time</th>
                  <th className="px-4 py-2.5">Quality Score</th>
                  <th className="px-4 py-2.5">ESG Score</th>
                  <th className="px-4 py-2.5 text-right">Recommendation</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-line)]">
                {rfq.quotes.map((q) => (
                  <tr
                    key={q.quoteId}
                    className={`hover:bg-[var(--muted-fill)]/50 transition-colors ${
                      q.isRecommended
                        ? 'bg-[var(--brand-purple-soft)]/40 font-medium'
                        : ''
                    }`}
                  >
                    <td className="px-4 py-3 font-semibold text-[var(--text-primary)] flex items-center gap-2">
                      {q.supplierName}
                      {q.isRecommended && (
                        <Badge variant="purple" size="sm" dot>
                          Top Score
                        </Badge>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono">₹{q.unitPriceInr}</td>
                    <td className="px-4 py-3 font-mono font-bold text-[var(--brand-purple)]">
                      ₹{q.landedCostInr}
                    </td>
                    <td className="px-4 py-3">{q.leadTimeDays} days</td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-1.5">
                        <div className="w-16 bg-[var(--muted-fill)] h-1.5 rounded-full overflow-hidden">
                          <div
                            className="bg-emerald-500 h-full"
                            style={{ width: `${q.qualityRating}%` }}
                          />
                        </div>
                        <span className="text-[11px]">{q.qualityRating}%</span>
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-1.5">
                        <div className="w-16 bg-[var(--muted-fill)] h-1.5 rounded-full overflow-hidden">
                          <div
                            className="bg-[var(--brand-blue)] h-full"
                            style={{ width: `${q.esgScore}%` }}
                          />
                        </div>
                        <span className="text-[11px]">{q.esgScore}%</span>
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right">
                      {q.isRecommended ? (
                        <span className="inline-flex items-center gap-1 text-[var(--brand-purple)] font-bold text-xs">
                          <Sparkles className="w-3.5 h-3.5" /> AGT-11 Winner
                        </span>
                      ) : (
                        <span className="text-[var(--text-muted)]">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Buyer Award Approval Gate */}
          <div className="p-4 rounded-xl border border-[var(--border-line)] bg-[var(--surface)] flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="w-9 h-9 rounded-full bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] flex items-center justify-center shrink-0">
                <Award className="w-5 h-5" />
              </div>
              <div className="flex flex-col">
                <span className="font-bold text-xs text-[var(--text-primary)]">
                  Mandatory Human Buyer Approval Gate (Decision Baseline v1.2.1)
                </span>
                <span className="text-xs text-[var(--text-secondary)]">
                  All PO awards require human Buyer approval before issuance to ERP. No agent self-issuance path exists.
                </span>
              </div>
            </div>

            {awarded ? (
              <div className="flex items-center gap-2 text-emerald-600 font-bold text-xs">
                <CheckCircle2 className="w-4 h-4" /> Award Approved & Transmitted to ERP
              </div>
            ) : (
              <Button
                variant="primary"
                size="sm"
                loading={loading}
                disabled={!isBuyer}
                icon={<ShieldCheck className="w-4 h-4" />}
                onClick={handleBuyerAwardApproval}
              >
                Approve Supplier Award & Draft PO
              </Button>
            )}
          </div>
        </Card>
      ))}
    </div>
  );
};
