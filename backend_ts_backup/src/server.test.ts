import { describe, it, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { Readable } from 'node:stream';
import type { IncomingMessage, ServerResponse } from 'node:http';
import { DatabaseSync } from 'node:sqlite';
import { RelationalDataStore } from './data/DataStore.ts';
import { PersistenceStore } from './data/PersistenceStore.ts';
import { PlatformService } from './services/PlatformService.ts';
import { createApiHandler } from './router.ts';

const suiteTmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'scm-test-suite-'));
const mainDbPath = path.join(suiteTmpDir, 'main.sqlite');
const store = new RelationalDataStore(undefined, mainDbPath);
store.loadAll();
const service = new PlatformService(store);
const handler = createApiHandler(service, store);

after(() => {
  store.close();
  fs.rmSync(suiteTmpDir, { recursive: true, force: true });
});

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

  it('supports end-to-end procurement, exceptions, analytics, delegations, inbound GRN, logistics booking, and admin mutations', async () => {
    // 1. Analytics overview
    const anRes = await invokeHandler('GET', '/api/v1/analytics/overview?plant_id=P01', {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Supply Chain Manager',
    });
    assert.equal(anRes.status, 200);
    assert.ok(anRes.json.data.orders.total > 0);

    // 2. Create RFQ -> Award -> Approve PO
    const rfqRes = await invokeHandler(
      'POST',
      '/api/v1/procurement/rfqs',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Buyer / Procurement User' },
      { materialId: 'MAT-0001', quantity: 500, deadline: '2026-12-30' }
    );
    assert.equal(rfqRes.status, 201);
    const rfqsList = await invokeHandler('GET', '/api/v1/procurement/rfqs?plant_id=P01&limit=1', {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Buyer / Procurement User',
    });
    const newestRfq = rfqsList.json.data.items.find((r: any) => r.id === rfqRes.json.data.id) || rfqsList.json.data.items[0];
    const awdRes = await invokeHandler(
      'POST',
      '/api/v1/procurement/awards',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Buyer / Procurement User' },
      { rfqId: newestRfq.id, quoteId: newestRfq.quotes[0].quoteId, reason: 'Lowest landed cost in test' }
    );
    assert.equal(awdRes.status, 201);
    const poApproveRes = await invokeHandler(
      'POST',
      `/api/v1/procurement/purchase-orders/${awdRes.json.data.poId}/approve`,
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Buyer / Procurement User' }
    );
    assert.equal(poApproveRes.status, 200);
    assert.equal(poApproveRes.json.data.status, 'approved');

    // 3. Inbound GRN creation & Logistics booking approval
    const grnRes = await invokeHandler(
      'POST',
      '/api/v1/inbound/receipts',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Warehouse / Receiving User' },
      { poId: awdRes.json.data.poId, receivedQty: 500, rejectedQty: 0, qcResult: 'conditional' }
    );
    assert.equal(grnRes.status, 201);
    assert.equal(grnRes.json.data.qmsDisposition, 'QUARANTINE');

    const shpRes = await invokeHandler(
      'POST',
      '/api/v1/logistics/shipments/SHP-000001/approve-booking',
      { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Logistics Lead' }
    );
    assert.equal(shpRes.status, 200);
    assert.equal(shpRes.json.data.truckBookingApproved, true);

    // 4. Exceptions & Delegations
    const exList = await invokeHandler('GET', '/api/v1/exceptions?plant_id=P02&limit=1', {
      'X-Plant-Id': 'P02',
      'X-Dev-Role': 'Supply Chain Manager',
    });
    assert.equal(exList.status, 200);
    if (exList.json.data.items.length > 0) {
      const exId = exList.json.data.items[0].exceptionId;
      const exRes = await invokeHandler(
        'POST',
        `/api/v1/exceptions/${exId}/resolve`,
        { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Supply Chain Manager' },
        { reason: 'Verified delivery' }
      );
      assert.equal(exRes.status, 200);
      assert.equal(exRes.json.data.status, 'resolved');
    }

    const dlgRes = await invokeHandler(
      'POST',
      '/api/v1/approvals/delegations',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Level Approver (DoA)' },
      { delegateUserId: 'USR-001', validFrom: '2026-12-01', validTo: '2026-12-10', reason: 'PTO' }
    );
    assert.equal(dlgRes.status, 201);
    assert.equal(dlgRes.json.data.status, 'active');

    // 5. Integrations & Admin user invite
    const intRes = await invokeHandler('GET', '/api/v1/agent-operations/integrations?plant_id=P01', {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Platform Support / Operations',
    });
    assert.equal(intRes.status, 200);
    assert.equal(intRes.json.data.connectors.length, 5);

    const usrRes = await invokeHandler(
      'POST',
      '/api/v1/admin/users',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Platform Administrator' },
      { name: 'Test Planner', email: 'planner@gwc.internal', role: 'Order Manager', plantId: 'P01' }
    );
    assert.equal(usrRes.status, 201);

    // Verify awardsByRfqId array fix: GET /rfqs returns non-null awardDecision matching created award
    const afterAwardRfqs = await invokeHandler('GET', '/api/v1/procurement/rfqs?plant_id=P01&limit=10', {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Buyer / Procurement User',
    });
    const awardedRfq = afterAwardRfqs.json.data.items.find((r: any) => r.id === newestRfq.id);
    assert.ok(awardedRfq !== undefined);
    assert.ok(awardedRfq.awardDecision !== null);
    assert.equal(awardedRfq.awardDecision.awardId, awdRes.json.data.awardId);
    assert.equal(awardedRfq.awardDecision.quoteId, newestRfq.quotes[0].quoteId);
  });

  it('Phase 1 P0: blocks ?plant_id query bypass and cross-plant single-entity reads/mutations with 403', async () => {
    // USR-001 is authorized only for P01. Sending X-Plant-Id: P01 + ?plant_id=P02 must return 403
    const queryBypassOrders = await invokeHandler('GET', '/api/v1/orders?plant_id=P02', {
      'X-Plant-Id': 'P01',
      'X-Dev-User-Id': 'USR-001',
      'X-Dev-Role': 'Order Manager',
    });
    assert.equal(queryBypassOrders.status, 403);

    const queryBypassInv = await invokeHandler('GET', '/api/v1/inventory/summary?plant_id=P02', {
      'X-Plant-Id': 'P01',
      'X-Dev-User-Id': 'USR-001',
      'X-Dev-Role': 'Inventory Manager',
    });
    assert.equal(queryBypassInv.status, 403);

    // Single-entity cross-plant read/mutation checks when header says P01 but entity belongs to P02
    const crossReadOrder = await invokeHandler('GET', '/api/v1/orders/SO-000001', {
      'X-Plant-Id': 'P01',
      'X-Dev-User-Id': 'USR-001',
      'X-Dev-Role': 'Order Manager',
    });
    assert.equal(crossReadOrder.status, 403);

    const crossValidate = await invokeHandler('POST', '/api/v1/orders/SO-000001/validate', {
      'X-Plant-Id': 'P01',
      'X-Dev-User-Id': 'USR-001',
      'X-Dev-Role': 'Order Manager',
    });
    assert.equal(crossValidate.status, 403);

    const crossApproval = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-000181/decisions',
      { 'X-Plant-Id': 'P01', 'X-Dev-User-Id': 'USR-001', 'X-Dev-Role': 'Order Commitment Approver' },
      { decision: 'APPROVE', reason: 'Cross-plant bypass attempt', expectedVersion: 1 }
    );
    assert.equal(crossApproval.status, 403);

    const crossBooking = await invokeHandler('POST', '/api/v1/logistics/shipments/SHP-000001/approve-booking', {
      'X-Plant-Id': 'P01',
      'X-Dev-User-Id': 'USR-001',
      'X-Dev-Role': 'Logistics Lead',
    });
    assert.equal(crossBooking.status, 403);
  });

  it('Phase 1 P0: rolls back staged SQLite & in-memory mutations atomically on transaction failure', () => {
    const initialCount = store.getTable('customer_orders').length;
    const initialVer = store.getVersion('order:SO-000001');

    assert.throws(() => {
      store.runTransaction(
        { tenantId: 'T001', plantId: 'P02', userId: 'USR-TEST', role: 'Order Manager' },
        'ROLLBACK_TEST',
        (tx) => {
          const existing = store.ordersById.get('SO-000001')!;
          tx.upsert('customer_orders', { ...existing, status: 'corrupted_status' }, existing);
          tx.upsert(
            'customer_orders',
            { order_id: 'SO-ROLLBACK-999', customer_id: 'CUS-0001', plant_id: 'P01', status: 'received' },
            null
          );
          tx.bumpVersion('order:SO-000001');
          throw new Error('Injected mid-transaction failure');
        }
      );
    }, /Injected mid-transaction failure/);

    assert.equal(store.getTable('customer_orders').length, initialCount);
    assert.equal(store.ordersById.get('SO-ROLLBACK-999'), undefined);
    assert.notEqual(store.ordersById.get('SO-000001')?.status, 'corrupted_status');
    assert.equal(store.getVersion('order:SO-000001'), initialVer);
  });

  it('Phase 1 P0: persists all mutations, versions, idempotency, and audit log across two separate store instances without touching CSVs', async () => {
    const persistDbPath = path.join(suiteTmpDir, 'restart-persist.sqlite');
    const ordersCsvPath = path.join(store.datasetDir, 'customer_orders.csv');
    const csvBeforeStat = fs.statSync(ordersCsvPath);

    // Boot Instance A
    const storeA = new RelationalDataStore(undefined, persistDbPath);
    storeA.loadAll();
    const serviceA = new PlatformService(storeA);
    const handlerA = createApiHandler(serviceA, storeA);

    const runReq = async (
      h: ReturnType<typeof createApiHandler>,
      method: string,
      url: string,
      headers: Record<string, string>,
      body?: unknown
    ) => {
      const payload = body !== undefined ? JSON.stringify(body) : '';
      const req = Readable.from(payload ? [Buffer.from(payload)] : []) as unknown as IncomingMessage;
      req.method = method;
      req.url = url;
      req.headers = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
      let statusCode = 200;
      let raw = '';
      const res = {
        writeHead(s: number) { statusCode = s; return this; },
        end(c?: string | Buffer) { if (c) raw += c.toString(); return this; },
      } as unknown as ServerResponse;
      await h(req, res);
      return { status: statusCode, json: raw ? JSON.parse(raw) : null };
    };

    const createdOrd = await runReq(
      handlerA,
      'POST',
      '/api/v1/orders',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Order Manager' },
      { customerPoNo: 'PERSIST-PO-777', quantity: 320, plantId: 'P01' }
    );
    assert.equal(createdOrd.status, 201);
    const ordId = createdOrd.json.data.id;

    const valOrd = await runReq(handlerA, 'POST', `/api/v1/orders/${ordId}/validate`, {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Order Manager',
    });
    assert.equal(valOrd.status, 200);

    const idemKey = `idem-persist-${Date.now()}`;
    const decRes = await runReq(
      handlerA,
      'POST',
      '/api/v1/approvals/APR-000181/decisions',
      { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Order Commitment Approver', 'Idempotency-Key': idemKey },
      { decision: 'APPROVE', reason: 'Persisted across restart', expectedVersion: 1 }
    );
    assert.equal(decRes.status, 200);
    assert.equal(decRes.json.data.version, 2);

    const auditCountBeforeClose = storeA.persistence.getAuditEntries(50).length;
    assert.ok(auditCountBeforeClose >= 3);
    storeA.close();

    // Boot Instance B against the exact same SQLite file (simulating full server restart)
    const storeB = new RelationalDataStore(undefined, persistDbPath);
    storeB.loadAll();
    const serviceB = new PlatformService(storeB);
    const handlerB = createApiHandler(serviceB, storeB);

    try {
      // Order & version persisted
      const reloadedOrd = await runReq(handlerB, 'GET', `/api/v1/orders/${ordId}`, {
        'X-Plant-Id': 'P01',
        'X-Dev-Role': 'Order Manager',
      });
      assert.equal(reloadedOrd.status, 200);
      assert.equal(reloadedOrd.json.data.customerPoNo, 'PERSIST-PO-777');
      assert.equal(reloadedOrd.json.data.status, 'confirmed');
      assert.equal(reloadedOrd.json.data.version, 2);

      // Idempotency key survived restart
      const replayAfterRestart = await runReq(
        handlerB,
        'POST',
        '/api/v1/approvals/APR-000181/decisions',
        { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Order Commitment Approver', 'Idempotency-Key': idemKey },
        { decision: 'APPROVE', reason: 'Persisted across restart', expectedVersion: 1 }
      );
      assert.equal(replayAfterRestart.status, 200);
      assert.equal(replayAfterRestart.json.data.version, 2);

      // Stale expectedVersion=1 without idempotency key fails with 409 because version=2 persisted
      const conflictAfterRestart = await runReq(
        handlerB,
        'POST',
        '/api/v1/approvals/APR-000181/decisions',
        { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Order Commitment Approver' },
        { decision: 'REJECT', reason: 'Too late', expectedVersion: 1 }
      );
      assert.equal(conflictAfterRestart.status, 409);

      // Mutation audit log preserved
      assert.ok(storeB.persistence.getAuditEntries(50).length >= auditCountBeforeClose);
    } finally {
      storeB.close();
    }

    // Source CSV remains completely untouched on disk
    const csvAfterStat = fs.statSync(ordersCsvPath);
    assert.equal(csvAfterStat.mtimeMs, csvBeforeStat.mtimeMs);
    assert.equal(csvAfterStat.size, csvBeforeStat.size);
  });

  it('Phase 1 Remediation P0: enforces strict tenant isolation and rejects unauthorized X-Tenant-Id headers and cross-tenant entities', async () => {
    const tenantDbPath = path.join(suiteTmpDir, `tenant-iso-${Date.now()}.sqlite`);
    const isoStore = new RelationalDataStore(undefined, tenantDbPath);
    isoStore.loadAll();
    const isoService = new PlatformService(isoStore);
    const isoHandler = createApiHandler(isoService, isoStore);

    const runReq = async (
      method: string,
      url: string,
      headers: Record<string, string>,
      body?: unknown
    ) => {
      const payload = body !== undefined ? JSON.stringify(body) : '';
      const req = Readable.from(payload ? [Buffer.from(payload)] : []) as unknown as IncomingMessage;
      req.method = method;
      req.url = url;
      req.headers = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
      let statusCode = 200;
      let raw = '';
      const res = {
        writeHead(s: number) { statusCode = s; return this; },
        end(c?: string | Buffer) { if (c) raw += c.toString(); return this; },
      } as unknown as ServerResponse;
      await isoHandler(req, res);
      return { status: statusCode, json: raw ? JSON.parse(raw) : null };
    };

    try {
      // 1. Even Platform Administrator (system.all) cannot impersonate an unauthorized tenant via X-Tenant-Id
      const badTenantRead = await runReq('GET', '/api/v1/orders', {
        'X-Tenant-Id': 'T999',
        'X-Plant-Id': 'P01',
        'X-Dev-User-Id': 'USR-001',
        'X-Dev-Role': 'Platform Administrator',
      });
      assert.equal(badTenantRead.status, 403);

      const badTenantMutation = await runReq(
        'POST',
        '/api/v1/orders',
        {
          'X-Tenant-Id': 'T002',
          'X-Plant-Id': 'P01',
          'X-Dev-User-Id': 'USR-001',
          'X-Dev-Role': 'Platform Administrator',
        },
        { customerPoNo: 'CROSS-TENANT-PO', quantity: 10, plantId: 'P01' }
      );
      assert.equal(badTenantMutation.status, 403);

      // 2. Seed foreign-tenant rows directly into SQLite/indexes and prove T001 admin cannot read or mutate them
      isoStore.runTransaction(
        { tenantId: 'T002', userId: 'USR-T2', role: 'system_seed', plantId: 'P01' },
        'SEED_T002_TEST',
        (tx) => {
          const orderT2 = {
            order_id: 'SO-T002-01',
            customer_id: 'CUS-0001',
            customer_po_no: 'T2/PO/001',
            source_document_id: 'DOC-T2-1',
            requested_date: '2026-12-28',
            promised_date: '',
            feasibility_status: 'pending',
            total_amount: '50000',
            currency_code: 'INR',
            status: 'received',
            ship_to: 'Mumbai',
            priority: 'normal',
            payment_terms: 'Net 30',
            tenant_id: 'T002',
            plant_id: 'P01',
            created_at: '2026-12-01 00:00:00',
            updated_at: '2026-12-01 00:00:00',
          };
          const aprT2 = {
            approval_id: 'APR-T002-01',
            task_id: 'TSK-T2-1',
            approver_user_id: 'USR-T2',
            subject_type: 'order_promise',
            subject_id: 'SO-T002-01',
            amount: '50000',
            approval_level: 'L1',
            status: 'pending',
            decision_reason: '',
            requested_at: '2026-12-01 00:00:00',
            response_at: '',
            due_at: '2026-12-02 00:00:00',
            tenant_id: 'T002',
            plant_id: 'P01',
            created_at: '2026-12-01 00:00:00',
            updated_at: '2026-12-01 00:00:00',
          };
          const supT2 = {
            supplier_id: 'SUP-T002-01',
            name: 'Foreign Tenant Supplier',
            country: 'IN',
            risk_tier: 'A',
            tenant_id: 'T002',
            plant_id: 'P01',
            created_at: '2026-12-01 00:00:00',
            updated_at: '2026-12-01 00:00:00',
          };
          tx.upsert('customer_orders', orderT2, null);
          tx.setVersion('order:SO-T002-01', 1);
          tx.upsert('approval_requests', aprT2, null);
          tx.setVersion('approval:APR-T002-01', 1);
          tx.upsert('suppliers', supT2, null);
          tx.onAfterCommit(() => {
            isoStore.ordersById.set('SO-T002-01', orderT2);
            isoStore.approvalsById.set('APR-T002-01', aprT2);
            isoStore.suppliersById.set('SUP-T002-01', supT2);
          });
        }
      );

      const adminHeaders = {
        'X-Tenant-Id': 'T001',
        'X-Plant-Id': 'P01',
        'X-Dev-User-Id': 'USR-001',
        'X-Dev-Role': 'Platform Administrator',
      };

      assert.equal((await runReq('GET', '/api/v1/orders/SO-T002-01', adminHeaders)).status, 403);
      assert.equal((await runReq('POST', '/api/v1/orders/SO-T002-01/validate', adminHeaders)).status, 403);
      assert.equal(
        (
          await runReq('POST', '/api/v1/approvals/APR-T002-01/decisions', adminHeaders, {
            decision: 'APPROVE',
            reason: 'Cross-tenant attempt',
            expectedVersion: 1,
          })
        ).status,
        403
      );

      const t1Suppliers = await runReq('GET', '/api/v1/suppliers', adminHeaders);
      assert.equal(t1Suppliers.status, 200);
      assert.ok(!t1Suppliers.json.data.some((s: any) => s.supplier_id === 'SUP-T002-01'));

      const t1Approvals = await runReq('GET', '/api/v1/approvals/department?limit=200', adminHeaders);
      assert.equal(t1Approvals.status, 200);
      assert.ok(!t1Approvals.json.data.items.some((a: any) => a.id === 'APR-T002-01'));

      const t1Admin = await runReq('GET', '/api/v1/admin/overview', adminHeaders);
      assert.equal(t1Admin.status, 200);
      assert.ok(t1Admin.json.data.tenants.every((t: any) => t.tenant_id === 'T001'));
    } finally {
      isoStore.close();
    }
  });

  it('Phase 1 Remediation P0: isolates Idempotency-Key across users/tenants/targets and runs authz before replay', async () => {
    const idemDbPath = path.join(suiteTmpDir, `idem-scope-${Date.now()}.sqlite`);
    const idStore = new RelationalDataStore(undefined, idemDbPath);
    idStore.loadAll();
    const idService = new PlatformService(idStore);
    const idHandler = createApiHandler(idService, idStore);

    const runReq = async (method: string, url: string, headers: Record<string, string>, body?: unknown) => {
      const payload = body !== undefined ? JSON.stringify(body) : '';
      const req = Readable.from(payload ? [Buffer.from(payload)] : []) as unknown as IncomingMessage;
      req.method = method;
      req.url = url;
      req.headers = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
      let statusCode = 200;
      let raw = '';
      const res = {
        writeHead(s: number) { statusCode = s; return this; },
        end(c?: string | Buffer) { if (c) raw += c.toString(); return this; },
      } as unknown as ServerResponse;
      await idHandler(req, res);
      return { status: statusCode, json: raw ? JSON.parse(raw) : null };
    };

    try {
      const sharedKey = `shared-key-${Date.now()}`;
      // USR-006 has both P01 and P02 in user_plants.csv
      const usr6P02 = {
        'X-Tenant-Id': 'T001',
        'X-Plant-Id': 'P02',
        'X-Dev-User-Id': 'USR-006',
        'X-Dev-Role': 'Order Commitment Approver',
        'Idempotency-Key': sharedKey,
      };
      const first = await runReq('POST', '/api/v1/approvals/APR-000181/decisions', usr6P02, {
        decision: 'APPROVE',
        reason: 'USR-006 approved P02 order',
        expectedVersion: 1,
      });
      assert.equal(first.status, 200);
      assert.equal(first.json.data.id, 'APR-000181');
      assert.equal(first.json.data.version, 2);

      // Same key reused by a DIFFERENT user (USR-004, P02) must NOT replay USR-006's response -> hits live v2 vs expected v1 (409)
      const crossUser = await runReq(
        'POST',
        '/api/v1/approvals/APR-000181/decisions',
        {
          'X-Tenant-Id': 'T001',
          'X-Plant-Id': 'P02',
          'X-Dev-User-Id': 'USR-004',
          'X-Dev-Role': 'Order Commitment Approver',
          'Idempotency-Key': sharedKey,
        },
        { decision: 'APPROVE', reason: 'USR-006 approved P02 order', expectedVersion: 1 }
      );
      assert.equal(crossUser.status, 409);

      // Same key used by unauthorized P01-only user (USR-001) on P02 approval must fail authz 403 before replay
      const unauthorizedPlant = await runReq(
        'POST',
        '/api/v1/approvals/APR-000181/decisions',
        {
          'X-Tenant-Id': 'T001',
          'X-Plant-Id': 'P01',
          'X-Dev-User-Id': 'USR-001',
          'X-Dev-Role': 'Order Commitment Approver',
          'Idempotency-Key': sharedKey,
        },
        { decision: 'APPROVE', reason: 'Bypass check', expectedVersion: 1 }
      );
      assert.equal(unauthorizedPlant.status, 403);

      // Same key used with invalid X-Tenant-Id must fail 403 before replay
      const badTenant = await runReq(
        'POST',
        '/api/v1/approvals/APR-000181/decisions',
        {
          'X-Tenant-Id': 'T999',
          'X-Plant-Id': 'P02',
          'X-Dev-User-Id': 'USR-006',
          'X-Dev-Role': 'Order Commitment Approver',
          'Idempotency-Key': sharedKey,
        },
        { decision: 'APPROVE', reason: 'USR-006 approved P02 order', expectedVersion: 1 }
      );
      assert.equal(badTenant.status, 403);

      // Seed a fresh pending P01 approval and verify reusing the SAME key hits a distinct target (not APR-000181 replay)
      idStore.runTransaction({ tenantId: 'T001', plantId: 'P01', userId: 'USR-006', role: 'system_seed' }, 'SEED_PENDING_APR', (tx) => {
        const aprRow = {
          approval_id: 'APR-TEST-P01-DIFF',
          task_id: 'TSK-TEST-1',
          approver_user_id: 'USR-006',
          subject_type: 'order_promise',
          subject_id: 'SO-000002',
          amount: '50000',
          approval_level: 'L1',
          status: 'pending',
          decision_reason: '',
          requested_at: '2026-12-01 00:00:00',
          response_at: '',
          due_at: '2026-12-02 00:00:00',
          tenant_id: 'T001',
          plant_id: 'P01',
          created_at: '2026-12-01 00:00:00',
          updated_at: '2026-12-01 00:00:00',
        };
        tx.upsert('approval_requests', aprRow, null);
        tx.setVersion('approval:APR-TEST-P01-DIFF', 1);
        tx.onAfterCommit(() => {
          idStore.approvalsById.set('APR-TEST-P01-DIFF', idStore.getLiveRow('approval_requests', 'APR-TEST-P01-DIFF') || aprRow);
        });
      });

      // Same key reused by USR-006 on a DIFFERENT approval entity (APR-TEST-P01-DIFF, P01) must NOT replay APR-000181's result
      const diffTarget = await runReq(
        'POST',
        '/api/v1/approvals/APR-TEST-P01-DIFF/decisions',
        {
          'X-Tenant-Id': 'T001',
          'X-Plant-Id': 'P01',
          'X-Dev-User-Id': 'USR-006',
          'X-Dev-Role': 'Order Commitment Approver',
          'Idempotency-Key': sharedKey,
        },
        { decision: 'APPROVE', reason: 'Different entity', expectedVersion: 1 }
      );
      assert.equal(diffTarget.status, 200);
      assert.equal(diffTarget.json.data.id, 'APR-TEST-P01-DIFF');
      assert.equal(diffTarget.json.data.version, 2);

      // Same user/tenant/target/key with a DIFFERENT payload fails with 422 IDEMPOTENCY_PAYLOAD_MISMATCH
      const payloadMismatch = await runReq('POST', '/api/v1/approvals/APR-000181/decisions', usr6P02, {
        decision: 'REJECT',
        reason: 'Changed my mind',
        expectedVersion: 1,
      });
      assert.equal(payloadMismatch.status, 422);
    } finally {
      idStore.close();
    }
  });

  it('Phase 1 Remediation P0: serializes concurrent duplicate idempotency requests so approval executes once', async () => {
    const concDbPath = path.join(suiteTmpDir, `conc-idem-${Date.now()}.sqlite`);
    const concStore = new RelationalDataStore(undefined, concDbPath);
    concStore.loadAll();
    const concService = new PlatformService(concStore);
    const concHandler = createApiHandler(concService, concStore);

    const runReq = async (headers: Record<string, string>, body: unknown) => {
      const payload = JSON.stringify(body);
      const req = Readable.from([Buffer.from(payload)]) as unknown as IncomingMessage;
      req.method = 'POST';
      req.url = '/api/v1/approvals/APR-000181/decisions';
      req.headers = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
      let statusCode = 200;
      let raw = '';
      const res = {
        writeHead(s: number) { statusCode = s; return this; },
        end(c?: string | Buffer) { if (c) raw += c.toString(); return this; },
      } as unknown as ServerResponse;
      await concHandler(req, res);
      return { status: statusCode, json: raw ? JSON.parse(raw) : null };
    };

    try {
      const concKey = `conc-key-${Date.now()}`;
      const headers = {
        'X-Tenant-Id': 'T001',
        'X-Plant-Id': 'P02',
        'X-Dev-User-Id': 'USR-006',
        'X-Dev-Role': 'Order Commitment Approver',
        'Idempotency-Key': concKey,
      };
      const body = { decision: 'APPROVE', reason: 'Concurrent fire test', expectedVersion: 1 };

      const results = await Promise.all([
        runReq(headers, body),
        runReq(headers, body),
        runReq(headers, body),
        runReq(headers, body),
        runReq(headers, body),
      ]);

      for (const r of results) {
        assert.equal(r.status, 200);
        assert.equal(r.json.data.version, 2);
      }

      const decideAudits = concStore.persistence
        .getAuditEntries(50)
        .filter((e) => e.action === 'DECIDE_APPROVAL' && e.pk_id === 'APR-000181');
      assert.equal(decideAudits.length, 1);
    } finally {
      concStore.close();
    }
  });

  it('Phase 1 Remediation P1: fixes createOrder summary counts, scopes /me/notifications, and covers remaining endpoints and branches', async () => {
    // 1. createOrder immediately returns non-zero lineCount and totalUnits
    const createdOrd = await invokeHandler(
      'POST',
      '/api/v1/orders',
      { 'X-Plant-Id': 'P01', 'X-Dev-User-Id': 'USR-001', 'X-Dev-Role': 'Order Manager' },
      { customerPoNo: 'LINE-COUNT-250', quantity: 250, plantId: 'P01' }
    );
    assert.equal(createdOrd.status, 201);
    assert.equal(createdOrd.json.data.lineCount, 1);
    assert.equal(createdOrd.json.data.totalUnits, 250);

    // 2. /me/notifications strictly filters to authenticated user and authorized plant
    const notifUsr4 = await invokeHandler('GET', '/api/v1/me/notifications', {
      'X-Plant-Id': 'P02',
      'X-Dev-User-Id': 'USR-004',
      'X-Dev-Role': 'Procurement Officer',
    });
    assert.equal(notifUsr4.status, 200);
    assert.ok(Array.isArray(notifUsr4.json.data));
    assert.ok(notifUsr4.json.data.length > 0);
    for (const n of notifUsr4.json.data) {
      assert.equal(n.recipient_user_id, 'USR-004');
      assert.equal(n.plant_id, 'P02');
      assert.equal(n.tenant_id, 'T001');
    }

    const notifWrongPlant = await invokeHandler('GET', '/api/v1/me/notifications', {
      'X-Plant-Id': 'P01',
      'X-Dev-User-Id': 'USR-004',
      'X-Dev-Role': 'Procurement Officer',
    });
    assert.equal(notifWrongPlant.status, 403);

    // 3. Previously untested order, inventory, inbound, logistics, delegation, agent retry, and admin routes
    assert.equal(
      (await invokeHandler('GET', '/api/v1/orders?plant_id=P01&limit=5', { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Order Manager' })).status,
      200
    );
    for (const sub of ['workflow', 'feasibility', 'fulfilment', 'commitment']) {
      const subRes = await invokeHandler('GET', `/api/v1/orders/SO-000002/${sub}`, {
        'X-Plant-Id': 'P01',
        'X-Dev-Role': 'Order Manager',
      });
      assert.equal(subRes.status, 200);
    }

    assert.equal(
      (await invokeHandler('GET', '/api/v1/inventory/materials/MAT-0001?plant_id=P01', { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Inventory Manager' })).status,
      200
    );
    assert.equal(
      (await invokeHandler('GET', '/api/v1/inventory/shortages?plant_id=P01', { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Inventory Manager' })).status,
      200
    );
    assert.equal(
      (await invokeHandler('GET', '/api/v1/inventory/ledger?plant_id=P01', { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Inventory Manager' })).status,
      200
    );
    assert.equal(
      (await invokeHandler('GET', '/api/v1/inbound/asns?plant_id=P01', { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Warehouse / Receiving User' })).status,
      200
    );
    assert.equal(
      (await invokeHandler('GET', '/api/v1/logistics/shipments/SHP-000001', { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Logistics Lead' })).status,
      200
    );
    assert.equal(
      (await invokeHandler('GET', '/api/v1/logistics/pod/POD-000001', { 'X-Plant-Id': 'P02', 'X-Dev-Role': 'Logistics Manager' })).status,
      200
    );

    const trExec = await invokeHandler('POST', '/api/v1/inventory/transfers/TRP-000001/request-execution', {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Inventory Manager',
    });
    assert.equal(trExec.status, 200);
    assert.equal(trExec.json.data.status, 'execution_requested');

    const qGrn = await invokeHandler(
      'POST',
      '/api/v1/inbound/receipts',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Warehouse / Receiving User' },
      { poId: 'PO-000002', receivedQty: 150, rejectedQty: 5, qcResult: 'conditional' }
    );
    assert.equal(qGrn.status, 201);
    const qmsRel = await invokeHandler('POST', `/api/v1/inbound/receipts/${qGrn.json.data.id}/qms-release`, {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Supply Chain Manager',
    });
    assert.equal(qmsRel.status, 200);
    assert.equal(qmsRel.json.data.quarantineReleased, true);

    const dlg = await invokeHandler(
      'POST',
      '/api/v1/approvals/delegations',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Level Approver (DoA)' },
      { delegateUserId: 'USR-003', validFrom: '2026-12-01', validTo: '2026-12-05', reason: 'Coverage' }
    );
    assert.equal(dlg.status, 201);
    const delRes = await invokeHandler('DELETE', `/api/v1/approvals/delegations/${dlg.json.data.delegationId}`, {
      'X-Plant-Id': 'P01',
      'X-Dev-Role': 'Level Approver (DoA)',
    });
    assert.equal(delRes.status, 200);
    assert.equal(delRes.json.data.status, 'revoked');

    const retryRes = await invokeHandler('POST', '/api/v1/agent-operations/runs/TSK-000001/retry', {
      'X-Plant-Id': 'P02',
      'X-Dev-Role': 'Platform Support / Operations',
    });
    assert.equal(retryRes.status, 200);
    assert.equal(retryRes.json.data.status, 'completed');

    const roleRes = await invokeHandler(
      'POST',
      '/api/v1/admin/roles/assign',
      { 'X-Plant-Id': 'P01', 'X-Dev-User-Id': 'USR-001', 'X-Dev-Role': 'Platform Administrator' },
      { userId: 'USR-003', role: 'Order Commitment Approver' }
    );
    assert.equal(roleRes.status, 200);
    assert.equal(roleRes.json.data.role, 'Order Commitment Approver');

    const polRes = await invokeHandler(
      'PATCH',
      '/api/v1/admin/policies/POL-0001',
      { 'X-Plant-Id': 'P01', 'X-Dev-User-Id': 'USR-001', 'X-Dev-Role': 'Platform Administrator' },
      { limitAmount: '25000000', active: true }
    );
    assert.equal(polRes.status, 200);
    assert.equal(polRes.json.data.limit_amount, '25000000');

    // 4. decideApproval 422 REASON_REQUIRED, REJECT, REQUEST_INFO, and terminal 409 APPROVAL_ALREADY_DECIDED paths
    store.runTransaction({ tenantId: 'T001', plantId: 'P01', userId: 'USR-001', role: 'system_seed' }, 'SEED_PENDING_BRANCHES', (tx) => {
      for (const id of ['APR-TEST-P01-REJ', 'APR-TEST-P01-INFO']) {
        const aprRow = {
          approval_id: id,
          task_id: 'TSK-TEST-2',
          approver_user_id: 'USR-003',
          subject_type: 'order_promise',
          subject_id: 'SO-000002',
          amount: '50000',
          approval_level: 'L1',
          status: 'pending',
          decision_reason: '',
          requested_at: '2026-12-01 00:00:00',
          response_at: '',
          due_at: '2026-12-02 00:00:00',
          tenant_id: 'T001',
          plant_id: 'P01',
          created_at: '2026-12-01 00:00:00',
          updated_at: '2026-12-01 00:00:00',
        };
        tx.upsert('approval_requests', aprRow, null);
        tx.setVersion(`approval:${id}`, 1);
        tx.onAfterCommit(() => {
          store.approvalsById.set(id, store.getLiveRow('approval_requests', id) || aprRow);
        });
      }
    });

    const missingReason = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-TEST-P01-REJ/decisions',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Order Commitment Approver' },
      { decision: 'REJECT', reason: '   ', expectedVersion: 1 }
    );
    assert.equal(missingReason.status, 422);

    const rejectRes = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-TEST-P01-REJ/decisions',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Order Commitment Approver' },
      { decision: 'REJECT', reason: 'Insufficient margin', expectedVersion: 1 }
    );
    assert.equal(rejectRes.status, 200);
    assert.equal(rejectRes.json.data.status, 'REJECTED');

    const alreadyDecided = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-TEST-P01-REJ/decisions',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Order Commitment Approver' },
      { decision: 'APPROVE', reason: 'Cannot re-decide finalized approval', expectedVersion: 2 }
    );
    assert.equal(alreadyDecided.status, 409);

    const reqInfoRes = await invokeHandler(
      'POST',
      '/api/v1/approvals/APR-TEST-P01-INFO/decisions',
      { 'X-Plant-Id': 'P01', 'X-Dev-Role': 'Order Commitment Approver' },
      { decision: 'REQUEST_INFO', reason: 'Need customer GST schedule', expectedVersion: 1 }
    );
    assert.equal(reqInfoRes.status, 200);
    assert.equal(reqInfoRes.json.data.status, 'INFO_REQUESTED');
  });

  it('Phase 1 Remediation P1: persists RFQ, PO, GRN/QMS, transfer execution, delegation, exception, user role, and policy mutations across restart', async () => {
    const multiDbPath = path.join(suiteTmpDir, `persist-multi-${Date.now()}.sqlite`);
    const storeA = new RelationalDataStore(undefined, multiDbPath);
    storeA.loadAll();
    const handlerA = createApiHandler(new PlatformService(storeA), storeA);

    const runReq = async (
      h: ReturnType<typeof createApiHandler>,
      method: string,
      url: string,
      headers: Record<string, string>,
      body?: unknown
    ) => {
      const payload = body !== undefined ? JSON.stringify(body) : '';
      const req = Readable.from(payload ? [Buffer.from(payload)] : []) as unknown as IncomingMessage;
      req.method = method;
      req.url = url;
      req.headers = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
      let statusCode = 200;
      let raw = '';
      const res = {
        writeHead(s: number) { statusCode = s; return this; },
        end(c?: string | Buffer) { if (c) raw += c.toString(); return this; },
      } as unknown as ServerResponse;
      await h(req, res);
      return { status: statusCode, json: raw ? JSON.parse(raw) : null };
    };

    const p01Admin = { 'X-Plant-Id': 'P01', 'X-Dev-User-Id': 'USR-001', 'X-Dev-Role': 'Platform Administrator' };

    const rfqRes = await runReq(handlerA, 'POST', '/api/v1/procurement/rfqs', p01Admin, {
      materialId: 'MAT-0001',
      quantity: 400,
      deadline: '2026-12-31',
    });
    assert.equal(rfqRes.status, 201);
    const rfqId = rfqRes.json.data.id;

    const rfqList = await runReq(handlerA, 'GET', '/api/v1/procurement/rfqs?plant_id=P01&limit=5', p01Admin);
    const createdRfq = rfqList.json.data.items.find((r: any) => r.id === rfqId);
    const awdRes = await runReq(handlerA, 'POST', '/api/v1/procurement/awards', p01Admin, {
      rfqId,
      quoteId: createdRfq.quotes[0].quoteId,
      reason: 'Persisted award decision',
    });
    assert.equal(awdRes.status, 201);
    const poId = awdRes.json.data.poId;
    assert.equal((await runReq(handlerA, 'POST', `/api/v1/procurement/purchase-orders/${poId}/approve`, p01Admin)).status, 200);

    const grnRes = await runReq(handlerA, 'POST', '/api/v1/inbound/receipts', p01Admin, {
      poId,
      receivedQty: 400,
      rejectedQty: 0,
      qcResult: 'conditional',
    });
    assert.equal(grnRes.status, 201);
    const grnId = grnRes.json.data.id;
    assert.equal((await runReq(handlerA, 'POST', `/api/v1/inbound/receipts/${grnId}/qms-release`, p01Admin)).status, 200);

    const trRes = await runReq(handlerA, 'POST', '/api/v1/inventory/transfers', p01Admin, {
      materialId: 'MAT-0001',
      fromPlant: 'P01',
      toPlant: 'P02',
      quantity: 222,
    });
    assert.equal(trRes.status, 201);
    const transferId = trRes.json.data.transfer_id;
    assert.equal((await runReq(handlerA, 'POST', `/api/v1/inventory/transfers/${transferId}/request-execution`, p01Admin)).status, 200);

    const dlgRes = await runReq(handlerA, 'POST', '/api/v1/approvals/delegations', p01Admin, {
      delegateUserId: 'USR-003',
      validFrom: '2026-12-01',
      validTo: '2026-12-15',
      reason: 'Persist delegation test',
    });
    assert.equal(dlgRes.status, 201);
    const delegationId = dlgRes.json.data.delegationId;
    assert.equal((await runReq(handlerA, 'DELETE', `/api/v1/approvals/delegations/${delegationId}`, p01Admin)).status, 200);

    const exListA = await runReq(handlerA, 'GET', '/api/v1/exceptions?plant_id=P01&limit=1', p01Admin);
    const targetExId = exListA.json.data.items[0]?.exceptionId || null;
    if (targetExId) {
      assert.equal(
        (await runReq(handlerA, 'POST', `/api/v1/exceptions/${targetExId}/resolve`, p01Admin, { reason: 'Persist exception fix' })).status,
        200
      );
    }

    const invUser = await runReq(handlerA, 'POST', '/api/v1/admin/users', p01Admin, {
      name: 'Persist User',
      email: 'persist@gwc.internal',
      role: 'Order Manager',
      plantId: 'P01',
    });
    assert.equal(invUser.status, 201);
    const invitedId = invUser.json.data.user_id;
    assert.equal(
      (await runReq(handlerA, 'POST', '/api/v1/admin/roles/assign', p01Admin, { userId: invitedId, role: 'Supply Chain Manager' })).status,
      200
    );
    assert.equal(
      (await runReq(handlerA, 'PATCH', '/api/v1/admin/policies/POL-0001', p01Admin, { limitAmount: '33000000' })).status,
      200
    );

    storeA.close();

    // Boot fresh Instance B on the exact same SQLite file
    const storeB = new RelationalDataStore(undefined, multiDbPath);
    storeB.loadAll();
    const handlerB = createApiHandler(new PlatformService(storeB), storeB);

    try {
      const rfqB = await runReq(handlerB, 'GET', '/api/v1/procurement/rfqs?plant_id=P01&limit=10', p01Admin);
      const foundRfqB = rfqB.json.data.items.find((r: any) => r.id === rfqId);
      assert.ok(foundRfqB);
      assert.equal(foundRfqB.status, 'AWARDED');
      assert.equal(foundRfqB.linkedPoId, poId);

      const poB = await runReq(handlerB, 'GET', '/api/v1/procurement/purchase-orders?plant_id=P01&limit=500', p01Admin);
      const foundPoB = poB.json.data.items.find((p: any) => p.po_id === poId);
      assert.equal(foundPoB.status, 'approved');

      const grnB = await runReq(handlerB, 'GET', '/api/v1/inbound/receipts?plant_id=P01&limit=500', p01Admin);
      const foundGrnB = grnB.json.data.items.find((g: any) => g.id === grnId);
      assert.equal(foundGrnB.status, 'accepted');

      if (targetExId) {
        const exB = await runReq(handlerB, 'GET', '/api/v1/exceptions?plant_id=P01&limit=50', p01Admin);
        const foundExB = exB.json.data.items.find((e: any) => e.exceptionId === targetExId);
        assert.equal(foundExB.status, 'resolved');
      }

      const trB = await runReq(handlerB, 'GET', '/api/v1/inventory/transfers?plant_id=P01', p01Admin);
      const foundTrB = trB.json.data.find((t: any) => t.transfer_id === transferId);
      assert.equal(foundTrB.status, 'execution_requested');

      const dlgB = await runReq(handlerB, 'GET', '/api/v1/approvals/delegations?plant_id=P01', p01Admin);
      const foundDlgB = dlgB.json.data.find((d: any) => d.delegationId === delegationId);
      assert.equal(foundDlgB.status, 'revoked');

      const adminB = await runReq(handlerB, 'GET', '/api/v1/admin/overview', p01Admin);
      const foundUserB = adminB.json.data.users.find((u: any) => u.user_id === invitedId);
      assert.equal(foundUserB.role, 'Supply Chain Manager');
      const foundPolB = adminB.json.data.policies.find((p: any) => p.rule_id === 'POL-0001');
      assert.equal(foundPolB.limit_amount, '33000000');
    } finally {
      storeB.close();
    }
  });

  it('Hardening P0: enforces composite user_plants PK across tenants, rejects unknown users, and isolates empty tenant_id records vs global reference rows', async () => {
    const hardDbPath = path.join(suiteTmpDir, `hardening-mt-${Date.now()}.sqlite`);
    const hStoreA = new RelationalDataStore(undefined, hardDbPath);
    hStoreA.loadAll();

    try {
      // Seed T002 tenant, T002 plant P01, multi-tenant user USR-MULTI sharing P01 across T001 & T002,
      // and empty/blank tenant_id records + genuine GLOBAL currency reference row.
      hStoreA.runTransaction(
        { tenantId: 'T002', userId: 'SYSTEM', role: 'system_seed', plantId: 'P01' },
        'SEED_HARDENING_MT',
        (tx) => {
          tx.upsert(
            'tenants',
            {
              tenant_code: 'TENANT-TWO',
              name: 'Tenant Two',
              status: 'active',
              isolation_mode: 'shared_rls',
              configuration_ref: '',
              tenant_id: 'T002',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          tx.upsert(
            'plants',
            {
              plant_id: 'P03',
              name: 'Pune Plant T002',
              state: 'MH',
              tenant_id: 'T002',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          tx.upsert(
            'users_and_roles',
            {
              user_id: 'USR-MULTI',
              name: 'Multi Tenant User',
              email: 'multi@gwc.example',
              role: 'Order Manager',
              is_active: 'True',
              tenant_id: 'T001',
              plant_id: '',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          // Same user_id + SAME plant_id ('P01') across T001 and T002 must coexist cleanly
          tx.upsert(
            'user_plants',
            {
              user_id: 'USR-MULTI',
              tenant_id: 'T001',
              plant_id: 'P01',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          tx.upsert(
            'user_plants',
            {
              user_id: 'USR-MULTI',
              tenant_id: 'T002',
              plant_id: 'P01',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          // Tenant-owned rows with MISSING / EMPTY tenant_id must NOT be visible to T001 or any tenant
          tx.upsert(
            'customer_orders',
            {
              order_id: 'SO-EMPTY-T',
              customer_id: 'CUS-0001',
              customer_po_no: 'EMPTY-TENANT-PO',
              source_document_id: 'DOC-EMPTY-1',
              requested_date: '2026-12-28',
              promised_date: '',
              feasibility_status: 'pending',
              total_amount: '10000',
              currency_code: 'INR',
              status: 'received',
              ship_to: 'Chennai',
              priority: 'normal',
              payment_terms: 'Net 30',
              tenant_id: '',
              plant_id: 'P01',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          tx.upsert(
            'approval_requests',
            {
              approval_id: 'APR-EMPTY-T',
              task_id: 'TSK-EMPTY-1',
              approver_user_id: 'USR-001',
              subject_type: 'order_promise',
              subject_id: 'SO-EMPTY-T',
              amount: '10000',
              approval_level: 'L1',
              status: 'pending',
              decision_reason: '',
              requested_at: '2026-12-01 00:00:00',
              response_at: '',
              due_at: '2026-12-02 00:00:00',
              tenant_id: '',
              plant_id: 'P01',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          tx.upsert(
            'suppliers',
            {
              supplier_id: 'SUP-EMPTY-T',
              name: 'Unassigned Tenant Supplier',
              country: 'IN',
              risk_tier: 'A',
              tenant_id: '',
              plant_id: 'P01',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          tx.upsert(
            'policy_rules',
            {
              rule_id: 'POL-EMPTY-T',
              action: 'po_approval',
              limit_amount: '999',
              approver_role: 'plant_head',
              active: 'True',
              tenant_id: '',
              plant_id: 'P01',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          // Explicit global reference entry vs unassigned broken currency entry
          tx.upsert(
            'currencies',
            {
              currency_code: 'GLB_USD',
              name: 'Global Reference USD',
              rate_to_inr: '84',
              tenant_id: 'GLOBAL',
              plant_id: '',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
          tx.upsert(
            'currencies',
            {
              currency_code: 'ORPHAN_CUR',
              name: 'Broken Empty Tenant Currency',
              rate_to_inr: '1',
              tenant_id: '',
              plant_id: '',
              created_at: '2026-12-01 00:00:00',
              updated_at: '2026-12-01 00:00:00',
            },
            null
          );
        }
      );
    } finally {
      hStoreA.close();
    }

    // Reopen across restart to prove both user_plants rows coexist in SQLite and indexes
    const hStoreB = new RelationalDataStore(undefined, hardDbPath);
    hStoreB.loadAll();
    const hServiceB = new PlatformService(hStoreB);
    const hHandlerB = createApiHandler(hServiceB, hStoreB);

    const runReq = async (method: string, url: string, headers: Record<string, string>, body?: unknown) => {
      const payload = body !== undefined ? JSON.stringify(body) : '';
      const req = Readable.from(payload ? [Buffer.from(payload)] : []) as unknown as IncomingMessage;
      req.method = method;
      req.url = url;
      req.headers = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
      let statusCode = 200;
      let raw = '';
      const res = {
        writeHead(s: number) { statusCode = s; return this; },
        end(c?: string | Buffer) { if (c) raw += c.toString(); return this; },
      } as unknown as ServerResponse;
      await hHandlerB(req, res);
      return { status: statusCode, json: raw ? JSON.parse(raw) : null };
    };

    try {
      // 1. Both (USR-MULTI, T001, P01) and (USR-MULTI, T002, P01) survived without overwriting each other
      assert.deepEqual(hStoreB.getUserPlants('USR-MULTI', 'T001'), ['P01']);
      assert.deepEqual(hStoreB.getUserPlants('USR-MULTI', 'T002'), ['P01']);

      const meT1 = await runReq('GET', '/api/v1/me', {
        'X-Tenant-Id': 'T001',
        'X-Plant-Id': 'P01',
        'X-Dev-User-Id': 'USR-MULTI',
        'X-Dev-Role': 'Order Manager',
      });
      assert.equal(meT1.status, 200);
      assert.deepEqual(meT1.json.data.allowedTenants.sort(), ['T001', 'T002']);

      const meT2 = await runReq('GET', '/api/v1/me', {
        'X-Tenant-Id': 'T002',
        'X-Plant-Id': 'P01',
        'X-Dev-User-Id': 'USR-MULTI',
        'X-Dev-Role': 'Order Manager',
      });
      assert.equal(meT2.status, 200);
      assert.equal(meT2.json.data.tenantId, 'T002');
      assert.deepEqual(meT2.json.data.allowedPlants, ['P01']);

      // USR-MULTI does NOT have access to T002 P02 or T999
      assert.equal(
        (
          await runReq('GET', '/api/v1/orders', {
            'X-Tenant-Id': 'T002',
            'X-Plant-Id': 'P02',
            'X-Dev-User-Id': 'USR-MULTI',
            'X-Dev-Role': 'Order Manager',
          })
        ).status,
        403
      );

      // 2. Unknown user MUST be rejected with 403 (even with Platform Administrator header!)
      const unknownUserRes = await runReq('GET', '/api/v1/orders', {
        'X-Tenant-Id': 'T001',
        'X-Plant-Id': 'P01',
        'X-Dev-User-Id': 'USR-UNKNOWN-999',
        'X-Dev-Role': 'Platform Administrator',
      });
      assert.equal(unknownUserRes.status, 403);
      assert.equal(unknownUserRes.json.error.code, 'USER_TENANT_FORBIDDEN');

      // Controlled dev persona USR-06 still works for P01 (T001) and is blocked on P02 (403) and T002 (403)
      assert.equal(
        (
          await runReq('GET', '/api/v1/inventory/summary', {
            'X-Tenant-Id': 'T001',
            'X-Plant-Id': 'P01',
            'X-Dev-User-Id': 'USR-06',
            'X-Dev-Role': 'Warehouse / Receiving User',
          })
        ).status,
        200
      );
      assert.equal(
        (
          await runReq('GET', '/api/v1/inventory/summary', {
            'X-Tenant-Id': 'T001',
            'X-Plant-Id': 'P02',
            'X-Dev-User-Id': 'USR-06',
            'X-Dev-Role': 'Warehouse / Receiving User',
          })
        ).status,
        403
      );
      assert.equal(
        (
          await runReq('GET', '/api/v1/inventory/summary', {
            'X-Tenant-Id': 'T002',
            'X-Plant-Id': 'P01',
            'X-Dev-User-Id': 'USR-06',
            'X-Dev-Role': 'Warehouse / Receiving User',
          })
        ).status,
        403
      );

      // 3. Empty tenant_id tenant-owned rows are blocked from T001 lists AND single-entity access (403)
      const p01Admin = {
        'X-Tenant-Id': 'T001',
        'X-Plant-Id': 'P01',
        'X-Dev-User-Id': 'USR-001',
        'X-Dev-Role': 'Platform Administrator',
      };
      assert.equal((await runReq('GET', '/api/v1/orders/SO-EMPTY-T', p01Admin)).status, 403);
      assert.equal(
        (
          await runReq('POST', '/api/v1/approvals/APR-EMPTY-T/decisions', p01Admin, {
            decision: 'APPROVE',
            reason: 'Test',
            expectedVersion: 1,
          })
        ).status,
        403
      );
      assert.equal(
        (await runReq('PATCH', '/api/v1/admin/policies/POL-EMPTY-T', p01Admin, { active: false })).status,
        403
      );

      const t1Orders = await runReq('GET', '/api/v1/orders?search=EMPTY-TENANT-PO&limit=50', p01Admin);
      assert.equal(t1Orders.json.data.items.some((o: any) => o.id === 'SO-EMPTY-T'), false);

      const t1Suppliers = await runReq('GET', '/api/v1/suppliers', p01Admin);
      assert.equal(t1Suppliers.json.data.some((s: any) => s.supplier_id === 'SUP-EMPTY-T'), false);

      const t1Admin = await runReq('GET', '/api/v1/admin/overview', p01Admin);
      assert.equal(t1Admin.json.data.policies.some((p: any) => p.rule_id === 'POL-EMPTY-T'), false);

      const t1Approvals = await runReq('GET', '/api/v1/approvals/department?limit=200', p01Admin);
      assert.equal(t1Approvals.json.data.items.some((a: any) => a.id === 'APR-EMPTY-T'), false);

      // 4. Genuine GLOBAL reference entries are visible across tenants; blank-tenant entries are excluded
      const curT1 = hServiceB.getReferenceCatalog('currencies', {
        tenantId: 'T001',
        allowedTenants: ['T001'],
        plantId: null,
        userId: 'USR-001',
        role: 'Platform Administrator',
        permissions: ['system.all'],
        allowedPlants: ['P01'],
      });
      const curT2 = hServiceB.getReferenceCatalog('currencies', {
        tenantId: 'T002',
        allowedTenants: ['T002'],
        plantId: null,
        userId: 'USR-MULTI',
        role: 'Order Manager',
        permissions: ['order.view'],
        allowedPlants: ['P01'],
      });
      assert.ok(curT1.some((c) => c.currency_code === 'GLB_USD'));
      assert.ok(curT2.some((c) => c.currency_code === 'GLB_USD'));
      assert.equal(curT1.some((c) => c.currency_code === 'ORPHAN_CUR'), false);
      assert.equal(curT2.some((c) => c.currency_code === 'ORPHAN_CUR'), false);
    } finally {
      hStoreB.close();
    }
  });

  it('Hardening P1: migrates legacy 2-part user_plants & pre-remediation idempotency safely and prevents non-versioned duplicate execution on retry', async () => {
    const migDbPath = path.join(suiteTmpDir, `mig-safety-${Date.now()}.sqlite`);
    // 1. Create a pre-remediation SQLite DB with legacy 2-part user_plants pk_id and legacy idempotency_records schema
    const legacySetup = new RelationalDataStore(undefined, migDbPath);
    legacySetup.loadAll();
    // Execute a legacy DECIDE_APPROVAL as USR-006 on APR-000181 so audit_log has ownership history
    legacySetup.runTransaction(
      { tenantId: 'T001', plantId: 'P02', userId: 'USR-006', role: 'Order Commitment Approver' },
      'DECIDE_APPROVAL',
      (tx) => {
        const apr = legacySetup.approvalsById.get('APR-000181')!;
        tx.upsert('approval_requests', { ...apr, status: 'approved', decision_reason: 'Pre-upgrade approval' }, apr);
        tx.bumpVersion('approval:APR-000181');
      }
    );
    legacySetup.close();

    // Downgrade idempotency_records and user_plants pk_ids on disk to exact pre-remediation schema/shape
    const rawDb = new DatabaseSync(migDbPath);
    rawDb.exec(`
      DROP TABLE idempotency_records;
      CREATE TABLE idempotency_records (
        idempotency_key TEXT PRIMARY KEY,
        request_hash TEXT NOT NULL,
        status_code INTEGER NOT NULL,
        response_json TEXT NOT NULL,
        created_at TEXT NOT NULL
      );
    `);
    rawDb
      .prepare('INSERT INTO idempotency_records VALUES (?, ?, ?, ?, ?)')
      .run(
        'legacy-key-apr',
        '',
        200,
        JSON.stringify({ id: 'APR-000181', status: 'APPROVED', decisionReason: 'Pre-upgrade approval', responseAt: '2026-12-01', version: 2 }),
        '2026-12-01T00:00:00Z'
      );
    rawDb
      .prepare('INSERT INTO idempotency_records VALUES (?, ?, ?, ?, ?)')
      .run('legacy-orphan-key', '', 200, JSON.stringify({ id: 'SO-NO-AUDIT', status: 'RECEIVED' }), '2026-12-01T00:00:00Z');
    // Force legacy 2-part pk_id on user_plants row for USR-001:P01
    rawDb
      .prepare("UPDATE runtime_rows SET pk_id = 'USR-001:P01' WHERE table_name = 'user_plants' AND pk_id = 'USR-001:T001:P01'")
      .run();
    rawDb.close();

    // 2. Open migrated DB with new RelationalDataStore + PersistenceStore
    const migStore = new RelationalDataStore(undefined, migDbPath);
    migStore.loadAll();
    const migService = new PlatformService(migStore);
    const migHandler = createApiHandler(migService, migStore);

    const runReq = async (method: string, url: string, headers: Record<string, string>, body?: unknown) => {
      const payload = body !== undefined ? JSON.stringify(body) : '';
      const req = Readable.from(payload ? [Buffer.from(payload)] : []) as unknown as IncomingMessage;
      req.method = method;
      req.url = url;
      req.headers = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
      let statusCode = 200;
      let raw = '';
      const res = {
        writeHead(s: number) { statusCode = s; return this; },
        end(c?: string | Buffer) { if (c) raw += c.toString(); return this; },
      } as unknown as ServerResponse;
      await migHandler(req, res);
      return { status: statusCode, json: raw ? JSON.parse(raw) : null };
    };

    try {
      // Legacy 2-part user_plants pk_id upgraded non-destructively to 3-part key
      assert.deepEqual(migStore.getUserPlants('USR-001', 'T001'), ['P01']);
      const inspectDb = new DatabaseSync(migDbPath, { readOnly: true });
      const pkCheck = inspectDb
        .prepare("SELECT pk_id FROM runtime_rows WHERE table_name = 'user_plants' AND pk_id = 'USR-001:T001:P01'")
        .get();
      const archivedOrphan = inspectDb
        .prepare("SELECT raw_key FROM legacy_idempotency_archive WHERE raw_key = 'legacy-orphan-key'")
        .get();
      inspectDb.close();
      assert.ok(pkCheck);
      assert.ok(archivedOrphan);

      // Attributed legacy key replays ONLY for owning actor (USR-006, T001, APR-000181) with matching decision
      const ownerReplay = await runReq(
        'POST',
        '/api/v1/approvals/APR-000181/decisions',
        {
          'X-Tenant-Id': 'T001',
          'X-Plant-Id': 'P02',
          'X-Dev-User-Id': 'USR-006',
          'X-Dev-Role': 'Order Commitment Approver',
          'Idempotency-Key': 'legacy-key-apr',
        },
        { decision: 'APPROVE', reason: 'Pre-upgrade approval', expectedVersion: 1 }
      );
      assert.equal(ownerReplay.status, 200);
      assert.equal(ownerReplay.json.data.version, 2);

      // Same legacy key with conflicting REJECT decision triggers 422 mismatch
      const conflictDecision = await runReq(
        'POST',
        '/api/v1/approvals/APR-000181/decisions',
        {
          'X-Tenant-Id': 'T001',
          'X-Plant-Id': 'P02',
          'X-Dev-User-Id': 'USR-006',
          'X-Dev-Role': 'Order Commitment Approver',
          'Idempotency-Key': 'legacy-key-apr',
        },
        { decision: 'REJECT', reason: 'Changed', expectedVersion: 1 }
      );
      assert.equal(conflictDecision.status, 422);

      // Different user (USR-004) retrying legacy key is NOT replayed (hits 409) & terminal approval cannot execute even at expectedVersion=2
      const otherUserRetry = await runReq(
        'POST',
        '/api/v1/approvals/APR-000181/decisions',
        {
          'X-Tenant-Id': 'T001',
          'X-Plant-Id': 'P02',
          'X-Dev-User-Id': 'USR-004',
          'X-Dev-Role': 'Order Commitment Approver',
          'Idempotency-Key': 'legacy-key-apr',
        },
        { decision: 'REJECT', reason: 'Attempt re-decision', expectedVersion: 2 }
      );
      assert.equal(otherUserRetry.status, 409);

      // Non-versioned retry safety WITHOUT cached idempotency key:
      // 1) createAwardDecision cannot create duplicate awards/POs on retry
      const p01Buyer = { 'X-Plant-Id': 'P01', 'X-Dev-User-Id': 'USR-003', 'X-Dev-Role': 'Buyer / Procurement User' };
      const rfqRes = await runReq('POST', '/api/v1/procurement/rfqs', p01Buyer, {
        materialId: 'MAT-0001',
        quantity: 100,
        deadline: '2026-12-31',
      });
      const rfqId = rfqRes.json.data.id;
      const rfqList = await runReq('GET', '/api/v1/procurement/rfqs?plant_id=P01&limit=5', p01Buyer);
      const quoteId = rfqList.json.data.items.find((r: any) => r.id === rfqId).quotes[0].quoteId;

      const poCountBefore = migStore.getTable('purchase_orders').length;
      const firstAward = await runReq('POST', '/api/v1/procurement/awards', p01Buyer, { rfqId, quoteId, reason: 'First' });
      assert.equal(firstAward.status, 201);
      const duplicateAwardNoKey = await runReq('POST', '/api/v1/procurement/awards', p01Buyer, { rfqId, quoteId, reason: 'Retry' });
      assert.equal(duplicateAwardNoKey.status, 409);
      assert.equal(migStore.getTable('purchase_orders').length, poCountBefore + 1);

      // 2) releaseQuarantine retried twice must NOT insert duplicate QMS_RELEASE_TO_USABLE movements
      const p01Mgr = { 'X-Plant-Id': 'P01', 'X-Dev-User-Id': 'USR-001', 'X-Dev-Role': 'Supply Chain Manager' };
      const p01Wh = { 'X-Plant-Id': 'P01', 'X-Dev-User-Id': 'USR-001', 'X-Dev-Role': 'Warehouse / Receiving User' };
      const grnCreated = await runReq('POST', '/api/v1/inbound/receipts', p01Wh, {
        poId: firstAward.json.data.poId,
        receivedQty: 100,
        qcResult: 'conditional',
      });
      const grnId = grnCreated.json.data.id;
      const movBefore = migStore.getTable('inventory_movements').length;
      const rel1 = await runReq('POST', `/api/v1/inbound/receipts/${grnId}/qms-release`, p01Mgr);
      assert.equal(rel1.status, 200);
      assert.equal(migStore.getTable('inventory_movements').length, movBefore + 1);
      const rel2 = await runReq('POST', `/api/v1/inbound/receipts/${grnId}/qms-release`, p01Mgr);
      assert.equal(rel2.status, 200);
      assert.equal(rel2.json.data.alreadyReleased, true);
      assert.equal(migStore.getTable('inventory_movements').length, movBefore + 1);

      // 3) resolveException retried does NOT duplicate [Resolution: ...] annotation
      const exList = await runReq('GET', '/api/v1/exceptions?plant_id=P01&limit=1', p01Mgr);
      const exId = exList.json.data.items[0].exceptionId;
      const res1 = await runReq('POST', `/api/v1/exceptions/${exId}/resolve`, p01Mgr, { reason: 'Done once' });
      const res2 = await runReq('POST', `/api/v1/exceptions/${exId}/resolve`, p01Mgr, { reason: 'Done once' });
      assert.equal(res1.status, 200);
      assert.equal(res2.status, 200);
      assert.equal(res2.json.data.recommendation, res1.json.data.recommendation);
    } finally {
      migStore.close();
    }
  });
});
