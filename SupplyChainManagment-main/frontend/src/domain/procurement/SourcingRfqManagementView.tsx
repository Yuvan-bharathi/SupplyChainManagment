import React, { useState } from 'react';
import {
  Share2,
  History,
  Send,
  CheckCircle2,
  Clock,
  Ban,
  Award,
  X,
  TrendingDown,
  ShoppingCart,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';

interface QuotationRow {
  id: string;
  supplier: string;
  address: string;
  status: 'In Preparation' | 'Completed' | 'Awarded';
  netValue: string;
  date: string;
  fullyQuoted: string;
  bestPriced: string;
}

const INITIAL_QUOTATIONS: QuotationRow[] = [
  { id: '8000000047', supplier: 'DC Walldorf (1050)', address: 'Hasso-Plattner-Ring 7, Walldorf, Germany', status: 'In Preparation', netValue: '0.00 EUR', date: '2026-12-08', fullyQuoted: '1/1', bestPriced: '1/1' },
  { id: '8000000050', supplier: 'Inlandslieferant DE 2 (10300001)', address: '23 India Hullerner Strasse, Haltern, Germany', status: 'Completed', netValue: '850.00 EUR', date: '2026-12-08', fullyQuoted: '1/1', bestPriced: '1/1' },
  { id: '8000000046', supplier: 'DEMO (51)', address: '10367 Berlin, Germany', status: 'Completed', netValue: '920.00 EUR', date: '2026-12-07', fullyQuoted: '1/1', bestPriced: '0/1' },
  { id: '8000000048', supplier: 'DC 1735 (1735)', address: 'Munich, Germany', status: 'Awarded', netValue: '1,000.00 EUR', date: '2026-12-06', fullyQuoted: '1/1', bestPriced: '0/1' },
];

const QUOTE_MATRIX = [
  {
    item: 'WIDG-A',
    qty: 5,
    quotes: [
      { supplier: 'Outback CNC', price: '$3,750', days: '28 days', best: false },
      { supplier: "Bob's Machining", price: '$3,550', days: '21 days', best: false },
      { supplier: 'JIT Precision', price: '$4,750', days: '10 days', best: false },
      { supplier: 'CNC Ya Later', price: '$2,250', days: '14 days', best: true },
    ],
  },
  {
    item: 'WIDG-B',
    qty: 5,
    quotes: [
      { supplier: 'Outback CNC', price: '$4,000', days: '28 days', best: false },
      { supplier: "Bob's Machining", price: '$3,250', days: '21 days', best: false },
      { supplier: 'JIT Precision', price: '$3,725', days: '10 days', best: false },
      { supplier: 'CNC Ya Later', price: '$2,500', days: '14 days', best: true },
    ],
  },
  {
    item: 'WIDG-C',
    qty: 3,
    quotes: [
      { supplier: 'Outback CNC', price: '$2,850', days: '28 days', best: false },
      { supplier: "Bob's Machining", price: '$2,070', days: '21 days', best: false },
      { supplier: 'JIT Precision', price: '$1,650', days: '10 days', best: true },
      { supplier: 'CNC Ya Later', price: '$1,935', days: '14 days', best: false },
    ],
  },
  {
    item: 'WIDG-D',
    qty: 3,
    quotes: [
      { supplier: 'Outback CNC', price: '-', days: '-', best: false },
      { supplier: "Bob's Machining", price: '$3,375', days: '21 days', best: false },
      { supplier: 'JIT Precision', price: '$3,600', days: '10 days', best: false },
      { supplier: 'CNC Ya Later', price: '$2,385', days: '14 days', best: true },
    ],
  },
  {
    item: 'WIDG-E',
    qty: 3,
    quotes: [
      { supplier: 'Outback CNC', price: '-', days: '-', best: false },
      { supplier: "Bob's Machining", price: '$3,375', days: '21 days', best: true },
      { supplier: 'JIT Precision', price: '$3,900', days: '10 days', best: false },
      { supplier: 'CNC Ya Later', price: '$3,900', days: '14 days', best: false },
    ],
  },
];

export const SourcingRfqManagementView: React.FC = () => {
  const [rfqId, setRfqId] = useState('7000000091');
  const [quotations, setQuotations] = useState<QuotationRow[]>(INITIAL_QUOTATIONS);
  const [selectedQuoteIds, setSelectedQuoteIds] = useState<string[]>([]);
  const [selectedMatrix, setSelectedMatrix] = useState<Record<string, string>>({
    'WIDG-A': 'CNC Ya Later',
    'WIDG-B': 'CNC Ya Later',
    'WIDG-C': 'JIT Precision',
    'WIDG-D': 'CNC Ya Later',
    'WIDG-E': "Bob's Machining",
  });
  const [showActivity, setShowActivity] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2600);
  };

  const toggleQuote = (id: string) => {
    setSelectedQuoteIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const awardSelected = () => {
    if (selectedQuoteIds.length === 0) return;
    setQuotations((prev) =>
      prev.map((q) => (selectedQuoteIds.includes(q.id) ? { ...q, status: 'Awarded' } : q))
    );
    showToast(`Awarded quotation(s): ${selectedQuoteIds.join(', ')}`);
  };

  return (
    <div className="space-y-4 text-xs">
      {/* Top Header */}
      <Card className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <h1 className="text-lg font-bold text-slate-900">Compare {rfqId}</h1>
            <select
              value={rfqId}
              onChange={(e) => setRfqId(e.target.value)}
              className="h-7 px-2 rounded border border-slate-200 bg-white font-mono text-xs"
            >
              <option value="7000000091">7000000091 (SILK-00002)</option>
              <option value="7000000092">7000000092 (OLED-REQ-04)</option>
            </select>
            <Badge variant="green">Published</Badge>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={() => showToast('RFQ link copied to clipboard.')} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
              <Share2 className="w-3.5 h-3.5" /> Share
            </button>
            <button type="button" onClick={() => setShowActivity(true)} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white font-medium text-slate-700 hover:bg-slate-50">
              <History className="w-3.5 h-3.5" /> Activity
            </button>
            <button type="button" onClick={() => showToast(`RFQ ${rfqId} sent to invited suppliers.`)} className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700">
              <Send className="w-3.5 h-3.5" /> Send to Suppliers
            </button>
          </div>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-5 gap-4 pt-2 border-t border-slate-100">
          <div className="space-y-0.5 text-[11px] text-slate-600">
            <div>Created By: <span className="font-semibold text-slate-800">Example Purchaser</span></div>
            <div>Created On: <span className="font-medium">2026-12-01</span></div>
            <div>RFQ Type: <span className="font-medium">Int. Sourcing Req.</span></div>
          </div>
          <div>
            <div className="text-[11px] text-slate-500">Status</div>
            <div className="text-base font-bold text-slate-900">Published</div>
          </div>
          <div>
            <div className="text-[11px] text-slate-500">Quotation Deadline</div>
            <div className="text-base font-bold text-slate-900">2026-12-23</div>
          </div>
          <div className="flex items-center gap-2.5">
            <svg viewBox="0 0 36 36" className="w-9 h-9 -rotate-90">
              <circle cx="18" cy="18" r="14" fill="none" stroke="#E2E8F0" strokeWidth="6" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#7C3AED" strokeWidth="6" strokeDasharray="70 88" />
            </svg>
            <div>
              <div className="text-[11px] text-slate-500">Invited Bidders</div>
              <div className="text-base font-bold text-slate-900">4 / 5</div>
            </div>
          </div>
          <div className="space-y-1">
            <div className="flex justify-between text-[11px]">
              <span className="text-slate-500">Target Value</span>
              <span className="font-bold text-slate-900">1,000.00 EUR</span>
            </div>
            <div className="h-1.5 bg-violet-600 rounded-full w-full" />
            <div className="flex justify-between text-[11px]">
              <span className="text-slate-500">Best Quotation</span>
              <span className="font-bold text-emerald-700">850.00 EUR</span>
            </div>
          </div>
        </div>

        {/* Bid Status Columns (inside same card) */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 pt-3 border-t border-slate-100">
          <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1.5">
            <div className="flex items-center gap-1.5 font-semibold text-slate-700"><Ban className="w-3.5 h-3.5 text-slate-400" /> No Bid</div>
            <div className="font-semibold text-slate-800">Northwest Production Source</div>
            <div className="text-[10px] text-slate-400">Last activity 7 days ago</div>
          </div>
          <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1.5">
            <div className="flex items-center gap-1.5 font-semibold text-slate-700"><Clock className="w-3.5 h-3.5 text-amber-500" /> Open</div>
            <div className="text-slate-500">1 supplier reviewing</div>
          </div>
          <div className="p-2.5 rounded-lg border border-emerald-200 bg-emerald-50/60 space-y-1.5">
            <div className="flex items-center gap-1.5 font-semibold text-emerald-800"><CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" /> Completed</div>
            <div className="text-emerald-700 font-medium">4 supplier quotes received</div>
          </div>
        </div>
      </Card>

      {toast && (
        <div className="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 font-medium flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4" />
          {toast}
        </div>
      )}

      {/* Quotes Comparison Matrix */}
      <Card className="p-4 space-y-3 overflow-x-auto shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-slate-900">Quotes Comparison Matrix</h2>
            <p className="text-[11px] text-slate-500">Click any supplier cell to select the preferred quote per line item.</p>
          </div>
          <div className="flex items-center gap-3">
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 font-semibold text-[11px] border border-emerald-200">
              <TrendingDown className="w-3.5 h-3.5" /> Est. Savings: $3,815 (24%)
            </span>
            <button
              type="button"
              onClick={() => showToast(`Draft POs generated for ${Object.keys(selectedMatrix).length} selected line items.`)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-900 text-white font-semibold hover:bg-slate-800"
            >
              <ShoppingCart className="w-3.5 h-3.5" /> Create PO from Selection
            </button>
          </div>
        </div>
        <table className="w-full text-left text-xs whitespace-nowrap">
          <thead className="border-b border-slate-200 text-slate-600 bg-slate-50">
            <tr>
              <th className="py-2 px-3">Item</th>
              <th className="py-2 px-3">Qty</th>
              <th className="py-2 px-3">Outback CNC</th>
              <th className="py-2 px-3">Bob&apos;s Machining</th>
              <th className="py-2 px-3">JIT Precision</th>
              <th className="py-2 px-3">CNC Ya Later</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {QUOTE_MATRIX.map((row) => (
              <tr key={row.item}>
                <td className="py-2.5 px-3 font-mono font-semibold text-slate-900">{row.item}</td>
                <td className="py-2.5 px-3">{row.qty}</td>
                {row.quotes.map((q) => {
                  const isSelected = selectedMatrix[row.item] === q.supplier;
                  return (
                    <td key={q.supplier} className="py-2 px-2">
                      <button
                        type="button"
                        disabled={q.price === '-'}
                        onClick={() => setSelectedMatrix((prev) => ({ ...prev, [row.item]: q.supplier }))}
                        className={`w-full text-left p-2 rounded-lg border transition-all ${
                          isSelected
                            ? 'border-violet-600 bg-violet-50/80 ring-2 ring-violet-100 shadow-sm'
                            : 'border-slate-200 bg-white hover:border-slate-300'
                        } disabled:opacity-50 disabled:cursor-not-allowed`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className={`font-bold ${q.best ? 'text-emerald-700' : 'text-slate-800'}`}>{q.price}</span>
                          {q.best && (
                            <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 text-[9px] font-bold">BEST</span>
                          )}
                        </div>
                        <div className="text-[10px] text-slate-500 mt-0.5">{q.days}</div>
                      </button>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      {/* Quotations Table */}
      <Card className="p-4 space-y-3 overflow-x-auto">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold text-slate-900">Quotations ({quotations.length})</h2>
          <button
            type="button"
            disabled={selectedQuoteIds.length === 0}
            onClick={awardSelected}
            className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-violet-600 text-white font-semibold disabled:opacity-40 hover:bg-violet-700"
          >
            <Award className="w-3.5 h-3.5" /> Award Selected
          </button>
        </div>
        <table className="w-full text-left text-xs whitespace-nowrap">
          <thead className="border-b border-slate-200 text-slate-500">
            <tr>
              <th className="py-2 pr-2"></th>
              <th className="py-2 pr-3">Supplier Quotation</th>
              <th className="py-2 pr-3">Supplier</th>
              <th className="py-2 pr-3">Address</th>
              <th className="py-2 pr-3">Status</th>
              <th className="py-2 pr-3">Total Net Value</th>
              <th className="py-2 pr-3">Quotation Date</th>
              <th className="py-2 pr-3">Fully Quoted</th>
              <th className="py-2">Best-Priced</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {quotations.map((q) => {
              const isBestQuote = q.id === '8000000050';
              return (
              <tr key={q.id} className={isBestQuote ? 'bg-emerald-50/70 hover:bg-emerald-50' : 'hover:bg-slate-50'}>
                <td className="py-2.5 pr-2">
                  <input
                    type="checkbox"
                    checked={selectedQuoteIds.includes(q.id)}
                    onChange={() => toggleQuote(q.id)}
                    className="rounded border-slate-300 text-violet-600"
                  />
                </td>
                <td className="py-2.5 pr-3 font-mono font-semibold text-violet-700">
                  <div className="flex items-center gap-1.5">
                    <span>{q.id}</span>
                    {isBestQuote && (
                      <span className="px-1.5 py-0.5 rounded bg-emerald-600 text-white text-[9px] font-bold">BEST</span>
                    )}
                  </div>
                </td>
                <td className="py-2.5 pr-3 font-medium text-slate-800">{q.supplier}</td>
                <td className="py-2.5 pr-3 text-slate-500">{q.address}</td>
                <td className="py-2.5 pr-3">
                  <Badge variant={q.status === 'Awarded' ? 'green' : q.status === 'Completed' ? 'blue' : 'orange'}>
                    {q.status}
                  </Badge>
                </td>
                <td className={`py-2.5 pr-3 font-semibold ${isBestQuote ? 'text-emerald-700 font-bold' : ''}`}>{q.netValue}</td>
                <td className="py-2.5 pr-3">{q.date}</td>
                <td className="py-2.5 pr-3">{q.fullyQuoted}</td>
                <td className="py-2.5">{q.bestPriced}</td>
              </tr>
              );
            })}
          </tbody>
        </table>
      </Card>

      {/* Activity Slide-Over Drawer */}
      {showActivity && (
        <div className="fixed inset-y-0 right-0 w-full max-w-sm bg-white border-l border-slate-200 shadow-2xl z-50 flex flex-col">
          <div className="p-4 border-b border-slate-200 flex items-center justify-between">
            <h3 className="text-sm font-bold text-slate-900">RFQ Activity Log — {rfqId}</h3>
            <button type="button" onClick={() => setShowActivity(false)} className="p-1 rounded hover:bg-slate-100"><X className="w-4 h-4" /></button>
          </div>
          <div className="p-4 space-y-3 text-xs">
            {[
              { time: '2026-12-08 14:20', text: 'Inlandslieferant DE 2 submitted quote 8000000050 (850.00 EUR).' },
              { time: '2026-12-07 11:05', text: 'DEMO (51) submitted quote 8000000046 (920.00 EUR).' },
              { time: '2026-12-06 09:30', text: 'RFQ published to 5 invited suppliers.' },
            ].map((item) => (
              <div key={item.time} className="p-2.5 rounded-lg border border-slate-200 bg-slate-50">
                <div className="text-[10px] text-slate-400 font-mono">{item.time}</div>
                <div className="text-slate-700 mt-0.5">{item.text}</div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
