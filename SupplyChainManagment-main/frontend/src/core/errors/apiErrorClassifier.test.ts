import { describe, it, expect } from 'vitest';
import { ApiError } from '@/services/api/client';
import { classifyApiError, formatMutationError, isDemoMockEnabled } from './apiErrorClassifier';

describe('apiErrorClassifier', () => {
  it('disables demo mock fallback by default', () => {
    expect(isDemoMockEnabled()).toBe(false);
  });

  it('classifies 401, 403, 404, 409, 422, and 500 ApiErrors distinctly', () => {
    expect(classifyApiError(new ApiError(401, 'UNAUTHENTICATED', 'Auth required')).kind).toBe('unauthenticated');
    expect(classifyApiError(new ApiError(403, 'PLANT_SCOPE_MISMATCH', 'Wrong plant')).kind).toBe('forbidden');
    expect(classifyApiError(new ApiError(404, 'ORDER_NOT_FOUND', 'Missing')).kind).toBe('not_found');
    expect(classifyApiError(new ApiError(409, 'VERSION_CONFLICT', 'Stale')).kind).toBe('conflict');

    const val = classifyApiError(
      new ApiError(422, 'VALIDATION_ERROR', 'Invalid params.', [{ loc: ['query', 'limit'], msg: 'must be int' }])
    );
    expect(val.kind).toBe('validation');
    expect(val.message).toContain('query.limit: must be int');

    expect(classifyApiError(new ApiError(500, 'INTERNAL_ERROR', 'Boom')).kind).toBe('server');
  });

  it('classifies TypeError fetch failures as network errors', () => {
    const net = classifyApiError(new TypeError('Failed to fetch'));
    expect(net.kind).toBe('network');
    expect(net.code).toBe('NETWORK_ERROR');
  });

  it('formats mutation errors with code and message', () => {
    const msg = formatMutationError(new ApiError(403, 'FORBIDDEN', 'Role cannot approve'), 'Fallback');
    expect(msg).toBe('[FORBIDDEN] Role cannot approve');
  });
});
