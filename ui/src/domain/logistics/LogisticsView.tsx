import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { mockRepository, type ShipmentRecord } from '@/services/mock/MockRepository';
import {
  Truck,
  CheckCircle2,
  FileText,
  Clock,
  ShieldCheck,
} from 'lucide-react';

export const LogisticsView: React.FC = () => {
  const [shipments, setShipments] = useState<ShipmentRecord[]>([]);

  useEffect(() => {
    mockRepository.getShipments().then(setShipments);
  }, []);

  const columns: Column<ShipmentRecord>[] = [
    {
      key: 'shipmentNumber',
      header: 'Shipment #',
      sortable: true,
      render: (row) => (
        <span className="font-bold text-[var(--brand-purple)]">{row.shipmentNumber}</span>
      ),
    },
    {
      key: 'orderNumber',
      header: 'Order Reference',
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{row.orderNumber}</span>,
    },
    {
      key: 'customerName',
      header: 'Consignee / Customer',
      sortable: true,
    },
    {
      key: 'carrierName',
      header: 'Assigned Carrier',
      sortable: true,
    },
    {
      key: 'packagesCount',
      header: 'Packages',
      render: (row) => <span>{row.packagesCount} CBM Cartons</span>,
    },
    {
      key: 'truckBookingApproved',
      header: 'Logistics Lead Approval',
      render: (row) =>
        row.truckBookingApproved ? (
          <span className="text-emerald-600 font-semibold flex items-center gap-1 text-xs">
            <CheckCircle2 className="w-3.5 h-3.5" /> Approved
          </span>
        ) : (
          <Badge variant="orange" size="sm">
            Pending Approval
          </Badge>
        ),
    },
    {
      key: 'eWayBillNumber',
      header: 'E-Way Bill #',
      render: (row) => <span className="font-mono text-[11px] text-[var(--text-muted)]">{row.eWayBillNumber}</span>,
    },
    {
      key: 'podStatus',
      header: 'Digital POD',
      render: (row) =>
        row.podStatus === 'VERIFIED' ? (
          <Badge variant="green" size="sm" dot>
            Verified & Signed
          </Badge>
        ) : (
          <Badge variant="blue" size="sm">
            In Transit
          </Badge>
        ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Logistics, Dispatch & Digital POD</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Freight booking, manifest preparation, e-way bill generation and digital Proof of Delivery
          </p>
        </div>
        <Badge variant="purple" dot>
          Specialist Agent: AGT-12 Active
        </Badge>
      </div>

      <Card className="flex flex-col gap-4">
        <DataTable
          data={shipments}
          columns={columns}
          keyExtractor={(item) => item.id}
        />
      </Card>
    </div>
  );
};
