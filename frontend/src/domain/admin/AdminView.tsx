import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { adminApi } from '@/services/api/supplyChainApi';
import { classifyApiError, formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { Shield, Users, Building2, CheckCircle2, UserPlus } from 'lucide-react';

const ROLES = [
  'Supply Chain Manager',
  'Order Manager',
  'Inventory Manager',
  'Buyer / Procurement User',
  'Logistics Lead',
  'Logistics Manager',
  'Production Planner',
  'Quality User',
  'Finance Approver / User',
  'Auditor',
  'Platform Administrator',
];

export const AdminView: React.FC = () => {
  const [data, setData] = useState<{
    tenants: Array<Record<string, string>>;
    plants: Array<Record<string, string>>;
    users: Array<Record<string, string>>;
    policies: Array<Record<string, string>>;
  }>({
    tenants: [],
    plants: [],
    users: [],
    policies: [],
  });
  const [showInvite, setShowInvite] = useState(false);
  const [invName, setInvName] = useState('');
  const [invEmail, setInvEmail] = useState('');
  const [invRole, setInvRole] = useState('Order Manager');
  const [msg, setMsg] = useState<string | null>(null);
  const [errMsg, setErrMsg] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);

  const loadData = async () => {
    setLoadError(null);
    try {
      const res = await adminApi.getOverview();
      if (res) setData(res);
    } catch (err) {
      setLoadError(classifyApiError(err, 'Unable to load administration overview.'));
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setMsg(null);
    setErrMsg(null);
    try {
      await adminApi.inviteUser({ name: invName, email: invEmail, role: invRole, plantId: 'P01' });
      setMsg(`Invited user ${invName} as ${invRole}.`);
      setInvName('');
      setInvEmail('');
      setShowInvite(false);
      await loadData();
    } catch (err: unknown) {
      setErrMsg(formatMutationError(err, 'Unable to invite user.'));
    }
  };

  const handleAssignRole = async (userId: string, role: string) => {
    setMsg(null);
    setErrMsg(null);
    try {
      await adminApi.assignRole({ userId, role });
      setMsg(`Updated ${userId} role to ${role}.`);
      await loadData();
    } catch (err: unknown) {
      setErrMsg(formatMutationError(err, 'Unable to update user role.'));
    }
  };

  const handleTogglePolicy = async (ruleId: string, currentlyActive: boolean) => {
    setMsg(null);
    setErrMsg(null);
    try {
      await adminApi.updatePolicy(ruleId, { active: !currentlyActive });
      setMsg(`Policy ${ruleId} updated to ${!currentlyActive ? 'ACTIVE' : 'DISABLED'}.`);
      await loadData();
    } catch (err: unknown) {
      setErrMsg(formatMutationError(err, 'Unable to update policy.'));
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Platform Administration</h1>
        <Button
          variant={showInvite ? 'outline' : 'primary'}
          size="sm"
          icon={<UserPlus className="w-3.5 h-3.5" />}
          onClick={() => setShowInvite((v) => !v)}
        >
          {showInvite ? 'Cancel Invite' : 'Invite User'}
        </Button>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={loadData} />}

      {msg && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {errMsg && (
        <div className="py-2 px-3 bg-rose-50 border-l-4 border-rose-600 text-xs text-rose-800">
          {errMsg}
        </div>
      )}

      {showInvite && (
        <div className="flex flex-col gap-3 border-b border-[var(--border-line)] pb-4">
          <h2 className="text-sm font-bold">Invite Platform User</h2>
          <form onSubmit={handleInvite} className="grid grid-cols-1 sm:grid-cols-4 gap-3 text-xs items-end">
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Full Name</label>
              <input required value={invName} onChange={(e) => setInvName(e.target.value)} placeholder="e.g. Priya Nair" className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Work Email</label>
              <input required type="email" value={invEmail} onChange={(e) => setInvEmail(e.target.value)} placeholder="priya@gwc.internal" className="mt-1 w-full px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]" />
            </div>
            <div>
              <label className="font-semibold text-[var(--text-secondary)]">Assigned Role</label>
              <select value={invRole} onChange={(e) => setInvRole(e.target.value)} className="mt-1 w-full px-2.5 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]">
                {ROLES.map((r) => (
                  <option key={r} value={r}>{r}</option>
                ))}
              </select>
            </div>
            <div>
              <Button type="submit" variant="primary" size="sm">Create Grant</Button>
            </div>
          </form>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
            <Building2 className="w-4 h-4 text-[var(--brand-purple)]" />
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Tenants &amp; Plants ({data.plants.length})</h2>
          </div>
          {data.tenants.map((t) => (
            <div key={t.tenant_id} className="py-2 border-b border-[var(--border-line)] text-xs flex items-center justify-between">
              <div>
                <div className="font-bold text-[var(--text-primary)]">{t.name} ({t.tenant_id})</div>
                <div className="text-[11px] text-[var(--text-muted)]">{t.isolation_mode}</div>
              </div>
              <Badge variant="green" size="sm">{t.status}</Badge>
            </div>
          ))}
          <div className="divide-y divide-[var(--border-line)]">
            {data.plants.map((p) => (
              <div key={p.plant_id} className="py-2 text-xs flex items-center justify-between">
                <span className="font-bold text-[var(--brand-purple)]">{p.name} ({p.plant_id})</span>
                <span className="text-[11px] text-[var(--text-muted)] font-mono">GSTIN: {p.gstin}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
            <Shield className="w-4 h-4 text-[var(--brand-blue)]" />
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Active DoA Policy Rules ({data.policies.length})</h2>
          </div>
          <div className="max-h-64 overflow-y-auto divide-y divide-[var(--border-line)]">
            {data.policies.map((pol) => {
              const isAct = String(pol.active).toLowerCase() === 'true';
              return (
                <div key={pol.rule_id} className="py-2 text-xs flex items-center justify-between gap-2">
                  <div>
                    <span className="font-bold text-[var(--text-primary)]">{pol.action}</span>
                    <span className="text-[var(--text-muted)] ml-2">Role: {pol.approver_role}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-semibold text-[var(--brand-purple)]">
                      Limit: ₹{(Number(pol.limit_amount || 0) / 100000).toFixed(1)}L
                    </span>
                    <button
                      type="button"
                      onClick={() => handleTogglePolicy(pol.rule_id, isAct)}
                      className={`px-2 py-0.5 rounded text-[10px] font-bold cursor-pointer ${
                        isAct ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-200 text-slate-600'
                      }`}
                    >
                      {isAct ? 'ACTIVE' : 'PAUSED'}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      <div className="flex flex-col gap-3">
        <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2">
          <Users className="w-4 h-4 text-[var(--brand-purple)]" />
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Platform User Directory ({data.users.length})</h2>
        </div>
        <div className="divide-y divide-[var(--border-line)] border-b border-[var(--border-line)]">
          {data.users.map((u) => (
            <div key={u.user_id} className="py-2 text-xs flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-3">
                <span className="font-mono text-[11px] text-[var(--text-muted)]">{u.user_id}</span>
                <span className="font-bold text-[var(--text-primary)]">{u.name}</span>
                <span className="text-[11px] text-[var(--text-muted)]">{u.email}</span>
              </div>
              <select
                value={u.role}
                onChange={(e) => handleAssignRole(u.user_id, e.target.value)}
                className="px-2 py-1 rounded border border-[var(--border-line)] bg-[var(--surface)] text-xs font-semibold text-[var(--brand-purple)]"
              >
                {ROLES.map((r) => (
                  <option key={r} value={r}>{r}</option>
                ))}
              </select>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
