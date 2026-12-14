import React, { useMemo, useState } from 'react';
import {
  LayoutGrid,
  List,
  RefreshCw,
  Filter,
  Flag,
  Package,
  Tag,
  AlertCircle,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

interface RequisitionLine {
  id: string;
  dueDays: number;
  dueDate: string;
  lineText?: string;
  description: string;
  itemCode: string;
  requester: string;
  qty: string;
  price: string;
  supplier: string;
  convType: 'PO' | 'RFQ';
  office: string;
  hasWarning?: boolean;
}

const INITIAL_LINES: RequisitionLine[] = [
  { id: '901000196 - 5', dueDays: 6, dueDate: '2026-12-16', description: 'Electronic Chip', itemCode: 'PN5002A4', requester: 'planner - Martin', qty: '50 pcs', price: '205 EUR', supplier: 'PN1000014', convType: 'PO', office: 'PDN OFFICE' },
  { id: '901000198 - 5', dueDays: 6, dueDate: '2026-12-16', description: 'Electronic Chip', itemCode: 'PN5002A4', requester: 'planner - Martin', qty: '1 pcs', price: '210 EUR', supplier: 'PN1000008', convType: 'RFQ', office: 'PDN OFFICE' },
  { id: '901000205 - 5', dueDays: -20, dueDate: '2026-11-20', description: 'pur NP FTP for REQ no supp def', itemCode: 'PN5002A6', requester: 'planner - Martin', qty: '1 pcs', price: '255 EUR', supplier: 'PN1000008', convType: 'PO', office: 'PDN OFFICE' },
  { id: '901000271 - 5', dueDays: 4, dueDate: '2026-12-14', lineText: 'need a DVD case ...', description: 'DVD Case', itemCode: 'PN5002A4', requester: 'PM - Harry', qty: '1 pcs', price: '0 EUR', supplier: 'PN1000014', convType: 'RFQ', office: 'PDN OFFICE', hasWarning: true },
  { id: '901000298 - 10', dueDays: -8, dueDate: '2026-12-02', description: 'pur NP FTP for REQ no supp def', itemCode: 'PN5002A6', requester: 'planner - Martin', qty: '1 pcs', price: '255 EUR', supplier: 'PN1000014', convType: 'PO', office: 'PDN OFFICE' },
  { id: '901000309 - 5', dueDays: 1, dueDate: '2026-12-11', lineText: 'NEW TEXT', description: 'power supply', itemCode: 'PN5002A5', requester: 'planner - Martin', qty: '1 pcs', price: '210 EUR', supplier: 'PN1000001', convType: 'PO', office: 'PDN OFFICE' },
];

export const PurchaseRequisitionsView: React.FC = () => {
  const [viewMode, setViewMode] = useState<'card' | 'grid'>('card');
  const [officeFilter, setOfficeFilter] = useState('PDN OFFICE');
  const [statusFilter, setStatusFilter] = useState<'all' | 'leadtime' | 'overdue'>('all');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [search, setSearch] = useState('');

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return INITIAL_LINES.filter((l) => {
      if (officeFilter !== 'All' && l.office !== officeFilter) return false;
      if (statusFilter === 'leadtime' && l.dueDays < 0) return false;
      if (statusFilter === 'overdue' && l.dueDays >= 0) return false;
      if (q && !`${l.id} ${l.description} ${l.itemCode} ${l.requester} ${l.supplier}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [officeFilter, statusFilter, search]);

  const openCount = INITIAL_LINES.length;
  const leadTimeCount = INITIAL_LINES.filter((l) => l.dueDays >= 0).length;
  const overdueCount = INITIAL_LINES.filter((l) => l.dueDays < 0).length;

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <div className="space-y-4 text-xs">
      {/* Top Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="text-base font-bold text-slate-900 mr-2">Requisition Lines</h1>
          <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
            <Filter className="w-3.5 h-3.5" />
            <span>Office:</span>
            <select
              value={officeFilter}
              onChange={(e) => setOfficeFilter(e.target.value)}
              className="h-7 px-2 rounded border border-slate-200 bg-white text-slate-800 font-medium"
            >
              <option value="PDN OFFICE">PDN OFFICE</option>
              <option value="All">All Offices</option>
            </select>
          </div>
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter line, item, requester..."
            className="h-7 px-2.5 rounded border border-slate-200 text-xs w-48"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setStatusFilter('all')}
            className={`px-2.5 py-1 rounded-full text-[11px] font-semibold border transition-colors ${
              statusFilter === 'all' ? 'bg-slate-800 text-white border-slate-800' : 'bg-white text-slate-600 border-slate-200'
            }`}
          >
            {openCount} Open Items
          </button>
          <button
            type="button"
            onClick={() => setStatusFilter(statusFilter === 'leadtime' ? 'all' : 'leadtime')}
            className={`px-2.5 py-1 rounded-full text-[11px] font-semibold border transition-colors ${
              statusFilter === 'leadtime' ? 'bg-violet-600 text-white border-violet-600' : 'bg-violet-50 text-violet-700 border-violet-200'
            }`}
          >
            {leadTimeCount} Items with Lead Time
          </button>
          <button
            type="button"
            onClick={() => setStatusFilter(statusFilter === 'overdue' ? 'all' : 'overdue')}
            className={`px-2.5 py-1 rounded-full text-[11px] font-semibold border transition-colors ${
              statusFilter === 'overdue' ? 'bg-rose-600 text-white border-rose-600' : 'bg-rose-50 text-rose-700 border-rose-200'
            }`}
          >
            {overdueCount} Overdue Items
          </button>

          <div className="flex items-center border border-slate-200 rounded-lg overflow-hidden ml-1">
            <button
              type="button"
              onClick={() => setViewMode('grid')}
              title="Grid View"
              className={`p-1.5 ${viewMode === 'grid' ? 'bg-violet-600 text-white' : 'bg-white text-slate-600 hover:bg-slate-50'}`}
            >
              <List className="w-4 h-4" />
            </button>
            <button
              type="button"
              onClick={() => setViewMode('card')}
              title="Card View"
              className={`p-1.5 ${viewMode === 'card' ? 'bg-violet-600 text-white' : 'bg-white text-slate-600 hover:bg-slate-50'}`}
            >
              <LayoutGrid className="w-4 h-4" />
            </button>
          </div>

          <button
            type="button"
            onClick={() => {
              setStatusFilter('all');
              setSearch('');
            }}
            className="p-1.5 rounded-lg border border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
            title="Refresh"
          >
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Card View */}
      {viewMode === 'card' ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filtered.map((line) => {
            const isOverdue = line.dueDays < 0;
            const checked = selectedIds.includes(line.id);
            return (
              <div
                key={line.id}
                className={`bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden flex flex-col justify-between border-l-4 ${
                  isOverdue ? 'border-l-rose-500' : 'border-l-violet-600'
                }`}
              >
                <div className="p-3.5 space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleSelect(line.id)}
                        className="rounded border-slate-300 text-violet-600"
                      />
                      <span className="font-mono font-bold text-sm text-violet-700">{line.id}</span>
                    </label>
                    <div className="text-right">
                      <div className="text-[11px] text-slate-500">{line.requester}</div>
                      <div className={`text-[11px] font-bold flex items-center justify-end gap-1 ${isOverdue ? 'text-rose-600' : 'text-violet-600'}`}>
                        {line.dueDays} {Math.abs(line.dueDays) === 1 ? 'day' : 'days'}
                        <Flag className="w-3 h-3" />
                      </div>
                    </div>
                  </div>

                  <div>
                    <div className="text-sm font-semibold text-slate-900">{line.description}</div>
                    {line.hasWarning && (
                      <div className="text-[11px] text-rose-600 flex items-center gap-1 mt-0.5">
                        <AlertCircle className="w-3.5 h-3.5" /> Missing supplier quote
                      </div>
                    )}
                    {line.lineText && (
                      <div className="text-[11px] text-slate-400 italic mt-0.5">i {line.lineText}</div>
                    )}
                  </div>

                  <div className="flex items-center justify-between text-[11px] text-slate-600 pt-1">
                    <span className="font-mono text-slate-500">{line.itemCode}</span>
                    <div className="flex items-center gap-3">
                      <span className="inline-flex items-center gap-1"><Package className="w-3 h-3 text-slate-400" /> {line.qty}</span>
                      <span className="inline-flex items-center gap-1 font-semibold text-slate-800"><Tag className="w-3 h-3 text-slate-400" /> {line.price}</span>
                    </div>
                  </div>
                </div>

                <div className="px-3.5 py-2 bg-slate-50 border-t border-slate-100 flex items-center justify-between text-[11px]">
                  <span className="font-mono font-medium text-slate-700">{line.supplier}</span>
                  <Badge variant={line.convType === 'PO' ? 'blue' : 'orange'}>{line.convType}</Badge>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        /* Grid View */
        <Card className="p-4 overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500 bg-slate-50">
              <tr>
                <th className="py-2 px-2"></th>
                <th className="py-2 px-2">Due Days</th>
                <th className="py-2 px-2">Due Date</th>
                <th className="py-2 px-2">Requisition Line</th>
                <th className="py-2 px-2">Line Text</th>
                <th className="py-2 px-2">Item Description</th>
                <th className="py-2 px-2">Requester</th>
                <th className="py-2 px-2">Source / Supplier</th>
                <th className="py-2 px-2">Conv. Type</th>
                <th className="py-2 px-2">Item</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((line) => (
                <tr key={line.id} className="hover:bg-slate-50">
                  <td className="py-2 px-2">
                    <input
                      type="checkbox"
                      checked={selectedIds.includes(line.id)}
                      onChange={() => toggleSelect(line.id)}
                      className="rounded border-slate-300 text-violet-600"
                    />
                  </td>
                  <td className={`py-2 px-2 font-bold ${line.dueDays < 0 ? 'text-rose-600' : 'text-violet-700'}`}>
                    {line.dueDays}
                  </td>
                  <td className="py-2 px-2">{line.dueDate}</td>
                  <td className="py-2 px-2 font-mono font-semibold text-violet-700">{line.id}</td>
                  <td className="py-2 px-2 text-slate-500 italic">{line.lineText || '-'}</td>
                  <td className="py-2 px-2 font-medium text-slate-800">{line.description}</td>
                  <td className="py-2 px-2">{line.requester}</td>
                  <td className="py-2 px-2 font-mono">{line.supplier}</td>
                  <td className="py-2 px-2">
                    <Badge variant={line.convType === 'PO' ? 'blue' : 'orange'}>{line.convType}</Badge>
                  </td>
                  <td className="py-2 px-2 font-mono">{line.itemCode}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {/* Footer */}
      <div className="flex items-center justify-between text-[11px] text-slate-500 px-1">
        <span>Displaying: 1 - {filtered.length} of {filtered.length}</span>
        <span>Page 1 of 1</span>
      </div>
    </div>
  );
};
