import { describe, it, expect, vi, afterEach } from 'vitest';
import { apiClient, ApiError } from './client';

describe('Frontend HttpApiClient Layer', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('attaches tenant, plant, and idempotency headers to API requests', async () => {
    apiClient.setContext({ tenantId: 'T001', plantId: 'P02', devRole: 'Order Manager', devUserId: 'USR-02' });

    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ ok: true, data: { items: [] } }),
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('window', { location: { origin: 'http://localhost:5173' } });

    await apiClient.post('/orders', { quantity: 100 }, 'idem-123');

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://localhost:5173/api/v1/orders');
    expect(init.headers['X-Tenant-Id']).toBe('T001');
    expect(init.headers['X-Plant-Id']).toBe('P02');
    expect(init.headers['Idempotency-Key']).toBe('idem-123');
  });

  it('throws typed ApiError on 409 Conflict responses', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      json: async () => ({
        ok: false,
        error: { code: 'VERSION_CONFLICT', message: 'Stale approval version' },
      }),
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('window', { location: { origin: 'http://localhost:5173' } });

    await expect(
      apiClient.post('/approvals/APR-000181/decisions', { expectedVersion: 1 })
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 409,
      code: 'VERSION_CONFLICT',
    });

    try {
      await apiClient.post('/approvals/APR-000181/decisions', { expectedVersion: 1 });
    } catch (err) {
      expect(err).toBeInstanceOf(ApiError);
    }
  });
});
