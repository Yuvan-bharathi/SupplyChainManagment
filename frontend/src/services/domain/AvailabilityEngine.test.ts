import { describe, it, expect } from 'vitest';
import { AvailabilityEngine, type InventoryBuckets } from './AvailabilityEngine';

describe('AvailabilityEngine (Decision 11 Compliance)', () => {
  const baseBuckets: InventoryBuckets = {
    grossPhysicalOnHand: 1000,
    allocated: 300,
    reserved: 200,
    overlappingAllocReserved: 50, // Union is 300 + 200 - 50 = 450
    blocked: 50,
    qualityHeld: 100,
    damagedOrRejected: 20,
    safetyStock: 150,
  };

  it('calculates net available with policy safety stock deduction and overlap deduplication', () => {
    // 1000 gross - 450 effectiveCommitted - 170 qualityExclusions - 150 safetyStock = 230
    const net = AvailabilityEngine.calculateCurrentNetAvailable(baseBuckets, {
      deductSafetyStock: true,
      isPreCleanedSource: false,
    });
    expect(net).toBe(230);
  });

  it('skips safety stock deduction when policy flag is false', () => {
    // 1000 gross - 450 effectiveCommitted - 170 qualityExclusions - 0 = 380
    const net = AvailabilityEngine.calculateCurrentNetAvailable(baseBuckets, {
      deductSafetyStock: false,
      isPreCleanedSource: false,
    });
    expect(net).toBe(380);
  });

  it('does not double-deduct quality held if source is already pre-cleaned', () => {
    // 1000 gross - 450 effectiveCommitted - 0 qualityExclusions - 150 safetyStock = 400
    const net = AvailabilityEngine.calculateCurrentNetAvailable(baseBuckets, {
      deductSafetyStock: true,
      isPreCleanedSource: true,
    });
    expect(net).toBe(400);
  });

  it('preserves negative net availability as a deficit signal', () => {
    const deficitBuckets: InventoryBuckets = {
      ...baseBuckets,
      grossPhysicalOnHand: 200, // Deficit: 200 - 450 - 170 - 150 = -570
    };
    const net = AvailabilityEngine.calculateCurrentNetAvailable(deficitBuckets, {
      deductSafetyStock: true,
      isPreCleanedSource: false,
    });
    expect(net).toBe(-570);
  });

  it('preserves deficit in forward projected availability without zero clamping', () => {
    // Current net is -100, eligible inbound is +40, uncovered demand is 0 => -60
    const projected = AvailabilityEngine.calculateProjectedAvailability(
      -100,
      [{ supplyId: 'PO-01', expectedDate: '2026-12-15', quantity: 40, isEligible: true }],
      0,
      '2026-12-30'
    );
    expect(projected).toBe(-60);
  });

  it('throws validation error if overlap exceeds allocated or reserved bucket', () => {
    const invalidBuckets: InventoryBuckets = {
      ...baseBuckets,
      allocated: 100,
      reserved: 50,
      overlappingAllocReserved: 80, // Overlap cannot exceed reserved 50
    };
    expect(() =>
      AvailabilityEngine.calculateCurrentNetAvailable(invalidBuckets, {
        deductSafetyStock: true,
        isPreCleanedSource: false,
      })
    ).toThrow('Overlapping allocated/reserved quantity cannot exceed allocated or reserved bucket');
  });
});
