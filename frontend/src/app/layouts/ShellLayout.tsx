import React from 'react';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import {
  LayoutDashboard,
  ShoppingCart,
  Boxes,
  FileSpreadsheet,
  CheckSquare,
  Truck,
  ArrowDownToLine,
  Activity,
  ShieldCheck,
  Factory,
  Users2,
  BarChart3,
  Settings,
  Lock,
  AlertTriangle,
  Workflow,
  RotateCcw,
  FileText,
} from 'lucide-react';

interface ShellLayoutProps {
  children: React.ReactNode;
}

export const ShellLayout: React.FC<ShellLayoutProps> = ({ children }) => {
  const { hasPermission } = useAuth();
  const { pathname, navigate } = useRouter();

  const navGroups = [
    {
      label: 'WORKSPACE',
      items: [
        {
          label: 'Command Centre',
          route: '/app/dashboard',
          icon: <LayoutDashboard className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Order Workflows',
          route: '/app/orders',
          icon: <ShoppingCart className="w-4 h-4" />,
          permission: 'order.view',
        },
        {
          label: 'Inventory Intelligence',
          route: '/app/inventory',
          icon: <Boxes className="w-4 h-4" />,
          permission: 'inventory.view',
        },
        {
          label: 'RFQ & Sourcing',
          route: '/app/procurement/rfqs',
          icon: <FileSpreadsheet className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'Assigned Approvals',
          route: '/app/approvals',
          icon: <CheckSquare className="w-4 h-4" />,
          permission: 'approval.assigned.view',
        },
        {
          label: 'Workflow Exceptions',
          route: '/app/exceptions',
          icon: <AlertTriangle className="w-4 h-4" />,
          permission: 'exception.view',
        },
      ],
    },
    {
      label: 'OPERATIONS',
      items: [
        {
          label: 'Inbound & Receiving',
          route: '/app/inbound/receipts',
          icon: <ArrowDownToLine className="w-4 h-4" />,
          permission: 'grn.view',
        },
        {
          label: 'Logistics & Dispatch',
          route: '/app/logistics/shipments',
          icon: <Truck className="w-4 h-4" />,
          permission: 'shipment.view',
        },
        {
          label: 'Production Planning',
          route: '/app/production',
          icon: <Factory className="w-4 h-4" />,
          permission: 'production_plan.view',
        },
        {
          label: 'Supplier Directory',
          route: '/app/suppliers',
          icon: <Users2 className="w-4 h-4" />,
          permission: 'supplier.view',
        },
        {
          label: 'Returns & RMA',
          route: '/app/returns',
          icon: <RotateCcw className="w-4 h-4" />,
          permission: 'rma.view',
        },
        {
          label: 'Debit Notes',
          route: '/app/debit-notes',
          icon: <FileText className="w-4 h-4" />,
          permission: 'debit_note.view',
        },
      ],
    },
    {
      label: 'INTELLIGENCE',
      items: [
        {
          label: 'Agent Operations',
          route: '/app/agent-operations',
          icon: <Activity className="w-4 h-4" />,
          permission: 'agent_run.view',
        },
        {
          label: 'Agent Flow Demo',
          route: '/app/agent-flow',
          icon: <Workflow className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Audit & Telemetry',
          route: '/app/audit',
          icon: <ShieldCheck className="w-4 h-4" />,
          permission: 'audit.view',
        },
        {
          label: 'Analytics & Reports',
          route: '/app/analytics',
          icon: <BarChart3 className="w-4 h-4" />,
          permission: 'analytics.view',
        },
      ],
    },
    {
      label: 'ADMINISTRATION',
      items: [
        {
          label: 'Platform Administration',
          route: '/app/admin',
          icon: <Settings className="w-4 h-4" />,
          permission: 'platform.settings.manage',
        },
      ],
    },
  ];

  return (
    <div className="h-screen overflow-hidden flex bg-[var(--page-bg)] text-[var(--text-primary)]">
      {/* Left Navigation Sidebar */}
      <aside className="h-full w-64 shrink-0 border-r border-[var(--dr-border)] bg-[var(--brand-purple-soft)] flex flex-col overflow-hidden select-none">
        <nav
          aria-label="Primary Navigation"
          className="flex-1 min-h-0 overflow-y-auto sidebar-scroll py-4 px-2.5 flex flex-col gap-5"
        >
          {navGroups.map((group) => (
            <div key={group.label} className="flex flex-col gap-1">
              <span className="px-3 text-[10px] font-bold text-[var(--brand-purple)]/75 uppercase tracking-wider mb-1">
                {group.label}
              </span>
              {group.items.map((item) => {
                const hasAccess = !item.permission || hasPermission(item.permission);
                const isActive =
                  pathname === item.route ||
                  (item.route !== '/app/dashboard' &&
                    pathname.startsWith(item.route.split('/').slice(0, 3).join('/')));

                return (
                  <button
                    type="button"
                    key={item.route}
                    onClick={() => navigate(item.route)}
                    disabled={!hasAccess}
                    className={`flex items-center justify-between px-3 py-2 rounded-lg text-xs font-medium transition-all text-left ${
                      isActive
                        ? 'bg-[var(--brand-purple)] text-white font-semibold cursor-pointer'
                        : hasAccess
                        ? 'text-[var(--text-primary)] hover:bg-[var(--bx-wash-5)]/70 hover:text-[var(--brand-purple)] cursor-pointer'
                        : 'text-[var(--text-muted)] opacity-50 cursor-not-allowed'
                    }`}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <span className={isActive ? 'text-white' : 'text-[var(--brand-purple)]'}>
                        {item.icon}
                      </span>
                      <span className="truncate">{item.label}</span>
                    </div>

                    {!hasAccess && (
                      <Lock className="w-3 h-3 text-[var(--text-muted)] shrink-0" />
                    )}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>
      </aside>

      {/* Main Content Area */}
      <main className="flex-1 h-full overflow-y-auto p-6 bg-[var(--page-bg)]">
        <div className="max-w-7xl mx-auto flex flex-col gap-5">{children}</div>
      </main>
    </div>
  );
};
