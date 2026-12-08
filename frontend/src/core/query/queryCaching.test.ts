import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiClient } from '@/services/api/client';
import { createAppQueryClient, shouldRetryQuery } from './queryClient';
import { queryKeys } from './queryKeys';

describe('TanStack Query Client, Deduplication, Invalidation & Security', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('never retries 401/403/404/409 or AbortError, and retries 5xx/network at most once', () => {
    expect(shouldRetryQuery(0, new ApiError(401, 'UNAUTHENTICATED', 'No session'))).toBe(false);
    expect(shouldRetryQuery(0, new ApiError(403, 'FORBIDDEN', 'Denied'))).toBe(false);
    expect(shouldRetryQuery(0, new ApiError(404, 'NOT_FOUND', 'Missing'))).toBe(false);
    expect(shouldRetryQuery(0, new ApiError(409, 'CONFLICT', 'Version mismatch'))).toBe(false);
    expect(shouldRetryQuery(0, new DOMException('Aborted', 'AbortError'))).toBe(false);

    expect(shouldRetryQuery(0, new ApiError(503, 'UNAVAILABLE', 'Busy'))).toBe(true);
    expect(shouldRetryQuery(1, new ApiError(503, 'UNAVAILABLE', 'Busy'))).toBe(false);
    expect(shouldRetryQuery(0, new TypeError('Failed to fetch'))).toBe(true);
    expect(shouldRetryQuery(1, new TypeError('Failed to fetch'))).toBe(false);
  });

  it('deduplicates concurrent fetches with the same query key and reuses cached data within staleTime', async () => {
    const qc = createAppQueryClient();
    const scope = { tenantId: 'T001', plantId: 'P01', userId: 'USR-01' };
    const fetcher = vi.fn().mockResolvedValue({ items: [{ rmaId: 'RMA-1' }] });

    const key = queryKeys.returns.list(scope, { returnType: 'ALL', status: 'ALL', limit: 50 });

    // Concurrent calls (simulating StrictMode / simultaneous mounts)
    const [a, b] = await Promise.all([
      qc.fetchQuery({ queryKey: key, queryFn: fetcher }),
      qc.fetchQuery({ queryKey: key, queryFn: fetcher }),
    ]);
    expect(a).toEqual(b);
    expect(fetcher).toHaveBeenCalledTimes(1);

    // Revisit within staleTime (30s) reuses cache without extra fetch
    const c = await qc.fetchQuery({ queryKey: key, queryFn: fetcher });
    expect(c).toEqual(a);
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('propagates AbortSignal through apiClient.get to fetch', async () => {
    vi.stubGlobal('window', { location: { origin: 'http://localhost:5173' } });
    const controller = new AbortController();
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ ok: true, data: { items: [] } }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    await apiClient.get('/returns', { limit: 10 }, controller.signal);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const init = fetchSpy.mock.calls[0][1];
    expect(init?.signal).toBe(controller.signal);
  });

  it('performs targeted invalidation without invalidating unrelated queries', async () => {
    const qc = createAppQueryClient();
    const scope = { tenantId: 'T001', plantId: 'P01', userId: 'USR-01' };

    const rmaDetailKey = queryKeys.returns.detail(scope, 'RMA-100');
    const rmaListKey = queryKeys.returns.list(scope, { returnType: 'ALL', status: 'ALL', limit: 50 });
    const invKey = queryKeys.inventory.all(scope);
    const ordersKey = queryKeys.orders.list(scope, { status: 'ALL', page: 1, limit: 20 });

    qc.setQueryData(rmaDetailKey, { rmaId: 'RMA-100' });
    qc.setQueryData(rmaListKey, { items: [] });
    qc.setQueryData(invKey, { total: 10 });
    qc.setQueryData(ordersKey, { orders: [] });

    await qc.invalidateQueries({ queryKey: rmaDetailKey });
    await qc.invalidateQueries({ queryKey: queryKeys.returns.all(scope) });
    await qc.invalidateQueries({ queryKey: invKey });

    expect(qc.getQueryState(rmaDetailKey)?.isInvalidated).toBe(true);
    expect(qc.getQueryState(rmaListKey)?.isInvalidated).toBe(true);
    expect(qc.getQueryState(invKey)?.isInvalidated).toBe(true);
    expect(qc.getQueryState(ordersKey)?.isInvalidated).toBe(false);
  });

  it('isolates cache keys by tenant/plant/user, clears on logout, and never caches 401/403 as data', async () => {
    const qc = createAppQueryClient();
    const t1 = { tenantId: 'T001', plantId: 'P01', userId: 'USR-01' };
    const t2 = { tenantId: 'T002', plantId: 'P01', userId: 'USR-01' };

    qc.setQueryData(queryKeys.dashboard(t1), { kpis: { totalOrdersCount: 99 } });
    expect(qc.getQueryData(queryKeys.dashboard(t2))).toBeUndefined();

    // Clearing cache on logout / tenant switch removes all entries
    qc.clear();
    expect(qc.getQueryData(queryKeys.dashboard(t1))).toBeUndefined();

    // Failed 403 query is never cached as successful data
    const forbiddenKey = queryKeys.debitNotes.list(t1, { status: 'ALL', limit: 50 });
    await expect(
      qc.fetchQuery({
        queryKey: forbiddenKey,
        queryFn: async () => {
          throw new ApiError(403, 'FORBIDDEN', 'Access denied');
        },
      }),
    ).rejects.toThrow('Access denied');
    expect(qc.getQueryData(forbiddenKey)).toBeUndefined();
  });
});
