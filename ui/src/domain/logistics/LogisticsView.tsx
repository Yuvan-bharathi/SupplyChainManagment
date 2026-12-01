import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { logisticsApi } from '@/services/api/supplyChainApi';
import type { ShipmentDto } from '@/services/api/types';
import { mockRepository } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
} from 'lucide-react';

export const LogisticsView: React.FC = () => {
  const { currentPlant } = useAuth();
  const { navigate } = useRouter();
  const [shipments, setShipments] = useState<ShipmentDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);

  useEffect(() => {
    setPage(1);
  }, [currentPlant]);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      try {
        const res = await logisticsApi.listShipments({ plantId: currentPlant, page, limit: 20 });
        if (active) {
          setShipments(res.items);
          setTotalPages(res.pagination.totalPages);
          setTotalCount(res.pagination.total);
        }
      } catch {
        const fallback = await mockRepository.getShipments();
        if (!active) return;
        setShipments(
          fallback.map((s) => ({
            ...s,
            plantId: currentPlant,
            dispatchDate: '2026-11-30',
            eta: '2026-12-03',
            vehicleNo: 'TN-01-AB-9920',
            totalUnits: s.packagesCount * 50,
            status: s.podStatus === 'VERIFIED' ? 'delivered' : 'in_transit',
          }))
        );
        setTotalPages(1);
        setTotalCount(fallback.length);
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, page]);

  const columns: Column<ShipmentDto>[] = [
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
      render: (row) => (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/app/orders/${row.orderNumber}`);
          }}
          className="font-mono text-xs text-[var(--brand-blue)] hover:underline font-semibold cursor-pointer"
        >
          {row.orderNumber}
        </button>
      ),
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
      header: 'Packages / Units',
      render: (row) => (
        <span>
          {row.packagesCount} pkg ({row.totalUnits.toLocaleString()} pcs)
        </span>
      ),
    },
    {
      key: 'truckBookingApproved',
      header: 'Logistics Lead Approval',
      render: (row) =>
        row.truckBookingApproved ? (
          <span className="text-emerald-700 font-semibold flex items-center gap-1 text-xs">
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
        ) : row.podStatus === 'DISPUTED' ? (
          <Badge variant="red" size="sm" dot>
            Discrepancy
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
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Logistics, Dispatch & Digital POD</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {totalCount.toLocaleString()} shipments in Plant {currentPlant} &bull; Freight booking, e-way bills and digital POD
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
          loading={loading}
          pageSize={20}
          keyExtractor={(item) => item.id}
        />

        {totalPages > 1 && (
          <div className="flex items-center justify-between pt-2 border-t border-[var(--border-line)] text-xs text-[var(--text-secondary)]">
            <span>
              Page {page} of {totalPages} ({totalCount.toLocaleString()} total shipments)
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                icon={<ChevronLeft className="w-3.5 h-3.5" />}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Prev
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                icon={<ChevronRight className="w-3.5 h-3.5" />}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
};
