import React, { useCallback, useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { RecordLink } from '@/components/navigation/RecordLink';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { useAuth } from '@/core/auth/AuthContext';
import { recordsApi } from '@/services/api/supplyChainApi';
import type { AuditActionDto } from '@/services/api/types';

/** Changes written by this application: who did what, and when. */
export const RecordedActions: React.FC = () => {
  const { currentUser } = useAuth();
  const [items, setItems] = useState<AuditActionDto[] | null>(null);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [error, setError] = useState<ClassifiedApiError | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await recordsApi.listActions({ page, limit: 25 });
      setItems(res.items);
      setTotalPages(res.pagination.totalPages);
    } catch (err) {
      setItems([]);
      setError(classifyApiError(err, 'Unable to load recorded actions.'));
    }
  }, [page]);

  useEffect(() => {
    load();
  }, [load, currentUser.id]);

  if (error) return <ApiErrorState error={error} onRetry={load} />;

  return (
    <Card className="flex flex-col gap-3">
      {items === null ? (
        <p className="text-xs text-[var(--text-muted)]">Loading…</p>
      ) : items.length === 0 ? (
        <p className="text-xs text-[var(--text-muted)]">No actions have been recorded by this application yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left border-collapse">
            <thead>
              <tr className="border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                <th className="px-3 py-2">Event</th>
                <th className="px-3 py-2">Time</th>
                <th className="px-3 py-2">Action</th>
                <th className="px-3 py-2">Record</th>
                <th className="px-3 py-2">Actor</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-line)]">
              {items.map((a) => (
                <tr key={a.id}>
                  <td className="px-3 py-2"><RecordLink to="/app/audit/events" id={a.id} /></td>
                  <td className="px-3 py-2 font-mono">{a.createdAt.slice(0, 19).replace('T', ' ')}</td>
                  <td className="px-3 py-2">{a.action.replace(/_/g, ' ')}</td>
                  <td className="px-3 py-2 font-mono">{a.tableName} {a.recordId}</td>
                  <td className="px-3 py-2">{a.actorUserId} ({a.actorRole})</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {totalPages > 1 && (
        <div className="flex items-center justify-between text-xs">
          <span>Page {page} of {totalPages}</span>
          <div className="flex gap-2">
            <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</Button>
            <Button size="sm" variant="outline" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)}>Next</Button>
          </div>
        </div>
      )}
    </Card>
  );
};
