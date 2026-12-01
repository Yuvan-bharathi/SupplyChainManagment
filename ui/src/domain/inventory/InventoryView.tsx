import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { mockRepository, type InventoryItem, type ShortageAlert } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  Boxes,
  AlertTriangle,
  SlidersHorizontal,
  Info,
} from 'lucide-react';

export const InventoryView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [inventory, setInventory] = useState<InventoryItem[]>([]);
  const [shortages, setShortages] = useState<ShortageAlert[]>([]);
  const [deductSafetyStock, setDeductSafetyStock] = useState(true);

  useEffect(() => {
    mockRepository
      .getInventory(currentPlant, { deductSafetyStock, isPreCleanedSource: false })
      .then(setInventory);
    mockRepository.getShortages(currentPlant).then(setShortages);
  }, [currentPlant, deductSafetyStock]);

  const columns: Column<InventoryItem>[] = [
    {
      key: 'materialId',
      header: 'SKU / Material',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-bold text-[var(--brand-purple)]">{row.materialId}</span>
          <span className="text-xs text-[var(--text-primary)]">{row.materialName}</span>
          <span className="text-[10px] text-[var(--text-muted)]">{row.category}</span>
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
      header: 'Alloc + Rsv (Net Union)',
      render: (row) => {
        const union =
          row.buckets.allocated +
          row.buckets.reserved -
          row.buckets.overlappingAllocReserved;
        return (
          <div className="flex flex-col text-[11px] font-mono text-[var(--text-secondary)]">
            <span>{union.toLocaleString()}</span>
            <span className="text-[10px] text-[var(--text-muted)]">
              (Alloc: {row.buckets.allocated} | Rsv: {row.buckets.reserved})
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
          <span className="font-mono text-xs text-amber-600 dark:text-amber-400">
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
                isDeficit ? 'text-rose-600 dark:text-rose-400' : 'text-emerald-600 dark:text-emerald-400'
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

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Inventory Intelligence & Availability</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Canonical Decision 11 physical availability calculation, bucket isolation and shortage exposure
          </p>
        </div>
        <div className="flex items-center gap-2">
          {/* Policy Toggle */}
          <div className="flex items-center gap-2 bg-[var(--surface)] border border-[var(--border-line)] px-3 py-1.5 rounded-lg text-xs">
            <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--brand-purple)]" />
            <span className="text-[var(--text-secondary)]">Deduct Safety Stock:</span>
            <button
              onClick={() => setDeductSafetyStock(!deductSafetyStock)}
              className={`px-2 py-0.5 rounded text-[11px] font-bold ${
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
            *In-transit stock is strictly excluded from physical net availability. Overlapping allocations/reservations are deducted once. Negative availability is preserved as a deficit signal.
          </span>
        </div>
      </div>

      {/* Master Inventory Grid */}
      <Card className="flex flex-col gap-4">
        <DataTable
          data={inventory}
          columns={columns}
          keyExtractor={(item) => item.materialId}
        />
      </Card>

      {/* Shortage Triage Table */}
      {shortages.length > 0 && (
        <Card depth={3} className="flex flex-col gap-3">
          <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                Active Component Shortages ({shortages.length})
              </h2>
            </div>
            <span className="text-xs text-[var(--text-muted)]">Plant {currentPlant}</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {shortages.map((s) => (
              <div
                key={s.id}
                className="p-3.5 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-col gap-2"
              >
                <div className="flex items-center justify-between">
                  <span className="font-bold text-xs text-[var(--text-primary)]">
                    {s.materialName}
                  </span>
                  <Badge variant="orange" size="sm">
                    {s.status}
                  </Badge>
                </div>
                <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-mono">
                  <span>Deficit: {s.deficitQuantity.toLocaleString()} {s.uom}</span>
                  <span className="text-rose-600 font-bold">
                    Risk: ₹{(s.revenueAtRiskInr / 100000).toFixed(1)} Lakh
                  </span>
                </div>
                <div className="text-[10px] text-[var(--text-muted)]">
                  Impacting {s.affectedOrdersCount} active production sales order
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
};
