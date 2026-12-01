import React from 'react';
import { CalendarClock, ArrowLeft, Layers, ExternalLink, Info } from 'lucide-react';
import { useRouter } from '@/core/router/RouterContext';
import type { CanonicalRoute } from '@/core/router/types';

interface DeferredRouteViewProps {
  route: CanonicalRoute | null;
}

export const DeferredRouteView: React.FC<DeferredRouteViewProps> = ({ route }) => {
  const { navigate } = useRouter();

  const getCategoryBadge = () => {
    switch (route?.deferralCategory) {
      case 'PRODUCTION_INTEGRATION_DEFERRED':
        return {
          label: 'Production Integration Deferred (UI / Mock Available)',
          bg: 'bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] border-[var(--brand-purple)]/20',
        };
      case 'ADVANCED_CAPABILITY_DEFERRED':
        return {
          label: 'Advanced Capability Deferred (Foundational Scope Retained)',
          bg: 'bg-[var(--brand-orange-soft)] text-[var(--brand-orange)] border-[var(--brand-orange)]/20',
        };
      case 'EXTERNAL_GOVERNANCE_BOUNDARY':
      default:
        return {
          label: 'External Governance Boundary (Enterprise System Owned)',
          bg: 'bg-[var(--brand-blue-soft)] text-[var(--brand-blue)] border-[var(--brand-blue)]/20',
        };
    }
  };

  const badge = getCategoryBadge();

  return (
    <div className="flex flex-col items-center justify-center min-h-[500px] p-6 text-center">
      <div className="w-16 h-16 rounded-full bg-[var(--brand-blue-soft)] text-[var(--brand-blue)] flex items-center justify-center mb-4 border border-[var(--brand-blue)]/30">
        <CalendarClock className="w-8 h-8" />
      </div>

      <div className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full border text-[11px] font-semibold uppercase tracking-wider mb-2 ${badge.bg}`}>
        {badge.label}
      </div>

      <h1 className="text-xl font-bold text-[var(--text-primary)] mb-2">
        {route?.title || 'Deferred Platform Capability'}
      </h1>
      <p className="text-xs text-[var(--text-secondary)] max-w-lg mb-6 leading-relaxed">
        This canonical route is accounted for in <strong className="text-[var(--text-primary)]">Roles & Routes Specification v1.3</strong>. Its scope classification preserves foundational platform requirements while managing external system boundaries.
      </p>

      {/* Specification Card */}
      <div className="bg-[var(--surface)] border border-[var(--border-line)] rounded-xl p-5 max-w-lg w-full text-left mb-6 shadow-xs space-y-3">
        <div className="flex items-center justify-between pb-2 border-b border-[var(--border-line)] text-xs">
          <span className="text-[var(--text-muted)] font-medium">Canonical Path:</span>
          <span className="font-mono text-[var(--brand-purple)] font-semibold">{route?.path}</span>
        </div>

        <div className="flex items-center justify-between pb-2 border-b border-[var(--border-line)] text-xs">
          <span className="text-[var(--text-muted)] font-medium">Owning Domain:</span>
          <span className="font-semibold text-[var(--text-primary)]">{route?.domain}</span>
        </div>

        <div className="flex items-center justify-between pb-2 border-b border-[var(--border-line)] text-xs">
          <span className="text-[var(--text-muted)] font-medium">Action Tier:</span>
          <span className="font-mono uppercase text-[10px] px-2 py-0.5 rounded bg-[var(--muted-fill)] font-semibold">
            {route?.pageActionTier}
          </span>
        </div>

        <div className="flex items-start justify-between pb-2 border-b border-[var(--border-line)] text-xs">
          <span className="text-[var(--text-muted)] font-medium">Scope Rationale:</span>
          <span className="text-xs text-[var(--text-secondary)] text-right max-w-[280px]">
            {route?.deferralRationale || route?.notes || 'External system boundary or long-term operational integration.'}
          </span>
        </div>

        <div className="pt-1">
          <span className="text-[11px] text-[var(--text-muted)] block mb-1.5 font-medium">
            Permitted Candidate Roles:
          </span>
          <div className="flex flex-wrap gap-1.5">
            {route?.permittedRoles.map((role) => (
              <span
                key={role}
                className="px-2 py-0.5 rounded text-[10px] bg-[var(--kg-bg-2)] text-[var(--text-secondary)] border border-[var(--border-line)]"
              >
                {role}
              </span>
            ))}
          </div>
        </div>
      </div>

      <div className="flex items-center gap-3">
        <button
          onClick={() => navigate('/app/dashboard')}
          className="flex items-center gap-2 px-4 py-2 rounded-lg bg-[var(--surface)] text-[var(--text-primary)] border border-[var(--border-line)] text-xs font-semibold hover:bg-[var(--muted-fill)] transition-colors shadow-xs"
        >
          <ArrowLeft className="w-4 h-4" />
          Back to Command Centre
        </button>
      </div>
    </div>
  );
};
