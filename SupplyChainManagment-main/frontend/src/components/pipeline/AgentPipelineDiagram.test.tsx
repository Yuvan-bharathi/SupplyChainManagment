import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { AgentPipelineDiagram } from './AgentPipelineDiagram';
import type { AgentPipelineDto, OrderDetailDto } from '@/services/api/types';

const samplePipeline: AgentPipelineDto = {
  plantId: 'P01',
  triggerCount: 162,
  sources: [
    { id: 'email', label: 'Email', count: 720 },
    { id: 'portal', label: 'Portal', count: 112 },
    { id: 'EDI', label: 'EDI / API', count: 96 },
    { id: 'ERP', label: 'ERP', count: 55 },
  ],
  intake: {
    agentId: 'A-INT',
    name: 'Intake Watcher',
    domain: 'intake',
    tasksCount: 162,
    avgLatencyMs: 210,
    isActive: true,
    documentsExtracted: 140,
    messagesIngested: 983,
  },
  orchestrator: {
    agentId: 'A-ORC',
    name: 'Orchestrator',
    domain: 'orchestration',
    tasksCount: 162,
    avgLatencyMs: 185,
    isActive: true,
    workflowsTotal: 162,
    workflowsActive: 14,
  },
  specialists: [
    { agentId: 'A-INV', name: 'Inventory', domain: 'inventory', tasksCount: 410, avgLatencyMs: 65, isActive: true },
    { agentId: 'A-RFQ', name: 'RFQ', domain: 'rfq', tasksCount: 188, avgLatencyMs: 620, isActive: true },
    { agentId: 'A-SUP', name: 'Supplier', domain: 'supplier', tasksCount: 240, avgLatencyMs: 310, isActive: true },
    { agentId: 'A-LOG', name: 'Logistics', domain: 'logistics', tasksCount: 95, avgLatencyMs: 490, isActive: true },
    { agentId: 'A-ORD', name: 'Order & Context', domain: 'order', tasksCount: 324, avgLatencyMs: 280, isActive: true },
  ],
  policyCheck: {
    activeRulesCount: 12,
    financeChecksCount: 162,
    passedCount: 148,
  },
  actions: {
    reserveStockCount: 340,
    purchaseOrdersCount: 120,
    shipmentsCount: 84,
    approvalsTotalCount: 245,
    approvalsPendingCount: 18,
    confirmationsSentCount: 412,
  },
  auditOutcomes: {
    eventsLoggedCount: 1840,
    groundingTotalCount: 1250,
    groundingPassedPct: 99.2,
  },
};

const sampleOrderTrace: OrderDetailDto = {
  id: 'SO-000001',
  orderNumber: 'SO-000001',
  customerPoNo: 'CUST-PO-9012',
  customerName: 'Apex Mobility Pvt Ltd',
  customerId: 'CUS-001',
  plantId: 'P01',
  shipTo: 'Chennai Hub',
  requestedDate: '2026-12-08',
  promisedDate: '2026-12-08',
  feasibilityStatus: 'feasible',
  status: 'validating',
  totalAmount: 1450000,
  totalUnits: 1200,
  lineCount: 1,
  financeStatus: 'PASS',
  shortageCount: 0,
  createdAt: '2026-11-28T09:00:00Z',
  updatedAt: '2026-11-28T11:30:00Z',
  version: 1,
  priority: 'HIGH',
  currency: 'INR',
  paymentTerms: 'NET 30',
  customer: null,
  items: [],
  financeGate: {
    checkId: 'FC-001',
    status: 'PASS',
    creditOk: true,
    marginOk: true,
    advanceRequired: false,
    marginPct: 18.5,
    requests: [],
  },
  inventoryGate: {
    status: 'PASS',
    bomExplosionComplete: true,
    hasShortage: false,
    shortageItemsCount: 0,
    shortages: [],
  },
  feasibilityPlans: [],
  promiseChecks: [],
  fulfilmentSchedules: [],
  statusHistory: [],
  orderChanges: [],
  inboundMessages: [
    {
      messageId: 'IN-1',
      channel: 'EDI',
      receivedAt: '2026-11-28T09:00:00Z',
      sender: 'edi@apex.example',
    },
  ],
  outboundMessages: [
    {
      messageId: 'OUT-1',
      channel: 'email',
      messageType: 'order_confirmation',
      sentAt: '2026-11-28T11:30:00Z',
      subject: 'Order Promise SO-000001',
      approvedBy: 'USR-003',
    },
  ],
  stockReservations: [
    {
      reservationId: 'RES-1',
      stockId: 'STK-0001',
      quantity: 1200,
      reservationType: 'hard_hold',
      expiresAt: '2026-12-05T00:00:00Z',
    },
  ],
  workflows: [
    {
      workflowId: 'WF-000001',
      status: 'in_progress',
      startedAt: '2026-11-28T09:01:00Z',
      sharedContext: {},
      tasks: [
        {
          taskId: 'T-1',
          agentId: 'A-INT',
          agentName: 'Intake Watcher',
          status: 'completed',
          confidence: 0.99,
          reasoningSummary: 'Parsed EDI 850 payload',
          groundingPassed: true,
          createdAt: '2026-11-28T09:01:00Z',
        },
        {
          taskId: 'T-2',
          agentId: 'A-ORC',
          agentName: 'Orchestrator',
          status: 'completed',
          confidence: 0.98,
          reasoningSummary: 'Coordinated specialist checks',
          groundingPassed: true,
          createdAt: '2026-11-28T09:02:00Z',
        },
      ],
      events: [
        {
          eventId: 'EV-1',
          eventType: 'workflow_started',
          payload: {},
          timestamp: '2026-11-28T09:01:00Z',
        },
      ],
      exceptions: [],
    },
  ],
  approvals: [
    {
      approvalId: 'APR-1',
      subjectType: 'commitment',
      amount: 1450000,
      approvalLevel: 'L1',
      status: 'approved',
      decisionReason: 'Cleared within capacity',
      requestedAt: '2026-11-28T10:00:00Z',
      responseAt: '2026-11-28T10:15:00Z',
      dueAt: '2026-11-29T10:00:00Z',
      version: 1,
    },
  ],
  shipments: [],
  productionWorkOrders: [],
};

describe('AgentPipelineDiagram', () => {
  it('renders global control tower pipeline with all sources, specialists and Decision Baseline v1.2.1 gates', () => {
    const html = renderToStaticMarkup(<AgentPipelineDiagram pipeline={samplePipeline} />);

    expect(html).toContain('Agentic Orchestration Pipeline');
    expect(html).toContain('Plant P01');
    expect(html).toContain('Email');
    expect(html).toContain('Portal');
    expect(html).toContain('EDI / API');
    expect(html).toContain('ERP');
    expect(html).toContain('Inventory');
    expect(html).toContain('RFQ');
    expect(html).toContain('Supplier');
    expect(html).toContain('Logistics');
    expect(html).toContain('Context');
    expect(html).toContain('Buyer L1 required');
    expect(html).toContain('Mandatory DoA gate (245)');
    expect(html).toContain('After approval • 412');
    expect(html).toContain('99.2% grounded');
    expect(html).toContain('Outcomes and replies feed the next order');
    expect(html).not.toContain('Automatic, within limit');
    expect(html).not.toContain('Exceptions only');
  });

  it('renders order trace mode with channel highlight and per-order execution metrics', () => {
    const html = renderToStaticMarkup(<AgentPipelineDiagram orderTrace={sampleOrderTrace} />);

    expect(html).toContain('Trace: SO-000001');
    expect(html).toContain('bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]');
    expect(html).toContain('1 holds linked');
    expect(html).toContain('Mandatory DoA gate (1)');
    expect(html).toContain('After approval • 1');
    expect(html).toContain('1 events');
  });
});
