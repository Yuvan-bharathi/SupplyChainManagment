import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { mockRepository, type OrderRecord, type ShortageAlert, type ApprovalRecord } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  TrendingUp,
  AlertTriangle,
  Clock,
  CheckCircle2,
  Package,
  Layers,
  ArrowRight,
} from 'lucide-react';

export const CommandCentreView: React.FC<{ onNavigate: (route: string) => void }> = ({
  onNavigate,
}) => {
  const { currentPlant } = useAuth();
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [shortages, setShortages] = useState<ShortageAlert[]>([]);
  const [approvals, setApprovals] = useState<ApprovalRecord[]>([]);

  useEffect(() => {
    mockRepository.getOrders().then(setOrders);
    mockRepository.getShortages().then(setShortages);
    mockRepository.getApprovals().then(setApprovals);
  }, [currentPlant]);

  const totalRevenueAtRisk = shortages.reduce((sum, s) => sum + s.revenueAtRiskInr, 0);
  const pendingApprovalsCount = approvals.filter((a) => a.status === 'ACTIONABLE').length;

  return (
    <div className="flex flex-col gap-6">
      {/* Page Title & Status */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Supply Chain Command Centre</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Operational control tower across multi-echelon intake, inventory, sourcing and logistics
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="green" dot>
            All 5 Specialist Agents Active
          </Badge>
          <Badge variant="blue">
            Orchestrator v1.2.1
          </Badge>
        </div>
      </div>

      {/* High-Level Metric Ribbon */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card depth={1} className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
            <span>Active Customer Orders</span>
            <Package className="w-4 h-4 text-[var(--brand-purple)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">{orders.length} Orders</div>
          <div className="text-[11px] text-[var(--text-muted)] flex items-center gap-1">
            <span className="text-emerald-600 font-semibold flex items-center">
              <TrendingUp className="w-3 h-3 mr-0.5" /> 10,000 units
            </span>
            <span>in current production cycle</span>
          </div>
        </Card>

        <Card depth={3} className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
            <span>Material Deficit Exposure</span>
            <AlertTriangle className="w-4 h-4 text-[var(--brand-orange)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">
            ₹{(totalRevenueAtRisk / 1000000).toFixed(1)}M
          </div>
          <div className="text-[11px] text-[var(--text-muted)]">
            {shortages.length} component shortages impacting active orders
          </div>
        </Card>

        <Card depth={2} className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
            <span>Pending DoA Approvals</span>
            <Clock className="w-4 h-4 text-[var(--brand-blue)]" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">
            {pendingApprovalsCount} Actionable
          </div>
          <div className="text-[11px] text-[var(--brand-blue)] font-medium">
            Requires human Buyer & Order Commitment sign-off
          </div>
        </Card>

        <Card depth={4} className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-xs text-[var(--text-secondary)] font-medium">
            <span>On-Time Delivery Target</span>
            <CheckCircle2 className="w-4 h-4 text-emerald-500" />
          </div>
          <div className="text-2xl font-bold text-[var(--text-primary)]">98.4%</div>
          <div className="text-[11px] text-[var(--text-muted)]">
            Promised vs. Requested SLA compliance
          </div>
        </Card>
      </div>

      {/* Operational Bottleneck Heatmap & Plant Split */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <Card className="lg:col-span-2 flex flex-col gap-4">
          <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-3">
            <div>
              <h2 className="text-sm font-bold text-[var(--text-primary)]">
                Supply Chain Workflow Bottleneck Heatmap
              </h2>
              <p className="text-xs text-[var(--text-secondary)] mt-0.5">
                Real-time gate friction across the 6-stage lifecycle
              </p>
            </div>
            <Badge variant="purple">Live State</Badge>
          </div>

          <div className="grid grid-cols-5 gap-2.5 text-center text-xs">
            <div className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-col gap-1.5">
              <span className="font-semibold text-[var(--text-secondary)]">1. Intake</span>
              <span className="text-xs font-bold text-emerald-600">CLEARED</span>
              <span className="text-[10px] text-[var(--text-muted)]">OCR: 99% Conf</span>
            </div>

            <div className="p-3 rounded-lg border border-amber-300 bg-amber-50 dark:bg-amber-950/20 dark:border-amber-800 flex flex-col gap-1.5">
              <span className="font-semibold text-amber-800 dark:text-amber-200">2. Feasibility</span>
              <span className="text-xs font-bold text-amber-600">SHORTAGE (2)</span>
              <span className="text-[10px] text-amber-700 dark:text-amber-300">Battery Deficit</span>
            </div>

            <div className="p-3 rounded-lg border border-indigo-300 bg-indigo-50 dark:bg-indigo-950/20 dark:border-indigo-800 flex flex-col gap-1.5">
              <span className="font-semibold text-indigo-800 dark:text-indigo-200">3. Sourcing</span>
              <span className="text-xs font-bold text-indigo-600">AWARD READY</span>
              <span className="text-[10px] text-indigo-700 dark:text-indigo-300">Buyer Gate</span>
            </div>

            <div className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-col gap-1.5">
              <span className="font-semibold text-[var(--text-secondary)]">4. Assembly</span>
              <span className="text-xs font-bold text-[var(--text-primary)]">SCHEDULED</span>
              <span className="text-[10px] text-[var(--text-muted)]">Read-only PP</span>
            </div>

            <div className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] flex flex-col gap-1.5">
              <span className="font-semibold text-[var(--text-secondary)]">5. Dispatch</span>
              <span className="text-xs font-bold text-emerald-600">OPTIMAL</span>
              <span className="text-[10px] text-[var(--text-muted)]">Logistics Lead</span>
            </div>
          </div>

          <div className="p-3 rounded-lg bg-[var(--brand-purple-soft)] border border-[var(--brand-purple)]/20 text-xs text-[var(--brand-purple)] flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Layers className="w-4 h-4 text-[var(--brand-purple)]" />
              <span>
                <strong>Actionable Gate:</strong> Order <strong>SO-1001</strong> requires Buyer PO award approval and Order Commitment sign-off.
              </span>
            </div>
            <button
              onClick={() => onNavigate('/app/approvals')}
              className="font-bold underline hover:opacity-80 flex items-center gap-1"
            >
              Go to Inbox <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </Card>

        {/* Dual Plant Comparison Card */}
        <Card className="flex flex-col gap-4">
          <div className="border-b border-[var(--border-line)] pb-3">
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Plant Capacity Comparison</h2>
            <p className="text-xs text-[var(--text-secondary)] mt-0.5">Chennai P01 vs. Noida P02</p>
          </div>

          <div className="flex flex-col gap-3">
            <div className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] flex flex-col gap-1">
              <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-primary)]">
                <span>Chennai Plant (P01)</span>
                <span className="text-[var(--brand-purple)]">82% Utilized</span>
              </div>
              <div className="w-full bg-[var(--muted-fill)] h-2 rounded-full overflow-hidden">
                <div className="bg-[var(--brand-purple)] h-full w-[82%]" />
              </div>
              <span className="text-[10px] text-[var(--text-muted)]">
                Specialized in 5G Flagship Assembly (Apex)
              </span>
            </div>

            <div className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] flex flex-col gap-1">
              <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-primary)]">
                <span>Noida Plant (P02)</span>
                <span className="text-[var(--brand-blue)]">64% Utilized</span>
              </div>
              <div className="w-full bg-[var(--muted-fill)] h-2 rounded-full overflow-hidden">
                <div className="bg-[var(--brand-blue)] h-full w-[64%]" />
              </div>
              <span className="text-[10px] text-[var(--text-muted)]">
                Specialized in Budget 4G Series (Pulse)
              </span>
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
};
