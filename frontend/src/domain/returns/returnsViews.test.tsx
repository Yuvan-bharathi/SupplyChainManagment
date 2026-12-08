import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { QueryClientProvider } from '@tanstack/react-query';
import { AuthProvider } from '@/core/auth/AuthContext';
import { RouterProvider } from '@/core/router/RouterContext';
import { createAppQueryClient } from '@/core/query/queryClient';
import { CANONICAL_ROUTES } from '@/core/router/registry';
import { DEV_PLATFORM_PERSONAS } from '@/dev/personas';
import { apiClient } from '@/services/api/client';
import { returnsApi, debitNotesApi } from '@/services/api/supplyChainApi';
import { ReturnsView } from './ReturnsView';
import { ReturnDetailView } from './ReturnDetailView';
import { DebitNotesView } from './DebitNotesView';

describe('Returns & Debit Notes Frontend Integration', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_ENABLE_DEMO_MOCK', 'false');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it('registers canonical routes for /app/returns, /app/returns/:rmaId, and /app/debit-notes', () => {
    const paths = CANONICAL_ROUTES.map((r) => r.path);
    expect(paths).toContain('/app/returns');
    expect(paths).toContain('/app/returns/:rmaId');
    expect(paths).toContain('/app/debit-notes');

    const returnsRoute = CANONICAL_ROUTES.find((r) => r.path === '/app/returns');
    const detailRoute = CANONICAL_ROUTES.find((r) => r.path === '/app/returns/:rmaId');
    const dnRoute = CANONICAL_ROUTES.find((r) => r.path === '/app/debit-notes');
    expect(returnsRoute?.pageRequiredPermission).toBe('rma.view');
    expect(detailRoute?.pageRequiredPermission).toBe('rma.view');
    expect(dnRoute?.pageRequiredPermission).toBe('debit_note.view');
  });

  it('grants expected RMA and Debit Note permissions to dev personas', () => {
    const scm = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-01');
    const finance = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-10');
    const auditor = DEV_PLATFORM_PERSONAS.find((p) => p.id === 'USR-14');

    expect(scm?.permissions).toContain('rma.create');
    expect(scm?.permissions).toContain('rma.authorize');
    expect(scm?.permissions).toContain('debit_note.create');
    expect(finance?.permissions).toContain('debit_note.handoff');
    expect(finance?.permissions).not.toContain('debit_note.create');
    expect(auditor?.permissions).toContain('rma.view');
    expect(auditor?.permissions).toContain('debit_note.view');
    expect(auditor?.permissions).not.toContain('rma.receive');
  });

  it('renders ReturnsView, ReturnDetailView, and DebitNotesView without crashing', () => {
    const qc = createAppQueryClient();
    const returnsHtml = renderToStaticMarkup(
      <QueryClientProvider client={qc}>
        <RouterProvider>
          <AuthProvider>
            <ReturnsView />
          </AuthProvider>
        </RouterProvider>
      </QueryClientProvider>,
    );
    expect(returnsHtml).toContain('Returns &amp; RMA Workspace');

    const detailHtml = renderToStaticMarkup(
      <QueryClientProvider client={qc}>
        <RouterProvider>
          <AuthProvider>
            <ReturnDetailView rmaId="RMA-TEST-1" />
          </AuthProvider>
        </RouterProvider>
      </QueryClientProvider>,
    );
    expect(detailHtml).toContain('Loading RMA RMA-TEST-1...');

    const dnHtml = renderToStaticMarkup(
      <QueryClientProvider client={qc}>
        <RouterProvider>
          <AuthProvider>
            <DebitNotesView />
          </AuthProvider>
        </RouterProvider>
      </QueryClientProvider>,
    );
    expect(dnHtml).toContain('Debit Notes &amp; Supplier Claims');
  });

  it('calls expected endpoints from returnsApi and debitNotesApi', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ items: [], pagination: { total: 0, page: 1, limit: 25, totalPages: 1 } } as any);
    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({} as any);

    await returnsApi.list({ returnType: 'supplier', status: 'authorized', page: 2, limit: 10 });
    expect(getSpy).toHaveBeenCalledWith('/returns?return_type=supplier&status=authorized&page=2&limit=10', undefined, undefined);

    await returnsApi.getDetail('RMA-100');
    expect(getSpy).toHaveBeenCalledWith('/returns/RMA-100', undefined, undefined);

    await returnsApi.authorize('RMA-100', { expectedVersion: 1 });
    expect(postSpy).toHaveBeenCalledWith('/returns/RMA-100/authorize', { expectedVersion: 1 });

    await returnsApi.receive('RMA-100', {
      items: [{ returnItemId: 'RI-1', receivedQty: 2, disposition: 'restock', qcResult: 'PASS' }],
      expectedVersion: 2,
    }, 'idem-rec-1');
    expect(postSpy).toHaveBeenCalledWith('/returns/RMA-100/receive', {
      items: [{ returnItemId: 'RI-1', receivedQty: 2, disposition: 'restock', qcResult: 'PASS' }],
      expectedVersion: 2,
    }, 'idem-rec-1');

    await returnsApi.dispatch('RMA-101', {
      items: [{ returnItemId: 'RI-2', dispatchedQty: 3, sourceBucket: 'damaged_rejected' }],
      dispatchRef: 'AWB-1',
      expectedVersion: 2,
    }, 'idem-disp-1');
    expect(postSpy).toHaveBeenCalledWith('/returns/RMA-101/dispatch', {
      items: [{ returnItemId: 'RI-2', dispatchedQty: 3, sourceBucket: 'damaged_rejected' }],
      dispatchRef: 'AWB-1',
      expectedVersion: 2,
    }, 'idem-disp-1');

    await debitNotesApi.list({ status: 'approved', page: 1, limit: 25 });
    expect(getSpy).toHaveBeenCalledWith('/debit-notes?status=approved&page=1&limit=25', undefined, undefined);

    await debitNotesApi.submit('DN-1', { expectedVersion: 1 }, 'idem-sub-1');
    expect(postSpy).toHaveBeenCalledWith('/debit-notes/DN-1/submit', { expectedVersion: 1 }, 'idem-sub-1');

    await debitNotesApi.financeHandoff('DN-1', { financeRef: 'FIN-99', expectedVersion: 3 }, 'idem-fin-1');
    expect(postSpy).toHaveBeenCalledWith('/debit-notes/DN-1/finance-handoff', {
      financeRef: 'FIN-99',
      expectedVersion: 3,
    }, 'idem-fin-1');
  });
});
