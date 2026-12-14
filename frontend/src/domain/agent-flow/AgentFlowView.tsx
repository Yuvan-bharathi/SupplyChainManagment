import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { clsx } from 'clsx';
import { ChevronLeft, ChevronRight, Pause, Play, Radio, RotateCcw, UserCheck, Workflow } from 'lucide-react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { Card } from '@/components/primitives/Card';
import {
  EDGES,
  NODES,
  NODE_TYPE_LABEL,
  ORCHESTRATOR,
  ORCH_FRAME,
  ROUTE_EXPLANATION,
  SCENARIOS,
  VIEWBOX,
  computeLadder,
  resolvePath,
  type FlowNode,
  type LadderInput,
  type NodeId,
  type NodeType,
} from './flowModel';
import { LivePanel } from './LivePanel';
import type { LiveStep } from './liveModel';
import { useAgentLive } from './useAgentLive';

const AGENT_REPO = 'backend/agent_service/';
const PLAY_MS = 2800;

const TYPE_STYLE: Record<NodeType, { fill: string; stroke: string; ink: string; dash?: string }> = {
  ai: { fill: 'var(--brand-purple-soft)', stroke: 'var(--brand-purple)', ink: 'var(--brand-purple)' },
  human: { fill: 'var(--brand-orange-soft)', stroke: 'var(--brand-orange)', ink: 'var(--status-warning)', dash: '6 4' },
  external: { fill: 'var(--brand-blue-soft)', stroke: 'var(--brand-blue)', ink: 'var(--brand-navy)', dash: '6 4' },
  exception: { fill: 'var(--status-danger-soft)', stroke: 'var(--status-danger)', ink: 'var(--status-danger)' },
  state: { fill: 'var(--muted-fill)', stroke: 'rgba(31, 47, 89, 0.28)', ink: 'var(--text-primary)' },
  final: { fill: 'var(--status-success-soft)', stroke: 'var(--status-success)', ink: 'var(--status-success)' },
};

type Selection = NodeId | 'orch';
type Tab = 'overview' | 'payload' | 'data' | 'guardrails' | 'failure' | 'code';

const TABS: { id: Tab; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'payload', label: 'Output' },
  { id: 'data', label: 'Data' },
  { id: 'guardrails', label: 'Guardrails' },
  { id: 'failure', label: 'Failure paths' },
  { id: 'code', label: 'Code' },
];

const FLOW_CSS = `
.af-edge-on path{stroke-dasharray:7 6;animation:af-flow 1s linear infinite}
@keyframes af-flow{to{stroke-dashoffset:-13}}
@media (prefers-reduced-motion:reduce){.af-edge-on path{animation:none}}
.af-node:focus-visible rect{stroke-width:3.5}
.af-node:focus{outline:none}
`;

// ---------------------------------------------------------------------------
// Diagram
// ---------------------------------------------------------------------------

interface DiagramProps {
  selected: Selection;
  current: NodeId | null;
  pathNodes: Set<NodeId> | null;
  doneEdges: Set<string>;
  pathEdges: Set<string> | null;
  filter: NodeType | null;
  onSelect: (id: Selection) => void;
}

const FlowDiagram: React.FC<DiagramProps> = ({ selected, current, pathNodes, doneEdges, pathEdges, filter, onSelect }) => {
  const [hover, setHover] = useState<Selection | null>(null);
  const isDim = (id: NodeId) => (pathNodes !== null && !pathNodes.has(id)) || (filter !== null && NODES[id].type !== filter);

  const onKey = (e: React.KeyboardEvent, id: Selection) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      onSelect(id);
    }
  };

  return (
    <svg
      viewBox={`0 0 ${VIEWBOX.w} ${VIEWBOX.h}`}
      className="block w-full h-auto max-w-[720px] mx-auto"
      role="img"
      aria-label="Order-to-delivery agent flow: intake, order intake, orders outbox, inventory ladder with planner approval, stock, build and split routes, RFQ and supplier agents, production planning, logistics, date proposal, planner review and customer promise"
    >
      <defs>
        <marker id="af-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
          <path d="M0 0L10 5L0 10z" fill="#8a93a8" />
        </marker>
        <marker id="af-arr-on" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
          <path d="M0 0L10 5L0 10z" fill="var(--brand-purple)" />
        </marker>
      </defs>

      {/* Orchestrator frame */}
      <g
        className="af-node cursor-pointer"
        tabIndex={0}
        role="button"
        aria-label={`${ORCHESTRATOR.title}: ${ORCHESTRATOR.sub}`}
        onClick={() => onSelect('orch')}
        onKeyDown={(e) => onKey(e, 'orch')}
      >
        <rect
          x={ORCH_FRAME.x}
          y={ORCH_FRAME.y}
          width={ORCH_FRAME.w}
          height={ORCH_FRAME.h}
          rx={14}
          fill="none"
          stroke={selected === 'orch' ? 'var(--brand-purple)' : 'rgba(31, 47, 89, 0.22)'}
          strokeWidth={selected === 'orch' ? 2.5 : 1.5}
          strokeDasharray="7 5"
          pointerEvents="none"
        />
        <rect x={ORCH_FRAME.x} y={ORCH_FRAME.y} width={ORCH_FRAME.w} height={50} fill="transparent" />
        <text x={VIEWBOX.w / 2} y={ORCH_FRAME.y + 22} textAnchor="middle" fontSize={13} fontWeight={700} fill="var(--text-primary)">
          {ORCHESTRATOR.title}
        </text>
        <text x={VIEWBOX.w / 2} y={ORCH_FRAME.y + 39} textAnchor="middle" fontSize={11} fill="var(--text-secondary)">
          {ORCHESTRATOR.sub}
        </text>
      </g>

      {/* Edges */}
      {EDGES.map((e) => {
        const on = doneEdges.has(e.id);
        const touched = hover !== null && hover !== 'orch' && (e.from === hover || e.to === hover);
        const sel = pathEdges === null && selected !== 'orch' && (e.from === selected || e.to === selected);
        const dim =
          (pathEdges !== null && !pathEdges.has(e.id)) ||
          (filter !== null && !(NODES[e.from].type === filter && NODES[e.to].type === filter));
        const pending = pathEdges !== null && pathEdges.has(e.id) && !on;
        const accent = on || touched || sel;
        const lines = e.label?.text.split('\n') ?? [];
        return (
          <g key={e.id} style={{ opacity: dim ? 0.2 : 1, transition: 'opacity .2s' }}>
            <g className={on ? 'af-edge-on' : undefined}>
              <path
                d={e.d}
                fill="none"
                stroke={accent ? 'var(--brand-purple)' : '#8a93a8'}
                strokeWidth={on ? 2.2 : 1.5}
                strokeDasharray={on ? undefined : e.dashed ? '5 4' : pending ? '3 5' : undefined}
                markerEnd={accent ? 'url(#af-arr-on)' : 'url(#af-arr)'}
              />
            </g>
            {e.label && (
              <text x={e.label.x} y={e.label.y} fontSize={10.5} fill="var(--text-secondary)">
                {lines.map((l, i) => (
                  <tspan key={l} x={e.label!.x} dy={i ? 13 : 0}>
                    {l}
                  </tspan>
                ))}
              </text>
            )}
          </g>
        );
      })}

      {/* Nodes */}
      {(Object.values(NODES) as FlowNode[]).map((n) => {
        const st = TYPE_STYLE[n.type];
        const isCur = current === n.id;
        const isSel = selected === n.id;
        return (
          <g
            key={n.id}
            className="af-node cursor-pointer"
            tabIndex={0}
            role="button"
            aria-label={`${n.title}: ${n.sub}`}
            aria-pressed={isSel}
            style={{ opacity: isDim(n.id) ? 0.25 : 1, transition: 'opacity .2s' }}
            onClick={() => onSelect(n.id)}
            onKeyDown={(e) => onKey(e, n.id)}
            onMouseEnter={() => setHover(n.id)}
            onMouseLeave={() => setHover(null)}
          >
            {isCur && (
              <rect x={n.x - 5} y={n.y - 5} width={n.w + 10} height={n.h + 10} rx={14} fill="none" stroke="var(--brand-purple)" strokeOpacity={0.35} strokeWidth={6} />
            )}
            <rect
              x={n.x}
              y={n.y}
              width={n.w}
              height={n.h}
              rx={10}
              fill={st.fill}
              stroke={isCur || isSel ? 'var(--brand-purple)' : st.stroke}
              strokeWidth={isCur ? 3 : isSel ? 2.5 : hover === n.id ? 2.2 : 1.5}
              strokeDasharray={st.dash}
            />
            <text x={n.x + n.w / 2} y={n.y + n.h / 2 - 3} textAnchor="middle" fontSize={12.5} fontWeight={700} fill={st.ink}>
              {n.title}
            </text>
            <text x={n.x + n.w / 2} y={n.y + n.h / 2 + 13} textAnchor="middle" fontSize={10.5} fill={st.ink} fillOpacity={0.8}>
              {n.sub}
            </text>
          </g>
        );
      })}
    </svg>
  );
};

// ---------------------------------------------------------------------------
// Inspector
// ---------------------------------------------------------------------------

const Pills: React.FC<{ items: string[]; accent?: boolean }> = ({ items, accent }) =>
  items.length ? (
    <div className="flex flex-wrap gap-1.5">
      {items.map((x) => (
        <span
          key={x}
          className={clsx(
            'font-mono text-[11px] px-2 py-0.5 rounded-md border',
            accent
              ? 'border-[var(--brand-purple)]/40 text-[var(--brand-purple)] bg-[var(--brand-purple-soft)]'
              : 'border-[var(--border-line)] text-[var(--text-secondary)] bg-[var(--page-bg)]',
          )}
        >
          {x}
        </span>
      ))}
    </div>
  ) : (
    <p className="text-xs text-[var(--text-muted)]">None.</p>
  );

const SectionTitle: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <h3 className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-secondary)]">{children}</h3>
);

const Bullets: React.FC<{ items: string[] }> = ({ items }) =>
  items.length ? (
    <ul className="list-disc pl-4 flex flex-col gap-1.5 text-[13px] text-[var(--text-primary)] leading-relaxed">
      {items.map((x) => (
        <li key={x}>{x}</li>
      ))}
    </ul>
  ) : (
    <p className="text-xs text-[var(--text-muted)]">Nothing specific to this step.</p>
  );

interface InspectorProps {
  selected: Selection;
  tab: Tab;
  onTab: (t: Tab) => void;
  stepPayload: unknown;
  /** Live mode: what really happened at this box for the selected order. */
  live?: { steps: LiveStep[]; payload: unknown; orderId: string } | null;
}

const Inspector: React.FC<InspectorProps> = ({ selected, tab, onTab, stepPayload, live }) => {
  const isOrch = selected === 'orch';
  const node = isOrch ? null : NODES[selected];
  const type: NodeType = node ? node.type : 'ai';
  const chipVariant: Record<NodeType, 'purple' | 'orange' | 'blue' | 'red' | 'gray' | 'green'> = {
    ai: 'purple',
    human: 'orange',
    external: 'blue',
    exception: 'red',
    state: 'gray',
    final: 'green',
  };
  const livePayload = live ? live.payload ?? null : undefined;
  const payload = livePayload !== undefined ? livePayload : (stepPayload ?? node?.payload ?? null);

  let body: React.ReactNode;
  if (isOrch) {
    body =
      tab === 'overview' || tab === 'payload' ? (
        <div className="flex flex-col gap-3">
          <SectionTitle>States</SectionTitle>
          <Pills items={ORCHESTRATOR.states} />
          <SectionTitle>What it does</SectionTitle>
          <Bullets items={ORCHESTRATOR.does} />
        </div>
      ) : tab === 'code' ? (
        <Pills items={ORCHESTRATOR.code.map((c) => AGENT_REPO + c)} />
      ) : (
        <Bullets
          items={[
            'Agents are called only through the registry, so a planner or agent can be swapped without changing the flow.',
            'Pauses (planner approval, needs_planner_attention) stop only the affected lot; other lots keep moving.',
          ]}
        />
      );
  } else if (node) {
    if (tab === 'overview') {
      body = (
        <div className="flex flex-col gap-3">
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[13px]">
            <dt className="text-[var(--text-secondary)]">Trigger</dt>
            <dd className="m-0">{node.trigger}</dd>
            <dt className="text-[var(--text-secondary)]">Hands off to</dt>
            <dd className="m-0">{node.handsOffTo}</dd>
          </dl>
          {live && (
            <div className="flex flex-col gap-1.5 rounded-lg border border-[var(--brand-purple)]/30 bg-[var(--brand-purple-soft)] p-2.5">
              <SectionTitle>{`For ${live.orderId}`}</SectionTitle>
              {live.steps.length ? (
                <ul className="m-0 pl-4 list-disc flex flex-col gap-1 text-[12.5px] text-[var(--text-primary)] leading-snug">
                  {live.steps.map((s, i) => (
                    <li key={i}>
                      <b>{s.title}.</b> {s.text}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="m-0 text-xs text-[var(--text-secondary)]">This order has not reached this box.</p>
              )}
            </div>
          )}
          <SectionTitle>What it does</SectionTitle>
          <Bullets items={node.does} />
        </div>
      );
    } else if (tab === 'payload') {
      body = payload ? (
        <div className="flex flex-col gap-2">
          <SectionTitle>{live ? `Live data for ${live.orderId}` : stepPayload ? 'Output at this step' : 'Example output'}</SectionTitle>
          <pre className="m-0 max-h-[360px] overflow-auto rounded-lg border border-[var(--border-line)] bg-[var(--page-bg)] p-3 font-mono text-[11.5px] leading-relaxed text-[var(--text-primary)]">
            {JSON.stringify(payload, null, 2)}
          </pre>
          <p className="text-[11.5px] text-[var(--text-muted)]">
            {live
              ? 'Read from the agent API just now: order overview, audit timeline and date explanation.'
              : 'Field names match the agent code. Values are illustrative demo data, not read from the database.'}
          </p>
        </div>
      ) : (
        <p className="text-xs text-[var(--text-muted)]">{live ? 'No live data for this box on this order.' : 'This box carries no payload of its own.'}</p>
      );
    } else if (tab === 'data') {
      body = (
        <div className="flex flex-col gap-3">
          <SectionTitle>Reads</SectionTitle>
          <Pills items={node.reads} />
          <SectionTitle>Writes</SectionTitle>
          <Pills items={node.writes} accent />
        </div>
      );
    } else if (tab === 'guardrails') {
      body = <Bullets items={node.guardrails} />;
    } else if (tab === 'failure') {
      body = <Bullets items={node.failure} />;
    } else {
      body = (
        <div className="flex flex-col gap-2">
          <SectionTitle>Implemented in</SectionTitle>
          <Pills items={node.code.map((c) => AGENT_REPO + c)} />
        </div>
      );
    }
  }

  return (
    <Card className="flex flex-col gap-3 lg:sticky lg:top-3 min-w-0">
      <div className="flex flex-col gap-1.5">
        <Badge variant={isOrch ? 'purple' : chipVariant[type]} size="sm" className="self-start uppercase tracking-wide">
          {isOrch ? 'Orchestrator' : NODE_TYPE_LABEL[type]}
        </Badge>
        <h2 className="text-lg font-bold text-[var(--text-primary)] m-0">{isOrch ? ORCHESTRATOR.title : node!.title}</h2>
        <p className="text-[13px] text-[var(--text-secondary)] m-0 leading-relaxed">{isOrch ? ORCHESTRATOR.summary : node!.summary}</p>
      </div>
      <div className="flex flex-wrap gap-0.5 border-b border-[var(--border-line)]" role="tablist" aria-label="Component details">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            onClick={() => onTab(t.id)}
            className={clsx(
              '-mb-px border-b-2 px-2.5 py-1.5 text-xs font-semibold transition-colors',
              tab === t.id
                ? 'border-[var(--brand-purple)] text-[var(--text-primary)]'
                : 'border-transparent text-[var(--text-secondary)] hover:text-[var(--brand-purple)]',
            )}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div className="min-w-0" role="tabpanel">
        {body}
      </div>
    </Card>
  );
};

// ---------------------------------------------------------------------------
// Ladder playground
// ---------------------------------------------------------------------------

const LADDER_COLORS: Record<string, string> = {
  L1: 'var(--status-success)',
  L2: 'var(--brand-orange)',
  L3: 'var(--brand-blue)',
  L4: 'var(--status-warning)',
  L5: 'var(--brand-purple)',
};

const LADDER_PRESETS: { label: string; input: LadderInput }[] = [
  { label: 'AAA split', input: { qty: 50000, freeFg: 0, donorFg: 0, freeRmBuildable: 25000, donorRmBuildable: 0 } },
  { label: 'All in stock', input: { qty: 50000, freeFg: 60000, donorFg: 0, freeRmBuildable: 0, donorRmBuildable: 0 } },
  { label: 'Needs reallocation', input: { qty: 20000, freeFg: 10000, donorFg: 10000, freeRmBuildable: 0, donorRmBuildable: 0 } },
  { label: 'Nothing on hand', input: { qty: 8000, freeFg: 0, donorFg: 0, freeRmBuildable: 0, donorRmBuildable: 0 } },
];

const LADDER_FIELDS: { key: keyof LadderInput; label: string; hint: string }[] = [
  { key: 'qty', label: 'Order quantity', hint: 'Units on the order line' },
  { key: 'freeFg', label: 'Free finished goods', hint: 'L1, reserved automatically' },
  { key: 'donorFg', label: 'Finished goods held by other orders', hint: 'L2, planner approval' },
  { key: 'freeRmBuildable', label: 'Buildable from free material', hint: 'L3, minimum over BOM lines' },
  { key: 'donorRmBuildable', label: 'Buildable from other orders’ material', hint: 'L4, planner approval' },
];

const fmt = (n: number) => n.toLocaleString('en-IN');

const LadderPlayground: React.FC = () => {
  const [input, setInput] = useState<LadderInput>(LADDER_PRESETS[0].input);
  const result = useMemo(() => computeLadder(input), [input]);
  const total = Math.max(1, input.qty);
  const lots = result.steps.filter((s) => s.qty > 0);

  return (
    <Card className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-bold text-[var(--text-primary)] m-0">Try the inventory agent’s allocation ladder</h2>
          <p className="text-xs text-[var(--text-secondary)] mt-1 max-w-[72ch]">
            Change the stock figures and see how one order line is split into lots, which lots need a planner, and which agents each lot goes to next.
            This is a simplified version of <span className="font-mono">src/engine/ladder.py</span>; the real agent also checks the cost saving before it proposes a reallocation.
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Ladder presets">
          {LADDER_PRESETS.map((p) => (
            <Button key={p.label} size="sm" variant="outline" onClick={() => setInput(p.input)}>
              {p.label}
            </Button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] gap-5">
        <div className="flex flex-col gap-2.5">
          {LADDER_FIELDS.map((f) => (
            <label key={f.key} className="flex flex-col gap-1">
              <span className="text-xs font-semibold text-[var(--text-primary)]">
                {f.label} <span className="font-normal text-[var(--text-muted)]">· {f.hint}</span>
              </span>
              <input
                type="number"
                min={0}
                step={500}
                value={input[f.key]}
                onChange={(e) => setInput((prev) => ({ ...prev, [f.key]: Math.max(0, Number(e.target.value) || 0) }))}
                className="rounded-md border border-[var(--border-line)] bg-[var(--surface)] px-2.5 py-1.5 text-sm font-mono text-[var(--text-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--brand-purple)]/40"
              />
            </label>
          ))}
        </div>

        <div className="flex flex-col gap-3 min-w-0">
          <div>
            <div className="flex items-center justify-between text-xs mb-1.5">
              <span className="font-semibold text-[var(--text-primary)]">Split of {fmt(input.qty)} units</span>
              <span className="font-mono text-[var(--brand-purple)]">overall_route = {result.route}</span>
            </div>
            <div className="flex h-7 w-full overflow-hidden rounded-md border border-[var(--border-line)] bg-[var(--page-bg)]" aria-hidden="true">
              {lots.map((s) => (
                <div
                  key={s.step}
                  className="h-full flex items-center justify-center text-[10.5px] font-bold text-white"
                  style={{ width: `${(s.qty / total) * 100}%`, background: LADDER_COLORS[s.step] }}
                >
                  {s.qty / total > 0.08 ? s.step : ''}
                </div>
              ))}
            </div>
            <p className="text-xs text-[var(--text-secondary)] mt-2">{ROUTE_EXPLANATION[result.route] ?? ''}</p>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="text-left text-[var(--text-secondary)] border-b border-[var(--border-line)]">
                  <th className="py-1.5 pr-2 font-semibold">Step</th>
                  <th className="py-1.5 pr-2 font-semibold">Lot source</th>
                  <th className="py-1.5 pr-2 font-semibold text-right">Qty</th>
                  <th className="py-1.5 pr-2 font-semibold">Status</th>
                  <th className="py-1.5 font-semibold">Next agents</th>
                </tr>
              </thead>
              <tbody>
                {result.steps.map((s) => (
                  <tr key={s.step} className={clsx('border-b border-[var(--border-line)]', s.qty === 0 && 'opacity-45')}>
                    <td className="py-1.5 pr-2">
                      <span className="inline-flex items-center gap-1.5 font-semibold">
                        <span className="w-2.5 h-2.5 rounded-sm" style={{ background: LADDER_COLORS[s.step] }} />
                        {s.step}
                      </span>
                      <div className="text-[var(--text-muted)]">{s.label}</div>
                    </td>
                    <td className="py-1.5 pr-2 font-mono">{s.source}</td>
                    <td className="py-1.5 pr-2 font-mono text-right">{fmt(s.qty)}</td>
                    <td className="py-1.5 pr-2 whitespace-nowrap">
                      {s.status === 'pending_approval' ? (
                        <Badge variant="orange" size="sm">needs planner</Badge>
                      ) : s.status === 'auto_reserved' ? (
                        <Badge variant="green" size="sm">auto-reserved</Badge>
                      ) : s.status === 'rfq_shortfall' ? (
                        <Badge variant="purple" size="sm">to RFQ</Badge>
                      ) : (
                        <span className="text-[var(--text-muted)]">none</span>
                      )}
                    </td>
                    <td className="py-1.5 font-mono text-[var(--text-secondary)]">{s.qty > 0 ? s.nextAgents.join(' → ') : '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </Card>
  );
};

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export const AgentFlowView: React.FC<{ initialMode?: 'demo' | 'live'; embedded?: boolean }> = ({
  initialMode = 'demo',
  embedded = false,
}) => {
  const [scenarioId, setScenarioId] = useState<string>(SCENARIOS[0].id);
  const [decisions, setDecisions] = useState<string[]>([]);
  const [step, setStep] = useState(0);
  const [selected, setSelected] = useState<Selection>(SCENARIOS[0].steps[0].node);
  const [tab, setTab] = useState<Tab>('overview');
  const [filter, setFilter] = useState<NodeType | null>(null);
  const [playRequested, setPlaying] = useState(false);
  const [mode, setMode] = useState<'demo' | 'live'>(initialMode);
  const isLive = mode === 'live';
  const live = useAgentLive(isLive);
  const trace = isLive ? live.trace : null;
  // In live mode the inspector follows the order's current box until the user clicks another box.
  const [liveSel, setLiveSel] = useState<{ orderId: string; node: Selection } | null>(null);
  const liveOrderId = live.bundle?.order.order_id ?? null;
  const shown: Selection = isLive && trace ? (liveSel && liveSel.orderId === liveOrderId ? liveSel.node : trace.current) : selected;

  const exploreAll = scenarioId === 'all';
  const scenario = SCENARIOS.find((s) => s.id === scenarioId) ?? null;
  const path = useMemo(() => (scenario ? resolvePath(scenario.steps, decisions) : { steps: [], openChoiceAt: null }), [scenario, decisions]);
  const steps = path.steps;
  const current = steps[step] ?? null;
  const waitingHere = path.openChoiceAt !== null && path.openChoiceAt === step;
  const atEnd = step >= steps.length - 1;
  // Auto-play stops by itself at the end of the path or at an unanswered decision.
  const playing = playRequested && !atEnd && !waitingHere && !isLive;

  const doneEdges = useMemo(() => new Set(steps.slice(0, step + 1).flatMap((s) => s.edges)), [steps, step]);
  const pathEdges = useMemo(() => (exploreAll ? null : new Set(steps.flatMap((s) => s.edges))), [steps, exploreAll]);
  const pathNodes = useMemo(() => (exploreAll ? null : new Set<NodeId>(steps.map((s) => s.node))), [steps, exploreAll]);

  const goTo = useCallback(
    (i: number) => {
      if (!steps.length) return;
      const k = Math.max(0, Math.min(i, steps.length - 1));
      setStep(k);
      setSelected(steps[k].node);
    },
    [steps],
  );

  const chooseScenario = (id: string) => {
    setPlaying(false);
    setScenarioId(id);
    setDecisions([]);
    setStep(0);
    const sc = SCENARIOS.find((s) => s.id === id);
    if (sc) setSelected(sc.steps[0].node);
  };

  const choose = (optionId: string) => {
    if (!scenario) return;
    const choicesBefore = steps.slice(0, step).filter((s) => s.choice).length;
    const next = [...decisions.slice(0, choicesBefore), optionId];
    const resolved = resolvePath(scenario.steps, next);
    setDecisions(next);
    const k = Math.min(step + 1, resolved.steps.length - 1);
    setStep(k);
    setSelected(resolved.steps[k].node);
  };

  useEffect(() => {
    if (!playing) return;
    const t = window.setTimeout(() => goTo(step + 1), PLAY_MS);
    return () => window.clearTimeout(t);
  }, [playing, step, goTo]);

  // Arrow keys step through the walkthrough (ignored while typing in an input).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (exploreAll || isLive || tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === 'ArrowRight' && !waitingHere) {
        setPlaying(false);
        goTo(step + 1);
      } else if (e.key === 'ArrowLeft') {
        setPlaying(false);
        goTo(step - 1);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [exploreAll, isLive, step, waitingHere, goTo]);

  const select = (id: Selection) => {
    setPlaying(false);
    if (isLive && liveOrderId) setLiveSel({ orderId: liveOrderId, node: id });
    else setSelected(id);
  };

  const stepPayload = current && selected === current.node ? current.payload : undefined;
  const liveInspect =
    isLive && trace && live.bundle && shown !== 'orch'
      ? { steps: trace.steps.filter((s) => s.node === shown), payload: trace.payloads[shown], orderId: live.bundle.order.order_id }
      : null;

  const switchMode = (next: 'demo' | 'live') => {
    setPlaying(false);
    setMode(next);
    if (next === 'demo') chooseScenario(scenarioId === 'all' ? SCENARIOS[0].id : scenarioId);
  };
  const choice = waitingHere ? current?.choice : undefined;

  return (
    <div className="flex flex-col gap-5">
      <style>{FLOW_CSS}</style>

      {/* Title */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          {embedded ? (
            <h2 className="text-base font-bold text-[var(--text-primary)] flex items-center gap-2">
              <Workflow className="w-4 h-4 text-[var(--brand-purple)]" />
              Order-to-delivery agent flow
            </h2>
          ) : (
            <h1 className="text-xl font-bold text-[var(--text-primary)] flex items-center gap-2">
              <Workflow className="w-5 h-5 text-[var(--brand-purple)]" />
              Order-to-delivery agent flow
            </h1>
          )}
          <p className="text-xs text-[var(--text-secondary)] mt-1 max-w-[80ch]">
            {isLive
              ? 'Live: orders arriving by email, as the agents process them right now. Pick an order to see the path it took, what each agent returned, and decide where a planner is needed.'
              : 'How one emailed order moves through our agents, from intake to a delivery promise. Pick a scenario and step through it; at each human checkpoint you make the decision. Click any box to see what that agent does, what it outputs and how it is kept safe.'}
          </p>
        </div>
        <div className="flex flex-col items-end gap-1.5 shrink-0">
          <div className="inline-flex rounded-lg border border-[var(--border-line)] p-0.5 bg-[var(--page-bg)]" role="group" aria-label="Mode">
            <Button size="sm" variant={!isLive ? 'primary' : 'ghost'} aria-pressed={!isLive} onClick={() => switchMode('demo')}>
              Guided demo
            </Button>
            <Button size="sm" variant={isLive ? 'primary' : 'ghost'} aria-pressed={isLive} onClick={() => switchMode('live')} icon={<Radio className="w-3.5 h-3.5" />}>
              Live agent
            </Button>
          </div>
          <Badge variant={isLive ? 'green' : 'orange'} size="sm">
            {isLive ? 'Live data from the agent' : 'Guided demo · illustrative data'}
          </Badge>
        </div>
      </div>

      {isLive && <LivePanel live={live} selectedNode={shown} onSelectNode={select} />}

      {/* Scenario + transport controls */}
      <div className={clsx('flex flex-col gap-3', isLive && 'hidden')}>
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--brand-orange)]/40 bg-[var(--brand-orange-soft)] px-3 py-2 text-xs text-[var(--text-primary)]">
          <span>
            <b>Illustrative Demo Mode:</b> Playing this walkthrough steps through static sample slides. For real agent execution, switch to <b>Live agent</b> or use the manual triggers on Order, Inventory, Procurement, and Mail Intake pages.
          </span>
          <Button size="sm" variant="primary" icon={<Radio className="w-3.5 h-3.5" />} onClick={() => switchMode('live')}>
            Switch to Live agent
          </Button>
        </div>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Scenario">
          {SCENARIOS.map((s) => (
            <Button key={s.id} size="sm" variant={scenarioId === s.id ? 'primary' : 'outline'} aria-pressed={scenarioId === s.id} onClick={() => chooseScenario(s.id)}>
              {s.label}
            </Button>
          ))}
          <Button size="sm" variant={exploreAll ? 'primary' : 'ghost'} aria-pressed={exploreAll} onClick={() => chooseScenario('all')}>
            Explore all paths
          </Button>
        </div>

        <Card className="!p-4 flex flex-col gap-3" aria-live="polite">
          {exploreAll || !current ? (
            <p className="text-sm text-[var(--text-primary)] m-0">
              <b>All paths shown.</b> Click any box, or the orchestrator frame, to inspect it. Choose a scenario above to walk one route step by step.
            </p>
          ) : (
            <>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex flex-col gap-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--text-secondary)]">
                    <span className="font-semibold">
                      {`Step ${step + 1} of ${steps.length}${path.openChoiceAt !== null && step < path.openChoiceAt ? '+' : ''}`}
                    </span>
                    {current.state && (
                      <span className="font-mono rounded-md border border-[var(--brand-purple)]/30 bg-[var(--brand-purple-soft)] px-1.5 py-0.5 text-[var(--brand-purple)]">
                        state: {current.state}
                      </span>
                    )}
                    <span className="text-[var(--text-muted)]">{scenario?.scenarioRef}</span>
                  </div>
                  <p className="text-sm text-[var(--text-primary)] m-0 leading-relaxed">
                    <b>{NODES[current.node].title}.</b> {current.text}
                  </p>
                </div>
                <div className="flex items-center gap-1.5 shrink-0" role="group" aria-label="Walkthrough controls">
                  <Button size="sm" variant="outline" aria-label="Previous step" disabled={step <= 0} onClick={() => { setPlaying(false); goTo(step - 1); }} icon={<ChevronLeft className="w-3.5 h-3.5" />} />
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={atEnd || waitingHere}
                    onClick={() => setPlaying(!playing)}
                    icon={playing ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                  >
                    {playing ? 'Pause Demo' : 'Play Demo Walkthrough'}
                  </Button>
                  <Button size="sm" variant="outline" aria-label="Next step" disabled={atEnd || waitingHere} onClick={() => { setPlaying(false); goTo(step + 1); }} icon={<ChevronRight className="w-3.5 h-3.5" />} />
                  <Button size="sm" variant="ghost" aria-label="Restart scenario" onClick={() => chooseScenario(scenarioId)} icon={<RotateCcw className="w-3.5 h-3.5" />} />
                </div>
              </div>

              {choice && (
                <div className="flex flex-wrap items-center gap-3 rounded-lg border border-dashed border-[var(--brand-orange)] bg-[var(--brand-orange-soft)] px-3 py-2.5">
                  <UserCheck className="w-4 h-4 text-[var(--status-warning)] shrink-0" />
                  <span className="text-sm font-semibold text-[var(--text-primary)] flex-1 min-w-[200px]">{choice.question}</span>
                  <div className="flex gap-2">
                    {choice.options.map((o) => (
                      <Button key={o.id} size="sm" variant={o.tone === 'approve' ? 'primary' : 'danger'} onClick={() => choose(o.id)}>
                        {o.label}
                      </Button>
                    ))}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap gap-1.5">
                {steps.map((s, k) => (
                  <button
                    key={`${s.node}-${k}`}
                    type="button"
                    onClick={() => { setPlaying(false); goTo(k); }}
                    aria-label={`Step ${k + 1}: ${NODES[s.node].title}`}
                    aria-current={k === step ? 'step' : undefined}
                    className={clsx(
                      'w-6 h-6 rounded-full border text-[11px] font-mono font-semibold transition-colors',
                      k === step
                        ? 'bg-[var(--brand-purple)] border-[var(--brand-purple)] text-white'
                        : k < step
                          ? 'border-[var(--brand-purple)] text-[var(--brand-purple)] bg-[var(--surface)]'
                          : 'border-[var(--border-line)] text-[var(--text-secondary)] bg-[var(--page-bg)]',
                    )}
                  >
                    {k + 1}
                  </button>
                ))}
                {atEnd && !waitingHere && <span className="text-xs text-[var(--text-secondary)] self-center ml-1">End of this path. Restart or pick another scenario.</span>}
              </div>
            </>
          )}
        </Card>
      </div>

      {/* Diagram + inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] gap-5 items-start">
        <Card className="!p-3 flex flex-col gap-2">
          <FlowDiagram
            selected={shown}
            current={isLive ? (trace?.current ?? null) : exploreAll ? null : current?.node ?? null}
            pathNodes={isLive ? (trace?.reached ?? null) : pathNodes}
            doneEdges={isLive ? (trace?.edges ?? new Set()) : exploreAll ? new Set() : doneEdges}
            pathEdges={isLive ? (trace?.edges ?? null) : pathEdges}
            filter={filter}
            onSelect={select}
          />
          <div className="flex flex-wrap gap-1.5 px-1" role="group" aria-label="Filter by type">
            {(Object.keys(NODE_TYPE_LABEL) as NodeType[]).map((t) => (
              <button
                key={t}
                type="button"
                aria-pressed={filter === t}
                onClick={() => setFilter((f) => (f === t ? null : t))}
                className={clsx(
                  'flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11.5px] font-medium bg-[var(--page-bg)] transition-colors',
                  filter === t ? 'border-[var(--brand-purple)] ring-1 ring-[var(--brand-purple)]' : 'border-[var(--border-line)] hover:border-[var(--brand-purple)]',
                )}
              >
                <span
                  className="w-3 h-3 rounded-[3px] border-[1.5px]"
                  style={{ background: TYPE_STYLE[t].fill, borderColor: TYPE_STYLE[t].stroke, borderStyle: TYPE_STYLE[t].dash ? 'dashed' : 'solid' }}
                />
                {NODE_TYPE_LABEL[t]}
              </button>
            ))}
          </div>
          <p className="text-[11.5px] text-[var(--text-secondary)] px-1 m-0">
            Animated edges show the path so far. Dashed boxes are where a person or another team decides. Click a legend type to isolate it.
          </p>
        </Card>

        <Inspector selected={shown} tab={tab} onTab={setTab} stepPayload={isLive ? undefined : stepPayload} live={liveInspect} />
      </div>

      {/* Safety model */}
      <Card className="flex flex-col gap-3">
        <h2 className="text-base font-bold text-[var(--text-primary)] m-0">Where people stay in control</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
          {[
            ['Reallocation', 'Taking stock reserved for another order is only ever a proposal. A planner approves or rejects it.', 'gate'],
            ['Purchase', 'Lot B dates assume the buyer approves the purchase, so the proposal is marked provisional.', 'rfq'],
            ['Delivery date', 'A planner confirms or rejects every date proposal. Rejecting re-runs the order.', 'review'],
            ['Customer email', 'The comms agent drafts from database facts only; a person sends it.', 'final'],
          ].map(([title, text, node]) => (
            <button
              key={title}
              type="button"
              onClick={() => select(node as NodeId)}
              className="text-left rounded-lg border border-[var(--border-line)] bg-[var(--page-bg)] p-3 hover:border-[var(--brand-purple)] transition-colors"
            >
              <div className="text-sm font-bold text-[var(--text-primary)]">{title}</div>
              <div className="text-xs text-[var(--text-secondary)] mt-1 leading-relaxed">{text}</div>
            </button>
          ))}
        </div>
      </Card>

      <LadderPlayground />
    </div>
  );
};
