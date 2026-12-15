import React, { useEffect, useMemo, useState } from 'react';
import { Search, ArrowRight, Building2, Shield, X } from 'lucide-react';
import { CANONICAL_ROUTES } from '@/core/router/registry';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';

interface CommandPaletteProps {
  isOpen: boolean;
  onClose: () => void;
}

export const CommandPalette: React.FC<CommandPaletteProps> = ({ isOpen, onClose }) => {
  const { currentUser, currentPlant, setPlant } = useAuth();
  const { navigate } = useRouter();
  const [query, setQuery] = useState('');

  useEffect(() => {
    if (!isOpen) setQuery('');
  }, [isOpen]);

  const userPerms = useMemo(() => currentUser.permissions || [], [currentUser.permissions]);
  const isSuper = userPerms.includes('system.all');

  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    const accessibleRoutes = CANONICAL_ROUTES.filter((r) => {
      if (!r.path.startsWith('/app/') || r.classification === 'D') return false;
      if (r.path.includes(':')) return false;
      if (!isSuper && r.pageRequiredPermission && !userPerms.includes(r.pageRequiredPermission)) {
        return false;
      }
      if (!q) return true;
      return (
        r.title.toLowerCase().includes(q) ||
        r.path.toLowerCase().includes(q) ||
        r.domain.toLowerCase().includes(q)
      );
    });
    return accessibleRoutes.slice(0, 12);
  }, [query, isSuper, userPerms]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center pt-20 px-4">
      <div className="fixed inset-0 bg-[#1f2f59]/35 backdrop-blur-xs" onClick={onClose} />
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Global Command Palette"
        className="relative z-10 w-full max-w-xl rounded-xl bg-[var(--surface)] border border-[var(--border-line)] shadow-2xl overflow-hidden flex flex-col"
      >
        <div className="flex items-center gap-2.5 px-4 py-3 border-b border-[var(--border-line)]">
          <Search className="w-4 h-4 text-[var(--brand-purple)] shrink-0" />
          <input
            type="text"
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to workspace, orders, inventory, procurement, approvals, analytics..."
            className="flex-1 text-xs bg-transparent text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-[var(--muted-fill)] text-[var(--text-muted)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="px-3 py-2 border-b border-[var(--border-line)] bg-[var(--kg-bg-2)] flex items-center justify-between text-[11px]">
          <div className="flex items-center gap-2 text-[var(--text-secondary)]">
            <Building2 className="w-3.5 h-3.5 text-[var(--brand-blue)]" />
            <span>Quick Switch Plant:</span>
            {(['P01', 'P02'] as const).map((p) => (
              <button
                key={p}
                type="button"
                disabled={!currentUser.allowedPlants.includes(p)}
                onClick={() => {
                  setPlant(p);
                  onClose();
                }}
                className={`px-2 py-0.5 rounded font-semibold transition-colors cursor-pointer ${
                  currentPlant === p
                    ? 'bg-[var(--brand-purple)] text-white'
                    : 'bg-[var(--surface)] border border-[var(--border-line)] text-[var(--text-primary)] disabled:opacity-40 disabled:cursor-not-allowed'
                }`}
              >
                {p === 'P01' ? 'Chennai (P01)' : 'Noida (P02)'}
              </button>
            ))}
          </div>
          <span className="text-[10px] font-mono text-[var(--text-muted)]">ESC to close</span>
        </div>

        <div className="max-h-80 overflow-y-auto divide-y divide-[var(--border-line)]">
          {items.length === 0 ? (
            <div className="p-6 text-center text-xs text-[var(--text-muted)]">
              No authorized pages match "{query}".
            </div>
          ) : (
            items.map((r) => (
              <button
                key={r.path}
                type="button"
                onClick={() => {
                  navigate(r.path);
                  onClose();
                }}
                className="w-full px-4 py-2.5 flex items-center justify-between text-left hover:bg-[var(--brand-purple-soft)]/50 transition-colors cursor-pointer"
              >
                <div className="flex flex-col">
                  <span className="text-xs font-semibold text-[var(--text-primary)]">{r.title}</span>
                  <span className="text-[10px] font-mono text-[var(--text-muted)]">
                    {r.domain} • {r.path}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-[var(--kg-bg-2)] text-[var(--text-secondary)] flex items-center gap-1">
                    <Shield className="w-2.5 h-2.5" /> {r.classification}
                  </span>
                  <ArrowRight className="w-3.5 h-3.5 text-[var(--brand-purple)]" />
                </div>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
