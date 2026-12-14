import React, { useState } from 'react';
import { CheckCircle2, RefreshCw, ShieldCheck, XCircle } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { INITIAL_ORDERS } from './salesService';

type ValStatus = 'Passed' | 'Failed' | 'Warning' | 'Needs Manual Review';

interface ValRow {
  id: string;
  check: string;
  result: ValStatus;
  details: string;
  source: string;
}

const VALIDATIONS_BY_ORDER: Record<string, ValRow[]> = {
  'SO-2026-0511': [
    { id: '1', check: 'Customer Validation', result: 'Passed', details: 'Customer CUST-1001 exists and is active', source: 'Customer Master' },
    { id: '2', check: 'PO Validation', result: 'Passed', details: 'PO APX/PO/2026/8810 & PDF valid', source: 'Intake' },
    { id: '3', check: 'Duplicate Validation', result: 'Passed', details: 'Unique PO for customer', source: 'Order Book' },
    { id: '4', check: 'Material Validation', result: 'Passed', details: 'SKU-BCP-400 active', source: 'Material Master' },
    { id: '5', check: 'Quantity Validation', result: 'Passed', details: '3,200 PCS within limits', source: 'Sales Rules' },
    { id: '6', check: 'Plant Validation', result: 'Passed', details: 'Plant P01 qualified', source: 'Plant Routing' },
    { id: '7', check: 'Date Validation', result: 'Passed', details: '2026-12-20 valid working day', source: 'Calendar' },
    { id: '8', check: 'Address Validation', result: 'Passed', details: 'Sriperumbudur address verified', source: 'Customer Master' },
    { id: '9', check: 'Commercial Validation', result: 'Passed', details: 'INR, Net 45, RATE-APX-2026 valid', source: 'Commercial' },
  ],
  'SO-2026-0512': [
    { id: '1', check: 'Customer Validation', result: 'Passed', details: 'Customer CUST-1002 active', source: 'Customer Master' },
    { id: '2', check: 'PO Validation', result: 'Passed', details: 'PO ORN/2026/4402 valid', source: 'Intake' },
    { id: '3', check: 'Duplicate Validation', result: 'Passed', details: 'Unique PO', source: 'Order Book' },
    { id: '4', check: 'Material Validation', result: 'Passed', details: 'SKU-HMB-120 active', source: 'Material Master' },
    { id: '5', check: 'Quantity Validation', result: 'Passed', details: '600 PCS valid', source: 'Sales Rules' },
    { id: '6', check: 'Plant Validation', result: 'Passed', details: 'Plant P02 qualified', source: 'Plant Routing' },
    { id: '7', check: 'Date Validation', result: 'Warning', details: '2026-12-16 is tight lead time', source: 'Lead Time Policy' },
    { id: '8', check: 'Address Validation', result: 'Failed', details: 'Ship-to PIN code missing', source: 'Customer Master' },
    { id: '9', check: 'Commercial Validation', result: 'Needs Manual Review', details: 'Payment terms require confirmation', source: 'Commercial' },
  ],
};

export const OrderValidationView: React.FC = () => {
  const { navigate } = useRouter();
  const [orderId, setOrderId] = useState(INITIAL_ORDERS[0].id);
  const [rows, setRows] = useState<ValRow[]>(VALIDATIONS_BY_ORDER['SO-2026-0511']);
  const [msg, setMsg] = useState<string | null>(null);

  const hasFailure = rows.some((r) => r.result === 'Failed');

  const switchOrder = (id: string) => {
    setOrderId(id);
    setRows(VALIDATIONS_BY_ORDER[id] ?? VALIDATIONS_BY_ORDER['SO-2026-0511']);
    setMsg(null);
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <ShieldCheck className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Order Validation</h1>
          <select
            className="px-2.5 py-1 text-xs rounded-lg border border-[var(--border-subtle)] font-mono"
            value={orderId}
            onChange={(e) => switchOrder(e.target.value)}
          >
            {INITIAL_ORDERS.map((o) => (
              <option key={o.id} value={o.id}>
                {o.id} ({o.poNumber})
              </option>
            ))}
          </select>
          <Badge variant={hasFailure ? 'red' : 'green'}>
            {hasFailure ? 'Failed — Fix Before Feasibility' : 'Valid — Ready for Feasibility'}
          </Badge>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="secondary"
            onClick={() => setMsg(`Re-ran all 9 validation checks for ${orderId}.`)}
          >
            <RefreshCw className="w-3.5 h-3.5 mr-1" />
            Re-run Validation
          </Button>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/orders/new')}>
            Correct Information
          </Button>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/communications')}>
            Request Missing Information
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setMsg(`Order ${orderId} rejected due to validation failure.`)}
          >
            <XCircle className="w-3.5 h-3.5 mr-1" />
            Reject Order
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={hasFailure}
            onClick={() => navigate('/app/sales/feasibility')}
          >
            <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
            Submit for Feasibility
          </Button>
        </div>
      </div>

      {msg && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-xs text-emerald-900">
          {msg}
        </Card>
      )}

      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Check</th>
                <th className="py-2 pr-3">Result</th>
                <th className="py-2 pr-3">Details</th>
                <th className="py-2">Source</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {rows.map((r) => (
                <tr key={r.id} className="hover:bg-[var(--bg-surface-hover)]">
                  <td className="py-2.5 pr-3 font-medium text-[var(--text-primary)]">{r.check}</td>
                  <td className="py-2.5 pr-3">
                    <Badge
                      variant={
                        r.result === 'Passed'
                          ? 'green'
                          : r.result === 'Failed'
                            ? 'red'
                            : 'orange'
                      }
                    >
                      {r.result}
                    </Badge>
                  </td>
                  <td className="py-2.5 pr-3 text-[var(--text-secondary)]">{r.details}</td>
                  <td className="py-2.5">{r.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
