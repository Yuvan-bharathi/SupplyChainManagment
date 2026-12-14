export type PlantFilter = 'All Plants' | 'Chennai Plant' | 'Bengaluru Plant' | 'Hosur Plant';
export type DateRangeFilter = 'Today' | 'This Week' | 'This Month' | 'Custom Range';
export type SeverityLevel = 'Low' | 'Medium' | 'High' | 'Critical';

export interface MaterialRequirement {
  code: string;
  name: string;
  category: string;
  plant: Exclude<PlantFilter, 'All Plants'>;
  requiredQty: number;
  usableInventory: number;
  reservedQty: number;
  shortageQty: number;
  requiredByDate: string;
  procurementStatus: 'Purchase Required' | 'Supplier Follow-up' | 'Requisition Pending' | 'Critical Shortage' | 'Covered by PO';
  productionImpact: SeverityLevel;
}

export interface PurchaseRequisition {
  id: string;
  department: 'Production Planning' | 'Inventory' | 'Maintenance' | 'Quality' | 'Engineering';
  plant: Exclude<PlantFilter, 'All Plants'>;
  materialCode: string;
  materialName: string;
  quantity: number;
  requiredByDate: string;
  priority: 'Standard' | 'High' | 'Urgent';
  status: 'Draft' | 'Submitted' | 'Under Review' | 'Pending Approval' | 'Approved' | 'Rejected' | 'Converted to PO';
  requestedBy: string;
  justification: string;
}

export interface PurchaseOrderRecord {
  poNumber: string;
  supplierCode: string;
  supplierName: string;
  plant: Exclude<PlantFilter, 'All Plants'>;
  materialCode: string;
  materialName: string;
  category: string;
  poValueInr: number;
  orderQty: number;
  receivedQty: number;
  poDate: string;
  expectedDeliveryDate: string;
  status:
    | 'Draft'
    | 'Pending Approval'
    | 'Approved'
    | 'Sent to Supplier'
    | 'Supplier Confirmed'
    | 'Partially Received'
    | 'Fully Received'
    | 'Closed'
    | 'Cancelled';
  supplierConfirmation: 'Confirmed' | 'Pending' | 'Overdue';
  risk: SeverityLevel;
}

export interface SupplierPerformanceRecord {
  code: string;
  name: string;
  materialsSupplied: string;
  openPOs: number;
  onTimeDeliveryPct: number;
  avgLeadTimeDays: number;
  qualityIssueRatePct: number;
  outstandingDeliveries: number;
  risk: SeverityLevel;
}

export interface SupplierDeliveryRecord {
  id: string;
  poNumber: string;
  supplierName: string;
  materialName: string;
  plant: Exclude<PlantFilter, 'All Plants'>;
  orderedQty: number;
  confirmedQty: number;
  receivedQty: number;
  originalPromisedDate: string;
  latestConfirmedEta: string;
  daysDelayed: number;
  productionImpact: SeverityLevel;
  deliveryStatus:
    | 'Awaiting Supplier Confirmation'
    | 'Confirmed'
    | 'In Transit'
    | 'Partially Received'
    | 'Delayed'
    | 'At Risk'
    | 'Received';
}

export interface ProcurementException {
  id: string;
  issueType: 'Critical Material Shortage' | 'Supplier Delivery Delay' | 'PO Approval Pending' | 'Supplier Confirmation Missing';
  reference: string;
  plant: Exclude<PlantFilter, 'All Plants'>;
  description: string;
  severity: SeverityLevel;
  impact: string;
  owner: string;
  recommendedAction: string;
  detectedAgo: string;
  status: 'Open' | 'Escalated' | 'Resolved';
}

export const PLANT_OPTIONS: PlantFilter[] = ['All Plants', 'Chennai Plant', 'Bengaluru Plant', 'Hosur Plant'];
export const DATE_RANGE_OPTIONS: DateRangeFilter[] = ['Today', 'This Week', 'This Month', 'Custom Range'];

export const INITIAL_MATERIAL_REQUIREMENTS: MaterialRequirement[] = [
  { code: 'MAT-1001', name: 'OLED Display Module', category: 'Electronics Components', plant: 'Chennai Plant', requiredQty: 5000, usableInventory: 1500, reservedQty: 300, shortageQty: 3800, requiredByDate: '2026-12-12', procurementStatus: 'Purchase Required', productionImpact: 'High' },
  { code: 'MAT-1002', name: 'PCB Assembly', category: 'Electronics Components', plant: 'Bengaluru Plant', requiredQty: 3000, usableInventory: 1200, reservedQty: 200, shortageQty: 2000, requiredByDate: '2026-12-13', procurementStatus: 'Supplier Follow-up', productionImpact: 'Medium' },
  { code: 'MAT-1003', name: 'Battery Cell 48V', category: 'Electronics Components', plant: 'Chennai Plant', requiredQty: 8000, usableInventory: 7500, reservedQty: 500, shortageQty: 1000, requiredByDate: '2026-12-15', procurementStatus: 'Requisition Pending', productionImpact: 'Low' },
  { code: 'MAT-1004', name: 'Camera Module HDR', category: 'Optical & Sensors', plant: 'Hosur Plant', requiredQty: 4000, usableInventory: 0, reservedQty: 300, shortageQty: 4300, requiredByDate: '2026-12-11', procurementStatus: 'Critical Shortage', productionImpact: 'Critical' },
  { code: 'MAT-1005', name: 'Aluminum Die-Cast Housing', category: 'Mechanical Components', plant: 'Chennai Plant', requiredQty: 2500, usableInventory: 900, reservedQty: 150, shortageQty: 1750, requiredByDate: '2026-12-14', procurementStatus: 'Purchase Required', productionImpact: 'High' },
  { code: 'MAT-1006', name: 'CAN-Bus Connector Harness', category: 'Electronics Components', plant: 'Bengaluru Plant', requiredQty: 6000, usableInventory: 4200, reservedQty: 400, shortageQty: 2200, requiredByDate: '2026-12-16', procurementStatus: 'Covered by PO', productionImpact: 'Low' },
  { code: 'MAT-1007', name: 'Thermal Interface Pad', category: 'Raw Materials', plant: 'Hosur Plant', requiredQty: 10000, usableInventory: 6500, reservedQty: 500, shortageQty: 4000, requiredByDate: '2026-12-13', procurementStatus: 'Supplier Follow-up', productionImpact: 'Medium' },
  { code: 'MAT-1008', name: 'Display Driver IC', category: 'Electronics Components', plant: 'Bengaluru Plant', requiredQty: 3500, usableInventory: 500, reservedQty: 200, shortageQty: 3200, requiredByDate: '2026-12-12', procurementStatus: 'Critical Shortage', productionImpact: 'Critical' },
  { code: 'MAT-1009', name: 'ESD Protective Tray', category: 'Packaging Materials', plant: 'Chennai Plant', requiredQty: 12000, usableInventory: 9000, reservedQty: 0, shortageQty: 3000, requiredByDate: '2026-12-18', procurementStatus: 'Requisition Pending', productionImpact: 'Low' },
  { code: 'MAT-1010', name: 'Stainless Steel Flange', category: 'Mechanical Components', plant: 'Hosur Plant', requiredQty: 1800, usableInventory: 1100, reservedQty: 100, shortageQty: 800, requiredByDate: '2026-12-17', procurementStatus: 'Covered by PO', productionImpact: 'Low' },
  { code: 'MAT-1011', name: 'CNC Spindle Bearing', category: 'Maintenance Supplies', plant: 'Chennai Plant', requiredQty: 120, usableInventory: 40, reservedQty: 10, shortageQty: 90, requiredByDate: '2026-12-12', procurementStatus: 'Critical Shortage', productionImpact: 'High' },
  { code: 'MAT-1012', name: 'Optical Lens Coating', category: 'Optical & Sensors', plant: 'Bengaluru Plant', requiredQty: 2000, usableInventory: 1400, reservedQty: 100, shortageQty: 700, requiredByDate: '2026-12-19', procurementStatus: 'Purchase Required', productionImpact: 'Medium' },
  { code: 'MAT-1013', name: 'Copper Busbar Strip', category: 'Raw Materials', plant: 'Hosur Plant', requiredQty: 4500, usableInventory: 2000, reservedQty: 300, shortageQty: 2800, requiredByDate: '2026-12-14', procurementStatus: 'Supplier Follow-up', productionImpact: 'High' },
  { code: 'MAT-1014', name: 'Corrugated Export Carton', category: 'Packaging Materials', plant: 'Bengaluru Plant', requiredQty: 8000, usableInventory: 7200, reservedQty: 0, shortageQty: 800, requiredByDate: '2026-12-20', procurementStatus: 'Covered by PO', productionImpact: 'Low' },
  { code: 'MAT-1015', name: 'Servo Motor Encoder', category: 'Electronics Components', plant: 'Chennai Plant', requiredQty: 900, usableInventory: 250, reservedQty: 50, shortageQty: 700, requiredByDate: '2026-12-13', procurementStatus: 'Critical Shortage', productionImpact: 'Critical' },
];

export const INITIAL_REQUISITIONS: PurchaseRequisition[] = Array.from({ length: 20 }, (_, i) => {
  const depts: PurchaseRequisition['department'][] = ['Production Planning', 'Inventory', 'Maintenance', 'Quality', 'Engineering'];
  const plants: Exclude<PlantFilter, 'All Plants'>[] = ['Chennai Plant', 'Bengaluru Plant', 'Hosur Plant'];
  const statuses: PurchaseRequisition['status'][] = ['Pending Approval', 'Pending Approval', 'Under Review', 'Submitted', 'Approved', 'Converted to PO', 'Draft'];
  const mat = INITIAL_MATERIAL_REQUIREMENTS[i % INITIAL_MATERIAL_REQUIREMENTS.length];
  return {
    id: `PR-2026-${301 + i}`,
    department: depts[i % depts.length],
    plant: plants[i % plants.length],
    materialCode: mat.code,
    materialName: mat.name,
    quantity: 500 + (i % 5) * 400,
    requiredByDate: `2026-12-${String(12 + (i % 10)).padStart(2, '0')}`,
    priority: i % 4 === 0 ? 'Urgent' : i % 2 === 0 ? 'High' : 'Standard',
    status: statuses[i % statuses.length],
    requestedBy: ['K. Subramanian', 'A. Deshpande', 'R. Iyer', 'M. Krishnan'][i % 4],
    justification: `Required to cover ${mat.plant} production schedule and safety stock replenishment.`,
  };
});

export const INITIAL_SUPPLIERS: SupplierPerformanceRecord[] = [
  { code: 'SUP-01', name: 'OptoTech Displays Ltd', materialsSupplied: 'OLED Display Module', openPOs: 4, onTimeDeliveryPct: 96.2, avgLeadTimeDays: 6, qualityIssueRatePct: 0.4, outstandingDeliveries: 2, risk: 'Low' },
  { code: 'SUP-02', name: 'NexGen Circuits Pvt Ltd', materialsSupplied: 'PCB Assembly, Driver IC', openPOs: 5, onTimeDeliveryPct: 91.5, avgLeadTimeDays: 8, qualityIssueRatePct: 1.1, outstandingDeliveries: 3, risk: 'Medium' },
  { code: 'SUP-03', name: 'VoltCore Energy Systems', materialsSupplied: 'Battery Cell 48V', openPOs: 3, onTimeDeliveryPct: 84.0, avgLeadTimeDays: 11, qualityIssueRatePct: 1.8, outstandingDeliveries: 2, risk: 'High' },
  { code: 'SUP-04', name: 'Lumina Optics India', materialsSupplied: 'Camera Module HDR', openPOs: 3, onTimeDeliveryPct: 79.5, avgLeadTimeDays: 12, qualityIssueRatePct: 2.4, outstandingDeliveries: 3, risk: 'Critical' },
  { code: 'SUP-05', name: 'Precision Enclosures Co', materialsSupplied: 'Aluminum Housing', openPOs: 2, onTimeDeliveryPct: 97.4, avgLeadTimeDays: 5, qualityIssueRatePct: 0.2, outstandingDeliveries: 1, risk: 'Low' },
  { code: 'SUP-06', name: 'ABC Components India', materialsSupplied: 'Connectors, Harness', openPOs: 3, onTimeDeliveryPct: 86.8, avgLeadTimeDays: 9, qualityIssueRatePct: 1.5, outstandingDeliveries: 2, risk: 'High' },
  { code: 'SUP-07', name: 'ThermoShield Materials', materialsSupplied: 'Thermal Interface Pad', openPOs: 2, onTimeDeliveryPct: 94.0, avgLeadTimeDays: 6, qualityIssueRatePct: 0.5, outstandingDeliveries: 1, risk: 'Low' },
  { code: 'SUP-08', name: 'Apex PackCorp', materialsSupplied: 'ESD Tray, Cartons', openPOs: 1, onTimeDeliveryPct: 98.1, avgLeadTimeDays: 4, qualityIssueRatePct: 0.1, outstandingDeliveries: 0, risk: 'Low' },
  { code: 'SUP-09', name: 'MetalWorks Forgings', materialsSupplied: 'SS Flange, Busbar', openPOs: 2, onTimeDeliveryPct: 89.2, avgLeadTimeDays: 7, qualityIssueRatePct: 0.9, outstandingDeliveries: 1, risk: 'Medium' },
  { code: 'SUP-10', name: 'MotionDrive Controls', materialsSupplied: 'Servo Encoder', openPOs: 2, onTimeDeliveryPct: 82.4, avgLeadTimeDays: 10, qualityIssueRatePct: 1.9, outstandingDeliveries: 2, risk: 'High' },
];

export const INITIAL_POS: PurchaseOrderRecord[] = Array.from({ length: 25 }, (_, i) => {
  const sup = INITIAL_SUPPLIERS[i % INITIAL_SUPPLIERS.length];
  const mat = INITIAL_MATERIAL_REQUIREMENTS[i % INITIAL_MATERIAL_REQUIREMENTS.length];
  const statuses: PurchaseOrderRecord['status'][] = [
    'Pending Approval',
    'Sent to Supplier',
    'Supplier Confirmed',
    'Partially Received',
    'Approved',
    'Fully Received',
    'Draft',
  ];
  const status = statuses[i % statuses.length];
  return {
    poNumber: `PO-2026-${1031 + i}`,
    supplierCode: sup.code,
    supplierName: sup.name,
    plant: mat.plant,
    materialCode: mat.code,
    materialName: mat.name,
    category: mat.category,
    poValueInr: 450000 + (i % 6) * 280000,
    orderQty: 1000 + (i % 4) * 500,
    receivedQty: status === 'Fully Received' ? 1000 + (i % 4) * 500 : status === 'Partially Received' ? 600 : 0,
    poDate: `2026-12-${String(1 + (i % 9)).padStart(2, '0')}`,
    expectedDeliveryDate: `2026-12-${String(12 + (i % 12)).padStart(2, '0')}`,
    status,
    supplierConfirmation: status === 'Sent to Supplier' ? 'Pending' : status === 'Pending Approval' || status === 'Draft' ? 'Pending' : 'Confirmed',
    risk: sup.risk,
  };
});

export const INITIAL_DELIVERIES: SupplierDeliveryRecord[] = Array.from({ length: 15 }, (_, i) => {
  const po = INITIAL_POS[i];
  const delayed = i % 3 === 0 ? 4 : i % 5 === 0 ? 2 : 0;
  return {
    id: `DEL-${901 + i}`,
    poNumber: po.poNumber,
    supplierName: po.supplierName,
    materialName: po.materialName,
    plant: po.plant,
    orderedQty: po.orderQty,
    confirmedQty: po.supplierConfirmation === 'Confirmed' ? po.orderQty : 0,
    receivedQty: po.receivedQty,
    originalPromisedDate: po.expectedDeliveryDate,
    latestConfirmedEta: delayed > 0 ? `2026-12-${String(16 + (i % 8)).padStart(2, '0')}` : po.expectedDeliveryDate,
    daysDelayed: delayed,
    productionImpact: delayed >= 4 ? 'Critical' : delayed > 0 ? 'High' : 'Low',
    deliveryStatus:
      po.supplierConfirmation === 'Pending'
        ? 'Awaiting Supplier Confirmation'
        : delayed >= 4
        ? 'Delayed'
        : delayed > 0
        ? 'At Risk'
        : 'In Transit',
  };
});

export const INITIAL_EXCEPTIONS: ProcurementException[] = [
  { id: 'EXC-01', issueType: 'Critical Material Shortage', reference: 'MAT-1004 · Camera Module HDR', plant: 'Hosur Plant', description: 'Required quantity exceeds available and confirmed incoming stock.', severity: 'Critical', impact: 'Production work order may be delayed.', owner: 'R. Iyer', recommendedAction: 'Expedite supplier delivery or evaluate alternate qualified supplier.', detectedAgo: '2h ago', status: 'Open' },
  { id: 'EXC-02', issueType: 'Supplier Delivery Delay', reference: 'PO-2026-1034 · ABC Components', plant: 'Chennai Plant', description: 'Supplier delivery is 4 days behind confirmed date.', severity: 'High', impact: 'Material required for next production schedule.', owner: 'K. Subramanian', recommendedAction: 'Request revised ETA and escalate to supplier account manager.', detectedAgo: '4h ago', status: 'Open' },
  { id: 'EXC-03', issueType: 'PO Approval Pending', reference: 'PO-2026-1045 · NexGen Circuits', plant: 'Bengaluru Plant', description: 'Purchase order has remained pending approval for 2 days.', severity: 'Medium', impact: 'Supplier order release delayed.', owner: 'Marcus Vance', recommendedAction: 'Route to authorized approver.', detectedAgo: '1d ago', status: 'Open' },
  { id: 'EXC-04', issueType: 'Supplier Confirmation Missing', reference: 'PO-2026-1050 · VoltCore Energy', plant: 'Chennai Plant', description: 'Supplier has not acknowledged the PO.', severity: 'High', impact: 'Delivery date remains unconfirmed.', owner: 'A. Deshpande', recommendedAction: 'Follow up with supplier.', detectedAgo: '6h ago', status: 'Open' },
  { id: 'EXC-05', issueType: 'Critical Material Shortage', reference: 'MAT-1008 · Display Driver IC', plant: 'Bengaluru Plant', description: 'Usable stock covers only 14% of upcoming SMT batch.', severity: 'Critical', impact: 'Line 2 SMT schedule at risk.', owner: 'R. Iyer', recommendedAction: 'Convert PR-2026-304 to urgent PO.', detectedAgo: '3h ago', status: 'Open' },
  { id: 'EXC-06', issueType: 'Supplier Delivery Delay', reference: 'PO-2026-1037 · Lumina Optics', plant: 'Hosur Plant', description: 'Customs clearance delay reported at port.', severity: 'High', impact: 'Assembly start pushed by 3 days.', owner: 'M. Krishnan', recommendedAction: 'Air-freight partial batch.', detectedAgo: '5h ago', status: 'Open' },
  { id: 'EXC-07', issueType: 'PO Approval Pending', reference: 'PO-2026-1038 · MotionDrive', plant: 'Chennai Plant', description: 'Awaiting budget sign-off above ₹10L threshold.', severity: 'Medium', impact: 'Lead time buffer shrinking.', owner: 'Marcus Vance', recommendedAction: 'Approve in PO Overview.', detectedAgo: '1d ago', status: 'Open' },
  { id: 'EXC-08', issueType: 'Supplier Confirmation Missing', reference: 'PO-2026-1040 · MetalWorks', plant: 'Hosur Plant', description: 'PO sent 36 hours ago without acknowledgement.', severity: 'Medium', impact: 'ETA unverified.', owner: 'A. Deshpande', recommendedAction: 'Send reminder via Contact Supplier.', detectedAgo: '12h ago', status: 'Open' },
  { id: 'EXC-09', issueType: 'Critical Material Shortage', reference: 'MAT-1015 · Servo Motor Encoder', plant: 'Chennai Plant', description: 'Safety stock breached due to urgent customer order.', severity: 'Critical', impact: 'ORD-2026-1005 commitment at risk.', owner: 'K. Subramanian', recommendedAction: 'Expedite PO-2026-1042.', detectedAgo: '1h ago', status: 'Open' },
  { id: 'EXC-10', issueType: 'Supplier Delivery Delay', reference: 'PO-2026-1043 · VoltCore Energy', plant: 'Pune Plant' as unknown as Exclude<PlantFilter, 'All Plants'>, description: 'Transit delay on battery cells.', severity: 'High', impact: 'Power Pack line affected.', owner: 'R. Iyer', recommendedAction: 'Update ETA and notify PPC.', detectedAgo: '7h ago', status: 'Open' },
];
