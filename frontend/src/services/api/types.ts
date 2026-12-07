export interface PaginationMeta {
  total: number;
  page: number;
  limit: number;
  totalPages: number;
}

export interface PaginatedResponse<T> {
  items: T[];
  counts?: {
    notConfirmed: number;
    confirmed: number;
  };
  pagination: PaginationMeta;
}

export interface DatasetHealthDto {
  status: string;
  datasetVersion: string;
  tablesLoaded: number;
  totalRows: number;
  loadDurationMs: number;
}

export interface DashboardDto {
  kpis: {
    totalOrdersCount: number;
    activeOrdersCount: number;
    activeUnits: number;
    openShortagesCount: number;
    totalShortagesCount: number;
    revenueAtRiskInr: number;
    pendingApprovalsCount: number;
    totalApprovalsCount: number;
    onTimeDeliveryPct: number;
    openPurchaseOrdersCount: number;
    inTransitShipmentsCount: number;
    rfqsCount: number;
  };
  stages: {
    intakeCleared: number;
    shortagesOpen: number;
    awardsRecommended: number;
    inProduction: number;
    dispatchedInTransit: number;
  };
  plantCapacity: Array<{
    plantId: string;
    plantName: string;
    state: string;
    utilizationPct: number;
    workCentersCount: number;
    specialization: string;
  }>;
  highlightOrder: {
    orderId: string;
    customerPoNo: string;
    status: string;
    plantId: string;
  } | null;
  agentsActiveCount: number;
}

export interface OrderSummaryDto {
  id: string;
  orderNumber: string;
  customerPoNo: string;
  customerId: string;
  customerName: string;
  plantId: string;
  shipTo: string;
  priority: string;
  paymentTerms: string;
  requestedDate: string;
  promisedDate: string | null;
  feasibilityStatus: string;
  status: string;
  intakeChannel?: 'email' | 'manual' | 'excel';
  orderCategory?: 'not_confirmed' | 'confirmed';
  fulfilmentPlan?: 'FINISHED_GOODS' | 'PRODUCTION';
  flowStage?: string;
  estimatedCost?: number;
  estimatedCompletionDate?: string;
  currency: string;
  totalAmount: number;
  totalUnits: number;
  lineCount: number;
  financeStatus: 'PASS' | 'FAIL' | 'PENDING';
  shortageCount: number;
  createdAt: string;
  updatedAt: string;
  version: number;
}

export interface OrderDetailDto extends OrderSummaryDto {
  customer: {
    customerId: string;
    name: string;
    email: string;
    gstin: string;
    billingAddress: string;
    creditLimit: number | null;
    paymentTerms: string;
  } | null;
  items: Array<{
    lineNo: number;
    itemId: string;
    productId: string;
    sku: string;
    productName: string;
    quantity: number;
    unitPrice: number;
    totalPrice: number;
    uom: string;
    lineStatus: string;
    bomId: string;
    bomVersion: string;
    bomComponentsCount: number;
    bomItems: Array<{
      materialId: string;
      materialCode: string;
      materialName: string;
      qtyPerUnit: number;
      uom: string;
    }>;
  }>;
  financeGate: {
    checkId: string | null;
    status: 'PASS' | 'FAIL' | 'PENDING';
    creditOk: boolean;
    marginOk: boolean;
    advanceRequired: boolean;
    marginPct: number;
    requests: Array<Record<string, string>>;
  };
  inventoryGate: {
    status: 'PASS' | 'HOLD' | 'PENDING';
    bomExplosionComplete: boolean;
    hasShortage: boolean;
    shortageItemsCount: number;
    shortages: Array<{
      impactId: string;
      alertId: string;
      materialId: string;
      materialName: string;
      qtyShort: number;
      needBy: string;
      productionOrderId: string;
      status: string;
    }>;
  };
  feasibilityPlans: Array<{
    planId: string;
    workflowId: string;
    totalQty: number;
    verdict: string;
    deliveryDate: string;
    deadlineDate: string;
    bufferDays: number;
    biggestRisk: string;
    createdAt: string;
    steps: Array<{
      stepId: string;
      stepName: string;
      startDay: number;
      endDay: number;
      qty: number | null;
    }>;
  }>;
  promiseChecks: Array<{
    checkId: string;
    workflowId: string;
    planId: string;
    stockOk: boolean;
    capacityOk: boolean;
    promisedDate: string;
    confidence: number;
    risks: unknown;
    bomRefs: unknown;
    createdAt: string;
  }>;
  fulfilmentSchedules: Array<{
    scheduleId: string;
    orderItemId: string;
    shipmentId: string;
    plannedQuantity: number;
    requestedDate: string;
    approvedDate: string;
    status: string;
  }>;
  fulfilmentProposals?: Array<{
    proposalId: string;
    orderId: string;
    status: string;
    splits: Array<{
      orderItemId: string;
      productId: string;
      quantity: number;
      requestedDate: string;
      notes?: string;
    }>;
    totalProposedQty: number;
    rationale?: string;
    createdBy: string;
    createdAt: string;
    acceptance?: {
      acceptedBy: string;
      acceptedAt: string;
      decision: string;
      evidenceRefs?: unknown[];
      notes?: string;
      recordedBy: string;
      recordedAt: string;
    } | null;
    approvalId?: string | null;
  }>;
  statusHistory: Array<{
    historyId: string;
    fromStatus: string | null;
    toStatus: string;
    changedAt: string;
  }>;
  orderChanges: Array<Record<string, string>>;
  workflows: Array<{
    workflowId: string;
    status: string;
    startedAt: string;
    sharedContext: unknown;
    tasks: Array<{
      taskId: string;
      agentId: string;
      agentName: string;
      status: string;
      confidence: number;
      reasoningSummary: string;
      groundingPassed: boolean;
      createdAt: string;
    }>;
    events: Array<{
      eventId: string;
      eventType: string;
      payload: unknown;
      timestamp: string;
    }>;
    exceptions: Array<Record<string, string>>;
  }>;
  approvals: Array<{
    approvalId: string;
    subjectType: string;
    amount: number;
    approvalLevel: string;
    status: string;
    decisionReason: string;
    requestedAt: string;
    responseAt: string | null;
    dueAt: string;
    version: number;
  }>;
  shipments: Array<{
    shipmentId: string;
    carrierName: string;
    trackingNumber: string;
    dispatchDate: string;
    eta: string;
    vehicleNo: string;
    status: string;
    eWayBillNo: string | null;
    podStatus: string;
    signedBy: string | null;
  }>;
  productionWorkOrders: Array<{
    pwoId: string;
    bomId: string;
    targetDate: string;
    startDate: string;
    finishDate: string;
    quantity: number;
    status: string;
  }>;
  inboundMessages?: Array<{
    messageId: string;
    channel: string;
    sender: string;
    receivedAt: string;
  }>;
  outboundMessages?: Array<{
    messageId: string;
    channel: string;
    approvedBy: string;
    subject: string;
    messageType: string;
    sentAt: string;
  }>;
  stockReservations?: Array<{
    reservationId: string;
    stockId: string;
    quantity: number;
    reservationType: string;
    expiresAt: string;
  }>;
}

export interface AgentPipelineMetricDto {
  agentId: string;
  name: string;
  domain: string;
  tasksCount: number;
  avgLatencyMs: number;
  isActive: boolean;
}

export interface AgentPipelineDto {
  plantId: string;
  triggerCount: number;
  sources: Array<{ id: string; label: string; count: number }>;
  intake: AgentPipelineMetricDto & {
    documentsExtracted: number;
    messagesIngested: number;
  };
  orchestrator: AgentPipelineMetricDto & {
    workflowsTotal: number;
    workflowsActive: number;
  };
  specialists: AgentPipelineMetricDto[];
  policyCheck: {
    activeRulesCount: number;
    financeChecksCount: number;
    passedCount: number;
  };
  actions: {
    reserveStockCount: number;
    purchaseOrdersCount: number;
    shipmentsCount: number;
    approvalsTotalCount: number;
    approvalsPendingCount: number;
    confirmationsSentCount: number;
  };
  auditOutcomes: {
    eventsLoggedCount: number;
    groundingTotalCount: number;
    groundingPassedPct: number;
  };
}

export interface InventorySummaryDto {
  materialId: string;
  materialCode: string;
  materialName: string;
  category: string;
  plantId: string;
  unit: string;
  standardCost: number;
  inTransitExcluded: number;
  locationsCount: number;
  reorderPoint: number;
  buckets: {
    grossPhysicalOnHand: number;
    allocated: number;
    reserved: number;
    overlappingAllocReserved: number;
    blocked: number;
    qualityHeld: number;
    damagedOrRejected: number;
    safetyStock: number;
  };
  currentNetAvailable: number;
}

export interface FinishedGoodStockDto {
  productId: string;
  sku: string;
  name: string;
  warehouseId: string;
  zone: string;
  readyUnits: number;
  inProductionUnits: number;
  committedUnits: number;
  dispatchedUnits: number;
  unitPrice: number;
  status: 'READY' | 'LOW_STOCK' | 'BUILD_NEEDED' | 'NO_STOCK';
}

export interface RawMaterialStockDto extends InventorySummaryDto {
  warehouseId: string;
  locations: string[];
  qcHoldAndBlocked: number;
  stockStatus: 'DEFICIT' | 'BELOW_REORDER' | 'QC_HOLD' | 'HEALTHY';
}

export interface InventoryOverviewDto {
  plantId: string;
  finishedGoodsWarehouse: string;
  rawMaterialWarehouse: string;
  storageLocations?: Array<{
    locationId: string;
    warehouseId: string;
    zone: string;
    bin: string;
  }>;
  totals: {
    finishedGoodsSkus: number;
    finishedGoodsReadyUnits: number;
    finishedGoodsInProduction: number;
    finishedGoodsCommitted: number;
    rawMaterialCount: number;
    rawMaterialOnHandUnits: number;
    rawMaterialNetAvailableUnits: number;
    rawMaterialQcHoldUnits: number;
    rawMaterialLowCount: number;
    openShortagesCount: number;
    pendingTransfersCount: number;
    pendingQcCount: number;
  };
  finishedGoods: FinishedGoodStockDto[];
  rawMaterials: RawMaterialStockDto[];
  workflow: {
    receivingGrns: Array<{
      id: string;
      grnNumber: string;
      poNumber: string;
      supplierName: string;
      receivedAt: string;
      receivedQty: number;
      status: string;
      qmsDisposition: string;
      quarantineReleased: boolean;
    }>;
    activeWorkOrders: Array<{
      pwoId: string;
      orderId: string;
      productId: string;
      productName: string;
      quantity: number;
      status: string;
      targetDate: string;
    }>;
    qcHeldMaterials: RawMaterialStockDto[];
    cycleCounts: Array<{
      countId: string;
      materialId: string;
      materialName: string;
      locationId: string;
      systemQty: number;
      countedQty: number;
      varianceQty: number;
      countDate: string;
      countedBy: string;
    }>;
    shortages: ShortageDto[];
    replenishments: Array<{
      proposalId: string;
      materialId: string;
      materialName: string;
      qtyNeeded: number;
      rationale: string;
      status: string;
      createdAt: string;
    }>;
    reservations: Array<{
      reservationId: string;
      orderId: string;
      bomId: string;
      quantity: number;
      reservationType: string;
      expiresAt: string;
    }>;
    transfers: Array<{
      transfer_id: string;
      material_id: string;
      materialName: string;
      from_plant: string;
      to_plant: string;
      quantity: number;
      status: string;
      created_at: string;
    }>;
    movements: Array<{
      movement_id: string;
      material_id: string;
      materialName: string;
      location_id: string;
      movement_type: string;
      quantity: string;
      reference: string;
      created_at: string;
    }>;
  };
}

export interface ShortageDto {
  id: string;
  materialId: string;
  materialName: string;
  orderId: string;
  plantId: string;
  shortageDate: string;
  deficitQuantity: number;
  uom: string;
  alertType: string;
  affectedOrdersCount: number;
  revenueAtRiskInr: number;
  status: string;
  createdAt: string;
}

export interface RfqDto {
  id: string;
  rfqNumber: string;
  proposalId: string;
  plantId: string;
  materialId: string;
  materialName: string;
  targetQuantity: number;
  requiredDate: string;
  status: string;
  quotes: Array<{
    quoteId: string;
    supplierId: string;
    supplierName: string;
    supplierCountry: string;
    unitPriceInr: number;
    leadTimeDays: number;
    freightInr: number;
    landedCostInr: number;
    qualityRating: number;
    esgScore: number;
    isRecommended: boolean;
  }>;
  awardDecision: {
    awardId: string;
    quoteId: string;
    recommendedBy: string;
    decidedBy: string;
    reason: string;
    decidedAt: string;
  } | null;
  linkedPoId: string | null;
}

export interface ApprovalDto {
  id: string;
  taskId: string;
  subjectType: string;
  subjectReference: string;
  title: string;
  amountInr: number;
  approvalLevel: string;
  status: string;
  assignedUserId: string;
  assignedUserName: string;
  assignedRole: string;
  reason?: string;
  requestedAt: string;
  responseAt: string | null;
  dueAt: string;
  plantId: string;
  version: number;
}

export interface InboundReceiptDto {
  id: string;
  grnNumber: string;
  poNumber: string;
  asnNumber: string;
  supplierName: string;
  plantId: string;
  receivedAt: string;
  receivedQty: number;
  discrepancyQty: number;
  status: string;
  qmsDisposition: 'PASS' | 'QUARANTINE' | 'FAIL';
  quarantineReleased: boolean;
}

export interface ShipmentDto {
  id: string;
  shipmentNumber: string;
  orderNumber: string;
  customerName: string;
  carrierName: string;
  plantId: string;
  dispatchDate: string;
  eta: string;
  vehicleNo: string;
  packagesCount: number;
  totalUnits: number;
  truckBookingApproved: boolean;
  eWayBillNumber: string;
  status: string;
  podStatus: 'PENDING' | 'VERIFIED' | 'DISPUTED';
}

export interface ShipmentDetailDto {
  id: string;
  orderId: string;
  plantId: string;
  carrierName: string;
  vehicleNo: string;
  dispatchDate: string;
  eta: string;
  status: string;
  truckBookingApproved?: boolean;
  eWayBillNumber: string;
  packages: Array<{
    package_id: string;
    shipment_id: string;
    product_id: string;
    quantity: string;
    weight: string;
    order_item_id: string;
    schedule_id: string;
  }>;
  trackingEvents: Array<{
    event_id: string;
    shipment_id: string;
    location: string;
    status: string;
    event_time: string;
    source: string;
    provider: string;
    received_at: string;
    dedupe_key: string;
  }>;
  pod: {
    podId: string;
    deliveredAt: string;
    signedBy: string;
    receiverDesignation: string;
    receiverOrganisation: string;
    discrepancyStatus: string;
  } | null;
}

export interface CreateShipmentRequest {
  orderId: string;
  carrierId: string;
  packages: Array<{
    orderItemId: string;
    quantity: number;
    weight?: number;
    scheduleId?: string;
    productId?: string;
  }>;
  eta?: string;
  vehicleNo?: string;
  lrNumber?: string;
  trackingNumber?: string;
  ewayBill?: {
    ewbNo: string;
    irn?: string;
    validUntil?: string;
  };
}

export interface DispatchShipmentRequest {
  vehicleNo: string;
  dispatchDate?: string;
  lrNumber?: string;
  eta?: string;
  location?: string;
}

export interface RecordTrackingEventRequest {
  location: string;
  status: 'picked_up' | 'in_transit' | 'out_for_delivery' | 'arrived' | 'delayed' | 'exception';
  source: string;
  provider: string;
  eventTime: string;
  receivedAt?: string;
  dedupeKey?: string;
}

export interface FailDeliveryRequest {
  reason: string;
  location?: string;
  eventTime?: string;
}

export interface CancelShipmentRequest {
  reason: string;
}

export interface SubmitPodRequest {
  documentId: string;
  signedBy: string;
  receiverDesignation: string;
  receiverOrganisation: string;
  deliveredAt: string;
  discrepancyStatus: 'none' | 'damaged' | 'shortage' | 'wrong_item' | 'refused' | 'disputed';
}

export interface ResolvePodDisputeRequest {
  outcome: 'CLEARED' | 'CONFIRMED_DISCREPANCY' | 'REJECTED';
  reason: string;
}

export interface AgentOperationsDto {
  agents: Array<{
    id: string;
    name: string;
    domain: string;
    isActive: boolean;
    tasksCompleted: number;
    avgLatencyMs: number;
    status: string;
    currentTask: string;
  }>;
  exceptionsCount: number;
  openExceptionsCount: number;
  recentExceptions: Array<Record<string, string>>;
}

export interface AuditTelemetryDto {
  id: string;
  taskId: string;
  workflowId: string;
  agentId: string;
  agentName: string;
  toolName: string;
  model: string;
  tokensUsed: number;
  costInr: number;
  latencyMs: number;
  groundingScore: number;
  timestamp: string;
}

export interface WorkflowExceptionDto {
  id: string;
  exceptionId: string;
  workflowId: string;
  orderId: string | null;
  taskId: string;
  exceptionType: string;
  recommendation: string;
  status: string;
  resolvedBy: string | null;
  resolvedAt: string | null;
  plantId: string;
  createdAt: string;
}

export interface ApprovalDelegationDto {
  delegationId: string;
  delegatorUserId: string;
  delegatorName: string;
  delegateUserId: string;
  delegateName: string;
  scope: string;
  validFrom: string;
  validTo: string;
  reason: string;
  status: string;
  plantId: string;
}

export interface AnalyticsOverviewDto {
  plantId: string;
  orders: {
    total: number;
    byStatus: Array<{ status: string; count: number }>;
  };
  inventory: {
    totalShortageAlerts: number;
    openShortages: number;
    estimatedRiskInr: number;
  };
  suppliers: {
    total: number;
    avgOtifPct: number;
    avgFillRatePct: number;
    highRiskCount: number;
  };
  logistics: {
    totalShipments: number;
    pendingBooking?: number;
    booked?: number;
    inTransit: number;
    delivered: number;
    failedDelivery?: number;
    podDisputed?: number;
    cancelled?: number;
    rejected?: number;
    podsVerified: number;
    podsDisputed: number;
    podsPending?: number;
  };
  procurement?: {
    totalPos: number;
    openPos: number;
    totalPoValueInr: number;
    totalGrns: number;
  };
  budgets?: {
    totalBudgetInr: number;
    totalSpentInr: number;
    totalBalanceInr: number;
    utilizationPct: number;
  };
  cycleCounts?: {
    totalCounts: number;
    varianceCount: number;
    unadjustedVarianceCount: number;
    netVarianceQty: number;
  };
  agents: {
    totalLlmCalls: number;
    totalTokens: number;
    totalCostInr: number;
    avgLatencyMs: number;
    groundingPassedPct: number;
  };
}

export interface ReconciliationReportDto {
  plantId: string;
  generatedAt: string;
  healthy: boolean;
  summary: {
    inventoryLedgerReconciled: number;
    inventoryLedgerVariances: number;
    inventoryLedgerUnverifiable: number;
    inTransitReconciled: number;
    inTransitVariances: number;
    inTransitUnverifiable: number;
    reservationMismatches: number;
    poOverReceivedLines: number;
    orderOverShippedItems: number;
    orderUnderShippedItems: number;
    orderFullyShippedItems: number;
    orderPartiallyShippedItems: number;
    partialDeliveriesCount: number;
    cancelledShipmentsCount: number;
    rejectedShipmentsCount: number;
    deliveredWithoutVerifiedPod: number;
    disputedPods: number;
    unadjustedCycleCounts: number;
    budgetBalanceMismatches: number;
  };
  inventoryLedger: {
    reconciledCount: number;
    varianceCount: number;
    unverifiableCount: number;
    variances: Array<{
      plantId: string;
      materialId: string;
      locationId: string;
      status: string;
      stockQty: number;
      ledgerNetQty: number;
      varianceQty: number;
    }>;
    unverifiable: Array<{
      plantId: string;
      materialId: string;
      locationId: string;
      status: string;
      stockQty: number;
      ledgerNetQty: number;
      unsupportedMovementTypes: string[];
    }>;
  };
  inTransit: {
    reconciledCount: number;
    varianceCount: number;
    unverifiableCount: number;
    totalStockInTransitQty: number;
    totalExpectedTransferInTransitQty: number;
    variances: Array<{
      plantId: string;
      materialId: string;
      status: string;
      stockInTransitQty: number;
      expectedTransferInTransitQty: number;
      varianceQty: number;
    }>;
    unverifiable: Array<{
      plantId: string;
      materialId: string;
      status: string;
      stockInTransitQty: number;
      expectedTransferInTransitQty: number;
      reason: string;
    }>;
  };
  reservations: {
    matchedCount: number;
    mismatchCount: number;
    totalHardReservedQty: number;
    totalSoftReservedQty: number;
    softReservationCount: number;
    mismatches: Array<{
      stockId: string;
      plantId: string;
      materialId: string;
      stockReservedQty: number;
      reservationsSumQty: number;
      hardReservationsSumQty?: number;
      softReservationsSumQty?: number;
      varianceQty: number;
    }>;
  };
  inboundPoGrn: {
    totalPoLines: number;
    fullyReceivedLines: number;
    fullyAcceptedLines: number;
    openLines: number;
    overReceivedCount: number;
    totals: {
      orderedQty: number;
      receivedQty: number;
      acceptedQty: number;
      rejectedQty: number;
      quarantinedQty: number;
      outstandingQty: number;
      overReceivedQty: number;
    };
    overReceived: Array<Record<string, unknown>>;
    lines: Array<Record<string, unknown>>;
  };
  outboundOrderShipment: {
    overShippedCount: number;
    underShippedCount: number;
    fullyShippedItemsCount: number;
    partiallyShippedItemsCount: number;
    partialDeliveriesCount: number;
    cancelledShipmentsCount: number;
    rejectedShipmentsCount: number;
    overShipped: Array<Record<string, unknown>>;
    underShipped: Array<Record<string, unknown>>;
    deliveredWithoutVerifiedPod: string[];
    disputedPodsCount: number;
    disputedPods: Array<{
      podId: string;
      shipmentId: string;
      discrepancyStatus: string;
    }>;
  };
  cycleCountsAndBudgets: {
    unadjustedCycleCountCount: number;
    unadjustedCycleCounts: Array<Record<string, unknown>>;
    budgetBalanceMismatchCount: number;
    budgetBalanceMismatches: Array<Record<string, unknown>>;
  };
}

export interface IntegrationHealthDto {
  connectors: Array<{
    id: string;
    name: string;
    protocol: string;
    status: string;
    messagesCount: number;
    errorRatePct: number;
  }>;
  dlqCount: number;
  failedTools: Array<Record<string, string>>;
}

export interface ReturnItemDto {
  returnItemId: string;
  rmaId: string;
  orderItemId?: string | null;
  poLineId?: string | null;
  grnLineId?: string | null;
  productId?: string | null;
  materialId?: string | null;
  lotId?: string | null;
  requestedQty: number;
  receivedQty: number;
  unitPrice: number;
  currencyCode: string;
  disposition?: 'restock' | 'quarantine' | 'scrap' | string | null;
  qcInspectionId?: string | null;
  dispatchRef?: string | null;
  dispatchedAt?: string | null;
}

export interface ReturnAuthorizationDto {
  id: string;
  rmaId: string;
  returnType: 'customer' | 'supplier' | string;
  orderId?: string | null;
  shipmentId?: string | null;
  poId?: string | null;
  grnId?: string | null;
  customerId?: string | null;
  supplierId?: string | null;
  reasonCode: string;
  reasonNotes?: string | null;
  status: string;
  requestedBy: string;
  authorizedBy?: string | null;
  plantId: string;
  itemCount: number;
  totalRequestedQty: number;
  version: number;
  createdAt: string;
  updatedAt: string;
  items?: ReturnItemDto[];
}

export interface DebitNoteAdjustmentDto {
  adjustmentId: string;
  debitNoteId: string;
  adjustmentType: 'tax' | 'freight' | 'deduction' | string;
  description: string;
  ratePct?: number | null;
  amount: number;
}

export interface DebitNoteDto {
  id: string;
  debitNoteId: string;
  rmaId: string;
  poId?: string | null;
  grnId?: string | null;
  supplierId: string;
  currencyCode: string;
  subtotalAmount: number;
  taxAmount: number;
  taxBreakdown?: Record<string, unknown> | null;
  freightAmount: number;
  deductionsAmount: number;
  totalAmount: number;
  approvalId?: string | null;
  financeRequestId?: string | null;
  financeHandoffRef?: string | null;
  status: string;
  issuedAt?: string | null;
  settledAt?: string | null;
  plantId: string;
  version: number;
  adjustments: DebitNoteAdjustmentDto[];
  createdAt: string;
  updatedAt: string;
}
