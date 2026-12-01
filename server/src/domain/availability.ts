export interface InventoryBucketsInput {
  grossPhysicalOnHand: number;
  allocated: number;
  reserved: number;
  overlappingAllocReserved: number;
  blocked: number;
  qualityHeld: number;
  damagedOrRejected: number;
  safetyStock: number;
}

export interface AvailabilityPolicyOptions {
  deductSafetyStock: boolean;
  isPreCleanedSource?: boolean;
}

/**
 * Decision 11 Canonical Physical Availability Formula:
 * Net = GrossPhysical - (Allocated + Reserved - Overlap) - Blocked - QualityHeld - DamagedOrRejected - SafetyStock
 */
export function calculateCurrentNetAvailable(
  buckets: InventoryBucketsInput,
  options: AvailabilityPolicyOptions = { deductSafetyStock: true, isPreCleanedSource: false }
): number {
  const effectiveCommitted =
    buckets.allocated + buckets.reserved - buckets.overlappingAllocReserved;

  const qualityExclusions = options.isPreCleanedSource
    ? 0
    : buckets.blocked + buckets.qualityHeld + buckets.damagedOrRejected;

  const policySafetyStock = options.deductSafetyStock ? buckets.safetyStock : 0;

  return buckets.grossPhysicalOnHand - effectiveCommitted - qualityExclusions - policySafetyStock;
}
