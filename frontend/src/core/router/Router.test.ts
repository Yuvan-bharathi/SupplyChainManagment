import { describe, it, expect } from 'vitest';
import { CANONICAL_ROUTES, matchPath, findCanonicalRoute } from './registry';

describe('Canonical Route Registry (Roles & Routes v1.3 Compliance)', () => {
  it('accounts for all 85 canonical platform routes', () => {
    expect(CANONICAL_ROUTES).toHaveLength(85);
  });

  it('correctly partitions routes into R (35), S (34), and D (16) tiers', () => {
    const rCount = CANONICAL_ROUTES.filter((r) => r.classification === 'R').length;
    const sCount = CANONICAL_ROUTES.filter((r) => r.classification === 'S').length;
    const dCount = CANONICAL_ROUTES.filter((r) => r.classification === 'D').length;

    expect(rCount).toBe(35);
    expect(sCount).toBe(34);
    expect(dCount).toBe(16);
  });

  it('verifies that permittedRoles across all 81 routes resolve strictly to canonical 16 roles', () => {
    const CANONICAL_16_ROLES = [
      'Platform Administrator',
      'Supply Chain Manager',
      'Order Manager',
      'Order Commitment Approver',
      'Inventory Manager',
      'Warehouse / Receiving User',
      'Buyer / Procurement User',
      'Supplier Manager',
      'Production Planner / Viewer',
      'Logistics Manager',
      'Logistics Lead',
      'Finance Approver / User',
      'Level Approver (DoA)',
      'Quality User',
      'Auditor',
      'Platform Support / Operations',
    ];

    for (const route of CANONICAL_ROUTES) {
      for (const role of route.permittedRoles) {
        expect(
          CANONICAL_16_ROLES,
          `Route "${route.path}" contains non-canonical role "${role}"`
        ).toContain(role);
      }
    }
  });

  it('classifies routes with separate implementation statuses', () => {
    const statuses = new Set(CANONICAL_ROUTES.map((r) => r.status));
    expect(statuses.has('SCREEN IMPLEMENTED')).toBe(true);
    expect(statuses.has('WORKFLOW FUNCTIONAL')).toBe(true);
    expect(statuses.has('ROUTE REGISTERED')).toBe(true);
    expect(statuses.has('DEFERRED')).toBe(true);

    const functionalCount = CANONICAL_ROUTES.filter((r) => r.status === 'WORKFLOW FUNCTIONAL').length;
    const screenCount = CANONICAL_ROUTES.filter((r) => r.status === 'SCREEN IMPLEMENTED').length;
    const deferredCount = CANONICAL_ROUTES.filter((r) => r.status === 'DEFERRED').length;

    expect(functionalCount).toBe(2); // /app/inventory + /app/orders/:orderId
    expect(screenCount).toBe(30); // Auth (4) + Core domain views + Order drilldown tabs + Suppliers + Production + Admin + Agent flow demo + Mail/PO intake + Returns/Debit Notes + Cycle Counts + Forecasts
    expect(deferredCount).toBe(16); // 16 remaining Tier-D routes
  });

  it('matches exact non-parameterized routes directly', () => {
    const matched = findCanonicalRoute('/app/dashboard');
    expect(matched.isNotFound).toBe(false);
    expect(matched.route?.path).toBe('/app/dashboard');
    expect(matched.route?.title).toBe('Command Centre Dashboard');
    expect(matched.params).toEqual({});
  });

  it('resolves parameterized order routes and extracts :orderId', () => {
    const matched = findCanonicalRoute('/app/orders/ORD-2026-9042/commitment');
    expect(matched.isNotFound).toBe(false);
    expect(matched.route?.path).toBe('/app/orders/:orderId/commitment');
    expect(matched.route?.pageActionTier).toBe('view');
    expect(matched.route?.actions[0].actionTier).toBe('approve');
    expect(matched.params).toEqual({ orderId: 'ORD-2026-9042' });
  });

  it('resolves parameterized procurement quote comparison route', () => {
    const matched = findCanonicalRoute('/app/procurement/rfqs/RFQ-BLR-009/compare');
    expect(matched.isNotFound).toBe(false);
    expect(matched.route?.path).toBe('/app/procurement/rfqs/:rfqId/compare');
    expect(matched.params).toEqual({ rfqId: 'RFQ-BLR-009' });
  });

  it('resolves parameterized logistics shipment and pod routes', () => {
    const shipmentMatch = findCanonicalRoute('/app/logistics/shipments/SHP-7701');
    expect(shipmentMatch.isNotFound).toBe(false);
    expect(shipmentMatch.route?.path).toBe('/app/logistics/shipments/:shipmentId');
    expect(shipmentMatch.params).toEqual({ shipmentId: 'SHP-7701' });

    const podMatch = findCanonicalRoute('/app/logistics/pod/POD-REC-882');
    expect(podMatch.isNotFound).toBe(false);
    expect(podMatch.route?.path).toBe('/app/logistics/pod/:podId');
    expect(podMatch.params).toEqual({ podId: 'POD-REC-882' });
  });

  it('identifies Tier D deferred routes without failing resolution', () => {
    const forecastMatch = findCanonicalRoute('/app/inventory/forecasts');
    expect(forecastMatch.isNotFound).toBe(false);
    expect(forecastMatch.isDeferred).toBe(false);
    expect(forecastMatch.route?.classification).toBe('S');
    expect(forecastMatch.route?.domain).toBe('Inventory');

    const analyticsDeferred = findCanonicalRoute('/app/analytics/orders');
    expect(analyticsDeferred.isNotFound).toBe(false);
    expect(analyticsDeferred.isDeferred).toBe(true);
    expect(analyticsDeferred.route?.classification).toBe('D');

    const returnsMatch = findCanonicalRoute('/app/inbound/returns/RET-001');
    expect(returnsMatch.isNotFound).toBe(false);
    expect(returnsMatch.isDeferred).toBe(true);
    expect(returnsMatch.route?.classification).toBe('D');
    expect(returnsMatch.params).toEqual({ returnId: 'RET-001' });
  });

  it('returns isNotFound: true for unregistered paths', () => {
    const unknown = findCanonicalRoute('/app/unknown/phantom/route');
    expect(unknown.isNotFound).toBe(true);
    expect(unknown.route).toBeNull();
  });

  it('preserves query strings and search parameters during route matching', () => {
    const matched = findCanonicalRoute('/app/orders?status=PENDING&plant=P01');
    expect(matched.isNotFound).toBe(false);
    expect(matched.route?.path).toBe('/app/orders');
    expect(matched.search).toBe('status=PENDING&plant=P01');
  });
});
