import React, { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, CheckCircle2 } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { procurementApi } from '@/services/api/supplyChainApi';
import type { RfqDto } from '@/services/api/types';
import { RfqCard } from './RfqCard';
import { NOT_AVAILABLE } from './format';

export const RfqDetailView: React.FC<{ rfqId: string }> = ({ rfqId }) => {
  const { currentUser } = useAuth();
  const { navigate } = useRouter();
  const [rfq, setRfq] = useState<RfqDto | null>(null);
  const [error, setError] = useState<ClassifiedApiError | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setRfq(await procurementApi.getRfq(rfqId));
    } catch (err) {
      setRfq(null);
      setError(classifyApiError(err, 'Unable to load the RFQ.'));
    }
  }, [rfqId]);

  useEffect(() => {
    load();
  }, [load, currentUser.id]);

  return (
    <div className="flex flex-col gap-4">
      <div>
        <Button variant="ghost" size="sm" icon={<ArrowLeft className="w-3.5 h-3.5" />} onClick={() => navigate('/app/procurement/rfqs')}>
          All RFQs
        </Button>
      </div>
      {feedback && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}
      {error ? (
        <ApiErrorState error={error} onRetry={load} />
      ) : !rfq ? (
        <div className="h-64 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      ) : (
        <>
          <RfqCard
            rfq={rfq}
            onChanged={async (message) => {
              setFeedback(message);
              await load();
            }}
          />
          <Card className="flex flex-col gap-2">
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Invited suppliers ({rfq.invitedSuppliers.length})</h2>
            {rfq.invitedSuppliers.map((s) => (
              <div key={s.supplierId} className="flex flex-wrap justify-between gap-2 text-xs border-b border-[var(--border-line)] py-1.5">
                <span className="font-semibold">{s.supplierName}</span>
                <span className="text-[var(--text-secondary)]">
                  {s.responseStatus?.replace(/_/g, ' ') ?? NOT_AVAILABLE} &bull; sent {s.sentAt?.slice(0, 10) ?? 'not yet'}
                </span>
              </div>
            ))}
          </Card>
        </>
      )}
    </div>
  );
};
