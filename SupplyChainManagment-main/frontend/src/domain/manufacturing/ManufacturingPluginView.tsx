import React, { useCallback, useEffect, useState } from 'react';
import { Activity, AlertTriangle, Calculator, Factory, Play, RefreshCw, ShieldCheck, Wrench } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { GearLoader } from '@/components/feedback/GearLoader';
import { useAuth } from '@/core/auth/AuthContext';
import { manufacturingPluginApi } from '@/services/api/supplyChainApi';

type TabKey = 'pulse' | 'ncr' | 'breakdown' | 'quote' | 'skills';

export const ManufacturingPluginView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [tab, setTab] = useState<TabKey>('pulse');
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<any | null>(null);
  const [pulse, setPulse] = useState<any | null>(null);
  const [ncrCapa, setNcrCapa] = useState<any | null>(null);
  const [breakdown, setBreakdown] = useState<any | null>(null);
  const [quote, setQuote] = useState<any | null>(null);
  const [quoteOrderId, setQuoteOrderId] = useState('');
  const [quoteQty, setQuoteQty] = useState('150');

  const loadInitial = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [skillsRes, pulseRes, ncrRes, brkRes, quoteRes] = await Promise.all([
        manufacturingPluginApi.getSkills(),
        manufacturingPluginApi.runMorningPulse(currentPlant),
        manufacturingPluginApi.runNcrCapa(currentPlant),
        manufacturingPluginApi.runBreakdownDiagnosis(currentPlant),
        manufacturingPluginApi.runQuoteBuildup({ quantity: 150 }),
      ]);
      setCatalog(skillsRes);
      setPulse(pulseRes);
      setNcrCapa(ncrRes);
      setBreakdown(brkRes);
      setQuote(quoteRes);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Unable to run Claude for Manufacturing plugin.');
    } finally {
      setLoading(false);
    }
  }, [currentPlant]);

  useEffect(() => {
    void loadInitial();
  }, [loadInitial]);

  const handleRunQuote = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await manufacturingPluginApi.runQuoteBuildup({
        orderId: quoteOrderId.trim() || undefined,
        quantity: Math.max(1, Number(quoteQty) || 100),
      });
      setQuote(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Quote buildup failed.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Factory className="w-5 h-5 text-purple-600" />
            <h1 className="text-xl font-bold text-slate-900">Claude for Manufacturing Plugin</h1>
            <Badge variant="purple">v{catalog?.plugin?.version || '1.0.1'}</Badge>
            <Badge variant="green">{catalog?.totalSkills ?? 17} Skills Active</Badge>
          </div>
          <p className="text-xs text-slate-500">
            Morning Plant Pulse (OEE), NCR &amp; 8D CAPA, Breakdown Diagnosis, and MTO Quote Buildup grounded in live plant data
          </p>
        </div>
        <Button size="sm" variant="secondary" onClick={() => void loadInitial()} disabled={loading}>
          <RefreshCw className={`w-3.5 h-3.5 mr-1 ${loading ? 'animate-spin' : ''}`} />
          Run All Skills ({currentPlant || 'P01'})
        </Button>
      </div>

      {errorMsg && <div className="p-3 rounded-lg border border-rose-200 bg-rose-50 text-rose-800">{errorMsg}</div>}

      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
        {[
          { key: 'pulse', label: 'Morning Plant Pulse & OEE', icon: <Activity className="w-3.5 h-3.5" /> },
          { key: 'ncr', label: 'NCR & 8D CAPA', icon: <ShieldCheck className="w-3.5 h-3.5" /> },
          { key: 'breakdown', label: 'Breakdown Diagnosis', icon: <Wrench className="w-3.5 h-3.5" /> },
          { key: 'quote', label: 'MTO Quote Buildup', icon: <Calculator className="w-3.5 h-3.5" /> },
          { key: 'skills', label: `Installed Skills (${catalog?.totalSkills ?? 17})`, icon: <Factory className="w-3.5 h-3.5" /> },
        ].map((t) => (
          <Button
            key={t.key}
            size="sm"
            variant={tab === t.key ? 'primary' : 'secondary'}
            onClick={() => setTab(t.key as TabKey)}
          >
            <span className="mr-1.5">{t.icon}</span>
            {t.label}
          </Button>
        ))}
      </div>

      {loading && !pulse ? (
        <Card className="p-8 bg-white">
          <GearLoader compact label="Running Claude for Manufacturing skills..." />
        </Card>
      ) : null}

      {tab === 'pulse' && pulse && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
            <Card className="p-3.5 bg-white">
              <div className="text-[11px] text-slate-500">OEE</div>
              <div className="text-xl font-bold text-purple-700">{pulse.kpis.oeePct !== null ? `${pulse.kpis.oeePct}%` : 'Absent'}</div>
            </Card>
            <Card className="p-3.5 bg-white">
              <div className="text-[11px] text-slate-500">Availability</div>
              <div className="text-xl font-bold text-slate-900">{pulse.kpis.availabilityPct !== null ? `${pulse.kpis.availabilityPct}%` : 'Absent'}</div>
            </Card>
            <Card className="p-3.5 bg-white">
              <div className="text-[11px] text-slate-500">Performance</div>
              <div className="text-xl font-bold text-slate-900">{pulse.kpis.performancePct !== null ? `${pulse.kpis.performancePct}%` : 'Absent'}</div>
            </Card>
            <Card className="p-3.5 bg-white">
              <div className="text-[11px] text-slate-500">Quality Yield</div>
              <div className="text-xl font-bold text-emerald-700">{pulse.kpis.qualityPct !== null ? `${pulse.kpis.qualityPct}%` : 'Absent'}</div>
            </Card>
            <Card className="p-3.5 bg-white">
              <div className="text-[11px] text-slate-500">Work Orders (Delayed)</div>
              <div className="text-xl font-bold text-slate-900">
                {pulse.kpis.totalWorkOrders} <span className="text-xs text-rose-600">({pulse.kpis.delayedOrHoldWorkOrders})</span>
              </div>
            </Card>
          </div>
          <Card className="p-4 bg-white space-y-2">
            <div className="font-bold text-sm text-slate-900">Work Center Utilization ({pulse.plantId})</div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              {(pulse.workCenters || []).map((wc: any) => (
                <div key={wc.workCenterId} className="p-3 rounded-lg border border-slate-200 flex items-center justify-between">
                  <div>
                    <div className="font-semibold text-slate-900">{wc.name}</div>
                    <div className="text-[11px] text-slate-500">{wc.workCenterId} · {wc.status}</div>
                  </div>
                  <Badge variant={wc.utilizationPct !== null && wc.utilizationPct > 85 ? 'red' : 'green'}>
                    {wc.utilizationPct !== null ? `${wc.utilizationPct}%` : 'No telemetry'}
                  </Badge>
                </div>
              ))}
            </div>
          </Card>
        </div>
      )}

      {tab === 'ncr' && ncrCapa && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <Card className="p-4 bg-white space-y-2">
              <div className="font-bold text-sm text-slate-900">Supplier-Caused Escapes &amp; NCRs ({ncrCapa.ncrs.length})</div>
              {ncrCapa.ncrs.length === 0 ? (
                <div className="text-slate-400 py-4">No rejected GRN lines found for {ncrCapa.plantId}.</div>
              ) : (
                ncrCapa.ncrs.map((n: any) => (
                  <div key={n.ncrId} className="p-2.5 rounded border border-slate-200 space-y-1">
                    <div className="flex justify-between font-semibold">
                      <span>{n.ncrId} · {n.materialId}</span>
                      <Badge variant="red">Rejected: {n.rejectedQty}</Badge>
                    </div>
                    <div className="text-[11px] text-slate-600">{n.source}</div>
                    <div className="text-[11px] text-slate-700">{n.containmentAction}</div>
                  </div>
                ))
              )}
            </Card>
            <Card className="p-4 bg-white space-y-2">
              <div className="font-bold text-sm text-slate-900">8D Root-Cause &amp; CAPA Summary (Open CAPAs: {ncrCapa.openCapaCount})</div>
              {ncrCapa.eightDSummary.map((d: any) => (
                <div key={d.step} className="p-2 rounded bg-slate-50 border border-slate-100">
                  <span className="font-semibold text-purple-800">{d.step}: </span>
                  <span className="text-slate-700">{d.detail}</span>
                </div>
              ))}
            </Card>
          </div>
        </div>
      )}

      {tab === 'breakdown' && breakdown && (
        <Card className="p-4 bg-white space-y-3">
          <div className="flex items-center justify-between">
            <div className="font-bold text-sm text-slate-900">Equipment Breakdown Diagnosis ({breakdown.plantId})</div>
            <Badge variant="orange">Open Exceptions: {breakdown.openExceptions}</Badge>
          </div>
          <div className="p-2.5 rounded border border-amber-200 bg-amber-50 text-amber-900 flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
            {breakdown.safetyNotice}
          </div>
          <div className="space-y-2">
            {breakdown.badActors.map((b: any) => (
              <div key={b.workCenterId} className="p-3 rounded-lg border border-slate-200 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="font-semibold text-slate-900">{b.name} ({b.workCenterId})</div>
                  <div className="text-[11px] text-slate-600">{b.recommendation}</div>
                </div>
                <Badge variant={b.impactedWorkOrders > 0 ? 'red' : 'green'}>
                  Impacted WOs: {b.impactedWorkOrders}
                </Badge>
              </div>
            ))}
          </div>
        </Card>
      )}

      {tab === 'quote' && quote && (
        <Card className="p-4 bg-white space-y-3">
          <form onSubmit={handleRunQuote} className="flex flex-wrap gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Order / Inquiry ID (optional)</label>
              <input type="text" value={quoteOrderId} onChange={(e) => setQuoteOrderId(e.target.value)} placeholder="SO-000001" className="px-2.5 py-1.5 rounded border border-slate-200" />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Quantity</label>
              <input type="number" min="1" value={quoteQty} onChange={(e) => setQuoteQty(e.target.value)} className="px-2.5 py-1.5 rounded border border-slate-200 w-28" />
            </div>
            <Button type="submit" size="sm" variant="primary" disabled={loading}>
              <Play className="w-3.5 h-3.5 mr-1" />
              Calculate Cost Buildup
            </Button>
          </form>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 pt-2">
            <div className="p-3 rounded border border-slate-200"><div className="text-[11px] text-slate-500">Material Cost</div><div className="font-bold">INR {quote.costBuildup.materialCost.toLocaleString()}</div></div>
            <div className="p-3 rounded border border-slate-200"><div className="text-[11px] text-slate-500">Machining &amp; Setup</div><div className="font-bold">INR {quote.costBuildup.machiningAndSetupCost.toLocaleString()}</div></div>
            <div className="p-3 rounded border border-slate-200"><div className="text-[11px] text-slate-500">QC &amp; Packing</div><div className="font-bold">INR {quote.costBuildup.qcAndPackagingCost.toLocaleString()}</div></div>
            <div className="p-3 rounded border border-slate-200"><div className="text-[11px] text-slate-500">Margin Rule</div><div className="font-bold text-emerald-700">{quote.costBuildup.estimatedMargin != null ? `INR ${quote.costBuildup.estimatedMargin.toLocaleString()}` : quote.costBuildup.marginStatus}</div></div>
            <div className="p-3 rounded border border-purple-200 bg-purple-50"><div className="text-[11px] text-purple-800">Recommended Quote</div><div className="font-bold text-purple-900">{quote.costBuildup.recommendedQuoteTotal != null ? `INR ${quote.costBuildup.recommendedQuoteTotal.toLocaleString()}` : 'Blocked'}</div></div>
          </div>
          <div className="text-[11px] text-slate-600"><strong>{quote.bidRecommendation}</strong> · {quote.approvalGate}</div>
        </Card>
      )}

      {tab === 'skills' && catalog && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {catalog.skills.map((s: any) => (
            <Card key={s.id} className="p-3.5 bg-white space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold text-slate-900">{s.name}</span>
                <Badge variant={s.kind === 'chain' ? 'purple' : 'blue'}>{s.kind}</Badge>
              </div>
              <p className="text-[11px] text-slate-600 line-clamp-3">{s.description}</p>
              <div className="text-[10px] text-slate-400">
                Refs: {s.references.length} · Scripts: {s.scripts.length}
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
};
