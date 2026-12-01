import type { RelationalDataStore, CsvRow } from '../data/DataStore.ts';
import { calculateCurrentNetAvailable } from '../domain/availability.ts';
import { HttpError, type RequestContext } from '../middleware/context.ts';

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

  public getDashboard(plantId: string | null) {
    const orders = this.store.getTable('customer_orders').filter((o) => !plantId || o.plant_id === plantId);
    const activeOrders = orders.filter((o) => !['closed', 'cancelled', 'declined'].includes(o.status));
    const totalUnits = activeOrders.reduce((sum, o) => {
      const items = this.store.orderItemsByOrderId.get(o.order_id) || [];
      return sum + items.reduce((s, it) => s + num(it.quantity), 0);
    }, 0);

    const shortages = this.store.getTable('shortage_alerts').filter((s) => !plantId || s.plant_id === plantId);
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

    const approvals = this.store.getTable('approval_requests').filter((a) => !plantId || a.plant_id === plantId);
    const pendingApprovals = approvals.filter((a) => a.status === 'pending');

    // On-Time Delivery calculation from delivered/closed orders
    const fulfilledOrders = orders.filter((o) => o.promised_date && ['delivered', 'closed'].includes(o.status));
    let onTimeCount = 0;
    for (const ord of fulfilledOrders) {
      if (ord.promised_date <= ord.requested_date) onTimeCount++;
    }
    const otdPct = fulfilledOrders.length > 0 ? Number(((onTimeCount / fulfilledOrders.length) * 100).toFixed(1)) : 98.4;

    // Plant capacity comparison from work_centers + capacity_calendar
    const workCenters = this.store.getTable('work_centers');
    const calRows = this.store.getTable('capacity_calendar');
    const plantCapacity = ['P01', 'P02'].map((pid) => {
      const plant = this.store.plantsById.get(pid);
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

    const rfqs = this.store.getTable('rfqs').filter((r) => !plantId || r.plant_id === plantId);
    const openPos = this.store.getTable('purchase_orders').filter((p) => (!plantId || p.plant_id === plantId) && p.status !== 'closed');
    const shipmentsInTransit = this.store.getTable('shipments').filter((s) => (!plantId || s.plant_id === plantId) && s.status === 'in_transit');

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
      agentsActiveCount: this.store.getTable('agents').filter((a) => bool(a.is_active)).length,
    };
  }

  public getOrders(params: {
    plantId: string | null;
    status?: string;
    search?: string;
    page: number;
    limit: number;
  }) {
    let rows = this.store.getTable('customer_orders');

    if (params.plantId) {
      rows = rows.filter((o) => o.plant_id === params.plantId);
    }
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

  private formatOrderSummary(o: CsvRow) {
    const cust = this.store.customersById.get(o.customer_id);
    const items = this.store.orderItemsByOrderId.get(o.order_id) || [];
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

  public getOrderDetail(orderId: string, plantId: string | null) {
    const o = this.store.ordersById.get(orderId);
    if (!o) {
      throw new HttpError(404, 'ORDER_NOT_FOUND', `Customer order ${orderId} was not found.`);
    }
    if (plantId && o.plant_id !== plantId) {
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
    },
    ctx: RequestContext
  ) {
    const orders = this.store.getTable('customer_orders');
    const nextNum = orders.length + 1;
    const orderId = `SO-${String(nextNum).padStart(6, '0')}`;
    const plantId = payload.plantId || ctx.plantId || 'P01';
    const customerId = payload.customerId || 'CUS-0001';
    const customer = this.store.customersById.get(customerId);
    const productId = payload.productId || 'PRD-001';
    const quantity = payload.quantity && payload.quantity > 0 ? payload.quantity : 1000;
    const unitPrice = 14999;
    const totalAmount = quantity * unitPrice;
    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);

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

    orders.push(newRow);
    this.store.ordersById.set(orderId, newRow);
    this.store.versions.set(`order:${orderId}`, 1);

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
    this.store.getTable('customer_order_items').push(itemRow);
    this.store.orderItemsByOrderId.set(orderId, [itemRow]);

    // Create initial workflow & status history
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
    this.store.getTable('workflows').push(wfRow);
    this.store.workflowsById.set(wfId, wfRow);
    this.store.workflowsByOrderId.set(orderId, [wfRow]);

    return this.formatOrderSummary(newRow);
  }

  public validateOrder(orderId: string, ctx: RequestContext) {
    const order = this.store.ordersById.get(orderId);
    if (!order) {
      throw new HttpError(404, 'ORDER_NOT_FOUND', `Order ${orderId} not found.`);
    }
    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);

    // Ensure Finance check exists
    let fin = this.store.financeChecksByOrderId.get(orderId);
    if (!fin) {
      fin = {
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
      this.store.getTable('finance_checks').push(fin);
      this.store.financeChecksByOrderId.set(orderId, fin);
    }

    order.feasibility_status = 'feasible';
    if (order.status === 'received' || order.status === 'draft') {
      order.status = 'confirmed';
    }
    order.updated_at = now;
    this.store.bumpVersion(`order:${orderId}`);

    return this.getOrderDetail(orderId, null);
  }

  public getInventorySummary(plantId: string | null, deductSafetyStock = true) {
    const stockRows = this.store.getTable('inventory_stock').filter((s) => !plantId || s.plant_id === plantId);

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
      const pol = this.store.materialPoliciesByKey.get(`${agg.plantId}:${agg.materialId}`);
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

  public getMaterialDetail(materialId: string, plantId: string | null) {
    const mat = this.store.materialsById.get(materialId);
    if (!mat) {
      throw new HttpError(404, 'MATERIAL_NOT_FOUND', `Material ${materialId} not found.`);
    }
    const summary = this.getInventorySummary(plantId, true).filter((i) => i.materialId === materialId);
    const locations = this.store
      .getTable('inventory_stock')
      .filter((s) => s.material_id === materialId && (!plantId || s.plant_id === plantId));
    const lots = (this.store.materialLotsByMaterialId.get(materialId) || []).slice(0, 50);
    const movements = this.store
      .getTable('inventory_movements')
      .filter((m) => m.material_id === materialId && (!plantId || m.plant_id === plantId))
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

  public getShortages(plantId: string | null) {
    const rows = this.store.getTable('shortage_alerts').filter((s) => !plantId || s.plant_id === plantId);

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

  public getInventoryLedger(params: { plantId: string | null; materialId?: string; page: number; limit: number }) {
    let rows = this.store.getTable('inventory_movements');
    if (params.plantId) rows = rows.filter((m) => m.plant_id === params.plantId);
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

  public getTransfers(plantId: string | null) {
    const rows = this.store
      .getTable('transfer_proposals')
      .filter((t) => !plantId || t.from_plant === plantId || t.to_plant === plantId || t.plant_id === plantId);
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
    const list = this.store.getTable('transfer_proposals');
    const id = `TRP-${String(list.length + 1).padStart(6, '0')}`;
    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);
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
    list.push(row);
    this.store.transfersById.set(id, row);
    this.store.versions.set(`transfer:${id}`, 1);
    return {
      ...row,
      materialName: this.store.materialsById.get(body.materialId)?.name || body.materialId,
      quantity: body.quantity,
      version: 1,
    };
  }

  public requestTransferExecution(transferId: string) {
    const tr = this.store.transfersById.get(transferId);
    if (!tr) throw new HttpError(404, 'TRANSFER_NOT_FOUND', `Transfer ${transferId} not found.`);
    tr.status = 'execution_requested';
    tr.updated_at = new Date().toISOString().replace('T', ' ').slice(0, 19);
    const version = this.store.bumpVersion(`transfer:${transferId}`);
    return { ...tr, version };
  }

  public getRfqs(params: { plantId: string | null; page: number; limit: number }) {
    let rows = this.store.getTable('rfqs');
    if (params.plantId) rows = rows.filter((r) => r.plant_id === params.plantId);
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

  public getPurchaseOrders(params: { plantId: string | null; page: number; limit: number }) {
    let rows = this.store.getTable('purchase_orders');
    if (params.plantId) rows = rows.filter((p) => p.plant_id === params.plantId);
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
  }) {
    let rows = this.store.getTable('approval_requests');
    if (params.plantId) rows = rows.filter((a) => a.plant_id === params.plantId);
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
    if (payload.idempotencyKey && this.store.idempotencyStore.has(payload.idempotencyKey)) {
      return this.store.idempotencyStore.get(payload.idempotencyKey);
    }

    const approval = this.store.approvalsById.get(approvalId);
    if (!approval) {
      throw new HttpError(404, 'APPROVAL_NOT_FOUND', `Approval request ${approvalId} not found.`);
    }

    const currentVersion = this.store.getVersion(`approval:${approvalId}`);
    if (currentVersion !== payload.expectedVersion) {
      throw new HttpError(
        409,
        'VERSION_CONFLICT',
        `409 Conflict: Expected version v${payload.expectedVersion}, but active version is v${currentVersion}.`
      );
    }

    if ((payload.decision === 'REJECT' || payload.decision === 'REQUEST_INFO') && !payload.reason?.trim()) {
      throw new HttpError(422, 'REASON_REQUIRED', 'A decision rationale reason is mandatory for Reject or Request Info.');
    }

    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);
    if (payload.decision === 'APPROVE') {
      approval.status = 'approved';
      // Downstream state propagation
      if (approval.subject_type === 'order_promise' || approval.subject_type === 'discount_exception') {
        const ord = this.store.ordersById.get(approval.subject_id);
        if (ord) {
          ord.status = 'promised';
          ord.promised_date = ord.promised_date || ord.requested_date;
          ord.updated_at = now;
          this.store.bumpVersion(`order:${ord.order_id}`);
        }
      }
    } else if (payload.decision === 'REJECT') {
      approval.status = 'rejected';
    } else {
      approval.status = 'info_requested';
    }

    approval.decision_reason = payload.reason || `Decided by ${ctx.role}`;
    approval.response_at = now;
    approval.updated_at = now;

    const nextVersion = this.store.bumpVersion(`approval:${approvalId}`);
    const result = {
      id: approval.approval_id,
      status: approval.status.toUpperCase(),
      decisionReason: approval.decision_reason,
      responseAt: approval.response_at,
      version: nextVersion,
    };

    if (payload.idempotencyKey) {
      this.store.idempotencyStore.set(payload.idempotencyKey, result);
    }

    return result;
  }

  public getInboundReceipts(params: { plantId: string | null; page: number; limit: number }) {
    let grns = this.store.getTable('goods_receipt_notes');
    if (params.plantId) grns = grns.filter((g) => g.plant_id === params.plantId);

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

  public releaseQuarantine(grnId: string, ctx: RequestContext) {
    const grn = this.store.grnsById.get(grnId);
    if (!grn) throw new HttpError(404, 'GRN_NOT_FOUND', `Receipt ${grnId} not found.`);
    const lines = this.store.grnLinesByGrnId.get(grnId) || [];
    const now = new Date().toISOString().replace('T', ' ').slice(0, 19);

    let releasedQty = 0;
    for (const line of lines) {
      const qc = this.store.qcByGrnLineId.get(line.grn_line_id);
      if (qc && qc.result === 'conditional') {
        qc.result = 'pass';
        qc.updated_at = now;
        releasedQty += num(line.qty_received);
      }
    }
    grn.status = 'accepted';
    grn.updated_at = now;

    // Single authoritative WMS/ERP ledger movement entry
    const movements = this.store.getTable('inventory_movements');
    movements.push({
      movement_id: `MOV-QMS-${Date.now()}`,
      material_id: 'MAT-0001',
      movement_type: 'QMS_RELEASE_TO_USABLE',
      quantity: String(releasedQty),
      reference_id: grnId,
      tenant_id: ctx.tenantId,
      plant_id: grn.plant_id,
      created_at: now,
      updated_at: now,
    });

    return {
      id: grn.grn_id,
      qmsDisposition: 'PASS',
      quarantineReleased: true,
      releasedQty,
    };
  }

  public getShipments(params: { plantId: string | null; page: number; limit: number }) {
    let rows = this.store.getTable('shipments');
    if (params.plantId) rows = rows.filter((s) => s.plant_id === params.plantId);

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

  public getAgentOperations(plantId: string | null) {
    const agents = this.store.getTable('agents');
    const tasks = this.store.getTable('workflow_tasks').filter((t) => !plantId || t.plant_id === plantId);
    const llmCalls = this.store.getTable('llm_calls').filter((l) => !plantId || l.plant_id === plantId);
    const exceptions = this.store.getTable('workflow_exceptions').filter((e) => !plantId || e.plant_id === plantId);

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

  public getAgentPipeline(plantId: string | null) {
    const inbound = this.store.getTable('inbound_messages').filter((m) => !plantId || m.plant_id === plantId);
    const channelCounts = {
      email: inbound.filter((m) => m.channel.toLowerCase() === 'email').length,
      portal: inbound.filter((m) => m.channel.toLowerCase() === 'portal').length,
      EDI: inbound.filter((m) => m.channel.toUpperCase() === 'EDI').length,
      ERP: inbound.filter((m) => m.channel.toUpperCase() === 'ERP').length,
    };

    const orders = this.store.getTable('customer_orders').filter((o) => !plantId || o.plant_id === plantId);
    const docsCount = this.store.getTable('trade_documents').filter((d) => !plantId || d.plant_id === plantId).length;
    const workflows = this.store.getTable('workflows').filter((w) => !plantId || w.plant_id === plantId);
    const tasks = this.store.getTable('workflow_tasks').filter((t) => !plantId || t.plant_id === plantId);
    const llmCalls = this.store.getTable('llm_calls').filter((l) => !plantId || l.plant_id === plantId);
    const policyRules = this.store.getTable('policy_rules').filter((r) => !plantId || !r.plant_id || r.plant_id === plantId);
    const financeChecks = this.store.getTable('finance_checks').filter((f) => !plantId || f.plant_id === plantId);
    const reservations = this.store.getTable('stock_reservations').filter((r) => !plantId || r.plant_id === plantId);
    const purchaseOrders = this.store.getTable('purchase_orders').filter((p) => !plantId || p.plant_id === plantId);
    const shipments = this.store.getTable('shipments').filter((s) => !plantId || s.plant_id === plantId);
    const approvals = this.store.getTable('approval_requests').filter((a) => !plantId || a.plant_id === plantId);
    const outbound = this.store.getTable('outbound_messages').filter((o) => !plantId || o.plant_id === plantId);
    const events = this.store.getTable('workflow_events').filter((e) => !plantId || e.plant_id === plantId);
    const grounding = this.store.getTable('grounding_checks').filter((g) => !plantId || g.plant_id === plantId);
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

  public getAuditTelemetry(params: { plantId: string | null; page: number; limit: number }) {
    let calls = this.store.getTable('llm_calls');
    if (params.plantId) calls = calls.filter((c) => c.plant_id === params.plantId);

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

  public getSuppliers() {
    return this.store.getTable('suppliers').map((s) => {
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

  public getProductionReadiness(plantId: string | null) {
    const workCenters = this.store.getTable('work_centers').filter((w) => !plantId || w.plant_id === plantId);
    const pwo = this.store
      .getTable('production_work_orders')
      .filter((p) => !plantId || p.plant_id === plantId)
      .slice(-50)
      .reverse();
    return { workCenters, workOrders: pwo };
  }

  public getAdminDirectory() {
    return {
      tenants: this.store.getTable('tenants'),
      plants: this.store.getTable('plants'),
      users: this.store.getTable('users_and_roles'),
      policies: this.store.getTable('policy_rules'),
      slaPolicies: this.store.getTable('sla_policies'),
    };
  }
}
