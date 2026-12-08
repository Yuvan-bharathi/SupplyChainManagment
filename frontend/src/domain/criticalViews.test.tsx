import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { QueryClientProvider } from '@tanstack/react-query';
import { ApiError } from '@/services/api/client';
import { AuthProvider } from '@/core/auth/AuthContext';
import { RouterProvider } from '@/core/router/RouterContext';
import { createAppQueryClient } from '@/core/query/queryClient';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  approvalsApi,
  inboundApi,
  ordersApi,
  dashboardApi,
  systemApi,
  agentOpsApi,
  suppliersApi,
} from '@/services/api/supplyChainApi';
import { mockRepository } from '@/services/mock/MockRepository';
import {
  fetchApprovalsViewData,
  executeApprovalDecision,
  fetchInboundViewData,
  executeQmsRelease,
  fetchOrdersViewData,
  fetchCommandCentreData,
  fetchSuppliersData,
  fetchAgentOpsData,
} from './criticalViewActions';
import { ApprovalsView } from './approvals/ApprovalsView';
import { InboundView } from './inbound/InboundView';
import { OrdersView } from './orders/OrdersView';
import { CommandCentreView } from './command-centre/CommandCentreView';
import { SuppliersView } from './suppliers/SuppliersView';
import { AgentOpsView } from './agent-ops/AgentOpsView';

describe('Critical Domain Views — Error Isolation, Retry & Component Rendering', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_ENABLE_DEMO_MOCK', 'false');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it('renders ApiErrorState distinctly for 401, 403, 500, and network failures', () => {
    const html401 = renderToStaticMarkup(
      <RouterProvider>
        <ApiErrorState
          error={{ kind: 'unauthenticated', status: 401, code: 'UNAUTHENTICATED', title: 'Authentication Required', message: 'Login required.' }}
          onRetry={() => {}}
        />
      </RouterProvider>
    );
    expect(html401).toContain('Authentication Required');
    expect(html401).toContain('Sign In');

    const html403 = renderToStaticMarkup(
      <RouterProvider>
        <ApiErrorState
          error={{ kind: 'forbidden', status: 403, code: 'FORBIDDEN', title: 'Access Denied', message: 'Forbidden.' }}
          onRetry={() => {}}
        />
      </RouterProvider>
    );
    expect(html403).toContain('Access Denied');
    expect(html403).not.toContain('Retry');

    const html500 = renderToStaticMarkup(
      <RouterProvider>
        <ApiErrorState
          error={{ kind: 'server', status: 500, code: 'INTERNAL_ERROR', title: 'Backend Service Error', message: 'Server boom.' }}
          onRetry={() => {}}
        />
      </RouterProvider>
    );
    expect(html500).toContain('Backend Service Error');
    expect(html500).toContain('Retry');

    const htmlNet = renderToStaticMarkup(
      <RouterProvider>
        <ApiErrorState
          error={{ kind: 'network', status: 0, code: 'NETWORK_ERROR', title: 'Backend Service Unreachable', message: 'Offline.' }}
          onRetry={() => {}}
        />
      </RouterProvider>
    );
    expect(htmlNet).toContain('Backend Service Unreachable');
    expect(htmlNet).toContain('Retry');
  });

  it('mounts all 6 critical React views cleanly inside AuthProvider and RouterProvider', () => {
    const views = [
      <ApprovalsView key="a" />,
      <InboundView key="i" />,
      <OrdersView key="o" onNavigate={() => {}} />,
      <CommandCentreView key="c" onNavigate={() => {}} />,
      <SuppliersView key="s" />,
      <AgentOpsView key="g" />,
    ];
    const qc = createAppQueryClient();
    for (const v of views) {
      const html = renderToStaticMarkup(
        <QueryClientProvider client={qc}>
          <AuthProvider>
            <RouterProvider>{v}</RouterProvider>
          </AuthProvider>
        </QueryClientProvider>
      );
      expect(html.length).toBeGreaterThan(50);
    }
  });

  it('ApprovalsView: handles success, 401/403/500/network, retry, and never fakes failed mutations', async () => {
    const mockGetApprovals = vi.spyOn(mockRepository, 'getApprovals');
    const mockDecide = vi.spyOn(mockRepository, 'decideApproval');

    const listSpy = vi.spyOn(approvalsApi, 'list').mockResolvedValueOnce({
      items: [{ id: 'APR-LIVE-1' } as any],
      pagination: { total: 1, page: 1, limit: 12, totalPages: 1 },
    });
    const ok = await fetchApprovalsViewData({ scope: 'assigned', plantId: 'P01', page: 1 });
    expect(ok.error).toBeNull();
    expect(ok.approvals[0].id).toBe('APR-LIVE-1');

    // 401 -> 403 -> 500 -> Network -> Retry succeeds
    listSpy.mockRejectedValueOnce(new ApiError(401, 'UNAUTHENTICATED', 'Auth required'));
    expect((await fetchApprovalsViewData({ scope: 'assigned', plantId: 'P01', page: 1 })).error?.kind).toBe('unauthenticated');

    listSpy.mockRejectedValueOnce(new ApiError(403, 'FORBIDDEN', 'No access'));
    expect((await fetchApprovalsViewData({ scope: 'assigned', plantId: 'P01', page: 1 })).error?.kind).toBe('forbidden');

    listSpy.mockRejectedValueOnce(new ApiError(500, 'INTERNAL_ERROR', 'DB down'));
    expect((await fetchApprovalsViewData({ scope: 'assigned', plantId: 'P01', page: 1 })).error?.kind).toBe('server');

    listSpy.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    expect((await fetchApprovalsViewData({ scope: 'assigned', plantId: 'P01', page: 1 })).error?.kind).toBe('network');

    // Retry repeats API call
    listSpy.mockResolvedValueOnce({
      items: [{ id: 'APR-RETRY-OK' } as any],
      pagination: { total: 1, page: 1, limit: 12, totalPages: 1 },
    });
    const retried = await fetchApprovalsViewData({ scope: 'assigned', plantId: 'P01', page: 1 });
    expect(retried.approvals[0].id).toBe('APR-RETRY-OK');
    expect(listSpy).toHaveBeenCalledTimes(6);

    // Failed approval mutation must never show success
    vi.spyOn(approvalsApi, 'decide').mockRejectedValueOnce(new ApiError(409, 'VERSION_CONFLICT', 'Stale version'));
    const mutFail = await executeApprovalDecision({
      approvalId: 'APR-1',
      expectedVersion: 1,
      decision: 'APPROVE',
      reason: 'test',
    });
    expect(mutFail.ok).toBe(false);
    expect(mutFail.feedback).toBeNull();
    expect(mutFail.error).toContain('[VERSION_CONFLICT]');

    expect(mockGetApprovals).not.toHaveBeenCalled();
    expect(mockDecide).not.toHaveBeenCalled();
  });

  it('InboundView: handles success, errors, retry, and never fakes failed QMS release', async () => {
    const mockGetReceipts = vi.spyOn(mockRepository, 'getInboundReceipts');
    const mockRelease = vi.spyOn(mockRepository, 'releaseQuarantine');

    const receiptsSpy = vi.spyOn(inboundApi, 'listReceipts').mockResolvedValueOnce({
      items: [{ id: 'GRN-LIVE-1' } as any],
      pagination: { total: 1, page: 1, limit: 20, totalPages: 1 },
    });
    const ok = await fetchInboundViewData({ tab: 'receipts', plantId: 'P01', page: 1 });
    expect(ok.receipts[0].id).toBe('GRN-LIVE-1');

    receiptsSpy.mockRejectedValueOnce(new ApiError(500, 'INTERNAL_ERROR', 'Inbound error'));
    const fail500 = await fetchInboundViewData({ tab: 'receipts', plantId: 'P01', page: 1 });
    expect(fail500.error?.kind).toBe('server');
    expect(fail500.receipts).toEqual([]);

    receiptsSpy.mockResolvedValueOnce({
      items: [{ id: 'GRN-RETRY-2' } as any],
      pagination: { total: 1, page: 1, limit: 20, totalPages: 1 },
    });
    const retried = await fetchInboundViewData({ tab: 'receipts', plantId: 'P01', page: 1 });
    expect(retried.receipts[0].id).toBe('GRN-RETRY-2');
    expect(receiptsSpy).toHaveBeenCalledTimes(3);

    vi.spyOn(inboundApi, 'releaseQuarantine').mockRejectedValueOnce(new ApiError(403, 'FORBIDDEN', 'Not quality user'));
    const qmsFail = await executeQmsRelease('GRN-1');
    expect(qmsFail.ok).toBe(false);
    expect(qmsFail.feedback).toBeNull();
    expect(qmsFail.error).toContain('[FORBIDDEN]');

    expect(mockGetReceipts).not.toHaveBeenCalled();
    expect(mockRelease).not.toHaveBeenCalled();
  });

  it('OrdersView: handles success, 401/403/500/network, retry, and never calls mockRepository', async () => {
    const mockGetOrders = vi.spyOn(mockRepository, 'getOrders');
    const ordersSpy = vi.spyOn(ordersApi, 'list').mockResolvedValueOnce({
      items: [{ id: 'SO-LIVE-99' } as any],
      pagination: { total: 1, page: 1, limit: 20, totalPages: 1 },
    });
    expect((await fetchOrdersViewData({ plantId: 'P01', status: 'ALL', page: 1 })).orders[0].id).toBe('SO-LIVE-99');

    ordersSpy.mockRejectedValueOnce(new ApiError(401, 'UNAUTHENTICATED', 'No token'));
    expect((await fetchOrdersViewData({ plantId: 'P01', status: 'ALL', page: 1 })).error?.kind).toBe('unauthenticated');

    ordersSpy.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    expect((await fetchOrdersViewData({ plantId: 'P01', status: 'ALL', page: 1 })).error?.kind).toBe('network');

    ordersSpy.mockResolvedValueOnce({
      items: [{ id: 'SO-RETRY' } as any],
      pagination: { total: 1, page: 1, limit: 20, totalPages: 1 },
    });
    expect((await fetchOrdersViewData({ plantId: 'P01', status: 'ALL', page: 1 })).orders[0].id).toBe('SO-RETRY');
    expect(mockGetOrders).not.toHaveBeenCalled();
  });

  it('CommandCentreView, SuppliersView, and AgentOpsView: surface real errors and retry cleanly', async () => {
    const mockGetOrders = vi.spyOn(mockRepository, 'getOrders');

    // CommandCentreView
    const dashSpy = vi.spyOn(dashboardApi, 'getDashboard').mockResolvedValueOnce({ kpis: { totalOrdersCount: 460 } } as any);
    vi.spyOn(systemApi, 'getDatasetHealth').mockResolvedValue({ tablesLoaded: 96 } as any);
    vi.spyOn(agentOpsApi, 'getPipeline').mockResolvedValue({ triggerCount: 10 } as any);
    expect((await fetchCommandCentreData('P01')).dashboard?.kpis.totalOrdersCount).toBe(460);

    dashSpy.mockRejectedValueOnce(new ApiError(500, 'INTERNAL_ERROR', 'Dashboard error'));
    const ccFail = await fetchCommandCentreData('P01');
    expect(ccFail.dashboard).toBeNull();
    expect(ccFail.error?.kind).toBe('server');

    // SuppliersView
    const supSpy = vi.spyOn(suppliersApi, 'list').mockRejectedValueOnce(new ApiError(403, 'FORBIDDEN', 'Forbidden'));
    const supFail = await fetchSuppliersData();
    expect(supFail.suppliers).toEqual([]);
    expect(supFail.error?.kind).toBe('forbidden');
    supSpy.mockResolvedValueOnce([{ supplier_id: 'SUP-REAL' }]);
    expect((await fetchSuppliersData<any>()).suppliers[0].supplier_id).toBe('SUP-REAL');

    // AgentOpsView
    const opsSpy = vi.spyOn(agentOpsApi, 'getOperations').mockRejectedValueOnce(new TypeError('Failed to fetch'));
    vi.spyOn(agentOpsApi, 'getIntegrations').mockResolvedValue({ connectors: [] } as any);
    const opsFail = await fetchAgentOpsData('P01');
    expect(opsFail.ops).toBeNull();
    expect(opsFail.error?.kind).toBe('network');
    opsSpy.mockResolvedValueOnce({ agents: [{ id: 'A-REAL' }] } as any);
    expect((await fetchAgentOpsData('P01')).ops?.agents[0].id).toBe('A-REAL');

    expect(mockGetOrders).not.toHaveBeenCalled();
  });

  it('enables explicit labelled demo fallback ONLY when DEV + VITE_ENABLE_DEMO_MOCK=true', async () => {
    vi.stubEnv('VITE_ENABLE_DEMO_MOCK', 'true');
    vi.spyOn(ordersApi, 'list').mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const demoOrders = await fetchOrdersViewData({ plantId: 'P01', status: 'ALL', page: 1 });
    expect(demoOrders.error).toBeNull();
    expect(demoOrders.orders.length).toBeGreaterThan(0);

    vi.spyOn(approvalsApi, 'list').mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const demoApprovals = await fetchApprovalsViewData({ scope: 'assigned', plantId: 'P01', page: 1 });
    expect(demoApprovals.approvals.length).toBeGreaterThan(0);

    vi.spyOn(approvalsApi, 'decide').mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const demoDecision = await executeApprovalDecision({
      approvalId: demoApprovals.approvals[0].id,
      expectedVersion: demoApprovals.approvals[0].version,
      decision: 'APPROVE',
      reason: 'demo',
    });
    expect(demoDecision.ok).toBe(true);
    expect(demoDecision.feedback).toContain('Recorded demo decision');
  });
});
