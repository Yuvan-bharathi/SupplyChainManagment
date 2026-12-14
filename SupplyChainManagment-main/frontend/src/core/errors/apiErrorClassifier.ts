import { ApiError } from '@/services/api/client';

export type ApiErrorKind =
  | 'unauthenticated'
  | 'forbidden'
  | 'not_found'
  | 'validation'
  | 'conflict'
  | 'server'
  | 'network'
  | 'unknown';

export interface ClassifiedApiError {
  kind: ApiErrorKind;
  status: number;
  code: string;
  title: string;
  message: string;
  details?: unknown;
}

/**
 * Explicit opt-in gate for offline mock data during isolated frontend development.
 * Always returns false in production builds and in standard dev mode unless
 * VITE_ENABLE_DEMO_MOCK === 'true' is explicitly configured.
 */
export function isDemoMockEnabled(): boolean {
  return Boolean(import.meta.env.DEV && import.meta.env.VITE_ENABLE_DEMO_MOCK === 'true');
}

function formatValidationDetails(details: unknown): string {
  if (!Array.isArray(details) || details.length === 0) return '';
  const parts = details
    .slice(0, 3)
    .map((item) => {
      if (typeof item === 'object' && item !== null) {
        const loc = Array.isArray((item as any).loc) ? (item as any).loc.join('.') : '';
        const msg = (item as any).msg || (item as any).message || '';
        return loc && msg ? `${loc}: ${msg}` : msg || JSON.stringify(item);
      }
      return String(item);
    })
    .filter(Boolean);
  return parts.length > 0 ? ` (${parts.join('; ')})` : '';
}

export function classifyApiError(
  err: unknown,
  fallbackMessage = 'An unexpected error occurred while communicating with the backend.'
): ClassifiedApiError {
  if (err instanceof ApiError) {
    if (err.status === 401) {
      return {
        kind: 'unauthenticated',
        status: 401,
        code: err.code || 'UNAUTHENTICATED',
        title: 'Authentication Required',
        message: err.message || 'Your session is missing or expired. Please sign in to continue.',
        details: err.details,
      };
    }
    if (err.status === 403) {
      return {
        kind: 'forbidden',
        status: 403,
        code: err.code || 'FORBIDDEN',
        title: 'Access Denied',
        message: err.message || 'You do not have permission or plant/tenant scope for this resource.',
        details: err.details,
      };
    }
    if (err.status === 404) {
      return {
        kind: 'not_found',
        status: 404,
        code: err.code || 'NOT_FOUND',
        title: 'Resource Not Found',
        message: err.message || 'The requested record could not be found.',
        details: err.details,
      };
    }
    if (err.status === 422) {
      return {
        kind: 'validation',
        status: 422,
        code: err.code || 'VALIDATION_ERROR',
        title: 'Validation Failed',
        message: `${err.message || 'Invalid request parameters.'}${formatValidationDetails(err.details)}`,
        details: err.details,
      };
    }
    if (err.status === 409) {
      return {
        kind: 'conflict',
        status: 409,
        code: err.code || 'CONFLICT',
        title: 'Version Conflict',
        message: err.message || 'The record was modified by another operation. Refresh and try again.',
        details: err.details,
      };
    }
    if (err.status >= 500) {
      return {
        kind: 'server',
        status: err.status,
        code: err.code || 'SERVER_ERROR',
        title: 'Backend Service Error',
        message: err.message || 'The backend encountered an internal error.',
        details: err.details,
      };
    }
    return {
      kind: 'unknown',
      status: err.status,
      code: err.code || 'HTTP_ERROR',
      title: 'Request Failed',
      message: err.message || fallbackMessage,
      details: err.details,
    };
  }

  if (err instanceof TypeError || (err instanceof Error && /fetch|network|failed to fetch/i.test(err.message))) {
    return {
      kind: 'network',
      status: 0,
      code: 'NETWORK_ERROR',
      title: 'Backend Service Unreachable',
      message: 'Unable to reach the backend API. Verify the server is running and try again.',
    };
  }

  const msg = err instanceof Error ? err.message : fallbackMessage;
  return {
    kind: 'unknown',
    status: 0,
    code: 'UNKNOWN_ERROR',
    title: 'Request Failed',
    message: msg || fallbackMessage,
  };
}

export function formatMutationError(err: unknown, fallbackMessage: string): string {
  const classified = classifyApiError(err, fallbackMessage);
  return `[${classified.code}] ${classified.message}`;
}
