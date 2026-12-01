import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import type { IncomingMessage, ServerResponse } from 'node:http';
import { RelationalDataStore } from './data/DataStore.ts';
import { PlatformService } from './services/PlatformService.ts';
import { createApiHandler } from './router.ts';

const store = new RelationalDataStore();
store.loadAll();
const service = new PlatformService(store);
const handler = createApiHandler(service, store);

async function invokeHandler(
  method: string,
  url: string,
  headers: Record<string, string> = {},
  body?: unknown
): Promise<{ status: number; json: any }> {
  const payload = body !== undefined ? JSON.stringify(body) : '';
  const req = Readable.from(payload ? [Buffer.from(payload)] : []) as unknown as IncomingMessage;
  req.method = method;
  req.url = url;
  req.headers = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));

  let statusCode = 200;
  let rawBody = '';
  const res = {
    writeHead(status: number) {
      statusCode = status;
      return this;
    },
    end(chunk?: string | Buffer) {
      if (chunk) rawBody += chunk.toString();
      return this;
    },
  } as unknown as ServerResponse;

  await handler(req, res);
  return {
    status: statusCode,
    json: rawBody ? JSON.parse(rawBody) : null,
  };
}

describe('94-Table Relational Data Engine & Backend API', () => {
  it('ingests all 94 CSV tables from supply_chain_agent_data_v1_2_1_aligned', () => {
    const health = service.getHealth();
    assert.equal(health.tablesLoaded, 94);
    assert.ok(health.totalRows > 180000, `Expected >180k rows across 94 tables, got ${health.totalRows}`);
    assert.equal(store.getTable('customer_orders').length, 901);
    assert.equal(store.getTable('rfqs').length, 262);
    assert.equal(store.getTable('approval_requests').length, 3382);
  });

  it('returns Order 360 drilldown with joined customer, items, gates, feasibility, workflows & shipments', async () => {
    const res = await invokeHandler('GET', '/api/v1/orders/SO-000001', {
      'X-Plant-Id': 'P02',
      'X-Dev-Role': 'Order Manager',
    });
    assert.equal(res.status, 200);
    const detail = res.json.data;
    assert.equal(detail.id, 'SO-000001');
    assert.ok(detail.customer !== null);
    assert.ok(detail.items.length >= 1);
    assert.ok(detail.items[0].bomComponentsCount > 0);
    assert.equal(detail.financeGate.status, 'PASS');
    assert.ok(detail.feasibilityPlans.length >= 1);
    assert.ok(detail.workflows.length >= 1);
    assert.ok(detail.shipments.length >= 1);
  });

  it('computes Decision 11 Net Available across real inventory_stock and material_policies', async () => {
    const res = await invokeHandler('GET', '/api/v1/inventory/summary?plant_id=P02', {
      'X-Plant-Id': 'P02',
      'X-Dev-Role': 'Inventory Manager',
    });
    assert.equal(res.status, 200);
    const inv = res.json.data as any[];
    assert.ok(inv.length > 0);
    const mat1 = inv.find((i) => i.materialId === 'MAT-0001');
    assert.ok(mat1 !== undefined);
    const expected =
      mat1.buckets.grossPhysicalOnHand -
      (mat1.buckets.allocated + mat1.buckets.reserved - mat1.buckets.overlappingAllocReserved) -
      (mat1.buckets.blocked + mat1.buckets.qualityHeld + mat1.buckets.damagedOrRejected) -
      mat1.buckets.safetyStock;
    assert.equal(mat1.currentNetAvailable, expected);
  });

  it('enforces optimistic concurrency (409 Conflict), RBAC (403), and idempotency on approval decisions', async () => {
    // 1. Stale version triggers 409 Conflict
    const conflictRes = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-000181/decisions',
      { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Order Commitment Approver' },
      { decision: 'APPROVE', reason: 'Verified', expectedVersion: 999 }
    );
    assert.equal(conflictRes.status, 409);

    // 2. Unauthorized role triggers 403 Forbidden
    const forbiddenRes = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-000181/decisions',
      { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Auditor' },
      { decision: 'APPROVE', reason: 'Test', expectedVersion: 1 }
    );
    assert.equal(forbiddenRes.status, 403);

    // 3. Valid approval succeeds and increments version; idempotency key replays result
    const idemKey = `test-idem-${Date.now()}`;
    const okRes = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-000181/decisions',
      {
        'X-Plant-Id': 'P02',
        'X-Dev-Role': 'Order Commitment Approver',
        'Idempotency-Key': idemKey,
      },
      { decision: 'APPROVE', reason: 'Approved in test', expectedVersion: 1 }
    );
    assert.equal(okRes.status, 200);
    assert.equal(okRes.json.data.status, 'APPROVED');
    assert.equal(okRes.json.data.version, 2);

    // Replay with same Idempotency-Key returns same response without 409
    const replayRes = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-000181/decisions',
      {
        'X-Plant-Id': 'P02',
        'X-Dev-Role': 'Order Commitment Approver',
        'Idempotency-Key': idemKey,
      },
      { decision: 'APPROVE', reason: 'Approved in test', expectedVersion: 1 }
    );
    assert.equal(replayRes.status, 200);
    assert.equal(replayRes.json.data.version, 2);
  });

  it('enforces plant isolation and creates transfer proposals + logs movements', async () => {
    // USR-001 is restricted to P01 in user_plants.csv -> requesting P02 must return 403
    const crossPlantRes = await invokeHandler('GET', '/api/v1/orders', {
      'X-Plant-Id': 'P02',
      'X-Dev-User-Id': 'USR-001',
      'X-Dev-Role': 'Order Manager',
    });
    assert.equal(crossPlantRes.status, 403);

    const trRes = await invokeHandler(
      'POST',
      '/api/v1/inventory/transfers',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Inventory Manager' },
      { materialId: 'MAT-0001', fromPlant: 'P01', toPlant: 'P02', quantity: 500 }
    );
    assert.equal(trRes.status, 201);
    assert.equal(trRes.json.data.status, 'proposed');
    assert.equal(trRes.json.data.quantity, 500);
  });

  it('serves live agent orchestration pipeline counts and enriched order trace payloads', async () => {
    const pipeRes = await invokeHandler('GET', '/api/v1/agent-operations/pipeline?plant_id=P01', {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Supply Chain Manager',
    });
    assert.equal(pipeRes.status, 200);
    assert.equal(pipeRes.json.data.plantId, 'P01');
    assert.equal(pipeRes.json.data.sources.length, 4);
    assert.equal(pipeRes.json.data.specialists.length, 5);
    assert.ok(pipeRes.json.data.triggerCount > 0);
    assert.ok(pipeRes.json.data.auditOutcomes.groundingTotalCount > 0);

    const ordRes = await invokeHandler('GET', '/api/v1/orders/SO-000001', {
      'X-Plant-Id': 'P02',
      'X-Dev-Role': 'Order Manager',
    });
    assert.equal(ordRes.status, 200);
    assert.ok(Array.isArray(ordRes.json.data.inboundMessages));
    assert.ok(Array.isArray(ordRes.json.data.outboundMessages));
    assert.ok(Array.isArray(ordRes.json.data.stockReservations));
  });
});
