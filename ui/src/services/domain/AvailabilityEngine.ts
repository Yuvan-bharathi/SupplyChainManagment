/**
 * Canonical Inventory Availability Engine — Strict Decision 11 Implementation
 * Reference: Decision Baseline v1.2.1, Decision 11
 */

export interface InventoryBuckets {
  grossPhysicalOnHand: number;
  allocated: number;          // Committed to active customer sales orders
  reserved: number;           // Reserved for specific production runs/projects
  overlappingAllocReserved: number; // Units simultaneously tagged as allocated and reserved
  blocked: number;            // Administratively blocked
  qualityHeld: number;        // In quarantine awaiting QMS verdict
  damagedOrRejected: number;  // Scrapped or rejected by inspection
  safetyStock: number;        // Configured policy threshold
}

export interface InventoryCalculationPolicy {
  deductSafetyStock: boolean; // Policy flag: safety stock is deducted ONLY where policy requires
  isPreCleanedSource: boolean; // Source flag: true if source quantities are already net of blocked/held/damaged
}

export interface InboundSupply {
  supplyId: string;
  expectedDate: string;
  quantity: number;
  isEligible: boolean;        // Evaluated against supplier risk, confirmed PO, and policy criteria
}

export class AvailabilityEngine {
  /**
   * Validates structural bucket integrity before calculation.
   */
  public static validateBuckets(buckets: InventoryBuckets): void {
    const fields: (keyof InventoryBuckets)[] = [
      'grossPhysicalOnHand',
      'allocated',
      'reserved',
      'overlappingAllocReserved',
      'blocked',
      'qualityHeld',
      'damagedOrRejected',
      'safetyStock',
    ];
    for (const field of fields) {
      if (typeof buckets[field] !== 'number' || isNaN(buckets[field]) || buckets[field] < 0) {
        throw new Error(`Invalid inventory bucket: ${field} must be a non-negative number`);
      }
    }
    // Overlap cannot exceed either bucket individually
    if (
      buckets.overlappingAllocReserved > buckets.allocated ||
      buckets.overlappingAllocReserved > buckets.reserved
    ) {
      throw new Error(
        'Overlapping allocated/reserved quantity cannot exceed allocated or reserved bucket'
      );
    }
  }

  /**
   * Calculates immediate physical sellable stock in strict compliance with Decision 11.
   * In-transit quantities are strictly excluded. Overlaps are deducted only once.
   */
  public static calculateCurrentNetAvailable(
    buckets: InventoryBuckets,
    policy: InventoryCalculationPolicy
  ): number {
    this.validateBuckets(buckets);

    // 1. Calculate net allocation/reservation union to prevent double deduction
    const effectiveCommitted =
      buckets.allocated + buckets.reserved - buckets.overlappingAllocReserved;

    // 2. Determine quality/blocked exclusions (deduct only if not already net in source system)
    const qualityExclusions = policy.isPreCleanedSource
      ? 0
      : buckets.blocked + buckets.qualityHeld + buckets.damagedOrRejected;

    // 3. Subtract safety stock ONLY where configured policy explicitly requires
    const policyDeduction = policy.deductSafetyStock ? buckets.safetyStock : 0;

    // 4. Compute physical availability
    const netAvailable =
      buckets.grossPhysicalOnHand - effectiveCommitted - qualityExclusions - policyDeduction;

    // Negative arithmetic represents an operational deficit/shortage signal, never allocatable stock
    return netAvailable;
  }

  /**
   * Calculates forward projected availability at date horizon T.
   * CRITICAL: Preserves negative current net availability as a deficit; never clamps to zero.
   */
  public static calculateProjectedAvailability(
    currentNetAvailable: number,
    inboundSupply: InboundSupply[],
    uncoveredDemand: number,
    targetDate: string
  ): number {
    if (typeof uncoveredDemand !== 'number' || uncoveredDemand < 0) {
      throw new Error('Uncovered demand must be a non-negative number');
    }

    const eligibleInbound = inboundSupply
      .filter((s) => s.isEligible && new Date(s.expectedDate) <= new Date(targetDate))
      .reduce((sum, s) => sum + s.quantity, 0);

    // Deficit is preserved: e.g. -100 current + 40 eligible inbound - 0 uncovered = -60 projected
    return currentNetAvailable + eligibleInbound - uncoveredDemand;
  }
}
