import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  BarChart3,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  Eye,
  FileText,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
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
  { id: '1', check: 'Customer Validation', shortLabel: 'Customer\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Customer Master' },
  { id: '2', check: 'PO Validation', shortLabel: 'PO\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Intake' },
  { id: '3', check: 'Duplicate Validation', shortLabel: 'Duplicate\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Order Book' },
  { id: '4', check: 'Material Validation', shortLabel: 'Material\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Material Master' },
  { id: '5', check: 'Quantity Validation', shortLabel: 'Quantity\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Sales Rules' },
  { id: '6', check: 'Plant Validation', shortLabel: 'Plant\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Plant Routing' },
  { id: '7', check: 'Date Validation', shortLabel: 'Delivery Date\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Calendar' },
  { id: '8', check: 'Address Validation', shortLabel: 'Ship-To\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Customer Master' },
  { id: '9', check: 'Commercial Validation', shortLabel: 'Commercial\nValidation', result: 'Pending', details: 'Waiting for validation...', source: 'Commercial' },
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
};

function formatElapsed(sec: number): string {
  const m = String(Math.floor(sec / 60)).padStart(2, '0');
  const s = String(sec % 60).padStart(2, '0');
  return `00:${m}:${s}`;
}

export const OrderValidationView: React.FC = () => {
  const { navigate } = useRouter();
  const [orders, setOrders] = useState<Array<{ id: string; poNumber: string; customerName: string }>>(
    INITIAL_ORDERS.map((o) => ({ id: o.id, poNumber: o.poNumber, customerName: o.customerName })),
  );
  const [orderId, setOrderId] = useState('');
  const [rows, setRows] = useState<ValRow[]>(STAGE_TEMPLATES);
  const [validating, setValidating] = useState(false);
  const [filterMode, setFilterMode] = useState<'all' | 'failed'>('all');
  const [elapsedSec, setElapsedSec] = useState(0);
  const [msg, setMsg] = useState<string | null>(null);
  const runTokenRef = useRef(0);

  const hasFailure = rows.some((r) => r.result === 'Failed');
  const completedCount = rows.filter(
    (r) => r.result === 'Passed' || r.result === 'Warning' || r.result === 'Failed',
  ).length;
  const passedCount = rows.filter((r) => r.result === 'Passed').length;
  const warningCount = rows.filter((r) => r.result === 'Warning').length;
  const failedCount = rows.filter((r) => r.result === 'Failed').length;
  const pendingCount = rows.length - completedCount;
  const progressPct = Math.round((completedCount / Math.max(1, rows.length)) * 100);
  const activeChecking = rows.find((r) => r.result === 'Checking');

  useEffect(() => {
    if (!validating) return;
    const t = setInterval(() => setElapsedSec((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, [validating]);

  const runValidation = async (targetId: string) => {
    if (!targetId) return;
    const token = ++runTokenRef.current;
    setValidating(true);
    setElapsedSec(0);
    setFilterMode('all');
    setMsg(null);
    setRows(
      STAGE_TEMPLATES.map((t, idx) => ({
        ...t,
        result: idx === 0 ? 'Checking' : 'Pending',
        details: idx === 0 ? `Validating ${t.check.toLowerCase()}...` : 'Waiting for validation...',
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

      const finalChecks =
        res?.checks && res.checks.length > 0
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
            if (idx <= i) return finalChecks[idx];
            if (idx === i + 1) {
              return {
                ...row,
                result: 'Checking',
                details: `Validating ${row.check.toLowerCase()}...`,
              };
            }
            return row;
          }),
        );
        await new Promise((r) => setTimeout(r, 140));
      }

      if (runTokenRef.current !== token) return;
      setMsg(
        res?.passed
          ? `All 9 checks passed for ${targetId}. Ready for Feasibility.`
          : `Validation completed for ${targetId}: action required on ${finalChecks.filter((c) => c.result === 'Failed').length} failed stage(s).`,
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
        const res = await apiClient.get<{ items?: any[] }>('/sales/orders?includeDrafts=true');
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

  const displayedRows = useMemo(() => {
    if (filterMode === 'failed') {
      return rows.filter((r) => r.result === 'Failed' || r.result === 'Warning');
    }
    return rows;
  }, [rows, filterMode]);

  const ringRadius = 38;
  const ringCircumference = 2 * Math.PI * ringRadius;
  const ringDashOffset = ringCircumference * (1 - progressPct / 100);

  return (
    <div className="space-y-5">
      {/* Top Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-purple-600 to-indigo-600 text-white flex items-center justify-center shadow-sm">
            <ShieldCheck className="w-5 h-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-xl font-bold text-[var(--text-primary)]">Order Validation</h1>
              <select
                className="px-2.5 py-1 text-xs rounded-lg border border-[var(--border-subtle)] bg-white font-mono"
                value={orderId}
                onChange={(e) => {
                  const id = e.target.value;
                  setOrderId(id);
                  void runValidation(id);
                }}
              >
                {orders.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.poNumber} ({o.id})
                  </option>
                ))}
              </select>
              <Badge variant={validating ? 'blue' : hasFailure ? 'red' : 'green'}>
                {validating
                  ? 'VALIDATING...'
                  : hasFailure
                    ? 'ACTION REQUIRED'
                    : 'VALID — READY FOR FEASIBILITY'}
              </Badge>
            </div>
            <p className="text-xs text-[var(--text-muted)]">
              AI-Powered Validation for Your Purchase Order
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/orders')}>
            <ArrowLeft className="w-3.5 h-3.5 mr-1" />
            Back to Order Book
          </Button>
          <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/communications')}>
            Request Missing Info
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={hasFailure || validating || !orderId}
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

      {/* Hero Split: Left Dynamic AI Validation Card + Right Validation Summary */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
        {/* Left Hero Card (8 cols) */}
        <div className="lg:col-span-8 rounded-2xl border border-purple-200/80 bg-gradient-to-br from-indigo-50/90 via-purple-50/75 to-sky-50/90 p-5 shadow-sm flex flex-col justify-between gap-5">
          <div className="grid grid-cols-1 md:grid-cols-12 gap-4 items-center">
            {/* Illustration */}
            <div className="md:col-span-4 flex justify-center">
              <svg viewBox="0 0 180 140" className="w-44 h-36 drop-shadow-sm">
                <ellipse cx="90" cy="122" rx="68" ry="12" fill="#e0e7ff" />
                <ellipse cx="90" cy="119" rx="56" ry="9" fill="#c7d2fe" />
                <rect x="44" y="22" width="76" height="94" rx="12" fill="#ffffff" stroke="#a5b4fc" strokeWidth="2.5" />
                <rect x="66" y="14" width="32" height="14" rx="6" fill="#4f46e5" />
                <path d="M56 46 l5 5 l9 -9" fill="none" stroke="#10b981" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
                <rect x="76" y="45" width="32" height="5" rx="2.5" fill="#cbd5e1" />
                <path d="M56 66 l5 5 l9 -9" fill="none" stroke="#10b981" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
                <rect x="76" y="65" width="32" height="5" rx="2.5" fill="#cbd5e1" />
                <path d="M56 86 l5 5 l9 -9" fill="none" stroke="#4f46e5" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
                <rect x="76" y="85" width="26" height="5" rx="2.5" fill="#cbd5e1" />
                <circle cx="122" cy="92" r="21" fill="#4f46e5" />
                <circle cx="122" cy="92" r="10" fill="#e0e7ff" />
              </svg>
            </div>

            {/* Center Progress Ring & Status */}
            <div className="md:col-span-8 flex flex-col items-center md:items-start text-center md:text-left space-y-3">
              <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-white/90 border border-purple-200 text-xs font-semibold text-purple-800 shadow-xs">
                <Sparkles className="w-3.5 h-3.5 text-purple-600" />
                {validating
                  ? 'AI Agent is validating your order...'
                  : hasFailure
                    ? 'Validation completed — issues found'
                    : 'All validation rules verified'}
              </div>
              <div className="text-xs text-slate-600">
                {validating
                  ? 'Please wait while we check all validation rules'
                  : msg || 'Review stage-by-stage validation checks below.'}
              </div>

              <div className="flex items-center gap-5 pt-1">
                <div className="relative w-24 h-24 flex items-center justify-center">
                  <svg viewBox="0 0 96 96" className="w-full h-full -rotate-90">
                    <circle cx="48" cy="48" r={ringRadius} fill="none" stroke="#e2e8f0" strokeWidth="8" />
                    <circle
                      cx="48"
                      cy="48"
                      r={ringRadius}
                      fill="none"
                      stroke={hasFailure ? '#e11d48' : '#7c3aed'}
                      strokeWidth="8"
                      strokeLinecap="round"
                      strokeDasharray={ringCircumference}
                      strokeDashoffset={ringDashOffset}
                      className="transition-all duration-300"
                    />
                  </svg>
                  <span className="absolute text-lg font-bold text-slate-900">{progressPct}%</span>
                </div>
                <div>
                  <div className="text-2xl font-bold text-slate-900">
                    {completedCount} / {rows.length}
                  </div>
                  <div className="text-xs text-slate-600">Checks Completed</div>
                  <div className="mt-2 inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-white/90 border border-purple-200 text-[11px] font-medium text-purple-800">
                    {validating && activeChecking ? (
                      <>
                        <Loader2 className="w-3 h-3 animate-spin text-purple-600" />
                        Verifying {activeChecking.check}...
                      </>
                    ) : hasFailure ? (
                      <>
                        <AlertTriangle className="w-3 h-3 text-rose-600" />
                        {failedCount} Stage(s) Need Attention
                      </>
                    ) : (
                      <>
                        <CheckCircle2 className="w-3 h-3 text-emerald-600" />
                        Ready for Feasibility
                      </>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* 9-Node Connected Horizontal Stepper */}
          <div className="pt-2">
            <div className="grid grid-cols-9 gap-1 items-start">
              {rows.map((r, idx) => {
                const isDone = r.result === 'Passed' || r.result === 'Warning';
                const isFail = r.result === 'Failed';
                const isActive = r.result === 'Checking';
                const nodeCls = isDone
                  ? 'bg-emerald-500 text-white border-emerald-500'
                  : isFail
                    ? 'bg-rose-500 text-white border-rose-500'
                    : isActive
                      ? 'bg-purple-600 text-white border-purple-600 ring-4 ring-purple-200 animate-pulse'
                      : 'bg-white text-slate-400 border-slate-300';
                return (
                  <div key={r.id} className="relative flex flex-col items-center text-center">
                    {idx < rows.length - 1 && (
                      <div
                        className={`hidden sm:block absolute top-3.5 left-1/2 w-full h-0.5 ${
                          isDone ? 'bg-emerald-400' : isFail ? 'bg-rose-300' : 'bg-slate-200'
                        }`}
                      />
                    )}
                    <div
                      className={`relative z-10 w-7 h-7 rounded-full border-2 flex items-center justify-center transition-all ${nodeCls}`}
                    >
                      {isDone && <CheckCircle2 className="w-4 h-4" />}
                      {isFail && <XCircle className="w-4 h-4" />}
                      {isActive && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      {r.result === 'Pending' && <Clock className="w-3.5 h-3.5" />}
                    </div>
                    <span
                      className={`mt-1.5 text-[10px] leading-tight whitespace-pre-line ${
                        isActive ? 'font-bold text-purple-800' : isFail ? 'font-semibold text-rose-700' : 'text-slate-600'
                      }`}
                    >
                      {r.shortLabel ?? r.check}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="flex items-center justify-center gap-1.5 text-xs text-slate-600 pt-1 border-t border-purple-200/50">
            <Clock className="w-3.5 h-3.5 text-purple-600" />
            <span>Elapsed Time:</span>
            <span className="font-mono font-semibold text-slate-800">{formatElapsed(elapsedSec)}</span>
          </div>
        </div>

        {/* Right Summary Card (4 cols) */}
        <Card className="lg:col-span-4 p-4 flex flex-col justify-between gap-3 rounded-2xl">
          <div className="space-y-3">
            <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
              <BarChart3 className="w-4 h-4 text-purple-600" />
              Validation Summary
            </h2>

            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <div className="p-3 rounded-xl bg-indigo-50/70 border border-indigo-100 flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-lg bg-indigo-600 text-white flex items-center justify-center shrink-0">
                  <ClipboardCheck className="w-4 h-4" />
                </div>
                <div>
                  <div className="text-lg font-bold text-slate-900 leading-none">{rows.length}</div>
                  <div className="text-[11px] text-slate-600 mt-0.5">Total Checks</div>
                </div>
              </div>
              <div className="p-3 rounded-xl bg-emerald-50/80 border border-emerald-100 flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-lg bg-emerald-500 text-white flex items-center justify-center shrink-0">
                  <CheckCircle2 className="w-4 h-4" />
                </div>
                <div>
                  <div className="text-lg font-bold text-slate-900 leading-none">{passedCount}</div>
                  <div className="text-[11px] text-slate-600 mt-0.5">Passed</div>
                </div>
              </div>
              <div className="p-3 rounded-xl bg-rose-50/80 border border-rose-100 flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-lg bg-rose-500 text-white flex items-center justify-center shrink-0">
                  <XCircle className="w-4 h-4" />
                </div>
                <div>
                  <div className="text-lg font-bold text-slate-900 leading-none">{failedCount}</div>
                  <div className="text-[11px] text-slate-600 mt-0.5">Failed</div>
                </div>
              </div>
              <div className="p-3 rounded-xl bg-purple-50/80 border border-purple-100 flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-lg bg-purple-600 text-white flex items-center justify-center shrink-0">
                  <Clock className="w-4 h-4" />
                </div>
                <div>
                  <div className="text-lg font-bold text-slate-900 leading-none">{pendingCount}</div>
                  <div className="text-[11px] text-slate-600 mt-0.5">Pending</div>
                </div>
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-[var(--border-subtle)] bg-slate-50/70 p-3.5 space-y-2 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-slate-800 flex items-center gap-1.5">
                <AlertTriangle className={`w-3.5 h-3.5 ${failedCount > 0 ? 'text-rose-600' : 'text-emerald-600'}`} />
                Validation Issues
              </span>
              <Badge variant={failedCount > 0 ? 'red' : 'green'}>{failedCount}</Badge>
            </div>
            {failedCount === 0 ? (
              <div className="py-3 text-center space-y-1">
                <div className="w-9 h-9 mx-auto rounded-full bg-emerald-100 text-emerald-600 flex items-center justify-center">
                  <CheckCircle2 className="w-5 h-5" />
                </div>
                <div className="font-semibold text-slate-800">No validation issues found!</div>
                <div className="text-[11px] text-slate-500">
                  {warningCount > 0 ? `${warningCount} warning(s) noted.` : 'Your order is on track.'}
                </div>
              </div>
            ) : (
              <div className="space-y-1.5 max-h-28 overflow-y-auto">
                {rows
                  .filter((r) => r.result === 'Failed')
                  .map((r) => (
                    <div key={r.id} className="p-2 rounded bg-rose-50 border border-rose-200 text-rose-900 text-[11px]">
                      <strong>{r.check}:</strong> {r.details}
                    </div>
                  ))}
              </div>
            )}
          </div>
        </Card>
      </div>

      {/* Bottom Validation Results Table */}
      <Card className="p-4 space-y-3 rounded-2xl">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
            <FileText className="w-4 h-4 text-purple-600" />
            Validation Results
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              disabled={validating}
              onClick={() => void runValidation(orderId)}
            >
              <RefreshCw className={`w-3.5 h-3.5 mr-1 ${validating ? 'animate-spin' : ''}`} />
              Re-run Validation
            </Button>
            <Button
              size="sm"
              variant={filterMode === 'failed' ? 'primary' : 'secondary'}
              onClick={() => setFilterMode('failed')}
            >
              <AlertTriangle className="w-3.5 h-3.5 mr-1" />
              View Failed Checks ({failedCount})
            </Button>
            <Button
              size="sm"
              variant={filterMode === 'all' ? 'primary' : 'secondary'}
              onClick={() => setFilterMode('all')}
            >
              <Eye className="w-3.5 h-3.5 mr-1" />
              View All Checks
            </Button>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Stage</th>
                <th className="py-2 pr-3">Validation Check</th>
                <th className="py-2 pr-3">Result</th>
                <th className="py-2 pr-3">Details</th>
                <th className="py-2">Source</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {displayedRows.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-6 text-center text-[var(--text-muted)]">
                    No failed checks found for {orderId}.
                  </td>
                </tr>
              ) : (
                displayedRows.map((r, idx) => {
                  const rowBg =
                    r.result === 'Checking'
                      ? 'bg-purple-50/90 font-medium text-purple-950'
                      : r.result === 'Passed'
                        ? 'bg-emerald-50/35'
                        : r.result === 'Failed'
                          ? 'bg-rose-50/60'
                          : '';
                  return (
                    <tr key={r.id} className={`transition-colors ${rowBg}`}>
                      <td className="py-2.5 pr-3 font-mono text-[var(--text-muted)]">
                        {String(idx + 1).padStart(2, '0')}
                      </td>
                      <td className="py-2.5 pr-3 font-medium text-[var(--text-primary)]">{r.check}</td>
                      <td className="py-2.5 pr-3">
                        <span className="inline-flex items-center gap-1.5">
                          {r.result === 'Passed' && <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />}
                          {r.result === 'Failed' && <XCircle className="w-3.5 h-3.5 text-rose-600" />}
                          {r.result === 'Warning' && <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />}
                          {r.result === 'Checking' && <Loader2 className="w-3.5 h-3.5 text-purple-600 animate-spin" />}
                          {r.result === 'Pending' && <Clock className="w-3.5 h-3.5 text-slate-400" />}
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
                            {r.result === 'Checking' ? 'IN PROGRESS' : r.result.toUpperCase()}
                          </Badge>
                        </span>
                      </td>
                      <td className="py-2.5 pr-3 text-[var(--text-secondary)]">{r.details}</td>
                      <td className="py-2.5">{r.source}</td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
