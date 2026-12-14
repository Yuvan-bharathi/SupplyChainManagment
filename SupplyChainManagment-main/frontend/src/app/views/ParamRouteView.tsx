import React, { useState } from 'react';
import {
  ArrowLeft,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Lock,
  Eye,
  EyeOff,
  Building2,
  ShieldAlert,
} from 'lucide-react';
import { useRouter } from '@/core/router/RouterContext';
import {
  useAuthorization,
  Authorized,
  SecurityAuthorizationError,
} from '@/core/auth/AuthorizationGuard';
import { useAuth } from '@/core/auth/AuthContext';
import { GateCheckBadge } from '@/components/status/StatusBadge';
import type { CanonicalRoute } from '@/core/router/types';

interface ParamRouteViewProps {
  route: CanonicalRoute;
  params: Record<string, string>;
}

export const ParamRouteView: React.FC<ParamRouteViewProps> = ({ route, params }) => {
  const { navigate } = useRouter();
  const { currentUser, currentPlant, tenantId } = useAuth();
  const { isReadOnly, canExecuteAction, assertAction, canViewData } = useAuthorization(route);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const getParentRoute = (): string => {
    if (route.path.startsWith('/app/orders')) return '/app/orders';
    if (route.path.startsWith('/app/inventory')) return '/app/inventory';
    if (route.path.startsWith('/app/procurement')) return '/app/procurement/rfqs';
    if (route.path.startsWith('/app/approvals')) return '/app/approvals';
    if (route.path.startsWith('/app/logistics')) return '/app/logistics/shipments';
    if (route.path.startsWith('/app/inbound')) return '/app/inbound/receipts';
    if (route.path.startsWith('/app/suppliers')) return '/app/suppliers';
    if (route.path.startsWith('/app/agent-operations')) return '/app/agent-operations';
    if (route.path.startsWith('/app/audit')) return '/app/audit';
    return '/app/dashboard';
  };

  const handleExecuteAction = (actionId: string, actionName: string) => {
    setActionError(null);
    setActionFeedback(null);
    try {
      assertAction(actionId);
      setActionFeedback(`Action "${actionName}" executed successfully.`);
    } catch (err) {
      if (err instanceof SecurityAuthorizationError) {
        setActionError(err.message);
      } else {
        setActionError('Unexpected error executing action.');
      }
    }
  };

  return (
    <div className="flex flex-col gap-6">
      {/* Top Header & Navigation */}
      <div className="flex items-center justify-between pb-4 border-b border-[var(--border-line)]">
        <div className="flex items-center gap-3">
          <button
            onClick={() => navigate(getParentRoute())}
            className="p-1.5 rounded-lg border border-[var(--border-line)] hover:bg-[var(--muted-fill)] text-[var(--text-secondary)] transition-colors"
            title="Back to List"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-bold text-[var(--text-primary)]">{route.title}</h1>
              <span
                className={`text-[10px] font-bold px-2 py-0.5 rounded border uppercase tracking-wider ${
                  route.classification === 'R'
                    ? 'bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] border-[var(--brand-purple)]/20'
                    : 'bg-[var(--brand-blue-soft)] text-[var(--brand-blue)] border-[var(--brand-blue)]/20'
                }`}
              >
                Tier {route.classification}
              </span>
              <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-[var(--kg-bg-2)] border border-[var(--border-line)] uppercase text-[var(--text-secondary)]">
                Status: {route.status}
              </span>
            </div>
            <p className="text-xs text-[var(--text-secondary)] mt-0.5">
              Domain: <strong className="text-[var(--text-primary)]">{route.domain}</strong> &bull; Canonical: <code className="font-mono text-[var(--brand-purple)]">{route.path}</code>
            </p>
          </div>
        </div>

        {/* Read-Only or Action Badge */}
        {isReadOnly ? (
          <div className="flex items-center gap-1.5 px-3 py-1 rounded-md bg-[var(--status-neutral-soft)] border border-[var(--status-neutral)]/20 text-xs text-[var(--status-neutral)] font-medium">
            <Eye className="w-3.5 h-3.5" />
            <span>Read-Only Visibility (Viewer Role)</span>
          </div>
        ) : (
          <div className="flex items-center gap-1.5 px-3 py-1 rounded-md bg-[var(--status-success-soft)] border border-[var(--status-success)]/20 text-xs text-[var(--status-success)] font-medium">
            <CheckCircle2 className="w-3.5 h-3.5" />
            <span>Actionable Authority</span>
          </div>
        )}
      </div>

      {/* Extracted Parameters Card */}
      <div className="bg-[var(--surface)] border border-[var(--border-line)] rounded-xl p-4 shadow-xs">
        <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-muted)] block mb-3">
          Resolved Parameter Context
        </span>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-xs">
          {Object.entries(params).map(([key, val]) => (
            <div key={key} className="flex flex-col gap-0.5 bg-[var(--kg-bg-2)] p-2.5 rounded-lg border border-[var(--border-line)]">
              <span className="text-[10px] font-mono uppercase text-[var(--text-muted)] font-semibold">{key}</span>
              <span className="font-mono text-sm font-bold text-[var(--brand-purple)]">{val}</span>
            </div>
          ))}
          <div className="flex flex-col gap-0.5 bg-[var(--kg-bg-2)] p-2.5 rounded-lg border border-[var(--border-line)]">
            <span className="text-[10px] font-mono uppercase text-[var(--text-muted)] font-semibold">Tenant / Plant</span>
            <span className="font-mono text-xs font-semibold text-[var(--text-primary)]">{tenantId} / {currentPlant}</span>
          </div>
          <div className="flex flex-col gap-0.5 bg-[var(--kg-bg-2)] p-2.5 rounded-lg border border-[var(--border-line)]">
            <span className="text-[10px] font-mono uppercase text-[var(--text-muted)] font-semibold">Active Role</span>
            <span className="text-xs font-semibold text-[var(--text-primary)]">{currentUser.role}</span>
          </div>
        </div>
      </div>

      {/* Action / Detail Workspace */}
      <div className="bg-[var(--surface)] border border-[var(--border-line)] rounded-xl p-6 shadow-xs flex flex-col gap-4">
        <div className="flex items-center justify-between pb-3 border-b border-[var(--border-line)]">
          <div>
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Operational Detail & Evidence</h2>
            <p className="text-xs text-[var(--text-secondary)]">{route.notes}</p>
          </div>
          <GateCheckBadge status="PENDING" label="ACTIVE REVIEW" />
        </div>

        {/* Read-Only notice if applicable */}
        {isReadOnly && (
          <div className="p-3 bg-[var(--brand-blue-soft)] border border-[var(--brand-blue)]/20 rounded-lg text-xs text-[var(--brand-blue)] flex items-center gap-2">
            <Lock className="w-4 h-4 shrink-0" />
            <span>
              Your role (<strong className="font-semibold">{currentUser.role}</strong>) holds scoping view rights for this record. Action buttons require elevated authorization.
            </span>
          </div>
        )}

        {/* Data Scope Restrictions (Data-level authorization separate from page visibility) */}
        {route.dataScopes && route.dataScopes.length > 0 && (
          <div className="flex flex-col gap-2 pt-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              Data Authorization Scopes:
            </span>
            {route.dataScopes.map((scope) => {
              const hasDataRights = canViewData(scope.scopeId);
              if (!hasDataRights) {
                return (
                  <div
                    key={scope.scopeId}
                    className="p-3 rounded-lg bg-[var(--status-neutral-soft)] border border-[var(--status-neutral)]/20 text-xs text-[var(--status-neutral)] flex items-start gap-2.5"
                  >
                    <EyeOff className="w-4 h-4 shrink-0 text-[var(--status-neutral)] mt-0.5" />
                    <div>
                      <strong className="font-semibold block text-[var(--text-primary)]">
                        Restricted Data Scope: {scope.name}
                      </strong>
                      <span className="text-[11px] text-[var(--text-secondary)]">
                        {scope.blockedReason ||
                          `Viewing this data segment requires confirmed permission "${scope.requiredPermission}". Data is masked for general viewers.`}
                      </span>
                    </div>
                  </div>
                );
              }
              return (
                <div
                  key={scope.scopeId}
                  className="p-2.5 rounded-lg bg-[var(--status-success-soft)] border border-[var(--status-success)]/20 text-xs text-[var(--status-success)] flex items-center gap-2"
                >
                  <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                  <span>Authorized Data Segment: <strong>{scope.name}</strong></span>
                </div>
              );
            })}
          </div>
        )}

        {/* Action Error / Feedback Alerts */}
        {actionError && (
          <div className="p-3 bg-[var(--status-danger-soft)] border border-[var(--status-danger)]/20 rounded-lg text-xs text-[var(--status-danger)] flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 shrink-0" />
            <span>{actionError}</span>
          </div>
        )}
        {actionFeedback && (
          <div className="p-3 bg-[var(--status-success-soft)] border border-[var(--status-success)]/20 rounded-lg text-xs text-[var(--status-success)] flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{actionFeedback}</span>
          </div>
        )}

        {/* Actions List with granular controls */}
        {route.actions.length > 0 && (
          <div className="flex flex-col gap-3 pt-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              Authorized Actions & Operational Controls:
            </span>
            <div className="flex flex-wrap items-center gap-3">
              {route.actions.map((act) => {
                const canExecute = canExecuteAction(act.id);
                if (act.isBlocked) {
                  return (
                    <div
                      key={act.id}
                      className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[var(--status-danger-soft)] border border-[var(--status-danger)]/20 text-xs text-[var(--status-danger)]"
                      title={act.blockedReason}
                    >
                      <Lock className="w-3.5 h-3.5" />
                      <span className="font-semibold">{act.name}</span>
                      <span className="text-[10px] font-mono uppercase bg-[var(--surface)] px-1.5 py-0.5 rounded border border-[var(--status-danger)]/20">
                        BLOCKED: Unresolved Permission
                      </span>
                    </div>
                  );
                }

                return (
                  <button
                    key={act.id}
                    onClick={() => handleExecuteAction(act.id, act.name)}
                    disabled={!canExecute}
                    className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${
                      canExecute
                        ? act.actionTier === 'approve'
                          ? 'bg-[var(--status-success)] text-white hover:opacity-90'
                          : act.actionTier === 'execute'
                          ? 'bg-[var(--brand-blue)] text-white hover:opacity-90'
                          : 'bg-[var(--brand-purple)] text-white hover:bg-[var(--brand-purple-hover)]'
                        : 'bg-[var(--muted-fill)] text-[var(--text-muted)] border border-[var(--border-line)] cursor-not-allowed'
                    }`}
                  >
                    {!canExecute && <Lock className="w-3 h-3" />}
                    <span>{act.name}</span>
                    <span className="text-[9px] font-mono uppercase opacity-75">
                      ({act.actionTier})
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        <div className="flex items-center justify-end gap-3 pt-4 border-t border-[var(--border-line)]">
          <button
            onClick={() => navigate(getParentRoute())}
            className="px-4 py-2 rounded-lg border border-[var(--border-line)] text-xs font-semibold text-[var(--text-secondary)] hover:bg-[var(--muted-fill)]"
          >
            Close Detail
          </button>
        </div>
      </div>
    </div>
  );
};
