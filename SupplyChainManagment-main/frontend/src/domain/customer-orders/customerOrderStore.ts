export type OrderStatus =
  | 'Draft'
  | 'New'
  | 'Validation Pending'
  | 'Feasibility Pending'
  | 'Feasibility Completed'
  | 'Awaiting Customer Confirmation'
  | 'Confirmed'
  | 'In Production'
  | 'Quality Inspection'
  | 'Ready for Dispatch'
  | 'Dispatched'
  | 'Delivered'
  | 'On Hold'
  | 'Cancelled';

export type RiskLevel = 'Low' | 'Medium' | 'High' | 'Critical';

export type FeasibilityResultType =
  | 'Feasible'
  | 'Feasible with Risk'
  | 'Not Feasible'
  | 'Assessment Pending';

export interface CustomerRecord {
  id: string;
  name: string;
  contact: string;
  email: string;
  phone: string;
  billingAddress: string;
  shipToAddress: string;
  paymentTerms: string;
}

export interface ProductRecord {
  code: string;
  name: string;
  configuration: string;
  revision: string;
  unit: string;
  unitPrice: number;
  physicalStock: number;
  reservedStock: number;
  qualityBlockedStock: number;
  bom: Array<{ materialCode: string; qtyPerUnit: number }>;
}

export interface RawMaterialRecord {
  code: string;
  name: string;
  unit: string;
  physicalStock: number;
  reservedStock: number;
  qualityBlockedStock: number;
  poNumber?: string;
  supplierId?: string;
  expectedDeliveryDate?: string;
  supplierStatus?: 'Confirmed' | 'In Transit' | 'Delayed' | 'Pending';
  delayRisk?: RiskLevel;
}

export interface SupplierRecord {
  id: string;
  name: string;
  city: string;
  onTimeRate: string;
}

export interface OrderLineItem {
  id: string;
  productCode: string;
  productName: string;
  configuration: string;
  quantity: number;
  unit: string;
  unitPrice: number;
  totalValue: number;
  requestedDate: string;
}

export interface ScheduleActivity {
  activity: string;
  startDate: string;
  endDate: string;
  durationDays: number;
}

export interface CustomerOrder {
  id: string;
  poNumber: string;
  customerId: string;
  customerName: string;
  customerContact: string;
  productCode: string;
  productName: string;
  configuration: string;
  plant: string;
  orderQuantity: number;
  confirmedQuantity: number;
  unit: string;
  unitPrice: number;
  totalValue: number;
  currency: string;
  paymentTerms: string;
  requestedDeliveryDate: string;
  proposedDeliveryDate: string;
  committedDeliveryDate: string;
  estimatedDeliveryDate: string;
  createdDate: string;
  priority: 'Standard' | 'High' | 'Urgent';
  status: OrderStatus;
  riskLevel: RiskLevel;
  feasibilityResult: FeasibilityResultType;
  feasibilitySummary: string;
  productionProgress: number;
  workOrderNumber?: string;
  productionLine?: string;
  shipmentRef?: string;
  transporter?: string;
  approvedBy?: string;
  approvedAt?: string;
  approvalNotes?: string;
  lines?: OrderLineItem[];
  documents?: Array<{ name: string; size: string; type: string; status: string }>;
}

export const PLANTS = ['Chennai (P01)', 'Pune (P02)', 'Bengaluru (P03)'];

export const CUSTOMERS: CustomerRecord[] = [
  {
    id: 'CUST-101',
    name: 'Apex Mobility Systems',
    contact: 'Rajesh Nair',
    email: 'rajesh.nair@apexmobility.com',
    phone: '+91 98401 22310',
    billingAddress: 'Plot 14, Guindy Industrial Estate, Chennai 600032',
    shipToAddress: 'Gate 3, Sriperumbudur Assembly Hub, TN 602105',
    paymentTerms: 'Net 30',
  },
  {
    id: 'CUST-102',
    name: 'Vanguard Auto Electronics',
    contact: 'Priya Menon',
    email: 'p.menon@vanguardauto.in',
    phone: '+91 98220 44192',
    billingAddress: 'Chakan MIDC Phase II, Pune 410501',
    shipToAddress: 'Dock B, Chakan Logistics Park, Pune 410501',
    paymentTerms: 'Net 45',
  },
  {
    id: 'CUST-103',
    name: 'Helios Medical Devices',
    contact: 'Arjun Kulkarni',
    email: 'arjun.k@heliosmed.com',
    phone: '+91 99001 77832',
    billingAddress: 'Electronic City Phase 1, Bengaluru 560100',
    shipToAddress: 'MedTech Cleanroom Bay 2, Bengaluru 560100',
    paymentTerms: 'Net 30',
  },
  {
    id: 'CUST-104',
    name: 'Orion Industrial Controls',
    contact: 'Sneha Deshmukh',
    email: 'sneha@orioncontrols.co.in',
    phone: '+91 98112 65090',
    billingAddress: 'Peenya Industrial Area, Bengaluru 560058',
    shipToAddress: 'Peenya Plant 4, Bengaluru 560058',
    paymentTerms: 'Net 60',
  },
  {
    id: 'CUST-105',
    name: 'Zenith Consumer Tech',
    contact: 'Vikram Sharma',
    email: 'v.sharma@zenithtech.io',
    phone: '+91 98765 11209',
    billingAddress: 'Oragadam Industrial Corridor, Chennai 602105',
    shipToAddress: 'Oragadam Distribution Center, TN 602105',
    paymentTerms: 'Net 30',
  },
];

export const PRODUCTS: ProductRecord[] = [
  {
    code: 'PRD-OLED-700',
    name: 'Smart HMI Display Unit 7"',
    configuration: 'IP65 / Anti-Glare',
    revision: 'Rev C',
    unit: 'EA',
    unitPrice: 145,
    physicalStock: 2000,
    reservedStock: 300,
    qualityBlockedStock: 200,
    bom: [
      { materialCode: 'RM-OLED-01', qtyPerUnit: 1 },
      { materialCode: 'RM-PCB-02', qtyPerUnit: 1 },
      { materialCode: 'RM-HSG-06', qtyPerUnit: 1 },
    ],
  },
  {
    code: 'PRD-ECU-450',
    name: 'EV Battery Management Controller',
    configuration: '48V-96V Dual CAN',
    revision: 'Rev B',
    unit: 'EA',
    unitPrice: 280,
    physicalStock: 6200,
    reservedStock: 400,
    qualityBlockedStock: 100,
    bom: [
      { materialCode: 'RM-PCB-02', qtyPerUnit: 1 },
      { materialCode: 'RM-BAT-03', qtyPerUnit: 2 },
      { materialCode: 'RM-CON-05', qtyPerUnit: 4 },
    ],
  },
  {
    code: 'PRD-CAM-210',
    name: 'ADAS Vision Sensor Module',
    configuration: '120-deg HDR',
    revision: 'Rev D',
    unit: 'EA',
    unitPrice: 195,
    physicalStock: 400,
    reservedStock: 150,
    qualityBlockedStock: 50,
    bom: [
      { materialCode: 'RM-CAM-04', qtyPerUnit: 1 },
      { materialCode: 'RM-PCB-02', qtyPerUnit: 1 },
      { materialCode: 'RM-CON-05', qtyPerUnit: 2 },
    ],
  },
  {
    code: 'PRD-PWR-900',
    name: 'Industrial Power Pack 24V',
    configuration: 'DIN-Rail 10A',
    revision: 'Rev A',
    unit: 'EA',
    unitPrice: 120,
    physicalStock: 900,
    reservedStock: 100,
    qualityBlockedStock: 0,
    bom: [
      { materialCode: 'RM-BAT-03', qtyPerUnit: 1 },
      { materialCode: 'RM-HSG-06', qtyPerUnit: 1 },
      { materialCode: 'RM-THM-07', qtyPerUnit: 2 },
    ],
  },
  {
    code: 'PRD-IOT-330',
    name: 'Telematics Gateway Pro',
    configuration: '5G + BLE',
    revision: 'Rev B',
    unit: 'EA',
    unitPrice: 210,
    physicalStock: 350,
    reservedStock: 100,
    qualityBlockedStock: 25,
    bom: [
      { materialCode: 'RM-PCB-02', qtyPerUnit: 1 },
      { materialCode: 'RM-CON-05', qtyPerUnit: 3 },
      { materialCode: 'RM-HSG-06', qtyPerUnit: 1 },
    ],
  },
  {
    code: 'PRD-MED-110',
    name: 'Patient Monitor Display Assembly',
    configuration: 'Medical Grade 10"',
    revision: 'Rev E',
    unit: 'EA',
    unitPrice: 410,
    physicalStock: 180,
    reservedStock: 40,
    qualityBlockedStock: 20,
    bom: [
      { materialCode: 'RM-OLED-01', qtyPerUnit: 1 },
      { materialCode: 'RM-DRV-08', qtyPerUnit: 1 },
      { materialCode: 'RM-HSG-06', qtyPerUnit: 1 },
    ],
  },
  {
    code: 'PRD-SNS-520',
    name: 'Ultrasonic Flow Sensor',
    configuration: 'SS316L Flange',
    revision: 'Rev A',
    unit: 'EA',
    unitPrice: 165,
    physicalStock: 1200,
    reservedStock: 200,
    qualityBlockedStock: 50,
    bom: [
      { materialCode: 'RM-PCB-02', qtyPerUnit: 1 },
      { materialCode: 'RM-CON-05', qtyPerUnit: 2 },
    ],
  },
  {
    code: 'PRD-DRV-800',
    name: 'Servo Drive Controller 5kW',
    configuration: 'EtherCAT 3-Phase',
    revision: 'Rev C',
    unit: 'EA',
    unitPrice: 540,
    physicalStock: 150,
    reservedStock: 50,
    qualityBlockedStock: 10,
    bom: [
      { materialCode: 'RM-PCB-02', qtyPerUnit: 2 },
      { materialCode: 'RM-DRV-08', qtyPerUnit: 1 },
      { materialCode: 'RM-THM-07', qtyPerUnit: 4 },
    ],
  },
];

export const SUPPLIERS: SupplierRecord[] = [
  { id: 'SUP-01', name: 'OptoTech Displays Ltd', city: 'Chennai', onTimeRate: '96.2%' },
  { id: 'SUP-02', name: 'NexGen Circuits Pvt Ltd', city: 'Bengaluru', onTimeRate: '93.8%' },
  { id: 'SUP-03', name: 'VoltCore Energy Systems', city: 'Pune', onTimeRate: '88.5%' },
  { id: 'SUP-04', name: 'Lumina Optics India', city: 'Hyderabad', onTimeRate: '91.0%' },
  { id: 'SUP-05', name: 'Precision Enclosures Co', city: 'Coimbatore', onTimeRate: '97.4%' },
];

export const RAW_MATERIALS: RawMaterialRecord[] = [
  {
    code: 'RM-OLED-01',
    name: 'OLED Display Module',
    unit: 'EA',
    physicalStock: 3200,
    reservedStock: 600,
    qualityBlockedStock: 150,
    poNumber: 'PO-SUP-8801',
    supplierId: 'SUP-01',
    expectedDeliveryDate: '2026-12-14',
    supplierStatus: 'In Transit',
    delayRisk: 'Low',
  },
  {
    code: 'RM-PCB-02',
    name: 'PCB Assembly',
    unit: 'EA',
    physicalStock: 5400,
    reservedStock: 900,
    qualityBlockedStock: 200,
    poNumber: 'PO-SUP-8802',
    supplierId: 'SUP-02',
    expectedDeliveryDate: '2026-12-15',
    supplierStatus: 'Confirmed',
    delayRisk: 'Low',
  },
  {
    code: 'RM-BAT-03',
    name: 'Battery Cell',
    unit: 'EA',
    physicalStock: 1800,
    reservedStock: 500,
    qualityBlockedStock: 100,
    poNumber: 'PO-SUP-8803',
    supplierId: 'SUP-03',
    expectedDeliveryDate: '2026-12-19',
    supplierStatus: 'Delayed',
    delayRisk: 'High',
  },
  {
    code: 'RM-CAM-04',
    name: 'Camera Module',
    unit: 'EA',
    physicalStock: 950,
    reservedStock: 200,
    qualityBlockedStock: 50,
    poNumber: 'PO-SUP-8804',
    supplierId: 'SUP-04',
    expectedDeliveryDate: '2026-12-16',
    supplierStatus: 'In Transit',
    delayRisk: 'Medium',
  },
  {
    code: 'RM-CON-05',
    name: 'Connectors',
    unit: 'EA',
    physicalStock: 14000,
    reservedStock: 2000,
    qualityBlockedStock: 0,
    poNumber: 'PO-SUP-8805',
    supplierId: 'SUP-02',
    expectedDeliveryDate: '2026-12-13',
    supplierStatus: 'Confirmed',
    delayRisk: 'Low',
  },
  {
    code: 'RM-HSG-06',
    name: 'Housing Assembly',
    unit: 'EA',
    physicalStock: 4200,
    reservedStock: 400,
    qualityBlockedStock: 100,
  },
  {
    code: 'RM-THM-07',
    name: 'Thermal Interface Pad',
    unit: 'EA',
    physicalStock: 9500,
    reservedStock: 800,
    qualityBlockedStock: 0,
  },
  {
    code: 'RM-DRV-08',
    name: 'Display Driver IC',
    unit: 'EA',
    physicalStock: 600,
    reservedStock: 150,
    qualityBlockedStock: 50,
    poNumber: 'PO-SUP-8806',
    supplierId: 'SUP-02',
    expectedDeliveryDate: '2026-12-18',
    supplierStatus: 'Pending',
    delayRisk: 'Medium',
  },
];

export const INITIAL_ORDERS: CustomerOrder[] = [
  {
    id: 'ORD-2026-1001',
    poNumber: 'PO-CUST-1001',
    customerId: 'CUST-101',
    customerName: 'Apex Mobility Systems',
    customerContact: 'Rajesh Nair',
    productCode: 'PRD-ECU-450',
    productName: 'EV Battery Management Controller',
    configuration: '48V-96V Dual CAN',
    plant: 'Chennai (P01)',
    orderQuantity: 2500,
    confirmedQuantity: 2500,
    unit: 'EA',
    unitPrice: 280,
    totalValue: 700000,
    currency: 'USD',
    paymentTerms: 'Net 30',
    requestedDeliveryDate: '2026-12-18',
    proposedDeliveryDate: '2026-12-17',
    committedDeliveryDate: '2026-12-17',
    estimatedDeliveryDate: '2026-12-17',
    createdDate: '2026-12-01',
    priority: 'Standard',
    status: 'Ready for Dispatch',
    riskLevel: 'Low',
    feasibilityResult: 'Feasible',
    feasibilitySummary: 'Fulfilled 100% from usable finished goods stock.',
    productionProgress: 100,
    shipmentRef: 'SHP-801',
    transporter: 'BlueDart Surface',
    approvedBy: 'Marcus Vance',
    approvedAt: '2026-12-03 10:15',
  },
  {
    id: 'ORD-2026-1002',
    poNumber: 'PO-CUST-1002',
    customerId: 'CUST-102',
    customerName: 'Vanguard Auto Electronics',
    customerContact: 'Priya Menon',
    productCode: 'PRD-OLED-700',
    productName: 'Smart HMI Display Unit 7"',
    configuration: 'IP65 / Anti-Glare',
    plant: 'Chennai (P01)',
    orderQuantity: 5000,
    confirmedQuantity: 5000,
    unit: 'EA',
    unitPrice: 145,
    totalValue: 725000,
    currency: 'USD',
    paymentTerms: 'Net 45',
    requestedDeliveryDate: '2026-12-22',
    proposedDeliveryDate: '2026-12-26',
    committedDeliveryDate: '',
    estimatedDeliveryDate: '2026-12-26',
    createdDate: '2026-12-04',
    priority: 'High',
    status: 'Feasibility Completed',
    riskLevel: 'Medium',
    feasibilityResult: 'Feasible with Risk',
    feasibilitySummary: '1,500 usable FG available; 3,500 to produce. OLED Display Module shortage covered by PO-SUP-8801.',
    productionProgress: 0,
    workOrderNumber: 'WO-2026-412',
    productionLine: 'Line 2',
  },
  {
    id: 'ORD-2026-1003',
    poNumber: 'PO-CUST-1003',
    customerId: 'CUST-103',
    customerName: 'Helios Medical Devices',
    customerContact: 'Arjun Kulkarni',
    productCode: 'PRD-MED-110',
    productName: 'Patient Monitor Display Assembly',
    configuration: 'Medical Grade 10"',
    plant: 'Bengaluru (P03)',
    orderQuantity: 1200,
    confirmedQuantity: 0,
    unit: 'EA',
    unitPrice: 410,
    totalValue: 492000,
    currency: 'USD',
    paymentTerms: 'Net 30',
    requestedDeliveryDate: '2026-12-19',
    proposedDeliveryDate: '2026-12-28',
    committedDeliveryDate: '',
    estimatedDeliveryDate: '2026-12-28',
    createdDate: '2026-12-05',
    priority: 'Urgent',
    status: 'Feasibility Pending',
    riskLevel: 'High',
    feasibilityResult: 'Assessment Pending',
    feasibilitySummary: 'Display Driver IC (RM-DRV-08) below required quantity; awaiting supplier ETA.',
    productionProgress: 0,
  },
  {
    id: 'ORD-2026-1004',
    poNumber: 'PO-CUST-1004',
    customerId: 'CUST-104',
    customerName: 'Orion Industrial Controls',
    customerContact: 'Sneha Deshmukh',
    productCode: 'PRD-PWR-900',
    productName: 'Industrial Power Pack 24V',
    configuration: 'DIN-Rail 10A',
    plant: 'Pune (P02)',
    orderQuantity: 3000,
    confirmedQuantity: 3000,
    unit: 'EA',
    unitPrice: 120,
    totalValue: 360000,
    currency: 'USD',
    paymentTerms: 'Net 60',
    requestedDeliveryDate: '2026-12-24',
    proposedDeliveryDate: '2026-12-29',
    committedDeliveryDate: '2026-12-29',
    estimatedDeliveryDate: '2026-12-29',
    createdDate: '2026-12-02',
    priority: 'High',
    status: 'In Production',
    riskLevel: 'High',
    feasibilityResult: 'Feasible with Risk',
    feasibilitySummary: 'Battery Cell (RM-BAT-03) supplier PO-SUP-8803 delayed by 3 days.',
    productionProgress: 58,
    workOrderNumber: 'WO-2026-409',
    productionLine: 'Line 1',
    approvedBy: 'Marcus Vance',
    approvedAt: '2026-12-04 14:30',
  },
  {
    id: 'ORD-2026-1005',
    poNumber: 'PO-CUST-1005',
    customerId: 'CUST-105',
    customerName: 'Zenith Consumer Tech',
    customerContact: 'Vikram Sharma',
    productCode: 'PRD-DRV-800',
    productName: 'Servo Drive Controller 5kW',
    configuration: 'EtherCAT 3-Phase',
    plant: 'Chennai (P01)',
    orderQuantity: 1500,
    confirmedQuantity: 0,
    unit: 'EA',
    unitPrice: 540,
    totalValue: 810000,
    currency: 'USD',
    paymentTerms: 'Net 30',
    requestedDeliveryDate: '2026-12-20',
    proposedDeliveryDate: '2026-12-30',
    committedDeliveryDate: '',
    estimatedDeliveryDate: '2026-12-30',
    createdDate: '2026-12-06',
    priority: 'Standard',
    status: 'Awaiting Customer Confirmation',
    riskLevel: 'Medium',
    feasibilityResult: 'Feasible with Risk',
    feasibilitySummary: 'Materials available, but Line 3 at 94% utilization requires split shift.',
    productionProgress: 0,
    approvedBy: 'Marcus Vance',
    approvedAt: '2026-12-08 11:00',
  },
  {
    id: 'ORD-2026-1006',
    poNumber: 'PO-CUST-1006',
    customerId: 'CUST-101',
    customerName: 'Apex Mobility Systems',
    customerContact: 'Rajesh Nair',
    productCode: 'PRD-CAM-210',
    productName: 'ADAS Vision Sensor Module',
    configuration: '120-deg HDR',
    plant: 'Chennai (P01)',
    orderQuantity: 1800,
    confirmedQuantity: 1800,
    unit: 'EA',
    unitPrice: 195,
    totalValue: 351000,
    currency: 'USD',
    paymentTerms: 'Net 30',
    requestedDeliveryDate: '2026-12-27',
    proposedDeliveryDate: '2026-12-25',
    committedDeliveryDate: '2026-12-25',
    estimatedDeliveryDate: '2026-12-25',
    createdDate: '2026-12-03',
    priority: 'Standard',
    status: 'Quality Inspection',
    riskLevel: 'Low',
    feasibilityResult: 'Feasible',
    feasibilitySummary: 'Production completed ahead of schedule; in final QA release.',
    productionProgress: 100,
    workOrderNumber: 'WO-2026-405',
    productionLine: 'Line 2',
    approvedBy: 'Marcus Vance',
    approvedAt: '2026-12-05 09:40',
  },
  {
    id: 'ORD-2026-1007',
    poNumber: 'PO-CUST-1007',
    customerId: 'CUST-102',
    customerName: 'Vanguard Auto Electronics',
    customerContact: 'Priya Menon',
    productCode: 'PRD-SNS-520',
    productName: 'Ultrasonic Flow Sensor',
    configuration: 'SS316L Flange',
    plant: 'Pune (P02)',
    orderQuantity: 950,
    confirmedQuantity: 950,
    unit: 'EA',
    unitPrice: 165,
    totalValue: 156750,
    currency: 'USD',
    paymentTerms: 'Net 45',
    requestedDeliveryDate: '2026-12-14',
    proposedDeliveryDate: '2026-12-13',
    committedDeliveryDate: '2026-12-13',
    estimatedDeliveryDate: '2026-12-13',
    createdDate: '2026-11-28',
    priority: 'Standard',
    status: 'Dispatched',
    riskLevel: 'Low',
    feasibilityResult: 'Feasible',
    feasibilitySummary: 'Fulfilled from FG stock and dispatched via BlueDart Surface.',
    productionProgress: 100,
    shipmentRef: 'SHP-802',
    transporter: 'BlueDart Surface',
    approvedBy: 'Marcus Vance',
    approvedAt: '2026-11-30 16:20',
  },
  {
    id: 'ORD-2026-1008',
    poNumber: 'PO-CUST-1008',
    customerId: 'CUST-104',
    customerName: 'Orion Industrial Controls',
    customerContact: 'Sneha Deshmukh',
    productCode: 'PRD-IOT-330',
    productName: 'Telematics Gateway Pro',
    configuration: '5G + BLE',
    plant: 'Bengaluru (P03)',
    orderQuantity: 2200,
    confirmedQuantity: 0,
    unit: 'EA',
    unitPrice: 210,
    totalValue: 462000,
    currency: 'USD',
    paymentTerms: 'Net 60',
    requestedDeliveryDate: '2026-12-09',
    proposedDeliveryDate: '2026-12-16',
    committedDeliveryDate: '2026-12-12',
    estimatedDeliveryDate: '2026-12-16',
    createdDate: '2026-11-25',
    priority: 'Urgent',
    status: 'In Production',
    riskLevel: 'Critical',
    feasibilityResult: 'Not Feasible',
    feasibilitySummary: 'Overdue against committed date due to Line 1 capacity conflict.',
    productionProgress: 74,
    workOrderNumber: 'WO-2026-398',
    productionLine: 'Line 1',
    approvedBy: 'Marcus Vance',
    approvedAt: '2026-11-27 11:05',
  },
  {
    id: 'ORD-2026-1009',
    poNumber: 'PO-CUST-1009',
    customerId: 'CUST-103',
    customerName: 'Helios Medical Devices',
    customerContact: 'Arjun Kulkarni',
    productCode: 'PRD-OLED-700',
    productName: 'Smart HMI Display Unit 7"',
    configuration: 'IP65 / Anti-Glare',
    plant: 'Bengaluru (P03)',
    orderQuantity: 800,
    confirmedQuantity: 0,
    unit: 'EA',
    unitPrice: 145,
    totalValue: 116000,
    currency: 'USD',
    paymentTerms: 'Net 30',
    requestedDeliveryDate: '2026-12-28',
    proposedDeliveryDate: '',
    committedDeliveryDate: '',
    estimatedDeliveryDate: '',
    createdDate: '2026-12-09',
    priority: 'Standard',
    status: 'Validation Pending',
    riskLevel: 'Low',
    feasibilityResult: 'Assessment Pending',
    feasibilitySummary: 'Awaiting initial order validation.',
    productionProgress: 0,
  },
  {
    id: 'ORD-2026-1010',
    poNumber: 'PO-CUST-1010',
    customerId: 'CUST-105',
    customerName: 'Zenith Consumer Tech',
    customerContact: 'Vikram Sharma',
    productCode: 'PRD-CAM-210',
    productName: 'ADAS Vision Sensor Module',
    configuration: '120-deg HDR',
    plant: 'Chennai (P01)',
    orderQuantity: 600,
    confirmedQuantity: 600,
    unit: 'EA',
    unitPrice: 195,
    totalValue: 117000,
    currency: 'USD',
    paymentTerms: 'Net 30',
    requestedDeliveryDate: '2026-12-26',
    proposedDeliveryDate: '2026-12-24',
    committedDeliveryDate: '2026-12-24',
    estimatedDeliveryDate: '2026-12-24',
    createdDate: '2026-12-07',
    priority: 'Standard',
    status: 'Confirmed',
    riskLevel: 'Low',
    feasibilityResult: 'Feasible',
    feasibilitySummary: 'Confirmed for Line 2 production slot.',
    productionProgress: 15,
    workOrderNumber: 'WO-2026-415',
    productionLine: 'Line 2',
    approvedBy: 'Marcus Vance',
    approvedAt: '2026-12-08 15:10',
  },
  {
    id: 'ORD-2026-1011',
    poNumber: 'PO-CUST-1011',
    customerId: 'CUST-101',
    customerName: 'Apex Mobility Systems',
    customerContact: 'Rajesh Nair',
    productCode: 'PRD-PWR-900',
    productName: 'Industrial Power Pack 24V',
    configuration: 'DIN-Rail 10A',
    plant: 'Pune (P02)',
    orderQuantity: 400,
    confirmedQuantity: 400,
    unit: 'EA',
    unitPrice: 120,
    totalValue: 48000,
    currency: 'USD',
    paymentTerms: 'Net 30',
    requestedDeliveryDate: '2026-12-08',
    proposedDeliveryDate: '2026-12-07',
    committedDeliveryDate: '2026-12-07',
    estimatedDeliveryDate: '2026-12-07',
    createdDate: '2026-11-20',
    priority: 'Standard',
    status: 'Delivered',
    riskLevel: 'Low',
    feasibilityResult: 'Feasible',
    feasibilitySummary: 'Delivered on time with signed POD.',
    productionProgress: 100,
    shipmentRef: 'SHP-790',
    transporter: 'DHL Freight',
    approvedBy: 'Marcus Vance',
    approvedAt: '2026-11-22 10:00',
  },
  {
    id: 'ORD-2026-1012',
    poNumber: 'PO-CUST-1012',
    customerId: 'CUST-102',
    customerName: 'Vanguard Auto Electronics',
    customerContact: 'Priya Menon',
    productCode: 'PRD-IOT-330',
    productName: 'Telematics Gateway Pro',
    configuration: '5G + BLE',
    plant: 'Chennai (P01)',
    orderQuantity: 1100,
    confirmedQuantity: 0,
    unit: 'EA',
    unitPrice: 210,
    totalValue: 231000,
    currency: 'USD',
    paymentTerms: 'Net 45',
    requestedDeliveryDate: '2026-12-30',
    proposedDeliveryDate: '',
    committedDeliveryDate: '',
    estimatedDeliveryDate: '',
    createdDate: '2026-12-10',
    priority: 'Standard',
    status: 'New',
    riskLevel: 'Low',
    feasibilityResult: 'Assessment Pending',
    feasibilitySummary: 'New customer PO received; ready for validation.',
    productionProgress: 0,
  },
];

export function calculateDeliverySchedule(order: CustomerOrder): {
  activities: ScheduleActivity[];
  earliestDate: string;
  delayDays: number;
} {
  const base = new Date('2026-12-11T00:00:00');
  const addDays = (d: Date, n: number) => {
    const copy = new Date(d);
    copy.setDate(copy.getDate() + n);
    return copy;
  };
  const fmt = (d: Date) => d.toISOString().slice(0, 10);

  const product = PRODUCTS.find((p) => p.code === order.productCode) || PRODUCTS[0];
  const usableFg = Math.max(0, product.physicalStock - product.reservedStock - product.qualityBlockedStock);
  const toProduce = Math.max(0, order.orderQuantity - usableFg);

  const activities: ScheduleActivity[] = [];
  let cursor = new Date(base);

  if (toProduce > 0) {
    const matStart = fmt(cursor);
    const matEnd = fmt(cursor);
    activities.push({ activity: 'Material Arrival', startDate: matStart, endDate: matEnd, durationDays: 1 });
    cursor = addDays(cursor, 1);

    activities.push({ activity: 'Material Preparation', startDate: fmt(cursor), endDate: fmt(cursor), durationDays: 1 });
    cursor = addDays(cursor, 1);

    const prodDays = Math.max(3, Math.min(10, Math.ceil(toProduce / 450)));
    const prodEnd = addDays(cursor, prodDays - 1);
    activities.push({ activity: 'Production', startDate: fmt(cursor), endDate: fmt(prodEnd), durationDays: prodDays });
    cursor = addDays(prodEnd, 1);

    const qaEnd = addDays(cursor, 1);
    activities.push({ activity: 'Quality Inspection', startDate: fmt(cursor), endDate: fmt(qaEnd), durationDays: 2 });
    cursor = addDays(qaEnd, 1);
  }

  activities.push({ activity: 'Packaging', startDate: fmt(cursor), endDate: fmt(cursor), durationDays: 1 });
  cursor = addDays(cursor, 1);

  const transEnd = addDays(cursor, 2);
  activities.push({ activity: 'Transportation', startDate: fmt(cursor), endDate: fmt(transEnd), durationDays: 3 });

  const earliestDate = fmt(transEnd);
  const reqMs = new Date(order.requestedDeliveryDate + 'T00:00:00').getTime();
  const earMs = transEnd.getTime();
  const delayDays = Math.max(0, Math.ceil((earMs - reqMs) / (1000 * 60 * 60 * 24)));

  return { activities, earliestDate, delayDays };
}
