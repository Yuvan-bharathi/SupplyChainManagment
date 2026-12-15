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

const DEV_SESSION_KEY = 'm360_dev_user';

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const initialDevUser = useMemo<UserIdentity | null>(() => {
    if (!import.meta.env.DEV) return null;
    try {
      const raw = sessionStorage.getItem(DEV_SESSION_KEY);
      return raw ? (JSON.parse(raw) as UserIdentity) : null;
    } catch {
      return null;
    }
  }, []);

  const [currentUser, setCurrentUser] = useState<UserIdentity>(initialDevUser ?? DEFAULT_PRODUCTION_IDENTITY);
  const [currentPlant, setCurrentPlant] = useState<string>(initialDevUser?.allowedPlants?.[0] ?? 'P01');
  const [tenantId, setTenantId] = useState<string>('T001');
  const [authMode, setAuthMode] = useState<'auth0' | 'dev'>(import.meta.env.DEV ? 'dev' : 'auth0');
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(Boolean(initialDevUser));
  const [authLoading, setAuthLoading] = useState<boolean>(true);

  const isSimulatedDev = import.meta.env.DEV && authMode !== 'auth0';

  useEffect(() => {
    let active = true;
    const bootstrapAuth = async () => {
      try {
        const res = await fetch('/auth/me', { credentials: 'include' });
        if (!res.ok) return;
        const data = await res.json();
        if (!active || !data?.configured) return;

        if (data.authenticated && data.user) {
          const scm = data.scmUser;
          const nextUser: UserIdentity = {
            id: scm?.provisioned ? scm.userId : String(data.user.sub || 'USR-AUTH0'),
            name: String(data.user.name || data.user.email || 'Authenticated User'),
            email: String(data.user.email || ''),
            role: scm?.provisioned ? String(scm.role) : 'Unprovisioned',
            department: 'Enterprise Operations',
            allowedPlants: Array.isArray(scm?.allowedPlants) && scm.allowedPlants.length > 0 ? scm.allowedPlants : ['P01'],
            permissions: Array.isArray(scm?.permissions) ? scm.permissions : [],
          };
          setCurrentUser(nextUser);
          if (scm?.tenantId) setTenantId(String(scm.tenantId));
          if (nextUser.allowedPlants.length > 0) setCurrentPlant(nextUser.allowedPlants[0]);
          setAuthMode('auth0');
          setIsAuthenticated(true);
        } else if (!import.meta.env.DEV) {
          setAuthMode('auth0');
          setIsAuthenticated(false);
        }
      } catch {
        // Fallback to dev mode when /auth/me is unreachable in isolated unit tests
      } finally {
        if (active) setAuthLoading(false);
      }
    };
    void bootstrapAuth();
    return () => {
      active = false;
    };
  }, []);

  // Sync API headers synchronously during render so child effects on mount/persona-switch
  // always send the current plant and dev role headers on the very first request.
  apiClient.setContext({
    tenantId,
    plantId: currentPlant,
    ...(isSimulatedDev
      ? {
          devUserId: currentUser.id,
          devRole: currentUser.role,
        }
      : {
          devUserId: undefined,
          devRole: undefined,
        }),
  });

  useEffect(() => {
    apiClient.setContext({
      tenantId,
      plantId: currentPlant,
      ...(isSimulatedDev
        ? {
            devUserId: currentUser.id,
            devRole: currentUser.role,
          }
        : {
            devUserId: undefined,
            devRole: undefined,
          }),
    });
  }, [tenantId, currentPlant, currentUser, isSimulatedDev]);

  const setPlant = (plantId: string) => {
    setCurrentPlant(plantId);
  };

  const setSimulatedUser = (user: UserIdentity) => {
    if (import.meta.env.DEV) {
      try {
        sessionStorage.setItem(DEV_SESSION_KEY, JSON.stringify(user));
      } catch {
        // ignore storage errors
      }
      setAuthMode('dev');
      setCurrentUser(user);
      setIsAuthenticated(true);
    } else {
      console.warn('Unauthorized attempt: Persona simulation is restricted to development environments.');
    }
  };

  const login = (forceAccountSelect = false) => {
    window.location.assign(forceAccountSelect ? '/auth/login?prompt=login' : '/auth/login');
  };

  const logout = () => {
    if (authMode === 'auth0') {
      const returnTo = encodeURIComponent(window.location.origin);
      window.location.assign(`/auth/logout?return_to=${returnTo}`);
      return;
    }
    try {
      sessionStorage.removeItem(DEV_SESSION_KEY);
    } catch {
      // ignore storage errors
    }
    setIsAuthenticated(false);
    setCurrentUser(DEFAULT_PRODUCTION_IDENTITY);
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
        isAuthenticated,
        authLoading,
        authMode,
        login,
        logout,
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
