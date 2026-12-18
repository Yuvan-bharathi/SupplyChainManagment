import React, { useCallback, useState, useEffect } from 'react';
import {
  useAuth } from '@/core/auth/AuthContext';
import {
  useRouter } from '@/core/router/RouterContext';
import {
  CommandPalette } from '@/components/command/CommandPalette';
import {
  Drawer } from '@/components/drawer/Drawer';
import {
  Badge } from '@/components/primitives/Badge';
import {
  systemApi } from '@/services/api/supplyChainApi';
import { apiClient } from '@/services/api/client';
import {
  classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import {
  ApiErrorState } from '@/components/feedback/ApiErrorState';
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
  Bot,
  ClipboardList,
  Gauge,
  Inbox,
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
  Mail,
  RotateCcw,
  FileText,
} from 'lucide-react';

interface ShellLayoutProps {
  children: React.ReactNode;
}

export const ShellLayout: React.FC<ShellLayoutProps> = ({ children }) => {
  const { currentUser, currentPlant, hasPermission, isAuthenticated, login, logout } = useAuth();
  const { pathname, navigate } = useRouter();
  const [collapsed, setCollapsed] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [notifications, setNotifications] = useState<Array<Record<string, string>>>([]);
  const [deptAlerts, setDeptAlerts] = useState<Array<any>>([]);
  const [alertBusyId, setAlertBusyId] = useState<string | null>(null);
  const [alertBanner, setAlertBanner] = useState<string | null>(null);
  const [notifError, setNotifError] = useState<ClassifiedApiError | null>(null);
  const [seenAlertKeys, setSeenAlertKeys] = useState<Set<string>>(() => {
    try {
      const raw = window.localStorage.getItem(`m360_seen_alerts_${currentUser.id}`);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? new Set(parsed.map(String)) : new Set();
    } catch {
      return new Set();
    }
  });

  const getAlertSeenKey = useCallback((a: any) => `${a.alertId || a.id}:${a.status || ''}`, []);

  const markAlertsSeen = useCallback(
    (alertsToMark: Array<any>) => {
      if (alertsToMark.length === 0) return;
      setSeenAlertKeys((prev) => {
        const next = new Set(prev);
        let changed = false;
        for (const a of alertsToMark) {
          const key = getAlertSeenKey(a);
          if (!next.has(key)) {
            next.add(key);
            changed = true;
          }
        }
        if (!changed) return prev;
        try {
          window.localStorage.setItem(
            `m360_seen_alerts_${currentUser.id}`,
            JSON.stringify(Array.from(next)),
          );
        } catch {
          // Ignore storage errors
        }
        return next;
      });
    },
    [currentUser.id, getAlertSeenKey],
  );

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(`m360_seen_alerts_${currentUser.id}`);
      const parsed = raw ? JSON.parse(raw) : [];
      setSeenAlertKeys(Array.isArray(parsed) ? new Set(parsed.map(String)) : new Set());
    } catch {
      setSeenAlertKeys(new Set());
    }
  }, [currentUser.id]);

  const loadDeptAlerts = useCallback(async () => {
    try {
      const res = await apiClient.get<{ items?: any[] }>(
        `/sales/department-alerts?userId=${encodeURIComponent(currentUser.id)}&role=${encodeURIComponent(currentUser.role)}`,
      );
      setDeptAlerts(res.items ?? []);
    } catch {
      // Ignore transient poll errors
    }
  }, [currentUser.id, currentUser.role]);

  useEffect(() => {
    void loadDeptAlerts();
    const timer = setInterval(() => { if (!document.hidden) void loadDeptAlerts(); }, 30000);
    return () => clearInterval(timer);
  }, [loadDeptAlerts]);

  const actionableAlerts = currentUser.role === 'Order Manager'
    ? deptAlerts.filter((a) => a.notificationType === 'PLANT_HEAD_APPROVED' || a.status === 'Approved')
    : deptAlerts.filter((a) => a.status === 'Pending');

  const pendingDeptCount = actionableAlerts.filter((a) => !seenAlertKeys.has(getAlertSeenKey(a))).length;

  useEffect(() => {
    if (notifOpen && actionableAlerts.length > 0) {
      markAlertsSeen(actionableAlerts);
    }
  }, [notifOpen, actionableAlerts, markAlertsSeen]);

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
    setAlertBanner(null);
    markAlertsSeen(actionableAlerts);
    void loadDeptAlerts();
    try {
      const list = await systemApi.getNotifications();
      setNotifications(list);
    } catch (err) {
      setNotifications([]);
      setNotifError(classifyApiError(err, 'Unable to load notifications.'));
    }
  };

  const handleDeptDecision = async (alertId: string, decision: 'approved' | 'rejected') => {
    setAlertBusyId(alertId);
    try {
      const res = await apiClient.post<{
        ok: boolean;
        allDepartmentsApproved?: boolean;
        forwardedToPlantHead?: boolean;
      }>(`/sales/department-alerts/${encodeURIComponent(alertId)}/decision`, {
        decision,
        decidedBy: `${currentUser.name} (${currentUser.role})`,
      });
      await loadDeptAlerts();
      if (res.forwardedToPlantHead) {
        setAlertBanner('All 4 departments approved! Forwarded to Plant Head for final review.');
      } else {
        setAlertBanner(`Department ${decision === 'approved' ? 'approved' : 'rejected'} alert ${alertId}.`);
      }
    } catch (err) {
      setAlertBanner(err instanceof Error ? err.message : 'Failed to submit decision.');
    } finally {
      setAlertBusyId(null);
    }
  };

  const navGroups = [
    {
      title: 'STORE / WAREHOUSE',
      label: 'STORE / WAREHOUSE',
      items: [
        { label: 'Warehouse Command Center', route: '/app/warehouse', icon: <LayoutDashboard className="w-4 h-4" />, permission: 'inventory.view' },
        { label: 'Material Receiving & GRN', route: '/app/warehouse/receiving', icon: <ArrowDownToLine className="w-4 h-4" />, permission: 'inventory.view' },
        { label: 'Inventory & Stock Mgmt', route: '/app/warehouse/inventory', icon: <Boxes className="w-4 h-4" />, permission: 'inventory.view' },
        { label: 'Material Issue & Requests', route: '/app/warehouse/material-issue', icon: <CheckSquare className="w-4 h-4" />, permission: 'inventory.view' },
        { label: 'Locations & Transfers', route: '/app/warehouse/transfers', icon: <Truck className="w-4 h-4" />, permission: 'inventory.view' },
        { label: 'Stock Audit & Reconciliation', route: '/app/warehouse/audit', icon: <FileSpreadsheet className="w-4 h-4" />, permission: 'inventory.view' },
        { label: 'Finished Goods & Dispatch', route: '/app/warehouse/finished-goods', icon: <Factory className="w-4 h-4" />, permission: 'inventory.view' },
        { label: 'Inventory Exceptions', route: '/app/warehouse/exceptions', icon: <AlertTriangle className="w-4 h-4" />, permission: 'inventory.view' },
        { label: 'Warehouse Analytics', route: '/app/warehouse/analytics', icon: <BarChart3 className="w-4 h-4" />, permission: 'inventory.view' },
      ],
    },
    {
      title: 'PRODUCTION PLANNING (PPC)',
      label: 'PRODUCTION PLANNING (PPC)',
      items: [
        { label: 'PPC Dashboard', route: '/app/production/dashboard', icon: <LayoutDashboard className="w-4 h-4" />, permission: 'production_plan.view' },
        { label: 'Production Requirements', route: '/app/production/requirements', icon: <Inbox className="w-4 h-4" />, permission: 'production_plan.view' },
        { label: 'Planning Workspace', route: '/app/production/planning', icon: <Bot className="w-4 h-4" />, permission: 'production_plan.view' },
        { label: 'Production Schedule', route: '/app/production/schedule', icon: <FileText className="w-4 h-4" />, permission: 'production_plan.view' },
        { label: 'Capacity Management', route: '/app/production/capacity', icon: <Gauge className="w-4 h-4" />, permission: 'capacity.view' },
        { label: 'Material Readiness', route: '/app/production/material-readiness', icon: <Boxes className="w-4 h-4" />, permission: 'production_readiness.view' },
        { label: 'Production Orders', route: '/app/production/orders', icon: <ClipboardList className="w-4 h-4" />, permission: 'production_plan.view' },
        { label: 'Production Monitoring', route: '/app/production/monitoring', icon: <Activity className="w-4 h-4" />, permission: 'production_plan.view' },
        { label: 'Exceptions & Rescheduling', route: '/app/production/exceptions', icon: <AlertTriangle className="w-4 h-4" />, permission: 'production_plan.view' },
        { label: 'Reports & Analytics', route: '/app/production/reports', icon: <BarChart3 className="w-4 h-4" />, permission: 'production_plan.view' },
        { label: 'Notifications', route: '/app/production/notifications', icon: <Bell className="w-4 h-4" />, permission: 'production_plan.view' },
      ],
    },
    {
      title: 'LOGISTICS MANAGER',
      label: 'LOGISTICS MANAGER',
      items: [
        {
          label: 'Logistics Command Center',
          route: '/app/logistics',
          icon: <LayoutDashboard className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Dispatch Planning',
          route: '/app/logistics/dispatch-planning',
          icon: <CheckSquare className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Transportation Mgmt',
          route: '/app/logistics/transportation',
          icon: <Truck className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Shipment Tracking',
          route: '/app/logistics/tracking',
          icon: <Truck className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Shipping Documentation',
          route: '/app/logistics/documentation',
          icon: <FileText className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Delivery Risk & Exceptions',
          route: '/app/logistics/risk-exceptions',
          icon: <AlertTriangle className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Logistics Analytics',
          route: '/app/logistics/analytics',
          icon: <BarChart3 className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
      ],
    },
    {
      title: 'PROCUREMENT',
      label: 'PROCUREMENT',
      items: [
        {
          label: 'Procurement Dashboard',
          route: '/app/procurement',
          icon: <LayoutDashboard className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'Purchase Requisitions',
          route: '/app/procurement/requisitions',
          icon: <FileText className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'RFQ & Sourcing',
          route: '/app/procurement/rfqs',
          icon: <FileSpreadsheet className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'Purchase Orders',
          route: '/app/procurement/purchase-orders',
          icon: <ShoppingCart className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'Delivery & Expediting',
          route: '/app/procurement/delivery-expediting',
          icon: <Truck className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'Goods Receipt & Invoice',
          route: '/app/procurement/goods-receipt',
          icon: <CheckSquare className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'Contracts & Agreements',
          route: '/app/procurement/contracts',
          icon: <FileText className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'Analytics & Spend',
          route: '/app/procurement/analytics',
          icon: <BarChart3 className="w-4 h-4" />,
          permission: 'rfq.view',
        },
        {
          label: 'Suppliers',
          route: '/app/suppliers',
          icon: <Users2 className="w-4 h-4" />,
          permission: 'rfq.view',
        },
      ],
    },
    {
      title: 'PLANT HEAD',
      items: [
        {
          label: 'Plant Head Dashboard',
          route: '/app/plant-head/dashboard',
          icon: <LayoutDashboard className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Supplier Overview',
          route: '/app/plant-head/suppliers',
          icon: <Users2 className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Logistics Overview',
          route: '/app/plant-head/logistics',
          icon: <Truck className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Inventory Overview',
          route: '/app/plant-head/inventory',
          icon: <Boxes className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Warehouse Overview',
          route: '/app/plant-head/warehouse',
          icon: <Factory className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Mail Watcher Admin',
          route: '/app/plant-head/mail-watcher',
          icon: <Inbox className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
      ],
    },
    {
      title: 'CUSTOMER / SALES',
      items: [
        {
          label: 'Sales Dashboard',
          route: '/app/sales/dashboard',
          icon: <LayoutDashboard className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Customers',
          route: '/app/sales/customers',
          icon: <Users2 className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Incoming PO Inbox',
          route: '/app/sales/po-inbox',
          icon: <Mail className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Create New Order',
          route: '/app/sales/orders/new',
          icon: <ShoppingCart className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Order Book',
          route: '/app/sales/orders',
          icon: <FileSpreadsheet className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Order Validation',
          route: '/app/sales/validation',
          icon: <CheckSquare className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Feasibility Workspace',
          route: '/app/sales/feasibility',
          icon: <Activity className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
        {
          label: 'Customer Communication',
          route: '/app/sales/communications',
          icon: <Mail className="w-4 h-4" />,
          permission: 'platform.dashboard.view',
        },
      ],
    },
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
          label: 'Order',
          route: '/app/live-orders',
          icon: <Mail className="w-4 h-4" />,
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
    <div className="h-screen overflow-hidden flex flex-col bg-[var(--page-bg)] text-[var(--text-primary)]">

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
            className="relative p-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] hover:bg-[var(--brand-purple-soft)] text-[var(--text-secondary)] hover:text-[var(--brand-purple)] cursor-pointer transition-colors"
            title="Platform Notifications"
          >
            <Bell className="w-4 h-4" />
            {pendingDeptCount > 0 && (
              <span className="absolute -top-1 -right-1 min-w-[16px] h-4 px-1 rounded-full bg-rose-600 text-white text-[10px] font-bold flex items-center justify-center">
                {pendingDeptCount}
              </span>
            )}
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
            {(currentUser.role === 'Order Manager'
            ? navGroups.filter((g) => g.title === 'CUSTOMER / SALES')
            : currentUser.role === 'Order Commitment Approver'
              ? navGroups.filter((g) => g.title === 'PLANT HEAD')
              : currentUser.role === 'Buyer / Procurement User'
                ? navGroups.filter((g) => g.title === 'PROCUREMENT')
                : currentUser.role === 'Logistics Manager'
                  ? navGroups.filter((g) => g.title === 'LOGISTICS MANAGER')
                  : currentUser.role === 'Warehouse / Receiving User'
                    ? navGroups.filter((g) => g.title === 'STORE / WAREHOUSE')
                    : currentUser.role === 'Production Planner / Viewer'
                      ? navGroups.filter((g) => g.title === 'PRODUCTION PLANNING (PPC)')
                  : navGroups.filter(
                      (g) =>
                        g.title !== 'CUSTOMER / SALES' &&
                        g.title !== 'PLANT HEAD' &&
                        g.title !== 'PROCUREMENT' &&
                        g.title !== 'LOGISTICS MANAGER' &&
                        g.title !== 'STORE / WAREHOUSE' &&
                        g.title !== 'PRODUCTION PLANNING (PPC)'
                    )
          ).map((group) => (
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
                    (item.route === '/app/sales/orders' &&
                      pathname.startsWith('/app/sales/orders/') &&
                      pathname !== '/app/sales/orders/new');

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
        <div className="flex flex-col gap-3 text-xs">
          {alertBanner && (
            <div className="p-2.5 rounded-lg border border-emerald-300 bg-emerald-50 text-emerald-900">
              {alertBanner}
            </div>
          )}

          {deptAlerts.length > 0 && (
            <div className="space-y-2">
              <div className="font-semibold text-[var(--text-primary)] uppercase tracking-wider text-[10px]">
                {currentUser.role === 'Order Manager' ? `Approved Updates (${deptAlerts.length})` : `Department Action Alerts (${pendingDeptCount} pending)`}
              </div>
              {deptAlerts.map((a) => (
                <div
                  key={a.alertId}
                  className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] flex flex-col gap-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-[var(--text-primary)]">{a.department}</span>
                    <Badge
                      variant={a.status === 'Approved' ? 'green' : a.status === 'Rejected' ? 'red' : 'orange'}
                      size="sm"
                    >
                      {a.status}
                    </Badge>
                  </div>
                  <div className="font-medium text-[var(--text-primary)]">{a.title}</div>
                  <div className="text-[11px] text-[var(--text-secondary)]">{a.summary}</div>
                  <div className="text-[10px] text-[var(--text-muted)]">
                    Customer: {a.customer} • Qty: {a.quantity} • Proposed: {a.proposedDate}
                  </div>
                  {a.status === 'Pending' && a.department === 'Plant Head' && (
                    <div className="pt-1">
                      <button
                        type="button"
                        onClick={() => {
                          setNotifOpen(false);
                          navigate('/app/plant-head/approvals');
                        }}
                        className="px-2.5 py-1 rounded bg-purple-600 text-white text-[11px] font-medium hover:bg-purple-700"
                      >
                        Open Plant Head Approval Queue
                      </button>
                    </div>
                  )}
                  {a.status === 'Pending' && a.department !== 'Plant Head' && currentUser.role !== 'Order Manager' && (
                    <div className="flex items-center gap-2 pt-1">
                      <button
                        type="button"
                        disabled={alertBusyId === a.alertId}
                        onClick={() => void handleDeptDecision(a.alertId, 'approved')}
                        className="px-2.5 py-1 rounded bg-emerald-600 text-white text-[11px] font-medium hover:bg-emerald-700 disabled:opacity-50"
                      >
                        {alertBusyId === a.alertId ? 'Saving...' : 'Approve'}
                      </button>
                      <button
                        type="button"
                        disabled={alertBusyId === a.alertId}
                        onClick={() => void handleDeptDecision(a.alertId, 'rejected')}
                        className="px-2.5 py-1 rounded border border-rose-300 text-rose-700 text-[11px] font-medium hover:bg-rose-50 disabled:opacity-50"
                      >
                        Reject
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {notifError ? (
            <ApiErrorState error={notifError} onRetry={openNotifications} compact />
          ) : notifications.length === 0 && deptAlerts.length === 0 ? (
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
