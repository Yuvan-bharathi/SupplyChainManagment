import type { IncomingMessage, ServerResponse } from 'node:http';
import { RelationalDataStore } from './data/DataStore.ts';
import { PlatformService } from './services/PlatformService.ts';
import { HttpError, resolveRequestContext, assertPermission } from './middleware/context.ts';

function sendJson(res: ServerResponse, status: number, body: unknown) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET, POST, PATCH, PUT, DELETE, OPTIONS',
    'Access-Control-Allow-Headers':
      'Content-Type, Authorization, X-Tenant-Id, X-Plant-Id, X-Dev-User-Id, X-Dev-Role, Idempotency-Key',
  });
  res.end(payload);
}

async function readJsonBody(req: IncomingMessage): Promise<Record<string, any>> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    chunks.push(typeof chunk === 'string' ? Buffer.from(chunk) : chunk);
  }
  const raw = Buffer.concat(chunks).toString('utf-8').trim();
  if (!raw) return {};
  try {
    return JSON.parse(raw);
  } catch {
    throw new HttpError(400, 'INVALID_JSON', 'Request body must be valid JSON.');
  }
}

export function createApiHandler(service: PlatformService, store: RelationalDataStore) {
  return async (req: IncomingMessage, res: ServerResponse) => {
    if (req.method === 'OPTIONS') {
      sendJson(res, 204, null);
      return;
    }

    const method = req.method || 'GET';
    const urlObj = new URL(req.url || '/', 'http://localhost');
    const pathname = urlObj.pathname.replace(/\/+$/, '') || '/';
    const qp = urlObj.searchParams;
    const page = Math.max(1, Number(qp.get('page') || 1));
    const limit = Math.min(200, Math.max(1, Number(qp.get('limit') || 25)));

    try {
      // Public Health & Dataset Diagnostic Endpoints
      if (method === 'GET' && (pathname === '/api/v1/health' || pathname === '/api/v1/system/dataset-health')) {
        sendJson(res, 200, { ok: true, data: service.getHealth() });
        return;
      }

      const ctx = resolveRequestContext(req, store);
      const plantId = qp.get('plant_id') || ctx.plantId;

      // Identity & Workspace
      if (method === 'GET' && pathname === '/api/v1/me') {
        sendJson(res, 200, { ok: true, data: ctx });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/workspaces') {
        sendJson(res, 200, {
          ok: true,
          data: {
            tenantId: ctx.tenantId,
            plants: store.getTable('plants'),
            allowedPlants: ctx.allowedPlants,
          },
        });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/me/notifications') {
        assertPermission(ctx, 'platform.dashboard.view');
        const notes = store.getTable('notifications').slice(-20).reverse();
        sendJson(res, 200, { ok: true, data: notes });
        return;
      }

      // Dashboard
      if (method === 'GET' && pathname === '/api/v1/dashboard') {
        assertPermission(ctx, 'platform.dashboard.view');
        sendJson(res, 200, { ok: true, data: service.getDashboard(plantId) });
        return;
      }

      // Orders
      if (method === 'GET' && pathname === '/api/v1/orders') {
        assertPermission(ctx, 'order.view');
        const status = qp.get('status') || undefined;
        const search = qp.get('search') || undefined;
        sendJson(res, 200, {
          ok: true,
          data: service.getOrders({ plantId, status, search, page, limit }),
        });
        return;
      }
      if (method === 'POST' && pathname === '/api/v1/orders') {
        assertPermission(ctx, 'order.create');
        const body = await readJsonBody(req);
        const created = service.createOrder(body, ctx);
        sendJson(res, 201, { ok: true, data: created });
        return;
      }

      let m = pathname.match(/^\/api\/v1\/orders\/([^/]+)$/);
      if (method === 'GET' && m) {
        assertPermission(ctx, 'order.view');
        const detail = service.getOrderDetail(decodeURIComponent(m[1]), plantId);
        sendJson(res, 200, { ok: true, data: detail });
        return;
      }

      m = pathname.match(/^\/api\/v1\/orders\/([^/]+)\/workflow$/);
      if (method === 'GET' && m) {
        assertPermission(ctx, 'order.view');
        const detail = service.getOrderDetail(decodeURIComponent(m[1]), plantId);
        sendJson(res, 200, { ok: true, data: { orderId: detail.id, workflows: detail.workflows, statusHistory: detail.statusHistory } });
        return;
      }

      m = pathname.match(/^\/api\/v1\/orders\/([^/]+)\/feasibility$/);
      if (method === 'GET' && m) {
        assertPermission(ctx, 'order.view');
        const detail = service.getOrderDetail(decodeURIComponent(m[1]), plantId);
        sendJson(res, 200, {
          ok: true,
          data: {
            orderId: detail.id,
            feasibilityPlans: detail.feasibilityPlans,
            promiseChecks: detail.promiseChecks,
            productionWorkOrders: detail.productionWorkOrders,
          },
        });
        return;
      }

      m = pathname.match(/^\/api\/v1\/orders\/([^/]+)\/fulfilment$/);
      if (method === 'GET' && m) {
        assertPermission(ctx, 'order.view');
        const detail = service.getOrderDetail(decodeURIComponent(m[1]), plantId);
        sendJson(res, 200, { ok: true, data: { orderId: detail.id, schedules: detail.fulfilmentSchedules, shipments: detail.shipments } });
        return;
      }

      m = pathname.match(/^\/api\/v1\/orders\/([^/]+)\/commitment$/);
      if (method === 'GET' && m) {
        assertPermission(ctx, 'order.view');
        const detail = service.getOrderDetail(decodeURIComponent(m[1]), plantId);
        sendJson(res, 200, {
          ok: true,
          data: {
            orderId: detail.id,
            requestedDate: detail.requestedDate,
            promisedDate: detail.promisedDate,
            approvals: detail.approvals,
            promiseChecks: detail.promiseChecks,
          },
        });
        return;
      }

      m = pathname.match(/^\/api\/v1\/orders\/([^/]+)\/validate$/);
      if (method === 'POST' && m) {
        assertPermission(ctx, 'order.validate');
        const updated = service.validateOrder(decodeURIComponent(m[1]), ctx);
        sendJson(res, 200, { ok: true, data: updated });
        return;
      }

      // Inventory
      if (method === 'GET' && pathname === '/api/v1/inventory/summary') {
        assertPermission(ctx, 'inventory.view');
        const deductSafetyStock = qp.get('deduct_safety_stock') !== 'false';
        sendJson(res, 200, { ok: true, data: service.getInventorySummary(plantId, deductSafetyStock) });
        return;
      }
      m = pathname.match(/^\/api\/v1\/inventory\/materials\/([^/]+)$/);
      if (method === 'GET' && m) {
        assertPermission(ctx, 'inventory.batch.view');
        sendJson(res, 200, { ok: true, data: service.getMaterialDetail(decodeURIComponent(m[1]), plantId) });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/inventory/shortages') {
        assertPermission(ctx, 'inventory.view');
        sendJson(res, 200, { ok: true, data: service.getShortages(plantId) });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/inventory/ledger') {
        assertPermission(ctx, 'inventory.ledger.view');
        const materialId = qp.get('material_id') || undefined;
        sendJson(res, 200, { ok: true, data: service.getInventoryLedger({ plantId, materialId, page, limit }) });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/inventory/transfers') {
        assertPermission(ctx, 'inventory.view');
        sendJson(res, 200, { ok: true, data: service.getTransfers(plantId) });
        return;
      }
      if (method === 'POST' && pathname === '/api/v1/inventory/transfers') {
        assertPermission(ctx, 'inventory.transfer.propose');
        const body = await readJsonBody(req);
        sendJson(res, 201, { ok: true, data: service.createTransferProposal(body as any, ctx) });
        return;
      }
      m = pathname.match(/^\/api\/v1\/inventory\/transfers\/([^/]+)\/request-execution$/);
      if (method === 'POST' && m) {
        assertPermission(ctx, 'inventory.transfer.execution.request');
        sendJson(res, 200, { ok: true, data: service.requestTransferExecution(decodeURIComponent(m[1])) });
        return;
      }

      // Procurement
      if (method === 'GET' && pathname === '/api/v1/procurement/rfqs') {
        assertPermission(ctx, 'rfq.view');
        sendJson(res, 200, { ok: true, data: service.getRfqs({ plantId, page, limit }) });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/procurement/purchase-orders') {
        assertPermission(ctx, 'purchase_order.draft.view');
        sendJson(res, 200, { ok: true, data: service.getPurchaseOrders({ plantId, page, limit }) });
        return;
      }

      // Approvals
      if (method === 'GET' && pathname === '/api/v1/approvals/assigned') {
        assertPermission(ctx, 'approval.assigned.view');
        const status = qp.get('status') || undefined;
        sendJson(res, 200, {
          ok: true,
          data: service.getApprovals({ plantId, scope: 'assigned', status, page, limit }),
        });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/approvals/department') {
        assertPermission(ctx, 'approval.department.view');
        const status = qp.get('status') || undefined;
        sendJson(res, 200, {
          ok: true,
          data: service.getApprovals({ plantId, scope: 'department', status, page, limit }),
        });
        return;
      }
      m = pathname.match(/^\/api\/v1\/approvals\/([^/]+)\/decisions$/);
      if (method === 'POST' && m) {
        assertPermission(ctx, 'approval.decide');
        const body = await readJsonBody(req);
        const idempotencyKey = req.headers['idempotency-key'] ? String(req.headers['idempotency-key']) : body.idempotencyKey;
        const result = service.decideApproval(
          decodeURIComponent(m[1]),
          {
            decision: body.decision,
            reason: body.reason || '',
            expectedVersion: Number(body.expectedVersion),
            idempotencyKey,
          },
          ctx
        );
        sendJson(res, 200, { ok: true, data: result });
        return;
      }

      // Inbound
      if (method === 'GET' && pathname === '/api/v1/inbound/receipts') {
        assertPermission(ctx, 'grn.view');
        sendJson(res, 200, { ok: true, data: service.getInboundReceipts({ plantId, page, limit }) });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/inbound/asns') {
        assertPermission(ctx, 'asn.view');
        const asns = store.getTable('asns').filter((a) => !plantId || a.plant_id === plantId).slice(-50).reverse();
        sendJson(res, 200, { ok: true, data: asns });
        return;
      }
      m = pathname.match(/^\/api\/v1\/inbound\/receipts\/([^/]+)\/qms-release$/);
      if (method === 'POST' && m) {
        assertPermission(ctx, 'quality_handoff.request');
        sendJson(res, 200, { ok: true, data: service.releaseQuarantine(decodeURIComponent(m[1]), ctx) });
        return;
      }

      // Logistics
      if (method === 'GET' && pathname === '/api/v1/logistics/shipments') {
        assertPermission(ctx, 'shipment.view');
        sendJson(res, 200, { ok: true, data: service.getShipments({ plantId, page, limit }) });
        return;
      }

      // Suppliers & Production
      if (method === 'GET' && pathname === '/api/v1/suppliers') {
        assertPermission(ctx, 'supplier.view');
        sendJson(res, 200, { ok: true, data: service.getSuppliers() });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/production/readiness') {
        assertPermission(ctx, 'production_readiness.view');
        sendJson(res, 200, { ok: true, data: service.getProductionReadiness(plantId) });
        return;
      }

      // Agent Operations & Audit
      if (method === 'GET' && pathname === '/api/v1/agent-operations/pipeline') {
        assertPermission(ctx, 'platform.dashboard.view');
        sendJson(res, 200, { ok: true, data: service.getAgentPipeline(plantId) });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/agent-operations/runs') {
        assertPermission(ctx, 'agent_run.view');
        sendJson(res, 200, { ok: true, data: service.getAgentOperations(plantId) });
        return;
      }
      if (method === 'GET' && pathname === '/api/v1/audit/events') {
        assertPermission(ctx, 'audit.view');
        sendJson(res, 200, { ok: true, data: service.getAuditTelemetry({ plantId, page, limit }) });
        return;
      }

      // Admin
      if (method === 'GET' && pathname === '/api/v1/admin/overview') {
        assertPermission(ctx, 'platform.settings.manage');
        sendJson(res, 200, { ok: true, data: service.getAdminDirectory() });
        return;
      }

      sendJson(res, 404, {
        ok: false,
        error: {
          code: 'ENDPOINT_NOT_FOUND',
          message: `No API route matches ${method} ${pathname}`,
        },
      });
    } catch (err: any) {
      if (err instanceof HttpError) {
        sendJson(res, err.statusCode, {
          ok: false,
          error: { code: err.code, message: err.message, details: err.details },
        });
        return;
      }
      sendJson(res, 500, {
        ok: false,
        error: { code: 'INTERNAL_ERROR', message: err?.message || 'Unexpected server error' },
      });
    }
  };
}
