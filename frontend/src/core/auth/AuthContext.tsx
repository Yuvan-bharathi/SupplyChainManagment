import React, { createContext, useContext, useState, useMemo, useEffect } from 'react';
import type { UserIdentity, UserPersona, AuthContextType } from './types';
import { apiClient } from '@/services/api/client';

export type { UserIdentity, UserPersona, AuthContextType };

export const DEFAULT_PRODUCTION_IDENTITY: UserIdentity = {
  id: 'USR-PROD-ACTIVE',
  name: 'Authenticated Enterprise Operator',
  email: 'operator@internal.platform',
  role: 'Supply Chain Operations',
  department: 'Operations',
  allowedPlants: ['P01', 'P02'],
  permissions: [
    'order.view',
    'inventory.view',
    'procurement.view',
    'logistics.view',
    'approval.view',
    'dashboard.view',
    'inbound.view',
    'audit.view',
    'agent.ops.view',
  ],
};

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [currentUser, setCurrentUser] = useState<UserIdentity>(DEFAULT_PRODUCTION_IDENTITY);
  const [currentPlant, setCurrentPlant] = useState<string>('P01');
  const tenantId = 'T001';

  const isSimulatedDev = import.meta.env.DEV;

  // Sync API headers synchronously during render so child effects on mount/persona-switch
  // always send the current plant and dev role headers on the very first request.
  apiClient.setContext({
    tenantId,
    plantId: currentPlant,
    ...(import.meta.env.DEV
      ? {
          devUserId: currentUser.id,
          devRole: currentUser.role,
        }
      : {}),
  });

  useEffect(() => {
    apiClient.setContext({
      tenantId,
      plantId: currentPlant,
      ...(import.meta.env.DEV
        ? {
            devUserId: currentUser.id,
            devRole: currentUser.role,
          }
        : {}),
    });
  }, [tenantId, currentPlant, currentUser]);

  const setPlant = (plantId: string) => {
    setCurrentPlant(plantId);
  };

  const setSimulatedUser = (user: UserIdentity) => {
    if (import.meta.env.DEV) {
      setCurrentUser(user);
    } else {
      console.warn('Unauthorized attempt: Persona simulation is restricted to development environments.');
    }
  };

  const hasPermission = useMemo(() => {
    return (perm: string) => {
      if (currentUser.permissions.includes('system.all')) return true;
      return currentUser.permissions.includes(perm);
    };
  }, [currentUser]);

  return (
    <AuthContext.Provider
      value={{
        currentUser,
        currentPlant,
        tenantId,
        setPlant,
        setSimulatedUser,
        hasPermission,
        isSimulatedDev,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = (): AuthContextType => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
