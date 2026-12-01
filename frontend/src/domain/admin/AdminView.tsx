import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { adminApi } from '@/services/api/supplyChainApi';
import { Settings, Shield, Users, Building2 } from 'lucide-react';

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

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await adminApi.getOverview();
        if (active && res) setData(res);
      } catch {
        // Offline no-op
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Platform Administration Console</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Tenant isolation boundaries, DoA policy thresholds and enterprise user directory
          </p>
        </div>
        <Badge variant="purple" dot>
          <Settings className="w-3 h-3" /> Platform Governance
        </Badge>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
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

        <Card depth={2} className="flex flex-col gap-3">
          <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
            <Shield className="w-4 h-4 text-[var(--brand-blue)]" />
            <h2 className="text-sm font-bold text-[var(--text-primary)]">Active DoA Policy Rules ({data.policies.length})</h2>
          </div>
          <div className="max-h-64 overflow-y-auto flex flex-col gap-2">
            {data.policies.map((pol) => (
              <div key={pol.rule_id} className="p-2.5 rounded-lg bg-[var(--kg-bg-2)] border border-[var(--border-line)] text-xs flex items-center justify-between">
                <div>
                  <span className="font-bold text-[var(--text-primary)]">{pol.action}</span>
                  <span className="text-[var(--text-muted)] ml-2">Role: {pol.approver_role}</span>
                </div>
                <span className="font-mono font-semibold text-[var(--brand-purple)]">
                  Limit: ₹{(Number(pol.limit_amount || 0) / 100000).toFixed(1)}L
                </span>
              </div>
            ))}
          </div>
        </Card>
      </div>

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
    </div>
  );
};
