export type RouteClassification = 'R' | 'S' | 'D';

export type ActionType = 'view' | 'propose' | 'approve' | 'execute' | 'administer';

export type ImplementationStatus =
  | 'ROUTE REGISTERED'
  | 'SCREEN IMPLEMENTED'
  | 'WORKFLOW FUNCTIONAL'
  | 'DEFERRED'
  | 'BLOCKED BY EXTERNAL DEPENDENCY';

export type DeferralCategory =
  | 'PRODUCTION_INTEGRATION_DEFERRED' // UI / mock available, live connector deferred
  | 'ADVANCED_CAPABILITY_DEFERRED'    // Foundational scope retained, advanced capability phased
  | 'EXTERNAL_GOVERNANCE_BOUNDARY'    // Managed outside platform boundary (e.g. IdP, ERP)
  | 'NONE';

export interface RouteActionDefinition {
  id: string;
  name: string;
  actionTier: ActionType;
  requiredPermission: string;
  isBlocked?: boolean;
  blockedReason?: string;
}

export interface DataScopeRequirement {
  scopeId: string;
  name: string;
  requiredPermission: string;
  isBlocked?: boolean;
  blockedReason?: string;
}

export interface CanonicalRoute {
  path: string;
  title: string;
  area: string;
  domain: string;
  classification: RouteClassification;
  deferralCategory?: DeferralCategory;
  deferralRationale?: string;
  pageActionTier: ActionType;
  pageRequiredPermission?: string;
  dataScopes?: DataScopeRequirement[];
  actions: RouteActionDefinition[];
  permittedRoles: string[];
  status: ImplementationStatus;
  unresolvedDependencies?: string[];
  notes?: string;
}

export interface MatchedRoute {
  route: CanonicalRoute | null;
  params: Record<string, string>;
  pathname: string;
  search: string;
  isNotFound: boolean;
  isDeferred: boolean;
}

export interface RouterContextType {
  pathname: string;
  search: string;
  params: Record<string, string>;
  matchedRoute: CanonicalRoute | null;
  isNotFound: boolean;
  isDeferred: boolean;
  navigate: (to: string, options?: { replace?: boolean }) => void;
  back: () => void;
  forward: () => void;
}
