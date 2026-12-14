export type AgentStatus =
  | 'Not Started'
  | 'Queued'
  | 'Running'
  | 'Completed'
  | 'Needs Review'
  | 'Failed'
  | 'Waiting for Approval';

export interface SalesCustomer {
  id: string;
  name: string;
  industry: string;
  contactPerson: string;
  email: string;
  phone: string;
  gstin: string;
  paymentTerms: string;
  deliveryLocation: string;
  status: 'Active' | 'On Hold';
  shipToAddresses: string[];
  documents: { name: string; type: string; updatedAt: string }[];
}

export interface IncomingPo {
  id: string;
  receivedDate: string;
  sender: string;
  customerName: string;
  poNumber: string;
  attachment: string;
  source: 'Email' | 'Portal' | 'Upload';
  extractionStatus: 'Extracted' | 'Needs Review' | 'Pending' | 'Failed';
  confidence: number;
  reviewStatus: 'Pending Review' | 'Verified' | 'Duplicate' | 'Rejected' | 'Order Created';
  plant: string;
  material: string;
  quantity: number;
  uom: string;
  requestedDate: string;
  shipTo: string;
  missingFields: string[];
  warnings: string[];
  humanVerified: boolean;
}

export interface SalesOrder {
  id: string;
  poNumber: string;
  customerId: string;
  customerName: string;
  material: string;
  plant: 'P01' | 'P02';
  quantity: number;
  uom: string;
  requestedDate: string;
  proposedDate: string | null;
  approvedDate: string | null;
  status:
    | 'Draft'
    | 'Pending Validation'
    | 'Pending Feasibility'
    | 'Awaiting Plant Head Approval'
    | 'Confirmed'
    | 'At Risk'
    | 'Overdue';
  riskLevel: 'Low' | 'Medium' | 'High' | 'Critical';
  confidence: number;
  currency: string;
  priceRef: string;
  paymentTerms: string;
  shipTo: string;
}

export interface ValidationCheck {
  id: string;
  name: string;
  result: 'Passed' | 'Failed' | 'Warning';
  field: string;
  explanation: string;
  source: string;
  recommendedAction: string;
}

export interface CommunicationDraft {
  id: string;
  orderId: string;
  customerName: string;
  type:
    | 'Order Acknowledgement'
    | 'Request for Missing Information'
    | 'Delivery Promise'
    | 'Delay Alert'
    | 'Order Change Confirmation';
  recipient: string;
  subject: string;
  body: string;
  draftStatus: 'Draft' | 'Ready to Send' | 'Sent';
  approvalStatus: 'Approved' | 'Pending Plant Head' | 'Not Required';
  approvalRef: string | null;
  lastUpdated: string;
}

export const INITIAL_CUSTOMERS: SalesCustomer[] = [
  {
    id: 'CUST-1001',
    name: 'Apex Precision Motors Ltd',
    industry: 'Automotive OEM',
    contactPerson: 'Rajesh Nair',
    email: 'procurement@apexmotors.in',
    phone: '+91 44 2815 4400',
    gstin: '33AABCA1234F1Z5',
    paymentTerms: 'Net 45',
    deliveryLocation: 'Chennai, TN',
    status: 'Active',
    shipToAddresses: ['Plot 14, SIPCOT Industrial Park, Sriperumbudur, TN 602105'],
    documents: [{ name: 'MSA_Apex_2026.pdf', type: 'Contract', updatedAt: '2026-09-12' }],
  },
  {
    id: 'CUST-1002',
    name: 'Orion Heavy Engineering',
    industry: 'Industrial Equipment',
    contactPerson: 'Meera Deshmukh',
    email: 'orders@orionheavy.co.in',
    phone: '+91 20 6621 8900',
    gstin: '27AABCO5678K1Z2',
    paymentTerms: 'Net 30',
    deliveryLocation: 'Pune, MH',
    status: 'Active',
    shipToAddresses: ['Gate 3, Chakan MIDC Phase II, Pune, MH 410501'],
    documents: [{ name: 'GST_Certificate_Orion.pdf', type: 'Compliance', updatedAt: '2026-10-03' }],
  },
  {
    id: 'CUST-1003',
    name: 'Vanguard Aerospace Systems',
    industry: 'Aerospace & Defense',
    contactPerson: 'Vikramjit Singh',
    email: 'supply@vanguardaero.in',
    phone: '+91 80 4092 1120',
    gstin: '29AABCV9012M1Z8',
    paymentTerms: 'Net 60',
    deliveryLocation: 'Bengaluru, KA',
    status: 'Active',
    shipToAddresses: ['Aerospace SEZ, Devanahalli, Bengaluru, KA 562110'],
    documents: [{ name: 'Quality_Spec_AS9100.pdf', type: 'Quality', updatedAt: '2026-11-18' }],
  },
];

export const INITIAL_POS: IncomingPo[] = [
  {
    id: 'PO-IN-901',
    receivedDate: '2026-12-09 09:14',
    sender: 'procurement@apexmotors.in',
    customerName: 'Apex Precision Motors Ltd',
    poNumber: 'APX/PO/2026/8841',
    attachment: 'APX_PO_8841.pdf',
    source: 'Email',
    extractionStatus: 'Extracted',
    confidence: 0.94,
    reviewStatus: 'Pending Review',
    plant: 'P01',
    material: 'Back-Case Panel Assembly (SKU-BCP-400)',
    quantity: 5000,
    uom: 'PCS',
    requestedDate: '2026-12-22',
    shipTo: 'Plot 14, SIPCOT Industrial Park, Sriperumbudur, TN',
    missingFields: [],
    warnings: [],
    humanVerified: false,
  },
  {
    id: 'PO-IN-902',
    receivedDate: '2026-12-09 10:02',
    sender: 'orders@orionheavy.co.in',
    customerName: 'Orion Heavy Engineering',
    poNumber: 'ORN/2026/4419',
    attachment: 'ORN_4419_scan.pdf',
    source: 'Email',
    extractionStatus: 'Needs Review',
    confidence: 0.68,
    reviewStatus: 'Pending Review',
    plant: 'P02',
    material: 'Hydraulic Manifold Block (SKU-HMB-120)',
    quantity: 450,
    uom: 'PCS',
    requestedDate: '2026-12-18',
    shipTo: 'Gate 3, Chakan MIDC Phase II, Pune, MH',
    missingFields: ['Payment Terms'],
    warnings: ['Requested date is within 9 days (tight lead time)'],
    humanVerified: false,
  },
];

export const INITIAL_ORDERS: SalesOrder[] = [
  {
    id: 'SO-2026-0511',
    poNumber: 'APX/PO/2026/8810',
    customerId: 'CUST-1001',
    customerName: 'Apex Precision Motors Ltd',
    material: 'Back-Case Panel Assembly (SKU-BCP-400)',
    plant: 'P01',
    quantity: 3200,
    uom: 'PCS',
    requestedDate: '2026-12-20',
    proposedDate: '2026-12-20',
    approvedDate: '2026-12-20',
    status: 'Confirmed',
    riskLevel: 'Low',
    confidence: 0.95,
    currency: 'INR',
    priceRef: 'RATE-APX-2026',
    paymentTerms: 'Net 45',
    shipTo: 'Plot 14, SIPCOT Industrial Park, Sriperumbudur, TN',
  },
  {
    id: 'SO-2026-0512',
    poNumber: 'ORN/2026/4402',
    customerId: 'CUST-1002',
    customerName: 'Orion Heavy Engineering',
    material: 'Hydraulic Manifold Block (SKU-HMB-120)',
    plant: 'P02',
    quantity: 600,
    uom: 'PCS',
    requestedDate: '2026-12-16',
    proposedDate: '2026-12-21',
    approvedDate: null,
    status: 'Awaiting Plant Head Approval',
    riskLevel: 'High',
    confidence: 0.78,
    currency: 'INR',
    priceRef: 'RATE-ORN-2026',
    paymentTerms: 'Net 30',
    shipTo: 'Gate 3, Chakan MIDC Phase II, Pune, MH',
  },
  {
    id: 'SO-2026-0513',
    poNumber: 'VAN/2026/1190',
    customerId: 'CUST-1003',
    customerName: 'Vanguard Aerospace Systems',
    material: 'Titanium Mounting Bracket (SKU-TMB-90)',
    plant: 'P01',
    quantity: 120,
    uom: 'PCS',
    requestedDate: '2026-12-28',
    proposedDate: null,
    approvedDate: null,
    status: 'Pending Feasibility',
    riskLevel: 'Medium',
    confidence: 0.84,
    currency: 'INR',
    priceRef: 'RATE-VAN-2026',
    paymentTerms: 'Net 60',
    shipTo: 'Aerospace SEZ, Devanahalli, Bengaluru, KA',
  },
];

export const INITIAL_VALIDATIONS: ValidationCheck[] = [
  {
    id: 'VAL-1',
    name: 'Customer Validation',
    result: 'Passed',
    field: 'customerName',
    explanation: 'Matched active customer CUST-1001 (Apex Precision Motors Ltd).',
    source: 'Customer Master',
    recommendedAction: 'None',
  },
  {
    id: 'VAL-2',
    name: 'Duplicate PO Validation',
    result: 'Passed',
    field: 'poNumber',
    explanation: 'No existing sales order with PO APX/PO/2026/8841.',
    source: 'Order Book',
    recommendedAction: 'None',
  },
  {
    id: 'VAL-3',
    name: 'Product / Material Validation',
    result: 'Passed',
    field: 'material',
    explanation: 'SKU-BCP-400 is active with approved BOM-BCP-400.',
    source: 'Material Master',
    recommendedAction: 'None',
  },
  {
    id: 'VAL-4',
    name: 'Quantity and UOM Validation',
    result: 'Passed',
    field: 'quantity',
    explanation: '5,000 PCS meets MOQ (500 PCS).',
    source: 'Sales Rules',
    recommendedAction: 'None',
  },
  {
    id: 'VAL-5',
    name: 'Manufacturing Plant Validation',
    result: 'Passed',
    field: 'plant',
    explanation: 'Plant P01 (Chennai) is qualified for SKU-BCP-400.',
    source: 'Plant Routing',
    recommendedAction: 'None',
  },
  {
    id: 'VAL-6',
    name: 'Ship-to Address Validation',
    result: 'Passed',
    field: 'shipTo',
    explanation: 'Matches registered SIPCOT Sriperumbudur address.',
    source: 'Customer Master',
    recommendedAction: 'None',
  },
  {
    id: 'VAL-7',
    name: 'Requested Delivery Date Validation',
    result: 'Warning',
    field: 'requestedDate',
    explanation: 'Requested date 2026-12-22 is 13 days out; requires feasibility confirmation.',
    source: 'Lead Time Policy',
    recommendedAction: 'Submit for Feasibility',
  },
  {
    id: 'VAL-8',
    name: 'Commercial Validation',
    result: 'Passed',
    field: 'paymentTerms',
    explanation: 'Net 45 aligns with MSA_Apex_2026.pdf.',
    source: 'Commercial Terms',
    recommendedAction: 'None',
  },
];

export const INITIAL_COMMUNICATIONS: CommunicationDraft[] = [
  {
    id: 'DR-501',
    orderId: 'SO-2026-0511',
    customerName: 'Apex Precision Motors Ltd',
    type: 'Delivery Promise',
    recipient: 'procurement@apexmotors.in',
    subject: 'Delivery Confirmation for PO APX/PO/2026/8810 (SO-2026-0511)',
    body: 'Dear Rajesh,\n\nWe are pleased to confirm your order SO-2026-0511 (PO APX/PO/2026/8810) for 3,200 PCS of Back-Case Panel Assembly.\n\nApproved Delivery Date: 2026-12-20.\n\nRegards,\nManufacturing 360 Sales Team',
    draftStatus: 'Ready to Send',
    approvalStatus: 'Approved',
    approvalRef: 'APR-PH-9012',
    lastUpdated: '2026-12-09 11:20',
  },
  {
    id: 'DR-502',
    orderId: 'SO-2026-0512',
    customerName: 'Orion Heavy Engineering',
    type: 'Delivery Promise',
    recipient: 'orders@orionheavy.co.in',
    subject: 'Proposed Delivery Update for PO ORN/2026/4402 (SO-2026-0512)',
    body: 'Dear Meera,\n\nYour order SO-2026-0512 is currently awaiting Plant Head approval for the proposed delivery date of 2026-12-21.\n\nRegards,\nManufacturing 360 Sales Team',
    draftStatus: 'Draft',
    approvalStatus: 'Pending Plant Head',
    approvalRef: null,
    lastUpdated: '2026-12-09 12:05',
  },
];

import { apiClient } from '@/services/api/client';

export async function fetchSalesCustomersFromApi() {
  return apiClient.get<{ items: unknown[]; source: string }>('/api/v1/sales/customers');
}

export async function fetchSalesPoInboxFromApi() {
  return apiClient.get<{ items: unknown[]; source: string }>('/api/v1/sales/po-inbox');
}

export async function fetchSalesFeasibilityFromApi() {
  return apiClient.get<{ items: unknown[]; source: string }>('/api/v1/sales/feasibility');
}

export async function fetchSalesCommunicationsFromApi() {
  return apiClient.get<{ items: unknown[]; source: string }>('/api/v1/sales/communications');
}
