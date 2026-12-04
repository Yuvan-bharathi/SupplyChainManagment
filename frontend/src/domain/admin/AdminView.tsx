import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { adminApi } from '@/services/api/supplyChainApi';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { Settings, Shield, Users, Building2, CheckCircle2, UserPlus } from 'lucide-react';

export type AdminSection = 'tenants' | 'users' | 'roles' | 'policies';

export const AdminView: React.FC<{ section?: AdminSection }> = ({ section }) => {
  const { currentPlant } = useAuth();
  const show = (name: AdminSection) => !section || section === name;
  const [data, setData] = useState<{
    roles?: Array<{ role: string; permissions: string[] }>;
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
    try {
      await adminApi.inviteUser({ name: invName, email: invEmail, role: invRole, plantId: currentPlant });
      setMsg(`Invited user ${invName} as ${invRole}.`);
      setInvName('');
      setInvEmail('');
      setShowInvite(false);
      await loadData();
    } catch (err: unknown) {
      setMsg(formatMutationError(err, 'Unable to invite user.'));
    }
  };

  const handleTogglePolicy = async (ruleId: string, currentlyActive: boolean) => {
    setMsg(null);
    try {
      await adminApi.updatePolicy(ruleId, { active: !currentlyActive });
      setMsg(`Policy ${ruleId} updated to ${!currentlyActive ? 'ACTIVE' : 'DISABLED'}.`);
      await loadData();
    } catch (err: unknown) {
      setMsg(formatMutationError(err, 'Unable to update policy.'));
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Platform Administration Console</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Tenant isolation boundaries, DoA policy thresholds and enterprise user directory
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="purple" dot>
            <Settings className="w-3 h-3" /> Platform Governance
          </Badge>
          <Button variant="primary" size="sm" icon={<UserPlus className="w-3.5 h-3.5" />} onClick={() => setShowInvite((v) => !v)}>
            Invite User
          </Button>
        </div>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={loadData} />}

      {msg && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {showInvite && (
        <Card className="flex flex-col gap-3 border-2 border-[var(--brand-purple)]/30">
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
                <option value="Order Manager">Order Manager</option>
                <option value="Inventory Manager">Inventory Manager</option>
                <option value="Buyer / Procurement User">Buyer / Procurement User</option>
                <option value="Logistics Lead">Logistics Lead</option>
                <option value="Auditor">Auditor</option>
              </select>
            </div>
            <div className="flex gap-2">
              <Button type="submit" variant="primary" size="sm">Create Grant</Button>
              <Button type="button" variant="outline" size="sm" onClick={() => setShowInvite(false)}>Cancel</Button>
            </div>
          </form>
        </Card>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {show('tenants') && (
        <Card depth={1} className="flex flex-col gap-3">
          <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
            <Building2 className="w-4 h-4 text-[var(--brand-purple)]" />
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Tenants & Plants ({data.plants.length})</h2>
          </div>
          {data.tenants.map((t) => (
            <div key={t.tenant_id} className="p-3 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)] text-xs flex items-center justify-between">
              <div>
                <div className="font-bold text-[var(--text-primary)]">{t.name} ({t.tenant_id})</div>
                <div className="text-[11px] text-[var(--text-muted)]">Isolation: {t.isolation_mode}</div>
              </div>
              <Badge variant="green" size="sm">{t.status}</Badge>
            </div>
          ))}
          <div className="grid grid-cols-2 gap-2">
            {data.plants.map((p) => (
              <div key={p.plant_id} className="p-2.5 rounded-lg border border-[var(--border-line)] text-xs">
                <div className="font-bold text-[var(--brand-purple)]">{p.name} ({p.plant_id})</div>
                <div className="text-[11px] text-[var(--text-muted)] font-mono">GSTIN: {p.gstin}</div>
              </div>
            ))}
          </div>
        </Card>
        )}

        {show('policies') && (
        <Card depth={2} className="flex flex-col gap-3">
          <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
            <Shield className="w-4 h-4 text-[var(--brand-blue)]" />
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Active DoA Policy Rules ({data.policies.length})</h2>
          </div>
          <div className="max-h-64 overflow-y-auto flex flex-col gap-2">
            {data.policies.map((pol) => {
              const isAct = String(pol.active).toLowerCase() === 'true';
              return (
                <div key={pol.rule_id} className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)] text-xs flex items-center justify-between gap-2">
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
        </Card>
        )}
      </div>

      {show('roles') && (
        <Card className="flex flex-col gap-3">
          <h2 className="text-sm font-bold text-[var(--text-primary)] border-b border-[var(--border-line)] pb-2.5">
            Roles and permissions ({data.roles?.length ?? 0})
          </h2>
          {(data.roles ?? []).map((r) => (
            <details key={r.role} className="text-xs border-b border-[var(--border-line)] pb-1.5">
              <summary className="cursor-pointer font-semibold">
                {r.role} ({r.permissions.length} permissions, {data.users.filter((u) => u.role === r.role).length} users with this role name)
              </summary>
              <p className="mt-1 font-mono text-[11px] text-[var(--text-secondary)] break-words">{r.permissions.join(', ')}</p>
            </details>
          ))}
        </Card>
      )}

      {show('users') && (
      <Card className="flex flex-col gap-3">
        <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
          <Users className="w-4 h-4 text-[var(--brand-purple)]" />
          <h2 className="text-sm font-bold text-[var(--text-primary)]">Platform User Directory ({data.users.length})</h2>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {data.users.map((u) => (
            <div key={u.user_id} className="p-3 rounded-lg border border-[var(--border-line)] bg-[var(--kg-bg-2)] text-xs flex flex-col gap-0.5">
              <div className="flex items-center justify-between">
                <span className="font-bold text-[var(--text-primary)]">{u.name}</span>
                <Badge variant="purple" size="sm">{u.role}</Badge>
              </div>
              <span className="text-[11px] text-[var(--text-muted)]">{u.email}</span>
              <span className="text-[10px] font-mono text-[var(--text-secondary)]">{u.user_id}</span>
            </div>
          ))}
        </div>
      </Card>
      )}
    </div>
  );
};
