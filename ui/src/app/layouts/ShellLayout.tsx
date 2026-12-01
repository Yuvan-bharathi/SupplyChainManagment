import React, { useState, Suspense } from 'react';
import { useAuth } from '@/core/auth/AuthContext';
import { useTheme } from '@/core/theme/ThemeContext';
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
  Building2,
  Sun,
  Moon,
  Layers,
  Factory,
  Users2,
  BarChart3,
  Settings,
  Lock,
} from 'lucide-react';

// Development persona toolbar is strictly isolated to DEV environments
const DevPersonaToolbar = import.meta.env.DEV
  ? React.lazy(() => import('@/dev/DevPersonaToolbar'))
  : null;

interface ShellLayoutProps {
  children: React.ReactNode;
}

export const ShellLayout: React.FC<ShellLayoutProps> = ({ children }) => {
  const { currentUser, currentPlant, isSimulatedDev, hasPermission } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const { pathname, navigate } = useRouter();
  const [collapsed, setCollapsed] = useState(false);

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
    <div className="min-h-screen flex flex-col bg-[var(--page-bg)] text-[var(--text-primary)]">
      {/* Dev Persona Simulation Toolbar (Dev mode only, guarded at compile-time) */}
      {isSimulatedDev && DevPersonaToolbar && (
        <Suspense fallback={null}>
          <DevPersonaToolbar />
        </Suspense>
      )}

      {/* Main Top Header */}
      <header className="h-14 border-b border-[var(--border-line)] bg-[var(--surface)] px-5 flex items-center justify-between sticky top-0 z-40 shadow-xs">
        <div className="flex items-center gap-4">
          <button
            onClick={() => setCollapsed(!collapsed)}
            className="p-1.5 rounded-lg text-[var(--text-secondary)] hover:bg-[var(--muted-fill)] hover:text-[var(--text-primary)] transition-colors"
          >
            <Layers className="w-5 h-5 text-[var(--brand-purple)]" />
          </button>
          <div className="flex items-center gap-2 cursor-pointer" onClick={() => navigate('/app/dashboard')}>
            <span className="font-bold text-sm text-[var(--text-primary)] tracking-tight">
              SUPPLY CHAIN
            </span>
            <span className="font-bold text-sm text-[var(--brand-purple)] tracking-tight">
              AGENTIC PLATFORM
            </span>
            <span className="text-[10px] uppercase font-semibold px-1.5 py-0.5 rounded bg-[var(--brand-blue-soft)] text-[var(--brand-blue)] border border-[var(--brand-blue)]/20 ml-1">
              v1.3.2 Baseline
            </span>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {/* Active Tenant / Plant Indicator */}
          <div className="hidden sm:flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-[var(--kg-bg-2)] border border-[var(--border-line)] text-xs text-[var(--text-secondary)]">
            <Building2 className="w-3.5 h-3.5 text-[var(--brand-blue)]" />
            <span className="font-medium text-[var(--text-primary)]">
              {currentPlant === 'P01' ? 'Chennai (P01)' : 'Noida (P02)'}
            </span>
            <span className="text-[10px] text-[var(--text-muted)] font-mono">T001</span>
          </div>

          {/* Theme Toggle Button */}
          <button
            onClick={toggleTheme}
            className="p-2 rounded-lg text-[var(--text-secondary)] hover:bg-[var(--muted-fill)] hover:text-[var(--text-primary)] transition-colors border border-[var(--border-line)]"
            title={`Switch to ${theme === 'light' ? 'Dark' : 'Light'} Mode`}
          >
            {theme === 'light' ? <Moon className="w-4 h-4" /> : <Sun className="w-4 h-4 text-[var(--brand-orange)]" />}
          </button>

          {/* User Profile Badge */}
          <div className="flex items-center gap-2 pl-2 border-l border-[var(--border-line)]">
            <div className="w-8 h-8 rounded-full bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] font-bold text-xs flex items-center justify-center border border-[var(--brand-purple)]/30">
              {currentUser.name
                .split(' ')
                .map((n) => n[0])
                .join('')
                .slice(0, 2)}
            </div>
            <div className="hidden md:flex flex-col text-left">
              <span className="text-xs font-semibold text-[var(--text-primary)] leading-tight">
                {currentUser.name}
              </span>
              <span className="text-[10px] text-[var(--text-secondary)] leading-tight">
                {currentUser.role}
              </span>
            </div>
          </div>
        </div>
      </header>

      {/* Main Workspace Layout (Sidebar + Content) */}
      <div className="flex-1 flex overflow-hidden">
        {/* Collapsible Left Navigation */}
        <aside
          className={`border-r border-[var(--border-line)] bg-[var(--surface)] flex flex-col transition-all duration-200 select-none ${
            collapsed ? 'w-16' : 'w-64'
          }`}
        >
          <div className="flex-1 overflow-y-auto py-4 px-2.5 flex flex-col gap-6">
            {navGroups.map((group) => (
              <div key={group.label} className="flex flex-col gap-1">
                {!collapsed && (
                  <span className="px-3 text-[10px] font-bold text-[var(--text-muted)] uppercase tracking-wider mb-1">
                    {group.label}
                  </span>
                )}
                {group.items.map((item) => {
                  const hasAccess = !item.permission || hasPermission(item.permission);
                  const isActive =
                    pathname === item.route ||
                    (item.route !== '/app/dashboard' && pathname.startsWith(item.route.split('/').slice(0, 3).join('/')));

                  return (
                    <button
                      key={item.route}
                      onClick={() => navigate(item.route)}
                      disabled={!hasAccess}
                      className={`flex items-center justify-between px-3 py-2 rounded-lg text-xs font-medium transition-all text-left ${
                        isActive
                          ? 'bg-[var(--brand-purple)] text-white font-semibold shadow-xs'
                          : hasAccess
                          ? 'text-[var(--text-secondary)] hover:bg-[var(--muted-fill)] hover:text-[var(--text-primary)]'
                          : 'text-[var(--text-muted)] opacity-50 cursor-not-allowed'
                      }`}
                      title={collapsed ? item.label : undefined}
                    >
                      <div className="flex items-center gap-3">
                        <span className={isActive ? 'text-white' : 'text-[var(--text-muted)]'}>
                          {item.icon}
                        </span>
                        {!collapsed && <span>{item.label}</span>}
                      </div>

                      {!collapsed && !hasAccess && (
                        <Lock className="w-3 h-3 text-[var(--text-muted)] shrink-0" />
                      )}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>

          {/* Sidebar Footer info */}
          {!collapsed && (
            <div className="p-3 border-t border-[var(--border-line)] bg-[var(--kg-bg-2)] text-[11px] text-[var(--text-muted)] flex items-center justify-between">
              <span>Tenant T001</span>
              <span>5 Specialist Agents</span>
            </div>
          )}
        </aside>

        {/* Main Content Area */}
        <main className="flex-1 overflow-y-auto p-6 bg-[var(--page-bg)]">
          <div className="max-w-7xl mx-auto flex flex-col gap-6">{children}</div>
        </main>
      </div>
    </div>
  );
};
