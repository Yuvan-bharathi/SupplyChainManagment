import React, { useCallback, useEffect, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { procurementApi } from '@/services/api/supplyChainApi';
import type { PurchaseOrderDetailDto } from '@/services/api/types';
import { formatInr, formatMoney, formatNumber, formatStatus, NOT_AVAILABLE } from './format';

export const PurchaseOrderDetailView: React.FC<{ poId: string }> = ({ poId }) => {
  const { currentUser } = useAuth();
  const { navigate } = useRouter();
  const [po, setPo] = useState<PurchaseOrderDetailDto | null>(null);
  const [error, setError] = useState<ClassifiedApiError | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setPo(await procurementApi.getPurchaseOrder(poId));
    } catch (err) {
      setPo(null);
      setError(classifyApiError(err, 'Unable to load the purchase order.'));
    }
  }, [poId]);

  useEffect(() => {
    load();
  }, [load, currentUser.id]);

  return (
    <div className="flex flex-col gap-4">
      <div>
        <Button
          variant="ghost"
          size="sm"
          icon={<ArrowLeft className="w-3.5 h-3.5" />}
          onClick={() => navigate('/app/procurement/purchase-orders')}
        >
          All purchase orders
        </Button>
      </div>
      {error ? (
        <ApiErrorState error={error} onRetry={load} />
      ) : !po ? (
        <div className="h-64 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      ) : (
        <>
          <Card className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-lg font-bold text-[var(--text-primary)]">{po.poId}</h1>
              <Badge variant={po.status === 'pending_approval' ? 'orange' : 'green'} size="sm">
                {formatStatus(po.status)}
              </Badge>
            </div>
            <p className="text-xs text-[var(--text-secondary)]">
              {po.supplierName} &bull; Plant {po.plantId} &bull; Budget {po.budgetId ?? NOT_AVAILABLE} &bull; Created{' '}
              {po.createdAt?.slice(0, 10) ?? NOT_AVAILABLE}
            </p>
            <p className="text-sm font-semibold">Total: {formatMoney(po.totalCost, po.currencyCode)}</p>
            {po.rfqId && (
              <button
                type="button"
                className="self-start text-xs font-semibold text-[var(--brand-purple)] hover:underline cursor-pointer"
                onClick={() => navigate(`/app/procurement/rfqs/${encodeURIComponent(po.rfqId!)}`)}
              >
                Source RFQ {po.rfqId}
              </button>
            )}
          </Card>

          <Card className="flex flex-col gap-2">
            <h2 className="text-sm font-bold">Lines ({po.lines.length})</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left border-collapse">
                <thead>
                  <tr className="border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                    <th className="px-3 py-2">Material</th>
                    <th className="px-3 py-2">Quantity</th>
                    <th className="px-3 py-2">Unit price</th>
                    <th className="px-3 py-2">Promised date</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {po.lines.map((line) => (
                    <tr key={line.poLineId}>
                      <td className="px-3 py-2">
                        <span className="font-mono">{line.materialId}</span> {line.materialName}
                      </td>
                      <td className="px-3 py-2">{formatNumber(line.quantity)}</td>
                      <td className="px-3 py-2 font-mono">{formatMoney(line.unitPrice, po.currencyCode)}</td>
                      <td className="px-3 py-2">{line.promisedDate ?? NOT_AVAILABLE}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card className="flex flex-col gap-2">
            <h2 className="text-sm font-bold">Approval</h2>
            {po.approval ? (
              <>
                <p className="text-xs text-[var(--text-secondary)]">
                  {po.approval.approvalId} &bull; {formatStatus(po.approval.status)} &bull; Level {po.approval.approvalLevel} &bull;{' '}
                  {formatInr(po.approval.amountInr)}
                </p>
                <button
                  type="button"
                  className="self-start text-xs font-semibold text-[var(--brand-purple)] hover:underline cursor-pointer"
                  onClick={() => navigate(`/app/approvals/${encodeURIComponent(po.approval!.approvalId)}`)}
                >
                  Open approval record
                </button>
              </>
            ) : (
              <p className="text-xs text-[var(--text-muted)]">No approval record.</p>
            )}
          </Card>
        </>
      )}
    </div>
  );
};
