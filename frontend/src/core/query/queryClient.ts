import { QueryClient } from '@tanstack/react-query';
import { ApiError } from '@/services/api/client';

const NON_RETRYABLE_STATUSES = new Set([400, 401, 403, 404, 409, 422]);

export function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (failureCount >= 1) {
    return false;
  }
  if (error instanceof ApiError) {
    if (NON_RETRYABLE_STATUSES.has(error.status)) {
      return false;
    }
    return error.status >= 500 || error.status === 0;
  }
  if (error instanceof DOMException && error.name === 'AbortError') {
    return false;
  }
  return true;
}

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        retry: shouldRetryQuery,
        refetchOnWindowFocus: false,
      },
      mutations: {
        retry: false,
      },
    },
  });
}

export const appQueryClient = createAppQueryClient();
