import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Loader2,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { apiClient } from '@/services/api/client';
import { INITIAL_ORDERS } from './salesService';

type ValStatus = 'Pending' | 'Checking' | 'Passed' | 'Failed' | 'Warning' | 'Needs Manual Review';

interface ValRow {
  id: string;
  check: string;
  shortLabel?: string;
  result: ValStatus;
  details: string;
  source: string;
}

const STAGE_TEMPLATES: ValRow[] = [
  { id: '1', check: 'Customer Validation', shortLabel: 'Customer', result: 'Pending', details: 'Queued for Customer Master check...', source: 'Customer Master' },
  { id: '2', check: 'PO Validation', shortLabel: 'PO Ref', result: 'Pending', details: 'Queued for PO & attachment check...', source: 'Intake' },
  { id: '3', check: 'Duplicate Validation', shortLabel: 'Duplicate', result: 'Pending', details: 'Queued for duplicate PO check...', source: 'Order Book' },
  { id: '4', check: 'Material Validation', shortLabel: 'Material', result: 'Pending', details: 'Queued for SKU & BOM check...', source: 'Material Master' },
  { id: '5', check: 'Quantity Validation', shortLabel: 'Quantity', result: 'Pending', details: 'Queued for order quantity limits...', source: 'Sales Rules' },
  { id: '6', check: 'Plant Validation', shortLabel: 'Plant', result: 'Pending', details: 'Queued for plant qualification...', source: 'Plant Routing' },
  { id: '7', check: 'Date Validation', shortLabel: 'Delivery Date', result: 'Pending', details: 'Queued for working-day calendar check...', source: 'Calendar' },
  { id: '8', check: 'Address Validation', shortLabel: 'Ship-To', result: 'Pending', details: 'Queued for delivery address check...', source: 'Customer Master' },
  { id: '9', check: 'Commercial Validation', shortLabel: 'Commercial', result: 'Pending', details: 'Queued for currency & payment terms...', source: 'Commercial' },
];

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
  const [orders, setOrders] = useState<Array<{ id: string; poNumber: string; customerName: string }>>(
    INITIAL_ORDERS.map((o) => ({ id: o.id, poNumber: o.poNumber, customerName: o.customerName })),
  );
  const [orderId, setOrderId] = useState('');
  const [rows, setRows] = useState<ValRow[]>(STAGE_TEMPLATES);
  const [validating, setValidating] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const runTokenRef = useRef(0);

  const hasFailure = rows.some((r) => r.result === 'Failed');
  const completedCount = rows.filter((r) => r.result === 'Passed' || r.result === 'Warning' || r.result === 'Failed').length;
  const passedCount = rows.filter((r) => r.result === 'Passed').length;
  const warningCount = rows.filter((r) => r.result === 'Warning').length;
  const failedCount = rows.filter((r) => r.result === 'Failed').length;

  const runValidation = async (targetId: string) => {
    if (!targetId) return;
    const token = ++runTokenRef.current;
    setValidating(true);
    setMsg(`Running 9-stage dynamic validation for ${targetId}...`);
    setRows(
      STAGE_TEMPLATES.map((t, idx) => ({
        ...t,
        result: idx === 0 ? 'Checking' : 'Pending',
        details: idx === 0 ? `Checking ${t.check.toLowerCase()}...` : 'Waiting in pipeline...',
      })),
    );

    try {
      const res = await apiClient.post<{
        ok: boolean;
        passed: boolean;
        overallStatus?: string;
        checks?: ValRow[];
      }>(`/sales/orders/${encodeURIComponent(targetId)}/validate`);
      if (runTokenRef.current !== token) return;

      const finalChecks = (res?.checks && res.checks.length > 0)
        ? res.checks.map((c, idx) => ({
            ...c,
            shortLabel: STAGE_TEMPLATES[idx]?.shortLabel ?? c.check,
          }))
        : (VALIDATIONS_BY_ORDER[targetId] ?? VALIDATIONS_BY_ORDER['SO-2026-0511']).map((c, idx) => ({
            ...c,
            shortLabel: STAGE_TEMPLATES[idx]?.shortLabel ?? c.check,
          }));

      for (let i = 0; i < finalChecks.length; i++) {
        if (runTokenRef.current !== token) return;
        setRows((prev) =>
          prev.map((row, idx) => {
            if (idx < i) return finalChecks[idx];
            if (idx === i) return finalChecks[i];
            if (idx === i + 1) {
              return {
                ...row,
                result: 'Checking',
                details: `Checking ${row.check.toLowerCase()}...`,
              };
            }
            return row;
          }),
        );
        await new Promise((r) => setTimeout(r, 110));
      }

      if (runTokenRef.current !== token) return;
      setMsg(
        `Validation complete for ${targetId}: ${res?.passed ? 'All stages passed — ready for Feasibility.' : 'Action required on failed stage(s).'}`,
      );
    } catch (err) {
      if (runTokenRef.current !== token) return;
      setRows(
        STAGE_TEMPLATES.map((t) => ({
          ...t,
          result: 'Failed',
          details: err instanceof Error ? err.message : 'Validation request failed.',
        })),
      );
      setMsg(err instanceof Error ? err.message : `Validation failed for ${targetId}.`);
    } finally {
      if (runTokenRef.current === token) {
        setValidating(false);
      }
    }
  };

  useEffect(() => {
    let active = true;
    const init = async () => {
      try {
        const res = await apiClient.get<{ items?: any[] }>('/sales/orders');
        if (!active) return;
        const loaded = (res.items ?? []).map((o) => ({
          id: o.order_id || o.id,
          poNumber: o.poNumber || o.order_id,
          customerName: o.customerName || 'Customer',
        }));
        if (loaded.length > 0) {
          setOrders(loaded);
        }
        const pendingId = sessionStorage.getItem('m360_selected_order_id');
        if (pendingId) {
          sessionStorage.removeItem('m360_selected_order_id');
          setOrderId(pendingId);
          await runValidation(pendingId);
        } else if (loaded.length > 0) {
          setOrderId(loaded[0].id);
          await runValidation(loaded[0].id);
        }
      } catch {
        // Keep fallback orders if backend unavailable
      }
    };
    void init();
    return () => {
      active = false;
    };
  }, []);

  const switchOrder = (id: string) => {
    setOrderId(id);
    setMsg(null);
    void runValidation(id);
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
            {orders.map((o) => (
              <option key={o.id} value={o.id}>
                {o.id} ({o.poNumber})
              </option>
            ))}
          </select>
          <Badge variant={validating ? 'blue' : hasFailure ? 'red' : 'green'}>
            {validating
              ? 'Validating Stages...'
              : hasFailure
                ? 'Failed — Fix Before Feasibility'
                : 'Valid — Ready for Feasibility'}
          </Badge>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={validating}
            onClick={() => void runValidation(orderId)}
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1 ${validating ? 'animate-spin' : ''}`} />
            {validating ? 'Validating...' : 'Re-run Validation'}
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
            disabled={hasFailure || validating}
            onClick={() => {
              sessionStorage.setItem('m360_feasibility_order_id', orderId);
              navigate('/app/sales/feasibility');
            }}
          >
            <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
            Submit for Feasibility
          </Button>
        </div>
      </div>

      {msg && (
        <Card className={`p-3 border text-xs ${hasFailure ? 'border-rose-300 bg-rose-50 text-rose-900' : 'border-emerald-300 bg-emerald-50 text-emerald-900'}`}>
          {msg}
        </Card>
      )}

      {/* Visual Stage-by-Stage Pipeline */}
      <Card className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="font-semibold text-[var(--text-primary)]">
            Validation Pipeline Progress ({completedCount} / {rows.length} stages)
          </div>
          <div className="flex items-center gap-2">
            <Badge variant="green">{passedCount} Passed</Badge>
            {warningCount > 0 && <Badge variant="orange">{warningCount} Warning</Badge>}
            {failedCount > 0 && <Badge variant="red">{failedCount} Failed</Badge>}
          </div>
        </div>
        <div className="w-full h-2 rounded-full bg-slate-100 overflow-hidden">
          <div
            className={`h-full transition-all duration-300 ${hasFailure ? 'bg-rose-500' : 'bg-emerald-500'}`}
            style={{ width: `${Math.round((completedCount / Math.max(1, rows.length)) * 100)}%` }}
          />
        </div>
        <div className="grid grid-cols-3 sm:grid-cols-5 lg:grid-cols-9 gap-2">
          {rows.map((r, idx) => {
            const boxCls =
              r.result === 'Passed'
                ? 'border-emerald-300 bg-emerald-50 text-emerald-900'
                : r.result === 'Failed'
                  ? 'border-rose-300 bg-rose-50 text-rose-900'
                  : r.result === 'Warning'
                    ? 'border-amber-300 bg-amber-50 text-amber-900'
                    : r.result === 'Checking'
                      ? 'border-purple-400 bg-purple-50 text-purple-900'
                      : 'border-slate-200 bg-slate-50 text-slate-500';
            return (
              <div key={r.id} className={`p-2 rounded-lg border text-[11px] flex flex-col gap-1 transition-colors ${boxCls}`}>
                <div className="flex items-center justify-between">
                  <span className="font-mono font-semibold">#{idx + 1}</span>
                  {r.result === 'Passed' && <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />}
                  {r.result === 'Failed' && <XCircle className="w-3.5 h-3.5 text-rose-600" />}
                  {r.result === 'Warning' && <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />}
                  {r.result === 'Checking' && <Loader2 className="w-3.5 h-3.5 text-purple-600 animate-spin" />}
                  {r.result === 'Pending' && <Clock className="w-3.5 h-3.5 text-slate-400" />}
                </div>
                <div className="font-medium truncate">{r.shortLabel ?? r.check}</div>
              </div>
            );
          })}
        </div>
      </Card>

      <Card className="p-4">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Stage</th>
                <th className="py-2 pr-3">Check</th>
                <th className="py-2 pr-3">Result</th>
                <th className="py-2 pr-3">Details</th>
                <th className="py-2">Source</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {rows.map((r, idx) => (
                <tr key={r.id} className="hover:bg-[var(--bg-surface-hover)]">
                  <td className="py-2.5 pr-3 font-mono text-[var(--text-muted)]">0{idx + 1}</td>
                  <td className="py-2.5 pr-3 font-medium text-[var(--text-primary)]">{r.check}</td>
                  <td className="py-2.5 pr-3">
                    <Badge
                      variant={
                        r.result === 'Passed'
                          ? 'green'
                          : r.result === 'Failed'
                            ? 'red'
                            : r.result === 'Checking'
                              ? 'blue'
                              : r.result === 'Pending'
                                ? 'neutral'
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
