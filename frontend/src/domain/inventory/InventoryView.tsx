import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { inventoryApi } from '@/services/api/supplyChainApi';
import type { InventorySummaryDto, ShortageDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import {
  AlertTriangle,
  SlidersHorizontal,
  Info,
} from 'lucide-react';

export const InventoryView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [inventory, setInventory] = useState<InventorySummaryDto[]>([]);
  const [shortages, setShortages] = useState<ShortageDto[]>([]);
  const [deductSafetyStock, setDeductSafetyStock] = useState(true);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      try {
        const [inv, sh] = await Promise.all([
          inventoryApi.getSummary(currentPlant, deductSafetyStock),
          inventoryApi.getShortages(currentPlant),
        ]);
        if (active) {
          setInventory(inv);
          setShortages(sh);
        }
      } catch (err) {
        if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true') {
          const { mockRepository } = await import('@/services/mock/MockRepository');
          const [inv, sh] = await Promise.all([
            mockRepository.getInventory(currentPlant, { deductSafetyStock, isPreCleanedSource: false }),
            mockRepository.getShortages(currentPlant),
          ]);
          if (!active) return;
          setInventory(
            inv.map((i) => ({
              ...i,
              materialCode: i.materialId,
              standardCost: 500,
              inTransitExcluded: 0,
              locationsCount: 1,
              reorderPoint: i.buckets.safetyStock * 2,
            }))
          );
          setShortages(
            sh.map((s) => ({
              ...s,
              orderId: 'SO-1001',
              shortageDate: '2026-12-16',
              alertType: 'shortage',
              createdAt: '2026-11-30',
            }))
          );
        } else if (active) {
          setInventory([]);
          setShortages([]);
          setLoadError(classifyApiError(err, 'Unable to load inventory availability.'));
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, deductSafetyStock, reloadSeq]);

  const columns: Column<InventorySummaryDto>[] = [
    {
      key: 'materialId',
      header: 'SKU / Material',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-bold text-[var(--brand-purple)]">{row.materialId} ({row.materialCode})</span>
          <span className="text-xs text-[var(--text-primary)]">{row.materialName}</span>
          <span className="text-[10px] text-[var(--text-muted)] uppercase">{row.category} &bull; {row.locationsCount} loc</span>
        </div>
      ),
    },
    {
      key: 'grossPhysicalOnHand',
      header: 'Gross On-Hand',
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
      render: (row) => {
        const union =
          row.buckets.allocated +
          row.buckets.reserved -
          row.buckets.overlappingAllocReserved;
        return (
          <div className="flex flex-col text-[11px] font-mono text-[var(--text-secondary)]">
            <span>{union.toLocaleString()}</span>
            <span className="text-[10px] text-[var(--text-muted)]">
              (Alloc: {row.buckets.allocated.toLocaleString()} | Rsv: {row.buckets.reserved.toLocaleString()})
            </span>
          </div>
        );
      },
    },
    {
      key: 'heldOrBlocked',
      header: 'Quality Held & Blocked',
      render: (row) => {
        const held = row.buckets.qualityHeld + row.buckets.blocked + row.buckets.damagedOrRejected;
        return (
          <span className="font-mono text-xs text-amber-700 font-medium">
            {held > 0 ? held.toLocaleString() : '0'}
          </span>
        );
      },
    },
    {
      key: 'safetyStock',
      header: 'Safety Stock',
      render: (row) => (
        <span className="font-mono text-xs text-[var(--text-muted)]">
          {row.buckets.safetyStock.toLocaleString()}
        </span>
      ),
    },
    {
      key: 'currentNetAvailable',
      header: 'Decision 11 Net Available',
      sortable: true,
      render: (row) => {
        const isDeficit = row.currentNetAvailable < 0;
        return (
          <div className="flex items-center gap-1.5">
            <span
              className={`font-mono font-bold text-xs ${
                isDeficit ? 'text-rose-700' : 'text-emerald-700'
              }`}
            >
              {row.currentNetAvailable.toLocaleString()} {row.unit}
            </span>
            {isDeficit && <Badge variant="red" size="sm">Deficit</Badge>}
          </div>
        );
      },
    },
  ];

  const activeShortages = shortages.filter((s) => s.status === 'OPEN' || s.status === 'SOURCING_INITIATED');
  const displayShortages = activeShortages.length > 0 ? shortages.slice(0, 6) : shortages.slice(0, 6);

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Inventory Intelligence & Availability</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Canonical Decision 11 physical availability calculation across {inventory.length} materials in Plant {currentPlant}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {/* Policy Toggle */}
          <div className="flex items-center gap-2 bg-[var(--surface)] border border-[var(--border-line)] px-3 py-1.5 rounded-lg text-xs">
            <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--brand-purple)]" />
            <span className="text-[var(--text-secondary)]">Deduct Safety Stock:</span>
            <button
              type="button"
              onClick={() => setDeductSafetyStock(!deductSafetyStock)}
              className={`px-2 py-0.5 rounded text-[11px] font-bold cursor-pointer ${
                deductSafetyStock
                  ? 'bg-[var(--brand-purple)] text-white'
                  : 'bg-[var(--muted-fill)] text-[var(--text-muted)]'
              }`}
            >
              {deductSafetyStock ? 'ACTIVE (Policy Rule)' : 'OFF (Raw Physical)'}
            </button>
          </div>
        </div>
      </div>

      {/* Decision 11 Formula Explainer Banner */}
      <div className="p-3.5 rounded-xl border border-[var(--brand-blue)]/20 bg-[var(--brand-blue-soft)] text-xs text-[var(--text-primary)] flex items-start gap-3">
        <Info className="w-4 h-4 text-[var(--brand-blue)] shrink-0 mt-0.5" />
        <div className="flex flex-col gap-1">
          <span className="font-bold text-[var(--brand-blue)]">
            Decision 11 Canonical Availability Formula
          </span>
          <span className="text-[11px] text-[var(--text-secondary)] font-mono">
            Net Available = Gross Physical On-Hand - (Allocated + Reserved - Overlap) - Blocked - Quality-Held - Safety Stock (Policy)
          </span>
          <span className="text-[11px] text-[var(--text-muted)]">
            *In-transit stock is strictly excluded from physical net availability. Negative availability is preserved as a deficit signal.
          </span>
        </div>
      </div>

      {/* Master Inventory Grid */}
      {loadError ? (
        <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
      ) : (
        <Card className="flex flex-col gap-4">
          <DataTable
          data={inventory}
          columns={columns}
          loading={loading}
          pageSize={15}
          keyExtractor={(item) => `${item.plantId}-${item.materialId}`}
        />
        </Card>
      )}

      {/* Shortage Triage Table */}
      {displayShortages.length > 0 && (
        <Card depth={3} className="flex flex-col gap-3">
          <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                Material Shortage Alerts ({activeShortages.length} open / {shortages.length} recent)
              </h2>
            </div>
            <span className="text-xs text-[var(--text-muted)]">Plant {currentPlant}</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {displayShortages.map((s) => (
              <div
                key={s.id}
                className="p-3.5 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-col gap-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-xs text-[var(--text-primary)] truncate">
                    {s.materialName}
                  </span>
                  <Badge variant={s.status === 'OPEN' ? 'orange' : 'green'} size="sm">
                    {s.status}
                  </Badge>
                </div>
                <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-mono">
                  <span>Deficit: {s.deficitQuantity.toLocaleString()} {s.uom}</span>
                  <span className="text-rose-700 font-bold">
                    Order: {s.orderId}
                  </span>
                </div>
                <div className="text-[10px] text-[var(--text-muted)]">
                  Need by: {s.shortageDate} &bull; Alert {s.id}
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
};
