import React, { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Search, Truck } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { inboundApi, procurementApi } from '@/services/api/supplyChainApi';
import type { InboundReceiptDto } from '@/services/api/types';

export const PurchaseOrderDeliveryExpeditingView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [pos, setPos] = useState<any[]>([]);
  const [receiptsByPo, setReceiptsByPo] = useState<Record<string, InboundReceiptDto[]>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);
  const [search, setSearch] = useState('');

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [poRes, recRes] = await Promise.all([
        procurementApi.listPurchaseOrders({ plantId: currentPlant, page: 1, limit: 50 }),
        inboundApi.listReceipts({ plantId: currentPlant, page: 1, limit: 100 }).catch(() => ({ items: [] })),
      ]);
      setPos(poRes?.items || []);
      const grouped: Record<string, InboundReceiptDto[]> = {};
      for (const r of recRes?.items || []) {
        const key = r.poNumber;
        if (!grouped[key]) grouped[key] = [];
        grouped[key].push(r);
      }
      setReceiptsByPo(grouped);
    } catch (err) {
      setPos([]);
      setError(classifyApiError(err, 'Unable to load PO delivery expediting data.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const filtered = pos.filter((p) =>
    `${p.po_id || ''} ${p.supplierName || ''} ${p.status || ''}`.toLowerCase().includes(search.toLowerCase()),
  );

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">PO Delivery &amp; Expediting</h1>
          <p className="text-xs text-slate-500">Track open Purchase Orders and inbound GRN receipts for Plant {currentPlant}</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search PO or supplier..."
              className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs"
            />
          </div>
          <Button variant="secondary" size="sm" onClick={() => void loadData()} loading={loading}>
            <RefreshCw className="w-3.5 h-3.5 mr-1" />
            Refresh
          </Button>
        </div>
      </div>

      {error && <ApiErrorState error={error} onRetry={loadData} />}

      <Card className="p-4 bg-white overflow-x-auto">
        <h2 className="text-sm font-bold text-slate-900 mb-3 flex items-center gap-1.5">
          <Truck className="w-4 h-4 text-violet-600" /> Purchase Order Delivery Status
        </h2>
        {loading ? (
          <GearLoader compact label="Loading Purchase Orders..." />
        ) : filtered.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No Purchase Orders found for Plant {currentPlant}.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">PO #</th>
                <th className="py-2 px-2">Supplier</th>
                <th className="py-2 px-2">Lines</th>
                <th className="py-2 px-2">Total</th>
                <th className="py-2 px-2">PO Status</th>
                <th className="py-2 px-2">GRNs Recorded</th>
                <th className="py-2 px-2">Received Qty</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((po) => {
                const poId = String(po.po_id || po.id || '');
                const grns = receiptsByPo[poId] || [];
                const receivedTotal = grns.reduce((s, g) => s + Number(g.receivedQty || 0), 0);
                return (
                  <tr key={poId} className="hover:bg-slate-50">
                    <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{poId}</td>
                    <td className="py-2.5 px-2 font-medium">{po.supplierName || po.supplier_id}</td>
                    <td className="py-2.5 px-2">{po.linesCount ?? (po.lines?.length || 0)}</td>
                    <td className="py-2.5 px-2 font-semibold">{po.currency_code || 'INR'} {Number(po.totalCost || 0).toLocaleString()}</td>
                    <td className="py-2.5 px-2">
                      <Badge variant={po.status === 'closed' || po.status === 'received' ? 'green' : po.status === 'open' ? 'purple' : 'orange'}>
                        {po.status}
                      </Badge>
                    </td>
                    <td className="py-2.5 px-2">{grns.length}</td>
                    <td className="py-2.5 px-2 font-semibold">{receivedTotal}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
};
