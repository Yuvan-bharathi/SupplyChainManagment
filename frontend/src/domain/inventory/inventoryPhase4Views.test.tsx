import { describe, expect, it, vi, beforeEach } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { AuthProvider } from '@/core/auth/AuthContext';
import { RouterProvider } from '@/core/router/RouterContext';
import { findCanonicalRoute } from '@/core/router/registry';
import { CycleCountsView } from './CycleCountsView';
import { DemandForecastView } from './DemandForecastView';
import { ProductionView } from '@/domain/production/ProductionView';

describe('Phase 4 Completion Views & Routes', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('activates cycle-counts and forecasts routes in canonical registry', () => {
    const cc = findCanonicalRoute('/app/inventory/cycle-counts');
    expect(cc.isNotFound).toBe(false);
    expect(cc.isDeferred).toBe(false);
    expect(cc.route?.status).toBe('SCREEN IMPLEMENTED');
    expect(cc.route?.pageRequiredPermission).toBe('inventory.cycle_count.view');

    const fc = findCanonicalRoute('/app/inventory/forecasts');
    expect(fc.isNotFound).toBe(false);
    expect(fc.isDeferred).toBe(false);
    expect(fc.route?.status).toBe('SCREEN IMPLEMENTED');
    expect(fc.route?.pageRequiredPermission).toBe('inventory.forecast.view');
  });

  it('renders CycleCountsView, DemandForecastView, and ProductionView cleanly in providers', () => {
    const ccHtml = renderToStaticMarkup(
      <AuthProvider>
        <RouterProvider>
          <CycleCountsView />
        </RouterProvider>
      </AuthProvider>,
    );
    expect(ccHtml).toContain('Physical Cycle Counts');

    const fcHtml = renderToStaticMarkup(
      <AuthProvider>
        <RouterProvider>
          <DemandForecastView />
        </RouterProvider>
      </AuthProvider>,
    );
    expect(fcHtml).toContain('Hybrid Demand Planning');

    const prodHtml = renderToStaticMarkup(
      <AuthProvider>
        <RouterProvider>
          <ProductionView />
        </RouterProvider>
      </AuthProvider>,
    );
    expect(prodHtml).toContain('Production Planning');
  });
});
