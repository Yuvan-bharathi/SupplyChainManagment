import React, { useMemo } from 'react';
import { useAuth } from '@/core/auth/AuthContext';
import { useRouter } from '@/core/router/RouterContext';
import type { CanonicalRoute, ActionType, RouteActionDefinition, DataScopeRequirement } from '@/core/router/types';
import type { AuthorizationState } from './types';

export type { AuthorizationState };

export class SecurityAuthorizationError extends Error {
  constructor(message: string, public targetId?: string, public requiredPermission?: string) {
    super(message);
    this.name = 'SecurityAuthorizationError';
  }
}

export function useAuthorization(routeOverride?: CanonicalRoute | null): AuthorizationState {
  const { currentUser } = useAuth();
  const { matchedRoute } = useRouter();

  const activeRoute = routeOverride !== undefined ? routeOverride : matchedRoute;

  return useMemo<AuthorizationState>(() => {
    const userPerms = currentUser?.permissions || [];
    const isSuperUser = userPerms.includes('system.all');

    const hasPermission = (perm: string): boolean => {
      if (!perm) return true;
      if (isSuperUser) return true;
      return userPerms.includes(perm);
    };

    // 1. Page-level view authorization check
    const pagePerm = activeRoute?.pageRequiredPermission;
    const isAuthorized = !pagePerm || hasPermission(pagePerm);
    const missingPermissions = !isAuthorized && pagePerm ? [pagePerm] : [];

    // 2. Action definitions on this canonical route
    const actions = activeRoute?.actions || [];
    const dataScopes = activeRoute?.dataScopes || [];

    const getAction = (actionId: string): RouteActionDefinition | undefined => {
      return actions.find((a) => a.id === actionId);
    };

    const getDataScope = (scopeId: string): DataScopeRequirement | undefined => {
      return dataScopes.find((s) => s.scopeId === scopeId);
    };

    // Data-level authorization checking (separates data visibility from page navigation)
    const canViewData = (scopeId: string): boolean => {
      const scope = getDataScope(scopeId);
      if (!scope) return true; // Unscoped data is viewable if page is authorized
      if (scope.isBlocked) return false;
      if (isSuperUser) return true;
      return hasPermission(scope.requiredPermission);
    };

    const assertDataScope = (scopeId: string): void => {
      const scope = getDataScope(scopeId);
      if (!scope) return;
      if (scope.isBlocked) {
        throw new SecurityAuthorizationError(
          `Data access blocked: ${scope.blockedReason || 'Data scope is blocked pending external approval.'}`,
          scopeId,
          scope.requiredPermission
        );
      }
      if (!isSuperUser && !hasPermission(scope.requiredPermission)) {
        throw new SecurityAuthorizationError(
          `Data security violation: User "${currentUser.name}" lacks mandatory permission "${scope.requiredPermission}" to view restricted data "${scope.name}".`,
          scopeId,
          scope.requiredPermission
        );
      }
    };

    const canExecuteAction = (actionId: string): boolean => {
      const act = getAction(actionId);
      if (!act) return false;
      // If action is blocked by external unapproved permission contract, reject execution immediately
      if (act.isBlocked) return false;
      if (isSuperUser) return true;
      return hasPermission(act.requiredPermission);
    };

    // Programmatic enforcement guard: throws if unauthorized handler invocation is attempted
    const assertAction = (actionId: string): void => {
      const act = getAction(actionId);
      if (!act) {
        throw new SecurityAuthorizationError(
          `Unauthorized invocation: Action "${actionId}" is not defined on route "${activeRoute?.path}".`,
          actionId
        );
      }
      if (act.isBlocked) {
        throw new SecurityAuthorizationError(
          `Blocked action invocation: ${act.blockedReason || 'Action is blocked pending external approval.'}`,
          actionId,
          act.requiredPermission
        );
      }
      if (!isSuperUser && !hasPermission(act.requiredPermission)) {
        throw new SecurityAuthorizationError(
          `Security violation: User "${currentUser.name}" lacks mandatory permission "${act.requiredPermission}" to execute action "${act.name}".`,
          actionId,
          act.requiredPermission
        );
      }
    };

    // 3. Evaluate read-only status
    let isReadOnly = false;
    if (actions.length > 0) {
      const canPerformAnyAction = actions.some((act) => canExecuteAction(act.id));
      if (!canPerformAnyAction) {
        isReadOnly = true;
      }
    }

    const canAction = (actionTier: ActionType): boolean => {
      if (actionTier === 'view') return isAuthorized;
      if (isSuperUser) return true;
      return actions
        .filter((a) => a.actionTier === actionTier && !a.isBlocked)
        .some((a) => hasPermission(a.requiredPermission));
    };

    return {
      isAuthorized,
      isReadOnly,
      missingPermissions,
      canAction,
      canExecuteAction,
      assertAction,
      canViewData,
      assertDataScope,
      getAction,
      getDataScope,
      hasPermission,
    };
  }, [currentUser, activeRoute]);
}

/**
 * Fine-grained component guard for actionable controls
 */
export const Authorized: React.FC<{
  actionId?: string;
  actionTier?: ActionType;
  permission?: string | string[];
  fallback?: React.ReactNode;
  children: React.ReactNode;
}> = ({ actionId, actionTier, permission, fallback = null, children }) => {
  const { canExecuteAction, canAction, hasPermission } = useAuthorization();

  // 1. Guard by specific route action ID
  if (actionId) {
    if (!canExecuteAction(actionId)) {
      return <>{fallback}</>;
    }
  }

  // 2. Guard by action tier
  if (actionTier) {
    if (!canAction(actionTier)) {
      return <>{fallback}</>;
    }
  }

  // 3. Guard by raw permission string
  if (permission) {
    const perms = Array.isArray(permission) ? permission : [permission];
    const hasAll = perms.every((p) => hasPermission(p));
    if (!hasAll) {
      return <>{fallback}</>;
    }
  }

  return <>{children}</>;
};

/**
 * Data-level authorization guard component for masking sensitive fields
 */
export const AuthorizedDataScope: React.FC<{
  scopeId: string;
  fallback?: React.ReactNode;
  children: React.ReactNode;
}> = ({ scopeId, fallback = null, children }) => {
  const { canViewData } = useAuthorization();

  if (!canViewData(scopeId)) {
    return <>{fallback}</>;
  }

  return <>{children}</>;
};
