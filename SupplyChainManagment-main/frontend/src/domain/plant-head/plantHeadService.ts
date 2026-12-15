import { apiClient } from '@/services/api/client';

export interface ApprovalProposal {
  proposalId: string;
  orderId: string;
  customer: string;
  product: string;
  plant: 'P01' | 'P02';
  quantity: number;
  uom: string;
  requestedDate: string;
  proposedDate: string;
  varianceDays: number;
  feasibilityStatus: 'Feasible' | 'Feasible with Delay' | 'At Risk';
  riskLevel: 'Low' | 'Medium' | 'High' | 'Critical';
  confidence: number;
  submittedAt: string;
  validationPassed: boolean;
  decision: 'Pending' | 'Approved' | 'Rejected';
  approvedDate?: string;
  decidedBy?: string;
  decidedAt?: string;
  comments?: string;
}

export const INITIAL_PROPOSALS: ApprovalProposal[] = [
  {
    proposalId: 'PROP-2026-091',
    orderId: 'SO-2026-0512',
    customer: 'Orion Heavy Engineering',
    product: 'Hydraulic Manifold Block (SKU-HMB-120)',
    plant: 'P02',
    quantity: 600,
    uom: 'PCS',
    requestedDate: '2026-12-16',
    proposedDate: '2026-12-21',
    varianceDays: 5,
    feasibilityStatus: 'Feasible with Delay',
    riskLevel: 'High',
    confidence: 0.78,
    submittedAt: '2026-12-09 14:10',
    validationPassed: true,
    decision: 'Pending',
  },
  {
    proposalId: 'PROP-2026-092',
    orderId: 'SO-2026-0513',
    customer: 'Vanguard Aerospace Systems',
    product: 'Titanium Mounting Bracket (SKU-TMB-90)',
    plant: 'P01',
    quantity: 120,
    uom: 'PCS',
    requestedDate: '2026-12-28',
    proposedDate: '2026-12-28',
    varianceDays: 0,
    feasibilityStatus: 'Feasible',
    riskLevel: 'Low',
    confidence: 0.94,
    submittedAt: '2026-12-09 15:05',
    validationPassed: true,
    decision: 'Pending',
  },
];

export interface RiskItem {
  id: string;
  orderId: string;
  customer: string;
  plant: 'P01' | 'P02';
  category:
    | 'Promise Breach'
    | 'Supplier ETA Slippage'
    | 'Stuck Agent Runs'
    | 'Material Shortages'
    | 'Supplier Degradation'
    | 'Production Delays'
    | 'Transportation Delays';
  severity: 'Critical' | 'High' | 'Medium' | 'Low';
  description: string;
  impact: string;
  detectedAt: string;
  status: 'Active' | 'Awaiting Review' | 'Resolved';
  agent: string;
}

export const INITIAL_RISKS: RiskItem[] = [
  {
    id: 'RSK-401',
    orderId: 'SO-2026-0512',
    customer: 'Orion Heavy Engineering',
    plant: 'P02',
    category: 'Material Shortages',
    severity: 'High',
    description: 'Alloy Steel Bar short by 120 KG',
    impact: '+5 days delivery variance',
    detectedAt: '2026-12-09 13:45',
    status: 'Active',
    agent: 'Risk Agent',
  },
  {
    id: 'RSK-402',
    orderId: 'SO-2026-0508',
    customer: 'Apex Precision Motors Ltd',
    plant: 'P01',
    category: 'Supplier ETA Slippage',
    severity: 'Critical',
    description: 'Fastener batch ETA slipped by 3 days',
    impact: 'Potential promise breach on SO-2026-0508',
    detectedAt: '2026-12-09 11:20',
    status: 'Awaiting Review',
    agent: 'Suppliers Agent',
  },
];

export const INITIAL_HISTORY: ApprovalProposal[] = [
  {
    proposalId: 'PROP-2026-088',
    orderId: 'SO-2026-0511',
    customer: 'Apex Precision Motors Ltd',
    product: 'Back-Case Panel Assembly (SKU-BCP-400)',
    plant: 'P01',
    quantity: 3200,
    uom: 'PCS',
    requestedDate: '2026-12-20',
    proposedDate: '2026-12-20',
    varianceDays: 0,
    feasibilityStatus: 'Feasible',
    riskLevel: 'Low',
    confidence: 0.95,
    submittedAt: '2026-12-09 10:00',
    validationPassed: true,
    decision: 'Approved',
    approvedDate: '2026-12-20',
    decidedBy: 'Marcus Vance (Plant Head)',
    decidedAt: '2026-12-09 11:15',
    comments: 'Approved on schedule.',
  },
];

export interface PlantHeadQueueItem {
  approvalId: string;
  proposalId: string;
  orderId: string;
  customerPo: string;
  customer: string;
  product: string;
  plant: 'P01' | 'P02';
  qty: number;
  uom: string;
  requestedDate: string;
  proposedDate: string;
  approvedDate: string | null;
  risk: 'Low' | 'Medium' | 'High' | 'Critical';
  urgency: 'Urgent' | 'Standard';
  approvalType: string;
  submittedOn: string;
  deadline: string;
  status: 'Pending' | 'Under Review' | 'Approved' | 'Rejected';
  orderStatus?: string;
  comments?: string;
}

export async function fetchApprovalQueue(): Promise<PlantHeadQueueItem[]> {
  const res = await apiClient.get<{ items?: PlantHeadQueueItem[] }>('/plant-head/approvals');
  return res.items ?? [];
}

export async function submitApprovalDecision(
  approvalId: string,
  decision: 'approved' | 'rejected',
  comments = '',
  approvedDate?: string,
): Promise<{
  ok: boolean;
  approvalStatus: 'Approved' | 'Rejected';
  orderId: string;
  orderStatus: 'CONFIRMED' | 'ON_HOLD';
  salesOrderNumber?: string | null;
  source: string;
}> {
  return apiClient.post(`/plant-head/approvals/${encodeURIComponent(approvalId)}/decision`, {
    decision,
    comments,
    approvedDate,
  });
}

export async function fetchPlantHeadDashboard(plant: 'ALL' | 'P01' | 'P02' = 'ALL'): Promise<{
  kpis: {
    totalActiveOrders: number;
    pendingApprovals: number;
    criticalApprovals: number;
    ordersAtRisk: number;
    confirmedOrders: number;
    onHoldOrders: number;
    materialShortages: number;
  };
  recentApprovals: PlantHeadQueueItem[];
  source: string;
}> {
  return apiClient.get(`/plant-head/dashboard?plant=${encodeURIComponent(plant)}`);
}

export async function fetchOverviewCounts<T extends Record<string, number>>(
  domain: 'suppliers' | 'logistics' | 'inventory' | 'warehouse',
): Promise<{ readOnly: boolean; counts: T; source: string }> {
  return apiClient.get(`/plant-head/overviews/${domain}`);
}
