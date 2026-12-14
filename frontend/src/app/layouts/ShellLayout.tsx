import React, { useState, useEffect, Suspense } from 'react';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import { CommandPalette } from '@/components/command/CommandPalette';
import { Drawer } from '@/components/drawer/Drawer';
import { Badge } from '@/components/primitives/Badge';
import { systemApi } from '@/services/api/supplyChainApi';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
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
  Layers,
  Factory,
  Users2,
  BarChart3,
  Settings,
  Lock,
  Search,
  Bell,
  AlertTriangle,
  LogIn,
  LogOut,
  Workflow,
  RotateCcw,
  FileText,
  Mail,
} from 'lucide-react';

// Development persona toolbar is strictly isolated to DEV environments
const DevPersonaToolbar = import.meta.env.DEV
  ? React.lazy(() => import('@/dev/DevPersonaToolbar'))
  : null;

interface ShellLayoutProps {
  children: React.ReactNode;
}

export const ShellLayout: React.FC<ShellLayoutProps> = ({ children }) => {
  const { currentUser, currentPlant, isSimulatedDev, hasPermission, isAuthenticated, login, logout } = useAuth();
  const { pathname, navigate } = useRouter();
  const [collapsed, setCollapsed] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [notifications, setNotifications] = useState<Array<Record<string, string>>>([]);
  const [notifError, setNotifError] = useState<ClassifiedApiError | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCmdOpen((v) => !v);
      } else if (e.key === 'Escape') {
        setCmdOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const openNotifications = async () => {
    setNotifOpen(true);
    setNotifError(null);
    try {
      const list = await systemApi.getNotifications();
      setNotifications(list);
    } catch (err) {
      setNotifications([]);
      setNotifError(classifyApiError(err, 'Unable to load notifications.'));
    }
  };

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
          label: 'Mail & PO Intake',
          route: '/app/intake',
          icon: <Mail className="w-4 h-4" />,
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
    <div className="h-screen overflow-hidden flex flex-col bg-[var(--page-bg)] text-[var(--text-primary)]">
      {/* Dev Persona Simulation Toolbar (Dev mode only, guarded at compile-time) */}
      {isSimulatedDev && DevPersonaToolbar && (
        <Suspense fallback={null}>
          <DevPersonaToolbar />
        </Suspense>
      )}

      {/* Main Top Header */}
      <header className="h-14 shrink-0 border-b border-[var(--border-line)] bg-[var(--surface)] px-5 flex items-center justify-between z-40 shadow-xs">
        <div className="flex items-center gap-4">
          <button
            type="button"
            onClick={() => setCollapsed(!collapsed)}
            className="p-1.5 rounded-lg text-[var(--text-secondary)] hover:bg-[var(--brand-purple-soft)] hover:text-[var(--brand-purple)] transition-colors cursor-pointer"
            title={collapsed ? 'Expand Sidebar' : 'Collapse Sidebar'}
          >
            <Layers className="w-5 h-5 text-[var(--brand-purple)]" />
          </button>
          <button
            type="button"
            className="flex items-center gap-2 cursor-pointer text-left"
            onClick={() => navigate('/app/dashboard')}
          >
            <span className="font-bold text-sm text-[var(--text-primary)] tracking-tight">
              SUPPLY CHAIN
            </span>
            <span className="font-bold text-sm text-[var(--brand-purple)] tracking-tight">
              AGENTIC PLATFORM
            </span>
            {/* <span className="text-[10px] uppercase font-semibold px-1.5 py-0.5 rounded bg-[var(--brand-blue-soft)] text-[var(--brand-blue)] border border-[var(--brand-blue)]/20 ml-1">
              v1.3.2 Baseline
            </span> */}
          </button>
        </div>

        <div className="flex items-center gap-2.5">
          {/* Quick Search / Command Palette Trigger (Ctrl+K / Cmd+K) */}
          <button
            type="button"
            onClick={() => setCmdOpen(true)}
            className="hidden md:flex items-center gap-2 px-3 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] hover:border-[var(--brand-purple)]/40 text-xs text-[var(--text-secondary)] cursor-pointer transition-colors"
            title="Open Command Palette (Ctrl+K)"
          >
            <Search className="w-3.5 h-3.5 text-[var(--brand-purple)]" />
            <span>Quick Jump...</span>
            <kbd className="px-1.5 py-0.5 text-[10px] font-mono bg-[var(--surface)] border border-[var(--border-line)] rounded">
              Ctrl+K
            </kbd>
          </button>

          {/* Notifications Bell */}
          <button
            type="button"
            onClick={openNotifications}
            className="p-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] hover:bg-[var(--brand-purple-soft)] text-[var(--text-secondary)] hover:text-[var(--brand-purple)] cursor-pointer transition-colors"
            title="Platform Notifications"
          >
            <Bell className="w-4 h-4" />
          </button>

          {/* Active Tenant / Plant Indicator */}
          <button
            type="button"
            onClick={() => navigate('/app/workspaces')}
            className="hidden sm:flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-[var(--kg-bg-2)] border border-[var(--border-line)] text-xs text-[var(--text-secondary)] hover:border-[var(--brand-blue)]/40 cursor-pointer"
          >
            <Building2 className="w-3.5 h-3.5 text-[var(--brand-blue)]" />
            <span className="font-medium text-[var(--text-primary)]">
              {currentPlant === 'P01' ? 'Chennai (P01)' : 'Noida (P02)'}
            </span>
            <span className="text-[10px] text-[var(--text-muted)] font-mono">T001</span>
          </button>

          {/* User Profile Badge */}
          <button
            type="button"
            onClick={() => navigate('/app/profile')}
            className="flex items-center gap-2 pl-2 border-l border-[var(--border-line)] cursor-pointer text-left hover:opacity-85"
          >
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
          </button>

          {isAuthenticated ? (
            <button
              type="button"
              onClick={() => logout?.()}
              className="flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-[var(--border-line)] text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--kg-bg-2)] cursor-pointer"
              title="Sign out"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Logout</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={() => login?.(true)}
              className="flex items-center gap-1 px-2.5 py-1.5 rounded-md bg-[var(--brand-purple)] text-white text-xs font-medium hover:opacity-90 cursor-pointer"
              title="Sign in with Auth0"
            >
              <LogIn className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Sign In</span>
            </button>
          )}
        </div>
      </header>

      {/* Main Workspace Layout (Independent Scroll Sidebar + Independent Scroll Content) */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        {/* Light Purple Collapsible Left Navigation with independent scroll */}
        <aside
          className={`h-full shrink-0 border-r border-[var(--dr-border)] bg-[var(--brand-purple-soft)] flex flex-col overflow-hidden transition-all duration-200 select-none ${
            collapsed ? 'w-16' : 'w-64'
          }`}
        >
          <nav
            aria-label="Primary Navigation"
            className="flex-1 min-h-0 overflow-y-auto sidebar-scroll py-4 px-2.5 flex flex-col gap-5"
          >
            {navGroups.map((group) => (
              <div key={group.label} className="flex flex-col gap-1">
                {!collapsed && (
                  <span className="px-3 text-[10px] font-bold text-[var(--brand-purple)]/75 uppercase tracking-wider mb-1">
                    {group.label}
                  </span>
                )}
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
                          ? 'bg-[var(--brand-purple)] text-white font-semibold shadow-xs cursor-pointer'
                          : hasAccess
                          ? 'text-[var(--text-primary)] hover:bg-[var(--bx-wash-5)]/70 hover:text-[var(--brand-purple)] cursor-pointer'
                          : 'text-[var(--text-muted)] opacity-50 cursor-not-allowed'
                      }`}
                      title={collapsed ? item.label : undefined}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <span className={isActive ? 'text-white' : 'text-[var(--brand-purple)]'}>
                          {item.icon}
                        </span>
                        {!collapsed && <span className="truncate">{item.label}</span>}
                      </div>

                      {!collapsed && !hasAccess && (
                        <Lock className="w-3 h-3 text-[var(--text-muted)] shrink-0" />
                      )}
                    </button>
                  );
                })}
              </div>
            ))}
          </nav>

          {/* Sidebar Footer info */}
          {!collapsed && (
            <div className="shrink-0 p-3 border-t border-[var(--dr-border)] bg-[var(--dr-active)] text-[11px] text-[var(--brand-purple)] font-medium flex items-center justify-between">
              <span>Tenant T001</span>
              <span>5 Specialist Agents</span>
            </div>
          )}
        </aside>

        {/* Main Content Area with its own independent scroll */}
        <main className="flex-1 h-full overflow-y-auto p-6 bg-[var(--page-bg)]">
          <div className="max-w-7xl mx-auto flex flex-col gap-6">{children}</div>
        </main>
      </div>

      <CommandPalette isOpen={cmdOpen} onClose={() => setCmdOpen(false)} />

      <Drawer
        isOpen={notifOpen}
        onClose={() => setNotifOpen(false)}
        title="Platform Notifications"
        subtitle={`Recent system & agent events for ${currentUser.name}`}
        width="md"
      >
        <div className="flex flex-col gap-2.5 text-xs">
          {notifError ? (
            <ApiErrorState error={notifError} onRetry={openNotifications} compact />
          ) : notifications.length === 0 ? (
            <div className="p-6 text-center text-[var(--text-muted)]">No notifications recorded.</div>
          ) : (
            notifications.map((n) => (
              <div
                key={n.notification_id}
                className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] flex flex-col gap-1"
              >
                <div className="flex items-center justify-between">
                  <span className="font-bold text-[var(--text-primary)]">
                    {String(n.template || 'event').replace(/_/g, ' ').toUpperCase()}
                  </span>
                  <Badge variant={n.status === 'acknowledged' ? 'green' : 'orange'} size="sm">
                    {n.status}
                  </Badge>
                </div>
                <div className="text-[11px] text-[var(--text-secondary)] font-mono">
                  Ref: {n.reference_type} / {n.reference_id} • Plant {n.plant_id}
                </div>
                <div className="text-[10px] text-[var(--text-muted)]">{n.sent_at}</div>
              </div>
            ))
          )}
        </div>
      </Drawer>
    </div>
  );
};
