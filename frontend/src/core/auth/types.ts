import type { ActionType, RouteActionDefinition, DataScopeRequirement } from '@/core/router/types';

export interface UserIdentity {
  id: string;
  name: string;
  email: string;
  role: string;
  department: string;
  allowedPlants: string[];
  permissions: string[];
}

export type UserPersona = UserIdentity;

export interface AuthContextType {
  currentUser: UserIdentity;
  currentPlant: string;
  tenantId: string;
  setPlant: (plantId: string) => void;
  setSimulatedUser: (user: UserIdentity) => void;
  hasPermission: (permission: string) => boolean;
  isSimulatedDev: boolean;
  isAuthenticated?: boolean;
  authLoading?: boolean;
  authMode?: 'auth0' | 'dev';
  login?: (forceAccountSelect?: boolean) => void;
  logout?: () => void;
}

export interface AuthorizationState {
  isAuthorized: boolean;
  isReadOnly: boolean;
  missingPermissions: string[];
  canAction: (actionTier: ActionType) => boolean;
  canExecuteAction: (actionId: string) => boolean;
  assertAction: (actionId: string) => void;
  canViewData: (scopeId: string) => boolean;
  assertDataScope: (scopeId: string) => void;
  getAction: (actionId: string) => RouteActionDefinition | undefined;
  getDataScope: (scopeId: string) => DataScopeRequirement | undefined;
  hasPermission: (permission: string) => boolean;
}
