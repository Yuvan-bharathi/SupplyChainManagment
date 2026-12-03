import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { inboundApi, inventoryApi } from '@/services/api/supplyChainApi';
import type {
  FinishedGoodStockDto,
  InventoryOverviewDto,
  RawMaterialStockDto,
} from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import {
  classifyApiError,
  formatMutationError,
  type ClassifiedApiError,
} from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  ArrowRightLeft,
  Boxes,
  CheckCircle2,
  ClipboardCheck,
  PackageCheck,
  Plus,
  RefreshCw,
  ShieldAlert,
  SlidersHorizontal,
} from 'lucide-react';

function fgStatusBadge(status: FinishedGoodStockDto['status']): 'green' | 'orange' | 'red' | 'neutral' {
  switch (status) {
    case 'READY':
      return 'green';
    case 'LOW_STOCK':
      return 'orange';
    case 'BUILD_NEEDED':
      return 'red';
    default:
      return 'neutral';
  }
}

function rmStatusBadge(status: RawMaterialStockDto['stockStatus']): 'green' | 'orange' | 'red' | 'neutral' {
  switch (status) {
    case 'HEALTHY':
      return 'green';
    case 'BELOW_REORDER':
    case 'QC_HOLD':
      return 'orange';
    case 'DEFICIT':
      return 'red';
    default:
      return 'neutral';
  }
}

export const InventoryView: React.FC = () => {
  const { currentPlant, currentUser } = useAuth();
  const [overview, setOverview] = useState<InventoryOverviewDto | null>(null);
  const [deductSafetyStock, setDeductSafetyStock] = useState(true);
  const [fgFilter, setFgFilter] = useState<string>('ALL');
  const [rmFilter, setRmFilter] = useState<string>('ALL');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [showAddForm, setShowAddForm] = useState(false);

  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  // Add Inventory Item Form state (stores directly in DB)
  const [addType, setAddType] = useState<'raw_material' | 'finished_good'>('raw_material');
  const [addRmMode, setAddRmMode] = useState<'new' | 'existing'>('new');
  const [addExistingMatId, setAddExistingMatId] = useState('MAT-0001');
  const [addMatCode, setAddMatCode] = useState('');
  const [addMatName, setAddMatName] = useState('');
  const [addMatClass, setAddMatClass] = useState('electronics');
  const [addMatUnit, setAddMatUnit] = useState('PC');
  const [addStdCost, setAddStdCost] = useState(500);
  const [addLocationId, setAddLocationId] = useState('LOC-W01-ESD');
  const [addQty, setAddQty] = useState(500);
  const [addSafetyStock, setAddSafetyStock] = useState(100);
  const [addReorderPoint, setAddReorderPoint] = useState(250);
  const [addQcHoldQty, setAddQcHoldQty] = useState(0);
  const [addSku, setAddSku] = useState('');
  const [addProdName, setAddProdName] = useState('');
  const [addUnitPrice, setAddUnitPrice] = useState(14999);
  const [addReference, setAddReference] = useState('MANUAL-ENTRY');

  // Inline Workflow inputs
  const [fgReceiveProductId, setFgReceiveProductId] = useState('PRD-001');
  const [fgReceiveQty, setFgReceiveQty] = useState(500);
  const [fgReceiveRef, setFgReceiveRef] = useState('FG-PUTAWAY');

  const [ccType, setCcType] = useState<'raw_material' | 'finished_good'>('raw_material');
  const [ccItemId, setCcItemId] = useState('MAT-0001');
  const [ccCountedQty, setCcCountedQty] = useState('');

  const [trMaterialId, setTrMaterialId] = useState('MAT-0001');
  const [trToPlant, setTrToPlant] = useState('P02');
  const [trQty, setTrQty] = useState(500);

  const loadOverview = async (keepFeedback = false) => {
    setLoading(true);
    setLoadError(null);
    if (!keepFeedback) {
      setActionSuccess(null);
      setActionError(null);
    }
    try {
      const data = await inventoryApi.getOverview(currentPlant, deductSafetyStock);
      setOverview(data);
      if (data.finishedGoods.length > 0 && !data.finishedGoods.some((g) => g.productId === fgReceiveProductId)) {
        setFgReceiveProductId(data.finishedGoods[0].productId);
      }
      if (data.rawMaterials.length > 0 && !data.rawMaterials.some((m) => m.materialId === trMaterialId)) {
        setTrMaterialId(data.rawMaterials[0].materialId);
      }
      setAddLocationId(currentPlant === 'P02' ? 'LOC-W03-ESD' : 'LOC-W01-ESD');
      setTrToPlant(currentPlant === 'P02' ? 'P01' : 'P02');
    } catch (err: unknown) {
      setOverview(null);
      setLoadError(classifyApiError(err, 'Unable to load inventory overview.'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadOverview(false);
  }, [currentPlant, deductSafetyStock]);

  const canManageWorkflow =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('inventory.transfer.propose');

  const runWorkflowAction = async (
    key: string,
    payload: Parameters<typeof inventoryApi.workflowAction>[0]
  ) => {
    setBusyKey(key);
    setActionSuccess(null);
    setActionError(null);
    try {
      const res = await inventoryApi.workflowAction({
        ...payload,
        plantId: currentPlant,
      });
      if (res.overview) {
        setOverview(res.overview);
      } else {
        await loadOverview(true);
      }
      setActionSuccess(res.message);
      return true;
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to complete inventory action.'));
      return false;
    } finally {
      setBusyKey(null);
    }
  };

  const handleReleaseGrn = async (grnId: string) => {
    setBusyKey(`grn-${grnId}`);
    setActionSuccess(null);
    setActionError(null);
    try {
      await inboundApi.releaseQuarantine(grnId);
      await loadOverview(true);
      setActionSuccess(`Released QC hold for ${grnId} into raw material stock`);
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to release GRN QC hold.'));
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateTransfer = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyKey('create-transfer');
    setActionSuccess(null);
    setActionError(null);
    try {
      await inventoryApi.createTransfer({
        materialId: trMaterialId,
        fromPlant: currentPlant,
        toPlant: trToPlant,
        quantity: trQty,
      });
      await loadOverview(true);
      setActionSuccess(
        `Created transfer proposal for ${trQty.toLocaleString()} ${trMaterialId} (${currentPlant} -> ${trToPlant})`
      );
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to create plant transfer.'));
    } finally {
      setBusyKey(null);
    }
  };

  const handleExecuteTransfer = async (transferId: string) => {
    setBusyKey(`exec-${transferId}`);
    setActionSuccess(null);
    setActionError(null);
    try {
      await inventoryApi.requestTransferExecution(transferId);
      await loadOverview(true);
      setActionSuccess(`Requested execution for ${transferId}`);
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to request transfer execution.'));
    } finally {
      setBusyKey(null);
    }
  };

  const fgColumns: Column<FinishedGoodStockDto>[] = [
    {
      key: 'productId',
      header: 'SKU / Product',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-bold text-[var(--brand-purple)]">{row.sku}</span>
          <span className="text-xs text-[var(--text-primary)]">{row.name}</span>
        </div>
      ),
    },
    {
      key: 'warehouseId',
      header: 'Warehouse',
      render: (row) => (
        <span className="font-mono text-xs text-[var(--text-secondary)]">
          {row.warehouseId} &bull; {row.zone}
        </span>
      ),
    },
    {
      key: 'readyUnits',
      header: 'Ready Finished Goods',
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs font-bold text-[var(--text-primary)]">
          {row.readyUnits.toLocaleString()} PC
        </span>
      ),
    },
    {
      key: 'inProductionUnits',
      header: 'In Production',
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs text-[var(--brand-blue)]">
          {row.inProductionUnits.toLocaleString()} PC
        </span>
      ),
    },
    {
      key: 'committedUnits',
      header: 'Committed Orders',
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs text-[var(--text-secondary)]">
          {row.committedUnits.toLocaleString()} PC
        </span>
      ),
    },
    {
      key: 'dispatchedUnits',
      header: 'Dispatched',
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs text-[var(--text-muted)]">
          {row.dispatchedUnits.toLocaleString()} PC
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (row) => (
        <Badge variant={fgStatusBadge(row.status)} size="sm">
          {row.status.replace('_', ' ')}
        </Badge>
      ),
    },
  ];

  const rmColumns: Column<RawMaterialStockDto>[] = [
    {
      key: 'materialId',
      header: 'Material / Code',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-bold text-[var(--brand-purple)]">
            {row.materialId} ({row.materialCode})
          </span>
          <span className="text-xs text-[var(--text-primary)]">{row.materialName}</span>
          <span className="text-[10px] text-[var(--text-muted)] uppercase">
            {row.category} &bull; {row.warehouseId}
          </span>
        </div>
      ),
    },
    {
      key: 'grossPhysicalOnHand',
      header: 'On-Hand',
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs font-semibold">
          {row.buckets.grossPhysicalOnHand.toLocaleString()} {row.unit}
        </span>
      ),
    },
    {
      key: 'committed',
      header: 'Alloc + Rsv',
      render: (row) => (
        <span className="font-mono text-xs text-[var(--text-secondary)]">
          {(row.buckets.allocated + row.buckets.reserved).toLocaleString()}
        </span>
      ),
    },
    {
      key: 'qcHoldAndBlocked',
      header: 'QC Hold / Blocked',
      render: (row) => (
        <span
          className={`font-mono text-xs ${
            row.qcHoldAndBlocked > 0 ? 'text-amber-700 font-bold' : 'text-[var(--text-muted)]'
          }`}
        >
          {row.qcHoldAndBlocked.toLocaleString()}
        </span>
      ),
    },
    {
      key: 'reorderPoint',
      header: 'Safety / Reorder',
      render: (row) => (
        <span className="font-mono text-xs text-[var(--text-muted)]">
          {row.buckets.safetyStock.toLocaleString()} / {row.reorderPoint.toLocaleString()}
        </span>
      ),
    },
    {
      key: 'currentNetAvailable',
      header: 'Net Available',
      sortable: true,
      render: (row) => (
        <span
          className={`font-mono text-xs font-bold ${
            row.currentNetAvailable < 0 ? 'text-rose-700' : 'text-emerald-700'
          }`}
        >
          {row.currentNetAvailable.toLocaleString()} {row.unit}
        </span>
      ),
    },
    {
      key: 'stockStatus',
      header: 'Status',
      render: (row) => (
        <Badge variant={rmStatusBadge(row.stockStatus)} size="sm">
          {row.stockStatus.replace('_', ' ')}
        </Badge>
      ),
    },
  ];

  const filteredFg = (overview?.finishedGoods || []).filter((g) =>
    fgFilter === 'ALL' ? true : g.status === fgFilter
  );
  const filteredRm = (overview?.rawMaterials || []).filter((m) =>
    rmFilter === 'ALL' ? true : m.stockStatus === rmFilter
  );

  const selectedCcSystemQty =
    ccType === 'finished_good'
      ? overview?.finishedGoods.find((g) => g.productId === ccItemId)?.readyUnits ?? 0
      : overview?.rawMaterials.find((m) => m.materialId === ccItemId)?.buckets.grossPhysicalOnHand ?? 0;

  return (
    <div className="flex flex-col gap-8">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Inventory Management</h1>
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--brand-purple)]" />
            <span className="text-[var(--text-secondary)]">Safety Stock:</span>
            <button
              type="button"
              onClick={() => setDeductSafetyStock((v) => !v)}
              className={`px-2 py-0.5 font-bold cursor-pointer ${
                deductSafetyStock
                  ? 'bg-[var(--brand-purple)] text-white'
                  : 'bg-[var(--muted-fill)] text-[var(--text-muted)]'
              }`}
            >
              {deductSafetyStock ? 'ON' : 'OFF'}
            </button>
          </div>
          <Button
            variant="outline"
            size="sm"
            icon={<RefreshCw className="w-3.5 h-3.5" />}
            onClick={() => loadOverview(false)}
          >
            Refresh
          </Button>
          {canManageWorkflow && (
            <Button
              variant={showAddForm ? 'outline' : 'primary'}
              size="sm"
              icon={<Plus className="w-3.5 h-3.5" />}
              onClick={() => setShowAddForm((v) => !v)}
            >
              {showAddForm ? 'Close Form' : 'Add Inventory Item'}
            </Button>
          )}
        </div>
      </div>

      {/* Feedback Banners */}
      {actionSuccess && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionSuccess}</span>
        </div>
      )}

      {actionError && (
        <div className="py-2 px-3 bg-rose-50 border-l-4 border-rose-600 text-rose-800 text-xs">
          {actionError}
        </div>
      )}

      {/* Flat Finished Goods vs Raw Materials Summary Strip */}
      {overview && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6 py-3 border-y border-[var(--border-line)] text-xs">
          <div>
            <div className="text-[var(--text-secondary)] font-semibold uppercase text-[11px]">
              Finished Goods ({overview.finishedGoodsWarehouse})
            </div>
            <div className="mt-1 flex items-baseline gap-2">
              <span className="text-lg font-bold text-[var(--text-primary)] font-mono">
                {overview.totals.finishedGoodsSkus} SKUs
              </span>
              <span className="text-[var(--text-secondary)] font-mono">
                &bull; {overview.totals.finishedGoodsReadyUnits.toLocaleString()} ready
              </span>
            </div>
            <div className="text-[11px] text-[var(--text-muted)] font-mono mt-0.5">
              In Production: {overview.totals.finishedGoodsInProduction.toLocaleString()} &bull; Committed:{' '}
              {overview.totals.finishedGoodsCommitted.toLocaleString()}
            </div>
          </div>

          <div>
            <div className="text-[var(--text-secondary)] font-semibold uppercase text-[11px]">
              Raw Materials ({overview.rawMaterialWarehouse})
            </div>
            <div className="mt-1 flex items-baseline gap-2">
              <span className="text-lg font-bold text-[var(--text-primary)] font-mono">
                {overview.totals.rawMaterialCount} Materials
              </span>
              <span className="text-[var(--text-secondary)] font-mono">
                &bull; {overview.totals.rawMaterialOnHandUnits.toLocaleString()} on-hand
              </span>
            </div>
            <div className="text-[11px] text-[var(--text-muted)] font-mono mt-0.5">
              Net Available: {overview.totals.rawMaterialNetAvailableUnits.toLocaleString()} &bull; Below Reorder:{' '}
              {overview.totals.rawMaterialLowCount}
            </div>
          </div>

          <div>
            <div className="text-[var(--text-secondary)] font-semibold uppercase text-[11px]">
              Inventory Workflow Queue
            </div>
            <div className="mt-1 flex items-baseline gap-3 font-mono">
              <span className="text-sm font-bold text-amber-700">
                QC Hold: {overview.totals.rawMaterialQcHoldUnits.toLocaleString()}
              </span>
              <span className="text-sm font-bold text-rose-700">
                Shortages: {overview.totals.openShortagesCount}
              </span>
              <span className="text-sm font-bold text-[var(--brand-blue)]">
                Transfers: {overview.totals.pendingTransfersCount}
              </span>
            </div>
          </div>
        </div>
      )}

      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => loadOverview(false)} />
      ) : loading && !overview ? (
        <div className="h-48 animate-pulse border-b border-[var(--border-line)]" />
      ) : (
        overview && (
          <>
            {/* Inline DB Entry Form (Expandable right at top of page) */}
            {showAddForm && canManageWorkflow && (
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  const ok = await runWorkflowAction('add-item', {
                    action: 'ADD_INVENTORY_ITEM',
                    itemType: addType,
                    materialId:
                      addType === 'raw_material' && addRmMode === 'existing'
                        ? addExistingMatId
                        : undefined,
                    code: addMatCode.trim() || undefined,
                    name:
                      addType === 'finished_good'
                        ? addProdName.trim()
                        : addMatName.trim() || undefined,
                    sku: addType === 'finished_good' ? addSku.trim() : undefined,
                    materialClass: addMatClass,
                    unit: addMatUnit,
                    standardCost: addStdCost,
                    unitPrice: addUnitPrice,
                    locationId: addLocationId,
                    quantity: addQty,
                    safetyStock: addSafetyStock,
                    reorderPoint: addReorderPoint,
                    qcHoldQty: addQcHoldQty,
                    reference: addReference.trim() || 'MANUAL-ENTRY',
                  });
                  if (ok) {
                    setAddMatCode('');
                    setAddMatName('');
                    setAddSku('');
                    setAddProdName('');
                    setShowAddForm(false);
                  }
                }}
                className="flex flex-col gap-4 pb-6 border-b border-[var(--border-line)] text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-sm font-bold text-[var(--text-primary)]">
                    Add Inventory Item / Stock to DB
                  </h2>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 max-w-3xl">
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Item Category</span>
                    <select
                      value={addType}
                      onChange={(e) => setAddType(e.target.value as 'raw_material' | 'finished_good')}
                      className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-semibold"
                    >
                      <option value="raw_material">Raw Material ({overview.rawMaterialWarehouse})</option>
                      <option value="finished_good">Finished Good ({overview.finishedGoodsWarehouse})</option>
                    </select>
                  </label>

                  {addType === 'raw_material' && (
                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Entry Mode</span>
                      <select
                        value={addRmMode}
                        onChange={(e) => setAddRmMode(e.target.value as 'new' | 'existing')}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                      >
                        <option value="new">New Raw Material + Stock</option>
                        <option value="existing">Add Stock to Existing Material</option>
                      </select>
                    </label>
                  )}
                </div>

                {addType === 'raw_material' && addRmMode === 'existing' && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 max-w-3xl">
                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Existing Material</span>
                      <select
                        value={addExistingMatId}
                        onChange={(e) => setAddExistingMatId(e.target.value)}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                      >
                        {overview.rawMaterials.map((m) => (
                          <option key={m.materialId} value={m.materialId}>
                            {m.materialId} ({m.materialCode}) — {m.materialName}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Warehouse Bin</span>
                      <select
                        value={addLocationId}
                        onChange={(e) => setAddLocationId(e.target.value)}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                      >
                        {(overview.storageLocations || [])
                          .filter((l) => l.warehouseId === overview.rawMaterialWarehouse)
                          .map((l) => (
                            <option key={l.locationId} value={l.locationId}>
                              {l.locationId} ({l.zone} &bull; {l.bin})
                            </option>
                          ))}
                      </select>
                    </label>
                  </div>
                )}

                {addType === 'raw_material' && addRmMode === 'new' && (
                  <div className="grid grid-cols-1 sm:grid-cols-4 gap-3 max-w-4xl">
                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Material Code</span>
                      <input
                        type="text"
                        required
                        value={addMatCode}
                        onChange={(e) => setAddMatCode(e.target.value)}
                        placeholder="e.g. MAT-CAP22"
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>

                    <label className="flex flex-col gap-1 sm:col-span-2">
                      <span className="font-semibold text-[var(--text-secondary)]">Material Name</span>
                      <input
                        type="text"
                        required
                        value={addMatName}
                        onChange={(e) => setAddMatName(e.target.value)}
                        placeholder="e.g. 22uF Ceramic Capacitor"
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                      />
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Class</span>
                      <select
                        value={addMatClass}
                        onChange={(e) => setAddMatClass(e.target.value)}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                      >
                        <option value="electronics">Electronics</option>
                        <option value="mechanical">Mechanical</option>
                        <option value="chemical">Chemical</option>
                        <option value="packaging">Packaging</option>
                      </select>
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Unit</span>
                      <select
                        value={addMatUnit}
                        onChange={(e) => setAddMatUnit(e.target.value)}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                      >
                        <option value="PC">PC</option>
                        <option value="KG">KG</option>
                        <option value="MTR">MTR</option>
                        <option value="LTR">LTR</option>
                      </select>
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Std Cost (INR)</span>
                      <input
                        type="number"
                        min={1}
                        required
                        value={addStdCost}
                        onChange={(e) => setAddStdCost(Number(e.target.value))}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>

                    <label className="flex flex-col gap-1 sm:col-span-2">
                      <span className="font-semibold text-[var(--text-secondary)]">Warehouse Location</span>
                      <select
                        value={addLocationId}
                        onChange={(e) => setAddLocationId(e.target.value)}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                      >
                        {(overview.storageLocations || [])
                          .filter((l) => l.warehouseId === overview.rawMaterialWarehouse)
                          .map((l) => (
                            <option key={l.locationId} value={l.locationId}>
                              {l.locationId} ({l.zone} &bull; {l.bin})
                            </option>
                          ))}
                      </select>
                    </label>
                  </div>
                )}

                {addType === 'raw_material' && (
                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 max-w-4xl">
                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Quantity On-Hand</span>
                      <input
                        type="number"
                        min={0}
                        required
                        value={addQty}
                        onChange={(e) => setAddQty(Number(e.target.value))}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">QC Hold Qty</span>
                      <input
                        type="number"
                        min={0}
                        value={addQcHoldQty}
                        onChange={(e) => setAddQcHoldQty(Number(e.target.value))}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>

                    {addRmMode === 'new' && (
                      <>
                        <label className="flex flex-col gap-1">
                          <span className="font-semibold text-[var(--text-secondary)]">Safety Stock</span>
                          <input
                            type="number"
                            min={0}
                            value={addSafetyStock}
                            onChange={(e) => setAddSafetyStock(Number(e.target.value))}
                            className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                          />
                        </label>

                        <label className="flex flex-col gap-1">
                          <span className="font-semibold text-[var(--text-secondary)]">Reorder Point</span>
                          <input
                            type="number"
                            min={0}
                            value={addReorderPoint}
                            onChange={(e) => setAddReorderPoint(Number(e.target.value))}
                            className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                          />
                        </label>
                      </>
                    )}

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Reference</span>
                      <input
                        type="text"
                        value={addReference}
                        onChange={(e) => setAddReference(e.target.value)}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>
                  </div>
                )}

                {addType === 'finished_good' && (
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 max-w-4xl">
                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">SKU Code</span>
                      <input
                        type="text"
                        required
                        value={addSku}
                        onChange={(e) => setAddSku(e.target.value)}
                        placeholder="e.g. OX1-512-TIT"
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>

                    <label className="flex flex-col gap-1 sm:col-span-2">
                      <span className="font-semibold text-[var(--text-secondary)]">Product Name</span>
                      <input
                        type="text"
                        required
                        value={addProdName}
                        onChange={(e) => setAddProdName(e.target.value)}
                        placeholder="e.g. Orion X1 5G 512GB Titan"
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                      />
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Unit Price (INR)</span>
                      <input
                        type="number"
                        min={1}
                        required
                        value={addUnitPrice}
                        onChange={(e) => setAddUnitPrice(Number(e.target.value))}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">
                        Ready Quantity ({overview.finishedGoodsWarehouse})
                      </span>
                      <input
                        type="number"
                        min={0}
                        required
                        value={addQty}
                        onChange={(e) => setAddQty(Number(e.target.value))}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="font-semibold text-[var(--text-secondary)]">Reference / Batch</span>
                      <input
                        type="text"
                        value={addReference}
                        onChange={(e) => setAddReference(e.target.value)}
                        className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                      />
                    </label>
                  </div>
                )}

                <div className="flex justify-end gap-2 max-w-4xl">
                  <Button type="button" variant="outline" size="sm" onClick={() => setShowAddForm(false)}>
                    Cancel
                  </Button>
                  <Button type="submit" variant="primary" size="sm" loading={busyKey === 'add-item'}>
                    Save to DB
                  </Button>
                </div>
              </form>
            )}

            {/* SECTION 1: Finished Goods */}
            <section className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-2">
                <div className="flex items-center gap-2">
                  <PackageCheck className="w-4 h-4 text-[var(--brand-purple)]" />
                  <h2 className="text-sm font-bold text-[var(--text-primary)]">
                    Finished Goods ({overview.finishedGoods.length} SKUs &bull; {overview.totals.finishedGoodsReadyUnits.toLocaleString()} Ready in {overview.finishedGoodsWarehouse})
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {[
                    { id: 'ALL', label: 'All' },
                    { id: 'READY', label: 'Ready' },
                    { id: 'LOW_STOCK', label: 'Low Stock' },
                    { id: 'BUILD_NEEDED', label: 'Build Needed' },
                  ].map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      onClick={() => setFgFilter(f.id)}
                      className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border cursor-pointer ${
                        fgFilter === f.id
                          ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                          : 'text-[var(--text-secondary)] border-[var(--border-line)]'
                      }`}
                    >
                      {f.label}
                    </button>
                  ))}
                </div>
              </div>

              <DataTable
                data={filteredFg}
                columns={fgColumns}
                loading={loading}
                pageSize={8}
                keyExtractor={(item) => item.productId}
              />
            </section>

            {/* SECTION 2: Raw Materials */}
            <section className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-2">
                <div className="flex items-center gap-2">
                  <Boxes className="w-4 h-4 text-[var(--brand-purple)]" />
                  <h2 className="text-sm font-bold text-[var(--text-primary)]">
                    Raw Materials ({overview.rawMaterials.length} Materials &bull; {overview.totals.rawMaterialNetAvailableUnits.toLocaleString()} Net Available in {overview.rawMaterialWarehouse})
                  </h2>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {[
                    { id: 'ALL', label: 'All' },
                    { id: 'HEALTHY', label: 'Healthy' },
                    { id: 'BELOW_REORDER', label: 'Below Reorder' },
                    { id: 'DEFICIT', label: 'Deficit' },
                    { id: 'QC_HOLD', label: 'QC Hold' },
                  ].map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      onClick={() => setRmFilter(f.id)}
                      className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border cursor-pointer ${
                        rmFilter === f.id
                          ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                          : 'text-[var(--text-secondary)] border-[var(--border-line)]'
                      }`}
                    >
                      {f.label}
                    </button>
                  ))}
                </div>
              </div>

              <DataTable
                data={filteredRm}
                columns={rmColumns}
                loading={loading}
                pageSize={8}
                keyExtractor={(item) => `${item.plantId}-${item.materialId}`}
              />
            </section>

            {/* SECTION 3: Workflow Step 1 — Receiving & Put-Away */}
            <section className="flex flex-col gap-3 text-xs">
              <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
                <CheckCircle2 className="w-4 h-4 text-[var(--brand-purple)]" />
                <h2 className="text-sm font-bold text-[var(--text-primary)]">
                  1. Receiving &amp; Put-Away ({overview.workflow.receivingGrns.length} GRNs)
                </h2>
              </div>

              {canManageWorkflow && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    runWorkflowAction('receive-fg', {
                      action: 'RECEIVE_FG',
                      productId: fgReceiveProductId,
                      quantity: fgReceiveQty,
                      reference: fgReceiveRef,
                    });
                  }}
                  className="pb-3 border-b border-[var(--border-line)] flex flex-wrap items-end gap-3"
                >
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">
                      Put-Away Finished Good ({overview.finishedGoodsWarehouse})
                    </span>
                    <select
                      value={fgReceiveProductId}
                      onChange={(e) => setFgReceiveProductId(e.target.value)}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    >
                      {overview.finishedGoods.map((g) => (
                        <option key={g.productId} value={g.productId}>
                          {g.sku} — {g.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Units</span>
                    <input
                      type="number"
                      min={1}
                      required
                      value={fgReceiveQty}
                      onChange={(e) => setFgReceiveQty(Number(e.target.value))}
                      className="w-24 px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                    />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Ref / Work Order</span>
                    <input
                      type="text"
                      value={fgReceiveRef}
                      onChange={(e) => setFgReceiveRef(e.target.value)}
                      className="w-32 px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                    />
                  </label>
                  <Button type="submit" variant="primary" size="sm" loading={busyKey === 'receive-fg'}>
                    Put Away Finished Good
                  </Button>
                </form>
              )}

              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {overview.workflow.receivingGrns.slice(0, 6).map((g) => (
                  <div key={g.id} className="py-2 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <span className="font-mono font-bold text-[var(--brand-purple)]">{g.grnNumber}</span>
                      <span className="text-[var(--text-primary)]">{g.supplierName}</span>
                      <span className="font-mono text-[var(--text-muted)]">PO: {g.poNumber}</span>
                    </div>
                    <div className="flex items-center gap-3">
                      <span className="font-mono">{g.receivedQty.toLocaleString()} units</span>
                      <Badge
                        variant={
                          g.qmsDisposition === 'PASS'
                            ? 'green'
                            : g.qmsDisposition === 'QUARANTINE'
                            ? 'orange'
                            : 'red'
                        }
                        size="sm"
                      >
                        {g.quarantineReleased ? 'RELEASED' : g.qmsDisposition}
                      </Badge>
                      {g.qmsDisposition === 'QUARANTINE' && !g.quarantineReleased && (
                        <Button
                          variant="outline"
                          size="sm"
                          loading={busyKey === `grn-${g.id}`}
                          onClick={() => handleReleaseGrn(g.id)}
                        >
                          Release QMS
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </section>

            {/* SECTION 4: Workflow Step 2 — QC Hold & Cycle Count */}
            <section className="flex flex-col gap-3 text-xs">
              <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
                <ClipboardCheck className="w-4 h-4 text-[var(--brand-purple)]" />
                <h2 className="text-sm font-bold text-[var(--text-primary)]">
                  2. QC Hold Release &amp; Cycle Count ({overview.workflow.qcHeldMaterials.length} Held &bull; {overview.workflow.cycleCounts.length} Counts)
                </h2>
              </div>

              {canManageWorkflow && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    runWorkflowAction('cycle-count', {
                      action: 'CYCLE_COUNT',
                      itemType: ccType,
                      itemId: ccItemId,
                      countedQty: Number(ccCountedQty),
                    });
                  }}
                  className="pb-3 border-b border-[var(--border-line)] flex flex-wrap items-end gap-3"
                >
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Category</span>
                    <select
                      value={ccType}
                      onChange={(e) => {
                        const next = e.target.value as 'raw_material' | 'finished_good';
                        setCcType(next);
                        setCcItemId(
                          next === 'finished_good'
                            ? overview.finishedGoods[0]?.productId || 'PRD-001'
                            : overview.rawMaterials[0]?.materialId || 'MAT-0001'
                        );
                        setCcCountedQty('');
                      }}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    >
                      <option value="raw_material">Raw Material</option>
                      <option value="finished_good">Finished Good</option>
                    </select>
                  </label>

                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Item</span>
                    <select
                      value={ccItemId}
                      onChange={(e) => setCcItemId(e.target.value)}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    >
                      {ccType === 'finished_good'
                        ? overview.finishedGoods.map((g) => (
                            <option key={g.productId} value={g.productId}>
                              {g.sku} — {g.name}
                            </option>
                          ))
                        : overview.rawMaterials.map((m) => (
                            <option key={m.materialId} value={m.materialId}>
                              {m.materialId} — {m.materialName}
                            </option>
                          ))}
                    </select>
                  </label>

                  <div className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">System Qty</span>
                    <span className="px-2 py-1.5 font-mono font-bold text-[var(--text-primary)]">
                      {selectedCcSystemQty.toLocaleString()}
                    </span>
                  </div>

                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Counted Qty</span>
                    <input
                      type="number"
                      min={0}
                      required
                      value={ccCountedQty}
                      onChange={(e) => setCcCountedQty(e.target.value)}
                      placeholder="Physical qty"
                      className="w-28 px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                    />
                  </label>

                  <Button type="submit" variant="primary" size="sm" loading={busyKey === 'cycle-count'}>
                    Record Cycle Count
                  </Button>
                </form>
              )}

              {overview.workflow.qcHeldMaterials.length > 0 && (
                <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                  {overview.workflow.qcHeldMaterials.map((rm) => (
                    <div key={rm.materialId} className="py-2 flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-3">
                        <span className="font-mono font-bold text-[var(--brand-purple)]">{rm.materialId}</span>
                        <span>{rm.materialName}</span>
                      </div>
                      <div className="flex items-center gap-3 font-mono">
                        <span className="text-amber-700 font-bold">
                          Held: {rm.qcHoldAndBlocked.toLocaleString()} {rm.unit}
                        </span>
                        {canManageWorkflow && (
                          <Button
                            variant="outline"
                            size="sm"
                            loading={busyKey === `qc-${rm.materialId}`}
                            onClick={() =>
                              runWorkflowAction(`qc-${rm.materialId}`, {
                                action: 'RELEASE_QC_HOLD',
                                materialId: rm.materialId,
                              })
                            }
                          >
                            Release Hold
                          </Button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {overview.workflow.cycleCounts.slice(0, 5).map((c) => (
                  <div key={c.countId} className="py-2 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <span className="font-mono font-bold text-[var(--brand-purple)]">{c.countId}</span>
                      <span>{c.materialName}</span>
                      <span className="font-mono text-[var(--text-muted)]">{c.locationId}</span>
                    </div>
                    <div className="flex items-center gap-4 font-mono">
                      <span>Sys: {c.systemQty.toLocaleString()}</span>
                      <span>Count: {c.countedQty.toLocaleString()}</span>
                      <span className={c.varianceQty < 0 ? 'text-rose-700 font-bold' : 'text-emerald-700 font-bold'}>
                        Var: {c.varianceQty >= 0 ? '+' : ''}
                        {c.varianceQty}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </section>

            {/* SECTION 5: Workflow Step 3 — Shortages, Reservations & Replenishment */}
            <section className="flex flex-col gap-3 text-xs">
              <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
                <ShieldAlert className="w-4 h-4 text-[var(--brand-orange)]" />
                <h2 className="text-sm font-bold text-[var(--text-primary)]">
                  3. Shortages, Reservations &amp; Replenishment ({overview.totals.openShortagesCount} Open Shortages &bull; {overview.workflow.reservations.length} Reservations)
                </h2>
              </div>

              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {overview.workflow.shortages.slice(0, 6).map((s) => (
                  <div key={s.id} className="py-2 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <span className="font-bold text-[var(--text-primary)]">{s.materialName}</span>
                      <span className="font-mono text-[var(--text-muted)]">{s.orderId}</span>
                      <Badge variant={s.status === 'OPEN' ? 'red' : 'green'} size="sm">
                        {s.status}
                      </Badge>
                    </div>
                    <div className="flex items-center gap-3 font-mono">
                      <span>
                        Deficit: {s.deficitQuantity.toLocaleString()} {s.uom}
                      </span>
                      <span className="text-[var(--text-muted)]">{s.shortageDate}</span>
                      {canManageWorkflow && s.status === 'OPEN' && (
                        <Button
                          variant="outline"
                          size="sm"
                          loading={busyKey === `rep-${s.id}`}
                          onClick={() =>
                            runWorkflowAction(`rep-${s.id}`, {
                              action: 'TRIGGER_REPLENISHMENT',
                              materialId: s.materialId,
                              quantity: s.deficitQuantity,
                              alertId: s.id,
                              deadline: s.shortageDate || '2026-12-28',
                            })
                          }
                        >
                          Trigger Replenishment
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {overview.workflow.reservations.slice(0, 5).map((r) => (
                  <div key={r.reservationId} className="py-2 flex flex-wrap items-center justify-between gap-3 font-mono">
                    <div className="flex items-center gap-3">
                      <span className="font-bold text-[var(--brand-purple)]">{r.reservationId}</span>
                      <span>Order: {r.orderId}</span>
                      <span className="text-[var(--text-muted)]">{r.bomId}</span>
                    </div>
                    <div className="flex items-center gap-3">
                      <span>{r.quantity.toLocaleString()} units</span>
                      <Badge variant="blue" size="sm">
                        {r.reservationType}
                      </Badge>
                      <span className="text-[var(--text-muted)]">{r.expiresAt.slice(0, 10)}</span>
                    </div>
                  </div>
                ))}
              </div>
            </section>

            {/* SECTION 6: Workflow Step 4 — Plant Transfers & Movement Ledger */}
            <section className="flex flex-col gap-3 text-xs">
              <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
                <ArrowRightLeft className="w-4 h-4 text-[var(--brand-purple)]" />
                <h2 className="text-sm font-bold text-[var(--text-primary)]">
                  4. Inter-Plant Transfers &amp; Movement Ledger
                </h2>
              </div>

              {canManageWorkflow && (
                <form
                  onSubmit={handleCreateTransfer}
                  className="pb-3 border-b border-[var(--border-line)] flex flex-wrap items-end gap-3"
                >
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Material</span>
                    <select
                      value={trMaterialId}
                      onChange={(e) => setTrMaterialId(e.target.value)}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    >
                      {overview.rawMaterials.map((m) => (
                        <option key={m.materialId} value={m.materialId}>
                          {m.materialId} — {m.materialName}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Route</span>
                    <select
                      value={trToPlant}
                      onChange={(e) => setTrToPlant(e.target.value)}
                      className="px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                    >
                      <option value={currentPlant === 'P01' ? 'P02' : 'P01'}>
                        {currentPlant} &rarr; {currentPlant === 'P01' ? 'P02' : 'P01'}
                      </option>
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="font-semibold text-[var(--text-secondary)]">Quantity</span>
                    <input
                      type="number"
                      min={1}
                      required
                      value={trQty}
                      onChange={(e) => setTrQty(Number(e.target.value))}
                      className="w-28 px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] font-mono"
                    />
                  </label>
                  <Button type="submit" variant="primary" size="sm" loading={busyKey === 'create-transfer'}>
                    Propose Transfer
                  </Button>
                </form>
              )}

              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {overview.workflow.transfers.slice(0, 6).map((tr) => (
                  <div key={tr.transfer_id} className="py-2 flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <span className="font-mono font-bold text-[var(--brand-purple)]">{tr.transfer_id}</span>
                      <span>{tr.materialName}</span>
                      <span className="font-mono text-[var(--text-secondary)]">
                        {tr.from_plant} &rarr; {tr.to_plant}
                      </span>
                    </div>
                    <div className="flex items-center gap-3 font-mono">
                      <span>{tr.quantity.toLocaleString()} units</span>
                      <Badge
                        variant={
                          tr.status === 'executed'
                            ? 'green'
                            : tr.status === 'rejected'
                            ? 'red'
                            : 'orange'
                        }
                        size="sm"
                      >
                        {tr.status.toUpperCase()}
                      </Badge>
                      {(tr.status === 'proposed' || tr.status === 'approved') && (
                        <Button
                          variant="outline"
                          size="sm"
                          loading={busyKey === `exec-${tr.transfer_id}`}
                          onClick={() => handleExecuteTransfer(tr.transfer_id)}
                        >
                          Request Execution
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
                {overview.workflow.movements.slice(0, 10).map((mv) => (
                  <div key={mv.movement_id} className="py-2 flex flex-wrap items-center justify-between gap-3 font-mono">
                    <div className="flex items-center gap-3">
                      <span className="font-bold text-[var(--brand-purple)]">{mv.movement_id}</span>
                      <span className="font-sans text-[var(--text-primary)]">{mv.materialName}</span>
                      <span className="text-[var(--text-muted)]">{mv.location_id}</span>
                    </div>
                    <div className="flex items-center gap-3">
                      <Badge variant="neutral" size="sm">
                        {mv.movement_type.toUpperCase()}
                      </Badge>
                      <span>{mv.quantity}</span>
                      <span className="text-[var(--text-muted)]">{mv.reference}</span>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          </>
        )
      )}
    </div>
  );
};
