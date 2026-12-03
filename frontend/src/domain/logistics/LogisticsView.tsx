import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { logisticsApi, ordersApi } from '@/services/api/supplyChainApi';
import type { OrderSummaryDto, ShipmentDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import {
  classifyApiError,
  formatMutationError,
  type ClassifiedApiError,
} from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Plus,
  Truck,
  X,
} from 'lucide-react';

export const LogisticsView: React.FC<{ focusShipmentId?: string; focusPodId?: string }> = ({
  focusShipmentId,
  focusPodId,
}) => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();
  const [shipments, setShipments] = useState<ShipmentDto[]>([]);
  const [confirmedOrders, setConfirmedOrders] = useState<OrderSummaryDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [detail, setDetail] = useState<any>(null);
  const [podDetail, setPodDetail] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [detailError, setDetailError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);
  const [busy, setBusy] = useState(false);

  // Stage dispatch form
  const [showNewShipment, setShowNewShipment] = useState(false);
  const [newOrderId, setNewOrderId] = useState('');
  const [newVehicleNo, setNewVehicleNo] = useState('TN-01-SCM-4401');
  const [newEta, setNewEta] = useState('2026-12-30');

  // POD sign-off form
  const [podSignedBy, setPodSignedBy] = useState('');
  const [podDesignation, setPodDesignation] = useState('Receiving Manager');
  const [podDiscrepancy, setPodDiscrepancy] = useState<'none' | 'shortage' | 'damaged'>('none');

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
        const [res, ordRes] = await Promise.all([
          logisticsApi.listShipments({ plantId: currentPlant, page, limit: 20 }),
          ordersApi
            .list({ plantId: currentPlant, category: 'confirmed', limit: 25 })
            .catch(() => ({ items: [] as OrderSummaryDto[] })),
        ]);
        if (active) {
          setShipments(res.items);
          setTotalPages(res.pagination.totalPages);
          setTotalCount(res.pagination.total);
          setConfirmedOrders(ordRes.items || []);
          if (!newOrderId && ordRes.items?.[0]?.id) {
            setNewOrderId(ordRes.items[0].id);
          }
        }
      } catch (err) {
        if (active) {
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

  const canCreateOrDeliver =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('shipment.create.request') ||
    currentUser.permissions.includes('shipment.booking.approve') ||
    currentUser.permissions.includes('order.validate');

  const canApproveBooking =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('shipment.booking.approve');

  const handleCreateShipment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newOrderId.trim()) return;
    setBusy(true);
    setMsg(null);
    setActionErr(null);
    try {
      const created = await logisticsApi.createShipment({
        orderId: newOrderId.trim(),
        vehicleNo: newVehicleNo.trim() || 'TN-01-SCM-4401',
        eta: newEta,
      });
      setMsg(`Staged dispatch ${created.id} for ${newOrderId.trim()} (Pending Truck Booking Approval).`);
      setShowNewShipment(false);
      setDetail(created);
      setReloadSeq((n) => n + 1);
    } catch (err: unknown) {
      setActionErr(formatMutationError(err, 'Unable to stage dispatch shipment.'));
    } finally {
      setBusy(false);
    }
  };

  const handleRecordPod = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || !podSignedBy.trim()) return;
    setBusy(true);
    setMsg(null);
    setActionErr(null);
    try {
      const updated = await logisticsApi.recordDelivery(detail.id, {
        signedBy: podSignedBy.trim(),
        receiverDesignation: podDesignation.trim() || 'Receiving Manager',
        discrepancyStatus: podDiscrepancy,
      });
      setDetail(updated);
      setPodSignedBy('');
      setMsg(`Recorded Digital POD ${updated.pod?.podId || ''} for ${detail.id}.`);
      setReloadSeq((n) => n + 1);
    } catch (err: unknown) {
      setActionErr(formatMutationError(err, 'Unable to record Digital POD.'));
    } finally {
      setBusy(false);
    }
  };

  const columns: Column<ShipmentDto>[] = [
    {
      key: 'shipmentNumber',
      header: 'Shipment #',
      sortable: true,
      render: (row) => <span className="font-bold text-[var(--brand-purple)]">{row.shipmentNumber}</span>,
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
    { key: 'customerName', header: 'Consignee / Customer', sortable: true },
    { key: 'carrierName', header: 'Assigned Carrier', sortable: true },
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
      header: 'Truck Booking',
      render: (row) =>
        row.truckBookingApproved ? (
          <span className="text-emerald-700 font-semibold flex items-center gap-1 text-xs">
            <CheckCircle2 className="w-3.5 h-3.5" /> Approved
          </span>
        ) : (
          <Badge variant="orange" size="sm">Pending Lead</Badge>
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
          <Badge variant="green" size="sm" dot>Verified &amp; Signed</Badge>
        ) : row.podStatus === 'DISPUTED' ? (
          <Badge variant="red" size="sm" dot>Discrepancy</Badge>
        ) : (
          <Badge variant="blue" size="sm">In Transit</Badge>
        ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Logistics &amp; Dispatch</h1>
        {canCreateOrDeliver && (
          <Button
            variant={showNewShipment ? 'outline' : 'primary'}
            size="sm"
            icon={<Plus className="w-3.5 h-3.5" />}
            onClick={() => setShowNewShipment((v) => !v)}
          >
            {showNewShipment ? 'Cancel Dispatch' : 'Stage Dispatch'}
          </Button>
        )}
      </div>

      {detailError && <ApiErrorState error={detailError} compact />}

      {msg && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {actionErr && (
        <div className="py-2 px-3 bg-rose-50 border-l-4 border-rose-600 text-xs text-rose-800">
          {actionErr}
        </div>
      )}

      {/* Inline Stage Dispatch Form */}
      {showNewShipment && (
        <form
          onSubmit={handleCreateShipment}
          className="grid grid-cols-1 sm:grid-cols-4 gap-3 pb-4 border-b border-[var(--border-line)] text-xs items-end"
        >
          <label className="flex flex-col gap-1">
            <span className="font-semibold text-[var(--text-secondary)]">Confirmed Order</span>
            {confirmedOrders.length > 0 ? (
              <select
                value={newOrderId}
                onChange={(e) => setNewOrderId(e.target.value)}
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              >
                {confirmedOrders.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.orderNumber} — {o.customerName}
                  </option>
                ))}
              </select>
            ) : (
              <input
                value={newOrderId}
                onChange={(e) => setNewOrderId(e.target.value)}
                placeholder="SO-000889"
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
              />
            )}
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-semibold text-[var(--text-secondary)]">Vehicle Number</span>
            <input
              value={newVehicleNo}
              onChange={(e) => setNewVehicleNo(e.target.value)}
              className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="font-semibold text-[var(--text-secondary)]">Target ETA</span>
            <input
              type="date"
              value={newEta}
              onChange={(e) => setNewEta(e.target.value)}
              className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
            />
          </label>
          <Button type="submit" variant="primary" size="sm" loading={busy}>
            Create Shipment
          </Button>
        </form>
      )}

      {/* Inline Shipment / POD Inspector (Replaces Drawer Popup) */}
      {(detail || podDetail) && (
        <div className="flex flex-col gap-4 pb-5 border-b border-[var(--border-line)] text-xs">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <Truck className="w-4 h-4 text-[var(--brand-purple)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                {podDetail
                  ? `Digital POD: ${podDetail.podId}`
                  : `Shipment ${detail.id || detail.shipmentNumber} • Order ${detail.orderId || detail.orderNumber}`}
              </h2>
              {detail && (
                <Badge variant={detail.status === 'delivered' ? 'green' : 'blue'} size="sm">
                  {String(detail.status || '').toUpperCase()}
                </Badge>
              )}
            </div>
            <button
              type="button"
              onClick={() => {
                setDetail(null);
                setPodDetail(null);
              }}
              className="p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {detail && (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 py-2 border-y border-[var(--border-line)]">
                <div>
                  <span className="text-[var(--text-muted)] block">Carrier</span>
                  <span className="font-semibold">{detail.carrierName}</span>
                </div>
                <div>
                  <span className="text-[var(--text-muted)] block">Vehicle #</span>
                  <span className="font-mono font-semibold">{detail.vehicleNo || '—'}</span>
                </div>
                <div>
                  <span className="text-[var(--text-muted)] block">E-Way Bill</span>
                  <span className="font-mono font-semibold">{detail.eWayBillNumber}</span>
                </div>
                <div>
                  <span className="text-[var(--text-muted)] block">ETA</span>
                  <span className="font-mono font-semibold">{detail.eta || '—'}</span>
                </div>
              </div>

              {detail.trackingEvents && detail.trackingEvents.length > 0 && (
                <div className="flex flex-wrap gap-4 text-[11px]">
                  {detail.trackingEvents.map((ev: any, idx: number) => (
                    <span key={ev.event_id || idx} className="font-mono text-[var(--text-secondary)]">
                      {ev.event_type || ev.status} ({ev.location || ev.event_time})
                    </span>
                  ))}
                </div>
              )}

              {detail.pod ? (
                <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-emerald-900">
                  <strong>Digital POD Signed ({detail.pod.podId}):</strong> {detail.pod.signedBy} (
                  {detail.pod.receiverDesignation}) &bull; {detail.pod.receiverOrganisation} &bull; Discrepancy:{' '}
                  {detail.pod.discrepancyStatus}
                </div>
              ) : (
                <div className="flex flex-wrap items-end gap-3 pt-1">
                  {canApproveBooking && (detail.status === 'planned' || detail.status === 'pending_booking') && (
                    <Button
                      variant="primary"
                      size="sm"
                      icon={<Truck className="w-3.5 h-3.5" />}
                      loading={busy}
                      onClick={async () => {
                        setBusy(true);
                        setActionErr(null);
                        try {
                          await logisticsApi.approveBooking(detail.id);
                          setMsg(`Truck booking approved by Logistics Lead for ${detail.id}.`);
                          const refreshed = await logisticsApi.getShipment(detail.id);
                          setDetail(refreshed);
                          setReloadSeq((n) => n + 1);
                        } catch (e: unknown) {
                          setActionErr(formatMutationError(e, 'Unable to approve truck booking.'));
                        } finally {
                          setBusy(false);
                        }
                      }}
                    >
                      Approve Truck Booking (Logistics Lead)
                    </Button>
                  )}

                  {canCreateOrDeliver && (
                    <form onSubmit={handleRecordPod} className="flex flex-wrap items-end gap-2">
                      <label className="flex flex-col gap-1">
                        <span className="font-semibold text-[var(--text-secondary)]">Signed By (POD)</span>
                        <input
                          required
                          value={podSignedBy}
                          onChange={(e) => setPodSignedBy(e.target.value)}
                          placeholder="Receiver name"
                          className="px-2.5 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                        />
                      </label>
                      <label className="flex flex-col gap-1">
                        <span className="font-semibold text-[var(--text-secondary)]">Designation</span>
                        <input
                          value={podDesignation}
                          onChange={(e) => setPodDesignation(e.target.value)}
                          className="px-2.5 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                        />
                      </label>
                      <label className="flex flex-col gap-1">
                        <span className="font-semibold text-[var(--text-secondary)]">Delivery Verdict</span>
                        <select
                          value={podDiscrepancy}
                          onChange={(e) => setPodDiscrepancy(e.target.value as 'none' | 'shortage' | 'damaged')}
                          className="px-2.5 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                        >
                          <option value="none">Clean Delivery</option>
                          <option value="shortage">Shortage</option>
                          <option value="damaged">Damaged</option>
                        </select>
                      </label>
                      <Button type="submit" variant="primary" size="sm" loading={busy}>
                        Record Digital POD
                      </Button>
                    </form>
                  )}
                </div>
              )}
            </>
          )}

          {podDetail && !detail && (
            <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-emerald-900">
              <strong>{podDetail.receiverOrganisation}</strong> &bull; Signed by {podDetail.signedBy} (
              {podDetail.receiverDesignation}) &bull; Delivered: {podDetail.deliveredAt} &bull;{' '}
              {podDetail.discrepancyStatus}
            </div>
          )}
        </div>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
      ) : (
        <div className="flex flex-col gap-4">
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
        </div>
      )}
    </div>
  );
};
