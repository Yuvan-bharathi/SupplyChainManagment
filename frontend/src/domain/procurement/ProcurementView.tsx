import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { procurementApi } from '@/services/api/supplyChainApi';
import type { RfqDto } from '@/services/api/types';
import { mockRepository } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  FileSpreadsheet,
  Award,
  BadgeCheck,
  ShieldCheck,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
} from 'lucide-react';

export const ProcurementView: React.FC = () => {
  const { currentUser, currentPlant } = useAuth();
  const [rfqs, setRfqs] = useState<RfqDto[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalRfqs, setTotalRfqs] = useState(0);
  const [awardedIds, setAwardedIds] = useState<Record<string, boolean>>({});
  const [loadingId, setLoadingId] = useState<string | null>(null);

  useEffect(() => {
    setPage(1);
  }, [currentPlant]);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoadingList(true);
      try {
        const res = await procurementApi.listRfqs({ plantId: currentPlant, page, limit: 6 });
        if (active) {
          setRfqs(res.items);
          setTotalPages(res.pagination.totalPages);
          setTotalRfqs(res.pagination.total);
        }
      } catch {
        const fallback = await mockRepository.getRfqs();
        if (!active) return;
        setRfqs(
          fallback.map((r) => ({
            ...r,
            proposalId: 'PRP-001',
            plantId: currentPlant,
            quotes: r.quotes.map((q) => ({
              ...q,
              supplierCountry: 'IN',
              freightInr: 15,
            })),
            awardDecision: null,
            linkedPoId: null,
          }))
        );
        setTotalPages(1);
        setTotalRfqs(fallback.length);
      } finally {
        if (active) setLoadingList(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, page]);

  const handleBuyerAwardApproval = async (rfqId: string) => {
    setLoadingId(rfqId);
    try {
      await new Promise((r) => setTimeout(r, 200));
      setAwardedIds((prev) => ({ ...prev, [rfqId]: true }));
    } finally {
      setLoadingId(null);
    }
  };

  const isBuyer =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('supplier.award.approve') ||
    currentUser.role === 'Buyer / Procurement User' ||
    currentUser.role === 'Supply Chain Manager';

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Agentic Procurement & RFQ Management</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {totalRfqs.toLocaleString()} RFQ packages, multi-vendor quote comparison, landed cost evaluation and Buyer award governance
          </p>
        </div>
        <Badge variant="purple" dot>
          Specialist Agent: AGT-11 Active
        </Badge>
      </div>

      {loadingList ? (
        <div className="h-64 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      ) : (
        rfqs.map((rfq) => (
          <Card key={rfq.id} depth={2} className="flex flex-col gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-3">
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
                    {rfq.linkedPoId && (
                      <Badge variant="green" size="sm">
                        PO: {rfq.linkedPoId}
                      </Badge>
                    )}
                  </div>
                  <p className="text-xs text-[var(--text-muted)] mt-0.5">
                    Target: {rfq.targetQuantity.toLocaleString()} PCS &bull; Required by {rfq.requiredDate} &bull; Plant {rfq.plantId}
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
                        q.isRecommended ? 'bg-[var(--brand-purple-soft)]/50 font-medium' : ''
                      }`}
                    >
                      <td className="px-4 py-3 font-semibold text-[var(--text-primary)] flex items-center gap-2">
                        <span>{q.supplierName}</span>
                        {q.isRecommended && (
                          <Badge variant="purple" size="sm" dot>
                            Top Score
                          </Badge>
                        )}
                      </td>
                      <td className="px-4 py-3 font-mono">₹{q.unitPriceInr.toLocaleString()}</td>
                      <td className="px-4 py-3 font-mono font-bold text-[var(--brand-purple)]">
                        ₹{q.landedCostInr.toLocaleString()}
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
                            <BadgeCheck className="w-4 h-4 text-[var(--brand-purple)]" /> AGT-11 Winner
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
            <div className="p-4 rounded-xl border border-[var(--border-line)] bg-[var(--surface)] flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="w-9 h-9 rounded-full bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] flex items-center justify-center shrink-0">
                  <Award className="w-5 h-5" />
                </div>
                <div className="flex flex-col">
                  <span className="font-bold text-xs text-[var(--text-primary)]">
                    Mandatory Human Buyer Approval Gate (Decision Baseline v1.2.1)
                  </span>
                  <span className="text-xs text-[var(--text-secondary)]">
                    {rfq.awardDecision
                      ? `Decided by ${rfq.awardDecision.decidedBy}: ${rfq.awardDecision.reason}`
                      : 'All PO awards require human Buyer approval before issuance to ERP.'}
                  </span>
                </div>
              </div>

              {rfq.awardDecision || awardedIds[rfq.id] ? (
                <div className="flex items-center gap-2 text-emerald-700 font-bold text-xs">
                  <CheckCircle2 className="w-4 h-4" /> Award Approved & Linked to ERP PO
                </div>
              ) : (
                <Button
                  variant="primary"
                  size="sm"
                  loading={loadingId === rfq.id}
                  disabled={!isBuyer}
                  icon={<ShieldCheck className="w-4 h-4" />}
                  onClick={() => handleBuyerAwardApproval(rfq.id)}
                >
                  Approve Supplier Award & Draft PO
                </Button>
              )}
            </div>
          </Card>
        ))
      )}

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-xs text-[var(--text-secondary)]">
          <span>
            Page {page} of {totalPages} ({totalRfqs.toLocaleString()} total RFQs)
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
