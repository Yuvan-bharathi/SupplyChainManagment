import React from 'react';
import { Compass, ArrowLeft } from 'lucide-react';
import { useRouter } from '@/core/router/RouterContext';

export const NotFoundView: React.FC = () => {
  const { pathname, navigate } = useRouter();

  return (
    <div className="flex flex-col items-center justify-center min-h-[500px] p-6 text-center">
      <div className="w-16 h-16 rounded-full bg-[var(--brand-orange-soft)] text-[var(--brand-orange)] flex items-center justify-center mb-4 border border-[var(--brand-orange)]/30">
        <Compass className="w-8 h-8" />
      </div>

      <h1 className="text-xl font-bold text-[var(--text-primary)] mb-2">
        404 — Canonical Route Not Found
      </h1>
      <p className="text-xs text-[var(--text-secondary)] max-w-md mb-6 leading-relaxed">
        The requested URL path <code className="font-mono text-[var(--brand-purple)] font-semibold">{pathname}</code> does not match any route in the <strong className="text-[var(--text-primary)]">Roles & Routes Specification v1.3</strong> canonical registry.
      </p>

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
