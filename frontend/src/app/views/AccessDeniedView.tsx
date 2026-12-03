import React from 'react';
import { ShieldAlert, ArrowLeft, Lock, Building2 } from 'lucide-react';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import type { CanonicalRoute } from '@/core/router/types';

interface AccessDeniedViewProps {
  route: CanonicalRoute | null;
  missingPermissions?: string[];
}

export const AccessDeniedView: React.FC<AccessDeniedViewProps> = ({
  route,
  missingPermissions = [],
}) => {
  const { currentPlant, tenantId } = useAuth();
  const { navigate } = useRouter();

  return (
    <div className="flex flex-col items-center justify-center min-h-[500px] p-6 text-center">
      <div className="w-16 h-16 rounded-full bg-[var(--status-danger-soft)] text-[var(--status-danger)] flex items-center justify-center mb-4 border border-[var(--status-danger)]/30">
        <ShieldAlert className="w-8 h-8" />
      </div>

      <h1 className="text-xl font-bold text-[var(--text-primary)] mb-4">
        403 — Access Restricted
      </h1>

      <div className="border-y border-[var(--border-line)] py-4 max-w-lg w-full text-left mb-6 space-y-3">
        <div className="flex items-center justify-between pb-2 border-b border-[var(--border-line)] text-xs">
          <span className="text-[var(--text-muted)] font-medium">Target Canonical Path:</span>
          <span className="font-mono text-[var(--brand-purple)] font-semibold">{route?.path || 'Unknown Route'}</span>
        </div>

        <div className="flex items-center justify-between pb-2 border-b border-[var(--border-line)] text-xs">
          <span className="text-[var(--text-muted)] font-medium">Owning Domain:</span>
          <span className="font-semibold text-[var(--text-primary)]">{route?.domain || 'Platform Core'}</span>
        </div>

        <div className="flex items-center justify-between pb-2 border-b border-[var(--border-line)] text-xs">
          <span className="text-[var(--text-muted)] font-medium">Tenant / Plant Context:</span>
          <span className="font-mono text-xs text-[var(--text-secondary)] flex items-center gap-1">
            <Building2 className="w-3.5 h-3.5 text-[var(--brand-blue)]" />
            {tenantId} / {currentPlant}
          </span>
        </div>

        {missingPermissions.length > 0 && (
          <div className="pt-1">
            <span className="text-[11px] text-[var(--text-muted)] block mb-1.5 font-medium flex items-center gap-1">
              <Lock className="w-3 h-3 text-[var(--status-danger)]" />
              Missing Confirmed Permissions:
            </span>
            <div className="flex flex-wrap gap-1.5">
              {missingPermissions.map((perm) => (
                <span
                  key={perm}
                  className="px-2 py-0.5 rounded text-[10px] font-mono bg-[var(--status-danger-soft)] text-[var(--status-danger)] border border-[var(--status-danger)]/20 font-semibold"
                >
                  {perm}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="flex items-center gap-3">
        <button
          onClick={() => navigate('/app/dashboard')}
          className="flex items-center gap-2 px-4 py-2 rounded-lg bg-[var(--brand-purple)] text-white text-xs font-semibold hover:bg-[var(--brand-purple-hover)] transition-colors shadow-xs"
        >
          <ArrowLeft className="w-4 h-4" />
          Return to Command Centre
        </button>
      </div>
    </div>
  );
};
