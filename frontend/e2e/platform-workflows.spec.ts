import { expect, test, type Page } from '@playwright/test';

async function setupMockApi(
  page: Page,
  options: {
    role?: string;
    permissions?: string[];
  } = {},
) {
  const role = options.role ?? 'Supply Chain Manager';
  const permissions = options.permissions ?? ['system.all'];

  const cycleCounts = [
    {
      countId: 'CNT-00001',
      materialId: 'MAT-0001',
      materialName: 'Copper Busbar',
      uom: 'PC',
      locationId: 'LOC-W01-ESD',
      lotId: '',
      plantId: 'P01',
      systemQty: 100,
      countedQty: 100,
      varianceQty: 0,
      adjustmentMovementId: null,
      reconciliationStatus: 'MATCHED',
      countedBy: 'USR-05',
      countDate: '2026-12-08',
    },
  ];

  const rfqQuotes = [
    {
      quoteId: 'QT-000001',
      supplierId: 'SUP-001',
      supplierName: 'Apex Alloys',
      supplierCountry: 'IN',
      unitPriceInr: 585,
      freightInr: 3.5,
      landedCostInr: 588.5,
      leadTimeDays: 5,
      qualityRating: 96,
      esgScore: 88,
      isRecommended: true,
    },
  ];

  await page.route('**/auth/me', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        configured: true,
        authenticated: true,
        user: { sub: 'auth0|e2e', name: 'E2E Tester', email: 'e2e@platform.local' },
        scmUser: {
          provisioned: true,
          userId: 'USR-E2E',
          role,
          tenantId: 'T001',
          allowedPlants: ['P01', 'P02'],
          permissions,
        },
      }),
    });
  });

  await page.route('**/api/v1/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();

    if (path === '/api/v1/me/notifications') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, data: [] }) });
    }

    if (path === '/api/v1/inventory/cycle-counts' && method === 'GET') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          data: {
            items: cycleCounts,
            summary: {
              totalCounts: cycleCounts.length,
              varianceCount: cycleCounts.filter((c) => c.varianceQty !== 0).length,
              unadjustedVarianceCount: cycleCounts.filter((c) => c.varianceQty !== 0 && !c.adjustmentMovementId).length,
              netVarianceQty: cycleCounts.reduce((acc, c) => acc + c.varianceQty, 0),
            },
          },
        }),
      });
    }

    if (path === '/api/v1/inventory/cycle-counts' && method === 'POST') {
      const body = req.postDataJSON() as { materialId: string; locationId: string; countedQty: number };
      const created = {
        countId: 'CNT-00002',
        materialId: body.materialId,
        materialName: 'Copper Busbar',
        uom: 'PC',
        locationId: body.locationId,
        lotId: '',
        plantId: 'P01',
        systemQty: 100,
        countedQty: body.countedQty,
        varianceQty: body.countedQty - 100,
        adjustmentMovementId: null,
        reconciliationStatus: body.countedQty === 100 ? 'MATCHED' : 'PENDING_ERP_RECONCILIATION',
        countedBy: 'USR-E2E',
        countDate: '2026-12-08',
      };
      cycleCounts.unshift(created);
      return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ ok: true, data: created }) });
    }

    if (path === '/api/v1/inventory/forecasts' && method === 'GET') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          data: {
            plantId: 'P01',
            methodology: 'DETERMINISTIC_HYBRID_BOM_ORDER_HISTORICAL',
            items: [
              {
                materialId: 'MAT-0002',
                materialName: 'IGBT Module',
                uom: 'PC',
                historicalConsumptionQty: 40,
                productionBomDemandQty: 200,
                openOrderDemandQty: 180,
                hybridForecastQty: 210,
                onHandQty: 100,
                expectedInboundQty: 50,
                safetyStockQty: 20,
                reorderPointQty: 80,
                leadTimeDays: 7,
                projectedNetPosition: -80,
                recommendedReorderQty: 80,
                riskLevel: 'HIGH',
                assumptions: 'Deterministic hybrid',
              },
            ],
            summary: { materialsEvaluated: 1, highRiskCount: 1, reorderRecommendedCount: 1 },
          },
        }),
      });
    }

    if (path === '/api/v1/procurement/rfqs' && method === 'GET') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          data: {
            items: [
              {
                id: 'RFQ-000100',
                rfqNumber: 'RFQ-000100',
                proposalId: 'PRP-001',
                plantId: 'P01',
                materialId: 'MAT-0001',
                materialName: 'Copper Busbar',
                targetQuantity: 500,
                requiredDate: '2026-12-30',
                status: 'OPEN',
                quotes: rfqQuotes,
                awardDecision: null,
                linkedPoId: null,
              },
            ],
            pagination: { page: 1, limit: 6, total: 1, totalPages: 1 },
          },
        }),
      });
    }

    if (path === '/api/v1/procurement/rfqs/RFQ-000100/quotes' && method === 'POST') {
      const body = req.postDataJSON() as { supplierId: string; unitPrice: number; leadTimeDays: number; freight?: number };
      const landed = Number(body.unitPrice) + Number(body.freight || 0);
      const q = {
        quoteId: 'QT-000002',
        supplierId: body.supplierId,
        supplierName: 'Vertex Metals',
        supplierCountry: 'IN',
        unitPriceInr: body.unitPrice,
        freightInr: body.freight || 0,
        landedCostInr: landed,
        leadTimeDays: body.leadTimeDays,
        qualityRating: 94,
        esgScore: 85,
        isRecommended: false,
      };
      rfqQuotes.push(q);
      return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ ok: true, data: { ...q, landedCost: landed } }) });
    }

    if (path === '/api/v1/production/readiness' && method === 'GET') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          data: {
            workCenters: [{ work_center_id: 'WC-01', name: 'SMT Line 1', daily_capacity: '500', plant_id: 'P01' }],
            workOrders: [{ pwo_id: 'PWO-2001', order_id: 'SO-1001', bom_id: 'BOM-01', target_date: '2026-12-15', status: 'in_progress', quantity: '200', plant_id: 'P01' }],
            workCenterSummary: { workCenterCount: 1, totalDailyCapacity: 500, activeWorkOrders: 1, openShortageImpacts: 1 },
            shortageImpacts: [
              {
                alertId: 'ALT-001',
                materialId: 'MAT-0002',
                materialName: 'IGBT Module',
                deficitQuantity: 45,
                shortageDate: '2026-12-12',
                affectedOrderIds: ['SO-1001'],
                affectedWorkOrderIds: ['PWO-2001'],
                plantId: 'P01',
              },
            ],
          },
        }),
      });
    }

    if (path === '/api/v1/orders' && method === 'GET') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          data: {
            items: [
              {
                id: 'SO-1001',
                orderNumber: 'SO-1001',
                customerId: 'CUST-001',
                customerName: 'VoltGrid Systems',
                customerPoNo: 'PO-VG-1001',
                plantId: 'P01',
                shipTo: 'Pune Plant 1',
                priority: 'HIGH',
                paymentTerms: 'Net 30',
                status: 'confirmed',
                feasibilityStatus: 'PASS',
                financeStatus: 'PASS',
                requestedDate: '2026-12-20',
                promisedDate: '2026-12-20',
                currency: 'INR',
                totalAmount: 150000,
                totalUnits: 100,
                lineCount: 1,
                shortageCount: 0,
                createdAt: '2026-12-08',
                updatedAt: '2026-12-08',
                version: 1,
              },
            ],
            pagination: { page: 1, limit: 25, total: 1, totalPages: 1 },
          },
        }),
      });
    }

    if (path === '/api/v1/returns' && method === 'GET') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          data: {
            items: [
              {
                rmaId: 'RMA-000001',
                returnType: 'customer_return',
                orderId: 'SO-1001',
                status: 'requested',
                reasonCode: 'DAMAGED_IN_TRANSIT',
                plantId: 'P01',
                createdAt: '2026-12-08',
              },
            ],
            pagination: { page: 1, limit: 25, total: 1, totalPages: 1 },
          },
        }),
      });
    }

    if (path === '/api/v1/inventory/summary' && method === 'GET') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, data: [] }) });
    }

    if (path === '/api/v1/inventory/shortages' && method === 'GET') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, data: [] }) });
    }

    if (path === '/api/v1/agent-live/allocation/scan' && method === 'POST') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, data: { proposals_created: 2 } }),
      });
    }

    if (path === '/api/v1/agent-live/rfq/recommend' && method === 'POST') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, data: { status: 'proposed', rationale: 'Apex Alloys ranked #1 by landed cost & P80 lead time.' } }),
      });
    }

    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, data: {} }) });
  });
}

test.describe('Supply Chain Platform E2E Workflows', () => {
  test('1. Cycle Count viewing and creation', async ({ page }) => {
    await setupMockApi(page);
    await page.goto('/app/inventory/cycle-counts');
    await expect(page.getByText('Physical Cycle Counts & Variances')).toBeVisible();
    await expect(page.getByText('CNT-00001')).toBeVisible();

    await page.getByRole('button', { name: 'Record Physical Count' }).click();
    await page.locator('input[type="number"]').fill('95');
    await page.getByRole('button', { name: 'Save Count' }).click();

    await expect(page.getByText(/Recorded CNT-00002/)).toBeVisible();
    await expect(page.getByText('CNT-00002', { exact: true })).toBeVisible();
  });

  test('2. Demand Forecast viewing', async ({ page }) => {
    await setupMockApi(page);
    await page.goto('/app/inventory/forecasts');
    await expect(page.getByText('Hybrid Demand Planning & Forecasting')).toBeVisible();
    await expect(page.getByText('MAT-0002')).toBeVisible();
    await expect(page.getByText('HIGH', { exact: true })).toBeVisible();
  });

  test('3. RFQ quotation submission and validation', async ({ page }) => {
    await setupMockApi(page);
    await page.goto('/app/procurement/rfqs');
    await expect(page.getByText(/RFQ-000100: Copper Busbar/)).toBeVisible();

    await page.getByRole('button', { name: 'Record Quote' }).click();
    await page.getByRole('button', { name: 'Save Quote' }).click();

    await expect(page.getByText(/Recorded quote QT-000002 for RFQ-000100/)).toBeVisible();
  });

  test('4. Production Readiness shortage-impact visibility (read-only)', async ({ page }) => {
    await setupMockApi(page);
    await page.goto('/app/production/readiness');
    await expect(page.getByText('Production Planning & Readiness')).toBeVisible();
    await expect(page.getByText('Read-Only ERP Integration')).toBeVisible();
    await expect(page.getByText('ALT-001')).toBeVisible();
    await expect(page.getByText('PWO-2001, SO-1001')).toBeVisible();
  });

  test('5. Existing Orders and Returns/RMA views', async ({ page }) => {
    await setupMockApi(page);
    await page.goto('/app/orders');
    await expect(page.getByText('SO-1001')).toBeVisible();

    await page.goto('/app/returns');
    await expect(page.getByText('RMA-000001')).toBeVisible();
  });

  test('6. RBAC: Auditor is read-only on cycle counts and blocked from admin', async ({ page }) => {
    await setupMockApi(page, {
      role: 'Auditor',
      permissions: ['inventory.cycle_count.view', 'inventory.view', 'order.view'],
    });
    await page.goto('/app/inventory/cycle-counts');
    await expect(page.getByText('CNT-00001')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Record Physical Count' })).toHaveCount(0);

    await page.goto('/app/admin');
    await expect(page.getByText(/Access Denied|Restricted/i)).toBeVisible();
  });

  test('7. Agent Integration: manual trigger & live output on Inventory and Procurement', async ({ page }) => {
    await setupMockApi(page);
    await page.goto('/app/inventory');
    await expect(page.getByText('Scarce Material Allocation Agent (AGT-09)')).toBeVisible();
    await page.getByRole('button', { name: 'Run Allocation Scan' }).click();
    await expect(page.getByText(/Allocation scan completed for Plant P01: 2 proposal/)).toBeVisible();

    await page.goto('/app/procurement/rfqs');
    await expect(page.getByText('RFQ Supplier Selection Agent (AGT-11)')).toBeVisible();
    await page.getByRole('button', { name: 'Run Supplier Recommendation' }).click();
    await expect(page.getByText(/Apex Alloys ranked #1 by landed cost/)).toBeVisible();
  });
});
