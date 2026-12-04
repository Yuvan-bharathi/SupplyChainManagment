import React, { useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { Drawer } from '@/components/drawer/Drawer';
import type { AgentPipelineDto, OrderDetailDto } from '@/services/api/types';
import {
  Play,
  Mail,
  Globe,
  ArrowLeftRight,
  Database,
  Eye,
  Bot,
  Boxes,
  FileSpreadsheet,
  Award,
  Truck,
  Layers,
  ShieldCheck,
  UserCheck,
  Send,
  ClipboardCheck,
  ArrowRight,
  Activity,
} from 'lucide-react';

interface AgentPipelineDiagramProps {
  pipeline?: AgentPipelineDto | null;
  orderTrace?: OrderDetailDto | null;
  onNavigate?: (route: string) => void;
  title?: string;
  subtitle?: string;
}

interface InspectedNode {
  id: string;
  title: string;
  subtitle: string;
  category: string;
  targetRoute?: string;
  targetLabel?: string;
  metrics: Array<{ label: string; value: string }>;
  notes: string;
}

export const AgentPipelineDiagram: React.FC<AgentPipelineDiagramProps> = ({
  pipeline,
  orderTrace,
  onNavigate,
  title = 'Agentic Orchestration Pipeline',
  subtitle = 'Closed-loop intake, specialist collaboration, policy verification, human-gated execution and immutable audit',
}) => {
  const [inspected, setInspected] = useState<InspectedNode | null>(null);

  const isOrderMode = Boolean(orderTrace);
  const activeChannel = orderTrace?.inboundMessages?.[0]?.channel?.toLowerCase() || null;

  const findSpecialist = (id: string) =>
    pipeline?.specialists.find((s) => s.agentId === id);

  const findOrderTask = (agentId: string) =>
    orderTrace?.workflows?.[0]?.tasks?.find((t) => t.agentId === agentId);

  const sourceNodes = [
    { id: 'email', label: 'Email', x: 140, icon: <Mail className="w-4 h-4" /> },
    { id: 'portal', label: 'Portal', x: 188, icon: <Globe className="w-4 h-4" /> },
    { id: 'EDI', label: 'EDI / API', x: 236, icon: <ArrowLeftRight className="w-4 h-4" /> },
    { id: 'ERP', label: 'ERP', x: 284, icon: <Database className="w-4 h-4" /> },
  ];

  const specialistNodes = [
    { id: 'A-INV', label: 'Inventory', x: 292, icon: <Boxes className="w-4 h-4" />, route: '/app/inventory' },
    { id: 'A-RFQ', label: 'RFQ', x: 348, icon: <FileSpreadsheet className="w-4 h-4" />, route: '/app/procurement/rfqs' },
    { id: 'A-SUP', label: 'Supplier', x: 404, icon: <Award className="w-4 h-4" />, route: '/app/suppliers' },
    { id: 'A-LOG', label: 'Logistics', x: 460, icon: <Truck className="w-4 h-4" />, route: '/app/logistics/shipments' },
    { id: 'A-ORD', label: 'Context', x: 516, icon: <Layers className="w-4 h-4" />, route: '/app/orders' },
  ];

  const getSourceCount = (id: string): number =>
    pipeline?.sources.find((s) => s.id.toLowerCase() === id.toLowerCase())?.count ?? 0;

  const openTriggerDrawer = () => {
    setInspected({
      id: 'trigger',
      title: isOrderMode ? `Order Trigger: ${orderTrace!.orderNumber}` : 'Order Intake Trigger',
      subtitle: isOrderMode ? `Customer PO: ${orderTrace!.customerPoNo}` : 'Customer PO & Order Change Events',
      category: 'START',
      targetRoute: isOrderMode ? `/app/orders/${orderTrace!.id}` : '/app/orders',
      targetLabel: isOrderMode ? 'View Order Overview' : 'Open Order Workflows',
      metrics: isOrderMode
        ? [
            { label: 'Order ID', value: orderTrace!.orderNumber },
            { label: 'Requested Date', value: orderTrace!.requestedDate },
            { label: 'Order Value', value: `₹${(orderTrace!.totalAmount / 100000).toFixed(2)} Lakh` },
            { label: 'Plant', value: orderTrace!.plantId },
          ]
        : [
            { label: 'Total Orders Triggered', value: String(pipeline?.triggerCount ?? 0) },
            { label: 'Plant Scope', value: pipeline?.plantId || 'P01' },
          ],
      notes: 'Every new customer PO or order change event initiates a tracked workflow and parallel gate verification.',
    });
  };

  const openIntakeDrawer = () => {
    const task = findOrderTask('A-INT');
    setInspected({
      id: 'intake',
      title: 'Watch & Intake (A-INT)',
      subtitle: 'Detect, extract fields, deduplicate & classify',
      category: 'INTAKE',
      targetRoute: '/app/orders',
      targetLabel: 'Open Order Intake Queue',
      metrics: isOrderMode
        ? [
            { label: 'Channel', value: orderTrace?.inboundMessages?.[0]?.channel || 'ERP/EDI' },
            { label: 'Sender', value: orderTrace?.inboundMessages?.[0]?.sender || 'Customer' },
            { label: 'Task Confidence', value: task ? `${(task.confidence * 100).toFixed(1)}%` : '—' },
          ]
        : [
            { label: 'Messages Ingested', value: String(pipeline?.intake.messagesIngested ?? 0) },
            { label: 'Documents Extracted', value: String(pipeline?.intake.documentsExtracted ?? 0) },
            { label: 'Avg Intake Latency', value: pipeline?.intake.avgLatencyMs != null ? `${pipeline.intake.avgLatencyMs} ms` : '—' },
          ],
      notes:
        task?.reasoningSummary ||
        'Monitors Email, Portal, EDI/API, and ERP feeds, extracts structured line items, and checks duplicate hashes.',
    });
  };

  const openOrchestratorDrawer = () => {
    setInspected({
      id: 'orchestrator',
      title: 'AI Agent — Central Orchestrator (A-ORC)',
      subtitle: 'Plans multi-agent tasks, tracks state & escalates gates',
      category: 'ORCHESTRATION',
      targetRoute: '/app/agent-operations',
      targetLabel: 'Open Agent Operations',
      metrics: isOrderMode
        ? [
            { label: 'Workflow ID', value: orderTrace?.workflows?.[0]?.workflowId || 'N/A' },
            { label: 'Workflow Status', value: orderTrace?.workflows?.[0]?.status?.toUpperCase() || 'ACTIVE' },
            { label: 'Agent Tasks Executed', value: String(orderTrace?.workflows?.[0]?.tasks?.length ?? 0) },
          ]
        : [
            { label: 'Total Workflows', value: String(pipeline?.orchestrator.workflowsTotal ?? 0) },
            { label: 'Active Workflows', value: String(pipeline?.orchestrator.workflowsActive ?? 0) },
            { label: 'Avg Latency', value: pipeline?.orchestrator.avgLatencyMs != null ? `${pipeline.orchestrator.avgLatencyMs} ms` : '—' },
          ],
      notes: 'Coordinates specialist agents across shared_context while enforcing Decision Baseline v1.2.1 human boundaries.',
    });
  };

  const openSpecialistDrawer = (sp: { id: string; label: string; route: string }) => {
    const m = findSpecialist(sp.id);
    const t = findOrderTask(sp.id);
    setInspected({
      id: sp.id,
      title: `${sp.label} Specialist Agent (${sp.id})`,
      subtitle: `Domain: ${m?.domain?.toUpperCase() || sp.label.toUpperCase()}`,
      category: 'SPECIALIST AGENT',
      targetRoute: sp.route,
      targetLabel: `Open ${sp.label} Workspace`,
      metrics: isOrderMode
        ? [
            { label: 'Task Status', value: t ? t.status.toUpperCase() : 'STANDBY' },
            { label: 'Confidence', value: t ? `${(t.confidence * 100).toFixed(1)}%` : '—' },
            { label: 'Grounding Check', value: t ? (t.groundingPassed ? 'PASSED' : 'REVIEW') : '—' },
          ]
        : [
            { label: 'Tasks Executed', value: String(m?.tasksCount ?? 0) },
            { label: 'Avg Latency', value: m?.avgLatencyMs != null ? `${m.avgLatencyMs} ms` : '—' },
            { label: 'Agent Status', value: m?.isActive ? 'ACTIVE' : 'INACTIVE' },
          ],
      notes:
        t?.reasoningSummary ||
        `Specialist execution agent handling domain calculations and preparing decision evidence for human review.`,
    });
  };

  const openPolicyDrawer = () => {
    setInspected({
      id: 'policy',
      title: 'Policy Check & Parallel Gates',
      subtitle: 'Finance Credit/Margin Gate + Decision 11 Availability + DoA Rules',
      category: 'DECIDE',
      targetRoute: isOrderMode ? `/app/orders/${orderTrace!.id}` : '/app/approvals',
      targetLabel: isOrderMode ? 'View Order Gates' : 'Open Approvals & Policy',
      metrics: isOrderMode
        ? [
            { label: 'Finance Gate', value: orderTrace!.financeGate.status },
            { label: 'Inventory Gate', value: orderTrace!.inventoryGate.status },
            { label: 'Margin %', value: `${orderTrace!.financeGate.marginPct}%` },
          ]
        : [
            { label: 'Active DoA Policy Rules', value: String(pipeline?.policyCheck.activeRulesCount ?? 0) },
            { label: 'Finance Checks Run', value: String(pipeline?.policyCheck.financeChecksCount ?? 0) },
            { label: 'Passed Finance Checks', value: String(pipeline?.policyCheck.passedCount ?? 0) },
          ],
      notes: 'Evaluates credit limit, margin floor, net physical availability, and DoA approval thresholds.',
    });
  };

  const openActionDrawer = (
    id: string,
    titleText: string,
    subtitleText: string,
    route: string,
    metrics: Array<{ label: string; value: string }>,
    notes: string
  ) => {
    setInspected({
      id,
      title: titleText,
      subtitle: subtitleText,
      category: 'ACTION',
      targetRoute: route,
      targetLabel: 'Open Domain Screen',
      metrics,
      notes,
    });
  };

  const openAuditDrawer = () => {
    setInspected({
      id: 'audit',
      title: 'Audit Trail & Outcomes',
      subtitle: 'Immutable event ledger, grounding checks & KPI updates',
      category: 'RESULT',
      targetRoute: '/app/audit',
      targetLabel: 'Open Audit & Telemetry',
      metrics: isOrderMode
        ? [
            { label: 'Events Logged', value: String(orderTrace?.workflows?.[0]?.events?.length ?? 0) },
            { label: 'Order Status', value: orderTrace!.status.toUpperCase() },
            { label: 'Promised Date', value: orderTrace!.promisedDate || 'Pending' },
          ]
        : [
            { label: 'Workflow Events Logged', value: String(pipeline?.auditOutcomes.eventsLoggedCount ?? 0) },
            { label: 'Grounding Checks', value: String(pipeline?.auditOutcomes.groundingTotalCount ?? 0) },
            { label: 'Grounding Pass Rate', value: `${pipeline?.auditOutcomes.groundingPassedPct ?? 100}%` },
          ],
      notes: 'Every tool invocation, LLM call, grounding score, and human approval is logged immutably and feeds downstream KPIs.',
    });
  };

  return (
    <Card className="flex flex-col gap-4 overflow-hidden">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-3">
        <div>
          <div className="flex items-center gap-2">
            <Activity className="w-4 h-4 text-[var(--brand-purple)]" />
            <h2 className="text-sm font-bold text-[var(--text-primary)]">{title}</h2>
            <Badge variant="purple" size="sm" dot>
              {isOrderMode ? `Trace: ${orderTrace!.orderNumber}` : `Plant ${pipeline?.plantId || 'P01'}`}
            </Badge>
          </div>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">{subtitle}</p>
        </div>

        <span className="text-[11px] text-[var(--text-muted)] font-medium">
          Click any node to inspect live CSV metrics
        </span>
      </div>

      {/* Scrollable Fixed-Ratio Canvas Container (1:1 SVG <-> CSS Pixel Coordinates) */}
      <div className="overflow-x-auto pb-1">
        <div
          className="relative mx-auto shrink-0 rounded-xl border border-[var(--border-line)] overflow-hidden select-none"
          style={{
            width: '996px',
            height: '478px',
            backgroundColor: 'var(--brand-bg)',
            backgroundImage: 'radial-gradient(var(--ghost-ink) 1px, transparent 1px)',
            backgroundSize: '18px 18px',
          }}
        >
          {/* SVG Connectors & Section Labels (exact 996x478 pixel space) */}
          <svg
            width="996"
            height="478"
            viewBox="0 0 996 478"
            className="absolute inset-0 pointer-events-none"
          >
            <defs>
              <marker id="arrow-blue" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
                <path d="M0,0 L6,3 L0,6 Z" fill="#4d8eeb" />
              </marker>
              <marker id="arrow-purple" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
                <path d="M0,0 L6,3 L0,6 Z" fill="#6f3dba" />
              </marker>
              <marker id="arrow-teal" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
                <path d="M0,0 L6,3 L0,6 Z" fill="#0f766e" />
              </marker>
            </defs>

            {/* Section Captions */}
            <text x="64" y="180" textAnchor="middle" fill="#64748b" fontSize="10" fontWeight="700" letterSpacing="1.6">
              START
            </text>
            <text x="212" y="26" textAnchor="middle" fill="#64748b" fontSize="10" fontWeight="700" letterSpacing="1.6">
              SOURCES
            </text>
            <text x="404" y="26" textAnchor="middle" fill="#64748b" fontSize="10" fontWeight="700" letterSpacing="1.6">
              THE AGENT AND ITS SPECIALISTS
            </text>
            <text x="580" y="180" textAnchor="middle" fill="#64748b" fontSize="10" fontWeight="700" letterSpacing="1.6">
              DECIDE
            </text>
            <text x="758" y="26" textAnchor="middle" fill="#64748b" fontSize="10" fontWeight="700" letterSpacing="1.6">
              ACTIONS
            </text>
            <text x="926" y="180" textAnchor="middle" fill="#64748b" fontSize="10" fontWeight="700" letterSpacing="1.6">
              RESULT
            </text>

            {/* Dotted Connectors from 4 Sources into Watch & Intake top edge (212, 194) */}
            {sourceNodes.map((s) => {
              const highlighted = activeChannel === s.id.toLowerCase();
              return (
                <g key={s.id}>
                  <path
                    d={`M ${s.x} 116 C ${s.x} 156, 212 156, 212 194`}
                    fill="none"
                    stroke={highlighted ? '#6f3dba' : '#d97706'}
                    strokeOpacity={activeChannel ? (highlighted ? 0.95 : 0.25) : 0.6}
                    strokeWidth={highlighted ? 2 : 1.5}
                    strokeDasharray="3 4"
                  />
                  <circle
                    cx={s.x}
                    cy={116}
                    r="2"
                    fill={highlighted ? '#6f3dba' : '#d97706'}
                    fillOpacity={activeChannel ? (highlighted ? 0.95 : 0.3) : 0.65}
                  />
                </g>
              );
            })}
            <circle cx="212" cy="195" r="2.5" fill="#4d8eeb" />

            {/* Main Trunk Lines aligned strictly along y = 220 */}
            <line x1="88" y1="220" x2="184" y2="220" stroke="#4d8eeb" strokeWidth="1.8" markerEnd="url(#arrow-blue)" />
            <circle cx="88" cy="220" r="2.5" fill="#059669" />

            <line x1="236" y1="220" x2="308" y2="220" stroke="#6f3dba" strokeWidth="2" markerEnd="url(#arrow-purple)" />
            <circle cx="236" cy="220" r="2.5" fill="#4d8eeb" />

            <line x1="496" y1="220" x2="552" y2="220" stroke="#6f3dba" strokeWidth="2" markerEnd="url(#arrow-purple)" />
            <circle cx="496" cy="220" r="2.5" fill="#6f3dba" />

            {/* Dotted Fan-out from Orchestrator bottom (404, 258) to 5 Specialists top (sp.x, 326) */}
            <circle cx="404" cy="258" r="2.5" fill="#6f3dba" />
            {specialistNodes.map((sp) => (
              <g key={sp.id}>
                <path
                  d={`M 404 259 C 404 296, ${sp.x} 296, ${sp.x} 324`}
                  fill="none"
                  stroke="#f58a3a"
                  strokeOpacity="0.7"
                  strokeWidth="1.5"
                  strokeDasharray="3 4"
                />
                <circle cx={sp.x} cy="326" r="2.5" fill="#f58a3a" />
              </g>
            ))}

            {/* Curved Bezier Branches: Policy Check right edge (604, 220) -> 5 Actions left border (666, ay) */}
            <circle cx="604" cy="220" r="2.5" fill="#4d8eeb" />
            {[72, 146, 220, 294, 368].map((ay, idx) => (
              <g key={`in-${ay}`}>
                <path
                  d={`M 604 220 C 636 220, 634 ${ay}, 664 ${ay}`}
                  fill="none"
                  stroke={idx === 3 ? '#f58a3a' : '#4d8eeb'}
                  strokeWidth={idx === 3 ? 1.8 : 1.5}
                  strokeOpacity="0.82"
                />
                <circle cx="666" cy={ay} r="2.5" fill={idx === 3 ? '#f58a3a' : '#4d8eeb'} />
              </g>
            ))}

            {/* Gate vertical connector: Person approves bottom (758, 319) -> Send confirmation top (758, 343) */}
            <line x1="758" y1="319" x2="758" y2="343" stroke="#f58a3a" strokeWidth="1.8" strokeDasharray="3 3" />

            {/* Converging Curves: 5 Actions right border (850, ay) -> Audit & Outcomes left border (898, 220) */}
            {[72, 146, 220, 294, 368].map((ay, idx) => (
              <g key={`out-${ay}`}>
                <path
                  d={`M 852 ${ay} C 878 ${ay}, 876 220, 898 220`}
                  fill="none"
                  stroke={idx === 3 ? '#f58a3a' : '#0f766e'}
                  strokeWidth="1.5"
                  strokeOpacity="0.72"
                />
                <circle cx="850" cy={ay} r="2.5" fill={idx === 3 ? '#f58a3a' : '#0f766e'} />
              </g>
            ))}
            <circle cx="900" cy="220" r="2.5" fill="#0f766e" />

            {/* Bottom Closed-Loop Feedback Curve */}
            <path
              d="M 926 286 L 926 442 L 64 442 L 64 290"
              fill="none"
              stroke="#0f766e"
              strokeOpacity="0.55"
              strokeWidth="1.5"
              strokeDasharray="4 4"
              markerEnd="url(#arrow-teal)"
            />
          </svg>

          {/* START: Trigger Node (48x48 icon strictly centered at 64, 220) */}
          <button
            type="button"
            onClick={openTriggerDrawer}
            style={{ left: '64px', top: '220px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-12 h-12 rounded-xl bg-emerald-50 border-2 border-emerald-500 text-emerald-700 flex items-center justify-center shadow-xs hover:scale-105 transition-transform cursor-pointer"
          >
            <Play className="w-5 h-5 fill-emerald-600/20" />
            <div className="absolute top-full left-1/2 -translate-x-1/2 mt-1.5 text-center leading-tight w-24 pointer-events-none">
              <div className="text-[11px] font-bold text-[var(--text-primary)]">Trigger</div>
              <div className="text-[10px] text-[var(--text-muted)]">
                {isOrderMode ? orderTrace!.orderNumber : `${pipeline?.triggerCount ?? 0} orders`}
              </div>
            </div>
          </button>

          {/* SOURCES: 4 Circular Channel Nodes (40x40 circles centered at src.x, 72) */}
          {sourceNodes.map((src) => {
            const isHighlighted = activeChannel === src.id.toLowerCase();
            return (
              <button
                type="button"
                key={src.id}
                onClick={openIntakeDrawer}
                style={{ left: `${src.x}px`, top: '72px', transform: 'translate(-50%, -50%)' }}
                className={`absolute w-10 h-10 rounded-full flex items-center justify-center border transition-all shadow-xs hover:scale-105 cursor-pointer ${
                  isHighlighted
                    ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                    : 'bg-[var(--surface)] text-[var(--brand-blue)] border-[var(--brand-blue)]/45'
                }`}
              >
                {src.icon}
                <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1 text-[10px] font-semibold text-[var(--text-secondary)] whitespace-nowrap pointer-events-none">
                  {src.label}
                </div>
                {!isOrderMode && (
                  <span className="absolute top-full left-1/2 -translate-x-1/2 mt-1 text-[9px] font-mono text-[var(--text-muted)] whitespace-nowrap pointer-events-none">
                    {getSourceCount(src.id).toLocaleString()}
                  </span>
                )}
              </button>
            );
          })}

          {/* WATCH & INTAKE Node (48x48 icon strictly centered at 212, 220) */}
          <button
            type="button"
            onClick={openIntakeDrawer}
            style={{ left: '212px', top: '220px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-12 h-12 rounded-xl bg-[var(--surface)] border-2 border-[var(--brand-blue)] text-[var(--brand-blue)] flex items-center justify-center shadow-xs hover:scale-105 transition-transform cursor-pointer"
          >
            <Eye className="w-5 h-5" />
            <div className="absolute top-full left-1/2 -translate-x-1/2 mt-1.5 text-center leading-tight w-28 pointer-events-none">
              <div className="text-[11px] font-bold text-[var(--text-primary)]">Watch & intake</div>
              <div className="text-[10px] text-[var(--text-muted)]">Detect, extract, dedupe</div>
            </div>
          </button>

          {/* CENTRAL ORCHESTRATOR Node (184x74 card centered at 404, 220) */}
          <button
            type="button"
            onClick={openOrchestratorDrawer}
            style={{ left: '404px', top: '220px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-[184px] h-[74px] rounded-2xl bg-[var(--surface)] border-2 border-[var(--brand-purple)] px-3.5 py-2.5 flex items-center gap-3 shadow-md hover:shadow-lg transition-all cursor-pointer text-left"
          >
            <div className="w-10 h-10 rounded-xl bg-[var(--brand-purple)] text-white flex items-center justify-center shrink-0 shadow-xs">
              <Bot className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--brand-purple)]">
                AI AGENT
              </div>
              <div className="text-xs font-bold text-[var(--text-primary)] leading-tight">
                Orchestrator
              </div>
              <div className="text-[10px] text-[var(--text-secondary)] truncate">
                Plans, tracks, decides
              </div>
            </div>
          </button>

          {/* 5 SPECIALIST AGENT Circles (44x44 circles centered at sp.x, 350) */}
          {specialistNodes.map((sp) => {
            const m = findSpecialist(sp.id);
            const t = findOrderTask(sp.id);
            const executedInOrder = Boolean(t);
            return (
              <button
                type="button"
                key={sp.id}
                onClick={() => openSpecialistDrawer(sp)}
                style={{ left: `${sp.x}px`, top: '350px', transform: 'translate(-50%, -50%)' }}
                className={`absolute w-11 h-11 rounded-full flex items-center justify-center border-2 transition-all shadow-xs hover:scale-105 cursor-pointer ${
                  executedInOrder
                    ? 'bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] border-[var(--brand-purple)]'
                    : 'bg-[var(--surface)] text-[var(--brand-blue)] border-[var(--brand-blue)]/45'
                }`}
              >
                {sp.icon}
                <div className="absolute top-full left-1/2 -translate-x-1/2 mt-1.5 text-center leading-tight whitespace-nowrap pointer-events-none">
                  <div className="text-[10px] font-semibold text-[var(--text-primary)]">{sp.label}</div>
                  <div className="text-[9px] font-mono text-[var(--text-muted)]">
                    {isOrderMode
                      ? t
                        ? `${(t.confidence * 100).toFixed(0)}%`
                        : 'standby'
                      : `${m?.tasksCount?.toLocaleString() ?? 0}`}
                  </div>
                </div>
              </button>
            );
          })}

          {/* DECIDE: Policy Check Node (48x48 icon strictly centered at 580, 220) */}
          <button
            type="button"
            onClick={openPolicyDrawer}
            style={{ left: '580px', top: '220px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-12 h-12 rounded-xl bg-[var(--brand-blue-soft)] border-2 border-[var(--brand-blue)] text-[var(--brand-blue)] flex items-center justify-center shadow-xs hover:scale-105 transition-transform cursor-pointer"
          >
            <ShieldCheck className="w-5 h-5" />
            <div className="absolute top-full left-1/2 -translate-x-1/2 mt-1.5 text-center leading-tight w-28 pointer-events-none">
              <div className="text-[11px] font-bold text-[var(--text-primary)]">Policy check</div>
              <div className="text-[10px] text-[var(--text-muted)]">
                {isOrderMode
                  ? `Fin: ${orderTrace!.financeGate.status} | Inv: ${orderTrace!.inventoryGate.status}`
                  : `${pipeline?.policyCheck.activeRulesCount ?? 18} active rules`}
              </div>
            </div>
          </button>

          {/* 5 ACTION PILLS (184x50 cards centered at x=758, y=[72, 146, 220, 294, 368]) */}
          <button
            type="button"
            onClick={() =>
              openActionDrawer(
                'reserve_stock',
                'Reserve Stock & Net Availability',
                'Decision 11 physical net stock reservation',
                '/app/inventory',
                [
                  {
                    label: isOrderMode ? 'Order Reservations' : 'Active Reservations',
                    value: String(
                      isOrderMode
                        ? orderTrace?.stockReservations?.length ?? 0
                        : pipeline?.actions.reserveStockCount ?? 0
                    ),
                  },
                ],
                'Hard allocations and soft holds verified against physical on-hand stock.'
              )
            }
            style={{ left: '758px', top: '72px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-[184px] h-[50px] rounded-xl bg-[var(--surface)] border border-[var(--brand-blue)]/45 hover:border-[var(--brand-blue)] px-3 flex items-center gap-2.5 shadow-xs hover:shadow cursor-pointer text-left"
          >
            <Boxes className="w-4 h-4 text-[var(--brand-blue)] shrink-0" />
            <div className="min-w-0">
              <div className="text-[11px] font-bold text-[var(--text-primary)] truncate">Reserve stock</div>
              <div className="text-[9px] text-[var(--text-muted)] truncate">
                {isOrderMode
                  ? `${orderTrace?.stockReservations?.length ?? 0} holds linked`
                  : `${pipeline?.actions.reserveStockCount ?? 0} reservations`}
              </div>
            </div>
          </button>

          <button
            type="button"
            onClick={() =>
              openActionDrawer(
                'draft_po',
                'Draft PO & Buyer Gate',
                'Procurement sourcing & Buyer L1 authorization',
                '/app/procurement/rfqs',
                [
                  {
                    label: 'Purchase Orders',
                    value: String(pipeline?.actions.purchaseOrdersCount ?? 0),
                  },
                ],
                'Every PO requires human Buyer L1 approval (and DoA levels where thresholds apply) before ERP issuance.'
              )
            }
            style={{ left: '758px', top: '146px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-[184px] h-[50px] rounded-xl bg-[var(--surface)] border border-[var(--brand-blue)]/45 hover:border-[var(--brand-blue)] px-3 flex items-center gap-2.5 shadow-xs hover:shadow cursor-pointer text-left"
          >
            <FileSpreadsheet className="w-4 h-4 text-[var(--brand-blue)] shrink-0" />
            <div className="min-w-0">
              <div className="text-[11px] font-bold text-[var(--text-primary)] truncate">Draft PO & Buyer gate</div>
              <div className="text-[9px] text-[var(--text-muted)] truncate">
                Buyer L1 required • {pipeline?.actions.purchaseOrdersCount ?? 0} POs
              </div>
            </div>
          </button>

          <button
            type="button"
            onClick={() =>
              openActionDrawer(
                'truck_booking',
                'Truck Booking & Dispatch',
                'Carrier scheduling approved by Logistics Lead',
                '/app/logistics/shipments',
                [
                  {
                    label: isOrderMode ? 'Order Shipments' : 'Total Shipments',
                    value: String(
                      isOrderMode ? orderTrace?.shipments.length ?? 0 : pipeline?.actions.shipmentsCount ?? 0
                    ),
                  },
                ],
                'Logistics Lead approves every truck booking prior to carrier dispatch.'
              )
            }
            style={{ left: '758px', top: '220px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-[184px] h-[50px] rounded-xl bg-[var(--surface)] border border-[var(--brand-blue)]/45 hover:border-[var(--brand-blue)] px-3 flex items-center gap-2.5 shadow-xs hover:shadow cursor-pointer text-left"
          >
            <Truck className="w-4 h-4 text-[var(--brand-blue)] shrink-0" />
            <div className="min-w-0">
              <div className="text-[11px] font-bold text-[var(--text-primary)] truncate">Book transport</div>
              <div className="text-[9px] text-[var(--text-muted)] truncate">
                Logistics Lead • {isOrderMode ? orderTrace?.shipments.length ?? 0 : pipeline?.actions.shipmentsCount ?? 0} shipments
              </div>
            </div>
          </button>

          <button
            type="button"
            onClick={() =>
              openActionDrawer(
                'person_approves',
                'Person Approves (Mandatory Gate)',
                'Order Commitment, Buyer Award & DoA Levels',
                isOrderMode ? `/app/orders/${orderTrace!.id}/commitment` : '/app/approvals',
                isOrderMode
                  ? [
                      { label: 'Linked Approvals', value: String(orderTrace?.approvals.length ?? 0) },
                      { label: 'Commitment Date', value: orderTrace?.promisedDate || 'Pending' },
                    ]
                  : [
                      { label: 'Total Audited Approvals', value: String(pipeline?.actions.approvalsTotalCount ?? 0) },
                      { label: 'Pending Actionable', value: String(pipeline?.actions.approvalsPendingCount ?? 0) },
                    ],
                'Human decision gate enforced by Decision Baseline v1.2.1 before customer promises or ERP commitments are sent.'
              )
            }
            style={{ left: '758px', top: '294px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-[184px] h-[50px] rounded-xl bg-[var(--brand-peach-soft)] border-2 border-[var(--brand-orange)] px-3 flex items-center gap-2.5 shadow-xs hover:shadow cursor-pointer text-left"
          >
            <UserCheck className="w-4 h-4 text-[var(--brand-orange)] shrink-0" />
            <div className="min-w-0">
              <div className="text-[11px] font-bold text-[#9a3412] truncate">Person approves</div>
              <div className="text-[9px] text-[#c2410c] truncate">
                Mandatory DoA gate ({isOrderMode ? orderTrace?.approvals.length ?? 0 : pipeline?.actions.approvalsTotalCount ?? 0})
              </div>
            </div>
          </button>

          <button
            type="button"
            onClick={() =>
              openActionDrawer(
                'send_confirmation',
                'Send Customer Confirmation',
                'Executed strictly after Order Desk approval',
                isOrderMode ? `/app/orders/${orderTrace!.id}/commitment` : '/app/orders',
                [
                  {
                    label: isOrderMode ? 'Outbound Replies' : 'Total Outbound Messages',
                    value: String(
                      isOrderMode
                        ? orderTrace?.outboundMessages?.length ?? 0
                        : pipeline?.actions.confirmationsSentCount ?? 0
                    ),
                  },
                ],
                'Promised delivery notifications are blocked until all required approval steps are signed.'
              )
            }
            style={{ left: '758px', top: '368px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-[184px] h-[50px] rounded-xl bg-[var(--surface)] border border-[var(--brand-blue)]/45 hover:border-[var(--brand-blue)] px-3 flex items-center gap-2.5 shadow-xs hover:shadow cursor-pointer text-left"
          >
            <Send className="w-4 h-4 text-[var(--brand-blue)] shrink-0" />
            <div className="min-w-0">
              <div className="text-[11px] font-bold text-[var(--text-primary)] truncate">Send confirmation</div>
              <div className="text-[9px] text-[var(--text-muted)] truncate">
                After approval • {isOrderMode ? orderTrace?.outboundMessages?.length ?? 0 : pipeline?.actions.confirmationsSentCount ?? 0}
              </div>
            </div>
          </button>

          {/* RESULT: Audit & Outcomes (48x48 icon strictly centered at 926, 220) */}
          <button
            type="button"
            onClick={openAuditDrawer}
            style={{ left: '926px', top: '220px', transform: 'translate(-50%, -50%)' }}
            className="absolute w-12 h-12 rounded-xl bg-emerald-50 border-2 border-emerald-600 text-emerald-700 flex items-center justify-center shadow-xs hover:scale-105 transition-transform cursor-pointer"
          >
            <ClipboardCheck className="w-5 h-5" />
            <div className="absolute top-full left-1/2 -translate-x-1/2 mt-1.5 text-center leading-tight w-28 pointer-events-none">
              <div className="text-[11px] font-bold text-[var(--text-primary)]">Audit & outcomes</div>
              <div className="text-[10px] text-[var(--text-muted)]">
                {isOrderMode
                  ? `${orderTrace?.workflows?.[0]?.events?.length ?? 0} events`
                  : `${pipeline?.auditOutcomes.groundingPassedPct ?? 100}% grounded`}
              </div>
            </div>
          </button>

          {/* Feedback Loop Label Pill centered on y=442 */}
          <div
            style={{ left: '495px', top: '442px', transform: 'translate(-50%, -50%)' }}
            className="absolute px-3 py-0.5 rounded-full bg-emerald-50 border border-emerald-200 text-[11px] font-semibold text-emerald-800 pointer-events-none whitespace-nowrap"
          >
            Outcomes and replies feed the next order
          </div>
        </div>
      </div>

      {/* Node Inspector Drawer */}
      <Drawer
        isOpen={Boolean(inspected)}
        onClose={() => setInspected(null)}
        title={inspected?.title || ''}
        subtitle={inspected?.subtitle}
        width="md"
      >
        {inspected && (
          <div className="flex flex-col gap-5 text-xs">
            <div className="flex items-center gap-2">
              <Badge variant="purple" size="sm">{inspected.category}</Badge>
            </div>

            <div className="grid grid-cols-1 gap-2.5">
              {inspected.metrics.map((m) => (
                <div
                  key={m.label}
                  className="p-3 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)] flex items-center justify-between"
                >
                  <span className="text-[var(--text-secondary)] font-medium">{m.label}</span>
                  <span className="font-mono font-bold text-[var(--text-primary)]">{m.value}</span>
                </div>
              ))}
            </div>

            <div className="p-3.5 rounded-lg bg-[var(--brand-purple-soft)] border border-[var(--brand-purple)]/20 text-[var(--text-primary)] leading-relaxed">
              {inspected.notes}
            </div>

            {inspected.targetRoute && onNavigate && (
              <div className="pt-2">
                <Button
                  variant="primary"
                  size="sm"
                  icon={<ArrowRight className="w-3.5 h-3.5" />}
                  onClick={() => {
                    const route = inspected.targetRoute!;
                    setInspected(null);
                    onNavigate(route);
                  }}
                >
                  {inspected.targetLabel || 'Open Workspace'}
                </Button>
              </div>
            )}
          </div>
        )}
      </Drawer>
    </Card>
  );
};
