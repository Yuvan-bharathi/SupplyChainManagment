import React, { useCallback, useEffect, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { recordsApi } from '@/services/api/supplyChainApi';
import type { RecordCell, RecordDto } from '@/services/api/types';

const Value: React.FC<{ value: RecordCell; href?: string }> = ({ value, href }) => {
  const { navigate } = useRouter();
  const target = href ?? (value && typeof value === 'object' ? value.href : undefined);
  const text = value && typeof value === 'object' ? value.text : value;
  if (text === null || text === undefined || text === '') return <span className="text-[var(--text-muted)]">—</span>;
  if (!target) return <span className="break-words">{String(text)}</span>;
  return (
    <button
      type="button"
      className="font-semibold text-[var(--brand-purple)] hover:underline cursor-pointer text-left"
      onClick={() => navigate(target)}
    >
      {String(text)}
    </button>
  );
};

export const RecordDetailView: React.FC<{ apiPath: string; backTo: string; backLabel: string }> = ({
  apiPath,
  backTo,
  backLabel,
}) => {
  const { currentUser } = useAuth();
  const { navigate } = useRouter();
  const [data, setData] = useState<RecordDto | null>(null);
  const [error, setError] = useState<ClassifiedApiError | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setData(await recordsApi.get(apiPath));
    } catch (err) {
      setData(null);
      setError(classifyApiError(err, 'Unable to load the record.'));
    }
  }, [apiPath]);

  useEffect(() => {
    load();
  }, [load, currentUser.id]);

  return (
    <div className="flex flex-col gap-4">
      <div>
        <Button variant="ghost" size="sm" icon={<ArrowLeft className="w-3.5 h-3.5" />} onClick={() => navigate(backTo)}>
          {backLabel}
        </Button>
      </div>
      {error ? (
        <ApiErrorState error={error} onRetry={load} />
      ) : !data ? (
        <div className="h-64 bg-[var(--surface)] border border-[var(--border-line)] rounded-xl animate-pulse" />
      ) : (
        <>
          <Card className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-lg font-bold text-[var(--text-primary)]">{data.title}</h1>
              {data.status && <Badge variant="blue" size="sm">{data.status.replace(/_/g, ' ')}</Badge>}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {data.fields.map((f) => (
                <div key={f.label} className="flex flex-col min-w-0">
                  <span className="text-[11px] uppercase text-[var(--text-muted)] font-semibold">{f.label}</span>
                  <span className="text-xs text-[var(--text-primary)] break-words">
                    <Value value={f.value} href={f.href} />
                  </span>
                </div>
              ))}
            </div>
          </Card>

          {data.sections.map((section) => (
            <Card key={section.title} className="flex flex-col gap-2">
              <h2 className="text-sm font-bold">{section.title}</h2>
              {section.rows.length === 0 ? (
                <p className="text-xs text-[var(--text-muted)]">{section.emptyText}</p>
              ) : (
                <div className="overflow-auto max-h-96">
                  <table className="w-full text-xs text-left border-collapse">
                    <thead>
                      <tr className="border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                        {section.columns.map((c) => (
                          <th key={c} className="px-3 py-2">{c}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-line)]">
                      {section.rows.map((row, i) => (
                        <tr key={i}>
                          {row.map((cell, j) => (
                            <td key={j} className="px-3 py-2 align-top max-w-md">
                              <Value value={cell} />
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          ))}
        </>
      )}
    </div>
  );
};
