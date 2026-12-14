import { AvailabilityEngine, type InventoryBuckets } from '@/services/domain/AvailabilityEngine';
import { type OrderStatusType, type GateCheckStatusType, type QmsDispositionType } from '@/components/status/StatusBadge';

export interface OrderItem {
  lineNo: number;
  materialId: string;
  materialName: string;
  quantity: number;
  unitPrice: number;
  totalPrice: number;
  uom: string;
}

export interface OrderRecord {
  id: string;
  orderNumber: string;
  customerId: string;
  customerName: string;
  plantId: string;
  requestedDate: string;
  promisedDate: string | null;
  status: OrderStatusType;
  currency: string;
  totalAmount: number;
  items: OrderItem[];
  financeGate: {
    status: GateCheckStatusType;
    creditLimitChecked: boolean;
    overdueInvoicesChecked: boolean;
    minMarginChecked: boolean;
    comments: string;
  };
  inventoryGate: {
    status: GateCheckStatusType;
    bomExplosionComplete: boolean;
    hasShortage: boolean;
    shortageItemsCount: number;
  };
  feasibility: {
    plantCapacityAvailable: boolean;
    earliestAssemblyDate: string;
    suggestedPromiseDate: string;
    approvedByCommitmentDesk: boolean;
  };
  version: number;
}

export interface InventoryItem {
  materialId: string;
  materialName: string;
  category: string;
  plantId: string;
  unit: string;
  buckets: InventoryBuckets;
  currentNetAvailable: number;
}

export interface ShortageAlert {
  id: string;
  materialId: string;
  materialName: string;
  plantId: string;
  deficitQuantity: number;
  uom: string;
  affectedOrdersCount: number;
  revenueAtRiskInr: number;
  status: 'OPEN' | 'SOURCING_INITIATED' | 'RESOLVED';
}

export interface SupplierQuote {
  quoteId: string;
  supplierId: string;
  supplierName: string;
  unitPriceInr: number;
  leadTimeDays: number;
  qualityRating: number; // 0-100
  esgScore: number; // 0-100
  landedCostInr: number;
  isRecommended: boolean;
}

export interface RfqRecord {
  id: string;
  rfqNumber: string;
  materialId: string;
  materialName: string;
  targetQuantity: number;
  requiredDate: string;
  status: 'OPEN' | 'EVALUATING' | 'AWARD_RECOMMENDED' | 'CLOSED';
  quotes: SupplierQuote[];
}

export interface ApprovalRecord {
  id: string;
  type: 'BUYER_AWARD' | 'ORDER_COMMITMENT' | 'LOGISTICS_TRUCK' | 'DOA_LEVEL';
  title: string;
  subjectReference: string;
  amountInr?: number;
  status: 'WAITING' | 'ACTIONABLE' | 'APPROVED' | 'REJECTED' | 'INFO_REQUESTED' | 'EXPIRED';
  assignedRole: string;
  assignedUserId?: string;
  version: number;
  dueAt: string;
  reason?: string;
}

export interface InboundReceipt {
  id: string;
  grnNumber: string;
  poNumber: string;
  asnNumber: string;
  supplierName: string;
  receivedAt: string;
  receivedQty: number;
  discrepancyQty: number;
  qmsDisposition: QmsDispositionType;
  quarantineReleased: boolean;
}

export interface ShipmentRecord {
  id: string;
  shipmentNumber: string;
  orderNumber: string;
  customerName: string;
  carrierName: string;
  packagesCount: number;
  truckBookingApproved: boolean;
  eWayBillNumber: string;
  podStatus: 'PENDING' | 'VERIFIED' | 'DISPUTED';
}

export interface TelemetryEvent {
  id: string;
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

// In-Memory Behavioral Database seeded with realistic smartphone manufacturing data
class MockRepositoryStore {
  public orders: OrderRecord[] = [
    {
      id: 'ORD-1001',
      orderNumber: 'SO-1001',
      customerId: 'CUST-01',
      customerName: 'NexGen Mobile Retail Ltd',
      plantId: 'P01',
      requestedDate: '2026-12-20',
      promisedDate: null,
      status: 'VALIDATING',
      currency: 'INR',
      totalAmount: 18500000,
      items: [
        {
          lineNo: 1,
          materialId: 'MAT-PH-01',
          materialName: 'Apex 5G Smartphone (Midnight Black)',
          quantity: 10000,
          unitPrice: 1850,
          totalPrice: 18500000,
          uom: 'PCS',
        },
      ],
      financeGate: {
        status: 'PASS',
        creditLimitChecked: true,
        overdueInvoicesChecked: true,
        minMarginChecked: true,
        comments: 'Customer credit limit: 25M INR. Total exposure 18.5M INR within limits. Gross margin 19.4% exceeds 18% floor.',
      },
      inventoryGate: {
        status: 'HOLD',
        bomExplosionComplete: true,
        hasShortage: true,
        shortageItemsCount: 2,
      },
      feasibility: {
        plantCapacityAvailable: true,
        earliestAssemblyDate: '2026-12-18',
        suggestedPromiseDate: '2026-12-24',
        approvedByCommitmentDesk: false,
      },
      version: 1,
    },
    {
      id: 'ORD-1002',
      orderNumber: 'SO-1002',
      customerId: 'CUST-02',
      customerName: 'Aura Distributors Ltd',
      plantId: 'P02',
      requestedDate: '2026-12-15',
      promisedDate: '2026-12-18',
      status: 'COMMITTED',
      currency: 'INR',
      totalAmount: 7200000,
      items: [
        {
          lineNo: 1,
          materialId: 'MAT-PH-02',
          materialName: 'Pulse 4G Budget Smartphone (Ocean Blue)',
          quantity: 6000,
          unitPrice: 1200,
          totalPrice: 7200000,
          uom: 'PCS',
        },
      ],
      financeGate: {
        status: 'PASS',
        creditLimitChecked: true,
        overdueInvoicesChecked: true,
        minMarginChecked: true,
        comments: 'Fully approved.',
      },
      inventoryGate: {
        status: 'PASS',
        bomExplosionComplete: true,
        hasShortage: false,
        shortageItemsCount: 0,
      },
      feasibility: {
        plantCapacityAvailable: true,
        earliestAssemblyDate: '2026-12-12',
        suggestedPromiseDate: '2026-12-18',
        approvedByCommitmentDesk: true,
      },
      version: 2,
    },
    {
      id: 'ORD-1003',
      orderNumber: 'SO-1003',
      customerId: 'CUST-03',
      customerName: 'Starlight Electronics Hub',
      plantId: 'P01',
      requestedDate: '2026-12-10',
      promisedDate: null,
      status: 'DRAFT',
      currency: 'INR',
      totalAmount: 32000000,
      items: [
        {
          lineNo: 1,
          materialId: 'MAT-PH-01',
          materialName: 'Apex 5G Smartphone (Silver Frost)',
          quantity: 17000,
          unitPrice: 1882,
          totalPrice: 32000000,
          uom: 'PCS',
        },
      ],
      financeGate: {
        status: 'FAIL',
        creditLimitChecked: false,
        overdueInvoicesChecked: false,
        minMarginChecked: true,
        comments: 'CRITICAL HOLD: Customer overdue invoices exceed 45 days. Credit limit 20M INR exceeded by order volume.',
      },
      inventoryGate: {
        status: 'PENDING',
        bomExplosionComplete: false,
        hasShortage: false,
        shortageItemsCount: 0,
      },
      feasibility: {
        plantCapacityAvailable: false,
        earliestAssemblyDate: '2026-12-25',
        suggestedPromiseDate: '2027-01-05',
        approvedByCommitmentDesk: false,
      },
      version: 1,
    },
  ];

  public rawInventory: {
    materialId: string;
    materialName: string;
    category: string;
    plantId: string;
    unit: string;
    buckets: InventoryBuckets;
  }[] = [
    {
      materialId: 'MAT-PCB-01',
      materialName: '5G Main Motherboard Rev 3.2',
      category: 'Electronics',
      plantId: 'P01',
      unit: 'PCS',
      buckets: {
        grossPhysicalOnHand: 14200,
        allocated: 10000,
        reserved: 2500,
        overlappingAllocReserved: 500,
        blocked: 200,
        qualityHeld: 400,
        damagedOrRejected: 50,
        safetyStock: 1500,
      },
    },
    {
      materialId: 'MAT-BAT-02',
      materialName: '5000mAh Li-Po High Density Battery Cell',
      category: 'Power & Batteries',
      plantId: 'P01',
      unit: 'PCS',
      buckets: {
        grossPhysicalOnHand: 8500,
        allocated: 10000, // Deficit!
        reserved: 1000,
        overlappingAllocReserved: 0,
        blocked: 100,
        qualityHeld: 300,
        damagedOrRejected: 0,
        safetyStock: 1200,
      },
    },
    {
      materialId: 'MAT-DISP-03',
      materialName: '6.7-inch 120Hz AMOLED Screen Assembly',
      category: 'Displays',
      plantId: 'P01',
      unit: 'PCS',
      buckets: {
        grossPhysicalOnHand: 11800,
        allocated: 10000,
        reserved: 800,
        overlappingAllocReserved: 200,
        blocked: 0,
        qualityHeld: 150,
        damagedOrRejected: 30,
        safetyStock: 1000,
      },
    },
    {
      materialId: 'MAT-CAM-04',
      materialName: '64MP Quad OIS Camera Module',
      category: 'Optics',
      plantId: 'P02',
      unit: 'PCS',
      buckets: {
        grossPhysicalOnHand: 9200,
        allocated: 6000,
        reserved: 1500,
        overlappingAllocReserved: 300,
        blocked: 50,
        qualityHeld: 100,
        damagedOrRejected: 10,
        safetyStock: 1000,
      },
    },
  ];

  public shortageAlerts: ShortageAlert[] = [
    {
      id: 'SHRT-01',
      materialId: 'MAT-BAT-02',
      materialName: '5000mAh Li-Po High Density Battery Cell',
      plantId: 'P01',
      deficitQuantity: 4100,
      uom: 'PCS',
      affectedOrdersCount: 1,
      revenueAtRiskInr: 18500000,
      status: 'SOURCING_INITIATED',
    },
    {
      id: 'SHRT-02',
      materialId: 'MAT-IC-08',
      materialName: 'Power Management IC (PMIC PM8350)',
      plantId: 'P01',
      deficitQuantity: 2800,
      uom: 'PCS',
      affectedOrdersCount: 2,
      revenueAtRiskInr: 24300000,
      status: 'OPEN',
    },
  ];

  public rfqs: RfqRecord[] = [
    {
      id: 'RFQ-2026-088',
      rfqNumber: 'RFQ-2026-088',
      materialId: 'MAT-BAT-02',
      materialName: '5000mAh Li-Po High Density Battery Cell',
      targetQuantity: 10000,
      requiredDate: '2026-12-16',
      status: 'AWARD_RECOMMENDED',
      quotes: [
        {
          quoteId: 'Q-01',
          supplierId: 'SUP-01',
          supplierName: 'Amperex Energy Tech (Shenzhen)',
          unitPriceInr: 442,
          leadTimeDays: 12,
          qualityRating: 98,
          esgScore: 92,
          landedCostInr: 472,
          isRecommended: true,
        },
        {
          quoteId: 'Q-02',
          supplierId: 'SUP-02',
          supplierName: 'Bharat Cell Power Ltd (Noida)',
          unitPriceInr: 458,
          leadTimeDays: 7,
          qualityRating: 94,
          esgScore: 88,
          landedCostInr: 475,
          isRecommended: false,
        },
        {
          quoteId: 'Q-03',
          supplierId: 'SUP-03',
          supplierName: 'Titan Battery Co (Taiwan)',
          unitPriceInr: 435,
          leadTimeDays: 18,
          qualityRating: 96,
          esgScore: 84,
          landedCostInr: 488,
          isRecommended: false,
        },
      ],
    },
  ];

  public approvals: ApprovalRecord[] = [
    {
      id: 'APP-101',
      type: 'BUYER_AWARD',
      title: 'Supplier Award & Draft PO: Battery Cell Sourcing (10,000 PCS)',
      subjectReference: 'RFQ-2026-088 / MAT-BAT-02',
      amountInr: 4720000,
      status: 'ACTIONABLE',
      assignedRole: 'Buyer / Procurement User',
      assignedUserId: 'USR-05',
      version: 1,
      dueAt: '2026-12-02T18:00:00Z',
    },
    {
      id: 'APP-102',
      type: 'ORDER_COMMITMENT',
      title: 'Customer Delivery Date Promise: Order SO-1001 (NexGen Mobile)',
      subjectReference: 'SO-1001 / Promised: 2026-12-24',
      amountInr: 18500000,
      status: 'ACTIONABLE',
      assignedRole: 'Order Commitment Approver',
      assignedUserId: 'USR-03',
      version: 1,
      dueAt: '2026-12-01T12:00:00Z',
    },
    {
      id: 'APP-103',
      type: 'LOGISTICS_TRUCK',
      title: 'Carrier Booking: 2x 32ft Dedicated Container Trucks (P01 -> Delhi)',
      subjectReference: 'SHP-9021 / SafeFreight Logistics',
      amountInr: 145000,
      status: 'ACTIONABLE',
      assignedRole: 'Logistics Lead',
      assignedUserId: 'USR-08',
      version: 1,
      dueAt: '2026-12-03T10:00:00Z',
    },
  ];

  public inboundReceipts: InboundReceipt[] = [
    {
      id: 'GRN-401',
      grnNumber: 'GRN-2026-401',
      poNumber: 'PO-2026-908',
      asnNumber: 'ASN-8820',
      supplierName: 'Apex Display Components',
      receivedAt: '2026-11-29 14:30',
      receivedQty: 5000,
      discrepancyQty: 0,
      qmsDisposition: 'PASS',
      quarantineReleased: false,
    },
    {
      id: 'GRN-402',
      grnNumber: 'GRN-2026-402',
      poNumber: 'PO-2026-912',
      asnNumber: 'ASN-8829',
      supplierName: 'Pacific Optics Tech',
      receivedAt: '2026-11-30 09:15',
      receivedQty: 3200,
      discrepancyQty: 12,
      qmsDisposition: 'QUARANTINE',
      quarantineReleased: false,
    },
  ];

  public shipments: ShipmentRecord[] = [
    {
      id: 'SHP-801',
      shipmentNumber: 'SHP-2026-801',
      orderNumber: 'SO-1002',
      customerName: 'Aura Distributors Ltd',
      carrierName: 'VRL Express Logistics',
      packagesCount: 120,
      truckBookingApproved: true,
      eWayBillNumber: 'EWB-291829102839',
      podStatus: 'VERIFIED',
    },
  ];

  public telemetry: TelemetryEvent[] = [
    {
      id: 'TEL-01',
      workflowId: 'WF-ORD-1001',
      agentId: 'AGT-18',
      agentName: 'Order Management Agent',
      toolName: 'extract_purchase_order_pdf',
      model: 'gemini-1.5-pro',
      tokensUsed: 1420,
      costInr: 1.12,
      latencyMs: 840,
      groundingScore: 0.99,
      timestamp: '2026-11-30 16:15:22',
    },
    {
      id: 'TEL-02',
      workflowId: 'WF-ORD-1001',
      agentId: 'AGT-09',
      agentName: 'Inventory Management Agent',
      toolName: 'calculate_bom_availability',
      model: 'deterministic_engine',
      tokensUsed: 0,
      costInr: 0,
      latencyMs: 45,
      groundingScore: 1.0,
      timestamp: '2026-11-30 16:15:25',
    },
    {
      id: 'TEL-03',
      workflowId: 'WF-ORD-1001',
      agentId: 'AGT-11',
      agentName: 'Agentic RFQ Management Agent',
      toolName: 'score_supplier_quotes',
      model: 'gemini-1.5-flash',
      tokensUsed: 890,
      costInr: 0.18,
      latencyMs: 620,
      groundingScore: 0.97,
      timestamp: '2026-11-30 16:16:10',
    },
  ];

  // Idempotency cache
  private idempotencyStore = new Map<string, any>();

  // Methods
  public async getOrders(plantId?: string): Promise<OrderRecord[]> {
    if (!plantId) return [...this.orders];
    return this.orders.filter((o) => o.plantId === plantId);
  }

  public async getOrderById(id: string): Promise<OrderRecord | undefined> {
    return this.orders.find((o) => o.id === id);
  }

  public async getInventory(plantId: string, policy = { deductSafetyStock: true, isPreCleanedSource: false }): Promise<InventoryItem[]> {
    return this.rawInventory
      .filter((i) => i.plantId === plantId)
      .map((item) => {
        const net = AvailabilityEngine.calculateCurrentNetAvailable(item.buckets, policy);
        return {
          ...item,
          currentNetAvailable: net,
        };
      });
  }

  public async getShortages(plantId?: string): Promise<ShortageAlert[]> {
    if (!plantId) return [...this.shortageAlerts];
    return this.shortageAlerts.filter((s) => s.plantId === plantId);
  }

  public async getRfqs(): Promise<RfqRecord[]> {
    return [...this.rfqs];
  }

  public async getApprovals(role?: string): Promise<ApprovalRecord[]> {
    if (!role) return [...this.approvals];
    return this.approvals.filter((a) => a.assignedRole === role);
  }

  /**
   * Concurrency-safe decision handler enforcing optimistic locking and state machines
   */
  public async decideApproval(
    approvalId: string,
    decision: 'APPROVE' | 'REJECT' | 'REQUEST_INFO',
    reason: string,
    expectedVersion: number,
    idempotencyKey?: string
  ): Promise<ApprovalRecord> {
    if (idempotencyKey && this.idempotencyStore.has(idempotencyKey)) {
      return this.idempotencyStore.get(idempotencyKey);
    }

    const approval = this.approvals.find((a) => a.id === approvalId);
    if (!approval) {
      throw new Error(`Approval ${approvalId} not found`);
    }

    // Optimistic Concurrency Check
    if (approval.version !== expectedVersion) {
      throw new Error(
        `409 Conflict: Task version mismatch (expected ${expectedVersion}, currently ${approval.version}). Another user or process updated this task.`
      );
    }

    // State transition
    if (decision === 'APPROVE') {
      approval.status = 'APPROVED';
      // Side-effect: If approving order commitment, update the order promised date
      if (approval.type === 'ORDER_COMMITMENT') {
        const order = this.orders.find((o) => o.orderNumber === 'SO-1001');
        if (order) {
          order.promisedDate = '2026-12-24';
          order.status = 'COMMITTED';
          order.feasibility.approvedByCommitmentDesk = true;
          order.version += 1;
        }
      }
    } else if (decision === 'REJECT') {
      approval.status = 'REJECTED';
    } else if (decision === 'REQUEST_INFO') {
      approval.status = 'INFO_REQUESTED';
    }

    approval.reason = reason;
    approval.version += 1;

    if (idempotencyKey) {
      this.idempotencyStore.set(idempotencyKey, { ...approval });
    }

    return { ...approval };
  }

  /**
   * Authoritative QMS Quarantine Release -> Single WMS Ledger Posting
   */
  public async releaseQuarantine(grnId: string): Promise<InboundReceipt> {
    const receipt = this.inboundReceipts.find((r) => r.id === grnId);
    if (!receipt) throw new Error('Receipt not found');
    if (receipt.qmsDisposition !== 'QUARANTINE') {
      throw new Error('Only quarantined stock can be released');
    }

    // 1. QMS authorizes release
    receipt.quarantineReleased = true;
    receipt.qmsDisposition = 'PASS';

    // 2. Single authoritative WMS/ERP inventory ledger update from quality-held to usable
    const item = this.rawInventory.find((i) => i.materialId === 'MAT-BAT-02');
    if (item) {
      item.buckets.qualityHeld = Math.max(0, item.buckets.qualityHeld - receipt.receivedQty);
      item.buckets.grossPhysicalOnHand += receipt.receivedQty;
    }

    return { ...receipt };
  }

  public async getInboundReceipts(): Promise<InboundReceipt[]> {
    return [...this.inboundReceipts];
  }

  public async getShipments(): Promise<ShipmentRecord[]> {
    return [...this.shipments];
  }

  public async getTelemetry(): Promise<TelemetryEvent[]> {
    return [...this.telemetry];
  }
}

export const mockRepository = new MockRepositoryStore();
