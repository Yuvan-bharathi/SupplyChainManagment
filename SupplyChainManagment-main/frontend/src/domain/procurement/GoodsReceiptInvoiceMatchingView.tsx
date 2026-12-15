import React, { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Search } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { inboundApi, procurementApi } from '@/services/api/supplyChainApi';
import type { InboundReceiptDto } from '@/services/api/types';

export const GoodsReceiptInvoiceMatchingView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [receipts, setReceipts] = useState<InboundReceiptDto[]>([]);
  const [poById, setPoById] = useState<Record<string, any>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [recRes, poRes] = await Promise.all([
        inboundApi.listReceipts({ plantId: currentPlant, page, limit: 25 }),
        procurementApi.listPurchaseOrders({ plantId: currentPlant, page: 1, limit: 100 }).catch(() => ({ items: [] })),
      ]);
      setReceipts(recRes?.items || []);
      setTotalPages(Math.max(1, recRes?.pagination?.totalPages || 1));
      const map: Record<string, any> = {};
      for (const po of poRes?.items || []) {
        const key = String(po.po_id || po.id || '');
        if (key) map[key] = po;
      }
      setPoById(map);
    } catch (err) {
      setReceipts([]);
      setError(classifyApiError(err, 'Unable to load Goods Receipt & PO matching data.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant, page]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const filtered = receipts.filter((r) =>
    `${r.grnNumber} ${r.poNumber} ${r.supplierName} ${r.qmsDisposition}`.toLowerCase().includes(search.toLowerCase()),
  );

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Goods Receipt &amp; PO Matching</h1>
          <p className="text-xs text-slate-500">Live GRN receipts matched against Purchase Orders and QMS dispositions for Plant {currentPlant}</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search GRN, PO, supplier..."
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

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        {[
          { label: 'Loaded GRNs', value: receipts.length },
          { label: 'QMS Pass', value: receipts.filter((r) => r.qmsDisposition === 'PASS').length },
          { label: 'Quarantine Hold', value: receipts.filter((r) => r.qmsDisposition === 'QUARANTINE' && !r.quarantineReleased).length },
          { label: 'Discrepancies', value: receipts.filter((r) => r.discrepancyQty > 0 || r.qmsDisposition === 'FAIL').length },
        ].map((k) => (
          <Card key={k.label} className="p-3 bg-white">
            <div className="text-slate-500">{k.label}</div>
            <div className="text-xl font-bold text-slate-900 mt-1">{loading ? '...' : k.value}</div>
          </Card>
        ))}
      </div>

      <Card className="p-4 bg-white overflow-x-auto">
        {loading ? (
          <GearLoader compact label="Loading GRN matching records..." />
        ) : filtered.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No GRN matching records found for {currentPlant}.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">GRN #</th>
                <th className="py-2 px-2">PO #</th>
                <th className="py-2 px-2">Supplier</th>
                <th className="py-2 px-2">Received Qty</th>
                <th className="py-2 px-2">Discrepancy</th>
                <th className="py-2 px-2">PO Total</th>
                <th className="py-2 px-2">QMS Disposition</th>
                <th className="py-2 px-2">Match Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((r) => {
                const po = poById[r.poNumber];
                const matchStatus =
                  r.qmsDisposition === 'FAIL'
                    ? 'Quality Rejected'
                    : r.discrepancyQty > 0
                      ? 'Quantity Variance'
                      : r.qmsDisposition === 'QUARANTINE' && !r.quarantineReleased
                        ? 'Pending QMS Release'
                        : 'Matched';
                return (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{r.grnNumber}</td>
                    <td className="py-2.5 px-2 font-semibold">{r.poNumber}</td>
                    <td className="py-2.5 px-2">{r.supplierName}</td>
                    <td className="py-2.5 px-2 font-semibold">{r.receivedQty}</td>
                    <td className="py-2.5 px-2">{r.discrepancyQty}</td>
                    <td className="py-2.5 px-2">
                      {po ? `${po.currency_code || 'INR'} ${Number(po.totalCost || 0).toLocaleString()}` : '—'}
                    </td>
                    <td className="py-2.5 px-2">
                      <Badge variant={r.qmsDisposition === 'PASS' ? 'green' : r.qmsDisposition === 'FAIL' ? 'red' : 'orange'}>
                        {r.qmsDisposition}
                      </Badge>
                    </td>
                    <td className="py-2.5 px-2">
                      <Badge variant={matchStatus === 'Matched' ? 'green' : matchStatus === 'Quality Rejected' ? 'red' : 'orange'}>
                        {matchStatus}
                      </Badge>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}

        {totalPages > 1 && (
          <div className="flex items-center justify-between pt-3 mt-3 border-t border-slate-100">
            <span className="text-slate-500">Page {page} of {totalPages}</span>
            <div className="flex gap-2">
              <Button variant="secondary" size="sm" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>Previous</Button>
              <Button variant="secondary" size="sm" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>Next</Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
};
