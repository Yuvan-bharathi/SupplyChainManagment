import React, { useCallback, useEffect, useState } from 'react';
import { FileCheck2, RefreshCw, Search } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { procurementApi } from '@/services/api/supplyChainApi';

export const ContractsAgreementsView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [contracts, setContracts] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ClassifiedApiError | null>(null);
  const [search, setSearch] = useState('');

  const loadContracts = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await procurementApi.listContracts(currentPlant);
      setContracts(Array.isArray(res) ? res : []);
    } catch (err) {
      setContracts([]);
      setError(classifyApiError(err, 'Unable to load supplier contracts and agreements.'));
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    void loadContracts();
  }, [loadContracts]);

  const filtered = contracts.filter((c) =>
    `${c.contractId} ${c.supplierName} ${c.paymentTerms} ${c.country}`.toLowerCase().includes(search.toLowerCase()),
  );

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Supplier Contracts &amp; Rate Agreements</h1>
          <p className="text-xs text-slate-500">Live supplier commercial terms, lead times, and PO utilization for Plant {currentPlant}</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search contract or supplier..."
              className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs"
            />
          </div>
          <Button variant="secondary" size="sm" onClick={() => void loadContracts()} loading={loading}>
            <RefreshCw className="w-3.5 h-3.5 mr-1" />
            Refresh
          </Button>
        </div>
      </div>

      {error && <ApiErrorState error={error} onRetry={loadContracts} />}

      <Card className="p-4 bg-white overflow-x-auto">
        <h2 className="text-sm font-bold text-slate-900 mb-3 flex items-center gap-1.5">
          <FileCheck2 className="w-4 h-4 text-violet-600" /> Active Supplier Agreements
        </h2>
        {loading ? (
          <GearLoader compact label="Loading supplier agreements..." />
        ) : filtered.length === 0 ? (
          <div className="py-8 text-center text-slate-400">No supplier agreements found.</div>
        ) : (
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-[11px] text-slate-500">
                <th className="py-2 px-2">Agreement ID</th>
                <th className="py-2 px-2">Supplier</th>
                <th className="py-2 px-2">Country</th>
                <th className="py-2 px-2">Payment Terms</th>
                <th className="py-2 px-2">Lead Time</th>
                <th className="py-2 px-2">Quality</th>
                <th className="py-2 px-2">Active POs</th>
                <th className="py-2 px-2">Utilized Spend</th>
                <th className="py-2 px-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((c) => (
                <tr key={c.contractId} className="hover:bg-slate-50">
                  <td className="py-2.5 px-2 font-mono font-semibold text-violet-700">{c.contractId}</td>
                  <td className="py-2.5 px-2 font-medium">{c.supplierName}</td>
                  <td className="py-2.5 px-2">{c.country}</td>
                  <td className="py-2.5 px-2">{c.paymentTerms}</td>
                  <td className="py-2.5 px-2">{c.leadTimeDays}d</td>
                  <td className="py-2.5 px-2">{c.qualityRating}/5</td>
                  <td className="py-2.5 px-2">{c.activePoCount}</td>
                  <td className="py-2.5 px-2 font-semibold">INR {Number(c.utilizedSpend || 0).toLocaleString()}</td>
                  <td className="py-2.5 px-2">
                    <Badge variant={c.status === 'Active' ? 'green' : 'orange'}>{c.status}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
};
