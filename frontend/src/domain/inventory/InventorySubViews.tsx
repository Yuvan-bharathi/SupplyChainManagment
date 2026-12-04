import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { inventoryApi } from '@/services/api/supplyChainApi';
import type { ShortageDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { RecordLink } from '@/components/navigation/RecordLink';
import { useRouter } from '@/core/router/RouterContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { ArrowLeft, ArrowLeftRight, AlertTriangle, CheckCircle2, Package } from 'lucide-react';

export const InventorySubViews: React.FC<{
  mode: 'shortages' | 'transfers' | 'ledger' | 'material';
  materialId?: string;
}> = ({ mode, materialId }) => {
  const { currentPlant, currentUser } = useAuth();
  const { navigate } = useRouter();

  const [shortages, setShortages] = useState<ShortageDto[]>([]);
  const [transfers, setTransfers] = useState<any[]>([]);
  const [ledger, setLedger] = useState<any[]>([]);
  const [materialDetail, setMaterialDetail] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [msg, setMsg] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);

  // Transfer wizard form
  const [trMatId, setTrMatId] = useState('MAT-0001');
  const [trFrom, setTrFrom] = useState(currentPlant === 'P01' ? 'P02' : 'P01');
  const [trTo, setTrTo] = useState(currentPlant);
  const [trQty, setTrQty] = useState(500);

  const loadData = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      if (mode === 'shortages') {
        setShortages(await inventoryApi.getShortages(currentPlant));
      } else if (mode === 'transfers') {
        setTransfers(await inventoryApi.getTransfers(currentPlant));
      } else if (mode === 'ledger') {
        const res = await inventoryApi.getLedger({ plantId: currentPlant, limit: 100 });
        setLedger(res.items || []);
      } else if (mode === 'material' && materialId) {
        setMaterialDetail(await inventoryApi.getMaterialDetail(materialId, currentPlant));
      }
    } catch (err) {
      setLoadError(classifyApiError(err, 'Unable to load inventory data.'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [mode, materialId, currentPlant, currentUser.id]);

  const handleCreateTransfer = async (e: React.FormEvent) => {
    e.preventDefault();
    setMsg(null);
    try {
      const created = await inventoryApi.createTransfer({
        materialId: trMatId,
        fromPlant: trFrom,
        toPlant: trTo,
        quantity: Number(trQty),
      });
      setMsg(`Transfer Proposal ${created.proposalId || ''} created (${trFrom} → ${trTo}, ${trQty} units).`);
      await loadData();
    } catch (err: any) {
      setMsg(err?.message || 'Failed to propose transfer.');
    }
  };

  const handleRequestExecution = async (transferId: string) => {
    setMsg(null);
    try {
      await inventoryApi.requestTransferExecution(transferId);
      setMsg(`Execution requested for transfer ${transferId}.`);
      await loadData();
    } catch (err: any) {
      setMsg(err?.message || 'Execution request blocked.');
    }
  };

  const canProposeTransfer =
    currentUser.permissions.includes('inventory.transfer.propose') ||
    currentUser.permissions.includes('system.all');
  const canRequestExec =
    currentUser.permissions.includes('inventory.transfer.execution.request') ||
    currentUser.permissions.includes('system.all');

  const ledgerCols: Column<any>[] = [
    { key: 'movement_id', header: 'Movement ID', sortable: true },
    { key: 'material_id', header: 'Material', sortable: true },
    { key: 'movement_type', header: 'Type', sortable: true },
    { key: 'quantity', header: 'Qty', sortable: true },
    { key: 'reference_id', header: 'Reference' },
    { key: 'plant_id', header: 'Plant' },
    { key: 'created_at', header: 'Timestamp', sortable: true },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Button variant="ghost" size="sm" onClick={() => navigate('/app/inventory')} icon={<ArrowLeft className="w-4 h-4" />}>
            Inventory
          </Button>
          <div>
            <h1 className="text-xl font-bold text-[var(--text-primary)]">
              {mode === 'shortages' && 'Material Shortage Triage Cockpit'}
              {mode === 'transfers' && 'Inter-Plant Stock Transfers'}
              {mode === 'ledger' && 'Immutable Inventory Movement Ledger'}
              {mode === 'material' && `Material 360: ${materialId}`}
            </h1>
            <p className="text-xs text-[var(--text-secondary)]">Plant {currentPlant} Live Data</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Button variant={mode === 'shortages' ? 'primary' : 'outline'} size="sm" onClick={() => navigate('/app/inventory/shortages')}>
            Shortages
          </Button>
          <Button variant={mode === 'transfers' ? 'primary' : 'outline'} size="sm" onClick={() => navigate('/app/inventory/transfers')}>
            Transfers
          </Button>
          <Button variant={mode === 'ledger' ? 'primary' : 'outline'} size="sm" onClick={() => navigate('/app/inventory/ledger')}>
            Ledger
          </Button>
        </div>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={loadData} />}

      {msg && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {mode === 'shortages' && (
        <Card className="flex flex-col gap-3">
          <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
            <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
            <h2 className="text-sm font-bold">Open & Historical Shortage Alerts ({shortages.length})</h2>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
            {shortages.map((s) => (
              <div key={s.id} className="p-3.5 rounded-xl border border-[var(--border-line)] bg-[var(--surface)] flex flex-col gap-2">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-[var(--brand-purple)]">{s.materialName} ({s.materialId})</span>
                  <Badge variant={s.status === 'OPEN' ? 'red' : 'green'} size="sm">{s.status}</Badge>
                </div>
                <div className="text-[var(--text-secondary)]">
                  Deficit: <strong className="text-red-700">{s.deficitQuantity.toLocaleString()} {s.uom}</strong> • Need By: <strong>{s.shortageDate}</strong>
                </div>
                <div className="flex items-center gap-2 pt-1">
                  <Button variant="outline" size="sm" onClick={() => navigate('/app/procurement/rfqs')}>
                    Source via RFQ
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => navigate('/app/inventory/transfers')}>
                    Propose Transfer
                  </Button>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      {mode === 'transfers' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {canProposeTransfer && (
            <Card className="flex flex-col gap-3">
              <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
                <ArrowLeftRight className="w-4 h-4 text-[var(--brand-purple)]" />
                <h2 className="text-sm font-bold">Propose Inter-Plant Transfer</h2>
              </div>
              <form onSubmit={handleCreateTransfer} className="flex flex-col gap-3 text-xs">
                <div>
                  <label className="font-semibold text-[var(--text-secondary)]">Material ID</label>
                  <input value={trMatId} onChange={(e) => setTrMatId(e.target.value)} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="font-semibold text-[var(--text-secondary)]">From Plant</label>
                    <select value={trFrom} onChange={(e) => setTrFrom(e.target.value)} className="mt-1 w-full px-2.5 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]">
                      <option value="P01">P01 (Chennai)</option>
                      <option value="P02">P02 (Noida)</option>
                    </select>
                  </div>
                  <div>
                    <label className="font-semibold text-[var(--text-secondary)]">To Plant</label>
                    <select value={trTo} onChange={(e) => setTrTo(e.target.value)} className="mt-1 w-full px-2.5 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]">
                      <option value="P02">P02 (Noida)</option>
                      <option value="P01">P01 (Chennai)</option>
                    </select>
                  </div>
                </div>
                <div>
                  <label className="font-semibold text-[var(--text-secondary)]">Quantity</label>
                  <input type="number" min={1} value={trQty} onChange={(e) => setTrQty(Number(e.target.value))} className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
                </div>
                <Button type="submit" variant="primary" size="sm">Create Transfer Proposal</Button>
              </form>
            </Card>
          )}

          <Card className={`${canProposeTransfer ? 'lg:col-span-2' : 'lg:col-span-3'} flex flex-col gap-3`}>
            <h2 className="text-sm font-bold border-b border-[var(--border-line)] pb-2.5">Active Transfer Proposals ({transfers.length})</h2>
            <div className="flex flex-col gap-2.5 text-xs">
              {transfers.map((tr, idx) => (
                <div key={tr.transfer_id || `tr-${idx}`} className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="font-mono font-bold text-[var(--brand-purple)]">
                      <RecordLink to="/app/inventory/transfers" id={tr.transfer_id} /> • {tr.material_id || tr.materialId}
                    </div>
                    <div className="text-[var(--text-secondary)]">
                      {tr.from_plant || tr.fromPlant} → {tr.to_plant || tr.toPlant} • Qty: <strong>{tr.quantity}</strong>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant={tr.status === 'proposed' ? 'orange' : 'green'} size="sm">{String(tr.status).toUpperCase()}</Badge>
                    {canRequestExec && tr.status === 'proposed' && (
                      <Button variant="outline" size="sm" onClick={() => handleRequestExecution(tr.transfer_id)}>
                        Request Execution
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </Card>
        </div>
      )}

      {mode === 'ledger' && (
        <Card>
          <DataTable
            data={ledger}
            columns={ledgerCols}
            keyExtractor={(r, ) => r.movement_id || String(Math.random())}
            loading={loading}
            searchPlaceholder="Search movements by SKU, reference or type..."
            exportFilename={`inventory-ledger-${currentPlant}.csv`}
          />
        </Card>
      )}

      {mode === 'material' && (
        <Card className="flex flex-col gap-4 text-xs">
          <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
            <Package className="w-4 h-4 text-[var(--brand-purple)]" />
            <h2 className="text-sm font-bold">{materialDetail?.material?.name || materialId}</h2>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <h3 className="font-bold mb-2">Lot / Batch Balances ({materialDetail?.lots?.length ?? 0})</h3>
              <div className="flex flex-col gap-1.5">
                {(materialDetail?.lots || []).slice(0, 12).map((l: any) => (
                  <div key={l.lot_id} className="p-2 rounded border border-[var(--border-line)] flex justify-between font-mono">
                    <span>{l.lot_id} ({l.status})</span>
                    <strong>{l.quantity}</strong>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <h3 className="font-bold mb-2">Recent Movements ({materialDetail?.movements?.length ?? 0})</h3>
              <div className="flex flex-col gap-1.5">
                {(materialDetail?.movements || []).slice(0, 12).map((m: any) => (
                  <div key={m.movement_id} className="p-2 rounded border border-[var(--border-line)] flex justify-between font-mono">
                    <span>{m.movement_type}</span>
                    <strong>{m.quantity}</strong>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
};
