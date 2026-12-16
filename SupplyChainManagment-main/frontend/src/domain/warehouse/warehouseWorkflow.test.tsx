import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { AuthProvider } from '@/core/auth/AuthContext';
import { RouterProvider } from '@/core/router/RouterContext';
import { apiClient } from '@/services/api/client';
import { inboundApi, inventoryApi, procurementApi, warehouseApi } from '@/services/api/supplyChainApi';
import {
  WarehouseCommandCenterView,
  MaterialReceivingGRNView,
  WarehouseInventoryView,
  MaterialIssueRequestsView,
  WarehouseTransfersView,
  StockAuditReconciliationView,
  FinishedGoodsReadinessView,
  InventoryExceptionsAlertsView,
  WarehousePerformanceAnalyticsView,
  WarehouseProductionOrdersView,
} from './WarehouseWorkspaceViews';

describe('Warehouse Workflow 2 Integration (GRN -> QMS Release -> Inventory & Transfers)', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_ENABLE_DEMO_MOCK', 'false');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
  });

  it('mounts all WarehouseWorkspaceViews cleanly without hardcoded fallback records', () => {
    const wrap = (node: React.ReactNode) =>
      renderToStaticMarkup(
        <RouterProvider>
          <AuthProvider>{node}</AuthProvider>
        </RouterProvider>,
      );

    const cmdHtml = wrap(<WarehouseCommandCenterView />);
    expect(cmdHtml).toContain('Warehouse Command Center');
    expect(cmdHtml).not.toContain('OLED Display Module');

    const grnHtml = wrap(<MaterialReceivingGRNView />);
    expect(grnHtml).toContain('Material Receiving &amp; GRN');
    expect(grnHtml).not.toContain('GRN-2026-301');

    const invHtml = wrap(<WarehouseInventoryView />);
    expect(invHtml).toContain('Inventory &amp; Stock Management');

    const trfHtml = wrap(<WarehouseTransfersView />);
    expect(trfHtml).toContain('Warehouse Location &amp; Stock Transfers');
    expect(trfHtml).not.toContain('TRF-501');

    expect(wrap(<MaterialIssueRequestsView />)).toContain('Material Issue &amp; Production Readiness');
    expect(wrap(<StockAuditReconciliationView />)).toContain('Stock Audit &amp; Inventory Reconciliation');
    expect(wrap(<FinishedGoodsReadinessView />)).toContain('Finished Goods &amp; Dispatch Readiness');
    expect(wrap(<InventoryExceptionsAlertsView />)).toContain('Inventory Exceptions &amp; Alerts');
    expect(wrap(<WarehousePerformanceAnalyticsView />)).toContain('Warehouse Performance Analytics');
    expect(wrap(<WarehouseProductionOrdersView />)).toContain('Production Orders &amp; BOM Verification');
  });

  it('calls live inboundApi and inventoryApi endpoints with expected paths, payloads, and idempotency keys', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ items: [], pagination: { total: 0, page: 1, limit: 20, totalPages: 1 } } as any);
    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({} as any);

    await inboundApi.listReceipts({ plantId: 'P01', page: 1, limit: 20 });
    expect(getSpy).toHaveBeenCalledWith('/inbound/receipts', { plant_id: 'P01', page: 1, limit: 20 });

    await inboundApi.listNcrDrafts('P01');
    expect(getSpy).toHaveBeenCalledWith('/inbound/ncr-drafts', { plant_id: 'P01' });

    await inboundApi.getReceiptNcrDraft('GRN-000001');
    expect(getSpy).toHaveBeenCalledWith('/inbound/receipts/GRN-000001/ncr-draft');

    await inboundApi.recordReceipt(
      {
        poId: 'PO-000001',
        plantId: 'P01',
        receivedQty: 100,
        rejectedQty: 5,
        qcResult: 'conditional',
      },
      'idem-grn-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/inbound/receipts',
      {
        poId: 'PO-000001',
        plantId: 'P01',
        receivedQty: 100,
        rejectedQty: 5,
        qcResult: 'conditional',
      },
      'idem-grn-1',
    );

    await inboundApi.releaseQuarantine('GRN-000001', 95, 'idem-qms-1');
    expect(postSpy).toHaveBeenCalledWith(
      '/inbound/receipts/GRN-000001/qms-release',
      { releasedQty: 95 },
      'idem-qms-1',
    );

    await inventoryApi.getSummary('P01', true);
    expect(getSpy).toHaveBeenCalledWith('/inventory/summary', {
      plant_id: 'P01',
      deduct_safety_stock: true,
    });

    await inventoryApi.getTransfers('P01');
    expect(getSpy).toHaveBeenCalledWith('/inventory/transfers', { plant_id: 'P01' });

    await inventoryApi.createTransfer(
      { materialId: 'MAT-001', fromPlant: 'P01', toPlant: 'P02', quantity: 25 },
      'idem-trf-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/inventory/transfers',
      { materialId: 'MAT-001', fromPlant: 'P01', toPlant: 'P02', quantity: 25 },
      'idem-trf-1',
    );

    await inventoryApi.requestTransferExecution('TRF-100', 'idem-trf-req-1');
    expect(postSpy).toHaveBeenCalledWith('/inventory/transfers/TRF-100/request-execution', {}, 'idem-trf-req-1');

    await inventoryApi.dispatchTransfer('TRF-100', 'idem-trf-disp-1');
    expect(postSpy).toHaveBeenCalledWith('/inventory/transfers/TRF-100/dispatch', {}, 'idem-trf-disp-1');

    await inventoryApi.receiveTransfer('TRF-100', { receivedQty: 25 }, 'idem-trf-rec-1');
    expect(postSpy).toHaveBeenCalledWith('/inventory/transfers/TRF-100/receive', { receivedQty: 25 }, 'idem-trf-rec-1');

    await warehouseApi.listProductionOrders('P01');
    expect(getSpy).toHaveBeenCalledWith('/warehouse/production-orders', { plant_id: 'P01' });

    await warehouseApi.issueMaterial({ materialId: 'MAT-001', quantity: 5, plantId: 'P01', workOrderId: 'WO-1' }, 'idem-iss-1');
    expect(postSpy).toHaveBeenCalledWith(
      '/warehouse/material-issues',
      { materialId: 'MAT-001', quantity: 5, plantId: 'P01', workOrderId: 'WO-1' },
      'idem-iss-1',
    );

    await warehouseApi.recordCycleCount({ materialId: 'MAT-001', countedQty: 40, plantId: 'P01' }, 'idem-cc-1');
    expect(postSpy).toHaveBeenCalledWith(
      '/warehouse/cycle-counts',
      { materialId: 'MAT-001', countedQty: 40, plantId: 'P01' },
      'idem-cc-1',
    );

    await warehouseApi.receiveFinishedGoods(
      { materialId: 'MAT-001', quantity: 12, qcResult: 'pass', workOrderId: 'WO-1', plantId: 'P01' },
      'idem-fg-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/warehouse/finished-goods/receive',
      { materialId: 'MAT-001', quantity: 12, qcResult: 'pass', workOrderId: 'WO-1', plantId: 'P01' },
      'idem-fg-1',
    );

    await warehouseApi.recordScrap(
      { materialId: 'MAT-001', quantity: 2, sourceBucket: 'on_hand', reason: 'Line defect', plantId: 'P01' },
      'idem-scrap-1',
    );
    expect(postSpy).toHaveBeenCalledWith(
      '/warehouse/scrap',
      { materialId: 'MAT-001', quantity: 2, sourceBucket: 'on_hand', reason: 'Line defect', plantId: 'P01' },
      'idem-scrap-1',
    );

    await procurementApi.listContracts('P01');
    expect(getSpy).toHaveBeenCalledWith('/procurement/contracts', { plant_id: 'P01' });
  });
});
