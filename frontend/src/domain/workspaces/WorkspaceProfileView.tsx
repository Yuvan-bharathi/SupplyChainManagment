import React, { useEffect, useState } from 'react';
import { Badge } from '@/components/primitives/Badge';
import { systemApi } from '@/services/api/supplyChainApi';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { Building2, Shield, UserCheck } from 'lucide-react';

export const WorkspaceProfileView: React.FC<{ mode: 'workspaces' | 'profile' | 'preferences' }> = ({ mode }) => {
  const { currentUser, currentPlant, setPlant } = useAuth();
  const [plants, setPlants] = useState<Array<Record<string, string>>>([]);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    setLoadError(null);
    systemApi
      .getWorkspaces()
      .then((res) => setPlants(res.plants || []))
      .catch((err) => {
        setPlants([]);
        setLoadError(classifyApiError(err, 'Unable to load workspace plants.'));
      });
  }, [reloadSeq]);

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-xl font-bold text-[var(--text-primary)]">
          {mode === 'workspaces' ? 'Workspaces' : mode === 'preferences' ? 'Preferences' : 'User Profile'}
        </h1>
      </div>

      {mode === 'workspaces' && (
        loadError ? (
          <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />
        ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {plants.map((p) => {
            const allowed = currentUser.allowedPlants.includes(p.plant_id);
            const active = currentPlant === p.plant_id;
            return (
              <div key={p.plant_id} className={`flex flex-col gap-3 py-4 border-b border-[var(--border-line)] ${active ? 'border-l-4 border-l-[var(--brand-purple)] pl-4' : ''}`}>
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2 font-bold text-sm text-[var(--text-primary)]">
                    <Building2 className="w-4 h-4 text-[var(--brand-blue)]" />
                    <span>{p.name || p.plant_id} ({p.plant_id})</span>
                  </div>
                  <Badge variant={active ? 'purple' : allowed ? 'green' : 'neutral'} size="sm">
                    {active ? 'ACTIVE' : allowed ? 'AUTHORIZED' : 'RESTRICTED'}
                  </Badge>
                </div>
                <button
                  type="button"
                  disabled={!allowed || active}
                  onClick={() => setPlant(p.plant_id)}
                  className="self-start px-3 py-1.5 rounded-lg bg-[var(--brand-purple)] text-white text-xs font-semibold disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
                >
                  {active ? 'Current Workspace' : allowed ? `Switch to ${p.plant_id}` : 'Plant Scope Locked'}
                </button>
              </div>
            );
          })}
        </div>
        )
      )}

      {mode !== 'workspaces' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-8 text-xs">
          <div className="flex flex-col gap-3">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
              <UserCheck className="w-4 h-4 text-[var(--brand-purple)]" />
              <h2 className="text-sm font-bold">Authenticated Identity Claims</h2>
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <div>User ID: <strong className="font-mono">{currentUser.id}</strong></div>
              <div>Email: <strong className="font-mono">{currentUser.email}</strong></div>
              <div>Role: <strong>{currentUser.role}</strong></div>
              <div>Department: <strong>{currentUser.department}</strong></div>
              <div>Authorized Plants: <strong>{currentUser.allowedPlants.join(', ')}</strong></div>
            </div>
          </div>

          <div className="flex flex-col gap-3">
            <div className="flex items-center gap-2 border-b border-[var(--border-line)] pb-2.5">
              <Shield className="w-4 h-4 text-[var(--brand-blue)]" />
              <h2 className="text-sm font-bold">Granted Permissions ({currentUser.permissions.length})</h2>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {currentUser.permissions.map((perm) => (
                <Badge key={perm} variant="neutral" size="sm">{perm}</Badge>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
