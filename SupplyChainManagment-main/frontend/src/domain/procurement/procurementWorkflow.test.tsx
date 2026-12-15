import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { AuthProvider } from '@/core/auth/AuthContext';
import { RouterProvider } from '@/core/router/RouterContext';
import { apiClient } from '@/services/api/client';
import { agentTriggersApi, procurementApi } from '@/services/api/supplyChainApi';
import { PurchaseRequisitionsView } from './PurchaseRequisitionsView';
import { SourcingRfqManagementView } from './SourcingRfqManagementView';
import { PurchaseOrderManagementView } from './PurchaseOrderManagementView';
import { ProcurementDashboardView } from './ProcurementDashboardView';
import { SupplierManagementView } from './SupplierManagementView';

describe('Procurement Stage 3 Workflow Integration (PR -> RFQ -> Quotes -> Award -> PO)', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_ENABLE_DEMO_MOCK', 'false');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it('mounts all five Stage 3 procurement views cleanly inside AuthProvider and RouterProvider', () => {
    const wrap = (node: React.ReactNode) =>
      renderToStaticMarkup(
        <RouterProvider>
          <AuthProvider>{node}</AuthProvider>
        </RouterProvider>,
      );

    expect(wrap(<ProcurementDashboardView />)).toContain('Procurement Command Center');
    expect(wrap(<PurchaseRequisitionsView />)).toContain('Purchase Requisitions');
    expect(wrap(<SourcingRfqManagementView />)).toContain('RFQ');
    expect(wrap(<PurchaseOrderManagementView />)).toContain('Purchase Orders');
    expect(wrap(<SupplierManagementView />)).toBeTruthy();
  });

  it('calls live procurementApi endpoints with expected paths, payloads, and idempotency keys', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ items: [], pagination: { total: 0, page: 1, limit: 25, totalPages: 1 } } as any);
    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({} as any);
    const patchSpy = vi.spyOn(apiClient, 'patch').mockResolvedValue({} as any);

    await procurementApi.listRequisitions({ plantId: 'P01', status: 'OPEN', page: 1, limit: 20 });
    expect(getSpy).toHaveBeenCalledWith('/procurement/requisitions', {
      plant_id: 'P01',
      status: 'OPEN',
      page: 1,
      limit: 20,
    });

    await procurementApi.createRequisition(
      {
        plantId: 'P01',
        justification: 'Safety stock replenishment',
        requiredDate: '2026-12-30',
        lines: [
          { materialId: 'MAT-001', quantity: 50 },
          { materialId: 'MAT-002', quantity: 25 },
        ],
      },
      'idem-pr-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/procurement/requisitions',
      {
        plantId: 'P01',
        justification: 'Safety stock replenishment',
        requiredDate: '2026-12-30',
        lines: [
          { materialId: 'MAT-001', quantity: 50 },
          { materialId: 'MAT-002', quantity: 25 },
        ],
      },
      'idem-pr-1',
    );

    await procurementApi.updateRequisition('PR-100', { status: 'CANCELLED' }, 'idem-pr-upd-1');
    expect(patchSpy).toHaveBeenCalledWith(
      '/procurement/requisitions/PR-100',
      { status: 'CANCELLED' },
      'idem-pr-upd-1',
    );

    await procurementApi.convertRequisitionToRfq(
      'PR-100',
      { deadline: '2026-12-28', supplierIds: ['SUP-001'] },
      'idem-conv-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/procurement/requisitions/PR-100/convert-to-rfq',
      { deadline: '2026-12-28', supplierIds: ['SUP-001'] },
      'idem-conv-1',
    );

    await procurementApi.createRfq(
      {
        plantId: 'P01',
        deadline: '2026-12-29',
        lines: [{ materialId: 'MAT-001', quantity: 100 }],
        supplierIds: ['SUP-001', 'SUP-002'],
      },
      'idem-rfq-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/procurement/rfqs',
      {
        plantId: 'P01',
        deadline: '2026-12-29',
        lines: [{ materialId: 'MAT-001', quantity: 100 }],
        supplierIds: ['SUP-001', 'SUP-002'],
      },
      'idem-rfq-1',
    );

    await procurementApi.listRfqQuotes('RFQ-100');
    expect(getSpy).toHaveBeenCalledWith('/procurement/rfqs/RFQ-100/quotes');

    await procurementApi.submitRfqQuote(
      'RFQ-100',
      {
        supplierId: 'SUP-001',
        leadTimeDays: 7,
        validUntil: '2027-01-15',
        lines: [
          { materialId: 'MAT-001', quantity: 50, unitPrice: 120, freight: 10, dutyTax: 5 },
          { materialId: 'MAT-002', quantity: 25, unitPrice: 80, freight: 5, dutyTax: 2 },
        ],
      },
      'idem-quote-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/procurement/rfqs/RFQ-100/quotes',
      {
        supplierId: 'SUP-001',
        leadTimeDays: 7,
        validUntil: '2027-01-15',
        lines: [
          { materialId: 'MAT-001', quantity: 50, unitPrice: 120, freight: 10, dutyTax: 5 },
          { materialId: 'MAT-002', quantity: 25, unitPrice: 80, freight: 5, dutyTax: 2 },
        ],
      },
      'idem-quote-1',
    );

    await procurementApi.createAward(
      { rfqId: 'RFQ-100', quoteId: 'Q-01', reason: 'Lowest landed cost', awardedQuantity: 75 },
      'idem-award-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/procurement/awards',
      { rfqId: 'RFQ-100', quoteId: 'Q-01', reason: 'Lowest landed cost', awardedQuantity: 75 },
      'idem-award-1',
    );

    await procurementApi.approvePurchaseOrder('PO-100', 'idem-po-1');
    expect(postSpy).toHaveBeenCalledWith('/procurement/purchase-orders/PO-100/approve', {}, 'idem-po-1');

    await agentTriggersApi.triggerShortageScan({ plantId: 'P01', limit: 10 }, 'idem-ai-scan-1');
    expect(postSpy).toHaveBeenCalledWith('/agent/workflows/shortage-scan', { plantId: 'P01', limit: 10 }, 'idem-ai-scan-1');

    await agentTriggersApi.recommendRfqAward('RFQ-100', 'idem-ai-award-1');
    expect(postSpy).toHaveBeenCalledWith('/agent/proposals/rfq-award', { rfqId: 'RFQ-100' }, 'idem-ai-award-1');

    await agentTriggersApi.proposeRebalance({ plantId: 'P01' }, 'idem-ai-reb-1');
    expect(postSpy).toHaveBeenCalledWith('/agent/proposals/rebalance', { plantId: 'P01' }, 'idem-ai-reb-1');

    await procurementApi.listReplenishmentProposals({ plantId: 'P01', status: 'pending_approval' });
    expect(getSpy).toHaveBeenCalledWith('/procurement/replenishment-proposals', {
      plant_id: 'P01',
      status: 'pending_approval',
    });

    await procurementApi.convertProposalToPr('PRP-000001', { requiredDate: '2026-12-30' }, 'idem-conv-pr-1');
    expect(postSpy).toHaveBeenCalledWith(
      '/procurement/replenishment-proposals/PRP-000001/convert-to-pr',
      { requiredDate: '2026-12-30' },
      'idem-conv-pr-1',
    );
  });
});
