import fs from 'node:fs';
import path from 'node:path';
import { parseCsvText } from './csvParser.ts';

export type CsvRow = Record<string, string>;

export interface TableMeta {
  name: string;
  rowCount: number;
  columns: string[];
}

export class RelationalDataStore {
  datasetDir: string;
  tables: Map<string, CsvRow[]> = new Map();
  tableMeta: Map<string, TableMeta> = new Map();

  // Primary-key and foreign-key indexes
  customersById: Map<string, CsvRow> = new Map();
  customerTermsByCustomerId: Map<string, CsvRow> = new Map();
  productsById: Map<string, CsvRow> = new Map();
  materialsById: Map<string, CsvRow> = new Map();
  suppliersById: Map<string, CsvRow> = new Map();
  carriersById: Map<string, CsvRow> = new Map();
  usersById: Map<string, CsvRow> = new Map();
  userPlantsByUserId: Map<string, string[]> = new Map();
  agentsById: Map<string, CsvRow> = new Map();
  plantsById: Map<string, CsvRow> = new Map();
  workCentersById: Map<string, CsvRow> = new Map();
  bomsById: Map<string, CsvRow> = new Map();
  bomsByProductId: Map<string, CsvRow[]> = new Map();
  bomItemsByBomId: Map<string, CsvRow[]> = new Map();

  // Order domain indexes
  ordersById: Map<string, CsvRow> = new Map();
  orderItemsByOrderId: Map<string, CsvRow[]> = new Map();
  financeChecksByOrderId: Map<string, CsvRow> = new Map();
  financeRequestsByOrderId: Map<string, CsvRow[]> = new Map();
  feasibilityPlansByOrderId: Map<string, CsvRow[]> = new Map();
  planStepsByPlanId: Map<string, CsvRow[]> = new Map();
  promiseChecksByOrderId: Map<string, CsvRow[]> = new Map();
  fulfilmentSchedulesByOrderId: Map<string, CsvRow[]> = new Map();
  orderStatusHistoryByOrderId: Map<string, CsvRow[]> = new Map();
  orderChangesByOrderId: Map<string, CsvRow[]> = new Map();
  productionOrdersByOrderId: Map<string, CsvRow[]> = new Map();

  // Workflow & telemetry indexes
  workflowsById: Map<string, CsvRow> = new Map();
  workflowsByOrderId: Map<string, CsvRow[]> = new Map();
  workflowTasksByWorkflowId: Map<string, CsvRow[]> = new Map();
  workflowEventsByWorkflowId: Map<string, CsvRow[]> = new Map();
  workflowExceptionsByWorkflowId: Map<string, CsvRow[]> = new Map();
  workflowExceptionsById: Map<string, CsvRow> = new Map();
  toolExecutionsByTaskId: Map<string, CsvRow[]> = new Map();
  llmCallsByTaskId: Map<string, CsvRow[]> = new Map();
  groundingChecksByTaskId: Map<string, CsvRow> = new Map();
  inboundMessagesByWorkflowId: Map<string, CsvRow[]> = new Map();
  outboundMessagesByWorkflowId: Map<string, CsvRow[]> = new Map();
  reservationsByOrderId: Map<string, CsvRow[]> = new Map();

  // Inventory indexes
  materialPoliciesByKey: Map<string, CsvRow> = new Map(); // plantId:materialId
  materialLotsByMaterialId: Map<string, CsvRow[]> = new Map();
  shortagesById: Map<string, CsvRow> = new Map();
  shortageImpactsByAlertId: Map<string, CsvRow[]> = new Map();
  shortageImpactsByOrderId: Map<string, CsvRow[]> = new Map();
  transfersById: Map<string, CsvRow> = new Map();

  // Procurement indexes
  rfqsById: Map<string, CsvRow> = new Map();
  rfqSuppliersByRfqId: Map<string, CsvRow[]> = new Map();
  quotesByRfqId: Map<string, CsvRow[]> = new Map();
  awardsByRfqId: Map<string, CsvRow[]> = new Map();
  poById: Map<string, CsvRow> = new Map();
  poLinesByPoId: Map<string, CsvRow[]> = new Map();
  scorecardsBySupplierId: Map<string, CsvRow[]> = new Map();
  risksBySupplierId: Map<string, CsvRow[]> = new Map();

  // Approvals indexes
  approvalsById: Map<string, CsvRow> = new Map();
  approvalStepsByApprovalId: Map<string, CsvRow[]> = new Map();
  approvalsBySubjectId: Map<string, CsvRow[]> = new Map();

  // Inbound & Logistics indexes
  asnsById: Map<string, CsvRow> = new Map();
  asnLinesByAsnId: Map<string, CsvRow[]> = new Map();
  grnsById: Map<string, CsvRow> = new Map();
  grnLinesByGrnId: Map<string, CsvRow[]> = new Map();
  qcByGrnLineId: Map<string, CsvRow> = new Map();
  shipmentsById: Map<string, CsvRow> = new Map();
  shipmentsByOrderId: Map<string, CsvRow[]> = new Map();
  packagesByShipmentId: Map<string, CsvRow[]> = new Map();
  trackingByShipmentId: Map<string, CsvRow[]> = new Map();
  ewayByShipmentId: Map<string, CsvRow> = new Map();
  podByShipmentId: Map<string, CsvRow> = new Map();
  podById: Map<string, CsvRow> = new Map();

  // Concurrency versions & idempotency
  versions: Map<string, number> = new Map();
  idempotencyStore: Map<string, unknown> = new Map();
  loadDurationMs = 0;

  constructor(datasetDir?: string) {
    this.datasetDir =
      datasetDir ||
      process.env.DATASET_DIR ||
      path.resolve(import.meta.dirname, '../../../supply_chain_agent_data_v1_2_1_aligned/supply_chain_agent_data_v1_2_1');
  }

  private pushGroup(map: Map<string, CsvRow[]>, key: string, row: CsvRow) {
    if (!key) return;
    let list = map.get(key);
    if (!list) {
      list = [];
      map.set(key, list);
    }
    list.push(row);
  }

  public loadAll(): void {
    const start = performance.now();
    if (!fs.existsSync(this.datasetDir)) {
      throw new Error(`Dataset directory not found: ${this.datasetDir}`);
    }

    const files = fs.readdirSync(this.datasetDir).filter((f) => f.endsWith('.csv')).sort();

    for (const file of files) {
      const tableName = file.replace(/\.csv$/, '');
      const fullPath = path.join(this.datasetDir, file);
      const raw = fs.readFileSync(fullPath, 'utf-8');
      const { columns, rows } = parseCsvText(raw);
      this.tables.set(tableName, rows);
      this.tableMeta.set(tableName, { name: tableName, rowCount: rows.length, columns });
    }

    this.buildIndexes();
    this.loadDurationMs = Math.round(performance.now() - start);
  }

  public getTable(name: string): CsvRow[] {
    return this.tables.get(name) || [];
  }

  public getVersion(entityKey: string): number {
    return this.versions.get(entityKey) || 1;
  }

  public bumpVersion(entityKey: string): number {
    const next = this.getVersion(entityKey) + 1;
    this.versions.set(entityKey, next);
    return next;
  }

  private buildIndexes(): void {
    for (const r of this.getTable('customers')) this.customersById.set(r.customer_id, r);
    for (const r of this.getTable('customer_terms')) this.customerTermsByCustomerId.set(r.customer_id, r);
    for (const r of this.getTable('products')) this.productsById.set(r.product_id, r);
    for (const r of this.getTable('materials')) this.materialsById.set(r.material_id, r);
    for (const r of this.getTable('suppliers')) this.suppliersById.set(r.supplier_id, r);
    for (const r of this.getTable('carriers')) this.carriersById.set(r.carrier_id, r);
    for (const r of this.getTable('users_and_roles')) this.usersById.set(r.user_id, r);
    for (const r of this.getTable('user_plants')) {
      const list = this.userPlantsByUserId.get(r.user_id) || [];
      list.push(r.plant_id);
      this.userPlantsByUserId.set(r.user_id, list);
    }
    for (const r of this.getTable('agents')) this.agentsById.set(r.agent_id, r);
    for (const r of this.getTable('plants')) this.plantsById.set(r.plant_id, r);
    for (const r of this.getTable('work_centers')) this.workCentersById.set(r.work_center_id, r);
    for (const r of this.getTable('bill_of_materials')) {
      this.bomsById.set(r.bom_id, r);
      this.pushGroup(this.bomsByProductId, r.product_id, r);
    }
    for (const r of this.getTable('bom_items')) this.pushGroup(this.bomItemsByBomId, r.bom_id, r);

    // Orders
    for (const r of this.getTable('customer_orders')) {
      this.ordersById.set(r.order_id, r);
      this.versions.set(`order:${r.order_id}`, 1);
    }
    for (const r of this.getTable('customer_order_items')) this.pushGroup(this.orderItemsByOrderId, r.order_id, r);
    for (const r of this.getTable('finance_checks')) this.financeChecksByOrderId.set(r.order_id, r);
    for (const r of this.getTable('finance_requests')) this.pushGroup(this.financeRequestsByOrderId, r.order_id, r);
    for (const r of this.getTable('feasibility_plans')) this.pushGroup(this.feasibilityPlansByOrderId, r.order_id, r);
    for (const r of this.getTable('plan_steps')) this.pushGroup(this.planStepsByPlanId, r.plan_id, r);
    for (const r of this.getTable('promise_checks')) this.pushGroup(this.promiseChecksByOrderId, r.order_id, r);
    for (const r of this.getTable('order_fulfilment_schedules')) this.pushGroup(this.fulfilmentSchedulesByOrderId, r.order_id, r);
    for (const r of this.getTable('order_status_history')) this.pushGroup(this.orderStatusHistoryByOrderId, r.order_id, r);
    for (const r of this.getTable('order_changes')) this.pushGroup(this.orderChangesByOrderId, r.order_id, r);
    for (const r of this.getTable('production_work_orders')) this.pushGroup(this.productionOrdersByOrderId, r.order_id, r);

    // Workflows & Telemetry
    for (const r of this.getTable('workflows')) {
      this.workflowsById.set(r.workflow_id, r);
      this.pushGroup(this.workflowsByOrderId, r.order_id, r);
    }
    for (const r of this.getTable('workflow_tasks')) this.pushGroup(this.workflowTasksByWorkflowId, r.workflow_id, r);
    for (const r of this.getTable('workflow_events')) this.pushGroup(this.workflowEventsByWorkflowId, r.workflow_id, r);
    for (const r of this.getTable('workflow_exceptions')) {
      this.workflowExceptionsById.set(r.exception_id, r);
      this.pushGroup(this.workflowExceptionsByWorkflowId, r.workflow_id, r);
    }
    for (const r of this.getTable('agent_tool_executions')) this.pushGroup(this.toolExecutionsByTaskId, r.task_id, r);
    for (const r of this.getTable('llm_calls')) this.pushGroup(this.llmCallsByTaskId, r.task_id, r);
    for (const r of this.getTable('grounding_checks')) this.groundingChecksByTaskId.set(r.task_id, r);
    for (const r of this.getTable('inbound_messages')) this.pushGroup(this.inboundMessagesByWorkflowId, r.workflow_id, r);
    for (const r of this.getTable('outbound_messages')) this.pushGroup(this.outboundMessagesByWorkflowId, r.workflow_id, r);
    for (const r of this.getTable('stock_reservations')) this.pushGroup(this.reservationsByOrderId, r.order_id, r);

    // Inventory
    for (const r of this.getTable('material_policies')) {
      this.materialPoliciesByKey.set(`${r.plant_id}:${r.material_id}`, r);
    }
    for (const r of this.getTable('material_lots')) this.pushGroup(this.materialLotsByMaterialId, r.material_id, r);
    for (const r of this.getTable('shortage_alerts')) this.shortagesById.set(r.alert_id, r);
    for (const r of this.getTable('shortage_impacts')) {
      this.pushGroup(this.shortageImpactsByAlertId, r.alert_id, r);
      this.pushGroup(this.shortageImpactsByOrderId, r.customer_order_id, r);
    }
    for (const r of this.getTable('transfer_proposals')) {
      this.transfersById.set(r.transfer_id, r);
      this.versions.set(`transfer:${r.transfer_id}`, 1);
    }

    // Procurement
    for (const r of this.getTable('rfqs')) this.rfqsById.set(r.rfq_id, r);
    for (const r of this.getTable('rfq_suppliers')) this.pushGroup(this.rfqSuppliersByRfqId, r.rfq_id, r);
    for (const r of this.getTable('supplier_quotes')) this.pushGroup(this.quotesByRfqId, r.rfq_id, r);
    for (const r of this.getTable('award_decisions')) this.pushGroup(this.awardsByRfqId, r.rfq_id, r);
    for (const r of this.getTable('purchase_orders')) this.poById.set(r.po_id, r);
    for (const r of this.getTable('purchase_order_lines')) this.pushGroup(this.poLinesByPoId, r.po_id, r);
    for (const r of this.getTable('supplier_scorecards')) this.pushGroup(this.scorecardsBySupplierId, r.supplier_id, r);
    for (const r of this.getTable('supplier_risk_assessments')) this.pushGroup(this.risksBySupplierId, r.supplier_id, r);

    // Approvals
    for (const r of this.getTable('approval_requests')) {
      this.approvalsById.set(r.approval_id, r);
      this.versions.set(`approval:${r.approval_id}`, 1);
      this.pushGroup(this.approvalsBySubjectId, r.subject_id, r);
    }
    for (const r of this.getTable('approval_steps')) this.pushGroup(this.approvalStepsByApprovalId, r.approval_id, r);

    // Inbound & Logistics
    for (const r of this.getTable('asns')) this.asnsById.set(r.asn_id, r);
    for (const r of this.getTable('asn_lines')) this.pushGroup(this.asnLinesByAsnId, r.asn_id, r);
    for (const r of this.getTable('goods_receipt_notes')) this.grnsById.set(r.grn_id, r);
    for (const r of this.getTable('grn_lines')) this.pushGroup(this.grnLinesByGrnId, r.grn_id, r);
    for (const r of this.getTable('qc_inspections')) this.qcByGrnLineId.set(r.grn_line_id, r);
    for (const r of this.getTable('shipments')) {
      this.shipmentsById.set(r.shipment_id, r);
      this.pushGroup(this.shipmentsByOrderId, r.order_id, r);
    }
    for (const r of this.getTable('shipment_packages')) this.pushGroup(this.packagesByShipmentId, r.shipment_id, r);
    for (const r of this.getTable('tracking_events')) this.pushGroup(this.trackingByShipmentId, r.shipment_id, r);
    for (const r of this.getTable('eway_bills')) this.ewayByShipmentId.set(r.shipment_id, r);
    for (const r of this.getTable('proof_of_delivery')) {
      this.podByShipmentId.set(r.shipment_id, r);
      this.podById.set(r.pod_id, r);
    }
  }
}
