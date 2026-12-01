import React, { useEffect } from 'react';
import { useAuth } from '@/core/auth/AuthContext';
import { DEV_PLATFORM_PERSONAS } from './personas';
import { UserCheck, Building2 } from 'lucide-react';

export const DevPersonaToolbar: React.FC = () => {
  const { currentUser, currentPlant, setPlant, setSimulatedUser } = useAuth();

  // In development, default to first persona (Sarah Chen - Lead) if active is default production placeholder
  useEffect(() => {
    if (currentUser.id === 'USR-PROD-ACTIVE') {
      setSimulatedUser(DEV_PLATFORM_PERSONAS[0]);
    }
  }, [currentUser.id, setSimulatedUser]);

  const handlePersonaChange = (personaId: string) => {
    const found = DEV_PLATFORM_PERSONAS.find((p) => p.id === personaId);
    if (found) {
      setSimulatedUser(found);
    }
  };

  return (
    <div className="bg-[var(--brand-purple-soft)] border-b border-[var(--brand-purple)]/20 px-4 py-1.5 flex items-center justify-between text-xs text-[var(--brand-purple)]">
      <div className="flex items-center gap-2">
        <span className="font-bold tracking-wider uppercase text-[10px] bg-[var(--brand-purple)] text-white px-2 py-0.5 rounded">
          DEV PERSONA SIMULATOR
        </span>
        <span className="text-[11px] text-[var(--text-secondary)]">
          Simulate any of the 16 platform personas (Isolated dev module)
        </span>
      </div>

      <div className="flex items-center gap-3">
        <div className="flex items-center gap-1.5">
          <UserCheck className="w-3.5 h-3.5" />
          <select
            value={currentUser.id}
            onChange={(e) => handlePersonaChange(e.target.value)}
            className="bg-[var(--surface)] text-[var(--text-primary)] border border-[var(--brand-purple)]/30 rounded px-2 py-0.5 text-xs font-medium focus:outline-none"
          >
            {DEV_PLATFORM_PERSONAS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({p.role})
              </option>
            ))}
          </select>
        </div>

        <div className="flex items-center gap-1.5 border-l border-[var(--brand-purple)]/30 pl-3">
          <Building2 className="w-3.5 h-3.5" />
          <select
            value={currentPlant}
            onChange={(e) => setPlant(e.target.value)}
            className="bg-[var(--surface)] text-[var(--text-primary)] border border-[var(--brand-purple)]/30 rounded px-2 py-0.5 text-xs font-medium focus:outline-none"
          >
            <option value="P01">Plant P01 — Chennai</option>
            <option value="P02">Plant P02 — Noida</option>
          </select>
        </div>
      </div>
    </div>
  );
};

export default DevPersonaToolbar;
