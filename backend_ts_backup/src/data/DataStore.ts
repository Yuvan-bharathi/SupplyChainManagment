import fs from 'node:fs';
import path from 'node:path';
import { parseCsvText } from './csvParser.ts';
import {
  PersistenceStore,
  buildScopedIdempotencyKey,
  type ScopedIdempotencyRecord,
  type SeedTablePayload,
  type StagedAuditEntry,
  type StagedRowMutation,
} from './PersistenceStore.ts';

export type CsvRow = Record<string, string>;

export interface TableMeta {
  name: string;
  rowCount: number;
  columns: string[];
}

export interface TransactionActor {
  tenantId: string;
  plantId: string | null;
  userId: string;
  role: string;
}

export interface StoreTransaction {
  upsert(tableName: string, nextRow: CsvRow, beforeRow?: CsvRow | null): void;
  setVersion(entityKey: string, version: number): number;
  bumpVersion(entityKey: string): number;
  saveIdempotency(
    opts: { rawKey: string; operation: string; targetId: string; requestHash: string },
    statusCode: number,
    response: unknown
  ): void;
  onAfterCommit(hook: () => void): void;
}

export { buildScopedIdempotencyKey };

export class RelationalDataStore {
  datasetDir: string;
  persistence: PersistenceStore;
  tables: Map<string, CsvRow[]> = new Map();
  tableMeta: Map<string, TableMeta> = new Map();
  private pkColumns: Map<string, string> = new Map();
  private rowSeqByKey: Map<string, number> = new Map();
  private rowRefByKey: Map<string, CsvRow> = new Map();
  private nextSeqByTable: Map<string, number> = new Map();

  // Primary-key and foreign-key indexes
  customersById: Map<string, CsvRow> = new Map();
  customerTermsByCustomerId: Map<string, CsvRow> = new Map();
  productsById: Map<string, CsvRow> = new Map();
  materialsById: Map<string, CsvRow> = new Map();
  suppliersById: Map<string, CsvRow> = new Map();
  carriersById: Map<string, CsvRow> = new Map();
  usersById: Map<string, CsvRow> = new Map();
  userPlantsByUserId: Map<string, string[]> = new Map();
  userPlantsByUserTenant: Map<string, string[]> = new Map();
  agentsById: Map<string, CsvRow> = new Map();
  plantsById: Map<string, CsvRow> = new Map();
  plantsByTenantPlant: Map<string, CsvRow> = new Map();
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
  materialPoliciesByKey: Map<string, CsvRow> = new Map();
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

  // Concurrency versions & scoped idempotency
  versions: Map<string, number> = new Map();
  idempotencyStore: Map<string, ScopedIdempotencyRecord> = new Map();
  loadDurationMs = 0;

  constructor(datasetDir?: string, dbPath?: string) {
    this.datasetDir =
      datasetDir ||
      process.env.DATASET_DIR ||
      path.resolve(import.meta.dirname, '../../../supply_chain_agent_data_v1_2_1_aligned/supply_chain_agent_data_v1_2_1');
    this.persistence = new PersistenceStore(dbPath);
  }

  public pushGroup(map: Map<string, CsvRow[]>, key: string, row: CsvRow) {
    if (!key) return;
    let list = map.get(key);
    if (!list) {
      list = [];
      map.set(key, list);
    }
    list.push(row);
  }

  private resolvePrimaryKey(tableName: string, row: CsvRow, seqOrder: number): string {
    if (tableName === 'user_plants') {
      return `${row.user_id || ''}:${row.tenant_id || ''}:${row.plant_id || ''}`;
    }
    if (tableName === 'plants') {
      return row.plant_id || row.name || String(seqOrder);
    }
    const pkCol = this.pkColumns.get(tableName);
    if (pkCol && row[pkCol]) {
      return row[pkCol];
    }
    return String(seqOrder);
  }

  public loadAll(): void {
    const start = performance.now();

    if (!this.persistence.isSeeded()) {
      if (!fs.existsSync(this.datasetDir)) {
        throw new Error(`Dataset directory not found: ${this.datasetDir}`);
      }
      const files = fs.readdirSync(this.datasetDir).filter((f) => f.endsWith('.csv')).sort();
      const seedPayload: SeedTablePayload[] = [];
      const initialVersions: Array<{ entityKey: string; version: number; updatedAt: string }> = [];
      const now = new Date().toISOString();

      for (const file of files) {
        const tableName = file.replace(/\.csv$/, '');
        const fullPath = path.join(this.datasetDir, file);
        const raw = fs.readFileSync(fullPath, 'utf-8');
        const { columns, rows } = parseCsvText(raw);
        const pkCol = columns[0] || 'id';
        this.pkColumns.set(tableName, pkCol);

        const seedRows = rows.map((row, idx) => {
          const pkId = this.resolvePrimaryKey(tableName, row, idx);
          if (tableName === 'customer_orders' && row.order_id) {
            initialVersions.push({ entityKey: `order:${row.order_id}`, version: 1, updatedAt: now });
          } else if (tableName === 'approval_requests' && row.approval_id) {
            initialVersions.push({ entityKey: `approval:${row.approval_id}`, version: 1, updatedAt: now });
          } else if (tableName === 'transfer_proposals' && row.transfer_id) {
            initialVersions.push({ entityKey: `transfer:${row.transfer_id}`, version: 1, updatedAt: now });
          }
          return { pkId, seqOrder: idx, row };
        });

        seedPayload.push({
          tableName,
          pkColumn: pkCol,
          columns,
          rows: seedRows,
        });
      }

      this.persistence.seedInitialDataset(seedPayload, initialVersions);
    }

    const loaded = this.persistence.loadAllState();
    this.tables = loaded.tables;
    this.tableMeta = loaded.tableMeta;
    this.pkColumns = loaded.pkColumns;
    this.versions = loaded.versions;
    this.idempotencyStore = loaded.idempotency;

    this.buildIndexes();
    this.loadDurationMs = Math.round(performance.now() - start);
  }

  public getTable(name: string): CsvRow[] {
    let rows = this.tables.get(name);
    if (!rows) {
      rows = [];
      this.tables.set(name, rows);
    }
    return rows;
  }

  public getVersion(entityKey: string): number {
    return this.versions.get(entityKey) || 1;
  }

  /**
   * Executes a multi-table mutation atomically inside SQLite WAL (BEGIN IMMEDIATE ... COMMIT).
   * In-memory tables, row references, versions, idempotency cache, and FK indexes
   * are updated ONLY after SQLite COMMIT succeeds.
   */
  public runTransaction<T>(
    actor: TransactionActor,
    action: string,
    fn: (tx: StoreTransaction) => T
  ): T {
    const nowIso = new Date().toISOString();
    const stagedMutations: StagedRowMutation[] = [];
    const stagedMutationMap = new Map<string, StagedRowMutation>();
    const stagedVersions = new Map<string, number>();
    const stagedIdempotency: Array<ScopedIdempotencyRecord & { responseJson: string }> = [];
    const stagedAudit: StagedAuditEntry[] = [];
    const afterCommitHooks: Array<() => void> = [];
    const seqAlloc = new Map<string, number>();

    const tx: StoreTransaction = {
      upsert: (tableName: string, nextRow: CsvRow, beforeRow?: CsvRow | null) => {
        const clonedNext: CsvRow = { ...nextRow };
        let nextSeq = seqAlloc.get(tableName) ?? this.nextSeqByTable.get(tableName) ?? this.getTable(tableName).length;
        const pkId = this.resolvePrimaryKey(tableName, clonedNext, nextSeq);
        const key = `${tableName}:${pkId}`;
        const existingRow = beforeRow !== undefined ? beforeRow : this.rowRefByKey.get(key) ?? null;
        const existingSeq = this.rowSeqByKey.get(key);
        const isInsert = existingRow === null && !stagedMutationMap.has(key);

        let seqOrder: number;
        if (existingSeq !== undefined) {
          seqOrder = existingSeq;
        } else if (stagedMutationMap.has(key)) {
          seqOrder = stagedMutationMap.get(key)!.seqOrder;
        } else {
          seqOrder = nextSeq;
          seqAlloc.set(tableName, nextSeq + 1);
        }

        const beforeCopy = existingRow ? { ...existingRow } : null;
        const mutation: StagedRowMutation = {
          tableName,
          pkId,
          seqOrder,
          isInsert,
          beforeRow: beforeCopy,
          afterRow: clonedNext,
        };
        stagedMutationMap.set(key, mutation);
        stagedMutations.push(mutation);
        stagedAudit.push({
          tenantId: actor.tenantId,
          plantId: clonedNext.plant_id || actor.plantId,
          actorUserId: actor.userId,
          actorRole: actor.role,
          action,
          tableName,
          pkId,
          beforeRow: beforeCopy,
          afterRow: clonedNext,
          createdAt: nowIso,
        });
      },
      setVersion: (entityKey: string, version: number): number => {
        stagedVersions.set(entityKey, version);
        return version;
      },
      bumpVersion: (entityKey: string): number => {
        const cur = stagedVersions.get(entityKey) ?? this.versions.get(entityKey) ?? 1;
        const next = cur + 1;
        stagedVersions.set(entityKey, next);
        return next;
      },
      saveIdempotency: (
        opts: { rawKey: string; operation: string; targetId: string; requestHash: string },
        statusCode: number,
        response: unknown
      ): void => {
        const scopedKey = buildScopedIdempotencyKey(
          actor.tenantId,
          actor.userId,
          opts.operation,
          opts.targetId,
          opts.rawKey
        );
        stagedIdempotency.push({
          scopedKey,
          rawKey: opts.rawKey,
          tenantId: actor.tenantId,
          userId: actor.userId,
          operation: opts.operation,
          targetId: opts.targetId,
          requestHash: opts.requestHash,
          statusCode,
          responseValue: response,
          responseJson: JSON.stringify(response),
          createdAt: nowIso,
        });
      },
      onAfterCommit: (hook: () => void): void => {
        afterCommitHooks.push(hook);
      },
    };

    const result = fn(tx);

    // Build ordered version updates
    const versionUpdates = Array.from(stagedVersions.entries()).map(([entityKey, version]) => ({
      entityKey,
      version,
      updatedAt: nowIso,
    }));

    // Commit to SQLite WAL first. Throws & rolls back SQLite if DB fails; memory untouched.
    if (
      stagedMutations.length > 0 ||
      versionUpdates.length > 0 ||
      stagedIdempotency.length > 0
    ) {
      this.persistence.commitTransaction({
        rowMutations: stagedMutations,
        versionUpdates,
        idempotencySaves: stagedIdempotency,
        auditEntries: stagedAudit,
      });
    }

    // Apply committed state into memory & indexes strictly AFTER SQLite COMMIT succeeded
    for (const mut of stagedMutations) {
      const key = `${mut.tableName}:${mut.pkId}`;
      const existingRef = this.rowRefByKey.get(key);
      if (existingRef) {
        Object.assign(existingRef, mut.afterRow);
      } else {
        const liveRow = { ...mut.afterRow };
        const arr = this.getTable(mut.tableName);
        arr.push(liveRow);
        this.rowRefByKey.set(key, liveRow);
        this.rowSeqByKey.set(key, mut.seqOrder);
        this.nextSeqByTable.set(mut.tableName, Math.max(this.nextSeqByTable.get(mut.tableName) || 0, mut.seqOrder + 1));
        const meta = this.tableMeta.get(mut.tableName);
        if (meta) meta.rowCount = arr.length;
      }
    }

    for (const [k, v] of stagedVersions.entries()) {
      this.versions.set(k, v);
    }

    for (const idem of stagedIdempotency) {
      const { responseJson: _drop, ...record } = idem;
      this.idempotencyStore.set(idem.scopedKey, record);
    }

    for (const hook of afterCommitHooks) {
      hook();
    }

    return result;
  }

  public getUserPlants(userId: string, tenantId: string): string[] {
    return this.userPlantsByUserTenant.get(`${userId}:${tenantId}`) || [];
  }

  public getMaterialPolicy(tenantId: string, plantId: string, materialId: string): CsvRow | undefined {
    return this.materialPoliciesByKey.get(`${tenantId}:${plantId}:${materialId}`);
  }

  public getPlant(plantId: string, tenantId?: string): CsvRow | undefined {
    if (tenantId) {
      return this.plantsByTenantPlant.get(`${tenantId}:${plantId}`);
    }
    return this.plantsById.get(plantId);
  }

  public getLiveRow(tableName: string, pkId: string): CsvRow | undefined {
    return this.rowRefByKey.get(`${tableName}:${pkId}`);
  }

  public close(): void {
    this.persistence.close();
  }

  private clearIndexes(): void {
    this.rowSeqByKey.clear();
    this.rowRefByKey.clear();
    this.nextSeqByTable.clear();
    this.customersById.clear();
    this.customerTermsByCustomerId.clear();
    this.productsById.clear();
    this.materialsById.clear();
    this.suppliersById.clear();
    this.carriersById.clear();
    this.usersById.clear();
    this.userPlantsByUserId.clear();
    this.userPlantsByUserTenant.clear();
    this.agentsById.clear();
    this.plantsById.clear();
    this.plantsByTenantPlant.clear();
    this.workCentersById.clear();
    this.bomsById.clear();
    this.bomsByProductId.clear();
    this.bomItemsByBomId.clear();
    this.ordersById.clear();
    this.orderItemsByOrderId.clear();
    this.financeChecksByOrderId.clear();
    this.financeRequestsByOrderId.clear();
    this.feasibilityPlansByOrderId.clear();
    this.planStepsByPlanId.clear();
    this.promiseChecksByOrderId.clear();
    this.fulfilmentSchedulesByOrderId.clear();
    this.orderStatusHistoryByOrderId.clear();
    this.orderChangesByOrderId.clear();
    this.productionOrdersByOrderId.clear();
    this.workflowsById.clear();
    this.workflowsByOrderId.clear();
    this.workflowTasksByWorkflowId.clear();
    this.workflowEventsByWorkflowId.clear();
    this.workflowExceptionsByWorkflowId.clear();
    this.workflowExceptionsById.clear();
    this.toolExecutionsByTaskId.clear();
    this.llmCallsByTaskId.clear();
    this.groundingChecksByTaskId.clear();
    this.inboundMessagesByWorkflowId.clear();
    this.outboundMessagesByWorkflowId.clear();
    this.reservationsByOrderId.clear();
    this.materialPoliciesByKey.clear();
    this.materialLotsByMaterialId.clear();
    this.shortagesById.clear();
    this.shortageImpactsByAlertId.clear();
    this.shortageImpactsByOrderId.clear();
    this.transfersById.clear();
    this.rfqsById.clear();
    this.rfqSuppliersByRfqId.clear();
    this.quotesByRfqId.clear();
    this.awardsByRfqId.clear();
    this.poById.clear();
    this.poLinesByPoId.clear();
    this.scorecardsBySupplierId.clear();
    this.risksBySupplierId.clear();
    this.approvalsById.clear();
    this.approvalStepsByApprovalId.clear();
    this.approvalsBySubjectId.clear();
    this.asnsById.clear();
    this.asnLinesByAsnId.clear();
    this.grnsById.clear();
    this.grnLinesByGrnId.clear();
    this.qcByGrnLineId.clear();
    this.shipmentsById.clear();
    this.shipmentsByOrderId.clear();
    this.packagesByShipmentId.clear();
    this.trackingByShipmentId.clear();
    this.ewayByShipmentId.clear();
    this.podByShipmentId.clear();
    this.podById.clear();
  }

  private buildIndexes(): void {
    this.clearIndexes();

    for (const [tableName, rows] of this.tables.entries()) {
      rows.forEach((row, idx) => {
        const pkId = this.resolvePrimaryKey(tableName, row, idx);
        const key = `${tableName}:${pkId}`;
        this.rowSeqByKey.set(key, idx);
        this.rowRefByKey.set(key, row);
      });
      this.nextSeqByTable.set(tableName, rows.length);
    }

    for (const r of this.getTable('customers')) this.customersById.set(r.customer_id, r);
    for (const r of this.getTable('customer_terms')) this.customerTermsByCustomerId.set(r.customer_id, r);
    for (const r of this.getTable('products')) this.productsById.set(r.product_id, r);
    for (const r of this.getTable('materials')) this.materialsById.set(r.material_id, r);
    for (const r of this.getTable('suppliers')) this.suppliersById.set(r.supplier_id, r);
    for (const r of this.getTable('carriers')) this.carriersById.set(r.carrier_id, r);
    for (const r of this.getTable('users_and_roles')) this.usersById.set(r.user_id, r);
    for (const r of this.getTable('user_plants')) {
      const list = this.userPlantsByUserId.get(r.user_id) || [];
      if (!list.includes(r.plant_id)) list.push(r.plant_id);
      this.userPlantsByUserId.set(r.user_id, list);

      const utKey = `${r.user_id}:${r.tenant_id || ''}`;
      const tenantList = this.userPlantsByUserTenant.get(utKey) || [];
      if (!tenantList.includes(r.plant_id)) tenantList.push(r.plant_id);
      this.userPlantsByUserTenant.set(utKey, tenantList);
    }
    for (const r of this.getTable('agents')) this.agentsById.set(r.agent_id, r);
    for (const r of this.getTable('plants')) {
      this.plantsById.set(r.plant_id, r);
      this.plantsByTenantPlant.set(`${r.tenant_id || ''}:${r.plant_id}`, r);
    }
    for (const r of this.getTable('work_centers')) this.workCentersById.set(r.work_center_id, r);
    for (const r of this.getTable('bill_of_materials')) {
      this.bomsById.set(r.bom_id, r);
      this.pushGroup(this.bomsByProductId, r.product_id, r);
    }
    for (const r of this.getTable('bom_items')) this.pushGroup(this.bomItemsByBomId, r.bom_id, r);

    // Orders
    for (const r of this.getTable('customer_orders')) {
      this.ordersById.set(r.order_id, r);
      if (!this.versions.has(`order:${r.order_id}`)) this.versions.set(`order:${r.order_id}`, 1);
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
      this.materialPoliciesByKey.set(`${r.tenant_id || ''}:${r.plant_id}:${r.material_id}`, r);
    }
    for (const r of this.getTable('material_lots')) this.pushGroup(this.materialLotsByMaterialId, r.material_id, r);
    for (const r of this.getTable('shortage_alerts')) this.shortagesById.set(r.alert_id, r);
    for (const r of this.getTable('shortage_impacts')) {
      this.pushGroup(this.shortageImpactsByAlertId, r.alert_id, r);
      this.pushGroup(this.shortageImpactsByOrderId, r.customer_order_id, r);
    }
    for (const r of this.getTable('transfer_proposals')) {
      this.transfersById.set(r.transfer_id, r);
      if (!this.versions.has(`transfer:${r.transfer_id}`)) this.versions.set(`transfer:${r.transfer_id}`, 1);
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
      if (!this.versions.has(`approval:${r.approval_id}`)) this.versions.set(`approval:${r.approval_id}`, 1);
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
