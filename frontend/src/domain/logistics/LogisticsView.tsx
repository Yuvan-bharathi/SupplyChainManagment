import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { Drawer } from '@/components/drawer/Drawer';
import { logisticsApi } from '@/services/api/supplyChainApi';
import type { ShipmentDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Truck,
} from 'lucide-react';

export const LogisticsView: React.FC<{ focusShipmentId?: string; focusPodId?: string }> = ({ focusShipmentId, focusPodId }) => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();
  const [shipments, setShipments] = useState<ShipmentDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [detail, setDetail] = useState<any>(null);
  const [podDetail, setPodDetail] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [detailError, setDetailError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    setPage(1);
  }, [currentPlant]);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      setDetailError(null);
      try {
        const res = await logisticsApi.listShipments({ plantId: currentPlant, page, limit: 20 });
        if (active) {
          setShipments(res.items);
          setTotalPages(res.pagination.totalPages);
          setTotalCount(res.pagination.total);
        }
      } catch (err) {
        if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true') {
          const { mockRepository } = await import('@/services/mock/MockRepository');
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
        } else if (active) {
          setShipments([]);
          setTotalPages(1);
          setTotalCount(0);
          setLoadError(classifyApiError(err, 'Unable to load logistics shipments.'));
        }
      } finally {
        if (active) setLoading(false);
      }

      if (focusShipmentId) {
        try {
          const d = await logisticsApi.getShipment(focusShipmentId);
          if (active) setDetail(d);
        } catch (err) {
          if (active) setDetailError(classifyApiError(err, `Unable to load shipment ${focusShipmentId}.`));
        }
      }
      if (focusPodId) {
        try {
          const p = await logisticsApi.getPod(focusPodId);
          if (active) setPodDetail(p);
        } catch (err) {
          if (active) setDetailError(classifyApiError(err, `Unable to load POD ${focusPodId}.`));
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, page, focusShipmentId, focusPodId, reloadSeq]);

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

      {detailError && <ApiErrorState error={detailError} compact />}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
      ) : (
        <Card className="flex flex-col gap-4">
        {msg && (
          <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{msg}</span>
          </div>
        )}
        <DataTable
          data={shipments}
          columns={columns}
          loading={loading}
          pageSize={20}
          keyExtractor={(item) => item.id}
          exportFilename={`shipments-${currentPlant}.csv`}
          onRowClick={async (row) => {
            try {
              const d = await logisticsApi.getShipment(row.id);
              setDetail(d);
            } catch {
              setDetail(row);
            }
          }}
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
      )}

      <Drawer
        isOpen={Boolean(detail || podDetail)}
        onClose={() => {
          setDetail(null);
          setPodDetail(null);
        }}
        title={podDetail ? `Digital POD: ${podDetail.podId}` : `Shipment Detail: ${detail?.id || detail?.shipmentNumber || ''}`}
        subtitle={podDetail ? `Shipment ${podDetail.shipmentId} • Order ${podDetail.orderId || ''}` : `${detail?.carrierName || ''} • Vehicle ${detail?.vehicleNo || ''}`}
        width="md"
      >
        {detail && (
          <div className="flex flex-col gap-4 text-xs">
            <div className="grid grid-cols-2 gap-2.5">
              <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                Status: <strong className="uppercase">{detail.status}</strong>
              </div>
              <div className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)]">
                E-Way Bill: <strong className="font-mono">{detail.eWayBillNumber}</strong>
              </div>
            </div>
            {detail.pod && (
              <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 flex flex-col gap-1">
                <div className="font-bold text-emerald-900">Digital POD Signed: {detail.pod.podId}</div>
                <div className="text-emerald-800">Signed by {detail.pod.signedBy} ({detail.pod.receiverDesignation})</div>
                <div className="text-[11px] font-mono text-emerald-700">Discrepancy: {detail.pod.discrepancyStatus} • Delivered {detail.pod.deliveredAt}</div>
              </div>
            )}
            {(currentUser.permissions.includes('system.all') || currentUser.permissions.includes('shipment.booking.approve')) && (
              <Button
                variant="primary"
                size="sm"
                icon={<Truck className="w-3.5 h-3.5" />}
                onClick={async () => {
                  try {
                    await logisticsApi.approveBooking(detail.id);
                    setMsg(`Truck booking approved by Logistics Lead for ${detail.id}.`);
                    setDetail(null);
                  } catch (e: any) {
                    setMsg(e?.message || 'Unable to approve booking.');
                  }
                }}
              >
                Approve Truck Booking (Logistics Lead)
              </Button>
            )}
          </div>
        )}
        {podDetail && !detail && (
          <div className="flex flex-col gap-3 text-xs">
            <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 flex flex-col gap-1">
              <div className="font-bold text-emerald-900">{podDetail.receiverOrganisation}</div>
              <div>Signed By: <strong>{podDetail.signedBy}</strong> ({podDetail.receiverDesignation})</div>
              <div className="font-mono">Delivered: {podDetail.deliveredAt} • Status: {podDetail.discrepancyStatus}</div>
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
};
