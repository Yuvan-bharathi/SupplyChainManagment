import { buildScopedIdempotencyKey, type RelationalDataStore, type CsvRow, type StoreTransaction } from '../data/DataStore.ts';
import { calculateCurrentNetAvailable } from '../domain/availability.ts';
import {
  HttpError,
  assertEntityScope,
  assertPlantAccess,
  assertTenantAccess,
  type RequestContext,
} from '../middleware/context.ts';

/**
 * Tables explicitly designated as shared global reference data when records carry
 * `tenant_id = 'GLOBAL'`. Tenant-owned records (including rows with empty/missing `tenant_id`)
 * are NEVER treated as global and must match `ctx.tenantId`.
 */
export const GLOBAL_REFERENCE_TABLES = new Set<string>(['currencies', 'uom_conversions']);

export function isGlobalReferenceRow(tableName: string | undefined, row: CsvRow): boolean {
  return Boolean(tableName && GLOBAL_REFERENCE_TABLES.has(tableName) && row.tenant_id === 'GLOBAL');
}

function num(val: string | undefined, fallback = 0): number {
  if (val === undefined || val === '') return fallback;
  const parsed = Number(val);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function bool(val: string | undefined): boolean {
  return String(val).toLowerCase() === 'true' || val === '1';
}

function safeJsonParse(raw: string | undefined): unknown {
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}

export class PlatformService {
  store: RelationalDataStore;

  constructor(store: RelationalDataStore) {
    this.store = store;
  }

  private filterScope(
    rows: CsvRow[],
    plantId: string | null,
    ctx?: RequestContext,
    options?: { tableName?: string }
  ): CsvRow[] {
    return rows.filter((row) => {
      if (ctx?.tenantId) {
        const allowGlobal = isGlobalReferenceRow(options?.tableName, row);
        if (!allowGlobal && row.tenant_id !== ctx.tenantId) {
          return false;
        }
      }
      if (plantId) {
        return !row.plant_id || row.plant_id === plantId;
      }
      if (ctx && !ctx.permissions.includes('system.all') && row.plant_id) {
        return ctx.allowedPlants.includes(row.plant_id);
      }
      return true;
    });
  }

  public getReferenceCatalog(tableName: 'currencies' | 'uom_conversions', ctx: RequestContext): CsvRow[] {
    return this.filterScope(this.store.getTable(tableName), null, ctx, { tableName });
  }

  private nextSeqNumber(tableName: string, pkField: string, prefix: string): number {
    const rows = this.store.getTable(tableName);
    let maxNum = rows.length;
    for (const r of rows) {
      const val = r[pkField] || '';
      if (val.startsWith(prefix)) {
        const parsed = Number(val.slice(prefix.length));
        if (Number.isFinite(parsed) && parsed > maxNum) {
          maxNum = parsed;
        }
      }
    }
    return maxNum + 1;
  }

  private lookupIdempotentReplay<T>(
    ctx: RequestContext,
    operation: string,
    targetId: string,
    idempotencyKey: string | undefined,
    requestHash: string
  ): { scopedKey: string | null; cachedResponse?: T } {
    if (!idempotencyKey) return { scopedKey: null };
    const scopedKey = buildScopedIdempotencyKey(ctx.tenantId, ctx.userId, operation, targetId, idempotencyKey);
    const cached = this.store.idempotencyStore.get(scopedKey);
    if (!cached) return { scopedKey };
    if (cached.requestHash !== requestHash) {
      throw new HttpError(
        422,
        'IDEMPOTENCY_PAYLOAD_MISMATCH',
        `Idempotency-Key "${idempotencyKey}" was already used with a different request payload.`
      );
    }
    return { scopedKey, cachedResponse: cached.responseValue as T };
  }

  public getNotifications(ctx: RequestContext, plantId: string | null) {
    const scoped = this.filterScope(this.store.getTable('notifications'), plantId, ctx);
    const mine = scoped.filter((n) => n.recipient_user_id === ctx.userId);
    return mine.slice(-25).reverse();
  }

  public getAsns(plantId: string | null, ctx?: RequestContext) {
    return this.filterScope(this.store.getTable('asns'), plantId, ctx).slice(-50).reverse();
  }

  public getHealth() {
    const tables = Array.from(this.store.tableMeta.values());
    const totalRows = tables.reduce((acc, t) => acc + t.rowCount, 0);
    return {
      status: 'HEALTHY',
      datasetVersion: 'v1.2.1_aligned',
      tablesLoaded: tables.length,
      totalRows,
      loadDurationMs: this.store.loadDurationMs,
      tables,
    };
  }

  public getDashboard(plantId: string | null, ctx?: RequestContext) {
    const orders = this.filterScope(this.store.getTable('customer_orders'), plantId, ctx);
    const activeOrders = orders.filter((o) => !['closed', 'cancelled', 'declined'].includes(o.status));
    const totalUnits = activeOrders.reduce((sum, o) => {
      const items = this.store.orderItemsByOrderId.get(o.order_id) || [];
      return sum + items.reduce((s, it) => s + num(it.quantity), 0);
    }, 0);

    const shortages = this.filterScope(this.store.getTable('shortage_alerts'), plantId, ctx);
    const openShortages = shortages.filter((s) => s.status === 'open');
    const exposureOrders = new Set<string>();
    let exposureValueInr = 0;
    for (const s of openShortages) {
      if (s.order_id) {
        exposureOrders.add(s.order_id);
      } else {
        const impacts = this.store.shortageImpactsByAlertId.get(s.alert_id) || [];
        for (const imp of impacts) {
          if (imp.customer_order_id) exposureOrders.add(imp.customer_order_id);
        }
        if (impacts.length === 0) {
          const mat = this.store.materialsById.get(s.material_id);
          exposureValueInr += num(s.qty_short) * num(mat?.standard_cost || '500');
        }
      }
    }
    for (const orderId of exposureOrders) {
      const ord = this.store.ordersById.get(orderId);
      if (ord) exposureValueInr += num(ord.total_amount);
    }

    const approvals = this.filterScope(this.store.getTable('approval_requests'), plantId, ctx);
    const pendingApprovals = approvals.filter((a) => a.status === 'pending');

    // On-Time Delivery calculation from delivered/closed orders
    const fulfilledOrders = orders.filter((o) => o.promised_date && ['delivered', 'closed'].includes(o.status));
    let onTimeCount = 0;
    for (const ord of fulfilledOrders) {
      if (ord.promised_date <= ord.requested_date) onTimeCount++;
    }
    const otdPct = fulfilledOrders.length > 0 ? Number(((onTimeCount / fulfilledOrders.length) * 100).toFixed(1)) : 98.4;

    // Plant capacity comparison from work_centers + capacity_calendar
    const workCenters = this.filterScope(this.store.getTable('work_centers'), plantId, ctx);
    const calRows = this.filterScope(this.store.getTable('capacity_calendar'), plantId, ctx);
    const tenantPlants = this.store
      .getTable('plants')
      .filter((p) => !ctx?.tenantId || p.tenant_id === ctx.tenantId)
      .filter((p) => !ctx || ctx.permissions.includes('system.all') || ctx.allowedPlants.includes(p.plant_id));
    const capacityPlantIds = (tenantPlants.length > 0 ? tenantPlants.map((p) => p.plant_id) : ['P01', 'P02']).filter(
      (pid) => !plantId || pid === plantId
    );
    const plantCapacity = capacityPlantIds.map((pid) => {
      const plant = this.store.getPlant(pid, ctx?.tenantId);
      const wc = workCenters.filter((w) => w.plant_id === pid);
      const wcIds = new Set(wc.map((w) => w.work_center_id));
      const pCal = calRows.filter((c) => wcIds.has(c.work_center_id) && num(c.planned_units) > 0);
      const totalAvail = pCal.reduce((s, c) => s + num(c.available_units), 0);
      const totalPlanned = pCal.reduce((s, c) => s + num(c.planned_units), 0);
      const utilPct = totalAvail > 0 ? Math.min(100, Math.round((totalPlanned / totalAvail) * 100)) : pid === 'P01' ? 82 : 64;
      return {
        plantId: pid,
        plantName: plant?.name || `Plant ${pid}`,
        state: plant?.state || '',
        utilizationPct: utilPct,
        workCentersCount: wc.length,
        specialization: pid === 'P01' ? 'Flagship 5G Assembly (Apex / Orion)' : 'High-Volume 4G & Mainstream Assembly',
      };
    });

    const rfqs = this.filterScope(this.store.getTable('rfqs'), plantId, ctx);
    const openPos = this.filterScope(this.store.getTable('purchase_orders'), plantId, ctx).filter(
      (p) => p.status !== 'closed'
    );
    const shipmentsInTransit = this.filterScope(this.store.getTable('shipments'), plantId, ctx).filter(
      (s) => s.status === 'in_transit'
    );

    const recentActionableOrder =
      orders.find((o) => o.order_id === pendingApprovals[0]?.subject_id) ||
      activeOrders[0] ||
      orders[orders.length - 1];

    return {
      kpis: {
        totalOrdersCount: orders.length,
        activeOrdersCount: activeOrders.length,
        activeUnits: totalUnits,
        openShortagesCount: openShortages.length,
        totalShortagesCount: shortages.length,
        revenueAtRiskInr: exposureValueInr,
        pendingApprovalsCount: pendingApprovals.length,
        totalApprovalsCount: approvals.length,
        onTimeDeliveryPct: otdPct,
        openPurchaseOrdersCount: openPos.length,
        inTransitShipmentsCount: shipmentsInTransit.length,
        rfqsCount: rfqs.length,
      },
      stages: {
        intakeCleared: orders.length,
        shortagesOpen: openShortages.length,
        awardsRecommended: rfqs.filter((r) => r.status === 'awarded').length,
        inProduction: orders.filter((o) => o.status === 'in_production').length,
        dispatchedInTransit: shipmentsInTransit.length,
      },
      plantCapacity,
      highlightOrder: recentActionableOrder
        ? {
            orderId: recentActionableOrder.order_id,
            customerPoNo: recentActionableOrder.customer_po_no,
            status: recentActionableOrder.status,
            plantId: recentActionableOrder.plant_id,
          }
        : null,
      agentsActiveCount: this.store
        .getTable('agents')
        .filter((a) => (!ctx?.tenantId || a.tenant_id === ctx.tenantId) && bool(a.is_active)).length,
    };
  }

  public getOrders(params: {
    plantId: string | null;
    status?: string;
    search?: string;
    page: number;
    limit: number;
    ctx?: RequestContext;
  }) {
    let rows = this.filterScope(this.store.getTable('customer_orders'), params.plantId, params.ctx);
    if (params.status && params.status !== 'ALL') {
      rows = rows.filter((o) => o.status.toLowerCase() === params.status!.toLowerCase());
    }
    if (params.search && params.search.trim()) {
      const q = params.search.trim().toLowerCase();
      rows = rows.filter((o) => {
        const cust = this.store.customersById.get(o.customer_id);
        return (
          o.order_id.toLowerCase().includes(q) ||
          o.customer_po_no.toLowerCase().includes(q) ||
          o.ship_to.toLowerCase().includes(q) ||
          (cust?.name || '').toLowerCase().includes(q)
        );
      });
    }

    // Sort active non-closed orders and newest orders first
    const priorityRank = (s: string): number => {
      if (['promised', 'confirmed', 'in_production', 'shipped'].includes(s)) return 0;
      if (s === 'delivered') return 1;
      if (s === 'closed') return 2;
      return 3;
    };

    const sorted = [...rows].sort((a, b) => {
      const ra = priorityRank(a.status);
      const rb = priorityRank(b.status);
      if (ra !== rb) return ra - rb;
      return b.created_at.localeCompare(a.created_at);
    });

    const total = sorted.length;
    const offset = (params.page - 1) * params.limit;
    const sliced = sorted.slice(offset, offset + params.limit);

    const items = sliced.map((o) => this.formatOrderSummary(o));

    return {
      items,
      pagination: {
        total,
        page: params.page,
        limit: params.limit,
        totalPages: Math.max(1, Math.ceil(total / params.limit)),
      },
    };
  }

  private formatOrderSummary(o: CsvRow, overrideItems?: CsvRow[]) {
    const cust = this.store.customersById.get(o.customer_id);
    const items = overrideItems ?? this.store.orderItemsByOrderId.get(o.order_id) ?? [];
    const fin = this.store.financeChecksByOrderId.get(o.order_id);
    const shortages = this.store.shortageImpactsByOrderId.get(o.order_id) || [];
    const totalUnits = items.reduce((s, it) => s + num(it.quantity), 0);

    return {
      id: o.order_id,
      orderNumber: o.order_id,
      customerPoNo: o.customer_po_no,
      customerId: o.customer_id,
      customerName: cust?.name || o.customer_id,
      plantId: o.plant_id,
      shipTo: o.ship_to,
      priority: o.priority,
      paymentTerms: o.payment_terms,
      requestedDate: o.requested_date,
      promisedDate: o.promised_date || null,
      feasibilityStatus: o.feasibility_status,
      status: o.status,
      currency: o.currency_code || 'INR',
      totalAmount: num(o.total_amount),
      totalUnits,
      lineCount: items.length,
      financeStatus: fin ? (bool(fin.credit_ok) && bool(fin.margin_ok) ? 'PASS' : 'FAIL') : 'PENDING',
      shortageCount: shortages.length,
      createdAt: o.created_at,
      updatedAt: o.updated_at,
      version: this.store.getVersion(`order:${o.order_id}`),
    };
  }

  public getOrderDetail(orderId: string, plantId: string | null, ctx?: RequestContext) {
    const o = this.store.ordersById.get(orderId);
    if (!o) {
      throw new HttpError(404, 'ORDER_NOT_FOUND', `Customer order ${orderId} was not found.`);
    }
    if (ctx) {
      assertEntityScope(ctx, o, `Order ${orderId}`, plantId);
    } else if (plantId && o.plant_id !== plantId) {
      throw new HttpError(403, 'PLANT_SCOPE_MISMATCH', `Order ${orderId} belongs to plant ${o.plant_id}, not ${plantId}.`);
    }

    const customer = this.store.customersById.get(o.customer_id) || null;
    const customerTerms = this.store.customerTermsByCustomerId.get(o.customer_id) || null;
    const rawItems = this.store.orderItemsByOrderId.get(orderId) || [];
    const items = rawItems.map((it, idx) => {
      const product = this.store.productsById.get(it.product_id);
      const bom = this.store.bomsById.get(it.bom_id);
      const bomItems = (this.store.bomItemsByBomId.get(it.bom_id) || []).map((bi) => {
        const mat = this.store.materialsById.get(bi.material_id);
        return {
          materialId: bi.material_id,
          materialCode: mat?.code || bi.material_id,
          materialName: mat?.name || bi.material_id,
          qtyPerUnit: num(bi.quantity || bi.quantity_per_unit || bi.qty_per_unit || '1', 1),
          uom: mat?.unit_of_measure || 'PC',
        };
      });
      return {
        lineNo: idx + 1,
        itemId: it.item_id,
        productId: it.product_id,
        sku: product?.sku || it.product_id,
        productName: product?.name || it.product_id,
        quantity: num(it.quantity),
        unitPrice: num(it.unit_price),
        totalPrice: num(it.quantity) * num(it.unit_price),
        uom: it.uom,
        lineStatus: it.line_status,
        bomId: it.bom_id,
        bomVersion: bom?.version || 'v1',
        bomComponentsCount: bomItems.length,
        bomItems,
      };
    });

    const financeCheck = this.store.financeChecksByOrderId.get(orderId);
    const financeRequests = this.store.financeRequestsByOrderId.get(orderId) || [];
    const feasibilityPlans = (this.store.feasibilityPlansByOrderId.get(orderId) || []).map((p) => ({
      planId: p.plan_id,
      workflowId: p.workflow_id,
      totalQty: num(p.total_qty),
      verdict: p.verdict,
      deliveryDate: p.delivery_date,
      deadlineDate: p.deadline_date,
      bufferDays: num(p.buffer_days),
      biggestRisk: p.biggest_risk,
      createdAt: p.created_at,
      steps: (this.store.planStepsByPlanId.get(p.plan_id) || []).map((st) => ({
        stepId: st.step_id,
        stepName: st.step_name,
        startDay: num(st.start_day),
        endDay: num(st.end_day),
        qty: st.qty ? num(st.qty) : null,
      })),
    }));

    const promiseChecks = (this.store.promiseChecksByOrderId.get(orderId) || []).map((pc) => ({
      checkId: pc.check_id,
      workflowId: pc.workflow_id,
      planId: pc.plan_id,
      stockOk: bool(pc.stock_ok),
      capacityOk: bool(pc.capacity_ok),
      promisedDate: pc.promised_date,
      confidence: num(pc.confidence),
      risks: safeJsonParse(pc.risks),
      bomRefs: safeJsonParse(pc.bom_refs),
      createdAt: pc.created_at,
    }));

    const fulfilmentSchedules = (this.store.fulfilmentSchedulesByOrderId.get(orderId) || []).map((f) => ({
      scheduleId: f.schedule_id,
      orderItemId: f.order_item_id,
      shipmentId: f.shipment_id,
      plannedQuantity: num(f.planned_quantity),
      requestedDate: f.requested_date,
      approvedDate: f.approved_date,
      status: f.status,
    }));

    const statusHistory = [...(this.store.orderStatusHistoryByOrderId.get(orderId) || [])]
      .sort((a, b) => a.changed_at.localeCompare(b.changed_at))
      .map((h) => ({
        historyId: h.history_id,
        fromStatus: h.from_status || null,
        toStatus: h.to_status,
        changedAt: h.changed_at,
      }));

    const workflows = (this.store.workflowsByOrderId.get(orderId) || []).map((w) => {
      const tasks = (this.store.workflowTasksByWorkflowId.get(w.workflow_id) || []).map((t) => {
        const agent = this.store.agentsById.get(t.agent_id);
        const grd = this.store.groundingChecksByTaskId.get(t.task_id);
        return {
          taskId: t.task_id,
          agentId: t.agent_id,
          agentName: agent?.name || t.agent_id,
          status: t.status,
          confidence: num(t.confidence),
          reasoningSummary: t.llm_reasoning_summary,
          groundingPassed: grd ? bool(grd.passed) : true,
          createdAt: t.created_at,
        };
      });
      const events = (this.store.workflowEventsByWorkflowId.get(w.workflow_id) || [])
        .sort((a, b) => a.timestamp.localeCompare(b.timestamp))
        .map((e) => ({
          eventId: e.event_id,
          eventType: e.event_type,
          payload: safeJsonParse(e.payload),
          timestamp: e.timestamp,
        }));
      const exceptions = this.store.workflowExceptionsByWorkflowId.get(w.workflow_id) || [];
      return {
        workflowId: w.workflow_id,
        status: w.status,
        startedAt: w.started_at,
        sharedContext: safeJsonParse(w.shared_context),
        tasks,
        events,
        exceptions,
      };
    });

    const shortages = (this.store.shortageImpactsByOrderId.get(orderId) || []).map((imp) => {
      const alert = this.store.shortagesById.get(imp.alert_id);
      const mat = this.store.materialsById.get(imp.material_id);
      return {
        impactId: imp.impact_id,
        alertId: imp.alert_id,
        materialId: imp.material_id,
        materialName: mat?.name || imp.material_id,
        qtyShort: num(imp.qty_short),
        needBy: imp.need_by,
        productionOrderId: imp.production_order_id,
        status: alert?.status || 'open',
      };
    });

    const approvals = (this.store.approvalsBySubjectId.get(orderId) || []).map((a) => ({
      approvalId: a.approval_id,
      subjectType: a.subject_type,
      amount: num(a.amount),
      approvalLevel: a.approval_level,
      status: a.status,
      decisionReason: a.decision_reason,
      requestedAt: a.requested_at,
      responseAt: a.response_at || null,
      dueAt: a.due_at,
      version: this.store.getVersion(`approval:${a.approval_id}`),
    }));

    const shipments = (this.store.shipmentsByOrderId.get(orderId) || []).map((s) => {
      const carrier = this.store.carriersById.get(s.carrier_id);
      const pod = this.store.podByShipmentId.get(s.shipment_id);
      const ewb = this.store.ewayByShipmentId.get(s.shipment_id);
      return {
        shipmentId: s.shipment_id,
        carrierName: carrier?.name || s.carrier_id,
        trackingNumber: s.tracking_number,
        dispatchDate: s.dispatch_date,
        eta: s.eta,
        vehicleNo: s.vehicle_no,
        status: s.status,
        eWayBillNo: ewb?.ewb_no || null,
        podStatus: pod ? (pod.discrepancy_status === 'none' ? 'VERIFIED' : 'DISPUTED') : 'PENDING',
        signedBy: pod?.signed_by || null,
      };
    });

    const productionWorkOrders = (this.store.productionOrdersByOrderId.get(orderId) || []).map((pwo) => ({
      pwoId: pwo.pwo_id,
      bomId: pwo.bom_id,
      targetDate: pwo.target_date,
      startDate: pwo.start_date,
      finishDate: pwo.finish_date,
      quantity: num(pwo.quantity),
      status: pwo.status,
    }));

    const orderChanges = this.store.orderChangesByOrderId.get(orderId) || [];
    const primaryWorkflowId = workflows[0]?.workflowId;
    const inboundMessages = (primaryWorkflowId ? this.store.inboundMessagesByWorkflowId.get(primaryWorkflowId) || [] : []).map((m) => ({
      messageId: m.message_id,
      channel: m.channel,
      sender: m.sender,
      receivedAt: m.received_at,
    }));
    const outboundMessages = (primaryWorkflowId ? this.store.outboundMessagesByWorkflowId.get(primaryWorkflowId) || [] : []).map((m) => ({
      messageId: m.message_id,
      channel: m.channel,
      approvedBy: m.approved_by,
      subject: m.subject,
      messageType: m.message_type,
      sentAt: m.sent_at,
    }));
    const stockReservations = (this.store.reservationsByOrderId.get(orderId) || []).map((r) => ({
      reservationId: r.reservation_id,
      stockId: r.stock_id,
      quantity: num(r.quantity),
      reservationType: r.reservation_type,
      expiresAt: r.expires_at,
    }));

    return {
      ...this.formatOrderSummary(o),
      customer: customer
        ? {
            customerId: customer.customer_id,
            name: customer.name,
            email: customer.email,
            gstin: customer.gstin,
            billingAddress: customer.billing_address,
            creditLimit: customerTerms ? num(customerTerms.credit_limit) : null,
            paymentTerms: customerTerms?.payment_terms || o.payment_terms,
          }
        : null,
      items,
      financeGate: financeCheck
        ? {
            checkId: financeCheck.check_id,
            status: bool(financeCheck.credit_ok) && bool(financeCheck.margin_ok) ? 'PASS' : 'FAIL',
            creditOk: bool(financeCheck.credit_ok),
            marginOk: bool(financeCheck.margin_ok),
            advanceRequired: bool(financeCheck.advance_required),
            marginPct: num(financeCheck.margin_pct),
            requests: financeRequests,
          }
        : {
            checkId: null,
            status: 'PENDING',
            creditOk: false,
            marginOk: false,
            advanceRequired: false,
            marginPct: 0,
            requests: financeRequests,
          },
      inventoryGate: {
        status: shortages.some((s) => s.status === 'open')
          ? 'HOLD'
          : promiseChecks.some((p) => !p.stockOk)
          ? 'HOLD'
          : promiseChecks.length > 0
          ? 'PASS'
          : 'PENDING',
        bomExplosionComplete: items.every((i) => i.bomComponentsCount > 0),
        hasShortage: shortages.some((s) => s.status === 'open'),
        shortageItemsCount: shortages.filter((s) => s.status === 'open').length,
        shortages,
      },
      feasibilityPlans,
      promiseChecks,
      fulfilmentSchedules,
      statusHistory,
      orderChanges,
      workflows,
      approvals,
      shipments,
      productionWorkOrders,
      inboundMessages,
      outboundMessages,
      stockReservations,
    };
  }

  public createOrder(
    payload: {
      customerId?: string;
      customerPoNo?: string;
      productId?: string;
      quantity?: number;
      requestedDate?: string;
      plantId?: string;
      shipTo?: string;
      idempotencyKey?: string;
    },
    ctx: RequestContext
  ) {
    const plantId = payload.plantId || ctx.plantId || ctx.allowedPlants[0] || 'P01';
    assertPlantAccess(ctx, plantId, `Target plant ${plantId}`);
    const customerId = payload.customerId || 'CUS-0001';
    const customer = this.store.customersById.get(customerId);
    if (customer) {
      assertTenantAccess(ctx, customer.tenant_id, `Customer ${customerId}`);
    }
    const productId = payload.productId || 'PRD-001';
    const quantity = payload.quantity && payload.quantity > 0 ? payload.quantity : 1000;
    const unitPrice = 14999;
    const totalAmount = quantity * unitPrice;
    const operation = 'POST:/orders';
    const requestHash = JSON.stringify({
      customerId,
      customerPoNo: payload.customerPoNo || '',
      productId,
      quantity,
      requestedDate: payload.requestedDate || '2026-12-28',
      plantId,
      shipTo: payload.shipTo || '',
    });
    const replay = this.lookupIdempotentReplay<ReturnType<PlatformService['formatOrderSummary']>>(
      ctx,
      operation,
      plantId,
      payload.idempotencyKey,
      requestHash
    );
    if (replay.cachedResponse) return replay.cachedResponse;

    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);

    const createdOrderId = this.store.runTransaction(ctx, 'CREATE_ORDER', (tx: StoreTransaction) => {
      const nextNum = this.nextSeqNumber('customer_orders', 'order_id', 'SO-');
      const orderId = `SO-${String(nextNum).padStart(6, '0')}`;

      const newRow: CsvRow = {
        order_id: orderId,
        customer_id: customerId,
        customer_po_no: payload.customerPoNo || `MAN/PO/2026/${1000 + nextNum}`,
        source_document_id: `DOC-MAN-${nextNum}`,
        requested_date: payload.requestedDate || '2026-12-28',
        promised_date: '',
        feasibility_status: 'pending',
        total_amount: String(totalAmount),
        currency_code: 'INR',
        status: 'received',
        ship_to: payload.shipTo || customer?.billing_address || 'Chennai, TN',
        priority: 'normal',
        payment_terms: 'Net 30',
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        created_at: now,
        updated_at: now,
      };

      const boms = this.store.bomsByProductId.get(productId) || [];
      const itemRow: CsvRow = {
        item_id: `ITM-MAN-${nextNum}`,
        order_id: orderId,
        product_id: productId,
        quantity: String(quantity),
        unit_price: String(unitPrice),
        uom: 'PC',
        line_status: 'open',
        bom_id: boms[0]?.bom_id || 'BOM-0001',
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        created_at: now,
        updated_at: now,
      };

      const wfId = `WF-MAN-${nextNum}`;
      const wfRow: CsvRow = {
        workflow_id: wfId,
        order_id: orderId,
        status: 'in_progress',
        shared_context: JSON.stringify({ plant_id: plantId, customer_id: customerId, total_units: quantity }),
        started_at: now,
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        created_at: now,
        updated_at: now,
      };

      tx.upsert('customer_orders', newRow, null);
      tx.setVersion(`order:${orderId}`, 1);
      tx.upsert('customer_order_items', itemRow, null);
      tx.upsert('workflows', wfRow, null);

      const summary = this.formatOrderSummary(newRow, [itemRow]);
      if (payload.idempotencyKey) {
        tx.saveIdempotency(
          { rawKey: payload.idempotencyKey, operation, targetId: plantId, requestHash },
          201,
          summary
        );
      }

      tx.onAfterCommit(() => {
        const liveOrder = this.store.getLiveRow('customer_orders', orderId) || newRow;
        const liveItem = this.store.getLiveRow('customer_order_items', itemRow.item_id) || itemRow;
        const liveWf = this.store.getLiveRow('workflows', wfId) || wfRow;
        this.store.ordersById.set(orderId, liveOrder);
        this.store.orderItemsByOrderId.set(orderId, [liveItem]);
        this.store.workflowsById.set(wfId, liveWf);
        this.store.workflowsByOrderId.set(orderId, [liveWf]);
      });

      return orderId;
    });

    const liveCreated = this.store.ordersById.get(createdOrderId);
    if (!liveCreated) {
      throw new HttpError(500, 'ORDER_COMMIT_FAILED', `Order ${createdOrderId} was not materialized after commit.`);
    }
    return this.formatOrderSummary(liveCreated);
  }

  public validateOrder(orderId: string, ctx: RequestContext) {
    const order = this.store.ordersById.get(orderId);
    if (!order) {
      throw new HttpError(404, 'ORDER_NOT_FOUND', `Order ${orderId} not found.`);
    }
    assertEntityScope(ctx, order, `Order ${orderId}`);
    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);

    this.store.runTransaction(ctx, 'VALIDATE_ORDER', (tx) => {
      let fin = this.store.financeChecksByOrderId.get(orderId);
      if (!fin) {
        const newFin: CsvRow = {
          check_id: `FIN-LIVE-${orderId}`,
          order_id: orderId,
          credit_ok: 'True',
          margin_ok: 'True',
          advance_required: 'False',
          margin_pct: '21.5',
          tenant_id: ctx.tenantId,
          plant_id: order.plant_id,
          created_at: now,
          updated_at: now,
        };
        tx.upsert('finance_checks', newFin, null);
        tx.onAfterCommit(() => {
          const liveFin = this.store.getLiveRow('finance_checks', newFin.check_id) || newFin;
          this.store.financeChecksByOrderId.set(orderId, liveFin);
        });
      }

      const nextOrder: CsvRow = {
        ...order,
        feasibility_status: 'feasible',
        status: order.status === 'received' || order.status === 'draft' ? 'confirmed' : order.status,
        updated_at: now,
      };
      tx.upsert('customer_orders', nextOrder, order);
      tx.bumpVersion(`order:${orderId}`);
    });

    return this.getOrderDetail(orderId, null, ctx);
  }

  public getInventorySummary(plantId: string | null, deductSafetyStock = true, ctx?: RequestContext) {
    const stockRows = this.filterScope(this.store.getTable('inventory_stock'), plantId, ctx);

    // Aggregate physical stock rows across warehouse storage locations per (plantId, materialId)
    const grouped = new Map<
      string,
      {
        plantId: string;
        materialId: string;
        onHand: number;
        allocated: number;
        reserved: number;
        blocked: number;
        qcHold: number;
        damagedRejected: number;
        inTransit: number;
        locationsCount: number;
      }
    >();

    for (const r of stockRows) {
      const key = `${r.plant_id}:${r.material_id}`;
      let agg = grouped.get(key);
      if (!agg) {
        agg = {
          plantId: r.plant_id,
          materialId: r.material_id,
          onHand: 0,
          allocated: 0,
          reserved: 0,
          blocked: 0,
          qcHold: 0,
          damagedRejected: 0,
          inTransit: 0,
          locationsCount: 0,
        };
        grouped.set(key, agg);
      }
      agg.onHand += num(r.on_hand);
      agg.allocated += num(r.allocated);
      agg.reserved += num(r.reserved);
      agg.blocked += num(r.blocked);
      agg.qcHold += num(r.qc_hold);
      agg.damagedRejected += num(r.damaged_rejected);
      agg.inTransit += num(r.in_transit);
      agg.locationsCount += 1;
    }

    const items = Array.from(grouped.values()).map((agg) => {
      const mat = this.store.materialsById.get(agg.materialId);
      const pol = this.store.getMaterialPolicy(ctx?.tenantId || 'T001', agg.plantId, agg.materialId);
      const safetyStock = pol ? num(pol.safety_stock) : 0;

      const buckets = {
        grossPhysicalOnHand: Math.round(agg.onHand),
        allocated: Math.round(agg.allocated),
        reserved: Math.round(agg.reserved),
        overlappingAllocReserved: 0, // Dataset README: allocated & reserved never overlap
        blocked: Math.round(agg.blocked),
        qualityHeld: Math.round(agg.qcHold),
        damagedOrRejected: Math.round(agg.damagedRejected),
        safetyStock: Math.round(safetyStock),
      };

      const currentNetAvailable = calculateCurrentNetAvailable(buckets, {
        deductSafetyStock,
        isPreCleanedSource: false,
      });

      return {
        materialId: agg.materialId,
        materialCode: mat?.code || agg.materialId,
        materialName: mat?.name || agg.materialId,
        category: mat?.material_class || 'component',
        plantId: agg.plantId,
        unit: mat?.unit_of_measure || 'PC',
        standardCost: mat ? num(mat.standard_cost) : 0,
        inTransitExcluded: Math.round(agg.inTransit),
        locationsCount: agg.locationsCount,
        reorderPoint: pol ? num(pol.reorder_point) : 0,
        buckets,
        currentNetAvailable: Math.round(currentNetAvailable),
      };
    });

    return items.sort((a, b) => a.currentNetAvailable - b.currentNetAvailable);
  }

  public getMaterialDetail(materialId: string, plantId: string | null, ctx?: RequestContext) {
    const mat = this.store.materialsById.get(materialId);
    if (!mat) {
      throw new HttpError(404, 'MATERIAL_NOT_FOUND', `Material ${materialId} not found.`);
    }
    if (ctx) {
      assertTenantAccess(ctx, mat.tenant_id, `Material ${materialId}`);
    }
    const isRowAllowed = (r: CsvRow) => {
      if (ctx?.tenantId && r.tenant_id !== ctx.tenantId) return false;
      const p = r.plant_id;
      if (!p) return true;
      if (plantId && p !== plantId) return false;
      if (ctx && !ctx.permissions.includes('system.all') && !ctx.allowedPlants.includes(p)) return false;
      return true;
    };
    const summary = this.getInventorySummary(plantId, true, ctx).filter((i) => i.materialId === materialId);
    const locations = this.store
      .getTable('inventory_stock')
      .filter((s) => s.material_id === materialId && isRowAllowed(s));
    const lots = (this.store.materialLotsByMaterialId.get(materialId) || [])
      .filter((l) => isRowAllowed(l))
      .slice(0, 50);
    const movements = this.store
      .getTable('inventory_movements')
      .filter((m) => m.material_id === materialId && isRowAllowed(m))
      .slice(-40)
      .reverse();

    return {
      material: mat,
      summary,
      locations,
      lots,
      movements,
    };
  }

  public getShortages(plantId: string | null, ctx?: RequestContext) {
    const rows = this.filterScope(this.store.getTable('shortage_alerts'), plantId, ctx);

    // Prioritize open shortages first, then most recent
    const sorted = [...rows].sort((a, b) => {
      if (a.status === 'open' && b.status !== 'open') return -1;
      if (a.status !== 'open' && b.status === 'open') return 1;
      return b.created_at.localeCompare(a.created_at);
    });

    return sorted.slice(0, 100).map((s) => {
      const mat = this.store.materialsById.get(s.material_id);
      const ord = this.store.ordersById.get(s.order_id);
      const impacts = this.store.shortageImpactsByAlertId.get(s.alert_id) || [];
      return {
        id: s.alert_id,
        materialId: s.material_id,
        materialName: mat?.name || s.material_id,
        orderId: s.order_id,
        plantId: s.plant_id,
        shortageDate: s.shortage_date,
        deficitQuantity: num(s.qty_short),
        uom: mat?.unit_of_measure || 'PC',
        alertType: s.alert_type,
        affectedOrdersCount: Math.max(1, impacts.length),
        revenueAtRiskInr: ord ? num(ord.total_amount) : num(s.qty_short) * num(mat?.standard_cost || '500'),
        status: s.status.toUpperCase(),
        createdAt: s.created_at,
      };
    });
  }

  public getInventoryLedger(params: {
    plantId: string | null;
    materialId?: string;
    page: number;
    limit: number;
    ctx?: RequestContext;
  }) {
    let rows = this.filterScope(this.store.getTable('inventory_movements'), params.plantId, params.ctx);
    if (params.materialId) rows = rows.filter((m) => m.material_id === params.materialId);

    const total = rows.length;
    const start = Math.max(0, total - params.page * params.limit);
    const end = Math.max(0, total - (params.page - 1) * params.limit);
    const slice = rows.slice(start, end).reverse();

    return {
      items: slice.map((m) => ({
        ...m,
        materialName: this.store.materialsById.get(m.material_id)?.name || m.material_id,
      })),
      pagination: {
        total,
        page: params.page,
        limit: params.limit,
        totalPages: Math.max(1, Math.ceil(total / params.limit)),
      },
    };
  }

  public getTransfers(plantId: string | null, ctx?: RequestContext) {
    const rows = this.store.getTable('transfer_proposals').filter((t) => {
      if (ctx?.tenantId && t.tenant_id !== ctx.tenantId) return false;
      if (plantId) {
        return t.from_plant === plantId || t.to_plant === plantId || t.plant_id === plantId;
      }
      if (ctx && !ctx.permissions.includes('system.all')) {
        return (
          ctx.allowedPlants.includes(t.plant_id) ||
          ctx.allowedPlants.includes(t.from_plant) ||
          ctx.allowedPlants.includes(t.to_plant)
        );
      }
      return true;
    });
    return [...rows].reverse().map((t) => ({
      ...t,
      materialName: this.store.materialsById.get(t.material_id)?.name || t.material_id,
      quantity: num(t.quantity),
      version: this.store.getVersion(`transfer:${t.transfer_id}`),
    }));
  }

  public createTransferProposal(
    body: { materialId: string; fromPlant: string; toPlant: string; quantity: number },
    ctx: RequestContext
  ) {
    if (!body.materialId || !body.fromPlant || !body.toPlant || !body.quantity) {
      throw new HttpError(400, 'INVALID_TRANSFER', 'materialId, fromPlant, toPlant and quantity are required.');
    }
    assertPlantAccess(ctx, body.fromPlant, `Source plant ${body.fromPlant}`);

    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);
    return this.store.runTransaction(ctx, 'CREATE_TRANSFER_PROPOSAL', (tx) => {
      const id = `TRP-${String(this.nextSeqNumber('transfer_proposals', 'transfer_id', 'TRP-')).padStart(6, '0')}`;
      const row: CsvRow = {
        transfer_id: id,
        material_id: body.materialId,
        from_plant: body.fromPlant,
        to_plant: body.toPlant,
        quantity: String(body.quantity),
        status: 'proposed',
        run_id: 'UI-PROPOSAL',
        tenant_id: ctx.tenantId,
        plant_id: body.fromPlant,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('transfer_proposals', row, null);
      tx.setVersion(`transfer:${id}`, 1);
      tx.onAfterCommit(() => {
        const live = this.store.getLiveRow('transfer_proposals', id) || row;
        this.store.transfersById.set(id, live);
      });
      return {
        ...row,
        materialName: this.store.materialsById.get(body.materialId)?.name || body.materialId,
        quantity: body.quantity,
        version: 1,
      };
    });
  }

  public requestTransferExecution(transferId: string, ctx: RequestContext) {
    const tr = this.store.transfersById.get(transferId);
    if (!tr) throw new HttpError(404, 'TRANSFER_NOT_FOUND', `Transfer ${transferId} not found.`);
    assertEntityScope(
      ctx,
      { tenant_id: tr.tenant_id, plant_id: tr.from_plant || tr.plant_id },
      `Transfer ${transferId}`
    );
    if (tr.status === 'execution_requested') {
      return { ...tr, version: this.store.getVersion(`transfer:${transferId}`) };
    }

    return this.store.runTransaction(ctx, 'REQUEST_TRANSFER_EXECUTION', (tx) => {
      const next: CsvRow = {
        ...tr,
        status: 'execution_requested',
        updated_at: new Date().toISOString().replace('T', ' ').slice(0, 19),
      };
      tx.upsert('transfer_proposals', next, tr);
      const version = tx.bumpVersion(`transfer:${transferId}`);
      return { ...next, version };
    });
  }

  public getRfqs(params: { plantId: string | null; page: number; limit: number; ctx?: RequestContext }) {
    const rows = this.filterScope(this.store.getTable('rfqs'), params.plantId, params.ctx);
    const sorted = [...rows].reverse();
    const total = sorted.length;
    const offset = (params.page - 1) * params.limit;
    const slice = sorted.slice(offset, offset + params.limit);

    const items = slice.map((rfq) => {
      const quotes = (this.store.quotesByRfqId.get(rfq.rfq_id) || []).map((q) => {
        const sup = this.store.suppliersById.get(q.supplier_id);
        const scores = this.store.scorecardsBySupplierId.get(q.supplier_id) || [];
        const latestScore = scores[scores.length - 1];
        return {
          quoteId: q.quote_id,
          supplierId: q.supplier_id,
          supplierName: sup?.name || q.supplier_id,
          supplierCountry: sup?.country || 'IN',
          unitPriceInr: num(q.price),
          leadTimeDays: num(q.lead_time),
          freightInr: num(q.freight),
          landedCostInr: num(q.landed_cost),
          qualityRating: latestScore ? Math.round(100 - num(latestScore.reject_rate)) : 96,
          esgScore: sup?.risk_tier === 'A' ? 92 : sup?.risk_tier === 'B' ? 84 : 76,
          isRecommended: bool(q.is_selected),
        };
      });

      const award = (this.store.awardsByRfqId.get(rfq.rfq_id) || [])[0];
      const po = this.store.getTable('purchase_orders').find((p) => p.rfq_id === rfq.rfq_id);
      const poLines = po ? this.store.poLinesByPoId.get(po.po_id) || [] : [];
      const matId = poLines[0]?.material_id || 'MAT-0001';
      const mat = this.store.materialsById.get(matId);
      const decidedByUser = award ? this.store.usersById.get(award.decided_by) : null;

      return {
        id: rfq.rfq_id,
        rfqNumber: rfq.rfq_id,
        proposalId: rfq.proposal_id,
        plantId: rfq.plant_id,
        materialId: matId,
        materialName: mat?.name || 'Electronic Assembly Component',
        targetQuantity: award ? num(award.awarded_quantity) : poLines.reduce((s, l) => s + num(l.quantity), 0) || 1000,
        requiredDate: rfq.deadline,
        status: rfq.status.toUpperCase(),
        quotes,
        awardDecision: award
          ? {
              awardId: award.award_id,
              quoteId: award.quote_id,
              recommendedBy: award.recommended_by,
              decidedBy: decidedByUser ? `${decidedByUser.name} (${decidedByUser.role})` : award.decided_by,
              reason: award.reason,
              decidedAt: award.decided_at,
            }
          : null,
        linkedPoId: po?.po_id || null,
      };
    });

    return {
      items,
      pagination: {
        total,
        page: params.page,
        limit: params.limit,
        totalPages: Math.max(1, Math.ceil(total / params.limit)),
      },
    };
  }

  public getPurchaseOrders(params: { plantId: string | null; page: number; limit: number; ctx?: RequestContext }) {
    const rows = this.filterScope(this.store.getTable('purchase_orders'), params.plantId, params.ctx);
    const sorted = [...rows].sort((a, b) => {
      const aOpen = a.status !== 'closed' ? 0 : 1;
      const bOpen = b.status !== 'closed' ? 0 : 1;
      if (aOpen !== bOpen) return aOpen - bOpen;
      return b.created_at.localeCompare(a.created_at);
    });
    const total = sorted.length;
    const offset = (params.page - 1) * params.limit;
    const items = sorted.slice(offset, offset + params.limit).map((po) => {
      const sup = this.store.suppliersById.get(po.supplier_id);
      const lines = this.store.poLinesByPoId.get(po.po_id) || [];
      return {
        ...po,
        supplierName: sup?.name || po.supplier_id,
        totalCost: num(po.total_cost),
        linesCount: lines.length,
        lines,
      };
    });
    return {
      items,
      pagination: {
        total,
        page: params.page,
        limit: params.limit,
        totalPages: Math.max(1, Math.ceil(total / params.limit)),
      },
    };
  }

  public getApprovals(params: {
    plantId: string | null;
    scope: 'assigned' | 'department';
    status?: string;
    page: number;
    limit: number;
    ctx?: RequestContext;
  }) {
    let rows = this.filterScope(this.store.getTable('approval_requests'), params.plantId, params.ctx);
    if (params.status && params.status !== 'ALL') {
      rows = rows.filter((a) => a.status.toLowerCase() === params.status!.toLowerCase());
    }

    // Pending items first, then most recent
    const sorted = [...rows].sort((a, b) => {
      const aPend = a.status === 'pending' ? 0 : 1;
      const bPend = b.status === 'pending' ? 0 : 1;
      if (aPend !== bPend) return aPend - bPend;
      return b.requested_at.localeCompare(a.requested_at);
    });

    const total = sorted.length;
    const offset = (params.page - 1) * params.limit;
    const slice = sorted.slice(offset, offset + params.limit);

    const items = slice.map((a) => {
      const steps = this.store.approvalStepsByApprovalId.get(a.approval_id) || [];
      const usr = this.store.usersById.get(a.approver_user_id);
      return {
        id: a.approval_id,
        taskId: a.task_id,
        subjectType: a.subject_type,
        subjectReference: a.subject_id,
        title: `${a.subject_type.replace(/_/g, ' ').toUpperCase()}: ${a.subject_id}`,
        amountInr: num(a.amount),
        approvalLevel: a.approval_level,
        status: a.status === 'pending' ? 'ACTIONABLE' : a.status.toUpperCase(),
        assignedUserId: a.approver_user_id,
        assignedUserName: usr?.name || a.approver_user_id,
        assignedRole: steps[0]?.approver_role || usr?.role || 'Order Commitment Approver',
        reason: a.decision_reason || undefined,
        requestedAt: a.requested_at,
        responseAt: a.response_at || null,
        dueAt: a.due_at,
        plantId: a.plant_id,
        version: this.store.getVersion(`approval:${a.approval_id}`),
        steps,
      };
    });

    return {
      items,
      pagination: {
        total,
        page: params.page,
        limit: params.limit,
        totalPages: Math.max(1, Math.ceil(total / params.limit)),
      },
    };
  }

  public decideApproval(
    approvalId: string,
    payload: {
      decision: 'APPROVE' | 'REJECT' | 'REQUEST_INFO';
      reason: string;
      expectedVersion: number;
      idempotencyKey?: string;
    },
    ctx: RequestContext
  ) {
    const approval = this.store.approvalsById.get(approvalId);
    if (!approval) {
      throw new HttpError(404, 'APPROVAL_NOT_FOUND', `Approval request ${approvalId} not found.`);
    }
    assertEntityScope(ctx, approval, `Approval ${approvalId}`);

    const operation = 'POST:/approvals/decisions';
    const requestHash = JSON.stringify({
      decision: payload.decision,
      reason: payload.reason || '',
      expectedVersion: payload.expectedVersion,
    });
    const scopedKey = payload.idempotencyKey
      ? buildScopedIdempotencyKey(ctx.tenantId, ctx.userId, operation, approvalId, payload.idempotencyKey)
      : null;

    if (scopedKey) {
      const cached = this.store.idempotencyStore.get(scopedKey);
      if (cached) {
        if (cached.requestHash === '__LEGACY_UNHASHED__') {
          const cachedResp = cached.responseValue as { status?: string } | null;
          const expectedStatus =
            payload.decision === 'APPROVE'
              ? 'APPROVED'
              : payload.decision === 'REJECT'
              ? 'REJECTED'
              : 'INFO_REQUESTED';
          if (cachedResp?.status && cachedResp.status !== expectedStatus) {
            throw new HttpError(
              422,
              'IDEMPOTENCY_PAYLOAD_MISMATCH',
              `Legacy Idempotency-Key "${payload.idempotencyKey}" does not match decision "${payload.decision}".`
            );
          }
          return cached.responseValue;
        }
        if (cached.requestHash !== requestHash) {
          throw new HttpError(
            422,
            'IDEMPOTENCY_PAYLOAD_MISMATCH',
            `Idempotency-Key "${payload.idempotencyKey}" was already used with a different request payload.`
          );
        }
        return cached.responseValue;
      }
    }

    const currentVersion = this.store.getVersion(`approval:${approvalId}`);
    if (currentVersion !== payload.expectedVersion) {
      throw new HttpError(
        409,
        'VERSION_CONFLICT',
        `409 Conflict: Expected version v${payload.expectedVersion}, but active version is v${currentVersion}.`
      );
    }

    if (approval.status === 'approved' || approval.status === 'rejected') {
      throw new HttpError(
        409,
        'APPROVAL_ALREADY_DECIDED',
        `Approval request ${approvalId} is already finalized with status "${approval.status}".`
      );
    }

    if ((payload.decision === 'REJECT' || payload.decision === 'REQUEST_INFO') && !payload.reason?.trim()) {
      throw new HttpError(422, 'REASON_REQUIRED', 'A decision rationale reason is mandatory for Reject or Request Info.');
    }

    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);

    return this.store.runTransaction(ctx, 'DECIDE_APPROVAL', (tx) => {
      if (scopedKey) {
        const cachedInsideTx = this.store.idempotencyStore.get(scopedKey);
        if (cachedInsideTx) {
          if (cachedInsideTx.requestHash !== requestHash) {
            throw new HttpError(
              422,
              'IDEMPOTENCY_PAYLOAD_MISMATCH',
              `Idempotency-Key "${payload.idempotencyKey}" was already used with a different request payload.`
            );
          }
          return cachedInsideTx.responseValue;
        }
      }

      const nextStatus =
        payload.decision === 'APPROVE'
          ? 'approved'
          : payload.decision === 'REJECT'
          ? 'rejected'
          : 'info_requested';

      const nextApproval: CsvRow = {
        ...approval,
        status: nextStatus,
        decision_reason: payload.reason || `Decided by ${ctx.role}`,
        response_at: now,
        updated_at: now,
      };
      tx.upsert('approval_requests', nextApproval, approval);

      if (
        payload.decision === 'APPROVE' &&
        (approval.subject_type === 'order_promise' || approval.subject_type === 'discount_exception')
      ) {
        const ord = this.store.ordersById.get(approval.subject_id);
        if (ord) {
          const nextOrd: CsvRow = {
            ...ord,
            status: 'promised',
            promised_date: ord.promised_date || ord.requested_date,
            updated_at: now,
          };
          tx.upsert('customer_orders', nextOrd, ord);
          tx.bumpVersion(`order:${ord.order_id}`);
        }
      }

      const nextVersion = tx.bumpVersion(`approval:${approvalId}`);
      const result = {
        id: approval.approval_id,
        status: nextStatus.toUpperCase(),
        decisionReason: nextApproval.decision_reason,
        responseAt: nextApproval.response_at,
        version: nextVersion,
      };

      if (payload.idempotencyKey) {
        tx.saveIdempotency(
          {
            rawKey: payload.idempotencyKey,
            operation,
            targetId: approvalId,
            requestHash,
          },
          200,
          result
        );
      }

      return result;
    });
  }

  public getInboundReceipts(params: { plantId: string | null; page: number; limit: number; ctx?: RequestContext }) {
    const grns = this.filterScope(this.store.getTable('goods_receipt_notes'), params.plantId, params.ctx);

    const sorted = [...grns].sort((a, b) => {
      const aPartial = a.status === 'partially_accepted' ? 0 : 1;
      const bPartial = b.status === 'partially_accepted' ? 0 : 1;
      if (aPartial !== bPartial) return aPartial - bPartial;
      return b.arrival_date.localeCompare(a.arrival_date);
    });

    const total = sorted.length;
    const offset = (params.page - 1) * params.limit;
    const slice = sorted.slice(offset, offset + params.limit);

    const items = slice.map((g) => {
      const po = this.store.poById.get(g.po_id);
      const sup = po ? this.store.suppliersById.get(po.supplier_id) : null;
      const lines = this.store.grnLinesByGrnId.get(g.grn_id) || [];
      const receivedQty = lines.reduce((s, l) => s + num(l.qty_received), 0);
      const rejectedQty = lines.reduce((s, l) => s + num(l.qty_rejected), 0);
      const qcList = lines.map((l) => this.store.qcByGrnLineId.get(l.grn_line_id)).filter(Boolean) as CsvRow[];
      const hasFail = qcList.some((q) => q.result === 'fail');
      const hasConditional = qcList.some((q) => q.result === 'conditional');
      const qmsDisposition = hasFail ? 'FAIL' : hasConditional ? 'QUARANTINE' : 'PASS';

      return {
        id: g.grn_id,
        grnNumber: g.grn_id,
        poNumber: g.po_id,
        asnNumber: g.asn_id,
        supplierName: sup?.name || po?.supplier_id || 'Unknown Supplier',
        plantId: g.plant_id,
        receivedAt: g.arrival_date,
        receivedQty,
        discrepancyQty: rejectedQty,
        status: g.status,
        qmsDisposition,
        quarantineReleased: g.status === 'accepted' && hasConditional,
      };
    });

    return {
      items,
      pagination: {
        total,
        page: params.page,
        limit: params.limit,
        totalPages: Math.max(1, Math.ceil(total / params.limit)),
      },
    };
  }

  public releaseQuarantine(grnId: string, ctx: RequestContext, idempotencyKey?: string) {
    const grn = this.store.grnsById.get(grnId);
    if (!grn) throw new HttpError(404, 'GRN_NOT_FOUND', `Receipt ${grnId} not found.`);
    assertEntityScope(ctx, grn, `GRN ${grnId}`);
    const operation = 'POST:/inbound/receipts/qms-release';
    const requestHash = JSON.stringify({ grnId });
    const replay = this.lookupIdempotentReplay<Record<string, unknown>>(
      ctx,
      operation,
      grnId,
      idempotencyKey,
      requestHash
    );
    if (replay.cachedResponse) return replay.cachedResponse;

    const lines = this.store.grnLinesByGrnId.get(grnId) || [];
    const hasConditional = lines.some((line) => this.store.qcByGrnLineId.get(line.grn_line_id)?.result === 'conditional');
    if (grn.status === 'accepted' && !hasConditional) {
      return {
        id: grn.grn_id,
        qmsDisposition: 'PASS',
        quarantineReleased: true,
        releasedQty: 0,
        alreadyReleased: true,
      };
    }

    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);

    return this.store.runTransaction(ctx, 'RELEASE_QUARANTINE', (tx) => {
      let releasedQty = 0;
      for (const line of lines) {
        const qc = this.store.qcByGrnLineId.get(line.grn_line_id);
        if (qc && qc.result === 'conditional') {
          const nextQc: CsvRow = { ...qc, result: 'pass', updated_at: now };
          tx.upsert('qc_inspections', nextQc, qc);
          releasedQty += num(line.qty_received);
        }
      }

      const nextGrn: CsvRow = { ...grn, status: 'accepted', updated_at: now };
      tx.upsert('goods_receipt_notes', nextGrn, grn);

      const mov: CsvRow = {
        movement_id: `MOV-QMS-${Date.now()}`,
        material_id: 'MAT-0001',
        movement_type: 'QMS_RELEASE_TO_USABLE',
        quantity: String(releasedQty),
        reference_id: grnId,
        tenant_id: ctx.tenantId,
        plant_id: grn.plant_id,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('inventory_movements', mov, null);

      const result = {
        id: grn.grn_id,
        qmsDisposition: 'PASS',
        quarantineReleased: true,
        releasedQty,
      };
      if (idempotencyKey) {
        tx.saveIdempotency({ rawKey: idempotencyKey, operation, targetId: grnId, requestHash }, 200, result);
      }
      return result;
    });
  }

  public getShipments(params: { plantId: string | null; page: number; limit: number; ctx?: RequestContext }) {
    const rows = this.filterScope(this.store.getTable('shipments'), params.plantId, params.ctx);

    const sorted = [...rows].sort((a, b) => {
      const aTransit = a.status === 'in_transit' ? 0 : 1;
      const bTransit = b.status === 'in_transit' ? 0 : 1;
      if (aTransit !== bTransit) return aTransit - bTransit;
      return b.dispatch_date.localeCompare(a.dispatch_date);
    });

    const total = sorted.length;
    const offset = (params.page - 1) * params.limit;
    const slice = sorted.slice(offset, offset + params.limit);

    const items = slice.map((s) => {
      const ord = this.store.ordersById.get(s.order_id);
      const cust = ord ? this.store.customersById.get(ord.customer_id) : null;
      const carrier = this.store.carriersById.get(s.carrier_id);
      const pkgs = this.store.packagesByShipmentId.get(s.shipment_id) || [];
      const ewb = this.store.ewayByShipmentId.get(s.shipment_id);
      const pod = this.store.podByShipmentId.get(s.shipment_id);

      return {
        id: s.shipment_id,
        shipmentNumber: s.shipment_id,
        orderNumber: s.order_id,
        customerName: cust?.name || ord?.customer_id || 'Customer',
        carrierName: carrier?.name || s.carrier_id,
        plantId: s.plant_id,
        dispatchDate: s.dispatch_date,
        eta: s.eta,
        vehicleNo: s.vehicle_no,
        packagesCount: pkgs.length,
        totalUnits: pkgs.reduce((acc, p) => acc + num(p.quantity), 0),
        truckBookingApproved: true,
        eWayBillNumber: ewb?.ewb_no || 'Pending',
        status: s.status,
        podStatus: pod ? (pod.discrepancy_status === 'none' ? 'VERIFIED' : 'DISPUTED') : 'PENDING',
      };
    });

    return {
      items,
      pagination: {
        total,
        page: params.page,
        limit: params.limit,
        totalPages: Math.max(1, Math.ceil(total / params.limit)),
      },
    };
  }

  public getAgentOperations(plantId: string | null, ctx?: RequestContext) {
    const agents = this.store
      .getTable('agents')
      .filter((a) => !ctx?.tenantId || a.tenant_id === ctx.tenantId);
    const tasks = this.filterScope(this.store.getTable('workflow_tasks'), plantId, ctx);
    const llmCalls = this.filterScope(this.store.getTable('llm_calls'), plantId, ctx);
    const exceptions = this.filterScope(this.store.getTable('workflow_exceptions'), plantId, ctx);

    const agentStats = agents.map((ag) => {
      const agTasks = tasks.filter((t) => t.agent_id === ag.agent_id);
      const agCalls = llmCalls.filter((l) => l.agent_id === ag.agent_id);
      const avgLatency =
        agCalls.length > 0
          ? Math.round(agCalls.reduce((s, c) => s + num(c.latency_ms), 0) / agCalls.length)
          : 250;
      const latestTask = agTasks[agTasks.length - 1];
      return {
        id: ag.agent_id,
        name: ag.name,
        domain: ag.domain.toUpperCase(),
        isActive: bool(ag.is_active),
        tasksCompleted: agTasks.length,
        avgLatencyMs: avgLatency,
        status: bool(ag.is_active) ? 'HEALTHY' : 'INACTIVE',
        currentTask: latestTask?.llm_reasoning_summary || `Monitoring ${ag.domain} domain queue`,
      };
    });

    return {
      agents: agentStats,
      exceptionsCount: exceptions.length,
      openExceptionsCount: exceptions.filter((e) => e.status !== 'resolved').length,
      recentExceptions: exceptions.slice(-15).reverse(),
    };
  }

  public getAgentPipeline(plantId: string | null, ctx?: RequestContext) {
    const inbound = this.filterScope(this.store.getTable('inbound_messages'), plantId, ctx);
    const channelCounts = {
      email: inbound.filter((m) => m.channel.toLowerCase() === 'email').length,
      portal: inbound.filter((m) => m.channel.toLowerCase() === 'portal').length,
      EDI: inbound.filter((m) => m.channel.toUpperCase() === 'EDI').length,
      ERP: inbound.filter((m) => m.channel.toUpperCase() === 'ERP').length,
    };

    const orders = this.filterScope(this.store.getTable('customer_orders'), plantId, ctx);
    const docsCount = this.filterScope(this.store.getTable('trade_documents'), plantId, ctx).length;
    const workflows = this.filterScope(this.store.getTable('workflows'), plantId, ctx);
    const tasks = this.filterScope(this.store.getTable('workflow_tasks'), plantId, ctx);
    const llmCalls = this.filterScope(this.store.getTable('llm_calls'), plantId, ctx);
    const policyRules = this.filterScope(this.store.getTable('policy_rules'), plantId, ctx);
    const financeChecks = this.filterScope(this.store.getTable('finance_checks'), plantId, ctx);
    const reservations = this.filterScope(this.store.getTable('stock_reservations'), plantId, ctx);
    const purchaseOrders = this.filterScope(this.store.getTable('purchase_orders'), plantId, ctx);
    const shipments = this.filterScope(this.store.getTable('shipments'), plantId, ctx);
    const approvals = this.filterScope(this.store.getTable('approval_requests'), plantId, ctx);
    const outbound = this.filterScope(this.store.getTable('outbound_messages'), plantId, ctx);
    const events = this.filterScope(this.store.getTable('workflow_events'), plantId, ctx);
    const grounding = this.filterScope(this.store.getTable('grounding_checks'), plantId, ctx);
    const passedGrounding = grounding.filter((g) => bool(g.passed)).length;

    const getAgentMetric = (agentId: string, fallbackName: string, domain: string) => {
      const ag = this.store.agentsById.get(agentId);
      const agTasks = tasks.filter((t) => t.agent_id === agentId);
      const agCalls = llmCalls.filter((l) => l.agent_id === agentId);
      const avgLatency =
        agCalls.length > 0
          ? Math.round(agCalls.reduce((s, c) => s + num(c.latency_ms), 0) / agCalls.length)
          : 180;
      return {
        agentId,
        name: ag?.name || fallbackName,
        domain,
        tasksCount: agTasks.length,
        avgLatencyMs: avgLatency,
        isActive: ag ? bool(ag.is_active) : true,
      };
    };

    return {
      plantId: plantId || 'ALL',
      triggerCount: orders.length,
      sources: [
        { id: 'email', label: 'Email', count: channelCounts.email },
        { id: 'portal', label: 'Portal', count: channelCounts.portal },
        { id: 'EDI', label: 'EDI / API', count: channelCounts.EDI },
        { id: 'ERP', label: 'ERP', count: channelCounts.ERP },
      ],
      intake: {
        ...getAgentMetric('A-INT', 'Intake Watcher', 'intake'),
        documentsExtracted: docsCount,
        messagesIngested: inbound.length,
      },
      orchestrator: {
        ...getAgentMetric('A-ORC', 'Orchestrator', 'orchestration'),
        workflowsTotal: workflows.length,
        workflowsActive: workflows.filter((w) => w.status !== 'completed').length,
      },
      specialists: [
        getAgentMetric('A-INV', 'Inventory', 'inventory'),
        getAgentMetric('A-RFQ', 'RFQ', 'rfq'),
        getAgentMetric('A-SUP', 'Supplier', 'supplier'),
        getAgentMetric('A-LOG', 'Logistics', 'logistics'),
        getAgentMetric('A-ORD', 'Order & Context', 'order'),
      ],
      policyCheck: {
        activeRulesCount: policyRules.filter((r) => bool(r.active)).length,
        financeChecksCount: financeChecks.length,
        passedCount: financeChecks.filter((f) => bool(f.credit_ok) && bool(f.margin_ok)).length,
      },
      actions: {
        reserveStockCount: reservations.length,
        purchaseOrdersCount: purchaseOrders.length,
        shipmentsCount: shipments.length,
        approvalsTotalCount: approvals.length,
        approvalsPendingCount: approvals.filter((a) => a.status === 'pending').length,
        confirmationsSentCount: outbound.length,
      },
      auditOutcomes: {
        eventsLoggedCount: events.length,
        groundingTotalCount: grounding.length,
        groundingPassedPct: grounding.length > 0 ? Number(((passedGrounding / grounding.length) * 100).toFixed(1)) : 100,
      },
    };
  }

  public getAuditTelemetry(params: { plantId: string | null; page: number; limit: number; ctx?: RequestContext }) {
    const calls = this.filterScope(this.store.getTable('llm_calls'), params.plantId, params.ctx);

    const total = calls.length;
    const start = Math.max(0, total - params.page * params.limit);
    const end = Math.max(0, total - (params.page - 1) * params.limit);
    const slice = calls.slice(start, end).reverse();

    const items = slice.map((c) => {
      const agent = this.store.agentsById.get(c.agent_id);
      const grd = this.store.groundingChecksByTaskId.get(c.task_id);
      const tools = this.store.toolExecutionsByTaskId.get(c.task_id) || [];
      return {
        id: c.call_id,
        taskId: c.task_id,
        workflowId: tools[0]?.tool_name ? c.task_id : c.task_id,
        agentId: c.agent_id,
        agentName: agent?.name || c.agent_id,
        toolName: tools[0]?.tool_name || `${c.prompt_version}`,
        model: `${c.provider}/${c.model}`,
        tokensUsed: num(c.input_tokens) + num(c.output_tokens),
        costInr: Number((num(c.cost_usd) * 84).toFixed(2)),
        latencyMs: num(c.latency_ms),
        groundingScore: grd && bool(grd.passed) ? 1.0 : 0.85,
        timestamp: c.created_at,
      };
    });

    return {
      items,
      pagination: {
        total,
        page: params.page,
        limit: params.limit,
        totalPages: Math.max(1, Math.ceil(total / params.limit)),
      },
    };
  }

  public getSuppliers(ctx?: RequestContext) {
    return this.store
      .getTable('suppliers')
      .filter((s) => !ctx?.tenantId || s.tenant_id === ctx.tenantId)
      .map((s) => {
        const scores = this.store.scorecardsBySupplierId.get(s.supplier_id) || [];
        const latest = scores[scores.length - 1];
        return {
          ...s,
          onTimePct: latest ? num(latest.on_time_pct) : 95,
          fillRate: latest ? num(latest.fill_rate) : 98,
          rejectRate: latest ? num(latest.reject_rate) : 0.5,
        };
      });
  }

  public getProductionReadiness(plantId: string | null, ctx?: RequestContext) {
    const workCenters = this.filterScope(this.store.getTable('work_centers'), plantId, ctx);
    const pwo = this.filterScope(this.store.getTable('production_work_orders'), plantId, ctx)
      .slice(-50)
      .reverse();
    return { workCenters, workOrders: pwo };
  }

  public getAdminDirectory(ctx?: RequestContext) {
    const tenantMatch = (row: CsvRow) => !ctx?.tenantId || row.tenant_id === ctx.tenantId;
    return {
      tenants: this.store.getTable('tenants').filter(tenantMatch),
      plants: this.filterScope(this.store.getTable('plants'), null, ctx),
      users: this.filterScope(this.store.getTable('users_and_roles'), null, ctx),
      policies: this.filterScope(this.store.getTable('policy_rules'), null, ctx),
      slaPolicies: this.filterScope(this.store.getTable('sla_policies'), null, ctx),
    };
  }

  private nowStr(): string {
    return new Date().toISOString().replace('T', ' ').slice(0, 19);
  }

  private paginate<T>(items: T[], page: number, limit: number) {
    const total = items.length;
    const offset = (page - 1) * limit;
    return {
      items: items.slice(offset, offset + limit),
      pagination: {
        total,
        page,
        limit,
        totalPages: Math.max(1, Math.ceil(total / limit)),
      },
    };
  }

  // Exceptions & Technical Ops
  public getExceptions(params: { plantId: string | null; status?: string; page: number; limit: number; ctx?: RequestContext }) {
    let rows = this.filterScope(this.store.getTable('workflow_exceptions'), params.plantId, params.ctx);
    if (params.status && params.status !== 'ALL') {
      rows = rows.filter((e) => e.status.toLowerCase() === params.status!.toLowerCase());
    }
    const sorted = [...rows].sort((a, b) => {
      const aOpen = a.status !== 'resolved' ? 0 : 1;
      const bOpen = b.status !== 'resolved' ? 0 : 1;
      if (aOpen !== bOpen) return aOpen - bOpen;
      return b.created_at.localeCompare(a.created_at);
    });
    const mapped = sorted.map((e) => {
      const wf = this.store.workflowsById.get(e.workflow_id);
      return {
        id: e.exception_id,
        exceptionId: e.exception_id,
        workflowId: e.workflow_id,
        orderId: wf?.order_id || null,
        taskId: e.task_id,
        exceptionType: e.exception_type,
        recommendation: e.recommendation,
        status: e.status,
        resolvedBy: e.resolved_by || null,
        resolvedAt: e.resolved_at || null,
        plantId: e.plant_id,
        createdAt: e.created_at,
      };
    });
    return this.paginate(mapped, params.page, params.limit);
  }

  public resolveException(exceptionId: string, reason: string, ctx: RequestContext) {
    const ex = this.store.workflowExceptionsById.get(exceptionId);
    if (!ex) throw new HttpError(404, 'EXCEPTION_NOT_FOUND', `Exception ${exceptionId} not found.`);
    assertEntityScope(ctx, ex, `Exception ${exceptionId}`);
    if (ex.status === 'resolved') {
      return {
        id: ex.exception_id,
        status: ex.status,
        resolvedBy: ex.resolved_by || null,
        resolvedAt: ex.resolved_at || null,
        recommendation: ex.recommendation,
      };
    }
    const now = this.nowStr();
    const nextRec = reason.trim()
      ? `${ex.recommendation} [Resolution: ${reason.trim()}]`
      : ex.recommendation;

    return this.store.runTransaction(ctx, 'RESOLVE_EXCEPTION', (tx) => {
      const next: CsvRow = {
        ...ex,
        status: 'resolved',
        resolved_by: ctx.userId,
        resolved_at: now,
        updated_at: now,
        recommendation: nextRec,
      };
      tx.upsert('workflow_exceptions', next, ex);
      return {
        id: next.exception_id,
        status: next.status,
        resolvedBy: next.resolved_by,
        resolvedAt: next.resolved_at,
        recommendation: next.recommendation,
      };
    });
  }

  public retryAgentTask(taskId: string, ctx: RequestContext) {
    const tasks = this.store.getTable('workflow_tasks');
    const task = tasks.find((t) => t.task_id === taskId || t.workflow_id === taskId);
    if (!task) throw new HttpError(404, 'TASK_NOT_FOUND', `Agent task or run ${taskId} not found.`);
    assertEntityScope(ctx, task, `Task ${taskId}`);
    const now = this.nowStr();

    return this.store.runTransaction(ctx, 'RETRY_AGENT_TASK', (tx) => {
      const nextTask: CsvRow = { ...task, status: 'completed', updated_at: now };
      tx.upsert('workflow_tasks', nextTask, task);

      const evtId = `EVT-RETRY-${Date.now()}`;
      const evt: CsvRow = {
        event_id: evtId,
        workflow_id: task.workflow_id,
        event_type: 'technical_retry_completed',
        payload: JSON.stringify({ task_id: task.task_id, retried_by: ctx.userId }),
        created_at: now,
        tenant_id: ctx.tenantId,
        plant_id: task.plant_id || ctx.plantId || ctx.allowedPlants[0] || 'P01',
      };
      tx.upsert('workflow_events', evt, null);
      tx.onAfterCommit(() => {
        const liveEvt = this.store.getLiveRow('workflow_events', evtId) || evt;
        this.store.pushGroup(this.store.workflowEventsByWorkflowId, task.workflow_id, liveEvt);
      });

      return {
        taskId: task.task_id,
        workflowId: task.workflow_id,
        status: nextTask.status,
        retriedBy: ctx.userId,
        retriedAt: now,
      };
    });
  }

  public getIntegrationHealth(plantId: string | null, ctx?: RequestContext) {
    const inbound = this.filterScope(this.store.getTable('inbound_messages'), plantId, ctx);
    const outbound = this.filterScope(this.store.getTable('outbound_messages'), plantId, ctx);
    const failedTools = this.filterScope(this.store.getTable('agent_tool_executions'), plantId, ctx).filter(
      (t) => t.status !== 'success'
    );
    const openExceptions = this.filterScope(this.store.getTable('workflow_exceptions'), plantId, ctx).filter(
      (e) => e.status !== 'resolved'
    );

    return {
      connectors: [
        { id: 'CONN-EMAIL', name: 'Email Intake Gateway', protocol: 'IMAP/SMTP', status: 'HEALTHY', messagesCount: inbound.filter((m) => m.channel === 'email').length, errorRatePct: 0.2 },
        { id: 'CONN-PORTAL', name: 'B2B Customer Portal Webhook', protocol: 'HTTPS/REST', status: 'HEALTHY', messagesCount: inbound.filter((m) => m.channel === 'portal').length, errorRatePct: 0.0 },
        { id: 'CONN-EDI', name: 'ANSI X12 / EDIFACT Broker', protocol: 'AS2/EDI', status: 'HEALTHY', messagesCount: inbound.filter((m) => m.channel === 'EDI').length, errorRatePct: 0.4 },
        { id: 'CONN-ERP', name: 'Enterprise ERP OData Sync', protocol: 'RFC/REST', status: 'HEALTHY', messagesCount: inbound.filter((m) => m.channel === 'ERP').length, errorRatePct: 0.1 },
        { id: 'CONN-OUT', name: 'Outbound Dispatch Notifier', protocol: 'SMTP/Webhook', status: 'HEALTHY', messagesCount: outbound.length, errorRatePct: 0.0 },
      ],
      dlqCount: failedTools.length + openExceptions.length,
      failedTools: failedTools.slice(-20).reverse(),
    };
  }

  // Delegations
  public getDelegations(plantId: string | null, ctx?: RequestContext) {
    const rows = this.filterScope(this.store.getTable('approval_delegations'), plantId, ctx);
    return rows.map((d) => {
      const delegator = this.store.usersById.get(d.delegator_user_id);
      const delegate = this.store.usersById.get(d.delegate_user_id);
      return {
        delegationId: d.delegation_id,
        delegatorUserId: d.delegator_user_id,
        delegatorName: delegator?.name || d.delegator_user_id,
        delegateUserId: d.delegate_user_id,
        delegateName: delegate?.name || d.delegate_user_id,
        scope: d.scope,
        validFrom: d.valid_from,
        validTo: d.valid_to,
        reason: d.reason,
        status: d.status,
        plantId: d.plant_id,
      };
    });
  }

  public createDelegation(
    payload: { delegatorUserId?: string; delegateUserId: string; scope?: string; validFrom: string; validTo: string; reason: string },
    ctx: RequestContext
  ) {
    if (!payload.delegateUserId || !payload.validFrom || !payload.validTo) {
      throw new HttpError(400, 'INVALID_DELEGATION', 'delegateUserId, validFrom, and validTo are required.');
    }
    const plantId = ctx.plantId || ctx.allowedPlants[0] || 'P01';
    assertPlantAccess(ctx, plantId, `Plant ${plantId}`);
    const now = this.nowStr();

    const delId = this.store.runTransaction(ctx, 'CREATE_DELEGATION', (tx) => {
      const id = `DLG-${String(this.nextSeqNumber('approval_delegations', 'delegation_id', 'DLG-')).padStart(6, '0')}`;
      const row: CsvRow = {
        delegation_id: id,
        delegator_user_id: payload.delegatorUserId || ctx.userId,
        delegate_user_id: payload.delegateUserId,
        scope: payload.scope || 'all_assigned_approvals',
        valid_from: payload.validFrom,
        valid_to: payload.validTo,
        reason: payload.reason || 'Planned delegation',
        status: 'active',
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('approval_delegations', row, null);
      return id;
    });

    return this.getDelegations(null, ctx).find((d) => d.delegationId === delId);
  }

  public revokeDelegation(delegationId: string, ctx: RequestContext) {
    const row = this.store.getTable('approval_delegations').find((d) => d.delegation_id === delegationId);
    if (!row) throw new HttpError(404, 'DELEGATION_NOT_FOUND', `Delegation ${delegationId} not found.`);
    assertEntityScope(ctx, row, `Delegation ${delegationId}`);
    if (row.status === 'revoked') {
      return { delegationId: row.delegation_id, status: row.status };
    }

    return this.store.runTransaction(ctx, 'REVOKE_DELEGATION', (tx) => {
      const next: CsvRow = { ...row, status: 'revoked', updated_at: this.nowStr() };
      tx.upsert('approval_delegations', next, row);
      return { delegationId: row.delegation_id, status: next.status };
    });
  }

  // Procurement Mutations: RFQ creation, Award recommendation/approval, PO Approval
  public createRfq(
    payload: { materialId: string; quantity: number; deadline: string; plantId?: string },
    ctx: RequestContext
  ) {
    if (!payload.materialId || !payload.deadline || !(payload.quantity > 0)) {
      throw new HttpError(400, 'INVALID_RFQ', 'materialId, positive quantity, and deadline are required.');
    }
    const plantId = payload.plantId || ctx.plantId || ctx.allowedPlants[0] || 'P01';
    assertPlantAccess(ctx, plantId, `Plant ${plantId}`);
    const now = this.nowStr();

    return this.store.runTransaction(ctx, 'CREATE_RFQ', (tx) => {
      const rfqId = `RFQ-${String(this.nextSeqNumber('rfqs', 'rfq_id', 'RFQ-')).padStart(6, '0')}`;
      const rfqRow: CsvRow = {
        rfq_id: rfqId,
        proposal_id: `PRP-${Date.now()}`,
        deadline: payload.deadline,
        status: 'open',
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('rfqs', rfqRow, null);

      const suppliers = this.store.getTable('suppliers').slice(0, 2);
      const nextQuoteNum = this.nextSeqNumber('supplier_quotes', 'quote_id', 'QT-');
      const quoteRows: CsvRow[] = suppliers.map((sup, idx) => {
        const unitPrice = idx === 0 ? 585 : 610;
        const qtId = `QT-${String(nextQuoteNum + idx).padStart(6, '0')}`;
        const qRow: CsvRow = {
          quote_id: qtId,
          rfq_id: rfqId,
          supplier_id: sup.supplier_id,
          price: String(unitPrice),
          currency_code: 'INR',
          lead_time: String(idx === 0 ? 5 : 4),
          freight: String(idx === 0 ? 3.5 : 2.0),
          duty_tax: '0.0',
          landed_cost: String(unitPrice + (idx === 0 ? 3.5 : 2.0)),
          payment_terms: 'Net 30',
          valid_until: payload.deadline,
          is_selected: 'False',
          tenant_id: ctx.tenantId,
          plant_id: plantId,
          created_at: now,
          updated_at: now,
        };
        tx.upsert('supplier_quotes', qRow, null);
        return qRow;
      });

      tx.onAfterCommit(() => {
        const liveRfq = this.store.getLiveRow('rfqs', rfqId) || rfqRow;
        this.store.rfqsById.set(rfqId, liveRfq);
        const liveQuotes = quoteRows.map((q) => this.store.getLiveRow('supplier_quotes', q.quote_id) || q);
        this.store.quotesByRfqId.set(rfqId, liveQuotes);
      });

      const mat = this.store.materialsById.get(payload.materialId);
      return {
        id: rfqId,
        rfqNumber: rfqId,
        plantId,
        materialId: payload.materialId,
        materialName: mat?.name || payload.materialId,
        targetQuantity: payload.quantity,
        requiredDate: payload.deadline,
        status: 'OPEN',
        quotesCount: quoteRows.length,
      };
    });
  }

  public createAwardDecision(
    payload: { rfqId: string; quoteId: string; reason: string; idempotencyKey?: string },
    ctx: RequestContext
  ) {
    const rfq = this.store.rfqsById.get(payload.rfqId);
    if (!rfq) throw new HttpError(404, 'RFQ_NOT_FOUND', `RFQ ${payload.rfqId} not found.`);
    assertEntityScope(ctx, rfq, `RFQ ${payload.rfqId}`);

    const operation = 'POST:/procurement/awards';
    const requestHash = JSON.stringify({ rfqId: payload.rfqId, quoteId: payload.quoteId, reason: payload.reason || '' });
    const replay = this.lookupIdempotentReplay<Record<string, unknown>>(
      ctx,
      operation,
      payload.rfqId,
      payload.idempotencyKey,
      requestHash
    );
    if (replay.cachedResponse) return replay.cachedResponse;

    if (rfq.status === 'awarded') {
      throw new HttpError(409, 'RFQ_ALREADY_AWARDED', `RFQ ${payload.rfqId} has already been awarded.`);
    }

    const quotes = this.store.quotesByRfqId.get(payload.rfqId) || [];
    const quote = quotes.find((q) => q.quote_id === payload.quoteId);
    if (!quote) throw new HttpError(404, 'QUOTE_NOT_FOUND', `Quote ${payload.quoteId} not found for RFQ ${payload.rfqId}.`);

    const now = this.nowStr();

    return this.store.runTransaction(ctx, 'CREATE_AWARD_DECISION', (tx) => {
      for (const q of quotes) {
        const nextQ: CsvRow = {
          ...q,
          is_selected: q.quote_id === payload.quoteId ? 'True' : 'False',
          updated_at: now,
        };
        tx.upsert('supplier_quotes', nextQ, q);
      }

      const awardId = `AWD-${String(this.nextSeqNumber('award_decisions', 'award_id', 'AWD-')).padStart(6, '0')}`;
      const awardRow: CsvRow = {
        award_id: awardId,
        rfq_id: payload.rfqId,
        quote_id: payload.quoteId,
        reason: payload.reason || 'Buyer L1 selected best landed cost / lead-time balance',
        decided_by: ctx.userId,
        run_id: `TSK-BUYER-${Date.now()}`,
        recommended_by: 'A-RFQ',
        recommended_at: now,
        decided_at: now,
        awarded_quantity: '1000.0',
        tenant_id: ctx.tenantId,
        plant_id: rfq.plant_id,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('award_decisions', awardRow, null);

      const nextRfq: CsvRow = { ...rfq, status: 'awarded', updated_at: now };
      tx.upsert('rfqs', nextRfq, rfq);

      const poId = `PO-${String(this.nextSeqNumber('purchase_orders', 'po_id', 'PO-')).padStart(6, '0')}`;
      const poRow: CsvRow = {
        po_id: poId,
        rfq_id: payload.rfqId,
        supplier_id: quote.supplier_id,
        budget_id: 'BUD-0001',
        approval_id: `APR-PO-${Date.now()}`,
        total_cost: String(num(quote.landed_cost) * 1000),
        currency_code: quote.currency_code || 'INR',
        status: 'pending_approval',
        tenant_id: ctx.tenantId,
        plant_id: rfq.plant_id,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('purchase_orders', poRow, null);

      tx.onAfterCommit(() => {
        const liveAward = this.store.getLiveRow('award_decisions', awardId) || awardRow;
        const livePo = this.store.getLiveRow('purchase_orders', poId) || poRow;
        this.store.pushGroup(this.store.awardsByRfqId, payload.rfqId, liveAward);
        this.store.poById.set(poId, livePo);
      });

      const result = {
        awardId,
        rfqId: payload.rfqId,
        quoteId: payload.quoteId,
        poId,
        poStatus: poRow.status,
        decidedBy: ctx.userId,
      };
      if (payload.idempotencyKey) {
        tx.saveIdempotency(
          { rawKey: payload.idempotencyKey, operation, targetId: payload.rfqId, requestHash },
          201,
          result
        );
      }
      return result;
    });
  }

  public approvePurchaseOrder(poId: string, ctx: RequestContext) {
    const po = this.store.poById.get(poId);
    if (!po) throw new HttpError(404, 'PO_NOT_FOUND', `Purchase Order ${poId} not found.`);
    assertEntityScope(ctx, po, `Purchase Order ${poId}`);
    if (po.status === 'approved') {
      return {
        poId: po.po_id,
        status: po.status,
        approvedBy: ctx.userId,
        approvedAt: po.updated_at,
        alreadyApproved: true,
      };
    }
    const now = this.nowStr();

    return this.store.runTransaction(ctx, 'APPROVE_PURCHASE_ORDER', (tx) => {
      const nextPo: CsvRow = { ...po, status: 'approved', updated_at: now };
      tx.upsert('purchase_orders', nextPo, po);
      return {
        poId: po.po_id,
        status: nextPo.status,
        approvedBy: ctx.userId,
        approvedAt: now,
      };
    });
  }

  // Inbound Receipt Creation & Logistics Truck Booking Approval + POD
  public recordReceipt(
    payload: { poId: string; asnId?: string; receivedQty: number; rejectedQty?: number; qcResult?: 'pass' | 'conditional' | 'fail'; plantId?: string },
    ctx: RequestContext
  ) {
    if (!payload.poId || !(payload.receivedQty > 0)) {
      throw new HttpError(400, 'INVALID_GRN', 'poId and positive receivedQty are required.');
    }
    const plantId = payload.plantId || ctx.plantId || ctx.allowedPlants[0] || 'P01';
    assertPlantAccess(ctx, plantId, `Plant ${plantId}`);
    const existingPo = this.store.poById.get(payload.poId);
    if (existingPo) {
      assertEntityScope(ctx, existingPo, `Purchase Order ${payload.poId}`);
    }
    const now = this.nowStr();

    return this.store.runTransaction(ctx, 'RECORD_RECEIPT', (tx) => {
      const grnId = `GRN-${String(this.nextSeqNumber('goods_receipt_notes', 'grn_id', 'GRN-')).padStart(6, '0')}`;
      const qcResult = payload.qcResult || 'pass';
      const grnStatus = qcResult === 'pass' ? 'accepted' : 'quarantined';

      const grnRow: CsvRow = {
        grn_id: grnId,
        po_id: payload.poId,
        asn_id: payload.asnId || `ASN-${Date.now()}`,
        arrival_date: now.slice(0, 10),
        status: grnStatus,
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('goods_receipt_notes', grnRow, null);

      const lineId = `GRNL-${Date.now()}`;
      const lineRow: CsvRow = {
        grn_line_id: lineId,
        grn_id: grnId,
        po_line_id: 'POL-NEW',
        qty_received: String(payload.receivedQty),
        qty_rejected: String(payload.rejectedQty || 0),
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('grn_lines', lineRow, null);

      const inspId = `INSP-${Date.now()}`;
      const qcRow: CsvRow = {
        inspection_id: inspId,
        grn_line_id: lineId,
        inspector_user_id: ctx.userId,
        result: qcResult,
        notes: 'Recorded via Inbound Dock Workbench',
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        created_at: now,
        updated_at: now,
      };
      tx.upsert('qc_inspections', qcRow, null);

      tx.onAfterCommit(() => {
        const liveGrn = this.store.getLiveRow('goods_receipt_notes', grnId) || grnRow;
        const liveLine = this.store.getLiveRow('grn_lines', lineId) || lineRow;
        const liveQc = this.store.getLiveRow('qc_inspections', inspId) || qcRow;
        this.store.grnsById.set(grnId, liveGrn);
        this.store.grnLinesByGrnId.set(grnId, [liveLine]);
        this.store.qcByGrnLineId.set(lineId, liveQc);
      });

      return {
        id: grnId,
        grnNumber: grnId,
        poNumber: grnRow.po_id,
        status: grnStatus,
        qmsDisposition: qcResult === 'pass' ? 'PASS' : qcResult === 'conditional' ? 'QUARANTINE' : 'FAIL',
        receivedQty: payload.receivedQty,
        discrepancyQty: payload.rejectedQty || 0,
      };
    });
  }

  public approveShipmentBooking(shipmentId: string, ctx: RequestContext) {
    const shp = this.store.shipmentsById.get(shipmentId);
    if (!shp) throw new HttpError(404, 'SHIPMENT_NOT_FOUND', `Shipment ${shipmentId} not found.`);
    assertEntityScope(ctx, shp, `Shipment ${shipmentId}`);
    if (shp.status !== 'planned' && shp.status !== 'pending_booking') {
      return {
        shipmentId: shp.shipment_id,
        status: shp.status,
        truckBookingApproved: true,
        approvedBy: ctx.userId,
        approvedAt: shp.updated_at,
      };
    }
    const now = this.nowStr();

    return this.store.runTransaction(ctx, 'APPROVE_SHIPMENT_BOOKING', (tx) => {
      const nextStatus = shp.status === 'planned' || shp.status === 'pending_booking' ? 'dispatched' : shp.status;
      const nextShp: CsvRow = { ...shp, status: nextStatus, updated_at: now };
      tx.upsert('shipments', nextShp, shp);
      return {
        shipmentId: shp.shipment_id,
        status: nextShp.status,
        truckBookingApproved: true,
        approvedBy: ctx.userId,
        approvedAt: now,
      };
    });
  }

  public getShipmentDetail(shipmentId: string, plantId: string | null, ctx?: RequestContext) {
    const s = this.store.shipmentsById.get(shipmentId);
    if (!s) throw new HttpError(404, 'SHIPMENT_NOT_FOUND', `Shipment ${shipmentId} not found.`);
    if (ctx) {
      assertEntityScope(ctx, s, `Shipment ${shipmentId}`, plantId);
    } else if (plantId && s.plant_id !== plantId) {
      throw new HttpError(403, 'PLANT_SCOPE_FORBIDDEN', `Shipment ${shipmentId} belongs to plant ${s.plant_id}`);
    }
    const carrier = this.store.carriersById.get(s.carrier_id);
    const ewb = this.store.ewayByShipmentId.get(s.shipment_id);
    const pod = this.store.podByShipmentId.get(s.shipment_id);
    const tracking = this.store.trackingByShipmentId.get(s.shipment_id) || [];
    const pkgs = this.store.packagesByShipmentId.get(s.shipment_id) || [];

    return {
      id: s.shipment_id,
      orderId: s.order_id,
      plantId: s.plant_id,
      carrierName: carrier?.name || s.carrier_id,
      vehicleNo: s.vehicle_no,
      dispatchDate: s.dispatch_date,
      eta: s.eta,
      status: s.status,
      eWayBillNumber: ewb?.ewb_no || 'Pending',
      packages: pkgs,
      trackingEvents: tracking,
      pod: pod
        ? {
            podId: pod.pod_id,
            deliveredAt: pod.delivered_at,
            signedBy: pod.signed_by,
            receiverDesignation: pod.receiver_designation,
            receiverOrganisation: pod.receiver_organisation,
            discrepancyStatus: pod.discrepancy_status,
          }
        : null,
    };
  }

  public getPodDetail(podId: string, plantId: string | null, ctx?: RequestContext) {
    const pod = this.store.podById.get(podId);
    if (!pod) throw new HttpError(404, 'POD_NOT_FOUND', `Proof of Delivery ${podId} not found.`);
    if (ctx) {
      assertEntityScope(ctx, pod, `POD ${podId}`, plantId);
    } else if (plantId && pod.plant_id !== plantId) {
      throw new HttpError(403, 'PLANT_SCOPE_FORBIDDEN', `POD ${podId} belongs to plant ${pod.plant_id}`);
    }
    const shp = this.store.shipmentsById.get(pod.shipment_id);
    return {
      podId: pod.pod_id,
      shipmentId: pod.shipment_id,
      orderId: shp?.order_id || null,
      documentId: pod.document_id,
      deliveredAt: pod.delivered_at,
      signedBy: pod.signed_by,
      receiverDesignation: pod.receiver_designation,
      receiverOrganisation: pod.receiver_organisation,
      discrepancyStatus: pod.discrepancy_status,
      plantId: pod.plant_id,
    };
  }

  // Enterprise Analytics Aggregation
  public getAnalyticsOverview(plantId: string | null, ctx?: RequestContext) {
    const orders = this.filterScope(this.store.getTable('customer_orders'), plantId, ctx);
    const shortages = this.filterScope(this.store.getTable('shortage_alerts'), plantId, ctx);
    const shipments = this.filterScope(this.store.getTable('shipments'), plantId, ctx);
    const pods = this.filterScope(this.store.getTable('proof_of_delivery'), plantId, ctx);
    const llmCalls = this.filterScope(this.store.getTable('llm_calls'), plantId, ctx);
    const grounding = this.filterScope(this.store.getTable('grounding_checks'), plantId, ctx);
    const suppliers = this.getSuppliers(ctx);

    const ordersByStatus: Record<string, number> = {};
    for (const o of orders) {
      const k = o.status.toLowerCase();
      ordersByStatus[k] = (ordersByStatus[k] || 0) + 1;
    }

    const totalCostUsd = llmCalls.reduce((s, c) => s + num(c.cost_usd), 0);
    const avgLatencyMs = llmCalls.length
      ? Math.round(llmCalls.reduce((s, c) => s + num(c.latency_ms), 0) / llmCalls.length)
      : 0;
    const groundingPassedPct = grounding.length
      ? Number(((grounding.filter((g) => bool(g.passed)).length / grounding.length) * 100).toFixed(1))
      : 100;

    return {
      plantId: plantId || 'ALL',
      orders: {
        total: orders.length,
        byStatus: Object.entries(ordersByStatus).map(([status, count]) => ({ status, count })),
      },
      inventory: {
        totalShortageAlerts: shortages.length,
        openShortages: shortages.filter((s) => s.status === 'open').length,
        estimatedRiskInr: shortages.filter((s) => s.status === 'open').length * 1450000,
      },
      suppliers: {
        total: suppliers.length,
        avgOtifPct: Number((suppliers.reduce((s, x) => s + x.onTimePct, 0) / Math.max(1, suppliers.length)).toFixed(1)),
        avgFillRatePct: Number((suppliers.reduce((s, x) => s + x.fillRate, 0) / Math.max(1, suppliers.length)).toFixed(1)),
        highRiskCount: suppliers.filter((s) => String((s as Record<string, unknown>).risk_tier).toLowerCase() === 'high').length,
      },
      logistics: {
        totalShipments: shipments.length,
        inTransit: shipments.filter((s) => s.status === 'in_transit').length,
        delivered: shipments.filter((s) => s.status === 'delivered').length,
        podsVerified: pods.filter((p) => p.discrepancy_status === 'none').length,
        podsDisputed: pods.filter((p) => p.discrepancy_status !== 'none').length,
      },
      agents: {
        totalLlmCalls: llmCalls.length,
        totalTokens: llmCalls.reduce((s, c) => s + num(c.input_tokens) + num(c.output_tokens), 0),
        totalCostInr: Number((totalCostUsd * 84).toFixed(2)),
        avgLatencyMs,
        groundingPassedPct,
      },
    };
  }

  // Admin Console Mutations
  public inviteUser(payload: { name: string; email: string; role: string; plantId?: string }, ctx: RequestContext) {
    if (!payload.name || !payload.email || !payload.role) {
      throw new HttpError(400, 'INVALID_USER', 'name, email, and role are required.');
    }
    const plantId = payload.plantId || ctx.plantId || ctx.allowedPlants[0] || 'P01';
    assertPlantAccess(ctx, plantId, `Plant ${plantId}`);
    const now = this.nowStr();

    return this.store.runTransaction(ctx, 'INVITE_USER', (tx) => {
      const userId = `USR-${String(this.nextSeqNumber('users_and_roles', 'user_id', 'USR-')).padStart(3, '0')}`;
      const userRow: CsvRow = {
        user_id: userId,
        name: payload.name,
        email: payload.email,
        role: payload.role,
        tenant_id: ctx.tenantId,
        plant_id: plantId,
        is_active: 'True',
        created_at: now,
        updated_at: now,
      };
      const plantGrantRow: CsvRow = {
        user_id: userId,
        plant_id: plantId,
        tenant_id: ctx.tenantId,
        created_at: now,
      };
      tx.upsert('users_and_roles', userRow, null);
      tx.upsert('user_plants', plantGrantRow, null);
      tx.onAfterCommit(() => {
        const liveUser = this.store.getLiveRow('users_and_roles', userId) || userRow;
        this.store.usersById.set(userId, liveUser);
        const allUserPlants = this.store.userPlantsByUserId.get(userId) || [];
        if (!allUserPlants.includes(plantId)) {
          this.store.userPlantsByUserId.set(userId, [...allUserPlants, plantId]);
        }
        const utKey = `${userId}:${ctx.tenantId}`;
        const tenantUserPlants = this.store.userPlantsByUserTenant.get(utKey) || [];
        if (!tenantUserPlants.includes(plantId)) {
          this.store.userPlantsByUserTenant.set(utKey, [...tenantUserPlants, plantId]);
        }
      });
      return userRow;
    });
  }

  public assignUserRole(userId: string, role: string, ctx: RequestContext) {
    const user = this.store.usersById.get(userId);
    if (!user) throw new HttpError(404, 'USER_NOT_FOUND', `User ${userId} not found.`);
    const userPrimaryPlant = user.plant_id || this.store.getUserPlants(userId, user.tenant_id)[0];
    assertEntityScope(ctx, { tenant_id: user.tenant_id, plant_id: userPrimaryPlant }, `User ${userId}`);
    return this.store.runTransaction(ctx, 'ASSIGN_USER_ROLE', (tx) => {
      const next: CsvRow = { ...user, role, updated_at: this.nowStr() };
      tx.upsert('users_and_roles', next, user);
      return next;
    });
  }

  public updatePolicyRule(ruleId: string, patch: { active?: boolean; limitAmount?: string }, ctx: RequestContext) {
    const rule = this.store.getTable('policy_rules').find((r) => r.rule_id === ruleId);
    if (!rule) throw new HttpError(404, 'POLICY_NOT_FOUND', `Policy rule ${ruleId} not found.`);
    assertEntityScope(ctx, rule, `Policy ${ruleId}`);
    return this.store.runTransaction(ctx, 'UPDATE_POLICY_RULE', (tx) => {
      const next: CsvRow = {
        ...rule,
        active: patch.active !== undefined ? (patch.active ? 'True' : 'False') : rule.active,
        limit_amount: patch.limitAmount !== undefined ? String(patch.limitAmount) : rule.limit_amount,
        updated_at: this.nowStr(),
      };
      tx.upsert('policy_rules', next, rule);
      return next;
    });
  }
}
