import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { logisticsApi, ordersApi } from '@/services/api/supplyChainApi';
import type {
  OrderSummaryDto,
  RecordTrackingEventRequest,
  ResolvePodDisputeRequest,
  ShipmentDetailDto,
  ShipmentDto,
  SubmitPodRequest,
} from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  FileCheck2,
  MapPin,
  Plus,
  Send,
  Truck,
  X,
  XCircle,
} from 'lucide-react';

const STATUS_BADGE_VARIANT: Record<string, 'green' | 'blue' | 'orange' | 'red' | 'purple' | 'gray'> = {
  delivered: 'green',
  in_transit: 'blue',
  booked: 'purple',
  pending_booking: 'orange',
  planned: 'orange',
  failed_delivery: 'red',
  pod_disputed: 'red',
  cancelled: 'gray',
  rejected: 'red',
};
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
  const [detail, setDetail] = useState<ShipmentDetailDto | null>(null);
  const [podDetail, setPodDetail] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [detailError, setDetailError] = useState<ClassifiedApiError | null>(null);
  const [actionError, setActionError] = useState<ClassifiedApiError | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [reloadSeq, setReloadSeq] = useState(0);

  // Inline create shipment form
  const [showNewShipment, setShowNewShipment] = useState(false);
  const [newOrderId, setNewOrderId] = useState('');
  const [newCarrierId, setNewCarrierId] = useState('CAR-001');
  const [newOrderItemId, setNewOrderItemId] = useState('');
  const [newPackageQty, setNewPackageQty] = useState('');
  const [newPackageWeight, setNewPackageWeight] = useState('');
  const [newEta, setNewEta] = useState('2026-12-30');
  const [newVehicleNo, setNewVehicleNo] = useState('TN-01-SCM-4401');
  const [newEwbNo, setNewEwbNo] = useState('');

  // Inline inspector action forms
  const [dispatchVehicle, setDispatchVehicle] = useState('');
  const [dispatchDate, setDispatchDate] = useState('');
  const [dispatchLr, setDispatchLr] = useState('');
  const [dispatchLocation, setDispatchLocation] = useState('');

  const [trkLocation, setTrkLocation] = useState('');
  const [trkStatus, setTrkStatus] = useState<RecordTrackingEventRequest['status']>('in_transit');
  const [trkSource, setTrkSource] = useState('carrier_api');
  const [trkProvider, setTrkProvider] = useState('');
  const [trkEventTime, setTrkEventTime] = useState('');
  const [trkDedupeKey, setTrkDedupeKey] = useState('');

  const [failReason, setFailReason] = useState('');
  const [failLocation, setFailLocation] = useState('');
  const [cancelReason, setCancelReason] = useState('');

  const [podDocId, setPodDocId] = useState('');
  const [podSignedBy, setPodSignedBy] = useState('');
  const [podDesig, setPodDesig] = useState('Receiving Manager');
  const [podOrg, setPodOrg] = useState('');
  const [podDeliveredAt, setPodDeliveredAt] = useState('');
  const [podDiscrepancy, setPodDiscrepancy] = useState<SubmitPodRequest['discrepancyStatus']>('none');

  const [disputeOutcome, setDisputeOutcome] = useState<ResolvePodDisputeRequest['outcome']>('CLEARED');
  const [disputeReason, setDisputeReason] = useState('');

  const perms = currentUser.permissions;
  const hasPerm = (p: string) => perms.includes('system.all') || perms.includes(p);
  const canCreateShipment = hasPerm('shipment.create.request');
  const canApproveBooking = hasPerm('shipment.booking.approve');
  const canTrack = hasPerm('shipment.track');
  const canReviewPod = hasPerm('pod.review');
  const canResolveDispute = (hasPerm('pod.review') || hasPerm('exception.resolve')) && currentUser.role !== 'Auditor';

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
          if (active) {
            setDetail(d);
            setDispatchVehicle(d.vehicleNo || '');
          }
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

  const refreshDetailAndTable = async (shipmentId: string, successMsg: string) => {
    setMsg(successMsg);
    setActionError(null);
    setReloadSeq((n) => n + 1);
    try {
      const updated = await logisticsApi.getShipment(shipmentId);
      setDetail(updated);
      setDispatchVehicle(updated.vehicleNo || '');
    } catch {
      // Table refresh still proceeds
    }
  };

  const runMutation = async (fn: () => Promise<void>) => {
    setActionBusy(true);
    setActionError(null);
    try {
      await fn();
    } catch (err) {
      setActionError(classifyApiError(err, 'Logistics action failed.'));
    } finally {
      setActionBusy(false);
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
      key: 'status',
      header: 'Status',
      sortable: true,
      render: (row) => (
        <Badge variant={STATUS_BADGE_VARIANT[row.status] || 'gray'} size="sm" dot>
          {row.status}
        </Badge>
      ),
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
      header: 'Booking Approval',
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
          <Badge variant="red" size="sm" dot>Disputed</Badge>
        ) : (
          <Badge variant="gray" size="sm">Pending</Badge>
        ),
    },
  ];

  const statusLower = (detail?.status || '').toLowerCase();
  const canShowApprove = canApproveBooking && (statusLower === 'planned' || statusLower === 'pending_booking');
  const canShowCancel =
    canCreateShipment && (statusLower === 'planned' || statusLower === 'pending_booking' || statusLower === 'booked');
  const canShowDispatch = canTrack && statusLower === 'booked';
  const canShowTracking = canTrack && (statusLower === 'in_transit' || statusLower === 'failed_delivery');
  const canShowFailDelivery = canTrack && statusLower === 'in_transit';
  const canShowSubmitPod =
    canReviewPod && (statusLower === 'in_transit' || statusLower === 'failed_delivery') && !detail?.pod;
  const canShowResolveDispute =
    canResolveDispute && Boolean(detail?.pod && detail.pod.discrepancyStatus && detail.pod.discrepancyStatus !== 'none');

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Logistics &amp; Dispatch</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {totalCount.toLocaleString()} shipments in Plant {currentPlant} &bull; Booking, dispatch, tracking &amp; digital POD
          </p>
        </div>
        <div className="flex items-center gap-2">
          {canCreateShipment && (
            <Button
              variant={showNewShipment ? 'outline' : 'primary'}
              size="sm"
              icon={<Plus className="w-3.5 h-3.5" />}
              onClick={() => {
                setActionError(null);
                setShowNewShipment((v) => !v);
              }}
            >
              {showNewShipment ? 'Cancel Shipment' : 'Create Shipment'}
            </Button>
          )}
          <Badge variant="purple" dot>
            Specialist Agent: AGT-12 Active
          </Badge>
        </div>
      </div>

      {detailError && <ApiErrorState error={detailError} compact />}
      {actionError && <ApiErrorState error={actionError} compact />}

      {msg && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {/* Inline Create Outbound Shipment Form */}
      {showNewShipment && (
        <div className="flex flex-col gap-3 pb-4 border-b border-[var(--border-line)] text-xs">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-[var(--text-primary)]">
              Create Outbound Shipment (Plant {currentPlant})
            </h2>
            <button
              type="button"
              onClick={() => setShowNewShipment(false)}
              className="p-1 text-[var(--text-secondary)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 items-end">
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Order ID *</span>
              <input
                list="logistics-confirmed-orders"
                className="px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                placeholder="SO-000001"
                value={newOrderId}
                onChange={(e) => setNewOrderId(e.target.value)}
              />
              {confirmedOrders.length > 0 && (
                <datalist id="logistics-confirmed-orders">
                  {confirmedOrders.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.orderNumber} — {o.customerName}
                    </option>
                  ))}
                </datalist>
              )}
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Carrier ID *</span>
              <input
                className="px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                placeholder="CAR-001"
                value={newCarrierId}
                onChange={(e) => setNewCarrierId(e.target.value)}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Order Item ID *</span>
              <input
                className="px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                placeholder="ITM-000001"
                value={newOrderItemId}
                onChange={(e) => setNewOrderItemId(e.target.value)}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Package Quantity *</span>
              <input
                type="number"
                min={1}
                className="px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                placeholder="100"
                value={newPackageQty}
                onChange={(e) => setNewPackageQty(e.target.value)}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Weight (kg)</span>
              <input
                type="number"
                min={0}
                className="px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                placeholder="0"
                value={newPackageWeight}
                onChange={(e) => setNewPackageWeight(e.target.value)}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Vehicle No</span>
              <input
                className="px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                placeholder="TN01AB1234"
                value={newVehicleNo}
                onChange={(e) => setNewVehicleNo(e.target.value)}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Target ETA</span>
              <input
                type="date"
                className="px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                value={newEta}
                onChange={(e) => setNewEta(e.target.value)}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">E-Way Bill # (optional)</span>
              <input
                className="px-2.5 py-1.5 rounded border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                placeholder="Optional"
                value={newEwbNo}
                onChange={(e) => setNewEwbNo(e.target.value)}
              />
            </label>
          </div>
          <div>
            <Button
              variant="primary"
              size="sm"
              loading={actionBusy}
              disabled={actionBusy || !newOrderId.trim() || !newCarrierId.trim() || !newOrderItemId.trim() || !newPackageQty}
              onClick={() =>
                runMutation(async () => {
                  const res = await logisticsApi.createShipment({
                    orderId: newOrderId.trim(),
                    carrierId: newCarrierId.trim(),
                    packages: [
                      {
                        orderItemId: newOrderItemId.trim(),
                        quantity: Number(newPackageQty),
                        weight: newPackageWeight ? Number(newPackageWeight) : undefined,
                      },
                    ],
                    eta: newEta.trim() || undefined,
                    vehicleNo: newVehicleNo.trim() || undefined,
                    ewayBill: newEwbNo.trim() ? { ewbNo: newEwbNo.trim() } : undefined,
                  });
                  setShowNewShipment(false);
                  setNewOrderItemId('');
                  setNewPackageQty('');
                  setNewPackageWeight('');
                  setNewEwbNo('');
                  await refreshDetailAndTable(res.shipmentId, `Shipment ${res.shipmentId} created (pending booking).`);
                })
              }
            >
              Submit Shipment Request
            </Button>
          </div>
        </div>
      )}

      {/* Inline Shipment / POD Inspector (Replaces Drawer Popup) */}
      {(detail || podDetail) && (
        <div className="flex flex-col gap-4 pb-5 border-b border-[var(--border-line)] text-xs">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <Truck className="w-4 h-4 text-[var(--brand-purple)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                {podDetail && !detail
                  ? `Digital POD: ${podDetail.podId}`
                  : `Shipment ${detail?.id} • Order ${detail?.orderId}`}
              </h2>
              {detail && (
                <Badge variant={STATUS_BADGE_VARIANT[detail.status] || 'gray'} size="sm" dot>
                  {String(detail.status || '').toUpperCase()}
                </Badge>
              )}
            </div>
            <button
              type="button"
              onClick={() => {
                setDetail(null);
                setPodDetail(null);
                setActionError(null);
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
                  <span className="text-[var(--text-muted)] block">Carrier &amp; Booking</span>
                  <span className="font-semibold">
                    {detail.carrierName} &bull; {detail.truckBookingApproved ? 'Approved' : 'Pending Lead'}
                  </span>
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
                  <span className="text-[var(--text-muted)] block">Dispatch / ETA</span>
                  <span className="font-mono font-semibold">
                    {detail.dispatchDate || '—'} / {detail.eta || '—'}
                  </span>
                </div>
              </div>

              {/* Packages */}
              <div className="flex flex-col gap-1.5">
                <div className="font-bold text-[var(--text-primary)]">Packages ({detail.packages?.length || 0})</div>
                {detail.packages?.length ? (
                  <div className="flex flex-wrap gap-2">
                    {detail.packages.map((p) => (
                      <div
                        key={p.package_id}
                        className="px-2.5 py-1.5 border border-[var(--border-line)] font-mono text-[11px] flex gap-3"
                      >
                        <span>{p.package_id} • {p.product_id} ({p.order_item_id})</span>
                        <strong>{p.quantity} pcs</strong>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="text-[var(--text-muted)]">No package lines recorded.</div>
                )}
              </div>

              {/* Tracking Events */}
              <div className="flex flex-col gap-1.5">
                <div className="font-bold text-[var(--text-primary)]">
                  Tracking History ({detail.trackingEvents?.length || 0})
                </div>
                {detail.trackingEvents?.length ? (
                  <div className="flex flex-col gap-1 max-h-40 overflow-y-auto">
                    {detail.trackingEvents.map((ev) => (
                      <div
                        key={ev.event_id}
                        className="py-1.5 px-2.5 border border-[var(--border-line)] flex justify-between text-[11px]"
                      >
                        <span>
                          <strong className="uppercase">{ev.status}</strong> • {ev.location} ({ev.source})
                        </span>
                        <span className="font-mono text-[var(--text-muted)]">{ev.event_time}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="text-[var(--text-muted)]">No tracking events recorded yet.</div>
                )}
              </div>

              {/* POD Summary */}
              {detail.pod && (
                <div
                  className={`py-2 px-3 border-l-4 flex flex-col gap-1 ${
                    detail.pod.discrepancyStatus === 'none'
                      ? 'bg-emerald-50 border-emerald-600 text-emerald-900'
                      : 'bg-amber-50 border-amber-600 text-amber-900'
                  }`}
                >
                  <div className="font-bold">
                    Digital POD: {detail.pod.podId} ({detail.pod.discrepancyStatus === 'none' ? 'VERIFIED' : 'DISPUTED'})
                  </div>
                  <div>
                    Signed by {detail.pod.signedBy} ({detail.pod.receiverDesignation}, {detail.pod.receiverOrganisation})
                  </div>
                  <div className="text-[11px] font-mono">
                    Discrepancy: {detail.pod.discrepancyStatus} • Delivered {detail.pod.deliveredAt}
                  </div>
                </div>
              )}

              {/* Approve Booking */}
              {canShowApprove && (
                <div>
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={actionBusy}
                    icon={<Truck className="w-3.5 h-3.5" />}
                    onClick={() =>
                      runMutation(async () => {
                        await logisticsApi.approveBooking(detail.id);
                        await refreshDetailAndTable(detail.id, `Truck booking approved for ${detail.id}.`);
                      })
                    }
                  >
                    Approve Truck Booking (Logistics Lead)
                  </Button>
                </div>
              )}

              {/* Dispatch Shipment */}
              {canShowDispatch && (
                <div className="pt-2 border-t border-[var(--border-line)] flex flex-col gap-2">
                  <div className="font-bold flex items-center gap-1.5">
                    <Send className="w-3.5 h-3.5" /> Dispatch Shipment
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Vehicle No *"
                      value={dispatchVehicle}
                      onChange={(e) => setDispatchVehicle(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Date YYYY-MM-DD"
                      value={dispatchDate}
                      onChange={(e) => setDispatchDate(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="LR Number"
                      value={dispatchLr}
                      onChange={(e) => setDispatchLr(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Dock Location"
                      value={dispatchLocation}
                      onChange={(e) => setDispatchLocation(e.target.value)}
                    />
                  </div>
                  <div>
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={actionBusy || !dispatchVehicle.trim()}
                      onClick={() =>
                        runMutation(async () => {
                          await logisticsApi.dispatchShipment(detail.id, {
                            vehicleNo: dispatchVehicle.trim(),
                            dispatchDate: dispatchDate.trim() || undefined,
                            lrNumber: dispatchLr.trim() || undefined,
                            location: dispatchLocation.trim() || undefined,
                          });
                          await refreshDetailAndTable(detail.id, `Shipment ${detail.id} dispatched (in_transit).`);
                        })
                      }
                    >
                      Dispatch Shipment
                    </Button>
                  </div>
                </div>
              )}

              {/* Record Tracking Event */}
              {canShowTracking && (
                <div className="pt-2 border-t border-[var(--border-line)] flex flex-col gap-2">
                  <div className="font-bold flex items-center gap-1.5">
                    <MapPin className="w-3.5 h-3.5" /> Record Tracking Event
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Location *"
                      value={trkLocation}
                      onChange={(e) => setTrkLocation(e.target.value)}
                    />
                    <select
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      value={trkStatus}
                      onChange={(e) => setTrkStatus(e.target.value as RecordTrackingEventRequest['status'])}
                    >
                      <option value="in_transit">in_transit</option>
                      <option value="out_for_delivery">out_for_delivery</option>
                      <option value="arrived">arrived (GPS)</option>
                      <option value="delayed">delayed</option>
                      <option value="exception">exception</option>
                    </select>
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Source (e.g. carrier_api, gps)"
                      value={trkSource}
                      onChange={(e) => setTrkSource(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Provider *"
                      value={trkProvider}
                      onChange={(e) => setTrkProvider(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Event Time (YYYY-MM-DD HH:MM:SS) *"
                      value={trkEventTime}
                      onChange={(e) => setTrkEventTime(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Dedupe Key (optional)"
                      value={trkDedupeKey}
                      onChange={(e) => setTrkDedupeKey(e.target.value)}
                    />
                  </div>
                  <div>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={actionBusy || !trkLocation.trim() || !trkProvider.trim() || !trkEventTime.trim()}
                      onClick={() =>
                        runMutation(async () => {
                          await logisticsApi.recordTrackingEvent(detail.id, {
                            location: trkLocation.trim(),
                            status: trkStatus,
                            source: trkSource.trim() || 'manual',
                            provider: trkProvider.trim(),
                            eventTime: trkEventTime.trim(),
                            dedupeKey: trkDedupeKey.trim() || undefined,
                          });
                          await refreshDetailAndTable(detail.id, `Tracking event recorded for ${detail.id}.`);
                        })
                      }
                    >
                      Record Tracking Event
                    </Button>
                  </div>
                </div>
              )}

              {/* Submit POD */}
              {canShowSubmitPod && (
                <div className="pt-2 border-t border-[var(--border-line)] flex flex-col gap-2">
                  <div className="font-bold flex items-center gap-1.5">
                    <FileCheck2 className="w-3.5 h-3.5" /> Submit Digital POD
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="POD Document ID *"
                      value={podDocId}
                      onChange={(e) => setPodDocId(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Signed By *"
                      value={podSignedBy}
                      onChange={(e) => setPodSignedBy(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Receiver Designation *"
                      value={podDesig}
                      onChange={(e) => setPodDesig(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Receiver Organisation *"
                      value={podOrg}
                      onChange={(e) => setPodOrg(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Delivered At (YYYY-MM-DD HH:MM:SS) *"
                      value={podDeliveredAt}
                      onChange={(e) => setPodDeliveredAt(e.target.value)}
                    />
                    <select
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      value={podDiscrepancy}
                      onChange={(e) => setPodDiscrepancy(e.target.value as SubmitPodRequest['discrepancyStatus'])}
                    >
                      <option value="none">none (clean)</option>
                      <option value="damaged">damaged</option>
                      <option value="shortage">shortage</option>
                      <option value="wrong_item">wrong_item</option>
                      <option value="refused">refused</option>
                      <option value="disputed">disputed</option>
                    </select>
                  </div>
                  <div>
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={
                        actionBusy ||
                        !podDocId.trim() ||
                        !podSignedBy.trim() ||
                        !podDesig.trim() ||
                        !podOrg.trim() ||
                        !podDeliveredAt.trim()
                      }
                      onClick={() =>
                        runMutation(async () => {
                          const res = await logisticsApi.submitPod(detail.id, {
                            documentId: podDocId.trim(),
                            signedBy: podSignedBy.trim(),
                            receiverDesignation: podDesig.trim(),
                            receiverOrganisation: podOrg.trim(),
                            deliveredAt: podDeliveredAt.trim(),
                            discrepancyStatus: podDiscrepancy,
                          });
                          await refreshDetailAndTable(
                            detail.id,
                            `POD ${res.podId} submitted (${res.podStatus}; shipment ${res.shipmentStatus}).`
                          );
                        })
                      }
                    >
                      Submit Digital POD
                    </Button>
                  </div>
                </div>
              )}

              {/* Resolve POD Dispute */}
              {canShowResolveDispute && detail.pod && (
                <div className="pt-2 border-t border-amber-300 flex flex-col gap-2">
                  <div className="font-bold text-amber-900 flex items-center gap-1.5">
                    <AlertTriangle className="w-3.5 h-3.5" /> Resolve POD Dispute ({detail.pod.podId})
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <select
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      value={disputeOutcome}
                      onChange={(e) => setDisputeOutcome(e.target.value as ResolvePodDisputeRequest['outcome'])}
                    >
                      <option value="CLEARED">CLEARED (mark delivered)</option>
                      <option value="CONFIRMED_DISCREPANCY">CONFIRMED_DISCREPANCY</option>
                      <option value="REJECTED">REJECTED</option>
                    </select>
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Human resolution reason *"
                      value={disputeReason}
                      onChange={(e) => setDisputeReason(e.target.value)}
                    />
                  </div>
                  <div>
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={actionBusy || !disputeReason.trim()}
                      onClick={() =>
                        runMutation(async () => {
                          const res = await logisticsApi.resolvePodDispute(detail.pod!.podId, {
                            outcome: disputeOutcome,
                            reason: disputeReason.trim(),
                          });
                          await refreshDetailAndTable(
                            detail.id,
                            `POD dispute resolved (${res.outcome}; shipment ${res.shipmentStatus}).`
                          );
                        })
                      }
                    >
                      Resolve POD Dispute
                    </Button>
                  </div>
                </div>
              )}

              {/* Mark Delivery Failed */}
              {canShowFailDelivery && (
                <div className="pt-2 border-t border-[var(--border-line)] flex flex-col gap-2">
                  <div className="font-bold text-red-700 flex items-center gap-1.5">
                    <AlertTriangle className="w-3.5 h-3.5" /> Mark Delivery Failed
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Failure reason *"
                      value={failReason}
                      onChange={(e) => setFailReason(e.target.value)}
                    />
                    <input
                      className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Location (optional)"
                      value={failLocation}
                      onChange={(e) => setFailLocation(e.target.value)}
                    />
                  </div>
                  <div>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={actionBusy || !failReason.trim()}
                      onClick={() =>
                        runMutation(async () => {
                          await logisticsApi.failDelivery(detail.id, {
                            reason: failReason.trim(),
                            location: failLocation.trim() || undefined,
                          });
                          await refreshDetailAndTable(detail.id, `Shipment ${detail.id} marked failed_delivery.`);
                        })
                      }
                    >
                      Mark Delivery Failed
                    </Button>
                  </div>
                </div>
              )}

              {/* Cancel Shipment */}
              {canShowCancel && (
                <div className="pt-2 border-t border-[var(--border-line)] flex flex-col gap-2">
                  <div className="font-bold text-red-700 flex items-center gap-1.5">
                    <XCircle className="w-3.5 h-3.5" /> Cancel Pre-Dispatch Shipment
                  </div>
                  <div className="flex flex-wrap gap-2 items-center">
                    <input
                      className="flex-1 min-w-[220px] px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)]"
                      placeholder="Cancellation reason *"
                      value={cancelReason}
                      onChange={(e) => setCancelReason(e.target.value)}
                    />
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={actionBusy || !cancelReason.trim()}
                      onClick={() =>
                        runMutation(async () => {
                          await logisticsApi.cancelShipment(detail.id, { reason: cancelReason.trim() });
                          await refreshDetailAndTable(detail.id, `Shipment ${detail.id} cancelled.`);
                        })
                      }
                    >
                      Cancel Shipment
                    </Button>
                  </div>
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
              setDetailError(null);
              setActionError(null);
              try {
                const d = await logisticsApi.getShipment(row.id);
                setDetail(d);
                setDispatchVehicle(d.vehicleNo || '');
              } catch (err) {
                setDetailError(classifyApiError(err, `Unable to load shipment ${row.id}.`));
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
