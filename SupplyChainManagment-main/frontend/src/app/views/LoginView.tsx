import React, { useState } from 'react';
import {
  Layers,
  LogIn,
  ShieldCheck,
  UserCheck,
  Building2,
  Search,
  Mail,
  Lock,
} from 'lucide-react';
import { useAuth } from '@/core/auth/AuthContext';
import type { UserIdentity } from '@/core/auth/types';
import { DEV_PLATFORM_PERSONAS } from '@/dev/personas';
import { Card } from '@/components/primitives/Card';
import { Button } from '@/components/primitives/Button';

export const LoginView: React.FC = () => {
  const { login, setSimulatedUser } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const isDev = import.meta.env.DEV;

  const allowedPersonaIds = new Set(['USR-02', 'USR-03', 'USR-05', 'USR-06', 'USR-07', 'USR-11']);

  const filteredPersonas = isDev
    ? DEV_PLATFORM_PERSONAS.filter((p) => {
        if (!allowedPersonaIds.has(p.id)) return false;
        const q = filter.trim().toLowerCase();
        if (!q) return true;
        return (
          p.name.toLowerCase().includes(q) ||
          p.role.toLowerCase().includes(q) ||
          p.email.toLowerCase().includes(q) ||
          p.id.toLowerCase().includes(q)
        );
      })
    : [];

  const handleFormSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (!isDev) {
      login?.(true);
      return;
    }

    const normalizedEmail = email.trim().toLowerCase();
    if (!normalizedEmail || !password.trim()) {
      setFormError('Please enter both email and password.');
      return;
    }

    const matched = DEV_PLATFORM_PERSONAS.find(
      (p) => p.email.toLowerCase() === normalizedEmail
    );
    if (!matched) {
      setFormError(
        'No dev account matches that email. Pick an account from the directory on the right.'
      );
      return;
    }

    setSimulatedUser(matched);
  };

  const handleQuickDevLogin = (persona: UserIdentity) => {
    setEmail(persona.email);
    setPassword('dev-password');
    setFormError(null);
    setSimulatedUser(persona);
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)] flex items-center justify-center p-6">
      <div
        className={`w-full ${
          isDev ? 'max-w-5xl grid grid-cols-1 lg:grid-cols-12 gap-6 items-stretch' : 'max-w-md'
        }`}
      >
        {/* Left: Email & Password Sign-In Form */}
        <Card
          className={`${
            isDev ? 'lg:col-span-5' : ''
          } p-7 flex flex-col justify-between gap-6 border border-[var(--border-line)] shadow-sm`}
        >
          <div className="flex flex-col gap-5">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-xl bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] flex items-center justify-center border border-[var(--brand-purple)]/20 shrink-0">
                <Layers className="w-5 h-5" />
              </div>
              <div>
                <h1 className="text-lg font-bold text-[var(--text-primary)] leading-tight">
                  Supply Chain Platform
                </h1>
                <p className="text-[11px] text-[var(--text-secondary)]">
                  Sign in to continue to your workspace
                </p>
              </div>
            </div>

            <form onSubmit={handleFormSubmit} className="flex flex-col gap-4">
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="login-email"
                  className="text-xs font-semibold text-[var(--text-secondary)]"
                >
                  Email Address
                </label>
                <div className="relative">
                  <Mail className="w-4 h-4 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    id="login-email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="name@platform.internal"
                    autoComplete="email"
                    className="w-full pl-9 pr-3 py-2 text-xs rounded-lg border border-[var(--border-line)] bg-[var(--surface)] text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-[var(--brand-purple)]"
                  />
                </div>
              </div>

              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="login-password"
                  className="text-xs font-semibold text-[var(--text-secondary)]"
                >
                  Password
                </label>
                <div className="relative">
                  <Lock className="w-4 h-4 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    id="login-password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Enter password"
                    autoComplete="current-password"
                    className="w-full pl-9 pr-3 py-2 text-xs rounded-lg border border-[var(--border-line)] bg-[var(--surface)] text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-[var(--brand-purple)]"
                  />
                </div>
              </div>

              {formError && (
                <div className="text-xs text-[var(--status-danger)] bg-[var(--status-danger-soft)] border border-[var(--status-danger)]/20 rounded-lg px-3 py-2">
                  {formError}
                </div>
              )}

              <Button
                type="submit"
                variant="primary"
                size="md"
                icon={<LogIn className="w-4 h-4" />}
                className="w-full justify-center"
              >
                Sign In
              </Button>
            </form>
          </div>

          <div className="pt-4 border-t border-[var(--border-line)] flex flex-col gap-2.5">
            <button
              type="button"
              onClick={() => login?.(true)}
              className="w-full py-2 px-3 rounded-lg border border-[var(--border-line)] text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--kg-bg-2)] transition-colors cursor-pointer"
            >
              Sign in with Enterprise SSO (Auth0)
            </button>
            <div className="flex items-center justify-center gap-1.5 text-[11px] text-[var(--text-muted)]">
              <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
              <span>Protected by OIDC + PostgreSQL RBAC</span>
            </div>
          </div>
        </Card>

        {/* Right (DEV only): User Roles & Emails Directory for Easy Login */}
        {isDev && (
          <Card className="lg:col-span-7 p-6 flex flex-col gap-4 border border-[var(--border-line)]">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-line)] pb-3">
              <div>
                <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
                  <UserCheck className="w-4 h-4 text-[var(--brand-purple)]" />
                  Dev Accounts — Roles &amp; Emails
                </h2>
                <p className="text-[11px] text-[var(--text-secondary)] mt-0.5">
                  Click any user role below to auto-fill credentials and sign in immediately.
                </p>
              </div>
              <div className="relative w-full sm:w-56">
                <Search className="w-3.5 h-3.5 text-[var(--text-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                  placeholder="Filter role or email..."
                  className="w-full pl-8 pr-3 py-1.5 text-xs rounded-lg border border-[var(--border-line)] bg-[var(--surface)] text-[var(--text-primary)] focus:outline-none focus:ring-1 focus:ring-[var(--brand-purple)]"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 max-h-[380px] overflow-y-auto pr-1">
              {filteredPersonas.map((persona) => (
                <button
                  key={persona.id}
                  type="button"
                  onClick={() => handleQuickDevLogin(persona)}
                  className="text-left p-3 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] hover:border-[var(--brand-purple)] hover:bg-[var(--brand-purple-soft)]/30 transition-all cursor-pointer flex flex-col gap-1"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-[var(--brand-purple)] truncate">
                      {persona.role}
                    </span>
                    <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-[var(--kg-bg-2)] text-[var(--text-secondary)] border border-[var(--border-line)] shrink-0">
                      {persona.id}
                    </span>
                  </div>
                  <div className="text-xs font-medium text-[var(--text-primary)] truncate">
                    {persona.name}
                  </div>
                  <div className="text-[11px] font-mono text-[var(--text-muted)] truncate">
                    {persona.email}
                  </div>
                  <div className="flex items-center gap-1 text-[10px] text-[var(--text-secondary)] mt-0.5">
                    <Building2 className="w-3 h-3 text-[var(--brand-blue)]" />
                    <span>Plants: {persona.allowedPlants.join(', ')}</span>
                  </div>
                </button>
              ))}
            </div>
          </Card>
        )}
      </div>
    </div>
  );
};
